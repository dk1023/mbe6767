"""Forecasts are stored as issued (Stage 1b, NM3) and predictions are graded only on confirmed finals (D4).

- the call, its chance, the exact score and that score's own chance are stored with the forecast, and the records
  read them back: a later change of blend weights or fitted shape can't rewrite a forecast already made;
- rows saved before calls were stored get theirs worked out once, marked 'recomputed';
- the simulation's cache keys carry the whole fitted margin shape;
- a pre-game 0-0 or a mid-game score never grades a prediction, and past games stuck short of a final are
  fetched again by ESPN id."""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
import pytest

from betmodel import db

H = pd.Timedelta(hours=1)
SHAPE = {"keys": {3: 0.15, 7: 0.08, 10: 0.05, 14: 0.04}, "sd": 13.5}


def _soccer_row(**kw):
    row = {"sport": "soccer", "comp": "EPL", "home": "Arsenal", "away": "Chelsea", "game_date": "2026-12-27",
           "kickoff": str(db.now_utc() + 3 * H), "kickoff_src": "espn", "kickoff_est": 0,
           "predicted_at": str(pd.Timestamp.now()), "predicted_utc": None,
           "p_home": 0.50, "p_draw": 0.27, "p_away": 0.23, "m_home": 0.46, "m_draw": 0.28, "m_away": 0.26,
           "xg_home": 1.6, "xg_away": 1.0, "model_total": 2.6}
    row.update(kw)
    return row


def _nfl_row(**kw):
    row = {"sport": "nfl", "comp": "NFL", "home": "KC", "away": "LV", "game_date": "2026-12-27",
           "kickoff": str(db.now_utc() + 3 * H), "kickoff_src": "espn", "kickoff_est": 0,
           "predicted_at": str(pd.Timestamp.now()), "model_margin": 6.0, "market_margin": 7.5,
           "model_total": 44.0, "market_total": 45.5, "p_home": 0.68, "m_home": 0.72, "total_adj": 0.0}
    row.update(kw)
    return row


# ------------------------------------------------------------------ the issued call
def test_issue_matches_the_prediction_and_gives_the_exact_score_its_own_chance(tmp_db):
    from betmodel import results as R
    row = _soccer_row()
    out = R.issue(row)
    pr = R.row_prediction(SimpleNamespace(**row))
    assert out["call"] == pr["result"] and out["call_text"] == pr["text"]
    assert out["call_prob"] == pytest.approx(pr["prob"])
    h, a = pr["score"]
    assert out["call_score"] == f"{h}-{a}"
    s = pr["sim"]
    mode = {"H": s["mode_home"], "D": s["mode_draw"], "A": s["mode_away"]}[pr["result"]]
    assert out["score_prob"] == pytest.approx(mode[2] / s["n"])
    assert 0 < out["score_prob"] < out["call_prob"] < 1  # an exact score is never as likely as the result
    assert sum(out[k] for k in ("b_home", "b_draw", "b_away")) == pytest.approx(1.0)
    assert out["issued"] == "issued" and out["model_version"].startswith("m-") and len(out["issued_hash"]) == 16


def test_issue_nfl_stores_the_blend(tmp_db):
    from betmodel import results as R, simulate
    simulate.save_margin_shape(SimpleNamespace(key_margin=SHAPE["keys"], sd_margin=SHAPE["sd"]))
    out = R.issue(_nfl_row())
    mu, tau, p = R.blend_nfl(6.0, 44.0, 0.68, 7.5, 45.5, 0.72, 0.0)
    assert (out["b_margin"], out["b_total"], out["b_home"]) == pytest.approx((mu, tau, p))
    assert out["b_away"] == pytest.approx(1 - p) and out["b_draw"] is None
    assert out["call"] in ("H", "A") and out["mcall"] in ("H", "A")


