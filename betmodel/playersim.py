"""Player props in the simulation: each player's numbers played out inside the simulated games.

Each player's recent games (this season and last; recent games count more, and a player with few games is pulled
toward the usual numbers for his position) give his typical game, scaled to this game's expected score and to the
opposing defense (what it has allowed to his position this season; MATCHUP_W). Then the
game is simulated: in every simulated game his team's score moves his volume (more points, more passing yards,
catches and touchdowns; fewer points, less), and his own game-to-game spread does the rest. Counting the
simulated games gives his chance of reaching any number, shown beside Kalshi's price.

How much the simulation counts in a bet is set by testing it on this season's settled Kalshi props (PROPS_W in
tuned.json; see props.py): a projection from box scores alone usually adds little to a market's price.
"""
from __future__ import annotations

import io
from functools import lru_cache

import numpy as np
import pandas as pd

from .nfl import DATA_DIR, _get

STATS_URL = "https://github.com/nflverse/nflverse-data/releases/download/stats_player/stats_player_week_{y}.csv"
COLS = {"pass_yds": "passing_yards", "pass_tds": "passing_tds", "pass_cmp": "completions", "pass_att": "attempts",
        "pass_int": "passing_interceptions", "rush_yds": "rushing_yards", "rush_att": "carries",
        "rec_yds": "receiving_yards", "rec": "receptions"}
# how a stat moves with the team's score (elasticity), and its usual game-to-game spread (coefficient of variation)
ELASTIC = {"pass_yds": 0.5, "pass_tds": 0.9, "pass_cmp": 0.4, "pass_att": 0.2, "pass_int": -0.2, "rush_yds": 0.5,
           "rush_att": 0.5, "rec_yds": 0.6, "rec": 0.4, "rr_yds": 0.55, "td": 0.9}
CV = {"pass_yds": 0.33, "pass_cmp": 0.25, "pass_att": 0.22, "rush_yds": 0.6, "rush_att": 0.4, "rec_yds": 0.7,
      "rr_yds": 0.55}
COUNT = {"pass_tds", "pass_int", "rec", "td"}  # simulated as counts (Poisson-gamma); the rest as continuous amounts
HALF_LIFE = 6.0      # games
LAST_SEASON = 0.5    # extra weight on last season's games
PRIOR_GAMES = 2.0    # a player's average is pulled toward his position's by this many games' worth
TEAM_SD = 9.5        # spread of a team's score around its expected points in the simulated games
N_SIMS = 20_000
# The opposing defense (see defense_factors): what it has allowed to his position group in the stat this season,
# over what those same offenses got in their other games. Tested on 11,101 settled props OddSea priced (weeks 13-16
# of 2026): weight 0.5 was best on weeks 13-14 and on weeks 15-16 it cut the simulation's log-loss from 0.638 to
# 0.632. It added nothing to the exchanges' closing price (0.582 either way: they already price the matchup), so it
# makes the simulation's own numbers better, not a reason to bet.
MATCHUP_W = 0.5      # the share of the defense's factor that goes into his average (factor ** MATCHUP_W)
MATCHUP_K = 6.0      # a defense's factor is pulled toward 1 (average) by this many games' worth
MATCHUP_HL = 8.0     # half-life, in the defense's games, of its earlier games
PG = {"QB": "QB", "RB": "RB", "FB": "RB", "HB": "RB", "WR": "WR", "TE": "TE"}
PG_NAME = {"QB": "quarterbacks", "RB": "running backs", "WR": "wide receivers", "TE": "tight ends"}
# A prop sheet's game log (Projector.history): the numbers that matter for each position, one row a game
HIST_COLS = {"QB": ["pass_att", "pass_cmp", "pass_yds", "pass_tds", "pass_int", "rush_att", "rush_yds", "td"],
             "RB": ["rush_att", "rush_yds", "tgt", "rec", "rec_yds", "td"],
             "WR": ["tgt", "rec", "rec_yds", "td", "tshare", "rush_att", "rush_yds"],
             "TE": ["tgt", "rec", "rec_yds", "td", "tshare"]}
HIST_SRC = {**COLS, "tgt": "targets", "tshare": "target_share", "td": "td"}


