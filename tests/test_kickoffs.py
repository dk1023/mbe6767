"""Kickoff times and what may happen before them: saving forecasts (frozen at kickoff, refused when the time is
unknown), logging bets, grading, and the ESPN / fixture-list checks on where a kickoff time comes from.

Times are set relative to the real clock (an hour ahead, an hour ago), so nothing here depends on today's date.
Every test that writes uses its own empty database (tmp_db); nothing uses the network."""
from __future__ import annotations

import pandas as pd
import pytest

from betmodel import db

H = pd.Timedelta(hours=1)


def _now():
    return db.now_utc()


def _pred(ko, **kw):
    row = {"sport": "soccer", "comp": "EPL", "home": "Arsenal", "away": "Chelsea", "game_date": "2026-12-27",
           "kickoff": None if ko is None else str(ko), "kickoff_src": "espn", "kickoff_est": 0,
           "predicted_at": str(pd.Timestamp.now()), "p_home": 0.5, "p_draw": 0.25, "p_away": 0.25}
    row.update(kw)
    return row


def _stored(tmp_db, **key):
    with tmp_db.connect() as con:
        con.row_factory = __import__("sqlite3").Row
        r = con.execute("SELECT * FROM predictions WHERE home=? AND away=? AND game_date=?",
                        (key.get("home", "Arsenal"), key.get("away", "Chelsea"),
                         key.get("game_date", "2026-12-27"))).fetchone()
        return dict(r) if r else None


# ------------------------------------------------------------------ save_prediction
def test_new_forecast_before_kickoff_is_saved(tmp_db):
    assert tmp_db.save_prediction(_pred(_now() + H)) == "new"
    assert _stored(tmp_db)["p_home"] == 0.5


def test_no_forecast_for_a_game_first_seen_after_kickoff(tmp_db):
    assert tmp_db.save_prediction(_pred(_now() - H)) == "refused"
    assert tmp_db.save_prediction(_pred(_now() + H, state="in")) == "refused"
    assert _stored(tmp_db) is None


def test_no_forecast_while_the_kickoff_is_unknown(tmp_db):
    assert tmp_db.save_prediction(_pred(None)) == "refused"
    assert tmp_db.save_prediction(_pred("2026-12-27")) == "refused"  # a date alone isn't a time
    assert _stored(tmp_db) is None


def test_an_estimated_kickoff_that_has_passed_does_not_freeze(tmp_db):
    # an exchange's rough time an hour ago doesn't show the game started: saved, but its timing stays 'unknown'
    assert tmp_db.save_prediction(_pred(_now() - H, kickoff_est=1, kickoff_src="kalshi")) == "new"
    assert tmp_db.timing(tmp_db.predictions()).tolist() == ["unknown"]


def test_forecast_updates_until_kickoff_then_freezes(tmp_db):
    tmp_db.save_prediction(_pred(_now() + H))
    assert tmp_db.save_prediction(_pred(_now() + H, p_home=0.6)) == "updated"
    assert _stored(tmp_db)["p_home"] == 0.6
    # kickoff: the stored row's own time has passed now (moved back an hour)
    with tmp_db.connect() as con:
        con.execute("UPDATE predictions SET kickoff=?", (str(_now() - H),))
    assert tmp_db.save_prediction(_pred(_now() - H, p_home=0.9, state="in", home_score=1, away_score=0)) == "frozen"
    s = _stored(tmp_db)
    assert s["p_home"] == 0.6                      # the forecast stays as issued
    assert (s["home_score"], s["away_score"], s["state"]) == (1, 0, "in")  # the score moves on


def test_espn_state_freezes_even_before_the_stored_time(tmp_db):
    # ESPN shows it under way though the stored kickoff is still ahead (an early start, a wrong time)
    tmp_db.save_prediction(_pred(_now() + H))
    assert tmp_db.save_prediction(_pred(_now() + H, p_home=0.9, state="in")) == "frozen"
    assert _stored(tmp_db)["p_home"] == 0.5


def test_postponed_game_is_frozen_with_no_score(tmp_db):
    tmp_db.save_prediction(_pred(_now() + H))
    assert tmp_db.save_prediction(_pred(_now() + H, p_home=0.9, state="off")) == "frozen"
    s = _stored(tmp_db)
    assert s["state"] == "off" and s["home_score"] is None and s["p_home"] == 0.5


