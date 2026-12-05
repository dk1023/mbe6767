"""Player props in the simulation: each player's numbers played out inside the simulated games.

Each player's recent games (this season and last; recent games count more, and a player with few games is pulled
toward the usual numbers for his position) give his typical game, scaled to this game's expected score. Then the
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

    def player(self, pn: str, team: str, before_order: int | None = None) -> pd.DataFrame | None:
        g = self._by.get((pn, team))
        if g is None:  # traded or renamed: his games for any team
            g = self.d[self.d["pn"] == pn] if len(self.d) else None
            if g is None or g.empty:
                return None
        return g[g["order"] < before_order] if before_order is not None else g

    def chances(self, pn: str, team: str, stat: str, ks, team_pts: float, before_order: int | None = None,
                seed: int = 0, n: int = N_SIMS):
        """({k: chance}, his average at this game's score, games seen, his median in the simulated games) or None
        when he has too few games."""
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
        ch, med = simulate(mean, cv, stat, team_pts, ks, seed=seed, n=n)
        return ch, mean * (team_pts / 22.5) ** ELASTIC.get(stat, 0.5), games, med
