"""GitHub safety rails (cloud.py): which branch may save data, how long data copies are kept, when a failed
scheduled run shows as failed, and the PC's backup before a pull. Nothing here talks to GitHub."""
from __future__ import annotations

import gzip
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from betmodel import cloud

NOW = datetime(2026, 12, 27, 22, 0, tzinfo=timezone.utc)


def _asset(t: datetime, i=0):
    return {"name": f"state-{t:%Y%m%dT%H%M%SZ}.tar.gz", "id": i}


# ------------------------------------------------------------------ which branch saves data
def test_the_pc_always_counts_as_live(no_actions):
    assert cloud.live_branch("o/r", None)


def test_only_the_default_branch_saves_on_github(monkeypatch, no_actions):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("DEFAULT_BRANCH", "main")
    monkeypatch.setenv("GITHUB_REF_NAME", "main")
    assert cloud.live_branch("o/r", None)
    monkeypatch.setenv("GITHUB_REF_NAME", "stage1b")
    assert not cloud.live_branch("o/r", None)
    monkeypatch.setenv("GITHUB_REF_NAME", "")
    assert not cloud.live_branch("o/r", None)


def test_branch_runs_dispatch_on_their_own_branch(monkeypatch, no_actions):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_REF_NAME", "stage1b")
    assert cloud._branch("o/r", None) == "stage1b"


# ------------------------------------------------------------------ keeping data copies
def test_recent_copies_newest_and_last_of_each_day_are_kept():
    a = [_asset(NOW - timedelta(minutes=20 * i), i) for i in range(12)]  # four hours, every 20 minutes
    gone = {x["name"] for x in cloud.states_to_delete(a, NOW)}
    kept = {x["name"] for x in a} - gone
    assert {x["name"] for x in a[:4]} <= kept  # the newest four
    assert len(kept) == 4  # all on one day: that day's last is already among the newest


def test_daily_then_weekly_copies_are_kept():
    a, i = [], 0
    for day in range(0, 200):  # two copies a day for 200 days
        for h in (3, 15):
            a.append(_asset(NOW.replace(hour=0) - timedelta(days=day) + timedelta(hours=h), i))
            i += 1
    times = sorted(cloud._asset_time(x) for x in a)
    gone = {x["name"] for x in cloud.states_to_delete(a, NOW)}
    kept = [cloud._asset_time(x) for x in a if x["name"] not in gone]
    newest = set(times[-cloud.KEEP_STATES:])
    window = timedelta(days=cloud.KEEP_DAILY_DAYS)
    recent = [t for t in kept if NOW - t <= window]
    old = [t for t in kept if NOW - t > window]
    # inside the window: each day's last copy, and nothing else but the newest few
    for d in {t.date() for t in times if NOW - t <= window}:
        last = max(t for t in times if t.date() == d and NOW - t <= window)
        day_kept = {t for t in recent if t.date() == d}
        assert last in day_kept
        assert day_kept - {last} <= newest
    # before it: exactly one per week, for every week that had copies
    assert len({t.isocalendar()[:2] for t in old}) == len(old)
    assert {t.isocalendar()[:2] for t in old} == {t.isocalendar()[:2] for t in times if NOW - t > window}


def test_coverage_survives_pruning_again_and_again():
    """Pruned every few days for two months, every week still has a copy, and every day in the window."""
    a = [_asset(NOW - timedelta(hours=6 * i), i) for i in range(4 * 150)]  # 150 days, four a day
    alive = list(a)
    for step in range(0, 61, 3):
        t = NOW + timedelta(days=step)
        gone = {x["name"] for x in cloud.states_to_delete(alive, t)}
        alive = [x for x in alive if x["name"] not in gone]
    end = NOW + timedelta(days=60)
    had = [cloud._asset_time(x) for x in a]
    left = [cloud._asset_time(x) for x in alive]
    assert {t.isocalendar()[:2] for t in had} == {t.isocalendar()[:2] for t in left}
    assert {t.date() for t in had if end - t <= timedelta(days=cloud.KEEP_DAILY_DAYS)} <= {t.date() for t in left}
    assert len(alive) < len(a) / 3