def test_a_run_without_a_kickoff_time_keeps_the_stored_one(tmp_db):
    ko = _now() + 2 * H
    tmp_db.save_prediction(_pred(ko))
    assert tmp_db.save_prediction(_pred(None, p_home=0.55)) == "updated"
    s = _stored(tmp_db)
    assert s["p_home"] == 0.55 and tmp_db._utc(s["kickoff"]) == tmp_db._utc(ko)


def test_espn_corrects_a_frozen_kickoff(tmp_db):
    # stored with a wrong time that has passed; ESPN says it starts in an hour (rescheduled): the time is fixed,
    # which also makes the forecast count as made before the game
    wrong, right = _now() - 3 * H, _now() + H
    tmp_db.save_prediction(_pred(_now() + 5 * H))
    with tmp_db.connect() as con:
        con.execute("UPDATE predictions SET kickoff=?, predicted_utc=?",
                    (str(wrong), (wrong - H).strftime("%Y-%m-%dT%H:%M:%SZ")))
    assert tmp_db.save_prediction(_pred(right, p_home=0.99)) == "frozen"
    s = _stored(tmp_db)
    assert tmp_db._utc(s["kickoff"]) == tmp_db._utc(right) and s["p_home"] == 0.5
    assert tmp_db.timing(tmp_db.predictions()).tolist() == ["valid"]
    # by ESPN's time it hasn't started, so the next run may still update the forecast, but a fixture-list time
    # doesn't replace ESPN's, and neither does an estimate
    assert tmp_db.save_prediction(_pred(_now() + 9 * H, kickoff_src="fixtures", p_home=0.7)) == "updated"
    assert tmp_db.save_prediction(_pred(_now() + 9 * H, kickoff_src="espn", kickoff_est=1, p_home=0.7)) == "updated"
    s = _stored(tmp_db)
    assert s["p_home"] == 0.7 and tmp_db._utc(s["kickoff"]) == tmp_db._utc(right) and s["kickoff_src"] == "espn"


def test_an_estimate_never_replaces_a_real_time(tmp_db):
    real = _now() + 2 * H
    tmp_db.save_prediction(_pred(real, kickoff_src="fixtures"))
    tmp_db.save_prediction(_pred(_now() + 30 * H, kickoff_src="kalshi", kickoff_est=1))
    s = _stored(tmp_db)
    assert tmp_db._utc(s["kickoff"]) == tmp_db._utc(real) and s["kickoff_est"] == 0
    # a real time does replace an estimate
    tmp_db.save_prediction(_pred(_now() + 40 * H, home="Everton", kickoff_src="kalshi", kickoff_est=1))
    fixed = _now() + 41 * H
    tmp_db.save_prediction(_pred(fixed, home="Everton", kickoff_src="fixtures"))
    s = _stored(tmp_db, home="Everton")
    assert tmp_db._utc(s["kickoff"]) == fixed
    assert s["kickoff_est"] == 0 and s["kickoff_src"] == "fixtures"


def test_same_teams_on_different_days_are_different_games(tmp_db):
    # a league game and a cup tie between the same clubs: game_date keeps them apart
    tmp_db.save_prediction(_pred(_now() + H))
    tmp_db.save_prediction(_pred(_now() + 50 * H, game_date="2026-12-29", p_home=0.4))
    assert len(tmp_db.predictions()) == 2
    assert _stored(tmp_db, game_date="2026-12-29")["p_home"] == 0.4


def test_simultaneous_games_are_kept_apart(tmp_db):
    ko = _now() + H
    tmp_db.save_prediction(_pred(ko))
    tmp_db.save_prediction(_pred(ko, home="Everton", away="Fulham", p_home=0.3))
    assert len(tmp_db.predictions()) == 2
    assert _stored(tmp_db, home="Everton", away="Fulham")["p_home"] == 0.3
    assert _stored(tmp_db)["p_home"] == 0.5


def test_kickoffs_are_stored_as_utc_text(tmp_db):
    tmp_db.save_prediction(_pred(pd.Timestamp("2099-06-01 19:00", tz="Europe/London")))
    assert _stored(tmp_db)["kickoff"] == "2099-06-01 18:00:00"


def test_quarantined_rows_are_hidden_by_default(tmp_db):
    tmp_db.save_prediction(_pred(_now() + H))
    tmp_db.save_prediction(_pred(_now() + H, home="Luzern", away="Benfica"))
    with tmp_db.connect() as con:
        con.execute("UPDATE predictions SET quarantine='not a real fixture' WHERE home='Luzern'")
    assert set(tmp_db.predictions()["home"]) == {"Arsenal"}
    assert set(tmp_db.predictions(include_quarantined=True)["home"]) == {"Arsenal", "Luzern"}


