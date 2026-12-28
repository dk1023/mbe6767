"""Which saved predictions count as made before kickoff (db.parse_time, db.forecast_timing, db.pre_game).

Kickoffs are stored in UTC; run times (predicted_at) in New York time, as the runs write them; predicted_utc (from
Dec 2026) in UTC. Only a forecast shown to come before a known kickoff counts: a missing, unreadable, ambiguous or
estimated time means 'unknown', and unknown is never counted."""
from __future__ import annotations

import math

import pandas as pd
import pytest

from betmodel import db


def _rows(*pairs, **extra):
    return pd.DataFrame([{"sport": "soccer", "home": f"H{i}", "away": f"A{i}", "game_date": "2026-12-27",
                          "kickoff": ko, "predicted_at": at, **extra} for i, (ko, at) in enumerate(pairs)])


def _kept(df):
    return set(db.pre_game(df)["home"])


# ------------------------------------------------------------------ parse_time
@pytest.mark.parametrize("text, want", [
    ("2026-12-27 17:30:00", "2026-12-27 17:30:00"),
    ("2026-12-27 17:30", "2026-12-27 17:30:00"),
    ("2026-12-27T17:30:00Z", "2026-12-27 17:30:00"),
    ("2026-12-27T12:30:00-05:00", "2026-12-27 17:30:00"),
    ("2026-12-27 17:30:00.123456", "2026-12-27 17:30:00.123456"),
])
def test_parse_time_reads_utc_text(text, want):
    assert db.parse_time(text) == pd.Timestamp(want)


@pytest.mark.parametrize("bad", [None, "", "  ", float("nan"), "2026-12-27", "27/12/2026 17:30", "soon", "NaT",
                                 "2026-13-40 25:61"])
def test_parse_time_refuses_what_it_cant_read(bad):
    assert db.parse_time(bad) is None


def test_parse_time_new_york_clock():
    # winter: New York is UTC-5; summer: UTC-4
    assert db.parse_time("2026-12-27 10:00:00", db.RUN_TZ) == pd.Timestamp("2026-12-27 15:00:00")
    assert db.parse_time("2026-06-30 10:00:00", db.RUN_TZ) == pd.Timestamp("2026-06-30 14:00:00")


def test_parse_time_refuses_the_hour_the_clocks_change():
    # 1 Nov 2026, 01:30 happens twice in New York; 8 Mar 2026, 02:30 never happens
    assert db.parse_time("2026-11-01 01:30:00", db.RUN_TZ) is None
    assert db.parse_time("2026-03-08 02:30:00", db.RUN_TZ) is None
    # the same clock times are fine in UTC, and an explicit offset settles it
    assert db.parse_time("2026-11-01 01:30:00") == pd.Timestamp("2026-11-01 01:30:00")
    assert db.parse_time("2026-11-01 01:30:00-04:00", db.RUN_TZ) == pd.Timestamp("2026-11-01 05:30:00")


def test_parse_time_accepts_timestamps():
    assert db.parse_time(pd.Timestamp("2026-12-27 17:30")) == pd.Timestamp("2026-12-27 17:30")
    assert db.parse_time(pd.Timestamp("2026-12-27 12:30", tz="America/New_York")) == pd.Timestamp("2026-12-27 17:30")
    assert db.parse_time(pd.NaT) is None


# ------------------------------------------------------------------ forecast_timing
def test_timing_before_at_and_after_kickoff():
    ko = "2026-12-27 17:30:00"
    assert db.forecast_timing(ko, "2026-12-27 12:29:59") == "valid"  # 17:29:59 UTC
    assert db.forecast_timing(ko, "2026-12-27 12:30:00") == "late"   # exactly at kickoff: not before it
    assert db.forecast_timing(ko, "2026-12-27 13:00:00") == "late"


def test_timing_unknown_times_are_never_valid():
    assert db.forecast_timing(None, "2026-12-27 10:00:00") == "unknown"
    assert db.forecast_timing("2026-12-27 17:30:00", None) == "unknown"
    assert db.forecast_timing("2026-12-27", "2026-12-27 10:00:00") == "unknown"   # a date alone
    assert db.forecast_timing("2026-12-27 17:30:00", "2026-11-01 01:30:00") == "unknown"  # ambiguous clock


def test_timing_estimated_kickoff_is_unknown():
    assert db.forecast_timing("2026-12-27 17:30:00", "2026-12-27 10:00:00", kickoff_est=1) == "unknown"
    assert db.forecast_timing("2026-12-27 17:30:00", "2026-12-27 10:00:00", kickoff_est=0) == "valid"
    assert db.forecast_timing("2026-12-27 17:30:00", "2026-12-27 10:00:00", kickoff_est=math.nan) == "valid"


def test_timing_prefers_the_utc_stamp():
    # predicted_at (New York clock) says before; the UTC stamp, which is what was saved, says after
    assert db.forecast_timing("2026-12-27 17:30:00", "2026-12-27 10:00:00",
                              predicted_utc="2026-12-27T17:45:00Z") == "late"
    assert db.forecast_timing("2026-12-27 17:30:00", None, predicted_utc="2026-12-27T17:00:00Z") == "valid"


# ------------------------------------------------------------------ pre_game
def test_made_before_kickoff_is_kept():
    # 10:00 New York = 15:00 UTC, kickoff 17:30 UTC
    assert _kept(_rows(("2026-12-27 17:30:00", "2026-12-27 10:00:00.123456"))) == {"H0"}


def test_made_after_kickoff_is_left_out():
    # 13:00 New York = 18:00 UTC, after a 17:30 UTC kickoff
    assert _kept(_rows(("2026-12-27 17:30:00", "2026-12-27 13:00:00.000001"))) == set()


def test_made_at_kickoff_is_left_out():
    assert _kept(_rows(("2026-12-27 17:30:00", "2026-12-27 12:30:00"))) == set()


def test_summer_time_is_applied():
    # 30 June: New York is UTC-4, so 13:00 New York = 17:00 UTC, before a 17:30 kickoff
    assert _kept(_rows(("2026-06-30 17:30:00", "2026-06-30 13:00:00.5"))) == {"H0"}
    # in winter the same clock time is 18:00 UTC, after it
    assert _kept(_rows(("2026-12-30 17:30:00", "2026-12-30 13:00:00.5"))) == set()


def test_unknown_times_are_left_out():
    df = _rows((None, "2026-12-27 10:00:00"), ("2026-12-27 17:30:00", None), ("garbage", "2026-12-27 10:00:00"),
               ("2026-12-27 17:30:00", "2026-11-01 01:30:00"), ("2026-12-27 17:30:00", "2026-12-27 10:00:00"))
    assert _kept(df) == {"H4"}
    assert db.timing_counts(df) == {"valid": 1, "late": 0, "unknown": 4, "quarantined": 0}


def test_quarantined_and_estimated_rows_are_left_out():
    df = _rows(("2026-12-27 17:30:00", "2026-12-27 10:00:00"), ("2026-12-27 17:30:00", "2026-12-27 10:00:00"),
               ("2026-12-27 17:30:00", "2026-12-27 10:00:00"))
    df["quarantine"] = [None, "not a real fixture", None]
    df["kickoff_est"] = [0, 0, 1]
    assert _kept(df) == {"H0"}
    assert db.timing_counts(df) == {"valid": 1, "late": 0, "unknown": 1, "quarantined": 1}


def test_frames_without_times_keep_nothing():
    df = pd.DataFrame([{"home": "H", "away": "A"}])
    assert db.pre_game(df).empty


def test_empty_frame_passes_through():
    df = _rows()
    assert db.pre_game(df).empty
