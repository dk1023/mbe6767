"""Soccer player props beyond goalscorers - shots, shots on target, assists, score or assist - from every player's
matches in ESPN's box scores, for DraftKings' milestone prices (1+, 2+, ...).

History   ESPN's match summaries (Premier League, La Liga, Serie A, Champions and Europa League; this season and
          last): who started, when each substitute came on or went off (and red cards), so his minutes; his shots,
          shots on target, goals and assists; each team's shots for and against. Built up 700 matches a run
          (newest first), then kept current. GitHub's runs build it (their database is the one kept).
Model     his rate per 90 minutes (his appearances counting less the older they are, pulled toward his position's
          rate while he has few minutes) x his expected minutes (a starter's usual minutes when he starts, a
          substitute's when he comes on, at 1.3-1.7x his usual rate: games open up late) x how many shots the
          opponent allows (recent matches; home 6% more, away 6% fewer). Then negative binomial for shots and shots
          on target (they vary more than Poisson allows), Poisson for goals and assists. Until ESPN has the lineups
          (about an hour before kickoff) his chance of starting comes from his last 10 appearances. Every chance is
          'if he plays'.
Tested    on 2,101 matches (Aug 2025 - Dec 2026), each predicted from the matches before it only: settings tuned on
          Feb-Jun 2026, then scored on Sep 1 - Dec 4 2026 (16,107 player-matches, lineups known):
            shots 1+        said 47.6%, happened 48.5%; log-loss 0.559 (his position's average alone: 0.596)
            shots 2+        said 22.2%, happened 23.1%; 0.426 (0.469)
            on target 1+    said 23.3%, happened 23.5%; 0.471 (0.490)
            assists 1+      said 6.4%, happened 6.2%;   0.219 (0.224)
            goal or assist  said 14.0%, happened 13.8%; 0.359 (one flat chance for all: 0.402)
          and calibrated through the range (starters' shots 1+: 53.3% said, 54.3% happened). Last season's matches
          help (shots 1+ 0.559 with them, 0.576 without), so both seasons are kept.
No exchange lists shots or shots on target, so those are information: DraftKings' last price before kickoff is
logged next to the model's chance and graded once the match is in the history (prop_log_view), which is how the
model gets tested against DraftKings. Assists and score-or-assist have Kalshi markets (Premier and Champions League):
those can be bets, by the goalscorers' rules (props_soccer), with this model shown beside them for information.
"""
from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from . import db

