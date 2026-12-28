"""ESPN public site feeds: live scores / game status, team logos and records, and NFL injury
statuses (the final Friday designations, which arrive here before nflverse has them).
Unofficial but public JSON; responses are cached briefly in the local database."""
from __future__ import annotations

import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from . import db, odds as O

BASE = "https://site.api.espn.com/apis/site/v2/sports"
LEAGUES = {"NFL": "football/nfl", "EPL": "soccer/eng.1", "LALIGA": "soccer/esp.1", "SERIEA": "soccer/ita.1",
           "UCL": "soccer/uefa.champions", "UEL": "soccer/uefa.europa"}
NFL_ABBR = {"WSH": "WAS", "LAR": "LA", "JAC": "JAX"}  # ESPN -> nflverse
# what failed on the last all_games() call, for the run notes (a dead feed would otherwise just mean "no games")
_HEALTH: dict = {"failed": {}, "dk_errors": 0}
HEALTH_PREFIX = "ESPN feed:"
# the least time from kickoff to a result: ESPN showing a game as over sooner is a glitch, not a final (Dec 9 2026:
# Vallecano v Ath Bilbao, a rescheduled match, showed as over at 0-0 four hours before kickoff and was graded so)
MIN_LENGTH = {"soccer": pd.Timedelta(minutes=95), "nfl": pd.Timedelta(minutes=140)}
OFF_WORDS = re.compile(r"POSTPONE|CANCEL|ABANDON|SUSPEND|DELAY", re.I)


def played_final(st: dict, kickoff=None, sport: str = "soccer") -> bool:
    """Whether an ESPN status block (status.type: state, completed, name, shortDetail) is a game played to its end.
    ESPN's state is 'post' for postponed, cancelled and abandoned games too (not completed, score 0-0 or blank).
    Needs a known kickoff time at least a game's length ago: without one, nothing shows it could be over."""
    if st.get("state") != "post" or st.get("completed") is False:
        return False
    if OFF_WORDS.search(" ".join(str(st.get(k) or "") for k in ("name", "description", "shortDetail", "detail"))):
        return False
    k = db._utc(kickoff)
    return k is not None and db.now_utc() >= k + MIN_LENGTH.get(sport, MIN_LENGTH["soccer"])


def game_state(st: dict, kickoff=None, sport: str = "soccer") -> str | None:
    """ESPN's state ('pre' / 'in' / 'post'), with 'off' for a game ESPN lists as over that wasn't played to its end
    (postponed, cancelled, abandoned, or shown as over before it could have been): never graded or shown as final."""
    s = st.get("state")
    return "off" if s == "post" and not played_final(st, kickoff, sport) else s


def health_note() -> str:
    """'ESPN feed: ...' when the last all_games() call lost a competition's scoreboard (all or some of its days) or
    couldn't read DraftKings' prices on some games; '' when everything loaded."""
    bits = []
    for comp, (bad, n) in sorted(_HEALTH["failed"].items()):
        if bad and bad >= n:
            bits.append(f"{comp} scoreboard could not be loaded (no games, scores or DraftKings prices from it)")
        elif bad:
            bits.append(f"{comp}: {bad} of {n} days didn't load (games on those days may be missing)")
    if _HEALTH["dk_errors"]:
        bits.append(f"DraftKings' prices couldn't be read on {_HEALTH['dk_errors']} game(s) (ESPN may have changed "
                    "its odds format)")
    return f"{HEALTH_PREFIX} " + "; ".join(bits) if bits else ""


def _get(url: str, ttl_h: float):
    hit = db.cache_get("espn:" + url, ttl_h)
    if hit is not None:
        return hit
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (betmodel)"})
    js = json.loads(urllib.request.urlopen(req, timeout=20).read())
    db.cache_put("espn:" + url, js)
    return js


