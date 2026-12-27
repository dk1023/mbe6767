"""Soccer player props: goalscorers (anytime, 2+), assists, score or assist, shots and shots on target -
DraftKings' prices against Kalshi's where Kalshi lists them, with a model's chance beside every one.

  DraftKings  its public sportsbook feed: Anytime Goalscorer and 2+ Goals, Player Assists, Player to Score or Assist,
              Player Shots and Player Shots on Target (1+, 2+, ...) for the Premier League, La Liga and Serie A
              (Champions and Europa League when it posts them). Like the NFL props it refuses GitHub's servers, so
              the PC sends these too.
  Kalshi      its goalscorer ladders ('1+ goals', '2+'), and for the Premier and Champions League assists ('1+') and
              score-or-assist (yes / no); they open around match day and are often thin: only tight quotes count,
              as everywhere else. No exchange lists shots or shots on target: those are information only, with
              DraftKings' prices logged against the model (soccer_stats) to test it.
  Model       soccer_stats: each player's shots, shots on target, goals and assists per 90 from ESPN's box scores
              (this season and last) times his expected minutes, scaled to the opponent. For goals the simulation
              below is used while its FotMob data loads, else this model.
  Simulation  each player's expected goals per 90 (FotMob, recent matches counting more, pulled toward his
              position's when he has few minutes) times his expected minutes (his share of his team's recent
              minutes), scaled to how many goals the model expects his team to score in this match. His team's
              simulated goals are then shared out at that rate: P(scores) = 1 - exp(-his expected goals).

A goalscorer prop is RECOMMENDED by the same rules as an NFL prop (props.PROP_RULES): DraftKings pays at least
your minimum edge (soccer's) more than Kalshi's price, it still does at the worse side of Kalshi's quote, the edge
isn't implausibly big, the price is +200 or shorter, one per player and at most three a match. Since Dec 27 2026
none is: every soccer prop bet is an over, and prop overs are paused (RULES["overs"]; README).

Tested Nov 30 2026 on 10,187 settled Kalshi goalscorer markets (Oct 21 - Nov 30, FotMob data from before each
match): the simulation ranks players better than a flat guess (Brier 0.080 vs 0.086 on anytime scorers) but runs
low (7.4% said, 9.5% happened), and Kalshi is more accurate (log-loss 0.246 vs 0.268 on its 551 tight quotes;
mixing the two only hurt). Where the simulation was 5+ points under Kalshi, scorers came in ABOVE Kalshi's price,
so it doesn't veto; a scale-up fitted on the first weeks made the later weeks worse, so none is applied.
The low bias came from minutes (his share of the team's recent minutes counts the games he missed): with the
lineup's minutes instead (a starter's usual minutes when he starts, a substitute's otherwise; the test used each
match's actual starters, as a confirmed lineup gives), anytime scorers went 7.4% -> 8.9% said vs 9.5% scored,
log-loss 0.291 -> 0.277 (both halves of the season), and against Kalshi 0.268 -> 0.247 vs Kalshi's 0.246: nearly
as good, not better, so still shown for information only. Kalshi's goalscorer markets are thin (a tight quote
before kickoff on about 9% of them), so soccer prop bets will be rare.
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
# the other player props: category, subcategory, and the market type listed there (its selections are '1+', '2+'...)
DK_MORE = {"assist": (1714, 16863, "Player Assists"), "soa": (537, 19814, "Player Goals + Assists"),
           "shots": (1113, 16868, "Player Shots"), "sot": (1113, 16861, "Player Shots on Target")}
STATS_ALL = ("goal", "assist", "soa", "shots", "sot")
K_SERIES = {"EPL": "KXEPLGOAL", "LALIGA": "KXLALIGAGOAL", "SERIEA": "KXSERIEAGOAL", "UCL": "KXUCLGOAL",
            "UEL": "KXUELGOAL"}
K_MORE = {"assist": {"EPL": "KXEPLAST", "UCL": "KXUCLAST"},    # '1+' ladders, like the goalscorers'
          "soa": {"EPL": "KXEPLSOA", "UCL": "KXUCLSOA"}}       # yes / no: score or assist
BET_STATS = ("goal", "assist", "soa")    # the ones an exchange prices, so the ones that can be bets
STAT_WORDS = {"goal": "goalscorer", "assist": "assists", "soa": "score-or-assist", "shots": "shots",
              "sot": "shots-on-target"}
# Tightened Dec 27 2026 with the NFL props' rules (props.PROP_RULES): every soccer prop bet is an over (to score,
# an assist, score or assist) and they went 1-9 (goals 0-6 at about +255), so none is recommended while overs are
# paused, and the longest price is +200 (it was +500). Their prices are still logged and graded on Results.
RULES = {"min_odds": 1.40, "max_odds": 3.0, "min_prob_gap": 0.010, "max_edge": 0.15, "per_game": 3, "max_units": 1.0,
         "overs": False}
HALF_LIFE = 8.0      # matches
PRIOR_90S = 3.0      # a player's xG per 90 is pulled toward his position's by this many full matches


def min_edge(cfg: dict) -> float:
    me = (cfg or {}).get("min_edge") or {}
    return float(me.get("soccer_props", me.get("soccer", 0.03)))


# ------------------------------------------------------------------------------------------------ prices
def _milestone(s: dict) -> int | None:
    """A milestone selection's k: '2+' -> 2."""
    try:
        v = s.get("milestoneValue")
        if v is not None:
            return int(round(float(v)))
    except (TypeError, ValueError):
        pass
    m = re.match(r"\s*(\d+)\s*\+", str(s.get("label") or ""))
    return int(m.group(1)) if m else None


