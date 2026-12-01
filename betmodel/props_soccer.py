"""Soccer player props: anytime goalscorer and 2+ goals, DraftKings' prices against Kalshi's and the simulation.

  DraftKings  its public sportsbook feed: Anytime Goalscorer and 2+ Goals for the Premier League, La Liga and Serie A
              (Champions and Europa League when it posts them). Like the NFL props it refuses GitHub's servers, so
              the PC sends these too.
  Kalshi      its goalscorer ladders ('1+ goals', '2+'), which open around match day and are often thin: only tight
              quotes count, as everywhere else.
  Simulation  each player's expected goals per 90 (FotMob, recent matches counting more, pulled toward his
              position's when he has few minutes) times his expected minutes (his share of his team's recent
              minutes), scaled to how many goals the model expects his team to score in this match. His team's
              simulated goals are then shared out at that rate: P(scores) = 1 - exp(-his expected goals).

A goalscorer prop is RECOMMENDED by the same rules as an NFL prop (props.PROP_RULES), except the price can be as
long as +500 (goalscorer prices are long by nature): DraftKings pays at least your minimum edge (soccer's) more
than Kalshi's price, it still does at the worse side of Kalshi's quote, the edge isn't implausibly big, one per
player and at most three a match.

Tested Nov 30 2026 on 10,187 settled Kalshi goalscorer markets (Oct 21 - Nov 30, FotMob data from before each
match): the simulation ranks players better than a flat guess (Brier 0.080 vs 0.086 on anytime scorers) but runs
low (7.4% said, 9.5% happened), and Kalshi is more accurate (log-loss 0.246 vs 0.268 on its 551 tight quotes;
mixing the two only hurt). Where the simulation was 5+ points under Kalshi, scorers came in ABOVE Kalshi's price,
so it doesn't veto; a scale-up fitted on the first weeks made the later weeks worse, so none is applied. It's
shown for information. Kalshi's goalscorer markets are thin (a tight quote before kickoff on about 9% of them),
so soccer prop bets will be rare.
"""
from __future__ import annotations

import json
import math
import re
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from . import db, odds as O
from .props import KALSHI_API, MAX_GAP, _get, _ko, norm

DK_API = "https://sportsbook-nash.draftkings.com/api/sportscontent/dkusny/v1"
DK_LEAGUES = {"EPL": 40253, "LALIGA": 40031, "SERIEA": 40030, "UCL": 40685, "UEL": 41410}
DK_GOAL = (537, 16604)                       # category, subcategory: Goalscorer
DK_KINDS = {"Anytime Goalscorer": 1, "2+ Goals": 2}
K_SERIES = {"EPL": "KXEPLGOAL", "LALIGA": "KXLALIGAGOAL", "SERIEA": "KXSERIEAGOAL", "UCL": "KXUCLGOAL",
            "UEL": "KXUELGOAL"}
RULES = {"min_odds": 1.40, "max_odds": 6.0, "min_prob_gap": 0.010, "max_edge": 0.15, "per_game": 3, "max_units": 1.0}
HALF_LIFE = 8.0      # matches
PRIOR_90S = 3.0      # a player's xG per 90 is pulled toward his position's by this many full matches


def min_edge(cfg: dict) -> float:
    me = (cfg or {}).get("min_edge") or {}
    return float(me.get("soccer_props", me.get("soccer", 0.03)))


# ------------------------------------------------------------------------------------------------ prices
def _parse_dk(js: dict, comp: str) -> list[dict]:
    events = {}
    for e in js.get("events") or []:
        teams = {p.get("venueRole"): p.get("name") for p in e.get("participants") or []}
        if teams.get("Home") and teams.get("Away"):
            events[str(e.get("id"))] = (teams["Home"], teams["Away"], _ko(e.get("startEventDate")))
    markets = {str(m.get("id")): (str(m.get("eventId")), DK_KINDS.get((m.get("marketType") or {}).get("name") or ""))
               for m in js.get("markets") or []}
    out = []
    for s in js.get("selections") or []:
        mk = markets.get(str(s.get("marketId")))
        if not mk or mk[1] is None or mk[0] not in events:
            continue
        players = [p for p in s.get("participants") or [] if p.get("type") == "Player"]
        if len(players) != 1:
            continue
        try:
            dec = float(s.get("trueOdds"))
        except (TypeError, ValueError):
            continue
        h, a, ko = events[mk[0]]
        role = players[0].get("venueRole")
        out.append({"comp": comp, "dk_home": h, "dk_away": a, "kickoff": ko, "player": players[0].get("name"),
                    "pn": norm(players[0].get("name")), "side_team": "home" if role == "HomePlayer" else "away",
                    "k": mk[1], "odds": dec, "book": "draftkings"})
    return out


