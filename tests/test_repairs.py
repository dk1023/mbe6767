"""The one-time Stage 1b corrections (repairs.stage1b): set rows aside with a reason, correct two kickoffs, run
once, and delete nothing. On an empty database made for each test."""
from __future__ import annotations

from betmodel import repairs


def _pick(db, pid, sport, gd, home, away, market, created, source="leastbad", **kw):
    with db.connect() as con:
        con.execute("INSERT INTO picks (id, created_at, sport, comp, game_date, home, away, market, selection, odds, "
                    "stake, source, status, pnl) VALUES (?, ?, ?, 'X', ?, ?, ?, ?, 'H', 2.0, 5.0, ?, ?, ?)",
                    (pid, created, sport, gd, home, away, market, source, kw.get("status", "won"), kw.get("pnl", 5.0)))


def _pred(db, sport, comp, gd, home, away, kickoff):
    with db.connect() as con:
        con.execute("INSERT INTO predictions (sport, comp, game_date, home, away, kickoff, predicted_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, '2026-11-20 10:00:00')", (sport, comp, gd, home, away, kickoff))


def _seed(db):
    _pred(db, "soccer", "LALIGA", "2026-11-29", "Porto", "Barcelona", "2026-11-29 20:00:00")
    _pred(db, "soccer", "LALIGA", "2026-11-29", "La Coruna", "Barcelona", "2026-11-29 20:00:00")
    _pred(db, "nfl", "NFL", "2026-11-22", "PHI", "PIT", "2026-11-22 21:25:00")
    _pick(db, 2182, "soccer", "2026-11-29", "Porto", "Barcelona", "1X2", "2026-11-29 09:10")
    _pick(db, 9001, "soccer", "2026-11-29", "Porto", "Barcelona", "1X2", "2026-11-29 09:11", source="manual")
    _pick(db, 60, "soccer", "2026-11-22", "Liverpool", "Man United", "1X2", "2026-11-22 17:56")
    _pick(db, 61, "soccer", "2026-11-23", "Someone", "Else", "1X2", "2026-11-23 17:56")  # id 61, another game
    with db.connect() as con:
        con.execute("INSERT INTO odds (snap_at, sport, comp, game_date, home, away, market, selection, odds, book) "
                    "VALUES ('2026-11-29 08:00', 'soccer', 'LALIGA', '2026-11-29', 'Porto', 'Barcelona', '1X2', 'A', "
                    "1.5, 'draftkings')")


def _q(db, table, where="1=1"):
    with db.connect() as con:
        return con.execute(f"SELECT quarantine FROM {table} WHERE {where}").fetchall()


def test_stage1b_sets_aside_and_corrects(tmp_db):
    _seed(tmp_db)
    s = repairs.stage1b()
    assert _q(tmp_db, "predictions", "home='Porto'")[0][0].startswith("not a real fixture")
    assert _q(tmp_db, "predictions", "home='La Coruna'") == [(None,)]  # the real game stays
    assert _q(tmp_db, "picks", "id=2182")[0][0].startswith("not a real fixture")
    assert _q(tmp_db, "picks", "id=9001") == [(None,)]                 # a bet logged by hand is never touched
    assert _q(tmp_db, "odds")[0][0].startswith("not a real fixture")
    assert _q(tmp_db, "picks", "id=60")[0][0].startswith("logged at or after kickoff")
    assert _q(tmp_db, "picks", "id=61") == [(None,)]                   # same id, different game: left alone
    assert 61 in s["skipped"]
    with tmp_db.connect() as con:
        assert con.execute("SELECT kickoff, kickoff_src FROM predictions WHERE home='PHI'").fetchone() == \
            ("2026-11-22 18:00:00", "espn")
        assert con.execute("SELECT COUNT(*) FROM picks").fetchone()[0] == 4  # nothing deleted
    # the records leave them out
    assert set(tmp_db.picks()["id"]) == {9001, 61}
    assert set(tmp_db.predictions()["home"]) == {"La Coruna", "PHI"}
    assert "set aside" in repairs.note(s)


def test_stage1b_runs_once(tmp_db):
    _seed(tmp_db)
    assert repairs.stage1b() is not None
    with tmp_db.connect() as con:
        con.execute("UPDATE picks SET quarantine=NULL")
    assert repairs.stage1b() is None          # already done: nothing changes again
    assert _q(tmp_db, "picks", "id=60") == [(None,)]
    assert repairs.note(None) == ""


def test_stage1b_dry_run_changes_nothing(tmp_db):
    _seed(tmp_db)
    s = repairs.stage1b(dry_run=True)
    assert [p["id"] for p in s["late_picks"]] == [60]
    assert all(q == (None,) for q in _q(tmp_db, "picks"))
    assert repairs.stage1b() is not None      # the dry run didn't set the flag


def test_kickoff_fix_needs_the_stored_value_it_corrects(tmp_db):
    _pred(tmp_db, "nfl", "NFL", "2026-11-22", "PHI", "PIT", "2026-11-22 19:00:00")  # not the value it fixes
    s = repairs.stage1b()
    assert s["kickoffs"] == [] and "PHI v PIT kickoff" in s["skipped"]
    with tmp_db.connect() as con:
        assert con.execute("SELECT kickoff FROM predictions").fetchone()[0] == "2026-11-22 19:00:00"