# ------------------------------------------------------------------ move_kickoff
def _seed_game(tmp_db, ko):
    tmp_db.save_kalshi_games([{"sport": "soccer", "game_date": "2026-12-27", "home": "Arsenal", "away": "Chelsea",
                               "kickoff": str(ko), "code": "X"}])
    tmp_db.save_pm_games([{"sport": "soccer", "game_date": "2026-12-27", "home": "Arsenal", "away": "Chelsea",
                           "kickoff": str(ko), "event": "e"}])
    with tmp_db.connect() as con:
        con.execute("INSERT INTO odds (snap_at, sport, comp, game_date, home, away, market, selection, odds, book, "
                    "kickoff, hrs, kclv, kgraded_at) VALUES ('2026-12-27 08:00', 'soccer', 'EPL', '2026-12-27', "
                    "'Arsenal', 'Chelsea', '1X2', 'H', 2.0, 'draftkings', ?, 1.0, 0.05, 'x')", (str(ko),))
    tmp_db.add_pick({"sport": "soccer", "comp": "EPL", "game_date": "2026-12-27", "home": "Arsenal",
                     "away": "Chelsea", "market": "1X2", "selection": "H", "odds": 2.0, "stake": 5, "source": "auto"})
    with tmp_db.connect() as con:
        con.execute("UPDATE picks SET kclv=0.03, kclose=0.5, kgraded_at='x'")


def test_move_kickoff_moves_closes_and_hours(tmp_db):
    _seed_game(tmp_db, "2026-12-27 12:00:00")  # a default noon time
    n = tmp_db.move_kickoff("soccer", "2026-12-27", "Arsenal", "Chelsea", pd.Timestamp("2026-12-27 17:30"))
    assert n == 4  # kalshi_games, pm_games, the graded pick, the price-log row
    with tmp_db.connect() as con:
        assert con.execute("SELECT kickoff FROM kalshi_games").fetchone()[0] == "2026-12-27 17:30:00"
        assert con.execute("SELECT kickoff FROM pm_games").fetchone()[0] == "2026-12-27 17:30:00"
        k, hrs, kclv = con.execute("SELECT kickoff, hrs, kclv FROM odds").fetchone()
        assert (k, kclv) == ("2026-12-27 17:30:00", None)
        assert hrs == 4.5  # 08:00 New York = 13:00 UTC, 4.5 hours before 17:30 UTC
        assert con.execute("SELECT kgraded_at FROM picks").fetchone()[0] is None


def test_move_kickoff_leaves_matching_rows_alone(tmp_db):
    _seed_game(tmp_db, "2026-12-27 17:30:00")
    assert tmp_db.move_kickoff("soccer", "2026-12-27", "Arsenal", "Chelsea", "2026-12-27T17:30:30Z") == 0
    with tmp_db.connect() as con:
        assert con.execute("SELECT kgraded_at FROM picks").fetchone()[0] == "x"  # its close stands
        assert con.execute("SELECT kclv FROM odds").fetchone()[0] == 0.05


def test_move_kickoff_needs_a_time(tmp_db):
    _seed_game(tmp_db, "2026-12-27 12:00:00")
    assert tmp_db.move_kickoff("soccer", "2026-12-27", "Arsenal", "Chelsea", None) == 0


# ------------------------------------------------------------------ picks: kickoff_status, log, grading
def test_kickoff_status():
    from betmodel import picks as PK
    assert PK.kickoff_status({"kickoff": _now() + H}) == "pre"
    assert PK.kickoff_status({"kickoff": _now() - H}) == "started"
    assert PK.kickoff_status({"kickoff": None}) == "unknown"
    assert PK.kickoff_status({}) == "unknown"
    assert PK.kickoff_status({"kickoff": _now() + H, "kickoff_est": True}) == "unknown"
    # ESPN's own time stands in when the game has none of its own
    assert PK.kickoff_status({"kickoff": None, "espn": {"date_utc": _now() + H}}) == "pre"
    for st in ("in", "post", "off"):
        assert PK.kickoff_status({"kickoff": _now() + H, "espn": {"state": st}}) == "started"
    assert PK.kickoff_status({"kickoff": _now() + H, "final": "1-0"}) == "started"
    # no bet passes anything but 'pre'
    assert PK._started({"kickoff": None}) and PK._started({"kickoff": _now() - H})
    assert not PK._started({"kickoff": _now() + H})


