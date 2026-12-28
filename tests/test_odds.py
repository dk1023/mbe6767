"""Price conversion, margin removal (de-vig) and the model + market pool: chances must be chances."""
from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from betmodel import odds as O

prices = st.lists(st.floats(min_value=1.01, max_value=60.0, allow_nan=False, allow_infinity=False),
                  min_size=2, max_size=4)


@pytest.mark.parametrize("method", ["mult", "additive", "power", "shin"])
@settings(max_examples=150, deadline=None)
@given(decimals=prices)
def test_devig_gives_chances_that_add_to_one(method, decimals):
    p = O.devig(decimals, method)
    assert p.shape == (len(decimals),)
    if method == "additive":  # can go below zero on a very long price; that's the method, not a bug
        assert abs(p.sum() - 1) < 1e-9
        return
    assert np.all(np.isfinite(p))
    assert np.all(p > 0)
    assert abs(p.sum() - 1) < 1e-6


@settings(max_examples=150, deadline=None)
@given(decimals=prices)
def test_shin_and_power_keep_the_favourite_first(decimals):
    q = 1 / np.asarray(decimals)
    for method in ("power", "shin", "mult"):
        p = O.devig(decimals, method)
        assert np.argmax(p) == np.argmax(q) or np.isclose(p.max(), p[np.argmax(q)])


def test_devig_fair_prices_are_left_alone():
    # Kalshi-style prices that already add to 100%: nothing to remove
    p = O.devig([2.0, 2.0], "shin")
    assert np.allclose(p, [0.5, 0.5])


def test_devig_rejects_impossible_prices():
    assert np.all(np.isnan(O.devig([0.0, 2.0])))
    assert np.all(np.isnan(O.devig([float("inf"), 2.0])))


def test_shin_moves_chance_off_the_longshot():
    # a two-way price with margin: shin takes more of the margin off the longshot than proportional does
    dec = [1.25, 3.6]
    mult, shin = O.devig(dec, "mult"), O.devig(dec, "shin")
    assert shin[1] < mult[1] and shin[0] > mult[0]


@settings(max_examples=200, deadline=None)
@given(a=st.lists(st.floats(0.01, 1.0), min_size=3, max_size=3), b=st.lists(st.floats(0.01, 1.0), min_size=3, max_size=3),
       w=st.floats(0.0, 1.0))
def test_pool_gives_chances_that_add_to_one(a, b, w):
    a = np.array(a) / sum(a)
    b = np.array(b) / sum(b)
    p = O.pool(a, b, w)
    assert abs(p.sum() - 1) < 1e-9 and np.all(p > 0)
    if w == 0.0:
        assert np.allclose(p, b, atol=1e-9)
    if w == 1.0:
        assert np.allclose(p, a, atol=1e-9)


@pytest.mark.parametrize("text, dec", [("-110", 1 + 100 / 110), ("+150", 2.5), ("1.91", 1.91), ("100", 2.0),
                                       ("-200", 1.5)])
def test_parse_odds(text, dec):
    assert O.parse_odds(text) == pytest.approx(dec)


@pytest.mark.parametrize("dec, text", [(2.5, "+150"), (1.5, "-200"), (2.0, "+100"), (1.0, "n/a"),
                                       (float("nan"), "n/a")])
def test_to_american(dec, text):
    assert O.to_american(dec) == text


def test_parse_odds_rejects_even_or_less():
    with pytest.raises(ValueError):
        O.parse_odds("0.95")


def test_spct_never_shows_minus_zero():
    assert O.spct(-0.0001) == "0.0%"
    assert O.spct(0.023) == "+2.3%"
    assert O.spct(-0.01) == "-1.0%"