def _parse_dk(js: dict, comp: str, stat: str = "goal") -> list[dict]:
    events = {}
    for e in js.get("events") or []:
        teams = {p.get("venueRole"): p.get("name") for p in e.get("participants") or []}
        if teams.get("Home") and teams.get("Away"):
            events[str(e.get("id"))] = (teams["Home"], teams["Away"], _ko(e.get("startEventDate")))
    want = DK_MORE[stat][2] if stat != "goal" else None
    markets = {}
    for m in js.get("markets") or []:
        t = (m.get("marketType") or {}).get("name") or ""
        if stat == "goal":
            markets[str(m.get("id"))] = (str(m.get("eventId")), DK_KINDS.get(t))
        elif t == want:  # k from each selection ('1+', '2+'...)
            markets[str(m.get("id"))] = (str(m.get("eventId")), 0)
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
        k = mk[1] or _milestone(s)
        if not k or dec <= 1:
            continue
        h, a, ko = events[mk[0]]
        role = players[0].get("venueRole")
        out.append({"comp": comp, "dk_home": h, "dk_away": a, "kickoff": ko, "player": players[0].get("name"),
                    "pn": norm(players[0].get("name")), "side_team": "home" if role == "HomePlayer" else "away",
                    "k": k, "odds": dec, "book": "draftkings", "stat": stat})
    return out


def dk_offers(comps, stats=("goal",)) -> tuple[list[dict], list[str]]:
    """DraftKings' player-prop prices (goalscorers, and the other stats asked for) for these competitions' matches
    that haven't started. A list DraftKings doesn't have (404) is just empty."""
    import urllib.error

    def one(cs):
        c, st = cs
        cat, sub = DK_GOAL if st == "goal" else DK_MORE[st][:2]
        try:
            return _parse_dk(_get(f"{DK_API}/leagues/{DK_LEAGUES[c]}/categories/{cat}/subcategories/{sub}"), c, st), None
        except urllib.error.HTTPError as e:
            return [], (None if e.code == 404 else f"{c} {STAT_WORDS.get(st, st)}: HTTPError {e.code}: {e.reason}")
        except Exception as e:
            return [], f"{c} {STAT_WORDS.get(st, st)}: {type(e).__name__}: {e}"
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    out, errs = [], []
    with ThreadPoolExecutor(6) as ex:
        for rows, err in ex.map(one, [(c, st) for c in comps if c in DK_LEAGUES for st in stats]):
            out += [r for r in rows if r["kickoff"] is not None and r["kickoff"] > now]
            if err:
                errs.append(err)
    return out, errs