def _cand(home, away="Chelsea"):
    return {"sport": "soccer", "comp": "EPL", "game_date": "2026-12-27", "home": home, "away": away,
            "market": "1X2", "selection": "H", "line": None, "odds": 2.1, "book": "draftkings",
            "model_prob": 0.5, "fair_odds": 2.0, "edge": 0.05, "stake": 5.0, "source": "auto"}


def test_log_only_on_games_shown_not_started(tmp_db):
    from betmodel import picks as PK
    games = [{"sport": "soccer", "home": "Arsenal", "away": "Chelsea", "kickoff": _now() + H},
             {"sport": "soccer", "home": "Everton", "away": "Chelsea", "kickoff": _now() - H},
             {"sport": "soccer", "home": "Fulham", "away": "Chelsea", "kickoff": None},
             {"sport": "soccer", "home": "Spurs", "away": "Chelsea", "kickoff": _now() + H, "kickoff_est": True}]
    new = PK.log([_cand("Arsenal"), _cand("Everton"), _cand("Fulham"), _cand("Spurs"), _cand("Leeds")], games)
    assert [c["home"] for c in new] == ["Arsenal"]  # Leeds: no game at all, so no kickoff either
    p = tmp_db.picks()
    assert p["home"].tolist() == ["Arsenal"] and p["origin"].tolist() == ["run"]


def test_manual_picks_are_marked(tmp_db):
    c = {**_cand("Arsenal"), "source": "manual"}
    assert tmp_db.add_pick(c)
    assert tmp_db.picks()["origin"].tolist() == ["manual"]


def test_quarantined_picks_are_hidden(tmp_db):
    tmp_db.add_pick(_cand("Arsenal"))
    tmp_db.add_pick(_cand("Luzern", "Benfica"))
    with tmp_db.connect() as con:
        con.execute("UPDATE picks SET quarantine='not a real fixture' WHERE home='Luzern'")
    assert tmp_db.picks()["home"].tolist() == ["Arsenal"]
    assert len(tmp_db.picks(include_quarantined=True)) == 2
    assert tmp_db.picks("open")["home"].tolist() == ["Arsenal"]


def test_could_be_over_needs_a_game_length():
    from types import SimpleNamespace
    from betmodel import picks as PK
    p = SimpleNamespace(sport="soccer", game_date="2026-12-27", home="Arsenal", away="Chelsea")
    key = ("soccer", "2026-12-27", "Arsenal", "Chelsea")
    assert not PK._could_be_over(p, {key: str(_now() - pd.Timedelta(minutes=60))})
    assert PK._could_be_over(p, {key: str(_now() - pd.Timedelta(minutes=100))})
    # no kickoff: the end of the game's day in New York stands in
    far = SimpleNamespace(sport="nfl", game_date="2099-01-01", home="KC", away="BUF")
    past = SimpleNamespace(sport="nfl", game_date="2001-01-01", home="KC", away="BUF")
    assert not PK._could_be_over(far, {}) and PK._could_be_over(past, {})


def test_latest_kickoff_is_the_end_of_the_new_york_day():
    from betmodel import picks as PK
    assert PK._latest_kickoff("2026-12-27") == pd.Timestamp("2026-12-28 05:00")  # winter: UTC-5
    assert PK._latest_kickoff("2026-07-04") == pd.Timestamp("2026-07-05 04:00")  # summer: UTC-4
    assert PK._latest_kickoff("not a date") is None


# ------------------------------------------------------------------ ESPN finals
def test_played_final_needs_a_known_kickoff():
    from betmodel import espn
    done = {"state": "post", "completed": True, "name": "STATUS_FULL_TIME"}
    assert espn.played_final(done, _now() - 3 * H, "soccer")
    assert not espn.played_final(done, None, "soccer")                       # unknown kickoff: not shown over
    assert not espn.played_final(done, _now() - pd.Timedelta(minutes=30), "soccer")  # too soon to be over
    assert not espn.played_final({**done, "name": "STATUS_POSTPONED"}, _now() - 3 * H, "soccer")
    assert not espn.played_final({**done, "completed": False}, _now() - 3 * H, "soccer")
    assert espn.game_state(done, None) == "off"


