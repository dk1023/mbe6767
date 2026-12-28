"""Elo baselines: simple, transparent, market-free ratings that every other forecast is judged against.

Both systems learn only from results. The walks below freeze the ratings at the start of each forecast window
(the same weekly refit the main models get), so a forecast never uses its own game, a game played later, or a
game played earlier in the same window.

NFL: FiveThirtyEight-style Elo. K=20, home field 48 Elo points, margin-of-victory multiplier, a third of the way
back to 1500 between seasons. Win chance = logistic(diff / 400); expected margin = diff / 25 points.

Soccer: one rating pool across every competition in the data (UEFA games link the leagues). K=20, home 60,
World Football Elo goal-difference multiplier. A team new to a league starts at the mean of that league's bottom
three (promoted sides are usually weaker than average). Home/draw/away come from the Elo difference through an
ordered logit fitted only on matches played before the forecast window.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

NFL_K, NFL_HFA, NFL_REVERT, NFL_PTS_PER_ELO = 20.0, 48.0, 1 / 3, 1 / 25
NFL_ALIAS = {"OAK": "LV", "SD": "LAC", "STL": "LA"}
SOC_K, SOC_HFA, SOC_TRAIN_DAYS = 20.0, 60.0, 1100
UEFA = {"UCL", "UEL", "UECL"}


# ----------------------------------------------------------------------------------------------------- NFL
def nfl_update(R: dict, home: str, away: str, result: float, neutral: bool) -> None:
    """One game's Elo update; result = home points minus away points."""
    h, a = R.get(home, 1500.0), R.get(away, 1500.0)
    diff = h - a + (0.0 if neutral else NFL_HFA)
    exp_h = 1.0 / (1.0 + 10 ** (-diff / 400))
    s = 1.0 if result > 0 else 0.0 if result < 0 else 0.5
    if result == 0:
        mult = 1.0
    else:
        win_diff = diff if result > 0 else -diff
        mult = np.log(abs(result) + 1.0) * 2.2 / (win_diff * 0.001 + 2.2)
    d = NFL_K * mult * (s - exp_h)
    R[home], R[away] = h + d, a - d


def nfl_walk(g: pd.DataFrame, seasons: list[int]) -> pd.DataFrame:
    """Elo forecasts for every played game of `seasons`, ratings frozen at the start of each (season, week).

    Also returns a naive total-points baseline: the mean total of games played before the week, over the
    previous 365 days."""
    d = g[g["result"].notna()].copy()
    d["h"] = d["home_team"].replace(NFL_ALIAS)
    d["a"] = d["away_team"].replace(NFL_ALIAS)
    d = d.sort_values(["date", "game_id"])
    R: dict = {}
    out = []
    last = None
    for (s, wk), games in d.groupby(["season", "week"], sort=True):
        if last is not None and s != last:
            for t in R:
                R[t] = 1500.0 + (1 - NFL_REVERT) * (R[t] - 1500.0)
        last = s
        if s in seasons:
            as_of = games["date"].min()
            past = d[(d["date"] < as_of) & (d["date"] >= as_of - pd.Timedelta(days=365))]
            base_total = float(past["total"].mean()) if len(past) else np.nan
            for r in games.itertuples():
                diff = R.get(r.h, 1500.0) - R.get(r.a, 1500.0) + (0.0 if r.neutral else NFL_HFA)
                out.append({"game_id": r.game_id, "elo_diff": diff, "p_home_elo": 1.0 / (1.0 + 10 ** (-diff / 400)),
                            "margin_elo": diff * NFL_PTS_PER_ELO, "total_base": base_total})
        for r in games.itertuples():
            nfl_update(R, r.h, r.a, float(r.result), bool(r.neutral))
    return pd.DataFrame(out)


# -------------------------------------------------------------------------------------------------- soccer
def gd_mult(gd: float) -> float:
    gd = abs(gd)
    return 1.0 if gd <= 1 else 1.5 if gd == 2 else (11.0 + gd) / 8.0


def fit_ordered_logit(x: np.ndarray, y: np.ndarray) -> tuple[float, float, float]:
    """Home/draw/away (y = 0/1/2) from a scaled Elo difference x. Returns (slope, cut_away, cut_draw)."""

    def nll(th):
        b, t1, dt = th
        t2 = t1 + np.exp(dt)
        s = b * x
        pa, pad = expit(t1 - s), expit(t2 - s)
        p = np.where(y == 2, pa, np.where(y == 1, pad - pa, 1.0 - pad))
        return -np.sum(np.log(np.clip(p, 1e-12, 1.0)))

    r = minimize(nll, x0=np.array([1.5, -0.8, -0.2]), method="L-BFGS-B")
    b, t1, dt = r.x
    return float(b), float(t1), float(t1 + np.exp(dt))


