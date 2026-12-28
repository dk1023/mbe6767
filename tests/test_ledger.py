"""The forecast ledger: append-only, hash-chained, tamper-evident; forecasts recorded only on material change;
picks, grades and results synced from the tables with corrections as new entries; fixed-horizon selection uses
only what was recorded before each horizon."""
from __future__ import annotations

import json
import sqlite3

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from betmodel import db, ledger


def _e(i=0, **kw):
    e = {"entry_type": "forecast", "kind": "live", "event_id": f"soccer:2027-01-0{1 + i % 5}:A{i}|B{i}",
         "sport": "soccer", "comp": "EPL", "home": f"A{i}", "away": f"B{i}", "kickoff_utc": "2027-01-01T15:00:00Z",
         "as_of_utc": "2026-12-31T15:00:00Z", "horizon_h": 24.0, "payload": {"p": [0.5, 0.3, 0.2]}}
    e.update(kw)
    return e


def _row(home="Arsenal", away="Chelsea", ph=0.5, pd_=0.27, pa=0.23, **kw):
    r = {"sport": "soccer", "comp": "EPL", "game_date": "2027-01-02", "home": home, "away": away,
         "kickoff": "2027-01-02 15:00:00", "kickoff_src": "espn", "kickoff_est": 0,
         "predicted_at": "2027-01-01 10:00", "predicted_utc": "2027-01-01T15:00:00.000000Z",
         "p_home": ph, "p_draw": pd_, "p_away": pa, "m_home": 0.48, "m_draw": 0.28, "m_away": 0.24,
         "b_home": 0.481, "b_draw": 0.279, "b_away": 0.24, "xg_home": 1.6, "xg_away": 1.1, "call": "H",
         "call_text": "Arsenal 2-1", "call_prob": 0.5, "call_score": "2-1", "score_prob": 0.11, "mcall": "H",
         "issued": "issued", "issued_hash": "abc", "model_version": "m-test", "espn_id": "401"}
    r.update(kw)
    return r


def test_append_verify_head():
    assert ledger.append([_e(i) for i in range(3)]) == 3
    rs = ledger.rows()
    assert [r["seq"] for r in rs] == [1, 2, 3]
    assert rs[0]["prev_hash"] == ledger.GENESIS and rs[1]["prev_hash"] == rs[0]["row_hash"]
    assert ledger.verify(rs)[0]
    assert ledger.head()["row_hash"] == rs[-1]["row_hash"]


def test_update_and_delete_are_refused():
    ledger.append([_e()])
    con = db.connect()
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE ledger SET home='X' WHERE seq=1")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("DELETE FROM ledger")
    con.close()


def test_bad_type_or_kind_is_refused_and_nothing_written():
    with pytest.raises(ValueError):
        ledger.append([_e(0), _e(1, kind="replay")])
    assert ledger.rows() == []


