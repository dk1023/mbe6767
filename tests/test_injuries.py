"""Injury snapshots (db.save_injuries): kept for good, stored again only when the list changes, every check logged."""
from __future__ import annotations

import random


ROWS = [("Arsenal", "Saka", "F", "hamstring", 0.9, 0.31, "FotMob"),
        ("Chelsea", "Palmer", "M", "suspended", 1.0, 0.27, "FotMob"),
        ("Leeds United", "Gray", "D", "knock", 0.5, 0.05, "FPL")]


def _count(db, table, where="1=1"):
    with db.connect() as con:
        return con.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]


def test_same_list_is_stored_once(tmp_db):
    db = tmp_db
    assert db.save_injuries("soccer", ROWS) is True
    shuffled = ROWS[:]
    random.Random(1).shuffle(shuffled)
    assert db.save_injuries("soccer", shuffled) is False  # same players, another order
    assert _count(db, "injuries") == 3
    assert _count(db, "injury_snaps") == 2
    assert _count(db, "injury_snaps", "stored=1") == 1


def test_a_change_is_stored(tmp_db):
    db = tmp_db
    db.save_injuries("soccer", ROWS)
    changed = ROWS[:2] + [("Leeds United", "Gray", "D", "knock", 0.25, 0.05, "FPL")]  # a new chance he's out
    assert db.save_injuries("soccer", changed) is True
    assert db.save_injuries("soccer", ROWS) is True  # and back again: a change too
    assert _count(db, "injuries") == 9
    assert _count(db, "injury_snaps", "stored=1") == 3


def test_an_empty_list_is_logged_without_rows(tmp_db):
    db = tmp_db
    db.save_injuries("soccer", ROWS)
    assert db.save_injuries("soccer", []) is True
    assert _count(db, "injuries") == 3
    with db.connect() as con:
        assert con.execute("SELECT n, stored FROM injury_snaps ORDER BY rowid DESC LIMIT 1").fetchone() == (0, 1)


def test_sports_are_kept_apart(tmp_db):
    db = tmp_db
    db.save_injuries("soccer", ROWS)
    assert db.save_injuries("nfl", ROWS) is True


def test_first_check_compares_with_older_snapshots(tmp_db):
    """A database from before the log: the newest stored list counts as the last one."""
    db = tmp_db
    with db.connect() as con:
        con.executemany("INSERT INTO injuries VALUES (?,?,?,?,?,?,?,?,?)",
                        [("2026-12-27 10:00", "soccer", *r) for r in ROWS])
    assert db.save_injuries("soccer", list(reversed(ROWS))) is False
    assert _count(db, "injuries") == 3