# ------------------------------------------------------------------ exchange-only games (freeodds)
def _kalshi_only(monkeypatch, espn_games, kalshi):
    from betmodel import espn, freeodds, polymarket
    monkeypatch.setattr(espn, "scoreboard", lambda comp, days=3, dates=None: espn_games)
    monkeypatch.setattr(freeodds, "kalshi_soccer", lambda comp, resolve: kalshi)
    monkeypatch.setattr(polymarket, "soccer", lambda comp, resolve: {})
    return freeodds


def _k(date):
    return {"date": pd.Timestamp(date), "h2h": {"H": 2.0, "D": 3.5, "A": 4.0}}


def test_exchange_only_game_needs_espn_or_the_fixture_list(monkeypatch):
    day = pd.Timestamp.today().normalize() + pd.Timedelta(days=1)
    fo = _kalshi_only(monkeypatch, [], {("Arsenal", "Chelsea"): _k(day + 15 * H),
                                        ("Luzern", "Benfica"): _k(day + 18 * H),
                                        ("Leeds", "Everton"): _k(day + pd.Timedelta(days=9))})
    known = {("Arsenal", "Chelsea"): (day + pd.Timedelta(hours=17.5), "fixtures", False)}
    out = fo.prices("EPL", lambda n: n, days=3, known=known)
    assert set(out) == {("Arsenal", "Chelsea")}
    assert (out[("Arsenal", "Chelsea")]["date"], out[("Arsenal", "Chelsea")]["date_src"]) == \
        (day + pd.Timedelta(hours=17.5), "fixtures")
    # left out and named: inside the slate's window but listed nowhere. Leeds v Everton (9 days ahead) is left out
    # too, but quietly: no fixture list has it yet and the slate wouldn't show it anyway
    assert fo.UNMATCHED["EPL"] == [("Luzern", "Benfica")]
    assert "Luzern v Benfica" in fo.unmatched_note() and "Leeds" not in fo.unmatched_note()


def test_exchange_only_game_takes_espns_time(monkeypatch):
    e = {"home_name": "Arsenal", "away_name": "Chelsea", "date_utc": pd.Timestamp("2026-12-27 17:30"),
         "state": "pre", "dk": None}
    fo = _kalshi_only(monkeypatch, [e], {("Arsenal", "Chelsea"): _k("2026-12-27 15:00")})
    out = fo.prices("EPL", lambda n: n, known={})
    r = out[("Arsenal", "Chelsea")]
    assert (r["date"], r["date_src"], r["date_est"]) == (pd.Timestamp("2026-12-27 17:30"), "espn", False)


def test_fixture_more_than_a_day_away_is_another_game(monkeypatch):
    fo = _kalshi_only(monkeypatch, [], {("Arsenal", "Chelsea"): _k("2026-12-27 15:00")})
    known = {("Arsenal", "Chelsea"): (pd.Timestamp("2027-02-10 20:00"), "fixtures", False)}
    assert fo.prices("EPL", lambda n: n, known=known) == {}


# ------------------------------------------------------------------ a competition's own clubs
def _df(rows):
    return pd.DataFrame([{"comp": c, "date": pd.Timestamp.today().normalize() - pd.Timedelta(days=d),
                          "home": h, "away": a} for c, h, a, d in rows])


def test_comp_teams_keeps_names_inside_the_competition():
    from betmodel import data_soccer as ds
    epl = [f"E{i}" for i in range(10)]
    rows = [("EPL", epl[i], epl[i + 1], 10) for i in range(9)] + [("SUI", "Luzern", "Basel", 5)]
    teams = epl + ["Luzern", "Basel", "Plzen"]
    got = ds.comp_teams(_df(rows), "EPL", teams)
    assert set(got) == set(epl)
    assert ds.comp_teams(_df(rows), "EPL", teams, extra=["Plzen", "Nobody"]) == sorted(epl + ["Plzen"])


def test_comp_teams_falls_back_when_the_data_has_too_few():
    from betmodel import data_soccer as ds
    teams = ["A", "B", "C"]
    assert ds.comp_teams(_df([("UCL", "A", "B", 1)]), "UCL", teams) == teams
    # matches older than the window don't count
    old = [("EPL", f"E{i}", f"E{i + 1}", 400) for i in range(9)]
    assert ds.comp_teams(_df(old), "EPL", teams) == teams