def test_tampering_is_detected(tmp_path):
    ledger.append([_e(i) for i in range(6)])
    ledger.export(tmp_path)
    good = [json.loads(x) for x in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert ledger.verify(good)[0]
    for i, k, v in ((2, "home", "Z"), (4, "payload", '{"p":[0.9,0.05,0.05]}'), (0, "as_of_utc", "2027-01-02T00:00:00Z")):
        bad = [dict(x) for x in good]
        bad[i][k] = v
        ok, n, msg = ledger.verify(bad)
        assert not ok and n == i
    swapped = good[:2] + [good[3], good[2]] + good[4:]
    assert not ledger.verify(swapped)[0]
    assert not ledger.verify(good[:3] + good[4:])[0]
    hd = json.loads((tmp_path / "ledger_head.json").read_text())
    assert hd["chain_ok"] and hd["seq"] == 6 and hd["row_hash"] == good[-1]["row_hash"]


def test_canon_is_deterministic_and_json_safe():
    a = ledger.canon({"b": np.float64(0.1) + 0.2, "a": [np.int64(3), float("nan"), float("inf")]})
    b = ledger.canon({"a": [3, None, None], "b": 0.3})
    assert a == b == '{"a":[3,null,null],"b":0.3}'


def test_forecast_recorded_only_on_material_change():
    assert ledger.record_forecasts([(_row(), None)]) == 1
    assert ledger.record_forecasts([(_row(ph=0.51, pa=0.22), None)]) == 0   # 1 point: not material
    assert ledger.record_forecasts([(_row(ph=0.52, pa=0.21), None)]) == 1   # 2 points
    assert ledger.record_forecasts([(_row(ph=0.52, pa=0.21, model_version="m-new"), None)]) == 1
    assert ledger.record_forecasts([(_row(ph=0.52, pa=0.21, model_version="m-new",
                                          kickoff="2027-01-02 17:30:00"), None)]) == 1
    assert ledger.record_forecasts([(_row(ph=0.52, pa=0.21, model_version="m-new", kickoff="2027-01-02 17:30:00",
                                          call="D", call_score="1-1"), None)]) == 1
    fc = ledger.rows(entry_type="forecast")
    assert len(fc) == 5 and all(r["kind"] == "live" for r in fc)
    p = json.loads(fc[0]["payload"])
    assert p["streams"]["anchored"]["home"] == 0.5 and p["streams"]["market"]["home"] == 0.48
    assert p["provider_ids"] == {"espn": "401"} and fc[0]["horizon_h"] == 24.0


def test_independent_stream_and_bet_change_are_material(monkeypatch):
    from betmodel import picks
    d = {"ind": {"home": 0.44, "draw": 0.28, "away": 0.28, "xg": [1.4, 1.2], "over25": 0.5}}
    monkeypatch.setattr(picks, "game_bet", lambda d_: ("lean", {"market": "1X2", "selection": "H", "odds": 2.1,
                                                                 "edge": 0.01, "model_prob": 0.49}))
    monkeypatch.setattr(picks, "bet_kind", lambda d_, src: "lean")
    assert ledger.record_forecasts([(_row(), d)]) == 1
    p = json.loads(ledger.rows()[0]["payload"])
    assert p["streams"]["independent"]["home"] == 0.44 and p["bet"]["label"] == "lean"
    assert ledger.record_forecasts([(_row(), d)]) == 0
    monkeypatch.setattr(picks, "game_bet", lambda d_: ("lean", {"market": "1X2", "selection": "A", "odds": 4.0,
                                                                 "edge": 0.01, "model_prob": 0.26}))
    assert ledger.record_forecasts([(_row(), d)]) == 1


def _pick(con, **kw):
    v = {"created_at": "2027-01-01 10:00", "sport": "soccer", "comp": "EPL", "game_date": "2027-01-02",
         "home": "Arsenal", "away": "Chelsea", "market": "1X2", "selection": "H", "line": None, "odds": 2.1,
         "book": "Kalshi", "model_prob": 0.52, "fair_odds": 1.92, "edge": 0.09, "stake": 5.0, "source": "auto",
         "status": "open", "origin": "run"}
    v.update(kw)
    cur = con.execute(f"INSERT INTO picks ({', '.join(v)}) VALUES ({', '.join('?' * len(v))})", list(v.values()))
    return cur.lastrowid


def test_picks_grades_withdrawals_and_corrections():
    con = db.connect()
    pid = _pick(con)
    lid = _pick(con, home="Leeds", away="Hull", source="lean", selection="A", stake=2.5)
    _pick(con, home="Leeds", away="Hull", source="manual", origin="manual", selection="H")   # never in the ledger
    con.commit()
    assert ledger.sync_outcomes() == {"pick": 2, "grade": 0, "result": 0}
    assert ledger.sync_outcomes() == {"pick": 0, "grade": 0, "result": 0}
    con.execute("UPDATE picks SET status='won', pnl=5.5, score='2-1', settled_at='2027-01-02 12:00' WHERE id=?", (pid,))
    con.commit()
    assert ledger.sync_outcomes()["grade"] == 1
    con.execute("UPDATE picks SET pnl=5.4 WHERE id=?", (pid,))                     # a regrade
    con.commit()
    assert ledger.sync_outcomes()["grade"] == 1
    g = ledger.rows(entry_type="grade")
    assert g[1]["supersedes"] == g[0]["seq"] and json.loads(g[1]["payload"])["pnl"] == 5.4
    # the lean changes side (a new pick that supersedes), then is dropped before kick-off (withdrawn)
    con.execute("DELETE FROM picks WHERE id=?", (lid,))
    _pick(con, home="Leeds", away="Hull", source="lean", selection="H", stake=2.5)
    con.commit()
    assert ledger.sync_outcomes()["pick"] == 1
    con.execute("DELETE FROM picks WHERE source='lean'")
    con.commit()
    assert ledger.sync_outcomes()["grade"] == 1
    last = ledger.rows(entry_type="grade")[-1]
    assert last["ref"] == "lean:soccer:2027-01-02:Leeds|Hull" and json.loads(last["payload"])["status"] == "withdrawn"
    assert ledger.sync_outcomes() == {"pick": 0, "grade": 0, "result": 0}
    assert ledger.verify(ledger.rows())[0]
    con.close()


def test_results_and_score_corrections():
    con = db.connect()
    con.execute("INSERT INTO predictions (sport, comp, game_date, home, away, kickoff, state, home_score, away_score) "
                "VALUES ('nfl','NFL','2027-01-03','BUF','NYJ','2027-01-03 18:00:00','post',24,17)")
    con.execute("INSERT INTO predictions (sport, comp, game_date, home, away, kickoff, state) "
                "VALUES ('soccer','EPL','2027-01-03','Leeds','Hull','2027-01-03 15:00:00','off')")
    con.execute("INSERT INTO predictions (sport, comp, game_date, home, away, kickoff, state, home_score, away_score) "
                "VALUES ('soccer','EPL','2027-01-03','Spurs','Fulham','2027-01-03 15:00:00','in',1,0)")
    con.commit()
    assert ledger.sync_outcomes()["result"] == 2      # the game in progress isn't a result
    con.execute("UPDATE predictions SET away_score=20 WHERE home='BUF'")
    con.commit()
    assert ledger.sync_outcomes()["result"] == 1
    r = ledger.rows(entry_type="result")
    assert json.loads(r[-1]["payload"])["away_score"] == 20 and r[-1]["supersedes"] == r[0]["seq"]
    assert {json.loads(x["payload"])["status"] for x in r} == {"final", "called_off"}
    con.close()


def test_import_runs_once_and_marks_imported():
    con = db.connect()
    _pick(con)
    con.commit()
    con.close()
    info = ledger.import_history()
    assert info and info["imported"]["pick"] == 1
    assert ledger.import_history() is None
    assert {r["kind"] for r in ledger.rows()} == {"imported"}
    assert ledger.run_hook([(_row(), None)]).startswith("Ledger:")
    assert ledger.rows()[-1]["kind"] == "live"


def test_horizons_use_only_forecasts_recorded_before_each_horizon():
    base = {"entry_type": "forecast", "kind": "live", "event_id": "soccer:2027-01-02:A|B", "sport": "soccer",
            "comp": "EPL", "home": "A", "away": "B", "kickoff_utc": "2027-01-02T15:00:00Z"}
    s = lambda h: {"streams": {"anchored": {"home": h, "draw": 0.3, "away": 0.7 - h}}}
    ledger.append([{**base, "as_of_utc": "2027-01-01T09:00:00Z", "horizon_h": 30.0, "payload": s(0.40)},
                   {**base, "as_of_utc": "2027-01-02T12:00:00Z", "horizon_h": 3.0, "payload": s(0.60)},
                   {**base, "entry_type": "result", "as_of_utc": "2027-01-02T17:00:00Z",
                    "payload": {"status": "final", "home_score": 2, "away_score": 0}}])
    h = ledger.horizons().set_index("horizon_h")
    assert h.loc[24, "logloss"] == pytest.approx(-np.log(0.40), abs=1e-4)
    assert h.loc[6, "logloss"] == pytest.approx(-np.log(0.40), abs=1e-4)
    assert h.loc[1, "logloss"] == pytest.approx(-np.log(0.60), abs=1e-4)
    assert h.loc[0, "logloss"] == pytest.approx(-np.log(0.60), abs=1e-4)


@settings(max_examples=25, deadline=None)
@given(st.lists(st.tuples(st.integers(0, 9), st.floats(0, 1)), min_size=1, max_size=12), st.data())
def test_any_single_change_breaks_the_chain(items, data):
    ents = [_e(i, payload={"x": x}) for i, x in items]
    rs = []
    prev = ledger.GENESIS
    for n, e in enumerate(ents, start=1):
        rec = dict.fromkeys(ledger.FIELDS) | {k: e.get(k) for k in ledger.FIELDS if k in e}
        rec.update(seq=n, recorded_utc="2027-01-01T00:00:00Z", payload=ledger.canon(e["payload"]))
        rec["row_hash"], rec["prev_hash"] = ledger.entry_hash(prev, rec), prev
        prev = rec["row_hash"]
        rs.append(rec)
    assert ledger.verify(rs)[0]
    i = data.draw(st.integers(0, len(rs) - 1))
    k = data.draw(st.sampled_from(["home", "away", "event_id", "as_of_utc", "payload", "kind"]))
    bad = [dict(r) for r in rs]
    bad[i][k] = str(bad[i][k]) + "!"
    assert not ledger.verify(bad)[0]