def kalshi_ladders(comps, resolve, errs: list | None = None, stat: str = "goal") -> dict:
    """{(home, away, player): {'series', 'steps': {k: (bid, ask, ticker)}}} from Kalshi's open markets for a stat:
    goalscorers and assists are '1+', '2+' ladders; score-or-assist is yes / no (k 1). A competition whose list
    didn't load is noted in `errs` (it would otherwise look like '0 prices open')."""
    series = K_SERIES if stat == "goal" else K_MORE.get(stat, {})
    out = {}
    for c in comps:
        s = series.get(c)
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
        except Exception as e:
            if errs is not None:
                errs.append(f"Kalshi's {c} {STAT_WORDS.get(stat, stat)} list didn't load ({type(e).__name__})")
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
            if not game:
                continue
            if m.get("floor_strike") is not None:
                k = int(round(float(m["floor_strike"]) + 0.5))
            elif stat == "soa":  # 'Ruben Dias: score or assist?' - yes / no
                k = 1
            else:
                continue
            try:
                b, a = float(m["yes_bid_dollars"]), float(m["yes_ask_dollars"])
            except (TypeError, ValueError, KeyError):
                continue
            who = str(m.get("yes_sub_title") or "").split(":")[0].strip()
            rec = out.setdefault((game[0], game[1], norm(who)), {"series": s, "steps": {}})
            rec["steps"][k] = (b, a, m["ticker"])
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

    def players(self, tid: int, n_matches: int = 10, before=None, xi: dict | None = None) -> dict:
        """{player name (normalised): (expected goals per 90, expected minutes, position, FotMob name)} for a team's
        players from its last n matches (before `before`, when given: for testing on past matches).
        xi: the match's lineup, {FotMob player id: name} of the starting eleven (confirmed about an hour before
        kickoff, else FotMob's predicted one). With it, a starter's minutes are his usual minutes when he starts
        and everyone else's are a substitute's; without it, his share of the team's recent minutes."""
        if xi:
            return self._players_xi(tid, n_matches, before, xi)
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


SUB_MIN, SPARE_MIN, START_MIN = 12.0, 3.0, 80.0  # a substitute who's been coming on / one who hasn't / a new starter


def _xi_minutes(self, h: pd.DataFrame, in_xi: bool) -> float:
    """Expected minutes from the lineup: a starter's average when he starts (last 8 starts), else a sub's."""
    if in_xi:
        st = h[h["started"] == 1].tail(8)
        return float(min(90.0, st["minutes"].mean())) if len(st) else START_MIN
    return SUB_MIN if len(h[h["started"] == 0].tail(8)) else SPARE_MIN


def _players_xi(self, tid: int, n_matches: int, before, xi: dict) -> dict:
    """players() with the match's lineup (see there)."""
    base = self.players(tid, n_matches, before)
    cut = pd.Timestamp(before) if before is not None else pd.Timestamp.max
    hist = self.a[(self.a["team_id"] == tid) & (self.a["utc"] < cut)].sort_values("utc")
    ids = {int(k) for k in xi}
    out = {}
    for pn, (per90, _, pos, name) in base.items():
        h = hist[hist["pn"] == pn]
        pid = int(h["player_id"].iloc[-1]) if len(h) else None
        out[pn] = (per90, _xi_minutes(self, h, pid in ids), pos, name)
    for pid, name in xi.items():  # starters not in the team's recent matches (new or returning): position average
        pn = norm(name)
        if pn not in out:
            h = self.a[(self.a["player_id"] == int(pid)) & (self.a["utc"] < cut)]
            pos = str(h["pos"].iloc[-1]) if len(h) else "MID"
            xg, mins = float(h["xg"].sum()), float(h["minutes"].sum())
            prior = float(self.pos90.get(pos, 0.1))
            out[pn] = ((xg + PRIOR_90S * prior) / (mins / 90.0 + PRIOR_90S), START_MIN, pos, name)
    return out


Scorers._players_xi = _players_xi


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
LINEUP_H = 3.0  # ESPN's lineups are looked for once kickoff is this close (hours); they're out about an hour before
FOTMOB_STALE_D = 10  # the FotMob simulation is used for goals only while its newest match is this recent (days)
STAT_ORDER = {s: i for i, s in enumerate(STATS_ALL)}


def selection(player: str, stat: str, k: int) -> str:
    return f"{player}|{stat}|OVER|{'any' if k == 1 else 'ms'}"