ESPN = "https://site.api.espn.com/apis/site/v2/sports/soccer"
COMPS = {"EPL": "eng.1", "LALIGA": "esp.1", "SERIEA": "ita.1", "UCL": "uefa.champions", "UEL": "uefa.europa"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS soccer_player_games (
    espn_id TEXT, comp TEXT, date TEXT, team_id TEXT, opp_id TEXT, home INTEGER, athlete_id TEXT, pos TEXT,
    started INTEGER, minutes REAL, shots INTEGER, sot INTEGER, goals INTEGER, assists INTEGER,
    PRIMARY KEY (espn_id, athlete_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS soccer_players (athlete_id TEXT PRIMARY KEY, player TEXT) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS soccer_team_games (
    espn_id TEXT, comp TEXT, date TEXT, team_id TEXT, team TEXT, opp_id TEXT, home INTEGER, extra_time INTEGER,
    shots INTEGER, sot INTEGER, goals INTEGER, opp_shots INTEGER, opp_sot INTEGER,
    PRIMARY KEY (espn_id, team_id)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS soccer_espn_days (comp TEXT, day TEXT, done INTEGER, PRIMARY KEY (comp, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS soccer_espn_games (
    espn_id TEXT PRIMARY KEY, comp TEXT, date TEXT, done INTEGER DEFAULT 0, tries INTEGER DEFAULT 0) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS soccer_prop_log (
    comp TEXT, game_date TEXT, home TEXT, away TEXT, kickoff TEXT, espn_id TEXT, team TEXT, team_id TEXT,
    player TEXT, athlete_id TEXT, stat TEXT, k INTEGER, odds REAL, first_odds REAL, p_model REAL, role TEXT,
    p_kal REAL, rec INTEGER, first_at TEXT, last_at TEXT, result INTEGER, played INTEGER, graded_at TEXT,
    PRIMARY KEY (game_date, home, away, player, stat, k));
"""
PLAYER_COLS = ["espn_id", "comp", "date", "team_id", "opp_id", "home", "athlete_id", "pos", "started", "minutes",
               "shots", "sot", "goals", "assists"]
TEAM_COLS = ["espn_id", "comp", "date", "team_id", "team", "opp_id", "home", "extra_time", "shots", "sot", "goals",
             "opp_shots", "opp_sot"]
MAX_TRIES = 5        # a finished match whose summary won't parse is given up after this many runs
KEEP_DAYS = 730      # history older than this is dropped (two seasons are kept)


def _fetch(url: str, timeout: float = 25):
    """ESPN's JSON, not cached (summaries are big; only what's taken from them is kept)."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (oddsea)", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _minute(clock) -> int | None:
    """'73'' -> 73, '90'+3'' -> 90 (added time isn't counted: minutes are out of 90, or 120 with extra time)."""
    m = re.match(r"\s*(\d+)", str((clock or {}).get("displayValue") if isinstance(clock, dict) else clock or ""))
    return int(m.group(1)) if m else None


def _num(v):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------------ one match
def parse_summary(js: dict, comp: str, espn_id) -> tuple[list[dict], list[dict]] | None:
    """(player rows, team rows) from a finished match's ESPN summary; None when it isn't final or has no lineups.
    Minutes: a starter plays from 0 until he's substituted or sent off, a substitute from the minute he came on;
    out of 90 (120 after extra time). A player who didn't get on isn't a row."""
    comp0 = ((js.get("header") or {}).get("competitions") or [{}])[0]
    st = (comp0.get("status") or {}).get("type") or {}
    if not st.get("completed"):
        return None
    name = str(st.get("name") or "").upper()
    if "POSTPONED" in name or "CANCELED" in name or "ABANDONED" in name:
        return None
    extra = int("_AET" in name or "_PEN" in name or "EXTRA" in name)
    end = 120 if extra else 90
    date = str(comp0.get("date") or "")[:16]
    teams = {}
    for c in comp0.get("competitors") or []:
        t = c.get("team") or {}
        teams[str(t.get("id"))] = {"name": t.get("displayName"), "home": int(c.get("homeAway") == "home"),
                                   "goals": _num(c.get("score"))}
    if len(teams) != 2:
        return None
    box = {}
    for t in (js.get("boxscore") or {}).get("teams") or []:
        sts = {s.get("name"): s.get("displayValue") for s in t.get("statistics") or []}
        box[str((t.get("team") or {}).get("id"))] = (_num(sts.get("totalShots")), _num(sts.get("shotsOnTarget")))
    players = []
    for ro in js.get("rosters") or []:
        tid = str((ro.get("team") or {}).get("id"))
        if tid not in teams:
            continue
        opp = next(k for k in teams if k != tid)
        for p in ro.get("roster") or []:
            if not (p.get("starter") or p.get("subbedIn")):
                continue
            s = {x.get("name"): x.get("value", x.get("displayValue")) for x in p.get("stats") or []}
            if "totalShots" not in s:
                continue
            plays = p.get("plays") or []
            subs = sorted(m for pl in plays if pl.get("substitution") and (m := _minute(pl.get("clock"))) is not None)
            reds = [m for pl in plays if pl.get("redCard") and (m := _minute(pl.get("clock"))) is not None]
            if p.get("starter"):
                on = 0
                off = subs[0] if p.get("subbedOut") and subs else end
            else:
                on = subs[0] if subs else end - 20
                off = subs[1] if p.get("subbedOut") and len(subs) > 1 else end
            if reds:
                off = min(off, min(reds))
            a = p.get("athlete") or {}
            players.append({"espn_id": str(espn_id), "comp": comp, "date": date, "team_id": tid, "opp_id": opp,
                            "home": teams[tid]["home"], "athlete_id": str(a.get("id")), "player": a.get("displayName"),
                            "pos": (p.get("position") or {}).get("abbreviation"), "started": int(bool(p.get("starter"))),
                            "minutes": float(max(1, min(off, end) - min(on, end))),
                            "shots": _num(s.get("totalShots")), "sot": _num(s.get("shotsOnTarget")),
                            "goals": _num(s.get("totalGoals")), "assists": _num(s.get("goalAssists"))})
    if not players:
        return None
    team_rows = []
    for tid, t in teams.items():
        opp = next(k for k in teams if k != tid)
        mine = [r for r in players if r["team_id"] == tid]
        theirs = [r for r in players if r["team_id"] == opp]
        sh, so = box.get(tid) or (None, None)
        osh, oso = box.get(opp) or (None, None)
        team_rows.append({"espn_id": str(espn_id), "comp": comp, "date": date, "team_id": tid, "team": t["name"],
                          "opp_id": opp, "home": t["home"], "extra_time": extra,
                          "shots": sh if sh is not None else sum(r["shots"] or 0 for r in mine),
                          "sot": so if so is not None else sum(r["sot"] or 0 for r in mine),
                          "goals": t["goals"],
                          "opp_shots": osh if osh is not None else sum(r["shots"] or 0 for r in theirs),
                          "opp_sot": oso if oso is not None else sum(r["sot"] or 0 for r in theirs)})
    return players, team_rows


# ------------------------------------------------------------------------------------------------ which matches
def season_days(comp: str, ref_day: str) -> tuple[int | None, list[str]]:
    """(season year, every match day YYYYMMDD) of the season that ref_day (YYYYMMDD) falls in, from ESPN's calendar:
    the leagues list their match days, the UEFA competitions their phases (every day in them, then)."""
    js = _fetch(f"{ESPN}/{COMPS[comp]}/scoreboard?dates={ref_day}")
    lg = (js.get("leagues") or [{}])[0]
    out = set()
    for x in lg.get("calendar") or []:
        if isinstance(x, str):
            out.add(x[:10].replace("-", ""))
            continue
        for ph in (x.get("entries") or [x]):
            try:
                a, b = pd.Timestamp(ph["startDate"]), pd.Timestamp(ph["endDate"])
            except (KeyError, TypeError, ValueError):
                continue
            out.update(d.strftime("%Y%m%d") for d in pd.date_range(a.normalize(), b.normalize(), freq="D"))
    year = (lg.get("season") or {}).get("year")
    return (int(year) if year else None), sorted(out)


def day_events(comp: str, day: str) -> list[dict]:
    """[{espn_id, date, state}] for one competition's matches on one day. A match ESPN lists as over that wasn't
    played to its end (postponed, cancelled, abandoned, or over before it could have been) is 'off', not 'post'."""
    from .espn import game_state
    js = _fetch(f"{ESPN}/{COMPS[comp]}/scoreboard?dates={day}")
    return [{"espn_id": str(e["id"]), "date": str(e.get("date") or "")[:16],
             "state": game_state((e.get("status") or {}).get("type") or {}, e.get("date"))}
            for e in js.get("events") or []]


def summary_rows(comp: str, espn_id) -> tuple[list[dict], list[dict]] | None:
    return parse_summary(_fetch(f"{ESPN}/{COMPS[comp]}/summary?event={espn_id}"), comp, espn_id)


def _calendar(comp: str, which: str, ref: str, ttl_h: float):
    key = f"sstats:cal:{comp}:{which}"
    hit = db.cache_get(key, ttl_h)
    if hit is not None:
        return hit["year"], hit["days"]
    year, days = season_days(comp, ref)
    db.cache_put(key, {"year": year, "days": days})
    return year, days


def update(max_matches: int = 700, threads: int = 8) -> str:
    """Bring the history up to date: this season's and last season's match days from ESPN's calendars, each day's
    finished matches, then their summaries (newest first, at most max_matches a run). Returns a note ('' when
    nothing was added)."""
    t0 = time.time()
    with db.connect() as con:
        con.executescript(SCHEMA)
    today = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()
    flag = "repair:sstats-early:v1"
    if db.cache_get(flag, 24 * 3650) is None:  # once (Dec 9 2026): a match ESPN showed as over before it was played
        with db.connect() as con:  # (Vallecano v Ath Bilbao) used up its tries unplayed; recent ones get them back
            n = con.execute("UPDATE soccer_espn_games SET tries=0 WHERE done=0 AND tries > 0 AND date >= ?",
                            (str(today - pd.Timedelta(days=14))[:10],)).rowcount
        db.cache_put(flag, {"at": db.now(), "retried": n})
    ts = today.strftime("%Y%m%d")
    errs, days = [], []
    for comp in COMPS:
        try:
            year, cur = _calendar(comp, "current", ts, 24)
            days += [(comp, d) for d in cur if d <= ts]
            if year:
                _, prev = _calendar(comp, str(year - 1), f"{year}0301", 24 * 400)
                days += [(comp, d) for d in prev if d <= ts]
        except Exception as e:
            errs.append(f"{comp} calendar ({type(e).__name__})")
    with db.connect() as con:
        done = {(c, d) for c, d in con.execute("SELECT comp, day FROM soccer_espn_days WHERE done=1")}
    todo = sorted({x for x in days if x not in done}, key=lambda x: x[1], reverse=True)

    def scan(cd):
        try:
            return cd, day_events(*cd)
        except Exception:
            return cd, None
    with ThreadPoolExecutor(threads) as ex:
        scanned = list(ex.map(scan, todo))
    day_rows, games = [], []
    for (c, d), evs in scanned:
        if evs is None:
            continue
        age = (today - pd.Timestamp(d)).days
        # a day is done once it's 2+ days back with every match final (or 4+ days back: the rest were postponed)
        day_rows.append((c, d, int(age >= 4 or (age >= 2 and all(e["state"] == "post" for e in evs)))))
        games += [(e["espn_id"], c, e["date"]) for e in evs if e["state"] == "post"]
    with db.connect() as con:
        con.executemany("INSERT OR REPLACE INTO soccer_espn_days VALUES (?,?,?)", day_rows)
        con.executemany("INSERT OR IGNORE INTO soccer_espn_games (espn_id, comp, date) VALUES (?,?,?)", games)
        want = con.execute("SELECT espn_id, comp FROM soccer_espn_games WHERE done=0 AND tries < ? "
                           "ORDER BY date DESC LIMIT ?", (MAX_TRIES, max_matches)).fetchall()

    def one(x):
        try:
            return x, summary_rows(x[1], x[0])
        except Exception:
            return x, None
    with ThreadPoolExecutor(threads) as ex:
        got = list(ex.map(one, want))
    P, T, ok, bad = [], [], [], []
    for (eid, _), rows in got:
        if rows:
            P += rows[0]
            T += rows[1]
            ok.append((eid,))
        else:
            bad.append((eid,))
    cut = str(today - pd.Timedelta(days=KEEP_DAYS))[:10]
    with db.connect() as con:
        con.executemany(f"INSERT OR REPLACE INTO soccer_player_games ({', '.join(PLAYER_COLS)}) VALUES "
                        f"({', '.join('?' * len(PLAYER_COLS))})", [[r[c] for c in PLAYER_COLS] for r in P])
        con.executemany("INSERT OR REPLACE INTO soccer_players VALUES (?,?)", {(r["athlete_id"], r["player"]) for r in P})
        con.executemany(f"INSERT OR REPLACE INTO soccer_team_games ({', '.join(TEAM_COLS)}) VALUES "
                        f"({', '.join('?' * len(TEAM_COLS))})", [[r[c] for c in TEAM_COLS] for r in T])
        con.executemany("UPDATE soccer_espn_games SET done=1 WHERE espn_id=?", ok)
        con.executemany("UPDATE soccer_espn_games SET tries=tries+1 WHERE espn_id=?", bad)
        for tbl in ("soccer_player_games", "soccer_team_games", "soccer_espn_games"):
            con.execute(f"DELETE FROM {tbl} WHERE date < ?", (cut,))
        con.execute("DELETE FROM soccer_espn_days WHERE day < ?", (cut.replace("-", ""),))
        n_all = con.execute("SELECT COUNT(*) FROM soccer_team_games").fetchone()[0] // 2
        left = con.execute("SELECT COUNT(*) FROM soccer_espn_games WHERE done=0 AND tries < ?", (MAX_TRIES,)).fetchone()[0]
    if not ok and not errs:
        return ""
    note = (f"Soccer player history (ESPN): {len(ok):,} matches added, {n_all:,} kept"
            + (f", {left:,} still to add" if left else "") + f" ({time.time() - t0:.0f}s)")
    return note + (f"; {', '.join(errs[:3])} didn't load" if errs else "")


# ------------------------------------------------------------------------------------------------ the model
STATS = ("shots", "sot", "goals", "assists")
STAT_OF = {"shots": ("shots",), "sot": ("sot",), "goal": ("goals",), "assist": ("assists",), "soa": ("goals", "assists")}
CFG = {"shots": (32.0, 3.0, 0.15, 1.4), "sot": (32.0, 6.0, 0.10, 1.4), "goals": (16.0, 12.0, 0.0, 1.3),
       "assists": (16.0, 12.0, 0.0, 1.7)}  # half-life (appearances), prior (full matches), NB dispersion, sub's boost
HOME_F = (1.06, 0.94)
TEAM_HL = 10.0               # matches: a team's shots allowed lately
START_MIN, SUB_MIN = 78.0, 18.0
ROSTER_DAYS = 200            # a team's players: those whose latest match for it is this recent


def group(code) -> str | None:
    """ESPN's position code (CD-L, AM-R, F, ...) to a group with its own prior rate; substitutes show 'SUB'."""
    c = str(code or "").upper()
    if c in ("", "SUB", "NAN", "NONE"):
        return None
    if c.startswith("G"):
        return "GK"
    if "CD" in c or "CB" in c or c in ("LB", "RB", "D", "SW") or c.endswith("WB"):
        return "DEF"
    if c.startswith("AM") or c in ("LM", "RM", "LW", "RW", "W"):
        return "AM"
    if c.startswith("DM") or c.startswith("CM") or c == "M":
        return "MID"
    if c.startswith("F") or "CF" in c or c in ("ST", "LF", "RF", "S"):
        return "FWD"
    return None


def p_atleast(lam: float, k: int, alpha: float = 0.0) -> float:
    """P(X >= k): Poisson (alpha 0) or negative binomial with variance lam + alpha * lam^2."""
    lam = max(float(lam), 1e-9)
    if k <= 0:
        return 1.0
    cdf = 0.0
    if alpha <= 0:
        term = math.exp(-lam)
        for j in range(k):
            cdf += term
            term *= lam / (j + 1)
    else:
        r = 1.0 / alpha
        p = r / (r + lam)
        for j in range(k):
            cdf += math.exp(math.lgamma(j + r) - math.lgamma(r) - math.lgamma(j + 1) + r * math.log(p)
                            + j * math.log(1 - p))
    return min(1.0, max(0.0, 1.0 - cdf))


class Model:
    """Each player's rates and minutes and each team's shots allowed, from the history (all of it, or only matches
    before `before`, for testing)."""

    def __init__(self, before=None):
        with db.connect() as con:
            con.executescript(SCHEMA)
            P = pd.read_sql_query("SELECT g.*, p.player FROM soccer_player_games g "
                                  "LEFT JOIN soccer_players p USING (athlete_id)", con)
            T = pd.read_sql_query("SELECT * FROM soccer_team_games", con)
        if before is not None:
            cut = str(pd.Timestamp(before))[:16].replace(" ", "T")
            P, T = P[P["date"] < cut], T[T["date"] < cut]
        if P.empty or T.empty:
            raise RuntimeError("no player history from ESPN yet")
        P = P.sort_values(["date", "espn_id"]).reset_index(drop=True)
        for c in ("minutes", "shots", "sot", "goals", "assists", "started"):
            P[c] = pd.to_numeric(P[c], errors="coerce").fillna(0)
        P["grp"] = P["pos"].map(group)
        self.prior = {}
        for st in STATS:  # per 90 by position (from starts: a substitute's position isn't given)
            tot = P.dropna(subset=["grp"]).groupby("grp")[[st, "minutes"]].sum()
            self.prior[st] = (tot[st] / tot["minutes"].clip(lower=1) * 90).to_dict()
            self.prior[st]["ALL"] = float(P[st].sum() / max(P["minutes"].sum(), 1) * 90)
        aid = P["athlete_id"]
        ago = P.groupby("athlete_id").cumcount(ascending=False)  # 0 = his latest appearance
        m90 = P["minutes"] / 90.0
        out = pd.DataFrame(index=pd.Index(aid.unique(), name="athlete_id"))
        for st, (hl, _, _, _) in CFG.items():
            w = 0.5 ** (ago / hl)
            out[f"{st}_n"] = (w * P[st]).groupby(aid).sum()
            out[f"{st}_d"] = (w * m90).groupby(aid).sum()
        last = P.groupby("athlete_id").tail(1).set_index("athlete_id")
        out["team_id"], out["last"], out["player"] = last["team_id"], last["date"], last["player"]
        starts, subs = P[P["started"] == 1], P[P["started"] == 0]
        out["grp"] = starts.dropna(subset=["grp"]).groupby("athlete_id")["grp"].last()
        out["start_min"] = starts.groupby("athlete_id").tail(8).groupby("athlete_id")["minutes"].mean()
        out["sub_min"] = subs.groupby("athlete_id").tail(8).groupby("athlete_id")["minutes"].mean()
        l10 = P.groupby("athlete_id").tail(10)
        out["starts10"] = l10.groupby("athlete_id")["started"].sum()
        out["apps10"] = l10.groupby("athlete_id").size()
        out["apps"] = P.groupby("athlete_id").size()
        self.p = out
        self.P, self._ix = P, None  # every appearance, for the prop sheets' seasons (history)
        T = T.sort_values("date").reset_index(drop=True)
        for c in ("shots", "opp_shots"):
            T[c] = pd.to_numeric(T[c], errors="coerce")
        T = T.dropna(subset=["shots", "opp_shots"])
        w = 0.5 ** (T.groupby("team_id").cumcount(ascending=False) / TEAM_HL)
        self.allowed = (w * T["opp_shots"]).groupby(T["team_id"]).sum() / w.groupby(T["team_id"]).sum()
        self.t_n = T.groupby("team_id").size()
        self.t_name = T.groupby("team_id")["team"].last()
        self.lg_shots = float(T["shots"].mean())
        self.newest = str(P["date"].max())

    # -------------------------------------------------------------------------------- names
    def team_ids(self, resolve) -> dict:
        """{the model's team name: ESPN team id}, through the model's own name matching."""
        out = {}
        for tid, name in self.t_name.items():
            try:
                out.setdefault(resolve(name), str(tid))
            except (SystemExit, Exception):
                continue
        return out

    def roster(self, team_id) -> dict:
        """{normalised name: athlete id} for a team's players (latest match for it in the last ROSTER_DAYS days)."""
        from .props import norm
        if team_id is None:
            return {}
        recent = str(pd.Timestamp(self.newest[:10]) - pd.Timedelta(days=ROSTER_DAYS))[:10]
        x = self.p[(self.p["team_id"] == str(team_id)) & (self.p["last"] >= recent)]
        return {norm(n): a for a, n in x["player"].items() if n}

    # -------------------------------------------------------------------------------- chances
    def opp_factor(self, opp_id) -> float:
        if opp_id is None or int(self.t_n.get(str(opp_id), 0)) < 4:
            return 1.0
        return float(np.clip(self.allowed[str(opp_id)] / self.lg_shots, 0.5, 1.8))

    def lam(self, aid, st: str, started: bool, opp_id, home: bool) -> float:
        """His expected count of one stat (shots / sot / goals / assists) if he starts or comes on."""
        r = self.p.loc[aid]
        hl, K, _, boost = CFG[st]
        grp = r["grp"] if isinstance(r["grp"], str) else None
        prior = self.prior[st].get(grp, self.prior[st]["ALL"]) if grp else self.prior[st]["ALL"]
        rate = (r[f"{st}_n"] + K * prior) / (r[f"{st}_d"] + K)
        if started:
            mins = min(90.0, float(r["start_min"])) if pd.notna(r["start_min"]) else START_MIN
        else:
            mins = min(60.0, float(r["sub_min"])) if pd.notna(r["sub_min"]) else SUB_MIN
        f = self.opp_factor(opp_id) * (HOME_F[0] if home else HOME_F[1])
        return float(rate * mins / 90.0 * (1.0 if started else boost) * f)

    def chance(self, aid, stat: str, k: int, opp_id, home: bool, role: str | None = None):
        """(P(k+ | he plays), expected count, minutes he's expected to play) for a DraftKings stat (shots, sot,
        goal, assist, soa). role: 'start' / 'bench' from a confirmed lineup, else None (his recent starts decide).
        None when he isn't in the history."""
        if aid is None or aid not in self.p.index:
            return None
        sts = STAT_OF[stat]
        alpha = CFG[sts[0]][2] if len(sts) == 1 else 0.0

        def at(started):
            lam = sum(self.lam(aid, s, started, opp_id, home) for s in sts)
            return p_atleast(lam, k, alpha), lam
        r = self.p.loc[aid]
        sm = min(90.0, float(r["start_min"])) if pd.notna(r["start_min"]) else START_MIN
        bm = min(60.0, float(r["sub_min"])) if pd.notna(r["sub_min"]) else SUB_MIN
        if role == "start":
            p, lam = at(True)
            return p, lam, sm
        if role == "bench":
            p, lam = at(False)
            return p, lam, bm
        ps = (float(r["starts10"]) + 1) / (float(r["apps10"]) + 2)
        (p1, l1), (p0, l0) = at(True), at(False)
        return ps * p1 + (1 - ps) * p0, ps * l1 + (1 - ps) * l0, ps * sm + (1 - ps) * bm

    # -------------------------------------------------------------------------------- a prop sheet's season
    HIST_SRC = (("min", "minutes"), ("st", "started"), ("goal", "goals"), ("assist", "assists"), ("shots", "shots"),
                ("sot", "sot"))  # (the sheet's column, the history's): the sheet's names are DraftKings' stats

    def history(self, aid, before, last: int = 20) -> dict:
        """A prop sheet's view of his season: his matches this season (from July 1) before the day of `before`, so
        never the match itself, newest last, up to `last`, in every competition the history has: [date, opponent,
        minutes, started, goals, assists, shots, shots on target]. Also last season's averages a match and his
        position group. {} when he has no matches this season or last."""
        if self._ix is None:
            self._ix = self.P.groupby("athlete_id").indices
        ix = self._ix.get(str(aid))
        if ix is None or not len(ix):
            return {}
        g = self.P.iloc[ix]
        b = pd.Timestamp(before)
        y = b.year if b.month >= 7 else b.year - 1
        start, day = f"{y}-07-01", str(b)[:10]
        cur = g[(g["date"] >= start) & (g["date"] < day)].tail(last)
        prev = g[(g["date"] >= f"{y - 1}-07-01") & (g["date"] < start)]
        if cur.empty and prev.empty:
            return {}
        rows = [[str(r["date"])[:10], str(self.t_name.get(str(r["opp_id"]), "") or "")]
                + [int(round(float(r[s]))) for _, s in self.HIST_SRC] for r in cur.to_dict("records")]
        ly = {c: round(float(prev[s].mean()), 2) for c, s in self.HIST_SRC} if len(prev) else {}
        grp = self.p.at[str(aid), "grp"] if str(aid) in self.p.index else None
        return {"sport": "soccer", "pos": grp if isinstance(grp, str) else "", "season": int(y),
                "cols": [c for c, _ in self.HIST_SRC], "rows": rows, "ly": ly, "ly_n": int(len(prev))}


def lineup(comp: str, espn_id) -> dict | None:
    """{ESPN team id: {'start': athlete ids, 'bench': athlete ids}} once ESPN has both lineups (about an hour before
    kickoff), else None."""
    if comp not in COMPS or not espn_id:
        return None
    try:
        js = _fetch(f"{ESPN}/{COMPS[comp]}/summary?event={espn_id}", timeout=15)
    except Exception:
        return None
    out = {}
    for ro in js.get("rosters") or []:
        ids = [(str((p.get("athlete") or {}).get("id")), bool(p.get("starter"))) for p in ro.get("roster") or []]
        start = {a for a, s in ids if s}
        if len(start) < 11:
            return None
        out[str((ro.get("team") or {}).get("id"))] = {"start": start, "bench": {a for a, s in ids if not s}}
    return out if len(out) == 2 else None


# ------------------------------------------------------------------------------------------------ the price log
LOG_COLS = ["comp", "game_date", "home", "away", "kickoff", "espn_id", "team", "team_id", "player", "athlete_id",
            "stat", "k", "odds", "first_odds", "p_model", "role", "p_kal", "rec", "first_at", "last_at"]
LOG_ODDS = (1.15, 11.0)   # prices logged: about -650 to +1000 (the long shots and sure things say little)


def log_prices(rows: list[dict]) -> int:
    """DraftKings' soccer prop prices with the model's chance, one row per player / stat / milestone per match:
    its first and its last price before kickoff (the last is what's graded), the model's latest chance, and
    Kalshi's when it lists one. Returns how many rows were written."""
    rows = [r for r in rows if LOG_ODDS[0] <= float(r["odds"]) <= LOG_ODDS[1]
            and (r.get("p_model") is not None or r.get("p_kal") is not None)]
    if not rows:
        return 0
    t = db.now()
    sql = (f"INSERT INTO soccer_prop_log ({', '.join(LOG_COLS)}) VALUES ({', '.join('?' * len(LOG_COLS))}) "
           "ON CONFLICT (game_date, home, away, player, stat, k) DO UPDATE SET odds=excluded.odds, "
           "p_model=COALESCE(excluded.p_model, p_model), role=COALESCE(excluded.role, role), "
           "p_kal=COALESCE(excluded.p_kal, p_kal), rec=MAX(COALESCE(rec, 0), COALESCE(excluded.rec, 0)), "
           "espn_id=COALESCE(excluded.espn_id, espn_id), athlete_id=COALESCE(excluded.athlete_id, athlete_id), "
           "team_id=COALESCE(excluded.team_id, team_id), kickoff=excluded.kickoff, last_at=excluded.last_at")
    vals = [[str(r["kickoff"]) if c == "kickoff" else r["odds"] if c == "first_odds" else t if c in ("first_at", "last_at")
             else int(bool(r.get("rec"))) if c == "rec" else r.get(c) for c in LOG_COLS] for r in rows]
    with db.connect() as con:
        con.executescript(SCHEMA)
        con.executemany(sql, vals)
    return len(vals)


def grade_log() -> int:
    """Each logged price's result once its match is in the history: his count of the stat, or 'didn't play'
    (DraftKings voids those). Returns how many were graded."""
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    with db.connect() as con:
        con.executescript(SCHEMA)
        rows = con.execute("SELECT rowid, espn_id, team_id, athlete_id, kickoff, stat FROM soccer_prop_log "
                           "WHERE graded_at IS NULL AND kickoff < ?", (str(now - pd.Timedelta(hours=3))[:19],)).fetchall()
        if not rows:
            return 0
        tg = pd.read_sql_query("SELECT espn_id, team_id, date FROM soccer_team_games", con)
        tg["date"] = pd.to_datetime(tg["date"], errors="coerce")
        out = []
        for rid, eid, tid, aid, ko, stat in rows:
            if not eid or not con.execute("SELECT 1 FROM soccer_team_games WHERE espn_id=?", (eid,)).fetchone():
                cand = tg[(tg["team_id"] == str(tid)) & ((tg["date"] - pd.Timestamp(ko)).abs() <= pd.Timedelta(hours=36))]
                eid = str(cand["espn_id"].iloc[0]) if len(cand) else None
            if eid is None:
                if pd.Timestamp(ko) < now - pd.Timedelta(days=5):  # the match never came in (postponed?)
                    out.append((None, None, db.now(), rid))
                continue
            if aid is None:
                out.append((None, None, db.now(), rid))
                continue
            r = con.execute("SELECT shots, sot, goals, assists FROM soccer_player_games WHERE espn_id=? AND athlete_id=?",
                            (eid, str(aid))).fetchone()
            if r is None:
                out.append((None, 0, db.now(), rid))
                continue
            v = {"shots": r[0], "sot": r[1], "goal": r[2], "assist": r[3], "soa": (r[2] or 0) + (r[3] or 0)}.get(stat)
            out.append((v, 1, db.now(), rid))
        con.executemany("UPDATE soccer_prop_log SET result=?, played=?, graded_at=? WHERE rowid=?", out)
    return sum(1 for v, pl, _, _ in out if pl == 1)


VALUE_EDGE = 0.05  # 'the model says value': its chance x DraftKings' price - 1 at least this


def log_frame() -> pd.DataFrame:
    with db.connect() as con:
        con.executescript(SCHEMA)
        return pd.read_sql_query("SELECT * FROM soccer_prop_log", con)


def log_table(d: pd.DataFrame | None = None) -> pd.DataFrame:
    """Graded prices (he played) by stat: the model's average chance, DraftKings' (its price's, margin included),
    what happened, and the record betting $1 where the model said DraftKings' price had value."""
    d = log_frame() if d is None else d
    g = d[(d["played"] == 1) & d["result"].notna() & d["p_model"].notna()].copy() if len(d) else d
    if g.empty:
        return pd.DataFrame()
    g["hit"] = (g["result"] >= g["k"]).astype(float)
    g["dk"] = 1 / g["odds"]
    g["ev"] = g["p_model"] * g["odds"] - 1
    g["pnl"] = np.where(g["hit"] == 1, g["odds"] - 1, -1.0)
    rows = []
    for st in ("shots", "sot", "assist", "soa", "goal"):
        x = g[g["stat"] == st]
        if x.empty:
            continue
        v = x[x["ev"] >= VALUE_EDGE]
        rows.append({"stat": st, "prices": len(x), "model": x["p_model"].mean(), "dk": x["dk"].mean(),
                     "happened": x["hit"].mean(), "value_n": len(v), "value_won": v["hit"].mean() if len(v) else None,
                     "value_roi": v["pnl"].mean() if len(v) else None})
    return pd.DataFrame(rows).set_index("stat")


STAT_LABEL = {"shots": "Shots", "sot": "Shots on target", "assist": "Assists", "soa": "Goal or assist", "goal": "Goals"}


def log_view():
    """Results card: how the soccer prop model has done against DraftKings' last prices before kickoff."""
    from htmltools import tags
    d = log_frame()
    if d.empty:
        return None
    t = log_table(d)
    head = tags.h6("Soccer player props: the model against DraftKings")
    n_g = int((d["played"] == 1).sum())
    stat = tags.div(f"{len(d):,} DraftKings soccer prop prices logged (last price before kickoff, with the model's "
                    f"chance) · {n_g:,} graded (he played)", class_="note")
    if t.empty:
        return tags.div(head, stat, class_="hcard")
    pc = lambda v: "-" if v is None or pd.isna(v) else f"{v:.1%}"
    rows = [tags.tr(tags.td(STAT_LABEL.get(k, k)), tags.td(f"{int(r.prices):,}"), tags.td(pc(r.model)), tags.td(pc(r.dk)),
                    tags.td(pc(r.happened)), tags.td(f"{int(r.value_n):,}"), tags.td(pc(r.value_won)),
                    tags.td(tags.span(f"{r.value_roi:+.1%}", class_="ev-pos" if r.value_roi > 0 else "ev-neg")
                            if r.value_roi is not None and pd.notna(r.value_roi) else "-")) for k, r in t.iterrows()]
    return tags.div(head, stat, tags.div(tags.table(
        tags.thead(tags.tr(*[tags.th(x) for x in ("Prop", "Prices", "Model said", "DraftKings said", "Happened",
                                                  f"Model value {VALUE_EDGE:.0%}+", "Won", "Return")])),
        tags.tbody(*rows), class_="bk"), class_="sect"),
        tags.div("DraftKings' chance is its price's (its margin included, so it runs high). 'Model value': the model's "
                 f"chance times DraftKings' price at least {VALUE_EDGE:.0%} over even; Return is the average profit "
                 "betting $1 on each of those. Information only: none of these are tracked bets.", class_="note"),
        class_="hcard")
