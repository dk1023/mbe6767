"""The evaluation harness and its Elo baselines: correct scoring rules, paired week-clustered intervals, and no
look-ahead (a forecast never changes when its own week's or later results change)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings, strategies as st

from betmodel import elo as E
from betmodel import evaluate as V


def test_scoring_rules():
    P = np.array([[0.5, 0.3, 0.2], [0.2, 0.2, 0.6]])
    y = np.array([0, 2])
    assert V.logloss_rows(P, y) == pytest.approx([-np.log(0.5), -np.log(0.6)])
    assert V.brier_rows(P, y) == pytest.approx([0.25 + 0.09 + 0.04, 0.04 + 0.04 + 0.16])
    ll, br = V.binary_rows(np.array([0.8, 0.3]), np.array([1, 0]))
    assert ll == pytest.approx([-np.log(0.8), -np.log(0.7)]) and br == pytest.approx([0.04, 0.09])


def test_calibration_error_zero_when_rates_match():
    p = np.repeat([0.25, 0.75], 400)
    hit = np.r_[np.r_[np.ones(100), np.zeros(300)], np.r_[np.ones(300), np.zeros(100)]]
    c = V.calibration(p, hit)
    assert c["ece"] == pytest.approx(0.0) and sum(b["n"] for b in c["bins"]) == 800


def test_paired_bootstrap():
    rng = np.random.default_rng(1)
    weeks = np.repeat(np.arange(40), 10)
    b = V.Boot(weeks, nb=500)
    a = rng.normal(1.0, 0.2, 400)
    m, lo, hi = b.mean(a)
    assert lo < m < hi and m == pytest.approx(a.mean())
    assert b.diff(a, a) == [0.0, 0.0, 0.0]
    d = b.diff(a, a + 0.5)
    assert d[2] < 0 and V.verdict(d) == "better" and V.verdict(b.diff(a + 0.5, a)) == "worse"
    assert V.verdict(b.diff(a, a + rng.normal(0, 0.2, 400))) == "no clear difference"
    r = b.rmse_diff(a, a)
    assert r == [0.0, 0.0, 0.0]


def test_nfl_elo_update_is_zero_sum_and_directional():
    R = {}
    E.nfl_update(R, "BUF", "NYJ", 14, False)
    assert R["BUF"] > 1500 > R["NYJ"] and R["BUF"] + R["NYJ"] == pytest.approx(3000)
    R2 = {}
    E.nfl_update(R2, "BUF", "NYJ", -3, False)
    assert R2["BUF"] < 1500 and R2["BUF"] + R2["NYJ"] == pytest.approx(3000)


def test_ordered_logit_probabilities():
    rng = np.random.default_rng(0)
    x = rng.normal(0, 0.5, 3000)
    lat = 1.6 * x + rng.logistic(size=3000)
    y = np.where(lat > 0.6, 0, np.where(lat > -0.4, 1, 2))
    coef = E.fit_ordered_logit(x, y)
    P = E.ordered_probs(np.linspace(-1, 1, 9), coef)
    assert np.allclose(P.sum(1), 1) and (P > 0).all()
    assert np.all(np.diff(P[:, 0]) > 0) and np.all(np.diff(P[:, 2]) < 0)
    assert coef[0] == pytest.approx(1.6, rel=0.15)


def _soccer_df(n_days=120, seed=3):
    rng = np.random.default_rng(seed)
    teams = [f"T{i}" for i in range(12)]
    rows = []
    d0 = pd.Timestamp("2026-01-01")
    for day in range(0, n_days, 3):
        perm = rng.permutation(teams)
        for h, a in zip(perm[::2], perm[1::2]):
            rows.append({"date": d0 + pd.Timedelta(days=day), "comp": "EPL", "home": h, "away": a, "neutral": False,
                         "hg": int(rng.poisson(1.5)), "ag": int(rng.poisson(1.1))})
    return pd.DataFrame(rows)


def test_soccer_elo_has_no_lookahead():
    df = _soccer_df()
    start = "2026-03-01"
    a = E.soccer_walk(df, start)
    # change every result from the second evaluation week on: forecasts up to the end of that week can't move
    cut = pd.Timestamp(start) + pd.Timedelta(days=7)
    df2 = df.copy()
    later = df2["date"] >= cut
    df2.loc[later, ["hg", "ag"]] = df2.loc[later, ["ag", "hg"]].to_numpy() + 3
    b = E.soccer_walk(df2, start)
    wk = a["date"] < cut + pd.Timedelta(days=7)
    assert len(a) == len(b) and wk.sum() > 0
    np.testing.assert_allclose(a.loc[wk, ["pH_elo", "pD_elo", "pA_elo"]], b.loc[wk, ["pH_elo", "pD_elo", "pA_elo"]])
    assert not np.allclose(a.loc[~wk, "pH_elo"], b.loc[~wk, "pH_elo"])
    assert np.allclose(a[["pH_elo", "pD_elo", "pA_elo"]].sum(axis=1), 1)


def test_nfl_elo_has_no_lookahead():
    rng = np.random.default_rng(5)
    teams = [f"N{i}" for i in range(8)]
    rows, gid = [], 0
    for season in (2025, 2026):
        for week in range(1, 7):
            perm = rng.permutation(teams)
            for h, a in zip(perm[::2], perm[1::2]):
                hs, as_ = int(rng.integers(10, 35)), int(rng.integers(10, 35))
                rows.append({"season": season, "week": week, "game_id": f"g{gid}", "neutral": False,
                             "date": pd.Timestamp(f"{season}-09-01") + pd.Timedelta(days=7 * week),
                             "home_team": h, "away_team": a, "result": hs - as_, "total": hs + as_})
                gid += 1
    g = pd.DataFrame(rows)
    a = E.nfl_walk(g, [2026])
    g2 = g.copy()
    hit = (g2.season == 2026) & (g2.week >= 3)
    g2.loc[hit, "result"] = -g2.loc[hit, "result"] + 7
    b = E.nfl_walk(g2, [2026]).set_index("game_id")
    a = a.set_index("game_id")
    early = g.set_index("game_id").loc[a.index, "week"] <= 3
    np.testing.assert_allclose(a.loc[early, "p_home_elo"], b.loc[early.index[early], "p_home_elo"])
    assert not np.allclose(a.loc[~early, "p_home_elo"], b.loc[early.index[~early], "p_home_elo"])


@settings(max_examples=30, deadline=None)
@given(st.lists(st.floats(0.01, 0.99), min_size=3, max_size=3))
def test_devig_rows_sum_to_one(p):
    q = np.array(p) / np.sum(p)
    dec = 1 / (q * 1.05)
    P = V.devig_rows(np.array([dec]))
    if (dec > 1.0).all():
        assert np.isfinite(P).all() and P.sum() == pytest.approx(1.0)
    else:  # a decimal price of 1 or less isn't a price: no probabilities rather than wrong ones
        assert np.isnan(P).all()


def test_market_free_settings_exist():
    from betmodel import engine
    from betmodel.nfl import NFLParams
    from betmodel.soccer import SoccerParams
    for k in engine.INDEPENDENT["soccer"]:
        assert hasattr(SoccerParams(), k)
    for k in engine.INDEPENDENT["nfl"]:
        assert hasattr(NFLParams(), k)
