"""Soccer half markets (betmodel/halves.py): the chances add up, the market back-out is exact, grading uses each
half's own score, ESPN's goals by half must account for the final score, the user's 1u cap holds, and a half bet is
logged only on a game shown not to have started. Offline: ESPN's summary is a made-up reply."""
from __future__ import annotations

import io
import json
import urllib.request
from collections import namedtuple

import pandas as pd
import pytest
from hypothesis import given, settings, strategies as st

from betmodel import db, halves as HV

H = pd.Timedelta(hours=1)
rates = st.floats(0.2, 4.0, allow_nan=False, allow_infinity=False)


@settings(max_examples=60, deadline=None)
@given(rates, rates)
def test_half_chances_add_up_and_the_goal_ladder_never_rises(lh, la):
    c = HV.half_chances(lh, la)
    for h in HV.HALVES:
        res = c[h]["res"]
        assert abs(sum(res) - 1) < 1e-9 and all(0 <= x <= 1 for x in res)
        lad = [c[h]["ou"][ln] for ln in HV.LINES]
        assert all(0 <= x <= 1 for x in lad)
        assert all(b <= a + 1e-12 for a, b in zip(lad, lad[1:]))


def test_the_first_half_has_fewer_goals_than_the_second():
    c = HV.half_chances(1.5, 1.1)
    assert HV.SHARE < 0.5
    for ln in HV.LINES:
        assert c["1H"]["ou"][ln] < c["2H"]["ou"][ln]
    assert c["1H"]["res"][1] > c["2H"]["res"][1]  # fewer goals: more first halves end level


@pytest.mark.parametrize("lh,la", [(1.6, 1.1), (0.9, 2.2), (2.8, 0.7)])
def test_market_back_out_recovers_the_expected_goals(lh, la):
    ph, pa, po = HV._dc(lh, la)
    got = HV.rates_from_market((ph, 1 - ph - pa, pa), po)
    assert got is not None
    assert abs(got[0] - lh) < 0.03 and abs(got[1] - la) < 0.03


@pytest.mark.parametrize("p3,po", [((0.6, -0.1, 0.5), 0.5),  # home and away can't add up to 1 or more
                                   ((0.5, 0.2, 0.3), 1.0), ((float("nan"), 0.3, 0.2), 0.5), (None, 0.5), ((0.5, 0.3), 0.5)])
def test_market_back_out_refuses_unusable_chances(p3, po):
    assert HV.rates_from_market(p3, po) is None


@pytest.mark.parametrize("market,side,line,halves,want", [
    ("1H", "H", None, ((1, 0), (0, 2)), "won"),     # 1st half 1-0
    ("2H", "H", None, ((1, 0), (0, 2)), "lost"),    # 2nd half 0-2
    ("2H", "A", None, ((1, 0), (0, 2)), "won"),
    ("1H", "D", None, ((0, 0), (1, 1)), "won"),
    ("1HOU", "OVER", 0.5, ((1, 0), (0, 0)), "won"),
    ("1HOU", "UNDER", 0.5, ((1, 0), (0, 0)), "lost"),
    ("2HOU", "UNDER", 1.5, ((0, 0), (1, 1)), "lost"),
    ("2HOU", "OVER", 2.0, ((0, 0), (1, 1)), "push"),
    ("1H", "H", None, None, None),                  # no goals by half yet: not graded
    ("1HOU", "OVER", "x", ((1, 0), (0, 0)), None),  # unreadable line
])
def test_grade_uses_that_halfs_own_score(market, side, line, halves, want):
    assert HV.grade(market, side, line, halves) == want


def test_a_half_bet_is_graded_from_its_half_and_waits_without_one():
    from betmodel import picks as PK
    P = namedtuple("P", "sport market selection line")
    st_, score, *_ = PK._grade_from_score(P("soccer", "1H", "A", None), 1, 2, halves=((0, 1), (1, 1)))
    assert st_ == "won" and score == "1-2 (1st half 0-1)"
    assert PK._grade_from_score(P("soccer", "1H", "A", None), 1, 2, halves=None) is None


def test_tidy_quotes_drops_incoherent_prices():
    good = {"1H": {"res": {"H": (0.33, 0.35), "D": (0.39, 0.41), "A": (0.25, 0.27)},
                   "tot": {0.5: (0.68, 0.70), 1.5: (0.33, 0.35)}}}
    assert HV.tidy_quotes(good) == good
    bad_res = {"1H": {"res": {"H": (0.40, 0.42), "D": (0.40, 0.42), "A": (0.30, 0.32)}, "tot": {}}}  # bids add to 1.10
    assert HV.tidy_quotes(bad_res) == {}
    bad_lad = {"2H": {"res": {}, "tot": {0.5: (0.40, 0.42), 1.5: (0.50, 0.52)}}}  # the over gets dearer with the line
    assert HV.tidy_quotes(bad_lad) == {}