def dk_offers(comps) -> tuple[list[dict], list[str]]:
    """DraftKings' anytime / 2+ goals prices for these competitions' matches that haven't started."""
    def one(c):
        try:
            cat, sub = DK_GOAL
            return _parse_dk(_get(f"{DK_API}/leagues/{DK_LEAGUES[c]}/categories/{cat}/subcategories/{sub}"), c), None
        except Exception as e:
            return [], f"{c}: {type(e).__name__}: {e}"
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    out, errs = [], []
    with ThreadPoolExecutor(4) as ex:
        for rows, err in ex.map(one, [c for c in comps if c in DK_LEAGUES]):
            out += [r for r in rows if r["kickoff"] is not None and r["kickoff"] > now]
            if err:
                errs.append(err)
    return out, errs


def kalshi_ladders(comps, resolve) -> dict:
    """{(home, away, player): {'series', 'steps': {k: (bid, ask, ticker)}}} from Kalshi's open goalscorer markets."""
    out = {}
    for c in comps:
        s = K_SERIES.get(c)
        if not s:
            continue
        try:
            cur, ms = "", []
            for _ in range(10):
                js = _get(f"{KALSHI_API}/markets?series_ticker={s}&status=open&limit=1000" + (f"&cursor={cur}" if cur else ""))
                ms += js.get("markets") or []
                cur = js.get("cursor") or ""
                if not cur:
                    break
        except Exception:
            continue
        names = {}
        for m in ms:
            ev = m.get("event_ticker")
            if ev not in names:  # 'of the Espanyol vs Getafe professional La Liga soccer game'
                t = re.search(r"of the (.+?) vs\.? (.+?) professional", str(m.get("rules_primary") or ""))
                try:
                    names[ev] = (resolve(t.group(1).strip()), resolve(t.group(2).strip())) if t else None
                except (SystemExit, Exception):
                    names[ev] = None
            game = names.get(ev)
            if not game or m.get("floor_strike") is None:
                continue
            try:
                b, a = float(m["yes_bid_dollars"]), float(m["yes_ask_dollars"])
            except (TypeError, ValueError, KeyError):
                continue
            who = str(m.get("yes_sub_title") or "").split(":")[0].strip()
            rec = out.setdefault((game[0], game[1], norm(who)), {"series": s, "steps": {}})
            rec["steps"][int(round(float(m["floor_strike"]) + 0.5))] = (b, a, m["ticker"])
    return out