def scoreboard(comp: str, days: int = 4, dates: list | None = None) -> list[dict]:
    """Games for a competition: ids, status, scores, logos, records, ESPN's own line.
    dates: explicit days (YYYYMMDD) to fetch - used by the free score update."""
    today = pd.Timestamp.today().normalize()
    if dates:
        urls = [f"{BASE}/{LEAGUES[comp]}/scoreboard?dates={d}" for d in sorted(set(dates))]
    elif comp == "NFL":
        # day by day through the coming week: the plain feed is ESPN's "current week", which until about Wednesday
        # is still last week's finished games, so the new week's DraftKings prices and game ids would be missed.
        # From a week back, so the slate's earlier finished games (Thursday's, say) keep their logos and finals.
        urls = [f"{BASE}/{LEAGUES[comp]}/scoreboard?dates={(today + pd.Timedelta(days=i)):%Y%m%d}"
                for i in range(-7, max(days, 8) + 1)]
    else:  # soccer feeds only accept one day per request
        urls = [f"{BASE}/{LEAGUES[comp]}/scoreboard?dates={(today + pd.Timedelta(days=i)):%Y%m%d}"
                for i in range(-1, days + 1)]

    def fetch(u):
        try:
            return _get(u, ttl_h=0.05).get("events", [])  # ~3 minutes: scores and status move
        except Exception:
            return None  # counted below: a feed that fails every time must show in the run notes
    with ThreadPoolExecutor(4) as ex:
        got = list(ex.map(fetch, urls))
    _HEALTH["failed"][comp] = (sum(1 for evs in got if evs is None), len(urls))
    events = [e for evs in got if evs for e in evs]
    out = []
    for e in events:
        c = e["competitions"][0]
        teams = {t["homeAway"]: t for t in c["competitors"]}
        if "home" not in teams or "away" not in teams:
            continue
        st = e["status"]["type"]
        ko = pd.Timestamp(e["date"]).tz_convert(None)
        state = game_state(st, ko, "nfl" if comp == "NFL" else "soccer")
        status = st.get("shortDetail") or st.get("detail")
        if state == "off" and not OFF_WORDS.search(str(status or "")):
            # ESPN's word for it ('Postponed', 'Canceled'); none when it showed as over before it could have been
            # (the pages then show the kickoff time)
            status = st.get("description") if OFF_WORDS.search(str(st.get("description") or "")) else None
        rec = {"espn_id": e["id"], "comp": comp, "date_utc": ko, "state": state, "completed": st.get("completed"),
               "status": status, "espn_line": ((c.get("odds") or [None])[0] or {}).get("details"), "dk": _safe_dk(c)}
        # a soccer knockout decided in extra time / on penalties: bets settle on the 90 minutes (plus stoppage time),
        # so the score kept is the two halves' (ESPN's own score includes extra time)
        nm, sd = str(st.get("name") or "").upper(), str(st.get("shortDetail") or "").upper()
        # whole words only in the short text ('FT-Pens', 'AET'): 'SUSPENDED' has PEN in it
        et = comp != "NFL" and state == "post" and (
            "_AET" in nm or "_PEN" in nm or re.search(r"\b(AET|PENS?)\b", sd) is not None)
        for side, t in teams.items():
            tm = t["team"]
            abbr = tm.get("abbreviation", "")
            rec[f"{side}_name"] = NFL_ABBR.get(abbr, abbr) if comp == "NFL" else tm.get("displayName")
            rec[f"{side}_display"] = tm.get("displayName")
            rec[f"{side}_short"] = tm.get("shortDisplayName") or tm.get("displayName")
            rec[f"{side}_logo"] = tm.get("logo")
            score = t.get("score")
            if et:
                try:
                    halves = [float((x or {}).get("value") or 0) for x in (t.get("linescores") or [])][:2]
                    if len(halves) == 2:
                        score, rec[f"{side}_score_aet"] = str(int(sum(halves))), t.get("score")  # ESPN's, kept
                except (TypeError, ValueError):
                    pass
            rec[f"{side}_score"] = score
            recs = t.get("records") or []
            rec[f"{side}_record"] = recs[0].get("summary") if recs else ""
        out.append(rec)
    return out


def half_goals(comp: str, eid) -> tuple | None:
    """(((home, away) 1st half, (home, away) 2nd half), (home, away) final) for a finished soccer match, from ESPN's
    match summary (the scoreboard feed has no goals by half; the summary's header does), or None: not final, no
    goals by half, or halves that don't account for every goal. After extra time, the 2nd half is the 90 minutes'
    second half (the halves plus both extra-time periods must make the score). Kept for good once found."""
    if not eid or comp == "NFL" or comp not in LEAGUES:
        return None
    key = f"espn:halves1:{eid}"
    hit = db.cache_get(key, 24 * 400)
    if hit is not None:
        h = hit["h"]
        return ((h[0][0], h[0][1]), (h[1][0], h[1][1])), (hit["s"][0], hit["s"][1])
    req = urllib.request.Request(f"{BASE}/{LEAGUES[comp]}/summary?event={eid}",
                                 headers={"User-Agent": "Mozilla/5.0 (betmodel)"})
    js = json.loads(urllib.request.urlopen(req, timeout=20).read())
    c = ((js.get("header") or {}).get("competitions") or [{}])[0]
    st = (c.get("status") or {}).get("type") or {}
    if not st.get("completed") or OFF_WORDS.search(" ".join(str(st.get(k) or "") for k in ("name", "description"))):
        return None
    sides = {t.get("homeAway"): t for t in c.get("competitors") or []}
    try:
        ls = {s: [int(float(x.get("displayValue", x.get("value")))) for x in sides[s].get("linescores") or []]
              for s in ("home", "away")}
        score = tuple(int(float(sides[s]["score"])) for s in ("home", "away"))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    extra = any(x in str(st.get("name") or "").upper() for x in ("_AET", "_PEN"))
    need = 4 if extra else 2  # the periods that must add up to the score
    if min(len(ls["home"]), len(ls["away"])) < need or min(ls["home"] + ls["away"]) < 0:
        return None
    if sum(ls["home"][:need]) != score[0] or sum(ls["away"][:need]) != score[1]:
        return None
    out = ((ls["home"][0], ls["away"][0]), (ls["home"][1], ls["away"][1]))
    fin = (sum(ls["home"][:2]), sum(ls["away"][:2]))  # the 90 minutes' score (bets settle on it)
    db.cache_put(key, {"h": out, "s": fin})
    return out, fin


