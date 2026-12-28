"""NFL player props: DraftKings' prices checked against Kalshi's player-prop prices (both free, no keys).

  DraftKings  its public sportsbook feed (the JSON its own website reads; no account): every player's over/under
              line and 'X+' milestone ladder for passing, rushing and receiving yards, receptions, completions,
              attempts, interceptions and touchdowns (anytime, 2+).
  Kalshi      the same player's ladder ('250+ passing yards', '6+ receptions', '1+ touchdown'), quoted by market
              makers. Its last prices before kickoff this season matched what happened (README: Player props), so
              it is the sharp price here as it is for game lines.

Every DraftKings price becomes 'the player gets at least k' (Over 204.5 = 205+; a 40+ milestone = 40+) and is priced
from Kalshi's ladder: the same step when Kalshi lists it, else read between the steps either side (on the log-odds
scale, steps no wider than the stat's max step). A prop is RECOMMENDED when DraftKings pays at least your minimum
edge more than Kalshi's price says, like every other bet, and also (PROP_RULES):
  * it still pays more at the worse side of Kalshi's bid/ask, so a wide quote can't make the edge
  * the price is between -250 and +300, and the edge isn't implausibly big (a stale or mismatched price)
  * the player isn't on the injury report (his prices move on news; a player who doesn't play is void)
  * one prop per player and at most `per_game` per game (props on one game move together), staked by Kelly at
    half the game bets' fraction (slate.prop_units: longer prices get less) and capped at `max_units` while the
    props record is new
There is no player model: the decision is the price check alone (the game model can't speak to one player).
"""
from __future__ import annotations

import json
import math
import re
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from . import db, odds as O

DK_API = "https://sportsbook-nash.draftkings.com/api/sportscontent/dkusny/v1"
DK_NFL = 88808
KALSHI_API = "https://api.elections.kalshi.com/trade-api/v2"
ESPN_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/summary?event={}"

# stat: (label, short label, DraftKings category, its over/under subcategory, its milestone subcategory,
#        Kalshi series, widest Kalshi step read between)
STATS = {
    "pass_yds": ("passing yards", "pass yds", 1000, 9524, 16569, "KXNFLPASSYDS", 25),
    "pass_tds": ("passing TDs", "pass TDs", 1000, 9525, 16568, "KXNFLPASSTDS", 1),
    "pass_cmp": ("completions", "completions", 1000, 9522, 16889, "KXNFLPASSCOMP", 5),
    "pass_att": ("pass attempts", "pass attempts", 1000, 9517, 16888, "KXNFLPASSATT", 5),
    "pass_int": ("interceptions thrown", "INTs", 1000, 15937, 16819, "KXNFLPASSINT", 1),
    "rush_yds": ("rushing yards", "rush yds", 1001, 9514, 16571, "KXNFLRSHYDS", 20),
    "rush_att": ("rush attempts", "carries", 1001, 9518, 16820, "KXNFLRSHATT", 3),
    "rec_yds": ("receiving yards", "rec yds", 1342, 14114, 16570, "KXNFLRECYDS", 20),
    "rec": ("receptions", "catches", 1342, 14115, 16821, "KXNFLREC", 1),
    "rr_yds": ("rushing + receiving yards", "rush+rec yds", 1001, 9523, 16572, "KXNFLRRYDS", 30),
    "td": ("touchdowns", "TDs", 1003, None, 12438, "KXNFLTD", 1),
}
TD_MARKETS = {"Anytime Touchdown Scorer": 1, "Score 2 or More": 2}  # DraftKings TD-scorer markets used (k)
DK_CODES = {"LAR": "LA", "WSH": "WAS", "JAC": "JAX"}      # DraftKings / Kalshi team codes -> nflverse
K_TEAMS = ["ARI", "ATL", "BAL", "BUF", "CAR", "CHI", "CIN", "CLE", "DAL", "DEN", "DET", "GB", "HOU", "IND", "JAC", "KC",
           "LV", "LAC", "LAR", "MIA", "MIN", "NE", "NO", "NYG", "NYJ", "PHI", "PIT", "SF", "SEA", "TB", "TEN", "WSH"]
MAX_GAP = 0.04   # widest Kalshi bid/ask used (dollars on a $1 contract), as for game lines
LOG_EDGE = -0.05  # price log: DraftKings prices within 5% of Kalshi's (the rest are DraftKings' margin, not news)
# Rules a prop must pass to be RECOMMENDED (on top of the minimum edge; settings.json "prop_rules" overrides).
# Tightened Dec 27 2026 after the Dec 23 audit (README, "Prop overs and longshots paused"): the tracked prop bets
# beat the exchanges' close 103 times in 131 yet went 61-70, nearly all of it overs (6-19, while unders went
# 55-51) and prices longer than +200 (0-14 with soccer's). So overs (milestones and anytime TDs included) aren't
# recommended and the longest price is +200 (it was +300). Their prices are still logged, so they keep being
# measured; {"prop_rules": {"overs": true}} in settings.json turns overs back on.
PROP_RULES = {"min_odds": 1.40, "max_odds": 3.0, "min_prob_gap": 0.010, "max_edge": 0.15, "per_game": 3,
              "max_units": 1.0, "skip_injured": True, "overs": False}
OVERS_PAUSED = "overs are paused (OddSea's tracked prop overs went 6-19)"
OK_STATUS = {"", "active", "probable"}  # injury-report statuses that still count as 'not on the report'


def rules(cfg: dict) -> dict:
    return {**PROP_RULES, **((cfg or {}).get("prop_rules") or {})}


def paused(p: dict, cfg: dict | None = None) -> str:
    """Why a logged prop pick (a picks row) wouldn't be recommended under today's rules, '' if it would: an over
    while overs are paused, or a price longer than the longest allowed. Picks logged before a rule changed are
    still graded in the Pick tracker; this only stops the pages telling you to take them."""
    if (p.get("market") or "") != "PROP":
        return ""
    if p.get("sport") == "soccer":
        from . import props_soccer as PSO
        r = PSO.RULES
    else:
        if cfg is None:
            from . import slate
            cfg = slate.user_config()
        r = rules(cfg)
    if split_selection(p.get("selection"))[2] == "OVER" and not r.get("overs", True):
        return "prop overs are paused"
    try:
        if float(p.get("odds")) > float(r["max_odds"]) + 1e-9:
            return f"longer than {O.to_american(r['max_odds'])}"
    except (TypeError, ValueError):
        pass
    return ""


def min_edge(cfg: dict) -> float:
    me = (cfg or {}).get("min_edge") or {}
    return float(me.get("props", me.get("nfl", 0.03)))


def enabled(cfg: dict) -> bool:
    return bool((cfg or {}).get("props", True))


# ------------------------------------------------------------------------------------------------ fetching
_MEM: dict = {}  # url -> (time, json): this run's pages only (they're big and change by the minute: not stored)


def _get(url: str, ttl: float = 170):
    hit = _MEM.get(url)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (oddsea)", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        js = json.loads(r.read())
    _MEM[url] = (time.time(), js)
    return js


def norm(name) -> str:
    """Player name for matching across DraftKings, Kalshi and ESPN: 'D.J. Moore' = 'DJ Moore',
    'Travis Etienne Jr.' = 'Travis Etienne', 'Amon-Ra St. Brown' = 'amon ra st brown'."""
    s = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'’`]", "", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(w for w in s.split() if w not in {"jr", "sr", "ii", "iii", "iv", "v"})


def _dec(sel: dict):
    try:
        v = float(sel.get("trueOdds"))
        if v > 1:
            return v
    except (TypeError, ValueError):
        pass
    try:  # the displayed American price (DraftKings writes minus as U+2212)
        return O.parse_odds(str((sel.get("displayOdds") or {}).get("american")).replace("−", "-"))
    except (TypeError, ValueError):
        return None


def _ko(t):
    try:
        t = pd.Timestamp(t)
    except (TypeError, ValueError):
        return None
    return t.tz_convert("UTC").tz_localize(None) if t.tzinfo is not None else t


def _parse_dk(js: dict, stat: str, kind: str) -> list[dict]:
    events = {}
    for e in js.get("events") or []:
        teams = {p.get("venueRole"): (p.get("metadata") or {}).get("shortName") for p in e.get("participants") or []}
        h, a = teams.get("Home"), teams.get("Away")
        if h and a:
            events[str(e.get("id"))] = (DK_CODES.get(h, h), DK_CODES.get(a, a), _ko(e.get("startEventDate")))
    markets = {}
    for m in js.get("markets") or []:
        k = None
        if kind == "td":
            k = TD_MARKETS.get((m.get("marketType") or {}).get("name") or "")
            if k is None:
                continue
        markets[str(m.get("id"))] = (str(m.get("eventId")), k)
    out = []
    for s in js.get("selections") or []:
        mk = markets.get(str(s.get("marketId")))
        ev = events.get(mk[0]) if mk else None
        players = [p for p in s.get("participants") or [] if p.get("type") == "Player"]
        if ev is None or len(players) != 1:
            continue
        dec = _dec(s)
        if not dec or dec <= 1:
            continue
        if kind == "ou":
            lab = str(s.get("outcomeType") or s.get("label") or "").lower()
            try:
                pts = float(s.get("points"))
            except (TypeError, ValueError):
                continue
            if lab not in ("over", "under") or abs(pts % 1 - 0.5) > 1e-9:
                continue  # whole-number lines can push: left out
            k, side = int(round(pts + 0.5)), lab.upper()
        elif kind == "ms":
            try:
                k, side = int(s.get("milestoneValue")), "OVER"
            except (TypeError, ValueError):
                continue
        else:
            k, side = mk[1], "OVER"
        p = players[0]
        role = p.get("venueRole")
        h, a, ko = ev
        out.append({"stat": stat, "kind": kind, "player": p.get("name"), "pn": norm(p.get("name")),
                    "team": h if role == "HomePlayer" else a if role == "AwayPlayer" else None,
                    "home": h, "away": a, "kickoff": ko, "k": k, "side": side, "line": k - 0.5,
                    "odds": float(dec), "book": "draftkings"})
    return out


SHARED = "dkprops"     # release file: DraftKings' prop prices sent from the PC (DraftKings refuses GitHub's servers)
SHARED_MAX_MIN = 30    # GitHub's runs use the PC's prices only while they're this fresh
SHARED_COLS = ["stat", "kind", "player", "team", "home", "away", "kickoff", "k", "side", "odds"]


def dk_offers(shared: bool = True) -> tuple[list[dict], list[str], str]:
    """(offers, problems, where they came from). Straight from DraftKings when it answers; when it turns this computer
    away (it does GitHub's servers), the prices the PC sent in the last SHARED_MAX_MIN minutes."""
    offers, errs = _dk_direct()
    if offers or not shared or not (errs and "403" in errs[0]):
        return offers, errs, "DraftKings" if offers else ""
    try:
        got, age = _shared()
    except Exception as e:
        return [], errs + [f"the prices from your PC didn't load ({type(e).__name__}: {e})"], ""
    if got:
        return got, [], f"sent from your PC {age:.0f} min before this run"
    return [], errs + ([f"your PC last sent prices {age:.0f} min before this run" if age is not None
                        else "your PC hasn't sent any prices yet"]), ""