def load(seasons=(2025, 2026), max_age_h: float = 12) -> pd.DataFrame:
    """nflverse weekly player stats (regular season and playoffs), one row per player-game played."""
    frames = []
    for y in seasons:
        try:
            raw = _get(STATS_URL.format(y=y), DATA_DIR / f"stats_player_week_{y}.csv", max_age_h)
            frames.append(pd.read_csv(io.BytesIO(raw), low_memory=False))
        except Exception as e:
            print(f"  ! no player stats for {y}: {e}")
    if not frames:
        return pd.DataFrame()
    d = pd.concat(frames, ignore_index=True)
    d = d[d["player_display_name"].notna()].copy()
    for c in COLS.values():
        d[c] = pd.to_numeric(d.get(c), errors="coerce").fillna(0.0)
    d["rr_yds"] = d["rushing_yards"] + d["receiving_yards"]
    d["td"] = pd.to_numeric(d.get("rushing_tds"), errors="coerce").fillna(0) + \
        pd.to_numeric(d.get("receiving_tds"), errors="coerce").fillna(0)
    d["order"] = d["season"] * 100 + d["week"]
    return d


def _col(stat: str) -> str:
    return COLS.get(stat, stat)


def typical(hist: pd.DataFrame, stat: str, team_pts_hist: np.ndarray | None, pos_mean: float, season: int):
    """(mean per game at average team points, coefficient of variation, games) from a player's earlier games,
    newest last. Games are normalised by the team's expected points that day when given."""
    y = hist[_col(stat)].to_numpy(float)
    n = len(y)
    if n == 0:
        return None
    ago = np.arange(n - 1, -1, -1, dtype=float)
    w = 0.5 ** (ago / HALF_LIFE) * np.where(hist["season"].to_numpy() < season, LAST_SEASON, 1.0)
    if team_pts_hist is not None:  # what he'd have done at an average score: undo each game's expected score
        y = y / np.clip(team_pts_hist / 22.5, 0.5, 2.0) ** ELASTIC.get(stat, 0.5)
    m = float((w * y).sum() / w.sum())
    n_eff = float(w.sum() ** 2 / (w ** 2).sum())
    m = (n_eff * m + PRIOR_GAMES * pos_mean) / (n_eff + PRIOR_GAMES)
    v = float((w * (y - (w * y).sum() / w.sum()) ** 2).sum() / w.sum())
    cv = np.sqrt(v) / max(m, 1e-6) if m > 0 else 1.0
    base = CV.get(stat, 0.6)
    cv = float((n_eff * cv + 4 * base) / (n_eff + 4))  # spread shrunk toward the stat's usual one
    return max(m, 0.0), max(cv, 0.1), n


def simulate(mean: float, cv: float, stat: str, team_pts: float, ks, seed: int = 0, n: int = N_SIMS,
             team_draws: np.ndarray | None = None, center: float = 22.5) -> tuple[dict, float]:
    """({k: chance he gets at least k}, his median: the middle simulated game) from n simulated games. team_draws:
    his team's score in each simulated game (else drawn around team_pts). Yards are skewed (a few big games pull
    the average up), so the median, not the average, says which side of a line most games land on."""
    rng = np.random.default_rng(seed)
    t = team_draws if team_draws is not None else np.clip(rng.normal(team_pts, TEAM_SD, n), 0, None)
    mu = mean * (np.clip(t, 3, None) / center) ** ELASTIC.get(stat, 0.5)
    if stat in COUNT:
        # Poisson with a gamma-spread rate: extra spread from the player's own game-to-game swings
        shape = 1 / max(cv ** 2 - 1 / max(mean, 1e-6), 0.05)
        lam = rng.gamma(shape, mu / shape)
        y = rng.poisson(lam)
    else:
        shape = 1 / cv ** 2
        y = rng.gamma(shape, mu / shape)
        y = np.round(y)
    return {int(k): float((y >= k).mean()) for k in ks}, float(np.median(y))


def team_points(mu: float, tau: float, home: bool) -> float:
    """A team's expected points from the projected home margin (mu) and total (tau)."""
    return max((tau + (mu if home else -mu)) / 2, 3.0)