def _safe_dk(c: dict):
    try:  # an odd odds block must never cost us the scores
        return draftkings(c)
    except Exception:
        _HEALTH["dk_errors"] += 1
        return None


def draftkings(c: dict) -> dict | None:
    """DraftKings' current prices from a scoreboard competition (ESPN's odds provider 100), as decimal odds:
    {'h2h': {H, A[, D]}, 'spreads': {H: (line, price), A: ...}, 'totals': {OVER: (line, price), UNDER: ...}}.
    ESPN shows odds only before kickoff; 'close' there means the current price."""
    o = next((x for x in (c.get("odds") or []) if isinstance(x, dict)
              and str((x.get("provider") or {}).get("id")) == "100"), None)
    if not o:
        return None

    def dec(v):
        try:
            s = str(v).strip().upper()
            return 2.0 if s in ("EVEN", "EV") else O.parse_odds(s)
        except (TypeError, ValueError):
            return None

    def num(v):
        try:
            return float(str(v).strip().lstrip("ouOU"))
        except (TypeError, ValueError):
            return None
    cur = lambda node: (node or {}).get("close") or {}
    h2h, spreads, totals = {}, {}, {}
    ml = o.get("moneyline") or {}
    for side, k in (("home", "H"), ("away", "A"), ("draw", "D")):
        v = dec(cur(ml.get(side)).get("odds"))
        if v:
            h2h[k] = v
    if "D" not in h2h and (o.get("drawOdds") or {}).get("moneyLine") is not None:
        v = dec(o["drawOdds"]["moneyLine"])
        if v:
            h2h["D"] = v
    ps = o.get("pointSpread") or {}
    for side, k in (("home", "H"), ("away", "A")):
        cl = cur(ps.get(side))
        v, ln = dec(cl.get("odds")), num(cl.get("line"))
        if v and ln is not None:
            spreads[k] = (ln, v)
    to = o.get("total") or {}
    for side, k in (("over", "OVER"), ("under", "UNDER")):
        cl = cur(to.get(side))
        v, ln = dec(cl.get("odds")), num(cl.get("line"))
        if v and ln is not None:
            totals[k] = (ln, v)
    return {"h2h": h2h, "spreads": spreads, "totals": totals} if (h2h or spreads or totals) else None


def nfl_injuries(event_ids: list[str]) -> dict:
    """{team_abbr: [{'player','pos','status'}]} from each game's ESPN summary (cached 20 minutes, so the runs
    every half hour before kickoff pick up the inactives list as soon as it's out)."""
    def one(eid):
        try:
            return _get(f"{BASE}/football/nfl/summary?event={eid}", ttl_h=1 / 3)
        except Exception:
            return {}
    out = {}
    with ThreadPoolExecutor(4) as ex:
        for js in ex.map(one, event_ids):
            for team in js.get("injuries", []) or []:
                abbr = (team.get("team") or {}).get("abbreviation", "")
                abbr = NFL_ABBR.get(abbr, abbr)
                for i in team.get("injuries", []):
                    a = i.get("athlete") or {}
                    out.setdefault(abbr, []).append({"player": a.get("displayName"),
                                                     "pos": (a.get("position") or {}).get("abbreviation"),
                                                     "status": i.get("status")})
    return out


def all_games(comps: list[str], dates: dict | None = None) -> list[dict]:
    """dates: optional {comp: [YYYYMMDD, ...]} to fetch specific days instead of the default window.
    What failed is kept for health_note()."""
    _HEALTH["failed"].clear()
    _HEALTH["dk_errors"] = 0
    games = []
    for c in comps:
        try:
            games += scoreboard(c, dates=(dates or {}).get(c))
        except Exception as e:
            print(f"  ! ESPN {c}: {e}")
            _HEALTH["failed"][c] = (1, 1)
    return games