def ordered_probs(x: np.ndarray, coef: tuple[float, float, float]) -> np.ndarray:
    b, t1, t2 = coef
    s = b * np.asarray(x, float)
    pa, pad = expit(t1 - s), expit(t2 - s)
    return np.c_[1.0 - pad, pad - pa, pa]


class SoccerElo:
    def __init__(self):
        self.R: dict = {}
        self.comp_teams: dict = {}

    def rating(self, team: str, comp: str) -> float:
        if team in self.R:
            return self.R[team]
        seen = [self.R[t] for t in self.comp_teams.get(comp, ()) if t in self.R]
        if comp not in UEFA and len(seen) >= 6:
            return float(np.mean(sorted(seen)[:3]))
        return 1500.0

    def diff(self, home: str, away: str, comp: str, neutral: bool) -> float:
        return self.rating(home, comp) - self.rating(away, comp) + (0.0 if neutral else SOC_HFA)

    def update(self, home: str, away: str, comp: str, neutral: bool, hg: float, ag: float) -> None:
        h, a = self.rating(home, comp), self.rating(away, comp)
        diff = h - a + (0.0 if neutral else SOC_HFA)
        exp_h = 1.0 / (1.0 + 10 ** (-diff / 400))
        s = 1.0 if hg > ag else 0.0 if hg < ag else 0.5
        d = SOC_K * gd_mult(hg - ag) * (s - exp_h)
        self.R[home], self.R[away] = h + d, a - d
        for t in (home, away):
            self.comp_teams.setdefault(comp, set()).add(t)


def soccer_walk(df: pd.DataFrame, start: str, end: str | None = None, step_days: int = 7,
                comps: list[str] | None = None) -> pd.DataFrame:
    """Elo home/draw/away for every played match of `comps` in [start, end), ratings frozen at the start of each
    step_days window (the windows backtest_soccer.walk_forward uses). Also a naive goals baseline: the
    competition's mean goals per match over the 365 days before the window."""
    d = df[df["hg"].notna() & df["ag"].notna()].sort_values("date").reset_index(drop=True)
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end) if end else d["date"].max() + pd.Timedelta(days=1)
    elo = SoccerElo()
    hist_x, hist_y, hist_t = [], [], []

    def play(rows: pd.DataFrame) -> None:
        # one date at a time: everything on a date uses that date's pre-match ratings
        for _, day in rows.groupby("date", sort=True):
            xs = [elo.diff(r.home, r.away, r.comp, bool(r.neutral)) / 400 for r in day.itertuples()]
            for r, x in zip(day.itertuples(), xs):
                hist_x.append(x)
                hist_y.append(0 if r.hg > r.ag else 1 if r.hg == r.ag else 2)
                hist_t.append(r.date)
            for r in day.itertuples():
                elo.update(r.home, r.away, r.comp, bool(r.neutral), float(r.hg), float(r.ag))

    play(d[d["date"] < start_ts])
    out = []
    t = start_ts
    while t < end_ts:
        nxt = t + pd.Timedelta(days=step_days)
        wk = d[(d["date"] >= t) & (d["date"] < nxt)]
        ev = wk[wk["comp"].isin(comps)] if comps else wk
        if len(ev):
            T = np.array(hist_t, dtype="datetime64[ns]")
            keep = T >= np.datetime64(t - pd.Timedelta(days=SOC_TRAIN_DAYS))
            coef = fit_ordered_logit(np.asarray(hist_x)[keep], np.asarray(hist_y)[keep])
            past = d[(d["date"] < t) & (d["date"] >= t - pd.Timedelta(days=365))]
            gbase = (past["hg"] + past["ag"]).groupby(past["comp"]).mean()
            gall = float((past["hg"] + past["ag"]).mean()) if len(past) else np.nan
            x = np.array([elo.diff(r.home, r.away, r.comp, bool(r.neutral)) / 400 for r in ev.itertuples()])
            P = ordered_probs(x, coef)
            for r, p, xi in zip(ev.itertuples(), P, x):
                out.append({"date": r.date, "comp": r.comp, "home": r.home, "away": r.away, "elo_diff": xi * 400,
                            "pH_elo": p[0], "pD_elo": p[1], "pA_elo": p[2],
                            "goals_base": float(gbase.get(r.comp, gall))})
        play(wk)
        t = nxt
    return pd.DataFrame(out)