def player_seasons(rows: list, model, before) -> dict:
    """The prop sheets' player seasons for one match's board: {player: soccer_stats.Model.history plus his team,
    ESPN's lineup role ('start' / 'bench' / 'out' once it's out, else None) and the minutes the model expects him
    to play (xmin)}. Players without an ESPN id or any matches are left out. Never breaks a run."""
    out, seen, xmin = {}, set(), {}
    for r in rows:
        nm, aid = r.get("player"), r.get("aid")
        if nm and r.get("mins_mod") is not None:
            xmin.setdefault(nm, round(float(r["mins_mod"])))
        if not nm or aid is None or nm in seen:
            continue
        seen.add(nm)
        try:
            h = model.history(aid, before)
        except Exception:
            h = {}
        if h:
            out[nm] = {**h, "team": r.get("team"), "role": r.get("role")}
    for nm, h in out.items():
        h["xmin"] = xmin.get(nm)
    return out


def soccer_props(details: list, cfg: dict, resolve) -> tuple[list, list[str]]:
    """Soccer player props on this run's matches: each match's board (d['sprops']: every DraftKings price with the
    model's chance and Kalshi's where it lists the prop), the recommended ones (goalscorers, assists and score or
    assist that beat Kalshi's price), and the price log that tests the model against DraftKings (soccer_stats)."""
    from . import props as NP, slate, soccer_stats as SS
    comps = sorted({d["comp"] for d in details if d.get("sport") == "soccer"})
    if not comps:
        return [], []
    offers, errs, src = _offers(comps)
    if not offers:
        why = ("DraftKings turns GitHub's servers away and no fresh prices from your PC" if errs and "403" in errs[0]
               else "DraftKings listed none")
        return [], [f"Soccer props: none priced on this run ({why})"]
    byg = {(d["home"], d["away"]): d for d in details if d.get("sport") == "soccer"}
    ladders = {st: kalshi_ladders(comps, resolve, errs, st) for st in BET_STATS}
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    try:
        sc = Scorers()
        age = (now - sc.m["utc"].max()).days
        if age > FOTMOB_STALE_D:  # FotMob stopped answering: its players' chances would be out of date
            sc = None
            errs.append(f"FotMob's data is {age} days old, so goal chances come from ESPN's history")
    except Exception as e:
        sc = None
        errs.append(f"simulation: {type(e).__name__}: {e}")
    try:
        model = SS.Model()
        tids = model.team_ids(resolve)
    except Exception as e:
        model, tids = None, {}
        errs.append(f"player model: {type(e).__name__}: {e}")
    me, unit = min_edge(cfg), cfg.get("unit", 10)
    have = NP._logged_props()
    rosters, cands, log, n_games, n_lu = {}, [], [], 0, 0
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
        lu = d.get("lineup") or {}  # FotMob's lineup for this match: predicted, or confirmed about an hour before
        eid = (d.get("espn") or {}).get("espn_id")
        ko = xs["kickoff"].min()
        elu = None  # ESPN's lineups (both teams' starters), out about an hour before kickoff
        if model is not None and eid and ko is not None and ko - now <= pd.Timedelta(hours=LINEUP_H):
            elu = SS.lineup(d["comp"], eid)
            n_lu += elu is not None
        ids = {"home": tids.get(h), "away": tids.get(a)}
        rows = []
        for side, team in (("home", h), ("away", a)):
            if sc is not None and team not in rosters:
                t_lu = lu.get(side) or {}
                tid = int(t_lu["id"]) if t_lu.get("id") else sc.team_id(team, resolve)
                xi = {int(p["id"]): p.get("name") for p in t_lu.get("starters") or [] if p.get("id") is not None}
                rosters[team] = (tid, sc.players(tid, xi=xi if len(xi) >= 10 else None) if tid else {})
                if tid:  # the team's usual expected goals per match lately, to scale to this match
                    tm = sc.m[(sc.m["home_id"] == tid) | (sc.m["away_id"] == tid)].tail(10)
                    tot = sc.a[(sc.a["team_id"] == tid) & sc.a["match_id"].isin(tm["id"])]["xg"].sum()
                    rosters[team] += (float(tot) / max(len(tm), 1),)
            tid, oid = ids[side], ids["away" if side == "home" else "home"]
            ros = model.roster(tid) if model is not None else {}
            t_elu = (elu or {}).get(str(tid)) if tid else None
            for o in xs[xs["side_team"] == side].to_dict("records"):
                stat = o.get("stat") or "goal"
                r = {"player": o["player"], "team": team, "stat": stat, "k": int(o["k"]), "odds": float(o["odds"]),
                     "kickoff": o["kickoff"], "p_sim": None, "lam": None, "kal": None}
                ro = rosters.get(team)
                if stat == "goal" and ro and ro[1] and xg[0] is not None:  # the FotMob simulation (goals)
                    hit = match_player(o["pn"], ro[1])
                    if hit:
                        per90, mins, pos, _ = ro[1][hit]
                        team_xg = float(xg[0] if side == "home" else xg[1])
                        r["p_sim"], r["lam"] = chance(per90, mins, team_xg, ro[2] if len(ro) > 2 else team_xg, r["k"])
                        r["pos"], r["mins"] = pos, mins
                        r["lineup"] = lu.get("type") if (lu.get(side) or {}).get("starters") else None
                hit = match_player(o["pn"], ros) if ros else None  # the ESPN model (every stat)
                aid = ros.get(hit) if hit else None
                if aid is not None:
                    role = None
                    if t_elu:
                        role = "start" if aid in t_elu["start"] else "bench" if aid in t_elu["bench"] else "out"
                    r.update(aid=aid, role=role)
                    got = model.chance(aid, stat, r["k"], oid, side == "home", role) if role != "out" else None
                    if got:
                        r["p_mod"], r["lam_mod"], r["mins_mod"] = got
                        g = model.p.at[aid, "grp"]
                        r["grp"] = g if isinstance(g, str) else None
                if stat in BET_STATS:
                    lad = ladders[stat].get((h, a, o["pn"]))
                    st = (lad or {}).get("steps", {}).get(r["k"])
                    if st and 0 < st[0] <= st[1] < 1 and st[1] - st[0] <= MAX_GAP + 1e-9:
                        b, aa, tk = st
                        r["kal"], r["kal_lo"] = (b + aa) / 2, b
                        r["kref"] = {"s": lad["series"], "t": [tk], "k": [r["k"]], "x": r["k"], "ko": str(o["kickoff"])}
                        r["edge"] = r["kal"] * r["odds"] - 1
                        r["edge_lo"] = b * r["odds"] - 1
                rows.append(r)
        # the recommended ones: the NFL props' rules with soccer's minimum edge and prices up to +200; one per player
        # (whatever the stat) and at most three a match. All of them are overs, so none while overs are paused.
        gd = pd.Timestamp(d["date"]).strftime("%Y-%m-%d")
        logged = have.get((gd, h, a), {})
        picked = set()
        for r in sorted([r for r in rows if r.get("edge") is not None], key=lambda r: -r["edge"]):
            p = r["kal"]
            ok = (RULES["overs"] and r["edge"] >= me and r["edge_lo"] > 0 and r["edge"] <= RULES["max_edge"]
                  and RULES["min_odds"] <= r["odds"] <= RULES["max_odds"] and p - 1 / r["odds"] >= RULES["min_prob_gap"])
            pn = norm(r["player"])
            sel = selection(r["player"], r["stat"], r["k"])
            if not ok or pn in picked or (logged.get(pn) not in (None, sel)) or len(set(logged) | picked) >= RULES["per_game"]:
                continue
            picked.add(pn)
            r["rec"] = True
            units = slate.prop_units(p, r["odds"], cfg, RULES["max_units"])
            shown = r["p_sim"] if r["stat"] == "goal" and r["p_sim"] is not None else r.get("p_mod")
            cands.append({"sport": "soccer", "comp": d["comp"], "game_date": gd, "home": h, "away": a, "market": "PROP",
                          "selection": sel, "line": r["k"] - 0.5, "odds": r["odds"], "book": "draftkings",
                          "model_prob": p, "fair_odds": 1 / max(p, 1e-9), "edge": r["edge"],
                          "stake": round(units * unit, 2), "units": units, "source": "auto",
                          "kref": json.dumps(r["kref"]), "player": r["player"], "stat": r["stat"], "side": "OVER",
                          "kind": "any" if r["k"] == 1 else "ms", "p_raw": p, "p_mkt": p, "p_lo": r["kal_lo"],
                          "edge_lo": r["edge_lo"], "team": r["team"], "src": src, "p_sim": shown})
        d["sprops"] = sorted(rows, key=lambda r: (r["team"] != h, STAT_ORDER.get(r["stat"], 9),
                                                  -((r["p_sim"] if r["stat"] == "goal" and r["p_sim"] is not None
                                                     else r.get("p_mod")) or 0), r["player"], r["k"]))
        if model is not None:  # the prop sheets' player seasons (a board line: his matches against it)
            try:
                ph = player_seasons(rows, model, ko if ko is not None and not pd.isna(ko) else pd.Timestamp(d["date"]))
                if ph:
                    d["phist"] = ph
            except Exception as e:
                print(f"  ! soccer player seasons for {a} @ {h}: {e}")
        log += [{"comp": d["comp"], "game_date": gd, "home": h, "away": a, "kickoff": r["kickoff"], "espn_id": eid,
                 "team": r["team"], "team_id": ids["home" if r["team"] == h else "away"], "player": r["player"],
                 "athlete_id": r.get("aid"), "stat": r["stat"], "k": r["k"], "odds": r["odds"], "p_model": r.get("p_mod"),
                 "role": r.get("role"), "p_kal": r.get("kal"), "rec": r.get("rec")} for r in rows]
    try:
        SS.log_prices(log)
    except Exception as e:
        errs.append(f"price log: {type(e).__name__}: {e}")
    by = pd.Series([o.get("stat") or "goal" for o in offers]).value_counts()
    kal = {st: sum(len(v["steps"]) for v in ladders[st].values()) for st in BET_STATS}
    n_mod = sum(1 for x in log if x["p_model"] is not None)
    notes = [f"Soccer props: {len(offers):,} DraftKings prices on {n_games} matches ("
             + ", ".join(f"{STAT_WORDS[s]} {int(by[s]):,}" for s in STATS_ALL if s in by.index)
             + (f"; {src}" if src and src != "DraftKings" else "") + "); Kalshi has "
             + ", ".join(f"{kal[s]} {STAT_WORDS[s]}" for s in BET_STATS) + " prices open; the player model priced "
             f"{n_mod:,}" + (f" (ESPN lineups in for {n_lu} match{'es' if n_lu != 1 else ''})" if n_lu else "")
             + f"; {len(cands)} clear the bar"]
    if errs:
        notes.append("Soccer props: " + "; ".join(errs[:2]))
    return cands, notes