def send_dk() -> str:
    """On the PC: read DraftKings' NFL prop prices and put them on GitHub (the release that carries OddSea's data),
    for the runs there. Every 20 minutes while the PC is on (props sender)."""
    import gzip
    import shutil
    import tempfile
    from . import cloud
    rp, tk = cloud.repo(), cloud.token()
    if not (rp and tk):
        return "GitHub isn't set up on this PC (keys.bat)"
    offers, errs = _dk_direct()
    try:  # soccer player props too (props_soccer): DraftKings refuses GitHub's servers for those as well
        from . import props_soccer as PSO
        soccer, _ = PSO.dk_offers(list(PSO.DK_LEAGUES), PSO.STATS_ALL)
    except Exception:
        soccer = []
    if not offers and not soccer:
        return "DraftKings listed no props" + (f" ({errs[0]})" if errs else "")
    now = pd.Timestamp.now(tz="UTC")
    goal = [o for o in soccer if (o.get("stat") or "goal") == "goal"]
    more = [o for o in soccer if (o.get("stat") or "goal") != "goal"]
    body = {"at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "cols": SHARED_COLS,
            "rows": [[str(o[c]) if c == "kickoff" else o[c] for c in SHARED_COLS] for o in offers],
            "soccer_cols": SOCCER_COLS,  # goalscorers, as before (what older code on GitHub reads)
            "soccer": [[str(o[c]) if c == "kickoff" else o[c] for c in SOCCER_COLS] for o in goal],
            "soccer_more_cols": SOCCER_MORE_COLS,  # assists, score or assist, shots, shots on target
            "soccer_more": [[str(o[c]) if c == "kickoff" else o[c] for c in SOCCER_MORE_COLS] for o in more]}
    tmp = Path(tempfile.mkdtemp(prefix="oddsea-props-"))
    try:
        p = tmp / f"{SHARED}-{now:%Y%m%dT%H%M%SZ}.json.gz"
        p.write_bytes(gzip.compress(json.dumps(body, separators=(",", ":")).encode()))
        cloud._upload(cloud._ensure_release(rp, tk), p, tk)
        cloud._prune_assets(rp, SHARED, 2, tk)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return (f"Sent {len(offers):,} DraftKings NFL prop prices and {len(soccer):,} soccer prop prices "
            f"({len(goal):,} goalscorer) to GitHub")


AUTO_RUN_H = 6     # with each send, the PC starts a model run on GitHub when a game kicks off within this many hours
AUTO_RUN_MIN = 25  # ...and the page's prices are older than this (minutes). GitHub's runs line up the next one every
#                    ~20 minutes before kickoffs (cloud._chain), so the PC is the backup for when that chain breaks


def maybe_start_run() -> str:
    """On the PC, after each props send: start a model run on GitHub when a game kicks off within AUTO_RUN_H hours
    and the published prices are over AUTO_RUN_MIN minutes old, unless a run is already queued or going. GitHub
    skips most scheduled runs; this keeps prices fresh before kickoffs while the PC is on (the run uses the prices
    just sent). Returns what it did."""
    from datetime import datetime, timedelta, timezone
    from . import cloud
    rp, tk = cloud.repo(), cloud.token()
    if not (rp and tk):
        return "no run: GitHub isn't set up on this PC"
    st = cloud._site_status(rp)
    if not st:
        return "no run: the published page couldn't be read"
    now = datetime.now(timezone.utc)
    soon = sorted((ko, g.get("match") or "") for g in st.get("games") or []
                  if g.get("st") == "pre" and (ko := cloud._parse_utc(g.get("ko"))) is not None
                  and now < ko <= now + timedelta(hours=AUTO_RUN_H))
    if not soon:
        return f"no run: no kickoff within {AUTO_RUN_H} hours"
    ran = cloud._parse_utc(st.get("ran_utc")) or cloud._parse_utc(st.get("built"))
    age = None if ran is None else (now - ran).total_seconds() / 60
    if age is not None and age < AUTO_RUN_MIN:
        return f"no run: the page's prices are {age:.0f} min old"
    state = Path(__file__).resolve().parent.parent / "data" / "autorun.json"
    try:  # GitHub takes a few seconds to list a run it was just asked for: remember when this PC last asked
        last = cloud._parse_utc(json.loads(state.read_text()).get("at"))
    except (OSError, ValueError):
        last = None
    if last is not None and now - last < timedelta(minutes=AUTO_RUN_MIN):
        return f"no run: this PC started one {(now - last).total_seconds() / 60:.0f} min ago"
    if any(r.get("status") in ("queued", "in_progress", "waiting", "pending", "requested")
           for r in cloud._runs(rp, tk)):
        return "no run: one is already going on GitHub"
    cloud.dispatch("run")
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}))
    except OSError:
        pass
    ko, match = soon[0]
    return (f"started a run on GitHub (prices were {age:.0f} min old; {match} kicks off in "
            f"{(ko - now).total_seconds() / 3600:.1f} h)")


SOCCER_COLS = ["comp", "dk_home", "dk_away", "kickoff", "player", "side_team", "k", "odds"]
SOCCER_MORE_COLS = SOCCER_COLS + ["stat"]
_SHARED_BODY: dict = {}