def test_a_stored_call_survives_new_blend_weights(tmp_db, monkeypatch):
    """The record reads the call that was issued, not one worked out again under today's weights."""
    from betmodel import results as R
    row = _soccer_row(p_home=0.30, p_draw=0.30, p_away=0.40, m_home=0.48, m_draw=0.27, m_away=0.25)
    assert db.save_prediction({**row, **R.issue(row)}) == "new"
    stored = db.predictions().iloc[0]
    assert stored["call"] == "H" and stored["issued"] == "issued"  # the blend is 95% market: home
    monkeypatch.setattr(R, "blend_weights", lambda: (0.1, 0.15, 1.0))  # now all model: away
    assert R.row_prediction(stored)["result"] == "A"
    assert R.stored_prediction(stored)["result"] == "H"
    assert R.stored_prediction(stored)["issued"] == "issued"


def test_a_row_without_a_stored_call_is_marked_recomputed(tmp_db):
    from betmodel import results as R
    r = SimpleNamespace(**_soccer_row(), call=None, mcall=None)
    pr = R.stored_prediction(r)
    assert pr["issued"] == "recomputed" and pr["result"] in ("H", "D", "A")


def test_frozen_forecast_keeps_its_issued_call(tmp_db):
    from betmodel import results as R
    row = _soccer_row()
    db.save_prediction({**row, **R.issue(row)})
    first = db.predictions().iloc[0]["call_text"]
    later = _soccer_row(state="in", p_home=0.1, p_draw=0.1, p_away=0.8, m_home=0.1, m_draw=0.1, m_away=0.8)
    assert db.save_prediction({**later, **R.issue(later)}) == "frozen"
    assert db.predictions().iloc[0]["call_text"] == first


