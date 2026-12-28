"""Shared test setup. Every test gets its own empty database in a temporary folder (even one that only touches
it in passing, like a simulation's cache), so the tests never read or change data/betmodel.db, and nothing here
uses the network."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _own_db(tmp_path, monkeypatch):
    """betmodel.db pointed at an empty database in a temporary folder for the length of every test."""
    from betmodel import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "betmodel.db")
    monkeypatch.setattr(db, "DELETED", tmp_path / "deleted_picks.json")
    monkeypatch.setattr(db, "_migrated", False)
    return db


@pytest.fixture
def tmp_db(_own_db):
    """The test's own empty database (every test has one; this names it)."""
    return _own_db


@pytest.fixture
def no_actions(monkeypatch):
    """As if running on the PC, not inside GitHub Actions."""
    for k in ("GITHUB_ACTIONS", "GITHUB_REF_NAME", "DEFAULT_BRANCH", "GITHUB_EVENT_NAME"):
        monkeypatch.delenv(k, raising=False)