def test_unreadable_and_future_names_are_never_deleted():
    a = [_asset(NOW - timedelta(days=400), 1), {"name": "state-oops.tar.gz", "id": 2},
         _asset(NOW + timedelta(days=2), 3)]
    gone = {x["name"] for x in cloud.states_to_delete(a, NOW)}
    assert "state-oops.tar.gz" not in gone and a[2]["name"] not in gone


# ------------------------------------------------------------------ failed runs
@pytest.mark.parametrize("event, age, visible", [
    ("workflow_dispatch", 0.5, True),   # a run someone started always shows a failure
    ("schedule", 0.5, False),           # a scheduled one while the page is fresh: a warning
    ("schedule", 6.0, True),            # ...until the page is 6 hours old
    ("schedule", None, True),           # or its age can't be read
    (None, None, True),
])
def test_failure_is_visible(event, age, visible):
    assert cloud.failure_is_visible(event, age) is visible


# ------------------------------------------------------------------ the PC's backup before a pull
def _backup(name: str) -> Path:
    return Path(name)


def test_backups_keep_newest_and_one_a_day():
    names = [f"betmodel-{(NOW - timedelta(hours=8 * i)):%Y%m%dT%H%M%SZ}.db.gz" for i in range(60)]  # 20 days
    gone = {p.name for p in cloud.backups_to_delete([_backup(n) for n in names], NOW)}
    kept = [n for n in names if n not in gone]
    assert names[:cloud.KEEP_PC_BACKUPS] == kept[:cloud.KEEP_PC_BACKUPS]
    days = {cloud._backup_time(Path(n)).date() for n in kept}
    assert len(days) <= cloud.KEEP_PC_DAILY_DAYS + 1
    assert all(NOW - cloud._backup_time(Path(n)) <= timedelta(days=cloud.KEEP_PC_DAILY_DAYS) for n in kept)
    assert cloud.backups_to_delete([Path("betmodel-notadate.db.gz")], NOW) == []


def test_backup_db_makes_a_readable_copy(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    con = sqlite3.connect(data / "betmodel.db")
    con.execute("CREATE TABLE picks (id INTEGER, home TEXT)")
    con.execute("INSERT INTO picks VALUES (1, 'Arsenal')")
    con.commit()
    con.close()
    monkeypatch.setattr(cloud, "DATA", data)
    out = cloud.backup_db(tmp_path / "backups")
    assert out is not None and out.exists() and out.name.endswith(".db.gz")
    assert not list((tmp_path / "backups").glob("*.part"))
    raw = tmp_path / "restored.db"
    raw.write_bytes(gzip.decompress(out.read_bytes()))
    con = sqlite3.connect(raw)
    assert con.execute("SELECT home FROM picks").fetchall() == [("Arsenal",)]
    con.close()


def test_backup_db_without_a_database(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud, "DATA", tmp_path)
    assert cloud.backup_db(tmp_path / "b") is None


def test_pull_refuses_without_a_backup(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud, "repo", lambda: "o/r")
    monkeypatch.setattr(cloud, "token", lambda: None)
    monkeypatch.setattr(cloud, "_release", lambda rp, tk: {"assets": [_asset(NOW)]})
    monkeypatch.setattr(cloud, "STAMP", tmp_path / "cloud_state.json")
    monkeypatch.setattr(cloud, "_pc_only_picks", lambda: [])

    def broken(dest_dir=None):
        raise OSError("disk full")

    monkeypatch.setattr(cloud, "backup_db", broken)
    downloaded = []
    monkeypatch.setattr(cloud, "_download", lambda *a, **k: downloaded.append(a))
    with pytest.raises(RuntimeError, match="nothing was changed"):
        cloud.pull()
    assert downloaded == []


def test_code_upload_never_includes_private_files():
    pats = " ".join(cloud.CODE)
    for private in ("config.json", "data/", "snapshot", "logs", "audit", "dev/"):
        assert private not in pats.replace("config.example.json", "")