# ------------------------------------------------------------------------------------------------ the simulation
class Scorers:
    """Each player's expected goals per 90 and expected minutes from the FotMob match data (players.py)."""

    def __init__(self):
        from . import players as PL
        m, a, _ = PL.load()
        self.m = m.sort_values("utc")
        a = a.merge(self.m[["id", "utc"]], left_on="match_id", right_on="id", how="inner")
        a["pn"] = a["name"].map(norm)
        self.a = a
        pos90 = a.groupby("pos").apply(lambda x: x["xg"].sum() / max(x["minutes"].sum(), 1) * 90, include_groups=False)
        self.pos90 = pos90.to_dict()
        self.team_names = pd.concat([m[["home_id", "home"]].rename(columns={"home_id": "tid", "home": "name"}),
                                     m[["away_id", "away"]].rename(columns={"away_id": "tid", "away": "name"})])

    def team_id(self, team: str, resolve) -> int | None:
        """FotMob's id for one of the model's team names."""
        for tid, name in self.team_names.drop_duplicates("tid").itertuples(index=False):
            try:
                if resolve(name) == team:
                    return int(tid)
            except (SystemExit, Exception):
                continue
        return None

    def players(self, tid: int, n_matches: int = 10, before=None) -> dict:
        """{player name (normalised): (expected goals per 90, expected minutes, position, FotMob name)} for a team's
        players from its last n matches (before `before`, when given: for testing on past matches)."""
        mm = self.m if before is None else self.m[self.m["utc"] < pd.Timestamp(before)]
        tm = mm[(mm["home_id"] == tid) | (mm["away_id"] == tid)].tail(n_matches)
        if tm.empty:
            return {}
        ids = tm["id"].tolist()
        x = self.a[(self.a["team_id"] == tid) & (self.a["match_id"].isin(ids))]
        hist = self.a[(self.a["team_id"] == tid) & (self.a["utc"] < (pd.Timestamp(before) if before is not None
                                                                         else pd.Timestamp.max))].sort_values("utc")
        out = {}
        for pn, g in x.groupby("pn"):
            share = float(g["minutes"].sum()) / (90.0 * len(ids))   # his share of the team's minutes lately
            h = hist[hist["pn"] == pn].tail(30)
            ago = np.arange(len(h) - 1, -1, -1, dtype=float)
            w = 0.5 ** (ago / HALF_LIFE)
            pos = str(g["pos"].iloc[-1])
            prior = float(self.pos90.get(pos, 0.1))
            xg, mins = float((w * h["xg"]).sum()), float((w * h["minutes"]).sum())
            per90 = (xg + PRIOR_90S * prior) / (mins / 90.0 + PRIOR_90S)
            out[pn] = (per90, min(90.0, 90.0 * share), pos, str(g["name"].iloc[-1]))
        return out


def match_player(pn: str, roster: dict):
    """DraftKings' name to FotMob's within one team: exact, else every word of the shorter name in the longer one
    ('erling braut haaland' / 'erling haaland'), else the same surname and first initial. None if unsure."""
    if pn in roster:
        return pn
    toks = set(pn.split())
    hits = [r for r in roster if (set(r.split()) <= toks or toks <= set(r.split())) and len(set(r.split()) & toks) >= 1
            and r.split()[-1] == pn.split()[-1]]
    if len(hits) == 1:
        return hits[0]
    hits = [r for r in roster if r.split()[-1] == pn.split()[-1] and r[0] == pn[0]]
    return hits[0] if len(hits) == 1 else None


def chance(xg90: float, minutes: float, team_xg: float, team_avg: float, k: int) -> tuple[float, float]:
    """(his chance of k+ goals, his expected goals in this match): his share of his team's goals, Poisson."""
    lam = xg90 * minutes / 90.0 * (team_xg / max(team_avg, 0.3))
    if k <= 1:
        return 1 - math.exp(-lam), lam
    return 1 - math.exp(-lam) * (1 + lam), lam