def test_price_match_prices_yes_and_no_with_the_fee():
    from betmodel.freeodds import buy_odds
    q = {"1H": {"res": {"H": (0.33, 0.35), "D": (0.39, 0.41), "A": (0.25, 0.27)}, "tot": {1.5: (0.33, 0.35)}}}
    ph, pa, po = HV._dc(1.5, 1.1)
    hv = HV.price_match(q, (1.5, 1.1), (ph, 1 - ph - pa, pa), po, 0.1, 0.07)
    assert hv is not None and len(hv["offers"]) == 5  # three results, the over (Yes) and the under (No)
    by = {(o["market"], o["selection"]): o for o in hv["offers"]}
    assert by[("1HOU", "OVER")]["price"] == pytest.approx(0.35)       # Yes on the over: its ask
    assert by[("1HOU", "UNDER")]["price"] == pytest.approx(1 - 0.33)  # No on the over: 1 - its bid
    for o in hv["offers"]:
        assert o["odds"] == pytest.approx(buy_odds(o["price"], 0.07)) and o["odds"] > 1
        assert 0 < o["p_win_mkt"] < 1 and 0 < o["p_win"] < 1
    assert by[("1HOU", "OVER")]["p_win"] + by[("1HOU", "UNDER")]["p_win"] == pytest.approx(1)
    assert HV.price_match({}, (1.5, 1.1), (ph, 1 - ph - pa, pa), po, 0.1, 0.07) is None


def test_the_stake_cap_is_the_users_choice():
    assert HV.MAX_UNITS == 1.0  # Dec 27 2026: "Cap at 1u" while the half record is new


def _summary(home, away, score, name="STATUS_FULL_TIME", completed=True):
    c = {"status": {"type": {"completed": completed, "name": name, "description": "Full Time"}},
         "competitors": [{"homeAway": "home", "score": str(score[0]), "linescores": [{"displayValue": str(x)} for x in home]},
                         {"homeAway": "away", "score": str(score[1]), "linescores": [{"displayValue": str(x)} for x in away]}]}
    return json.dumps({"header": {"competitions": [c]}}).encode()


@pytest.mark.parametrize("home,away,score,name,completed,want", [
    ([1, 1], [0, 1], (2, 1), "STATUS_FULL_TIME", True, (((1, 0), (1, 1)), (2, 1))),
    ([1, 0], [0, 1], (2, 1), "STATUS_FULL_TIME", True, None),               # halves don't make the score
    ([1, 1], [0, 1], (2, 1), "STATUS_IN_PROGRESS", False, None),            # not final
    ([0, 0], [0, 0], (0, 0), "STATUS_POSTPONED", True, None),               # postponed
    ([1, 0, 1, 0], [0, 1, 0, 0], (2, 1), "STATUS_FINAL_AET", True, (((1, 0), (0, 1)), (1, 1))),  # bets: 90 minutes
])
def test_espn_goals_by_half_must_make_the_final_score(tmp_db, monkeypatch, home, away, score, name, completed, want):
    from betmodel import espn
    calls = []

    def fake(req, timeout=20):
        calls.append(req.full_url)
        return io.BytesIO(_summary(home, away, score, name, completed))
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    assert espn.half_goals("EPL", "740001") == want
    assert len(calls) == 1 and "summary?event=740001" in calls[0]
    if want is not None:  # kept once found: no second request
        assert espn.half_goals("EPL", "740001") == want and len(calls) == 1
    assert espn.half_goals("NFL", "740001") is None and espn.half_goals("EPL", None) is None


def _half_cand(home):
    return {"sport": "soccer", "comp": "EPL", "game_date": "2026-12-29", "home": home, "away": "Chelsea",
            "market": "1H", "selection": "H", "line": None, "odds": 2.9, "book": "kalshi_buy", "model_prob": 0.36,
            "fair_odds": 2.78, "edge": 0.04, "stake": 5.0, "units": 1.0, "source": "auto"}


def test_a_half_bet_is_logged_only_before_kickoff(tmp_db):
    from betmodel import picks as PK
    now = db.now_utc()
    games = [{"sport": "soccer", "home": "Arsenal", "away": "Chelsea", "kickoff": now + H},
             {"sport": "soccer", "home": "Everton", "away": "Chelsea", "kickoff": now - H},
             {"sport": "soccer", "home": "Fulham", "away": "Chelsea", "kickoff": None}]
    new = PK.log([_half_cand("Arsenal"), _half_cand("Everton"), _half_cand("Fulham")], games)
    assert [c["home"] for c in new] == ["Arsenal"]
    p = tmp_db.picks()
    assert p["market"].tolist() == ["1H"] and p["origin"].tolist() == ["run"]