def _offers(comps):
    """DraftKings' soccer prop prices: straight from it, else (GitHub's servers) the ones the PC sent."""
    offers, errs = dk_offers(comps, STATS_ALL)
    if offers or not (errs and any("403" in e for e in errs)):
        return offers, errs, "DraftKings" if offers else ""
    try:
        from .props import _shared_rows
        rows, age = _shared_rows("soccer")
        more, _ = _shared_rows("soccer_more")
    except Exception as e:
        return [], errs + [f"PC prices: {e}"], ""
    rows = [dict(r, stat="goal") for r in rows] + [r for r in more if r.get("stat") in DK_MORE]
    if rows:
        return rows, [], f"sent from your PC {age:.0f} min before this run"
    return [], errs, ""


def describe(p: dict) -> str:
    """'Bukayo Saka to score', 'Saka 2+ goals', 'Saka to assist', 'Saka to score or assist', 'Saka 3+ shots'."""
    from .props import split_selection
    player, stat, _, _ = split_selection(p.get("selection")) if "player" not in p else (p["player"], p.get("stat"), "", "")
    stat = stat or "goal"
    line = p.get("line")
    k = int(round(float(line if line is not None and not pd.isna(line) else 0.5) + 0.5))
    if stat == "assist":
        return f"{player} to assist" if k <= 1 else f"{player} {k}+ assists"
    if stat == "soa":
        return f"{player} to score or assist" if k <= 1 else f"{player} {k}+ goals and assists"
    if stat == "shots":
        return f"{player} {k}+ shots"
    if stat == "sot":
        return f"{player} {k}+ shots on target"
    return f"{player} to score" if k <= 1 else f"{player} {k}+ goals"