# ------------------------------------------------------------------------------------------------ the run step
def soccer_props(details: list, cfg: dict, resolve) -> tuple[list, list[str]]:
    """Goalscorer props on this run's soccer matches: each match's board (d['sprops']), and the recommended ones."""
    from . import props as NP, slate
    comps = sorted({d["comp"] for d in details if d.get("sport") == "soccer"})
    if not comps:
        return [], []
    offers, errs, src = _offers(comps)
    if not offers:
        why = ("DraftKings turns GitHub's servers away and no fresh prices from your PC" if errs and "403" in errs[0]
               else "DraftKings listed none")
        return [], [f"Soccer props: none priced on this run ({why})"]
    byg = {(d["home"], d["away"]): d for d in details if d.get("sport") == "soccer"}
    ladders = kalshi_ladders(comps, resolve)
    try:
        sc = Scorers()
    except Exception as e:
        sc = None
        errs.append(f"simulation: {type(e).__name__}: {e}")
    me, unit = min_edge(cfg), cfg.get("unit", 10)
    have = NP._logged_props()
    rosters, cands, n_games = {}, [], 0
    for (dh, da), xs in pd.DataFrame(offers).groupby(["dk_home", "dk_away"]):
        try:
            h, a = resolve(dh), resolve(da)
        except (SystemExit, Exception):
            continue
        d = byg.get((h, a))
        if d is None:
            continue
        n_games += 1
        xg = d.get("xg") or (None, None)
        rows = []
        for side, team in (("home", h), ("away", a)):
            if sc is not None and team not in rosters:
                tid = sc.team_id(team, resolve)
                rosters[team] = (tid, sc.players(tid) if tid else {})
                if tid:  # the team's usual expected goals per match lately, to scale to this match
                    tm = sc.m[(sc.m["home_id"] == tid) | (sc.m["away_id"] == tid)].tail(10)
                    tot = sc.a[(sc.a["team_id"] == tid) & sc.a["match_id"].isin(tm["id"])]["xg"].sum()
                    rosters[team] += (float(tot) / max(len(tm), 1),)
            for o in xs[xs["side_team"] == side].to_dict("records"):
                r = {"player": o["player"], "team": team, "k": int(o["k"]), "odds": float(o["odds"]),
                     "kickoff": o["kickoff"], "p_sim": None, "lam": None, "kal": None}
                ro = rosters.get(team)
                if ro and ro[1] and xg[0] is not None:
                    hit = match_player(o["pn"], ro[1])
                    if hit:
                        per90, mins, pos, _ = ro[1][hit]
                        team_xg = float(xg[0] if side == "home" else xg[1])
                        r["p_sim"], r["lam"] = chance(per90, mins, team_xg, ro[2] if len(ro) > 2 else team_xg, r["k"])
                        r["pos"] = pos
                lad = ladders.get((h, a, o["pn"]))
                st = (lad or {}).get("steps", {}).get(r["k"])
                if st and 0 < st[0] <= st[1] < 1 and st[1] - st[0] <= MAX_GAP + 1e-9:
                    b, aa, tk = st
                    r["kal"], r["kal_lo"] = (b + aa) / 2, b
                    r["kref"] = {"s": lad["series"], "t": [tk], "k": [r["k"]], "x": r["k"], "ko": str(o["kickoff"])}
                    r["edge"] = r["kal"] * r["odds"] - 1
                    r["edge_lo"] = b * r["odds"] - 1
                rows.append(r)
        # the recommended ones: the NFL props' rules with soccer's minimum edge and prices up to +500
        gd = pd.Timestamp(d["date"]).strftime("%Y-%m-%d")
        logged = have.get((gd, h, a), {})
        picked = set()
        for r in sorted([r for r in rows if r.get("edge") is not None], key=lambda r: -r["edge"]):
            p = r["kal"]
            ok = (r["edge"] >= me and r["edge_lo"] > 0 and r["edge"] <= RULES["max_edge"]
                  and RULES["min_odds"] <= r["odds"] <= RULES["max_odds"] and p - 1 / r["odds"] >= RULES["min_prob_gap"])
            pn = norm(r["player"])
            sel = f"{r['player']}|goal|OVER|{'any' if r['k'] == 1 else 'ms'}"
            if not ok or pn in picked or (logged.get(pn) not in (None, sel)) or len(set(logged) | picked) >= RULES["per_game"]:
                continue
            picked.add(pn)
            r["rec"] = True
            units = min(slate.units_for(p, r["odds"], cfg), RULES["max_units"])
            cands.append({"sport": "soccer", "comp": d["comp"], "game_date": gd, "home": h, "away": a, "market": "PROP",
                          "selection": sel, "line": r["k"] - 0.5, "odds": r["odds"], "book": "draftkings",
                          "model_prob": p, "fair_odds": 1 / max(p, 1e-9), "edge": r["edge"],
                          "stake": round(units * unit, 2), "units": units, "source": "auto",
                          "kref": json.dumps(r["kref"]), "player": r["player"], "stat": "goal", "side": "OVER",
                          "kind": "any" if r["k"] == 1 else "ms", "p_raw": p, "p_mkt": p, "p_lo": r["kal_lo"],
                          "edge_lo": r["edge_lo"], "team": r["team"], "src": src, "p_sim": r["p_sim"]})
        d["sprops"] = sorted(rows, key=lambda r: (r["team"] != h, -(r["p_sim"] or 0), r["k"]))
    notes = [f"Soccer props: {len(offers):,} DraftKings goalscorer prices on {n_games} matches"
             + (f" ({src})" if src and src != "DraftKings" else "") + f", {sum(len(v['steps']) for v in ladders.values())} "
             f"Kalshi goalscorer prices open, {len(cands)} clear the bar"]
    if errs:
        notes.append("Soccer props: " + "; ".join(errs[:2]))
    return cands, notes