def position_games(d: pd.DataFrame, season: int) -> tuple[pd.DataFrame | None, list]:
    """Each offense's position group (QB, RB, WR, TE) totals in each game of the season: (table, stat columns)."""
    cols = sorted({_col(s) for s in list(COLS) + ["rr_yds", "td"]})
    if d.empty or "opponent_team" not in d:
        return None, cols
    cur = d[(d["season"] == season) & d["position"].map(PG).notna() & d["opponent_team"].notna()]
    cur = cur.assign(pg=cur["position"].map(PG))
    tg = cur.groupby(["order", "team", "opponent_team", "pg"])[cols].sum().reset_index()
    gm = cur[["order", "team", "opponent_team"]].drop_duplicates()
    full = gm.merge(pd.DataFrame({"pg": list(PG_NAME)}), how="cross")  # 0 when nobody at a position had the stat
    return full.merge(tg, on=["order", "team", "opponent_team", "pg"], how="left").fillna(0.0), cols


def defense_factors(tg: pd.DataFrame | None, cols: list, before_order: int | None = None) -> dict:
    """{stat column: DataFrame indexed by (defense, position group) with f, n, rank}. f: what the defense allowed
    to that position group, over what those same offenses got in their other games (1.12: 12% more than usual),
    recent games counting more, pulled toward 1 by MATCHUP_K games. n: its games. rank: 1 = allows the most."""
    if tg is None:
        return {}
    g = (tg if before_order is None else tg[tg["order"] < before_order]).copy()
    if g.empty:
        return {}
    by_off = g.groupby(["team", "pg"])
    n = by_off["order"].transform("size")
    g["w"] = 0.5 ** ((g.groupby(["opponent_team", "pg"])["order"].rank(ascending=False, method="first") - 1)
                     / MATCHUP_HL)
    out = {}
    for c in cols:
        e = (by_off[c].transform("sum") - g[c]) / (n - 1).where(n > 1)  # the offense's average in its other games
        x = g.assign(e=e)[e.notna()]
        key = [x["opponent_team"], x["pg"]]
        a_ = (x["w"] * x[c]).groupby(key).sum()
        e_ = (x["w"] * x["e"]).groupby(key).sum()
        eb = e_ / x["w"].groupby(key).sum()
        f = ((a_ + MATCHUP_K * eb) / (e_ + MATCHUP_K * eb)).replace([np.inf, -np.inf], np.nan).fillna(1.0)
        t = pd.DataFrame({"f": f, "n": x.groupby(key).size()})
        t["rank"] = t.groupby(level=1)["f"].rank(ascending=False, method="min")
        out[c] = t
    return out