def test_backfill_stores_old_rows_once_marked_recomputed(tmp_db):
    from betmodel import repairs, results as R
    old = _soccer_row(kickoff=str(db.now_utc() - 30 * H))
    with db.connect() as con:  # a row saved before calls were stored with forecasts
        cols = [c for c in old if c in db.PRED_COLS]
        con.execute(f"INSERT INTO predictions ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                    [old[c] for c in cols])
    assert repairs.issued_backfill() == 1
    r = db.predictions().iloc[0]
    assert r["issued"] == "recomputed" and r["call"] == R.row_prediction(r)["result"]
    assert repairs.issued_backfill() == 0  # once only


def test_pred_words_keep_the_result_and_the_exact_score_apart():
    from betmodel import results as R
    p = {"result": "H", "who": "Leeds United", "prob": 0.54, "score_text": "1-0", "score_prob": 0.127}
    assert R.pred_words(p) == "Leeds United to win 54% · likeliest score 1-0 (12.7%)"
    assert R.pred_words({**p, "result": "D", "who": "Draw", "score_text": "1-1", "score_prob": 0.11}) == \
        "Draw 54% · likeliest score 1-1 (11.0%)"
    assert R.pred_words({**p, "score_text": None, "score_prob": None}) == "Leeds United to win 54%"
    assert R.pred_words(None) == "-"


def test_stored_prediction_with_display_names():
    from betmodel import results as R
    r = SimpleNamespace(sport="soccer", home="Leeds", away="Hull", call="A", call_score="0-2", call_prob=0.4,
                        score_prob=0.08, call_text="Hull 2-0", issued="issued")
    p = R.stored_prediction(r, {"Leeds": "Leeds United", "Hull": "Hull City"})
    assert (p["who"], p["score_text"], p["text"], p["score_prob"]) == ("Hull City", "2-0", "Hull City 2-0", 0.08)
    n = SimpleNamespace(sport="nfl", home="KC", away="LV", call="H", call_score="27-10", call_prob=0.8,
                        score_prob=0.02, call_text="KC 27-10", issued="recomputed")
    assert (R.stored_prediction(n)["text"], R.stored_prediction(n)["issued"]) == ("KC 27-10", "recomputed")


# ------------------------------------------------------------------ the simulation's cache keys
def test_shape_tag_sees_every_key_number():
    from betmodel import simulate
    other = {"keys": {**SHAPE["keys"], 3: 0.16}, "sd": SHAPE["sd"]}  # same spread, a different key number
    assert simulate.shape_tag(SHAPE) != simulate.shape_tag(other)
    assert simulate.shape_tag(SHAPE) == simulate.shape_tag({"keys": dict(reversed(SHAPE["keys"].items())),
                                                            "sd": SHAPE["sd"]})
    assert simulate.shape_tag(None) == "none"


def test_nfl_simulation_is_redone_when_the_shape_changes(tmp_db):
    from betmodel import simulate
    simulate.save_margin_shape(SimpleNamespace(key_margin=SHAPE["keys"], sd_margin=SHAPE["sd"]))
    a = simulate.nfl(3.0, 44.0, 0.6, "KC|LV|t", 20_000)
    simulate.save_margin_shape(SimpleNamespace(key_margin={**SHAPE["keys"], 3: 0.30}, sd_margin=SHAPE["sd"]))
    b = simulate.nfl(3.0, 44.0, 0.6, "KC|LV|t", 20_000)
    assert a is not b and a["margins"] != b["margins"]  # not the cached result of the old shape
    with db.connect() as con:
        keys = [k for (k,) in con.execute("SELECT key FROM api_cache WHERE key LIKE 'sim:%'")]
    tags = {simulate.shape_tag(SHAPE), simulate.shape_tag({"keys": {**SHAPE["keys"], 3: 0.30}, "sd": SHAPE["sd"]})}
    assert len(keys) == 2 and {k.rsplit(":", 1)[1] for k in keys} == tags


# ------------------------------------------------------------------ predictions graded on confirmed finals only
def _bet(**kw):
    r = {"sport": "soccer", "home": "Arsenal", "away": "Chelsea", "pred_state": "post", "home_score": 2.0,
         "away_score": 1.0, "status": "won", "score": "Arsenal 2-1 Chelsea"}
    r.update(kw)
    return SimpleNamespace(**r)


def test_confirmed_final_only():
    from betmodel import results as R
    assert R.confirmed_final(_bet()) == (2, 1)
    # a stale pre-game 0-0 or a mid-game score: the graded bet's score (ESPN's final) instead
    assert R.confirmed_final(_bet(pred_state="pre", home_score=0.0, away_score=0.0, score="Arsenal 4-0 Chelsea")) \
        == (4, 0)
    assert R.confirmed_final(_bet(pred_state="in", status="open", score=None)) == (None, None)
    assert R.confirmed_final(_bet(pred_state="off", home_score=0.0, away_score=0.0, status="void",
                                  score=None)) == (None, None)
    assert R.confirmed_final(_bet(sport="nfl", pred_state="in", home_score=7.0, away_score=7.0,
                                  score="NE 23 - KC 20")) == (20, 23)  # NFL text is 'AWAY a - HOME h'


def test_refresh_stuck_records_the_final_by_espn_id(tmp_db, monkeypatch):
    from betmodel import engine, espn
    ko = db.now_utc() - 30 * H
    for home, eid, state in (("Arsenal", "1", "pre"), ("Everton", "2", "in"), ("Fulham", None, "pre")):
        db.save_prediction(_soccer_row(home=home, kickoff=str(db.now_utc() + H)))
        with db.connect() as con:
            con.execute("UPDATE predictions SET kickoff=?, state=?, espn_id=?, home_score=0, away_score=0 "
                        "WHERE home=?", (str(ko), state, eid, home))
    calls = []

    def board(comp, days=4, dates=None):
        calls.append((comp, tuple(dates)))
        return [{"espn_id": "1", "state": "post", "home_score": "4", "away_score": "0"},
                {"espn_id": "2", "state": "off", "home_score": "0", "away_score": "0"}]
    monkeypatch.setattr(espn, "scoreboard", board)
    assert engine.refresh_stuck() == 2
    p = db.predictions().set_index("home")
    assert (p.loc["Arsenal", "state"], p.loc["Arsenal", "home_score"]) == ("post", 4)
    assert p.loc["Everton", "state"] == "off" and p.loc["Fulham", "state"] == "pre"  # no ESPN id: left alone
    day = ko.tz_localize("UTC").tz_convert(db.RUN_TZ).strftime("%Y%m%d")
    assert calls == [("EPL", (day,))]
    assert engine.refresh_stuck() == 0 and len(calls) == 1  # nothing left stuck with an id; no second fetch


def test_refresh_stuck_tries_a_day_at_most_once_a_day(tmp_db, monkeypatch):
    from betmodel import engine, espn
    db.save_prediction(_soccer_row(kickoff=str(db.now_utc() + H)))
    with db.connect() as con:
        con.execute("UPDATE predictions SET kickoff=?, state='pre', espn_id='1'", (str(db.now_utc() - 30 * H),))
    calls = []
    monkeypatch.setattr(espn, "scoreboard", lambda comp, days=4, dates=None: calls.append(dates) or [])
    assert engine.refresh_stuck() == 0 and engine.refresh_stuck() == 0
    assert len(calls) == 1


def test_best_bets_grades_the_prediction_on_the_final_not_a_stale_score(tmp_db):
    from betmodel import results as R
    row = _soccer_row(kickoff=str(db.now_utc() + H), p_home=0.7, p_draw=0.2, p_away=0.1, m_home=0.7,
                      m_draw=0.2, m_away=0.1)
    db.save_prediction({**row, **R.issue(row)})
    with db.connect() as con:  # stuck as ESPN's pre-game 0-0, but the bet was graded on the real final
        con.execute("UPDATE predictions SET kickoff=?, predicted_utc=?, state='pre', home_score=0, away_score=0",
                    (str(db.now_utc() - 30 * H), (db.now_utc() - 40 * H).strftime("%Y-%m-%dT%H:%M:%S.%fZ")))
    db.add_pick({"sport": "soccer", "comp": "EPL", "game_date": "2026-12-27", "home": "Arsenal", "away": "Chelsea",
                 "market": "1X2", "selection": "H", "odds": 1.5, "stake": 5, "source": "auto"}, origin="run")
    with db.connect() as con:
        con.execute("UPDATE picks SET status='won', score='Arsenal 4-0 Chelsea'")
    d = R.best_bets()
    assert d.iloc[0]["pred"]["result"] == "H" and d.iloc[0]["pred"]["issued"] == "issued"
    assert d["pred_hit"].tolist() == [True]


def test_a_forecast_made_before_kickoff_counts_when_its_pick_is_set_aside(tmp_db):
    from betmodel import results as R
    row = _soccer_row(kickoff=str(db.now_utc() + H), p_home=0.7, p_draw=0.2, p_away=0.1, m_home=0.7,
                      m_draw=0.2, m_away=0.1)
    db.save_prediction({**row, **R.issue(row)})
    with db.connect() as con:  # made 40 hours before a kickoff 30 hours ago; ESPN's final 2-0
        con.execute("UPDATE predictions SET kickoff=?, predicted_utc=?, state='post', home_score=2, away_score=0",
                    (str(db.now_utc() - 30 * H), (db.now_utc() - 40 * H).strftime("%Y-%m-%dT%H:%M:%S.%fZ")))
    db.add_pick({"sport": "soccer", "comp": "EPL", "game_date": "2026-12-27", "home": "Arsenal", "away": "Chelsea",
                 "market": "1X2", "selection": "H", "odds": 1.5, "stake": 5, "source": "leastbad"}, origin="run")
    with db.connect() as con:  # the pick was logged after kickoff: set aside, it counts nowhere
        con.execute("UPDATE picks SET status='won', score='Arsenal 2-0 Chelsea', quarantine='logged at or after kickoff'")
    d = R.best_bets()
    assert d.empty
    po = R.other_predictions(d)
    assert po[["home", "pred_hit"]].values.tolist() == [["Arsenal", True]]
    assert R.pred_record(po) == {"w": 1, "l": 0, "n": 1, "pct": 1.0}
    with db.connect() as con:  # a game not over yet isn't scored
        con.execute("UPDATE predictions SET state='in'")
    assert R.other_predictions(d).empty


def test_pred_record_never_counts_a_missing_grade_as_a_hit():
    from betmodel import results as R
    d = pd.DataFrame({"pred_hit": [True, False, None, float("nan")]}, dtype=object)
    assert R.pred_record(d) == {"w": 1, "l": 1, "n": 2, "pct": 0.5}