def _offers(comps):
    """DraftKings' soccer goalscorer prices: straight from it, else (GitHub's servers) the ones the PC sent."""
    offers, errs = dk_offers(comps)
    if offers or not (errs and any("403" in e for e in errs)):
        return offers, errs, "DraftKings" if offers else ""
    try:
        from .props import _shared_rows
        rows, age = _shared_rows("soccer")
    except Exception as e:
        return [], errs + [f"PC prices: {e}"], ""
    if rows:
        return rows, [], f"sent from your PC {age:.0f} min before this run"
    return [], errs, ""


def describe(p: dict) -> str:
    from .props import split_selection
    player, _, _, kind = split_selection(p.get("selection")) if "player" not in p else (p["player"], "", "", p.get("kind"))
    k = int(round(float(p.get("line", 0.5)) + 0.5))
    return f"{player} to score" if k <= 1 else f"{player} {k}+ goals"


# ------------------------------------------------------------------------------------------------ grading
ESPN_SOCCER = "https://site.api.espn.com/apis/site/v2/sports/soccer/{lg}/summary?event={eid}"


def scorers(lg: str, eid) -> tuple[dict, set] | None:
    """({player: goals}, players who took part) from ESPN once the match is final (own goals don't count)."""
    key = f"espn:scorers:{eid}"
    hit = db.cache_get(key, 24 * 400)
    if hit is not None:
        return hit["goals"], set(hit["played"])
    js = _get(ESPN_SOCCER.format(lg=lg, eid=eid), ttl=60)
    st = (((js.get("header") or {}).get("competitions") or [{}])[0].get("status") or {}).get("type") or {}
    if not st.get("completed"):
        return None
    goals, played = {}, set()
    for ev in js.get("keyEvents") or []:
        t = str((ev.get("type") or {}).get("text") or (ev.get("type") or {}).get("type") or "").lower()
        if "goal" in t and "own" not in t and not ev.get("ownGoal"):
            for part in (ev.get("participants") or [])[:1]:
                nm = norm((part.get("athlete") or {}).get("displayName"))
                if nm:
                    goals[nm] = goals.get(nm, 0) + 1
    for team in js.get("rosters") or []:
        for p in team.get("roster") or []:
            if p.get("starter") or p.get("subbedIn"):
                played.add(norm((p.get("athlete") or {}).get("displayName")))
    if not played:
        return None
    db.cache_put(key, {"goals": goals, "played": sorted(played)})
    return goals, played


def settle_pick(p, espn_index: dict | None):
    """(status, score text, ...) for a goalscorer prop once ESPN has the match final, else None. Didn't play: void."""
    from .espn import LEAGUES
    from .props import split_selection
    player, _, _, _ = split_selection(p.selection)
    e = (espn_index or {}).get(("soccer", p.home, p.away))
    if not e or e.get("state") != "post":
        return None
    got = scorers(LEAGUES.get(p.comp, "").split("/")[-1], e["espn_id"])
    if got is None:
        return None
    goals, played = got
    pn = norm(player)
    who = pn if pn in played or pn in goals else match_player(pn, {x: 1 for x in played | set(goals)})
    if who is None:
        return "void", f"{player} didn't play: void", None, None, None
    n, k = goals.get(who, 0), int(round(float(p.line) + 0.5))
    return ("won" if n >= k else "lost"), f"{player}: {n} goal{'s' if n != 1 else ''}", None, None, None