# ------------------------------------------------------------------------------------------------ grading
ESPN_SOCCER = "https://site.api.espn.com/apis/site/v2/sports/soccer/{lg}/summary?event={eid}"


def _espn_id(p) -> str | None:
    """ESPN's id for a match that has left the run's list (it drops out 36 hours after kickoff), from the saved
    predictions, so a bet whose grading was missed then is still graded instead of turning void."""
    try:
        with db.connect() as con:
            r = con.execute("SELECT espn_id FROM predictions WHERE sport='soccer' AND game_date=? AND home=? AND away=? "
                            "AND espn_id IS NOT NULL ORDER BY predicted_at DESC LIMIT 1",
                            (str(p.game_date)[:10], p.home, p.away)).fetchone()
        return str(r[0]) if r and r[0] else None
    except Exception:
        return None


def counts(lg: str, eid) -> tuple[dict, set] | None:
    """({player: (goals, assists)}, players who took part) in the 90 minutes and stoppage time (DraftKings' rule: extra
    time and shootouts don't count), from each player's plays in ESPN's lineups once the match is final. Penalties
    count; own goals don't. (Checked Dec 2026 on 80 finished matches: the same scorers as ESPN's key events in all
    79 without extra time; in the one with it, the two extra-time goals are left out, as DraftKings leaves them.)"""
    from .soccer_stats import _minute
    key = f"espn:counts1:{eid}"
    hit = db.cache_get(key, 24 * 400)
    if hit is not None:
        return {k: tuple(v) for k, v in hit["n"].items()}, set(hit["played"])
    js = _get(ESPN_SOCCER.format(lg=lg, eid=eid), ttl=60)
    st = (((js.get("header") or {}).get("competitions") or [{}])[0].get("status") or {}).get("type") or {}
    if not st.get("completed"):
        return None
    et = any(x in str(st.get("name") or "").upper() for x in ("_AET", "_PEN"))
    n, played = {}, set()
    for team in js.get("rosters") or []:
        for p in team.get("roster") or []:
            if not (p.get("starter") or p.get("subbedIn")):
                continue
            nm = norm((p.get("athlete") or {}).get("displayName"))
            played.add(nm)

            def regular(pl):
                m = _minute(pl.get("clock"))
                return m <= 90 if m is not None else not et
            g = sum(1 for pl in p.get("plays") or [] if pl.get("didScore") and not pl.get("ownGoal") and regular(pl))
            a = sum(1 for pl in p.get("plays") or [] if pl.get("didAssist") and regular(pl))
            if g or a:
                n[nm] = (g, a)
    if not played:
        return None
    db.cache_put(key, {"n": n, "played": sorted(played)})
    return n, played