class Projector:
    """Projections for upcoming games from the stats loaded once per run."""

    def __init__(self, stats: pd.DataFrame | None = None):
        self.d = load() if stats is None else stats
        self.season = int(self.d["season"].max()) if len(self.d) else 0
        self._by = {}
        if len(self.d):
            from .props import norm
            self.d = self.d.assign(pn=self.d["player_display_name"].map(norm)).sort_values("order")
            for (pn, team), g in self.d.groupby(["pn", "team"]):
                self._by[(pn, team)] = g
            # position means over players with a real role in the stat (so a team's 4th receiver doesn't set it):
            # games with some of the stat for yards and catches; for touchdowns and interceptions, where 0 is the usual
            # game, games with real volume instead (counting only games he scored put a receiver at 1.1 TDs a game
            # instead of about 0.4, so the simulation overrated every anytime TD)
            tg = pd.to_numeric(self.d["targets"], errors="coerce").fillna(0) if "targets" in self.d else 0
            role = {"td": (self.d["carries"] + tg) >= 5, "pass_tds": self.d["attempts"] >= 15,
                    "pass_int": self.d["attempts"] >= 15}
            self.pos = {}
            for stat in list(COLS) + ["rr_yds", "td"]:
                c = _col(stat)
                pm = self.d[role.get(stat, self.d[c] > 0)].groupby("position")[c].mean()
                self.pos[stat] = pm.to_dict()
        self._tg, self._cols = position_games(self.d, self.season)
        self._fx = {}

    def matchup(self, opp: str | None, pos: str | None, stat: str, before_order: int | None = None):
        """(factor, rank among the defenses, defenses ranked, its games) for this defense against his position group
        in this stat, or None (no position group, or no games yet)."""
        pg = PG.get(str(pos or ""))
        if not opp or pg is None:
            return None
        key = before_order or 0
        if key not in self._fx:
            self._fx[key] = defense_factors(self._tg, self._cols, before_order)
        t = self._fx[key].get(_col(stat))
        if t is None or (opp, pg) not in t.index:
            return None
        r = t.loc[(opp, pg)]
        return float(r["f"]), int(r["rank"]), int((t.index.get_level_values(1) == pg).sum()), int(r["n"])

    def context(self, pn: str, team: str, stat: str, opp: str | None) -> dict:
        """What a prop card shows beside the numbers: his last 5 games in the stat (newest first) and the matchup
        ({'log': [...], 'opp', 'pg', 'f', 'rank', 'of', 'n'}); empty when there's nothing."""
        h = self.player(pn, team)
        if h is None or h.empty:
            return {}
        out = {"log": [int(round(v)) for v in h[_col(stat)].to_numpy(float)[-5:][::-1]]}
        pos = str(h["position"].iloc[-1])
        m = self.matchup(opp, pos, stat)
        if m is not None:
            out.update({"opp": opp, "pg": PG[pos], "f": round(m[0], 3), "rank": m[1], "of": m[2], "n": m[3]})
        return out

    def history(self, pn: str, team: str, last: int = 17) -> dict:
        """A prop sheet's view of his season: his games this season (newest last, up to `last`, for any team at
        his position) in the numbers that matter for his position (HIST_COLS; target share in %), and last
        season's averages. {} when he has no games."""
        g = self.player(pn, team)
        if g is None or g.empty:
            return {}
        pos = str(g["position"].iloc[-1])
        cols = HIST_COLS.get(PG.get(pos, ""), HIST_COLS["WR"])
        h = self.d[(self.d["pn"] == pn) & (self.d["position"] == pos)]  # a traded player's games for both teams
        cur, prev = h[h["season"] == self.season].tail(last), h[h["season"] == self.season - 1]

        def col(frame, c):
            v = pd.to_numeric(frame[HIST_SRC[c]], errors="coerce") if HIST_SRC[c] in frame else \
                pd.Series(0.0, index=frame.index)
            return v.fillna(0.0) * (100 if c == "tshare" else 1)
        vals = {c: col(cur, c).round().astype(int).tolist() for c in cols}
        rows = [[int(w), str(o) if isinstance(o, str) else "", *[vals[c][i] for c in cols]]
                for i, (w, o) in enumerate(zip(cur["week"], cur["opponent_team"]))]
        ly = {c: round(float(col(prev, c).mean()), 1) for c in cols} if len(prev) else {}
        return {"pos": pos, "season": self.season, "cols": cols, "rows": rows, "ly": ly, "ly_n": int(len(prev))}

    def player(self, pn: str, team: str, before_order: int | None = None) -> pd.DataFrame | None:
        g = self._by.get((pn, team))
        if g is None:  # traded or renamed: his games for any team
            g = self.d[self.d["pn"] == pn] if len(self.d) else None
            if g is None or g.empty:
                return None
        return g[g["order"] < before_order] if before_order is not None else g

    def chances(self, pn: str, team: str, stat: str, ks, team_pts: float, before_order: int | None = None,
                seed: int = 0, n: int = N_SIMS, opp: str | None = None):
        """({k: chance}, his average at this game's score, games seen, his median in the simulated games) or None
        when he has too few games. opp: the opposing team, whose defense moves his average (MATCHUP_W)."""
        h = self.player(pn, team, before_order)
        if h is None or len(h) < 2:
            return None
        h = h.tail(24)
        pos = str(h["position"].iloc[-1])
        t = typical(h, stat, None, float(self.pos.get(stat, {}).get(pos, h[_col(stat)].mean())), self.season)
        if t is None:
            return None
        mean, cv, games = t
        if mean <= 0:
            return None
        m = self.matchup(opp, pos, stat, before_order)
        if m is not None:
            mean *= m[0] ** MATCHUP_W
        ch, med = simulate(mean, cv, stat, team_pts, ks, seed=seed, n=n)
        return ch, mean * (team_pts / 22.5) ** ELASTIC.get(stat, 0.5), games, med