# ------------------------------------------------------------------ engine: ESPN records and kickoff times
def test_attach_espn_matches_within_the_competition_and_a_day():
    from betmodel import engine
    games = [{"comp": "EPL", "home_name": "Arsenal", "away_name": "Chelsea", "date_utc": pd.Timestamp("2026-12-27 17:30"),
              "espn_id": "1"},
             {"comp": "EPL", "home_name": "Arsenal", "away_name": "Chelsea", "date_utc": pd.Timestamp("2027-03-01 20:00"),
              "espn_id": "2"},
             {"comp": "SUI", "home_name": "Luzern", "away_name": "Benfica", "date_utc": pd.Timestamp("2026-12-27 17:30"),
              "espn_id": "3"}]
    d1 = {"sport": "soccer", "comp": "EPL", "home": "Arsenal", "away": "Chelsea", "date": pd.Timestamp("2026-12-27")}
    d2 = {"sport": "soccer", "comp": "EPL", "home": "Arsenal", "away": "Chelsea", "date": pd.Timestamp("2027-01-20")}
    engine._attach_espn([d1, d2], games, ["Arsenal", "Chelsea", "Luzern", "Benfica"],
                        {"EPL": ["Arsenal", "Chelsea"], "SUI": ["Luzern", "Benfica"]})
    assert d1["espn"]["espn_id"] == "1"
    assert d2["espn"] is None  # same clubs, but ESPN's listing is for another day


def test_reconcile_sets_espns_time_and_moves_stored_rows(tmp_db):
    from betmodel import engine
    _seed_game(tmp_db, "2026-12-27 12:00:00")
    est = {"sport": "soccer", "comp": "EPL", "home": "Arsenal", "away": "Chelsea", "date": pd.Timestamp("2026-12-27"),
           "kickoff": pd.Timestamp("2026-12-27 12:00"), "kickoff_src": "default", "kickoff_est": True,
           "priced_at": pd.Timestamp("2026-12-27 13:00"), "pregame": False,
           "espn": {"date_utc": pd.Timestamp("2026-12-27 17:30")}}
    notes = engine._reconcile_kickoffs([est])
    assert (est["kickoff"], est["kickoff_src"], est["kickoff_est"]) == (pd.Timestamp("2026-12-27 17:30"), "espn", False)
    assert est["pregame"] is True  # priced at 13:00 UTC, before ESPN's 17:30
    assert notes == []             # an estimate replaced isn't a moved kickoff
    with tmp_db.connect() as con:
        assert con.execute("SELECT kickoff FROM kalshi_games").fetchone()[0] == "2026-12-27 17:30:00"


def test_reconcile_notes_a_kickoff_that_moved(tmp_db):
    from betmodel import engine
    d = {"sport": "nfl", "comp": "NFL", "home": "KC", "away": "BUF", "date": pd.Timestamp("2026-12-27"),
         "kickoff": pd.Timestamp("2026-12-27 18:00"), "kickoff_src": "nflverse", "kickoff_est": False,
         "espn": {"date_utc": pd.Timestamp("2026-12-28 01:20")}}
    notes = engine._reconcile_kickoffs([d])
    assert d["kickoff"] == pd.Timestamp("2026-12-28 01:20") and len(notes) == 1 and "KC v BUF" in notes[0]
    # the same time again: nothing to do
    assert engine._reconcile_kickoffs([d]) == []


def test_prediction_row_scores_only_once_under_way():
    from betmodel import engine
    d = {"sport": "soccer", "comp": "EPL", "home": "Arsenal", "away": "Chelsea", "date": pd.Timestamp("2026-12-27"),
         "kickoff": pd.Timestamp("2026-12-27 17:30"), "kickoff_src": "espn", "kickoff_est": False,
         "p_model": [0.5, 0.25, 0.25], "xg": (1.5, 1.0),
         "espn": {"state": "off", "home_score": "0", "away_score": "0", "espn_id": "9"}}
    row = engine._prediction_row(d, pd.Timestamp("2026-12-27 10:00"), pd.Timestamp("2026-12-27 15:00"))
    assert "home_score" not in row and row["kickoff"] == "2026-12-27 17:30:00"
    assert row["predicted_utc"].startswith("2026-12-27T15:00:00") and row["kickoff_est"] == 0
    d["espn"]["state"] = "post"
    row = engine._prediction_row(d, pd.Timestamp("2026-12-27 10:00"), pd.Timestamp("2026-12-27 15:00"))
    assert (row["home_score"], row["away_score"]) == (0, 0)