def settle_pick(p, espn_index: dict | None):
    """(status, score text, ...) for a soccer prop (goals, assists, score or assist) once ESPN has the match final,
    else None. Didn't play: void."""
    from .espn import LEAGUES
    from .props import split_selection
    player, stat, _, _ = split_selection(p.selection)
    e = (espn_index or {}).get(("soccer", p.home, p.away))
    if e and e.get("state") != "post":
        return None
    eid = e["espn_id"] if e else _espn_id(p)  # counts() itself waits until ESPN has the match final
    if not eid:
        return None
    got = counts(LEAGUES.get(p.comp, "").split("/")[-1], eid)
    if got is None:
        return None
    n, played = got
    pn = norm(player)
    who = pn if pn in played else match_player(pn, {x: 1 for x in played})
    if who is None:
        return "void", f"{player} didn't play: void", None, None, None
    g, a = n.get(who, (0, 0))
    k = int(round(float(p.line) + 0.5))
    s = lambda x, w: f"{x} {w}{'s' if x != 1 else ''}"  # noqa: E731
    if stat == "assist":
        return ("won" if a >= k else "lost"), f"{player}: {s(a, 'assist')}", None, None, None
    if stat == "soa":
        return ("won" if g + a >= k else "lost"), f"{player}: {s(g, 'goal')}, {s(a, 'assist')}", None, None, None
    return ("won" if g >= k else "lost"), f"{player}: {s(g, 'goal')}", None, None, None
