"""Score grids and simulations: chances add to one, counts add to the number of runs, and the simulation agrees
with the exact chances it's drawn from (within its own noise)."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from betmodel import simulate as S
from betmodel.nfl import NFLModel


@settings(max_examples=100, deadline=None)
@given(lh=st.floats(0.2, 4.0), la=st.floats(0.2, 4.0), rho=st.floats(-0.15, 0.05))
def test_score_grid_is_a_distribution(lh, la, rho):
    m = S.score_grid(lh, la, rho)
    assert m.shape == (10, 10)
    assert np.all(m >= 0)
    assert abs(m.sum() - 1) < 1e-12


def _outcomes(m):
    i, j = np.indices(m.shape)
    return m[i > j].sum(), m[i == j].sum(), m[i < j].sum()


def test_soccer_simulation_counts_and_matches_its_grid(tmp_db):
    s = S.soccer(1.6, 1.1, -0.05, key="t1", n=40_000)
    assert s["home_wins"] + s["ties"] + s["away_wins"] == s["n"] == 40_000
    assert sum(s["margins"].values()) == s["n"] and sum(s["totals"].values()) == s["n"]
    h, d, a = _outcomes(S.score_grid(1.6, 1.1, -0.05))
    se = np.sqrt(0.25 / s["n"])  # the largest possible standard error of a share
    assert abs(s["home_wins"] / s["n"] - h) < 5 * se
    assert abs(s["ties"] / s["n"] - d) < 5 * se
    assert abs(s["away_wins"] / s["n"] - a) < 5 * se
    # the average goals come back too
    assert abs(s["avg"][0] - 1.6) < 0.05 and abs(s["avg"][1] - 1.1) < 0.05


def test_soccer_simulation_hits_a_target(tmp_db):
    target = (0.40, 0.30, 0.30)
    s = S.soccer(1.6, 1.1, -0.05, key="t2", n=40_000, target=target)
    se = np.sqrt(0.25 / s["n"])
    for got, want in zip((s["home_wins"], s["ties"], s["away_wins"]), target):
        assert abs(got / s["n"] - want) < 5 * se


def test_soccer_simulation_is_repeatable(tmp_db):
    a = S._soccer(1.3, 1.3, -0.05, "same", 10_000)
    b = S._soccer(1.3, 1.3, -0.05, "same", 10_000)
    assert a == b


def test_cover_and_over_under_add_to_one(tmp_db):
    s = S.soccer(1.4, 1.2, -0.05, key="t3", n=20_000)
    for line in (-1.5, -1.0, -0.5, 0.0, 0.5, 1.0):
        assert sum(S.cover(s, line)) == pytest.approx(1.0)
    for line in (0.5, 1.5, 2.0, 2.5, 3.5):
        assert sum(S.over_under(s, line)) == pytest.approx(1.0)
    # a whole-number line can push; a half line can't
    assert S.over_under(s, 2.0)[1] > 0 and S.over_under(s, 2.5)[1] == 0


def test_nfl_simulation_without_a_saved_shape_matches_the_win_chance(tmp_db):
    s = S.nfl(3.0, 44.0, 0.60, key="n1", n=40_000)
    assert s["home_wins"] + s["ties"] + s["away_wins"] == s["n"] == 40_000
    assert sum(s["margins"].values()) == s["n"]
    decided = s["home_wins"] + s["away_wins"]
    assert abs(s["home_wins"] / decided - 0.60) < 0.02
    assert s["ties"] / s["n"] < 0.02  # overtime leaves only a few ties
    assert abs(sum(s["avg"]) - 44.0) < 2.0


def _shape():
    keys = {k: 1.0 for k in range(-60, 61)}
    for k, w in {3: 2.2, -3: 2.2, 7: 1.6, -7: 1.6, 10: 1.2, -10: 1.2, 0: 0.2}.items():
        keys[k] = w
    return SimpleNamespace(key_margin=keys, sd_margin=13.5)


def test_nfl_simulation_follows_the_saved_margin_shape(tmp_db):
    S.save_margin_shape(_shape())
    s = S.nfl(2.5, 45.0, None, key="n2", n=40_000)
    q = NFLModel._centered(_shape().key_margin, 13.5, 2.5)
    for k in (3, 7, -3):
        got = s["margins"].get(k, 0) / s["n"]
        assert abs(got - q[k]) < 0.01, k
    # the projected margin is the 50/50 line (pushes aside)
    w, p, lo = S.cover(s, -2.5)
    assert abs(w - lo) < 0.03


@pytest.mark.parametrize("line", [-7.0, -3.0, -2.5, 0.0, 1.5, 3.0, 6.5])
def test_nfl_centred_distribution(line):
    q = NFLModel._centered(_shape().key_margin, 13.5, line)
    v = np.array(list(q.values()))
    assert abs(v.sum() - 1) < 1e-9 and np.all(v >= 0)
    # the line is balanced: above and below it (with a push split evenly) come up equally often
    above = sum(p for k, p in q.items() if k > line + 1e-9)
    below = sum(p for k, p in q.items() if k < line - 1e-9)
    push = q.get(int(line), 0.0) if float(line).is_integer() else 0.0
    assert abs((above + push / 2) - (below + push / 2)) < 0.01


def test_most_common_prefers_home_on_a_tie_of_counts():
    s = {"sport": "nfl", "home_wins": 10, "away_wins": 10, "ties": 0}
    assert S.most_common(s) == "H"
    s = {"sport": "soccer", "home_wins": 10, "away_wins": 5, "ties": 12}
    assert S.most_common(s) == "D"