def _shared_body():
    """(the newest file of prices the PC sent, minutes old); (None, age) when there's none or it's stale."""
    import gzip
    import shutil
    import tempfile
    from . import cloud
    if "v" in _SHARED_BODY and time.time() - _SHARED_BODY["at"] < 300:
        return _SHARED_BODY["v"]
    rp, tk = cloud.repo(), cloud.token()
    a = cloud._assets(cloud._release(rp, tk), SHARED) if rp else []
    if not a:
        return None, None
    t = cloud._asset_time(a[0])
    age = (pd.Timestamp.now(tz="UTC") - pd.Timestamp(t)).total_seconds() / 60 if t else None
    if age is None or age > SHARED_MAX_MIN:
        return None, age
    tmp = Path(tempfile.mkdtemp(prefix="oddsea-props-"))
    try:
        f = tmp / a[0]["name"]
        cloud._download(a[0], f, tk)
        body = json.loads(gzip.decompress(f.read_bytes()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _SHARED_BODY.update(v=(body, age), at=time.time())  # one download a run, for the NFL and soccer props alike
    return body, age


def _shared_rows(kind: str = "soccer") -> tuple[list[dict], float | None]:
    """The soccer prop prices the PC sent (as props_soccer.dk_offers returns them), and how old they are: kind
    'soccer' for the goalscorers, 'soccer_more' for the other stats (each row says which)."""
    body, age = _shared_body()
    if not body:
        return [], age
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    out = []
    for row in body.get(kind) or []:
        o = dict(zip(body.get(f"{kind}_cols") or SOCCER_COLS, row))
        o["kickoff"] = _ko(o.get("kickoff"))
        if o["kickoff"] is None or o["kickoff"] <= now:
            continue
        o.update(pn=norm(o["player"]), k=int(o["k"]), odds=float(o["odds"]), book="draftkings")
        out.append(o)
    return out, age


def _shared() -> tuple[list[dict], float | None]:
    """(offers, minutes old) from the newest prices the PC sent; no offers when there are none or they're stale."""
    body, age = _shared_body()
    if not body:
        return [], age
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    out = []
    for row in body.get("rows") or []:
        o = dict(zip(body.get("cols") or SHARED_COLS, row))
        o["kickoff"] = _ko(o.get("kickoff"))
        if o["kickoff"] is None or o["kickoff"] <= now:
            continue
        o.update(pn=norm(o["player"]), k=int(o["k"]), line=int(o["k"]) - 0.5, odds=float(o["odds"]), book="draftkings")
        out.append(o)
    return out, age


# ------------------------------------------------------------------------------------------------ price checks
# When there are no DraftKings prices (the PC is off: DraftKings refuses GitHub's servers), ESPN still shows
# DraftKings' over/under LINES, without prices. A price check is a line where Kalshi's chance means DraftKings' usual
# price could be a bet: it shows the price DraftKings must pay for every rule to pass. Not tracked (no price seen).
ESPN_PROPS = ("https://sports.core.api.espn.com/v2/sports/football/leagues/nfl/events/{eid}/competitions/{eid}/"
              "odds/100/propBets?lang=en&region=us&limit=1000&page={page}")
ESPN_ROSTER = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{team}/roster"
ESPN_TEAMS = {"WAS": "WSH", "LA": "LAR"}  # nflverse -> ESPN
ESPN_OU = {"Total Passing Yards (incl. overtime)": "pass_yds", "Total Passing Touchdowns (incl. overtime)": "pass_tds",
           "Total Pass Completions (incl. overtime)": "pass_cmp", "Total Passing Attempts (incl. overtime)": "pass_att",
           "Total Passing Interceptions (incl. overtime)": "pass_int", "Total Rushing Yards (incl. overtime)": "rush_yds",
           "Total Carries (incl. overtime)": "rush_att", "Total Receiving Yards (incl. overtime)": "rec_yds",
           "Total Receptions (incl. overtime)": "rec", "Total Rushing Plus Receiving Yards (incl. overtime)": "rr_yds"}
CHECK_MAX_ODDS = 1.952  # only lines where DraftKings' usual over/under price (about -105 to -125) could be a bet
# ...and only stats whose lines DraftKings sets near even money (yards, attempts, completions). On low counts
# (1.5 receptions, 0.5 interceptions, 1.5 TDs) the line can't sit at the middle, so DraftKings' price is lopsided
# (e.g. -159 on an under 1.5 catches) and a 'bet at -137' lead would just mislead.
CHECK_STATS = {"pass_yds", "rush_yds", "rec_yds", "rr_yds", "pass_att", "pass_cmp"}


def _roster(team: str) -> dict:
    """{ESPN athlete id: name} for an NFL team (names only, cached 12 hours)."""
    key = f"espn:roster:{team}"
    hit = db.cache_get(key, 12)
    if hit is not None:
        return hit
    js = _get(ESPN_ROSTER.format(team=ESPN_TEAMS.get(team, team)), ttl=3600)
    out = {str(a["id"]): a.get("fullName") or a.get("displayName") for g in js.get("athletes") or []
           for a in g.get("items") or [] if a.get("id")}
    if out:
        db.cache_put(key, out)
    return out


def espn_lines(details: list, espn_games: list | None) -> tuple[list[dict], list[str]]:
    """DraftKings' over/under prop lines from ESPN (no prices) for this run's NFL games that haven't started."""
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    idx = {(e.get("home_name"), e.get("away_name")): e for e in espn_games or [] if e.get("comp") == "NFL"}
    out, errs = [], []
    for d in details:
        e = idx.get((d.get("home"), d.get("away"))) if d.get("sport") == "nfl" else None
        ko = _ko(d.get("kickoff"))
        if not e or not e.get("espn_id") or ko is None or ko <= now or e.get("state") not in (None, "pre"):
            continue
        try:
            items, page = [], 1
            while page <= 5:
                js = _get(ESPN_PROPS.format(eid=e["espn_id"], page=page), ttl=600)
                items += js.get("items") or []
                if page >= int(js.get("pageCount") or 1):
                    break
                page += 1
            who = {}
            for team in (d["home"], d["away"]):
                who.update({i: (n, team) for i, n in _roster(team).items()})
        except Exception as ex:
            errs.append(f"{d['away']} @ {d['home']}: {type(ex).__name__}: {ex}")
            continue
        seen = set()
        for it in items:
            stat = ESPN_OU.get((it.get("type") or {}).get("name") or "")
            m = re.search(r"/athletes/(\d+)", str((it.get("athlete") or {}).get("$ref") or ""))
            try:
                line = float(((it.get("current") or {}).get("target") or {}).get("value"))
            except (TypeError, ValueError):
                continue
            if not stat or not m or m.group(1) not in who or abs(line % 1 - 0.5) > 1e-9 or (m.group(1), stat) in seen:
                continue
            seen.add((m.group(1), stat))
            name, team = who[m.group(1)]
            out.append({"stat": stat, "kind": "ou", "player": name, "pn": norm(name), "team": team,
                        "home": d["home"], "away": d["away"], "kickoff": ko, "k": int(round(line + 0.5)), "line": line,
                        "updated": it.get("lastUpdated")})
    return out, errs


def price_checks(lines: list[dict], ladders: dict, cfg: dict, inj: dict, pm: dict | None = None, pj=None,
                 games: dict | None = None) -> list[dict]:
    """For each ESPN line and side, the DraftKings price at which every bet rule would pass ('need'), from the
    exchanges' chance for it (Kalshi's and Polymarket's, weighted as in evaluate); kept when DraftKings' usual
    over/under price could reach it. With the player simulation (pj, games: {(home, away): game}), a side it
    vetoes (VETO) is left out, as it would be with DraftKings' prices. One per player (the likeliest), at most
    per_game a game."""
    r, me, mx = rules(cfg), min_edge(cfg), mix()
    cands = []
    for o in lines:
        if o["stat"] not in CHECK_STATS:
            continue
        key = (o["home"], o["away"], o["stat"], o["pn"])
        lad, pl = ladders.get(key), (pm or {}).get(key)
        team = (lad or pl or {}).get("team")
        if r["skip_injured"] and (inj.get((o["team"], o["pn"])) or inj.get((team, o["pn"]))):
            continue
        for side in ("OVER", "UNDER") if r["overs"] else ("UNDER",):
            sk = _side(lad, o["k"], o["stat"], side, corrected)
            sp = _side(pl, o["k"], o["stat"], side, pm_corrected)
            if sk is None and sp is None:
                continue
            if sk and sp and abs(sk[1] - sp[1]) > mx["max_split"] + 1e-9:
                continue  # the exchanges disagree too much to trust either
            p_raw, p, p_lo = (mixed(sk[i] if sk else None, sp[i] if sp else None) for i in range(3))
            if p - r["min_prob_gap"] <= 0 or p_lo <= 0:
                continue
            need = max((1 + me) / p, 1 / p_lo + 1e-4, 1 / (p - r["min_prob_gap"]), r["min_odds"])
            if need > min(r["max_odds"], CHECK_MAX_ODDS):
                continue
            kref = {"x": o["k"], "ko": str(o["kickoff"])}
            if sk:
                kref.update({"s": lad["series"], "t": sk[3], "k": sk[4]})
            if sp:
                kref["pm"] = {"t": sp[3], "k": sp[4]}
            cands.append({**o, "side": side, "need": need, "p_raw": p_raw, "p_mkt": p, "p_lo": p_lo,
                          "p_kal": None if sk is None else sk[0], "p_poly": None if sp is None else sp[0], "kref": kref,
                          "kmedian": median(lad["steps"]) if lad else median(pl["steps"])})
    if pj is not None and games and cands:  # the simulation's veto, as for DraftKings' own prices
        add_sim(cands, games, pj)
        cands = [x for x in cands if not (x.get("p_sim") is not None and VETO[0] < x["p_sim"] - x["p_mkt"] <= VETO[1])]
    best = {}
    for x in cands:
        key = (x["home"], x["away"], x["pn"])
        if key not in best or x["need"] < best[key]["need"]:
            best[key] = x
    out, per = [], {}
    for x in sorted(best.values(), key=lambda x: x["need"]):
        g = (x["home"], x["away"])
        if per.get(g, 0) < r["per_game"]:
            per[g] = per.get(g, 0) + 1
            out.append(x)
    return out


def _dk_direct() -> tuple[list[dict], list[str]]:
    """Every DraftKings NFL player-prop price it lists for games that haven't started, as 'at least k' offers."""
    jobs = []
    for stat, (_, _, cat, ou, ms, _, _) in STATS.items():
        if ou:
            jobs.append((stat, "ou", cat, ou))
        if ms:
            jobs.append((stat, "td" if stat == "td" else "ms", cat, ms))

    def one(job):
        stat, kind, cat, sub = job
        try:
            return _parse_dk(_get(f"{DK_API}/leagues/{DK_NFL}/categories/{cat}/subcategories/{sub}"), stat, kind), None
        except Exception as e:
            return [], f"{STATS[stat][0]} ({kind}): {type(e).__name__}: {e}"
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    first, err = one(jobs[0])
    if err and "403" in err:  # DraftKings turns this computer away (it does GitHub's servers): don't keep asking
        return [], [err]
    out, errs = list(first), [err] if err else []
    with ThreadPoolExecutor(4) as ex:
        for rows, err in ex.map(one, jobs[1:]):
            out += rows
            if err:
                errs.append(err)
    return [r for r in out if r["kickoff"] is not None and r["kickoff"] > now], errs


def _split_teams(s: str):
    for i in (2, 3):
        a, h = s[:i], s[i:]
        if a in K_TEAMS and h in K_TEAMS:
            return a, h
    return None


def _kalshi_series(series: str) -> list[dict]:
    out, cur = [], ""
    for _ in range(20):
        js = _get(f"{KALSHI_API}/markets?series_ticker={series}&status=open&limit=1000" + (f"&cursor={cur}" if cur else ""))
        out += [{k: m.get(k) for k in ("ticker", "event_ticker", "yes_sub_title", "floor_strike", "yes_bid_dollars",
                                       "yes_ask_dollars")} for m in js.get("markets") or []]
        cur = js.get("cursor") or ""
        if not cur:
            break
    return out


def kalshi_ladders() -> tuple[dict, list[str]]:
    """{(home, away, stat, player): {'series', 'team', 'date', 'steps': {k: (bid, ask, ticker)}}} for every open
    Kalshi NFL player-prop market (k = 'at least k')."""
    def one(stat):
        try:
            return stat, _kalshi_series(STATS[stat][5]), None
        except Exception as e:
            return stat, [], f"{STATS[stat][5]}: {type(e).__name__}: {e}"
    out, errs = {}, []
    with ThreadPoolExecutor(4) as ex:
        for stat, ms, err in ex.map(one, STATS):
            if err:
                errs.append(err)
            for m in ms:
                code = str(m.get("event_ticker") or "").split("-", 1)[-1]   # 26DEC03KCLAR: date, away, home
                tm = _split_teams(code[7:])
                parts = str(m.get("ticker") or "").split("-")
                if not tm or len(parts) < 4 or m.get("floor_strike") is None:
                    continue
                a_k, h_k = tm
                pc = parts[2]
                team = max((t for t in (a_k, h_k) if pc.startswith(t)), key=len, default=None)
                name = str(m.get("yes_sub_title") or "").split(":")[0].strip()
                try:
                    b, a = float(m["yes_bid_dollars"]), float(m["yes_ask_dollars"])
                except (TypeError, ValueError, KeyError):
                    continue
                home, away = DK_CODES.get(h_k, h_k), DK_CODES.get(a_k, a_k)
                rec = out.setdefault((home, away, stat, norm(name)), {
                    "series": STATS[stat][5], "team": DK_CODES.get(team, team) if team else None, "name": name,
                    "date": code[:7], "steps": {}})
                rec["steps"][int(round(float(m["floor_strike"]) + 0.5))] = (b, a, m["ticker"])
    return out, errs


def pm_ladders() -> tuple[dict, list[str]]:
    """Polymarket US's NFL prop ladders, keyed like Kalshi's ((home, away, stat, normalised name)); ({}, [why]) when
    they can't be read (they never stop a run)."""
    try:
        from . import polymarket as PM
        raw, errs = PM.prop_ladders()
    except Exception as e:
        return {}, [f"Polymarket props: {type(e).__name__}: {e}"]
    out = {}
    for (h, a, stat, name), v in raw.items():
        out[(h, a, stat, norm(name))] = v
    return out, errs


def pm_offers(pm: dict) -> list[dict]:
    """Polymarket's prop prices as places to bet, like DraftKings' offers: each tight step k gives OVER ('k or more',
    Yes at the ask) and UNDER ('k - 1 or fewer', No at 1 - bid), the taker fee included in the odds. They're
    checked against Kalshi's ladder (the other exchange), never against Polymarket's own price."""
    from .polymarket import buy_odds
    out = []
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    for (h, a, stat, pn), lad in pm.items():
        if lad.get("kickoff") is None or pd.Timestamp(lad["kickoff"]) <= now:
            continue  # started (or unknown): Polymarket trades props during the game, and those aren't pre-game prices
        for k, (b, ask, slug) in lad["steps"].items():
            if not (0 < b <= ask < 1) or ask - b > MAX_GAP + 1e-9:
                continue
            for side, price in (("OVER", ask), ("UNDER", 1 - b)):
                odds = buy_odds(price, lad["fee"])
                if odds and 1.15 <= odds <= 8.0:  # outside this they say nothing a bet could use
                    out.append({"stat": stat, "kind": "td" if stat == "td" else "ms", "player": lad["name"], "pn": pn,
                                "team": lad["team"], "home": h, "away": a, "kickoff": lad["kickoff"], "k": int(k),
                                "side": side, "line": int(k) - 0.5, "odds": float(odds), "book": "polymarket_buy"})
    return out


# ------------------------------------------------------------------------------------------------ Kalshi's over bias
# Kalshi's prop prices this season were accurate overall (45,413 settled markets, Brier 0.150 vs 0.211 for no
# skill), but its 'yes' side - the over - was too dear: from mid-October every week's 25-75% markets came in 1 to
# 3 points below their price (retail buys overs). A correction fitted on the weeks before each week, weighted to
# recent ones, roughly halved that miss on the weeks it hadn't seen. So a prop's edge must hold against BOTH
# Kalshi's own price and the corrected one: overs must beat the price after the bias is taken out, unders get no
# credit for it. The correction refits itself weekly from newly settled games (the season so far ships in
# prop_calib_seed.json).
SEED = Path(__file__).with_name("prop_calib_seed.json")
CALIB_HL = 8.0     # weeks: half-life of the weights (the bias drifted through the season)
CALIB_DAYS = 6.5   # refit at most this often (a refit reads only the games settled since the last one)
CALIB_BOUNDS = {"a": (-0.25, 0.10), "b": (0.85, 1.10)}
CALIB_MIN_N = 5000
_RECAL: dict = {}


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _inv(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def recal() -> tuple[float, float]:
    """(a, b): the fair chance of 'yes' = 1 / (1 + exp(-(a + b * logit(Kalshi's price)))). (0, 1) = no change."""
    if "ab" not in _RECAL:
        hit = db.cache_get("props:recal", 24 * 365)
        if hit and "a" in hit:
            _RECAL["ab"] = (float(hit["a"]), float(hit["b"]))
        else:
            t = _tuned().get("kalshi_recal") or {}
            _RECAL["ab"] = (float(t.get("a", 0.0)), float(t.get("b", 1.0)))
    return _RECAL["ab"]


def corrected(p_yes: float) -> float:
    a, b = recal()
    return _inv(a + b * _logit(p_yes))


def _tuned() -> dict:
    try:
        return json.loads(Path(__file__).with_name("tuned.json").read_text()).get("props", {})
    except (OSError, ValueError):
        return {}


def _week(day: pd.Timestamp) -> str:
    """NFL week label: the Tuesday it starts on."""
    return (day - pd.Timedelta(days=(day.dayofweek - 1) % 7)).strftime("%Y-%m-%d")


def _fit(cells: list, hl: float = CALIB_HL) -> tuple[float, float, int]:
    """Weighted logistic fit of yes ~ a + b * logit(mid) over (week, mid, n, yes) cells, recent weeks weighted up."""
    import numpy as np
    c = pd.DataFrame(cells, columns=["wk", "mid", "n", "yes"])
    c = c[(c["mid"] > 0) & (c["mid"] < 1)]
    if c.empty:
        return 0.0, 1.0, 0
    wk = pd.to_datetime(c["wk"])
    w = 0.5 ** ((wk.max() - wk).dt.days.values / 7.0 / hl)
    x = np.log(c["mid"].values / (1 - c["mid"].values))
    n, yes = c["n"].values * w, c["yes"].values * w
    a, b = 0.0, 1.0
    for _ in range(60):
        p = 1 / (1 + np.exp(-(a + b * x)))
        g = np.array([np.sum(yes - n * p), np.sum((yes - n * p) * x)])
        ww = n * p * (1 - p)
        H = np.array([[ww.sum(), (ww * x).sum()], [(ww * x).sum(), (ww * x * x).sum()]]) + 1e-9 * np.eye(2)
        s = np.linalg.solve(H, g)
        a, b = a + s[0], b + s[1]
        if np.abs(s).max() < 1e-10:
            break
    return float(a), float(b), int(c["n"].sum())


def _kickoffs() -> dict:
    """{(ET date 'YYYY-MM-DD', away, home): kickoff UTC} from nflverse's schedule (the run's cached copy)."""
    from .nfl import DATA_DIR
    try:
        g = pd.read_csv(DATA_DIR / "games.csv", usecols=["gameday", "gametime", "away_team", "home_team", "season"])
    except (OSError, ValueError):
        return {}
    g = g[g["season"] >= pd.Timestamp.now().year - 1]
    out = {}
    for r in g.itertuples():
        try:
            t = pd.Timestamp(f"{r.gameday} {r.gametime}").tz_localize("America/New_York").tz_convert("UTC")
        except Exception:
            continue
        out[(str(r.gameday)[:10], r.away_team, r.home_team)] = t
    return out


def _new_cells(done: set, since: str) -> tuple[list, list]:
    """(cells, event codes read) for games settled since `since` that aren't in `done` yet: each market's last
    bid/ask before kickoff (tight quotes only) and whether it settled yes."""
    t0 = int((pd.Timestamp(since) - pd.Timedelta(days=3)).tz_localize("UTC").timestamp())
    cutoff = pd.Timestamp.now().normalize() - pd.Timedelta(days=2)  # give every market of a game time to settle
    ko = _kickoffs()
    ev = {}
    for stat in STATS:
        cur = ""
        for _ in range(30):
            js = _get(f"{KALSHI_API}/markets?series_ticker={STATS[stat][5]}&status=settled&min_close_ts={t0}"
                      f"&limit=1000" + (f"&cursor={cur}" if cur else ""), ttl=3600)
            for m in js.get("markets") or []:
                code = str(m.get("event_ticker") or "").split("-", 1)[-1]
                if m.get("result") in ("yes", "no") and code not in done:
                    ev.setdefault((STATS[stat][5], code), {})[m["ticker"]] = m["result"] == "yes"
            cur = js.get("cursor") or ""
            if not cur:
                break
    cells, read = {}, set()
    for (series, code), res in ev.items():
        try:
            day = pd.to_datetime(code[:7], format="%y%b%d")
        except ValueError:
            read.add(code)
            continue
        tm = _split_teams(code[7:])
        if day > cutoff:
            continue
        k = ko.get((day.strftime("%Y-%m-%d"), *(DK_CODES.get(t, t) for t in tm))) if tm else None
        if k is None:
            read.add(code)
            continue
        end = int(k.timestamp())
        try:
            js = _get(f"{KALSHI_API}/series/{series}/events/{series}-{code}/candlesticks?start_ts={end - 3 * 3600}"
                      f"&end_ts={end}&period_interval=60", ttl=3600)
        except Exception:
            continue  # tried again on the next refit
        read.add(code)
        for tk, cs in zip(js.get("market_tickers") or [], js.get("market_candlesticks") or []):
            if tk not in res:
                continue
            for c in reversed(cs or []):
                if int(c.get("end_period_ts") or 0) > end:
                    continue
                try:
                    b, a = float(c["yes_bid"]["close_dollars"]), float(c["yes_ask"]["close_dollars"])
                except (KeyError, TypeError, ValueError):
                    break
                if 0 < b <= a < 1 and a - b <= MAX_GAP + 1e-9:
                    key = (_week(day), round((a + b) / 2, 3))
                    n, y = cells.get(key, (0, 0))
                    cells[key] = (n + 1, y + int(res[tk]))
                break
    return [[w, m, n, y] for (w, m), (n, y) in cells.items()], sorted(read)


def recalibrate(force: bool = False) -> str:
    """Refit the over-bias correction (at most every CALIB_DAYS): the season seed plus every game settled since.
    Returns a note for the run ('' when it wasn't due)."""
    hit = db.cache_get("props:recal", 24 * 365)
    if hit and not force and time.time() - float(hit.get("at", 0)) < CALIB_DAYS * 86400:
        return ""
    try:
        seed = json.loads(SEED.read_text())
    except (OSError, ValueError):
        seed = {"events": [], "cells": [], "through": "2026-09-01"}
    with db.connect() as con:
        con.execute("CREATE TABLE IF NOT EXISTS prop_calib (wk TEXT, mid REAL, n INTEGER, yes INTEGER)")
        con.execute("CREATE TABLE IF NOT EXISTS prop_calib_events (code TEXT PRIMARY KEY, added TEXT)")
        done = {r[0] for r in con.execute("SELECT code FROM prop_calib_events")} | set(seed["events"])
        extra = [list(r) for r in con.execute("SELECT wk, mid, n, yes FROM prop_calib")]
    try:
        new, read = _new_cells(done, seed["through"])
    except Exception as e:
        new, read = [], []
        print(f"  ! props correction: Kalshi's settled markets didn't load ({e})")
    if new or read:
        with db.connect() as con:
            con.executemany("INSERT INTO prop_calib VALUES (?,?,?,?)", new)
            con.executemany("INSERT OR IGNORE INTO prop_calib_events VALUES (?,?)", [(c, db.now()) for c in read])
    a, b, n = _fit(seed["cells"] + extra + new)
    ok = (n >= CALIB_MIN_N and CALIB_BOUNDS["a"][0] <= a <= CALIB_BOUNDS["a"][1]
          and CALIB_BOUNDS["b"][0] <= b <= CALIB_BOUNDS["b"][1])
    if not ok:
        a, b = recal()  # keep the last good one
    db.cache_put("props:recal", {"a": a, "b": b, "n": n, "at": time.time(), "ok": ok,
                                 "games": len(done | set(read)), "new_games": len(read)})
    _RECAL["ab"] = (a, b)
    return (f"Player props: Kalshi's over bias refitted on {n:,} settled markets ({len(read)} new games): "
            f"a 50% over is really {corrected(0.5):.1%}" + ("" if ok else " (outside the safe range: kept the last fit)"))


def at_least(steps: dict, k: int, max_step: int):
    """Kalshi's chance the player gets at least k: (mid, bid, ask, tickers, steps used) or None. Only tight quotes
    are used; between two steps the chance is read on the log-odds scale."""
    ok = {x: v for x, v in steps.items() if 0 < v[0] <= v[1] < 1 and v[1] - v[0] <= MAX_GAP + 1e-9}
    if k in ok:
        b, a, t = ok[k]
        return (b + a) / 2, b, a, [t], [k]
    lo, hi = [x for x in ok if x < k], [x for x in ok if x > k]
    if not lo or not hi:
        return None
    k1, k2 = max(lo), min(hi)
    if k2 - k1 > max_step:
        return None
    (b1, a1, t1), (b2, a2, t2) = ok[k1], ok[k2]
    if (b2 + a2) > (b1 + a1):  # a higher step priced above a lower one: the ladder is out of date
        return None
    w = (k - k1) / (k2 - k1)
    f = lambda p, q: _inv((1 - w) * _logit(p) + w * _logit(q))
    return f((b1 + a1) / 2, (b2 + a2) / 2), f(b1, b2), f(a1, a2), [t1, t2], [k1, k2]


def median(steps: dict):
    """Where Kalshi's ladder crosses 50% (its median for the stat), or None."""
    pts = sorted((k, (b + a) / 2) for k, (b, a, _) in steps.items() if 0 < b <= a < 1 and a - b <= MAX_GAP + 1e-9)
    for (k1, p1), (k2, p2) in zip(pts, pts[1:]):
        if p1 >= 0.5 >= p2 and p1 > p2:
            return k1 + (k2 - k1) * (p1 - 0.5) / (p1 - p2) - 0.5
    return None


def injured(raw: dict | None) -> dict:
    """{(team, player): status} from ESPN's injury report (QBs included), for statuses that count."""
    out = {}
    for team, rows in (raw or {}).items():
        for r in rows or []:
            st = str(r.get("status") or "").strip()
            if st.lower() not in OK_STATUS:
                out[(team, norm(r.get("player")))] = st
    return out


def pm_corrected(p_yes: float) -> float:
    """Polymarket's over bias taken out of a 'yes' chance: its own fit in tuned.json (props.polymarket_recal) if
    there is one, else Kalshi's. Tested Dec 1 2026 on 5,305 settled Polymarket NFL props (96 games, its last
    tight price before kickoff): about calibrated overall (25-75% prices: overs -0.4 pts, s.e. 0.9) but drifting
    like Kalshi's (Sep +0.9, Oct +0.1, Nov -1.4). On November, unseen, Kalshi's correction made it more accurate
    (log-loss 0.51678 -> 0.51602; the miss -1.4 -> +0.3 pts) while a fit on Polymarket's own Sep-Oct didn't
    (0.51718), so Kalshi's correction is used and no Polymarket fit is stored."""
    if "pm" not in _RECAL:
        fit = _tuned().get("polymarket_recal") or {}
        _RECAL["pm"] = (float(fit["a"]), float(fit["b"])) if "a" in fit and "b" in fit else None
    if _RECAL["pm"] is None:
        return corrected(p_yes)
    a, b = _RECAL["pm"]
    return _inv(a + b * _logit(p_yes))


# How the two exchanges' prop prices combine (tuned.json props.mix, tuned Dec 1 2026 on 3,670 settled props priced
# on both): Kalshi's weight when both price a prop (50/50 predicted best on unseen weeks), and the widest
# disagreement accepted (beyond 4-5 points the mixed price was well off: one of them is usually out of date).
PROP_MIX = {"w_kalshi": 0.5, "max_split": 0.05}


def mix() -> dict:
    if "mix" not in _RECAL:
        t = _tuned().get("mix") or {}
        _RECAL["mix"] = {**PROP_MIX, **{k: float(v) for k, v in t.items() if k in PROP_MIX}}
    return _RECAL["mix"]


def mixed(k_val, p_val):
    """Kalshi's and Polymarket's values for the same thing, weighted by mix() (either alone when only one has it)."""
    if k_val is None or p_val is None:
        return p_val if k_val is None else k_val
    w = mix()["w_kalshi"]
    return w * k_val + (1 - w) * p_val


def _side(lad: dict | None, k: int, stat: str, side: str, corr):
    """One exchange's chance for a prop side: (its own price, the value used: over bias out for overs and no credit
    for it on unders, the same at the worse side of its bid/ask, its markets, the steps read), or None."""
    got = at_least(lad["steps"], k, STATS[stat][6]) if lad else None
    if not got:
        return None
    mid, b, a, tks, ks = got
    if side == "OVER":
        return mid, min(mid, corr(mid)), min(b, corr(b)), tks, ks
    return 1 - mid, min(1 - mid, 1 - corr(mid)), min(1 - a, 1 - corr(a)), tks, ks


def evaluate(offers: list[dict], ladders: dict, cfg: dict, inj: dict, pm: dict | None = None) -> list[dict]:
    """Offers priced by the exchanges (Kalshi's ladders, and Polymarket's `pm`), with their chance for the side
    (p_raw: their own prices; p_mkt: the value used, over bias out for overs and no credit for it on unders; p_lo:
    the same at the worse side of the bid/ask), each weighted by mix() when both price it, the edges, and why each
    can't be a recommended bet ('' when it can). A Polymarket price is checked against Kalshi alone (never its own
    price); a DraftKings price against whichever exchanges price it."""
    r, me, mx = rules(cfg), min_edge(cfg), mix()
    out = []
    for o in offers:
        key = (o["home"], o["away"], o["stat"], o["pn"])
        lad = ladders.get(key)
        sk = _side(lad, o["k"], o["stat"], o["side"], corrected)
        pl = None if o.get("book") == "polymarket_buy" or not pm else pm.get(key)
        sp = _side(pl, o["k"], o["stat"], o["side"], pm_corrected)
        if sk is None and sp is None:
            continue
        if sk and sp:
            w = mx["w_kalshi"]
            p_raw, p, p_lo = (w * sk[i] + (1 - w) * sp[i] for i in range(3))
        else:
            p_raw, p, p_lo = (sk or sp)[:3]
        split = abs(sk[1] - sp[1]) if sk and sp else None
        kref = {"x": o["k"], "ko": str(o["kickoff"])}
        if sk:
            kref.update({"s": lad["series"], "t": sk[3], "k": sk[4]})
        if sp:
            kref["pm"] = {"t": sp[3], "k": sp[4]}
        x = {**o, "p_raw": p_raw, "p_mkt": p, "p_lo": p_lo, "edge_mkt": p * o["odds"] - 1,
             "edge_lo": p_lo * o["odds"] - 1, "p_kal": None if sk is None else sk[0],
             "p_poly": None if sp is None else sp[0], "split": split, "kref": kref,
             "kmedian": median(lad["steps"]) if lad else median(pl["steps"])}
        st = inj.get((o["team"], o["pn"])) or inj.get(((lad or pl or {}).get("team"), o["pn"]))
        x["inj"] = st or ""  # his injury-report status, if any (the bet sheet's rule list)
        gap = p - 1 / o["odds"]
        if x["edge_mkt"] < me:
            x["block"] = "below your minimum edge"
        elif o["side"] == "OVER" and not r["overs"]:
            x["block"] = OVERS_PAUSED
        elif split is not None and split > mx["max_split"] + 1e-9:
            x["block"] = (f"Kalshi ({sk[1]:.0%}) and Polymarket ({sp[1]:.0%}) disagree by {100 * split:.0f} points: "
                          "one of them is probably out of date")
        elif x["edge_lo"] <= 0:
            x["block"] = "the edge disappears at the worse side of the exchanges' bid/ask"
        elif x["edge_mkt"] > r["max_edge"]:
            x["block"] = (f"an edge over {r['max_edge']:.0%} on a prop is almost always a stale or mismatched price, "
                          "not a real one")
        elif o["odds"] > r["max_odds"] + 1e-9:
            x["block"] = f"longshot price (longer than {O.to_american(r['max_odds'])})"
        elif o["odds"] < r["min_odds"] - 1e-9:
            x["block"] = f"price shorter than {O.to_american(r['min_odds'])}: little to win for the risk"
        elif gap < r["min_prob_gap"]:
            x["block"] = f"its chance is only {100 * gap:.1f} points above the price's break-even, too thin to trust"
        elif st and r["skip_injured"]:
            x["block"] = f"{o['player']} is on the injury report ({st}): his prices move on news"
        else:
            x["block"] = ""
        out.append(x)
    return out


def rule_list(x: dict, cfg: dict) -> list[tuple[bool, str]]:
    """evaluate()'s rules one by one with this prop's numbers, plus the simulation's veto, for its bet sheet:
    [(passed, text)]. x: a priced prop (a game's props row or a recommended prop). Display only: evaluate()
    decides (keep the two in step)."""
    r, me, mx = rules(cfg), min_edge(cfg), mix()
    try:
        odds, p = float(x["odds"]), float(x["p_mkt"])
    except (KeyError, TypeError, ValueError):
        return []
    e = x.get("edge_mkt", x.get("edge"))
    out = [(e is not None and e >= me, f"Edge {e:+.1%} against the exchanges' price (your minimum {me:.0%})")]
    if not r["overs"]:
        out.append((x.get("side") != "OVER", "An under: prop overs are paused (they went 6-19 while unders went "
                                             "55-51)"))
    sp = x.get("split")
    if sp is not None:
        out.append((sp <= mx["max_split"] + 1e-9, f"Kalshi and Polymarket agree: {100 * sp:.0f} points apart (at most "
                                                  f"{100 * mx['max_split']:.0f})"))
    lo = x.get("edge_lo")
    if lo is not None:
        out.append((lo > 0, f"Still {lo:+.1%} at the worse side of the exchanges' bid/ask"))
    if e is not None:
        out.append((e <= r["max_edge"], f"Not a suspiciously big edge (over {r['max_edge']:.0%} is usually a stale "
                                        "price)"))
    out.append((r["min_odds"] - 1e-9 <= odds <= r["max_odds"] + 1e-9,
                f"Priced {O.to_american(odds)}: between {O.to_american(r['min_odds'])} and "
                f"{O.to_american(r['max_odds'])}"))
    gap = p - 1 / odds
    out.append((gap >= r["min_prob_gap"], f"Its chance is {abs(100 * gap):.1f} points {'above' if gap >= 0 else 'below'} "
                                          f"what the price needs (at least {100 * r['min_prob_gap']:.0f} above)"))
    if r["skip_injured"] and "inj" in x:
        st = x.get("inj") or ""
        out.append((not st, f"{x.get('player') or 'He'} " + (f"is on the injury report ({st})" if st else
                                                              "wasn't on the injury report")))
    ps = x.get("p_sim")
    if ps is not None:
        g = ps - p
        out.append((not (VETO[0] < g <= VETO[1]), f"The simulation doesn't veto it: it gives {ps:.0%} (a veto is 5 "
                                                  "to 15 points under the exchanges)"))
    return out


# The player simulation (playersim.py) as a veto: tested on 43,908 settled Kalshi props this season (each player's
# earlier games + the game's closing line), blending it in didn't improve on Kalshi's price at all (log-loss 0.45763
# -> 0.45760 on weeks 9-13), but when it gave a side 5 to 15 points less than Kalshi, that side came in about 2 points
# below Kalshi's price (weeks 1-8: -2.2, weeks 9+: -2.6; bigger disagreements showed nothing: missing news). So it can
# veto a prop in that band, never create one.
VETO = (-0.15, -0.05)


_PJ: dict = {"t": 0.0, "pj": None, "dir": None}


def projector():
    """The player simulation's data for this run (None, with the reason, when it can't load). Kept for an hour, so
    the run's later uses (engine: the players' seasons for games carried over from kickoff) don't load it again;
    its stats file is only refreshed every 12 hours anyway."""
    import time
    from . import playersim as PS
    if _PJ["pj"] is not None and _PJ["dir"] == str(PS.DATA_DIR) and time.time() - _PJ["t"] < 3600:
        return _PJ["pj"], ""
    try:
        pj = PS.Projector()
    except Exception as e:
        return None, f"Player props: the simulation didn't run ({type(e).__name__}: {e})"
    _PJ.update(t=time.time(), pj=pj, dir=str(PS.DATA_DIR))
    return pj, ""


STAT_ORDER = ["pass_yds", "pass_att", "pass_cmp", "pass_tds", "pass_int", "rush_yds", "rush_att", "rec", "rec_yds",
              "rr_yds", "td"]
POS_ORDER = {"QB": 0, "RB": 1, "FB": 1, "WR": 2, "TE": 3}


def sim_lines(rows: list[dict], games: dict, ladders: dict, pj, pm: dict | None = None) -> int:
    """Each game's simulated player lines (d['sim_lines']): for every over/under line DraftKings lists (and anytime
    TDs), how often the player went over it in the simulated games, his average there, and Kalshi's chance (and
    Polymarket's, raw, when `pm` prices it)."""
    from . import playersim as PS
    if pj is None:
        return 0
    want, price = {}, {}
    for o in rows:
        key = (o["home"], o["away"], o["pn"], o["team"], o["stat"])
        if o.get("kind") == "ou" or (o.get("kind") == "td" and o.get("k") == 1):
            want.setdefault(key, {}).setdefault(o["k"], o)
            if o.get("odds"):  # DraftKings' price on each side of the line (none when only ESPN's lines were seen)
                price.setdefault(key + (o["k"],), {})[o.get("side", "OVER")] = float(o["odds"])
    out = {}
    for (h, a, pn, team, stat), ks in want.items():
        d = games.get((h, a))
        if d is None or d.get("mu_fair") is None or d.get("tau_fair") is None or team not in (h, a):
            continue
        pts = PS.team_points(float(d["mu_fair"]), float(d["tau_fair"]), team == h)
        opp = a if team == h else h
        import zlib
        got = pj.chances(pn, team, stat, sorted(ks), pts, seed=zlib.crc32(f"{h}|{a}|{pn}|{stat}".encode()), opp=opp)
        if got is None:
            continue
        ch, mean, games_seen, med = got
        hist = pj.player(pn, team)
        pos = str(hist["position"].iloc[-1]) if hist is not None and len(hist) else ""
        ctx = pj.context(pn, team, stat, opp)
        lad = ladders.get((h, a, stat, pn))
        pml = (pm or {}).get((h, a, stat, pn))
        for k, o in ks.items():
            kal = at_least(lad["steps"], k, STATS[stat][6]) if lad else None
            pmk = at_least(pml["steps"], k, STATS[stat][6]) if pml else None
            pr = price.get((h, a, pn, team, stat, k), {})
            out.setdefault((h, a), []).append({
                "player": o["player"], "team": team, "pos": pos, "stat": stat, "line": k - 0.5, "k": k,
                "kind": o.get("kind"), "p_over": ch.get(k), "mean": mean, "median": med, "games": games_seen,
                "kalshi": kal[0] if kal else None, "poly": pmk[0] if pmk else None,
                "over_odds": pr.get("OVER"), "under_odds": pr.get("UNDER"), "ctx": ctx})
    n = 0
    for (h, a), xs in out.items():
        xs.sort(key=lambda x: (x["team"] != a, POS_ORDER.get(x["pos"], 4), x["player"],
                               STAT_ORDER.index(x["stat"]) if x["stat"] in STAT_ORDER else 99, x["k"]))
        games[(h, a)]["sim_lines"] = xs
        n += len(xs)
    return n


def add_sim(ev: list[dict], games: dict, pj=None) -> str:
    """The simulation's chance for each offer in the price window (x['p_sim'], his typical game x['sim_mean']),
    using the game's blended margin and total for his team's expected points and the opposing defense, plus what the
    card shows beside it (x['ctx']: his last 5 games, the matchup). Returns a note ('' if fine)."""
    from . import playersim as PS
    if pj is None:
        pj, note = projector()
        if pj is None:
            return note
    groups = {}
    for x in ev:
        if x["stat"] in PS.COLS or x["stat"] in ("rr_yds", "td"):
            groups.setdefault((x["home"], x["away"], x["pn"], x["team"], x["stat"]), []).append(x)
    for (h, a, pn, team, stat), xs in groups.items():
        d = games.get((h, a))
        if d is None or d.get("mu_fair") is None or d.get("tau_fair") is None or team not in (h, a):
            continue
        pts = PS.team_points(float(d["mu_fair"]), float(d["tau_fair"]), team == h)
        opp = a if team == h else h
        import zlib
        got = pj.chances(pn, team, stat, sorted({x["k"] for x in xs}), pts,
                         seed=zlib.crc32(f"{h}|{a}|{pn}|{stat}".encode()), opp=opp)
        ctx = pj.context(pn, team, stat, opp)
        for x in xs:
            x["ctx"] = ctx
        if got is None:
            continue
        ch, mean, _, med = got
        for x in xs:
            p = ch.get(x["k"])
            if p is not None:
                x["p_sim"] = p if x["side"] == "OVER" else 1 - p
                x["sim_mean"], x["sim_median"] = mean, med
    return ""


def describe(p: dict) -> str:
    """'Bryce Young over 233.5 passing yards', 'Jalen Coker 40+ receiving yards', 'Bucky Irving anytime TD'."""
    player, stat, side, kind = split_selection(p.get("selection")) if "player" not in p else (
        p["player"], p["stat"], p["side"], p.get("kind"))
    lab = STATS.get(stat, (stat,))[0]
    line = p.get("line")
    k = int(round(float(line) + 0.5)) if line is not None and pd.notna(line) else None
    if stat == "td":
        return f"{player} anytime TD" if k == 1 and side == "OVER" else (
            f"{player} {k}+ TDs" if side == "OVER" else f"{player} under {line:g} TDs")
    if kind == "ms" and side == "OVER":
        return f"{player} {k}+ {lab}"
    return f"{player} {side.lower()} {line:g} {lab}"


def selection(o: dict) -> str:
    return f"{o['player']}|{o['stat']}|{o['side']}|{o['kind']}"


def split_selection(s) -> tuple:
    parts = (str(s or "").split("|") + ["", "", "", ""])[:4]
    return parts[0], parts[1], parts[2] or "OVER", parts[3] or "ou"


def _ord(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _rank(rank: int, of: int, short: bool = False) -> str:
    """'the 6th-most in the NFL', 'the least in the NFL' (short: '6th-most', 'least')."""
    if rank <= (of + 1) / 2:
        r = "most" if rank == 1 else f"{_ord(rank)}-most"
    else:
        r = "least" if of - rank + 1 == 1 else f"{_ord(of - rank + 1)}-least"
    if short:
        return r
    return "the " + r + (" in the NFL" if of >= 32 else f" of {of} defenses so far")


PG_SHORT = {"QB": "QBs", "RB": "RBs", "WR": "WRs", "TE": "TEs"}


def context_text(ctx, stat: str, line=None, short: bool = False) -> str:
    """A prop's context (playersim.Projector.context): his last 5 games in the stat and what the opposing defense
    has allowed his position. Sentences for a bet card's 'Why'; short=True for the props board. Context only: on
    11,101 settled props neither added anything to the exchanges' price (README)."""
    from .playersim import PG_NAME
    if not ctx:
        return ""
    lab = STATS.get(stat, (stat,))[0]
    log, parts = ctx.get("log") or [], []
    if log:
        vals = ", ".join(str(v) for v in log)
        if short:
            parts.append(f"Last {len(log)}: {vals}" + (" TDs" if stat == "td" else ""))
        elif stat == "td":
            parts.append(f"He scored in {sum(v >= 1 for v in log)} of his last {len(log)} games ({vals} touchdowns, "
                         "newest first).")
        else:
            k = None if line is None else int(round(float(line) + 0.5))
            over = f"; over {float(line):g} in {sum(v >= k for v in log)}" if k is not None else ""
            parts.append(f"His last {len(log)} games, newest first: {vals} {lab}{over}.")
    f, pg = ctx.get("f"), ctx.get("pg")
    if f is not None and pg in PG_NAME and ctx.get("rank") and ctx.get("of"):
        pct = int(round((f - 1) * 100))
        if short:
            parts.append(f"{ctx['opp']} vs {PG_SHORT[pg]}: {pct:+d}% ({_rank(ctx['rank'], ctx['of'], True)})")
        else:
            how = (f"about what those offenses usually get in {lab}" if abs(pct) < 3 else
                   f"{abs(pct)}% {'more' if pct > 0 else 'fewer'} {lab} than those offenses usually get")
            parts.append(f"{ctx['opp']}'s defense has allowed {PG_NAME[pg]} {how}, "
                         f"{_rank(ctx['rank'], ctx['of'])} this season.")
    return (" · " if short else " ").join(parts)


def why(p: dict) -> str:
    """One plain sentence for a prop bet card."""
    try:
        need = 1 / p["odds"]
        kp, raw, lo = p.get("p_mkt", p.get("model_prob")), p.get("p_raw"), p.get("p_lo")
        kr = p.get("kref") or {}
        kr = json.loads(kr) if isinstance(kr, str) else kr
        ks = kr.get("k") or []
        read = (" (read between its " + " and ".join(f"{x}+" for x in ks) + " prices)") if len(ks) == 2 else ""
        bias = (f", {kp:.1%} after taking out the over bias" if raw is not None and raw - kp > 0.0005 else "")
        med = p.get("kmedian")
        stat = STATS.get(p.get("stat"), ("",))[0]
        med_txt = (f" The exchanges' prices put his median near {med:.0f} {stat}." if med is not None
                   and p.get("stat") != "td" else "")
        worse = f"; still {lo:.1%} at the worse side of the bid/ask" if lo is not None else ""
        src = p.get("src") or ""
        pmv = p.get("book") == "polymarket_buy"
        seen = (f" DraftKings' price was {src}: check it's still {O.to_american(p['odds'])} or better."
                if src and src not in ("DraftKings", "Polymarket") and not pmv else "")
        mid = p.get("sim_median") if p.get("sim_median") is not None else p.get("sim_mean")
        sim = (f" The simulation gives it {p['p_sim']:.0%}" + (f" (his middle game here: {mid:.0f} {stat})"
                                                               if mid is not None and p.get("stat") != "td" else "") + "."
               if p.get("p_sim") is not None else "")
        pk, pp = p.get("p_kal"), p.get("p_poly")
        if pk is None and pp is None:  # a prop logged before Polymarket was read: Kalshi's price alone
            pk = raw if raw is not None else kp
        if pk is not None and pp is not None:
            w = mix()["w_kalshi"]
            src_txt = (f"Kalshi prices this at {pk:.1%}{read} and Polymarket at {pp:.1%}; weighted "
                       f"{w:.0%} / {1 - w:.0%}")
        elif pk is not None:
            src_txt = f"Kalshi prices this at {pk:.1%}{read}"
        else:
            src_txt = f"Polymarket prices this at {pp:.1%}{read}"
        venue = "Polymarket's" if pmv else "DraftKings'"
        fee = " (its fee included)" if pmv else ""
        ctx = context_text(p.get("ctx"), p.get("stat"), p.get("line"))
        return (f"{src_txt}{bias}{worse}. {venue} {O.to_american(p['odds'])}{fee} needs {need:.1%}: edge "
                f"{p['edge']:+.1%}.{med_txt}{sim}{seen}" + (f" {ctx}" if ctx else ""))
    except Exception:
        return ""


def attach_history(games: dict, pj) -> int:
    """Each NFL game's players' season so far (d['phist']: {player: playersim history plus 'team'}) for the prop
    sheets: the players on its props board, its props and price checks, and the props already tracked on it.
    Returns how many players got one. Never breaks a run."""
    if pj is None:
        return 0
    try:
        logged = _logged_props()
    except Exception:
        logged = {}
    n = 0
    for (h, a), d in games.items():
        try:
            names = {}
            for x in (d.get("sim_lines") or []) + (d.get("props") or []) + (d.get("prop_checks") or []):
                if x.get("player") and x.get("team") in (h, a):
                    names.setdefault(x["player"], x["team"])
            gd = pd.Timestamp(d["date"]).strftime("%Y-%m-%d")
            for s in logged.get((gd, h, a), {}).values():
                names.setdefault(split_selection(s)[0], None)
            out = {}
            for nm, team in names.items():
                pn = norm(nm)
                for t in [team] if team else [h, a]:  # a tracked prop has no team: whichever side he plays for
                    hist = pj.history(pn, t) if pj._by.get((pn, t)) is not None or team else {}
                    if hist:
                        out[nm] = {**hist, "team": t}
                        break
            if out:
                d["phist"] = out
                n += len(out)
        except Exception as e:
            print(f"  ! player history for {a} @ {h}: {e}")
    return n


# ------------------------------------------------------------------------------------------------ the run step
def nfl_props(details: list, cfg: dict, raw_injuries: dict | None = None, games=None) -> tuple[list, list[str]]:
    """Price every NFL player prop DraftKings lists against Kalshi. Adds each game's props to its detail record
    (d['props'], best edges first), logs the prices, and returns (recommended prop bets, notes)."""
    if not enabled(cfg):
        return [], []
    from . import slate
    offers, e1, src = dk_offers()
    pm, e_pm = pm_ladders()  # Polymarket US: a second check on DraftKings' prices, and a place to bet (PC on or off)
    pmo = pm_offers(pm)
    notes = []
    if not offers:
        if e1 and "403" in e1[0]:
            why_not = e1[-1] if len(e1) > 1 else "your PC hasn't sent any prices yet"
            notes = [f"Player props: DraftKings' prices not priced on this run. DraftKings' prop feed turns GitHub's "
                     f"servers away, and {why_not} (it sends them every 20 minutes while it's on)."]
        else:
            notes = [f"Player props: DraftKings listed none on this run" + (f" ({e1[0]})" if e1 else "")]
        try:  # no DraftKings prices: price checks from its lines on ESPN instead
            lines, e3 = espn_lines(details, games)
            ladders, _ = kalshi_ladders()
            pj, sim_note = projector()  # the simulated player lines (and the veto) work from the lines alone
            byg_ = {(d["home"], d["away"]): d for d in details if d.get("sport") == "nfl"}
            checks = price_checks(lines, ladders, cfg, injured(raw_injuries), pm, pj, byg_)
            for d in details:
                if d.get("sport") == "nfl":
                    d["prop_checks"] = [{**{k: x.get(k) for k in ("player", "team", "stat", "side", "line", "need",
                                                                  "p_raw", "p_mkt", "p_lo", "kmedian", "updated",
                                                                  "p_kal", "p_poly")},
                                         "kref": x["kref"], "kind": "ou"} for x in checks
                                        if x["home"] == d["home"] and x["away"] == d["away"]]
            notes.append(f"Player props: {len(checks)} price check(s) instead, from DraftKings' lines on ESPN "
                         f"({len(lines):,} lines; DraftKings' prices themselves weren't available)"
                         + (f"; {len(e3)} game(s) didn't load" if e3 else ""))
            if pj is not None:
                sim_lines(lines, byg_, ladders, pj, pm)
                attach_history(byg_, pj)  # the prop sheets' game logs
            elif sim_note:
                notes.append(sim_note)
        except Exception as e:
            notes.append(f"Player props: price checks failed ({type(e).__name__}: {e})")
        if not pmo:
            return [], notes
    ladders, e2 = kalshi_ladders()
    inj = injured(raw_injuries)
    ev_dk = evaluate(offers, ladders, cfg, inj, pm)
    ev = ev_dk + evaluate(pmo, ladders, cfg, inj)
    byg = {}
    for d in details:
        if d.get("sport") == "nfl":
            byg[(d["home"], d["away"])] = d
    r = rules(cfg)
    pj, sim_note = projector()
    if pj is not None:
        sim_note = add_sim([x for x in ev if r["min_odds"] - 1e-9 <= x["odds"] <= r["max_odds"] + 1e-9], byg, pj)
        try:  # every player's DraftKings lines, simulated (the game page's 'Simulated player lines')
            if offers:
                sim_lines(offers, byg, ladders, pj, pm)
        except Exception as e:
            sim_note = f"Player props: simulated lines failed ({type(e).__name__}: {e})"
    for x in ev:  # the simulation's veto (VETO): a side it gives 5-15 points less than Kalshi
        gap = (x["p_sim"] - x["p_mkt"]) if x.get("p_sim") is not None else None
        if not x["block"] and gap is not None and VETO[0] < gap <= VETO[1]:
            x["block"] = (f"the simulation gives it {x['p_sim']:.0%}, {-100 * gap:.0f} points under Kalshi: sides it "
                          "doubts by that much came in about 2 points below Kalshi's price this season")
    unit = cfg.get("unit", 10)
    have, bets_logged = _logged_props(), _logged_prop_bets()
    cands, rows = [], []
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    for (h, a), d in byg.items():
        mine = [x for x in ev if x["home"] == h and x["away"] == a
                and (d.get("kickoff") is None or abs(pd.Timestamp(d["kickoff"]) - x["kickoff"]) < pd.Timedelta(days=1))]
        gd = pd.Timestamp(d["date"]).strftime("%Y-%m-%d")
        # the game page: each player-stat-side's best price, best edge first. A price that passes the rules beats a
        # blocked one with a bigger edge (a blocked +400 milestone used to hide a good over/under on the same side).
        best = {}
        for x in mine:
            key = (x["pn"], x["stat"], x["side"])
            if key not in best or (not x["block"], x["edge_mkt"]) > (not best[key]["block"], best[key]["edge_mkt"]):
                best[key] = x
        shown = sorted(best.values(), key=lambda x: -x["edge_mkt"])
        logged = have.get((gd, h, a), {})
        picks_now, players = [], set()
        for x in shown:  # one per player, at most per_game a game (counting props already logged on it)
            if x["block"] or x["pn"] in players:
                continue
            prev = logged.get(x["pn"])
            if prev is not None and prev != selection(x):
                x["block"] = "already a tracked prop on this player for this game"
                continue
            was = bets_logged.get((gd, h, a), {}).get(x["pn"])
            if prev is not None and was is not None and (
                    was[1] is None or abs(float(was[1]) - float(x["line"])) > 1e-9 or (was[2] or "") != (x["book"] or "")):
                # the same bet at a new line or venue: the tracker keeps the first one, so listing this as a new bet
                # would show a different number than the tracker (and invite a second bet on the same player)
                x["block"] = (f"already tracked at {float(was[1]):g} on {VENUE_NAMES.get(was[2], was[2])} for this game"
                              if was[1] is not None else "already a tracked prop on this player for this game")
                continue
            if prev is None and len(set(logged) | players) >= r["per_game"]:
                x["block"] = f"this game already has {r['per_game']} props (they move together)"
                continue
            players.add(x["pn"])
            picks_now.append(x)
        for x in picks_now:
            units = slate.prop_units(x["p_mkt"], x["odds"], cfg, float(r["max_units"]))
            cands.append({"sport": "nfl", "comp": "NFL", "game_date": gd, "home": h, "away": a, "market": "PROP",
                          "selection": selection(x), "line": x["line"], "odds": x["odds"], "book": x["book"],
                          "model_prob": x["p_mkt"], "fair_odds": 1 / max(x["p_mkt"], 1e-9), "edge": x["edge_mkt"],
                          "stake": round(units * unit, 2), "units": units, "source": "auto",
                          "kref": json.dumps(x["kref"]), "player": x["player"], "stat": x["stat"], "side": x["side"],
                          "kind": x["kind"], "p_raw": x["p_raw"], "p_mkt": x["p_mkt"], "p_lo": x["p_lo"],
                          "edge_lo": x["edge_lo"], "kmedian": x["kmedian"], "team": x["team"],
                          "src": src if x["book"] == "draftkings" else "Polymarket", "p_poly": x.get("p_poly"),
                          "p_kal": x.get("p_kal"),
                          "p_sim": x.get("p_sim"), "sim_mean": x.get("sim_mean"), "sim_median": x.get("sim_median"),
                          "ctx": x.get("ctx"), "inj": x.get("inj", ""), "split": x.get("split")})
            x["rec"] = True
        # the game page: prices that could be bets (inside the price window), recommended first, then best edge
        page = [x for x in shown if r["min_odds"] - 1e-9 <= x["odds"] <= r["max_odds"] + 1e-9]
        page.sort(key=lambda x: (not x.get("rec"), -x["edge_mkt"]))
        d["props"] = [{**{k: x.get(k) for k in ("player", "team", "stat", "kind", "side", "k", "line", "odds", "p_raw",
                                                "p_mkt", "p_lo", "edge_mkt", "edge_lo", "block", "rec", "kmedian",
                                                "p_sim", "sim_mean", "book", "p_poly", "p_kal", "ctx", "inj",
                                                "split", "sim_median")},
                       "kref": x["kref"]} for x in page[:40]]
        d["props_n"] = len(mine)
        for x in mine:
            if x["edge_mkt"] >= LOG_EDGE:
                hrs = round((x["kickoff"] - now).total_seconds() / 3600, 2)
                rows.append({"game_date": gd, "home": h, "away": a, "kickoff": str(x["kickoff"]), "hrs": hrs,
                             "player": x["player"], "team": x["team"], "stat": x["stat"], "kind": x["kind"],
                             "side": x["side"], "k": x["k"], "line": x["line"], "odds": x["odds"], "book": x["book"],
                             "p_raw": x["p_raw"], "p_mkt": x["p_mkt"], "p_lo": x["p_lo"], "edge_mkt": x["edge_mkt"],
                             "edge_lo": x["edge_lo"], "kref": json.dumps(x["kref"]), "rec": int(bool(x.get("rec")))})
    try:  # the log must never break a run
        save_prices(rows)
    except Exception as e:
        print(f"  ! prop price log: {e}")
    from_pc = f" ({src})" if src and src != "DraftKings" else ""
    n_both = sum(1 for x in ev_dk if x.get("p_kal") is not None and x.get("p_poly") is not None)
    n_pm_only = sum(1 for x in ev_dk if x.get("p_kal") is None)
    notes = notes + [f"Player props: {len(offers):,} DraftKings prices{from_pc} and {len(pmo):,} Polymarket prices; "
                     f"{len(ev_dk):,} DraftKings prices priced by the exchanges ({n_both:,} by both, {n_pm_only:,} by "
                     f"Polymarket alone), {len(ev) - len(ev_dk):,} Polymarket prices checked against Kalshi; "
                     f"{len(cands)} clear the bar"] + ([sim_note] if sim_note else [])
    errs = (e1 if offers else []) + e2 + e_pm
    if errs:
        notes.append("Player props: some lists didn't load (" + "; ".join(errs[:3]) + ")")
    attach_history(byg, pj)  # the prop sheets' game logs (board players, priced props, tracked props)
    return cands, notes


def _logged_props() -> dict:
    """{(game_date, home, away): {player: selection}} for props already logged (any status)."""
    with db.connect() as con:
        rows = con.execute("SELECT game_date, home, away, selection FROM picks WHERE market='PROP' "
                           "AND source NOT IN ('lean', 'leastbad')").fetchall()
    out = {}
    for gd, h, a, s in rows:
        out.setdefault((gd, h, a), {})[norm(split_selection(s)[0])] = s
    return out


VENUE_NAMES = {"draftkings": "DraftKings", "polymarket_buy": "Polymarket", "kalshi_buy": "Kalshi"}


def _logged_prop_bets() -> dict:
    """{(game_date, home, away): {player: (selection, line, book)}} for props already logged (any status)."""
    with db.connect() as con:
        rows = con.execute("SELECT game_date, home, away, selection, line, book FROM picks WHERE market='PROP' "
                           "AND source NOT IN ('lean', 'leastbad')").fetchall()
    out = {}
    for gd, h, a, s, ln, bk in rows:
        out.setdefault((gd, h, a), {})[norm(split_selection(s)[0])] = (s, ln, bk)
    return out


# ------------------------------------------------------------------------------------------------ price log
PRICE_COLS = ["game_date", "home", "away", "kickoff", "hrs", "player", "team", "stat", "kind", "side", "k", "line",
              "odds", "book", "p_raw", "p_mkt", "p_lo", "edge_mkt", "edge_lo", "kref", "rec"]
PRICE_KEY = ["game_date", "home", "away", "player", "stat", "kind", "side", "k", "book"]
SCHEMA = (f"CREATE TABLE IF NOT EXISTS prop_prices (snap_at TEXT, {', '.join(PRICE_COLS)}, "
          "kclose REAL, kclv REAL, kgraded_at TEXT)")


def save_prices(rows: list[dict]) -> None:
    """Prop price log (DraftKings prices near or past Kalshi's): logged again only when the price or Kalshi's
    chance moved, then graded against Kalshi's last price before kickoff (closing-line value)."""
    if not rows:
        return
    t = db.now()
    with db.connect() as con:
        con.execute(SCHEMA)
        con.execute(f"CREATE INDEX IF NOT EXISTS prop_key ON prop_prices ({', '.join(PRICE_KEY)})")
        fresh = []
        for r in rows:
            last = con.execute(f"SELECT odds, p_mkt FROM prop_prices WHERE {' AND '.join(f'{c} IS ?' for c in PRICE_KEY)} "
                               "ORDER BY rowid DESC LIMIT 1", [r.get(c) for c in PRICE_KEY]).fetchone()
            if last and abs((last[0] or 0) - r["odds"]) < 1e-9 and abs((last[1] or 0) - r["p_mkt"]) < 0.005:
                continue
            fresh.append(r)
        con.executemany(f"INSERT INTO prop_prices (snap_at, {', '.join(PRICE_COLS)}) VALUES (?, {', '.join('?' * len(PRICE_COLS))})",
                        [(t, *[r.get(c) for c in PRICE_COLS]) for r in fresh])


def prices_frame() -> pd.DataFrame:
    with db.connect() as con:
        con.execute(SCHEMA)
        return pd.read_sql_query("SELECT rowid AS rid, * FROM prop_prices", con)


def price_table() -> pd.DataFrame:
    """Logged prop prices graded against Kalshi's close, by the edge seen at the time (each distinct price once)."""
    from .pricelog import EDGE_BUCKETS, _bucket
    d = prices_frame()
    g = d[d["kclv"].notna()].sort_values("snap_at").drop_duplicates(PRICE_KEY + ["odds"]) if len(d) else d
    if g.empty:
        return pd.DataFrame()
    key = g["edge_mkt"].map(lambda v: _bucket(v, EDGE_BUCKETS))
    t = g.groupby(key).agg(prices=("kclv", "size"), avg_clv=("kclv", "mean"), beat=("kclv", lambda s: float((s > 0).mean())))
    return t.reindex([b[2] for b in EDGE_BUCKETS if b[2] in t.index])


def price_view():
    """Price log card for props: which prop edges beat Kalshi's last price before kickoff."""
    from htmltools import tags
    d = prices_frame()
    if d.empty:
        return None
    t = price_table()
    head = tags.h6("Player props: which edges beat the exchanges' close")
    stat = tags.div(f"{len(d):,} prop prices logged (DraftKings near the exchanges' price) · "
                    f"{int(d['kclv'].notna().sum()):,} graded against the exchanges' last prices before kickoff",
                    class_="note")
    if t.empty:
        return tags.div(head, stat, class_="hcard")
    rows = [tags.tr(tags.td(k), tags.td(f"{int(r.prices):,}"),
                    tags.td(tags.span(f"{r.avg_clv:+.2%}", class_="ev-pos" if r.avg_clv > 0 else "ev-neg")),
                    tags.td(f"{r.beat:.0%}")) for k, r in t.iterrows()]
    return tags.div(head, stat, tags.div(tags.table(
        tags.thead(tags.tr(*[tags.th(x) for x in ("Edge at the time", "Prices", "Avg CLV", "Beat the close")])),
        tags.tbody(*rows), class_="bk"), class_="sect"), class_="hcard")


# ------------------------------------------------------------------------------------------------ grading
RETRY_DAYS = 3  # a closing price whose request failed is tried again for this long after kickoff, then left unknown


def _kalshi_close(kref: dict):
    """Kalshi's chance at the bet's k from its last prices before kickoff (read between two steps the same way as
    when the bet was priced), or None."""
    from . import freeodds as F
    ps = [F.close_mid(kref["s"], t, kref["ko"]) for t in kref.get("t") or []]
    if not ps or any(p is None for p in ps):
        return None
    if len(ps) == 1:
        return ps[0]
    k1, k2 = kref["k"]
    w = (kref["x"] - k1) / (k2 - k1)
    return _inv((1 - w) * _logit(ps[0]) + w * _logit(ps[1]))


def _pm_close(kref: dict):
    """Polymarket's chance at the bet's k from its last prices before kickoff (between two steps as when priced)."""
    from . import polymarket as PM
    pmr = kref.get("pm") or {}
    ps = [PM.close_mid(s, kref["ko"]) for s in pmr.get("t") or []]
    if not ps or any(p is None for p in ps):
        return None
    if len(ps) == 1:
        return ps[0]
    k1, k2 = pmr["k"]
    w = (kref["x"] - k1) / (k2 - k1)
    return _inv((1 - w) * _logit(ps[0]) + w * _logit(ps[1]))


def _close(kref: dict):
    """The exchanges' closing chance for the bet's 'at least k': Kalshi's and Polymarket's, weighted by mix()."""
    kc = _kalshi_close(kref) if kref.get("t") else None
    pc = _pm_close(kref) if kref.get("pm") else None
    return mixed(kc, pc)


def grade_kalshi(max_rows: int = 400) -> int:
    """Closing-line value against the exchanges' last pre-kickoff prices (Kalshi's and Polymarket's, weighted as
    when priced) for prop bets and logged prop prices whose game has kicked off. Returns how many got a value."""
    from . import freeodds as F
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    started = str(now - pd.Timedelta(minutes=10))[:19]
    with db.connect() as con:
        con.execute(SCHEMA)
        picks = con.execute("SELECT id, selection, odds, kref FROM picks WHERE market='PROP' AND kgraded_at IS NULL "
                            "AND kref IS NOT NULL AND quarantine IS NULL").fetchall()
        # only games that have started, oldest first (unstarted games' rows used to fill the window and stall it)
        logs = con.execute("SELECT rowid, side, odds, kref FROM prop_prices WHERE kgraded_at IS NULL AND kickoff <= ? "
                           "ORDER BY kickoff LIMIT ?", (started, max_rows)).fetchall()
    out = {"picks": [], "prop_prices": []}
    cache = {}
    for tbl, rows in (("picks", [(i, split_selection(s)[2], o, k) for i, s, o, k in picks]), ("prop_prices", logs)):
        for rid, side, odds, kref in rows:
            try:
                kr = json.loads(kref)
                ko = pd.Timestamp(kr["ko"])
            except (TypeError, ValueError, KeyError):
                out[tbl].append((None, None, rid))
                continue
            if ko > now - pd.Timedelta(minutes=10):
                continue  # not started yet
            key = json.dumps([kr.get("s"), kr.get("t"), kr.get("x"), kr.get("ko"), kr.get("pm")])
            if key not in cache:
                f0 = F.close_fails()
                try:
                    cache[key] = (_close(kr), F.close_fails() > f0)
                except Exception:
                    cache[key] = (None, True)
            p, failed = cache[key]
            if failed and ko > now - pd.Timedelta(days=RETRY_DAYS):
                continue  # a closing price didn't load (often a rate limit): tried again on the next run

            if p is not None and side == "UNDER":
                p = 1 - p
            out[tbl].append((None if p is None else float(p * odds - 1), None if p is None else float(p), rid))
    t = db.now()
    with db.connect() as con:
        if out["picks"]:
            con.executemany("UPDATE picks SET kclv=?, kclose=?, kgraded_at=? WHERE id=?",
                            [(c, p, t, rid) for c, p, rid in out["picks"]])
        if out["prop_prices"]:
            con.executemany("UPDATE prop_prices SET kclv=?, kclose=?, kgraded_at=? WHERE rowid=?",
                            [(c, p, t, rid) for c, p, rid in out["prop_prices"]])
    return sum(1 for v in out.values() for c, _, _ in v if c is not None)


def box_score(espn_id) -> dict | None:
    """{player: {'passing': {...}, 'rushing': {...}, ...}} from ESPN's final box score (cached once final)."""
    key = f"espn:box:{espn_id}"
    hit = db.cache_get(key, 24 * 400)
    if hit is not None:
        return hit
    js = _get(ESPN_SUMMARY.format(espn_id), ttl=60)
    st = (((js.get("header") or {}).get("competitions") or [{}])[0].get("status") or {}).get("type") or {}
    out = {}
    for t in (js.get("boxscore") or {}).get("players") or []:
        for c in t.get("statistics") or []:
            labels = c.get("labels") or []
            for a in c.get("athletes") or []:
                nm = norm((a.get("athlete") or {}).get("displayName"))
                out.setdefault(nm, {})[c.get("name")] = dict(zip(labels, a.get("stats") or []))
    if st.get("completed") and out:
        db.cache_put(key, out)
    return out if st.get("completed") else None


def _num(v) -> float:
    try:
        return float(str(v).split("/")[0])
    except (TypeError, ValueError):
        return 0.0


def stat_value(box: dict, player: str, stat: str):
    """The player's number for a stat from a box score; None if he isn't in it (didn't play, or no stats at all)."""
    s = box.get(norm(player))
    if s is None:
        return None
    g = lambda cat, col: _num((s.get(cat) or {}).get(col, 0))
    if stat == "pass_yds":
        return g("passing", "YDS")
    if stat == "pass_tds":
        return g("passing", "TD")
    if stat == "pass_int":
        return g("passing", "INT")
    if stat in ("pass_cmp", "pass_att"):
        ca = str((s.get("passing") or {}).get("C/ATT", "0/0")).split("/")
        try:
            return float(ca[0] if stat == "pass_cmp" else ca[1])
        except (IndexError, ValueError):
            return 0.0
    if stat == "rush_yds":
        return g("rushing", "YDS")
    if stat == "rush_att":
        return g("rushing", "CAR")
    if stat == "rec_yds":
        return g("receiving", "YDS")
    if stat == "rec":
        return g("receiving", "REC")
    if stat == "rr_yds":
        return g("rushing", "YDS") + g("receiving", "YDS")
    if stat == "td":  # scored by the player himself (rushing, receiving, returns); passing TDs don't count
        return g("rushing", "TD") + g("receiving", "TD") + g("kickReturns", "TD") + g("puntReturns", "TD")
    return None


def _kalshi_result(ticker: str):
    try:
        m = _get(f"{KALSHI_API}/markets/{ticker}", ttl=600).get("market") or {}
    except Exception:
        return None
    return m.get("result") or None


def _pm_result(slug: str):
    """A Polymarket market's settlement (1 / 0, or the last pre-game price when the player didn't play), or None."""
    try:
        from .polymarket import API
        js = _get(f"{API}/markets/{slug}/settlement", ttl=600)
        v = js.get("settlement")
        return None if v is None else float(v)
    except Exception:
        return None


def settle_pick(p, espn_index: dict | None):
    """(status, score text, None, None, None) for a prop bet once its game is final, else None. A player who didn't
    play is void (DraftKings' rule; Kalshi settles those at the pre-game price)."""
    player, stat, side, _ = split_selection(p.selection)
    e = (espn_index or {}).get((p.sport, p.home, p.away))
    eid = e.get("espn_id") if e and e.get("state") == "post" else None
    if eid is None:
        eid = _find_final(p)
    if eid is None:
        return None
    box = box_score(eid)
    if box is None:
        return None
    lab = STATS.get(stat, (stat, stat))[1]
    v = stat_value(box, player, stat)
    if v is None:  # not in the box score: Kalshi's own settlement says whether he played
        try:
            kr = json.loads(p.kref) if getattr(p, "kref", None) else {}
        except (TypeError, ValueError):
            kr = {}
        res = [(_kalshi_result(t), k) for t, k in zip(kr.get("t") or [], kr.get("k") or [])]
        pmr = kr.get("pm") or {}
        for slug, k in zip(pmr.get("t") or [], pmr.get("k") or []):  # Polymarket's own settlement, when it priced it
            st = _pm_result(slug)
            res.append(("yes" if st == 1 else "no" if st == 0 else "scalar" if st is not None else None, k))
        if any(r == "scalar" for r, _ in res):
            return "void", f"{player} didn't play: void", None, None, None
        x = kr.get("x")
        yes_hi = [k for r, k in res if r == "yes" and x is not None and k >= x]
        no_lo = [k for r, k in res if r == "no" and x is not None and k <= x]
        if yes_hi or no_lo:
            over = bool(yes_hi)
            return ("won" if over == (side == "OVER") else "lost"), f"{player}: {'over' if over else 'under'} (Kalshi's result)", None, None, None
        ko = pd.Timestamp(kr["ko"]) if kr.get("ko") else None
        if ko is not None and pd.Timestamp.now(tz="UTC").tz_localize(None) - ko > pd.Timedelta(hours=40):
            return "void", f"{player}: no stats found (didn't play): void", None, None, None
        return None
    line = float(p.line)
    status = ("won" if v > line else "lost") if side == "OVER" else ("won" if v < line else "lost")
    if abs(v - line) < 1e-9:
        status = "push"
    return status, f"{player}: {v:g} {lab}", None, None, None


def _find_final(p):
    """ESPN id of a finished NFL game not in the current run (an older week)."""
    from . import espn
    try:
        days = [(pd.Timestamp(p.game_date) + pd.Timedelta(days=i)).strftime("%Y%m%d") for i in (0, 1)]
        for e in espn.scoreboard("NFL", dates=days):
            if e["home_name"] == p.home and e["away_name"] == p.away and e.get("state") == "post":
                return e["espn_id"]
    except Exception:
        return None
    return None
