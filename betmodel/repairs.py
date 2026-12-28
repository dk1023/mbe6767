"""One-time corrections to stored records. Each runs once (a flag in api_cache that also keeps its summary), lists
the rows it touches with the evidence for each, and deletes nothing: a row that can't count is set aside (its
quarantine column says why) and a corrected value keeps its old value in the summary.

Stage 1b (Dec 2026), checked against ESPN's scoreboards on a copy of GitHub's data from Dec 27:
  - four games that never happened, made when Kalshi team names were matched to the wrong clubs;
  - 14 picks logged at or after their game's kickoff (ESPN's time);
  - two NFL games whose stored kickoff times were each other's (3 h 25 min apart)."""
from __future__ import annotations

import pandas as pd

from . import db

STAGE1B = "repair:stage1b:v1"

# (sport, comp, game_date, home, away, the real fixture): no such game; the real one is stored as well
PHANTOMS = [
    ("soccer", "UCL", "2026-11-24", "Bodo/Glimt", "BW Linz", "Bodo/Glimt v LASK"),
    ("soccer", "UEL", "2026-11-26", "Luzern", "Benfica", "Viktoria Plzen v Benfica"),
    ("soccer", "SERIEA", "2026-11-28", "Frosinone", "Ajaccio", "Frosinone v Parma"),
    ("soccer", "LALIGA", "2026-11-29", "Porto", "Barcelona", "La Coruna v Barcelona"),
]
# id: (sport, game_date, home, away, market, ESPN kickoff UTC): logged at or after that kickoff (created_at is New
# York time). 31-32 and 60-70 were added on Nov 22 at 22:36 / 22:56 UTC by a backfill that's since been removed;
# 25308 was logged at 18:00 UTC, the minute its game kicked off.
LATE_PICKS = {
    31: ("nfl", "2026-11-22", "DET", "TB", "ML", "2026-11-22 18:00"),
    32: ("nfl", "2026-11-22", "DAL", "TEN", "TOTAL", "2026-11-22 18:00"),
    60: ("soccer", "2026-11-22", "Liverpool", "Man United", "1X2", "2026-11-22 16:30"),
    61: ("soccer", "2026-11-22", "Milan", "Frosinone", "1X2", "2026-11-22 17:00"),
    62: ("soccer", "2026-11-22", "Osasuna", "Malaga", "1X2", "2026-11-22 17:30"),
    63: ("nfl", "2026-11-22", "CAR", "BAL", "SPREAD", "2026-11-22 18:00"),
    64: ("nfl", "2026-11-22", "NYG", "JAX", "ML", "2026-11-22 21:25"),
    65: ("nfl", "2026-11-22", "BUF", "MIA", "ML", "2026-11-22 18:00"),
    66: ("nfl", "2026-11-22", "CHI", "NO", "ML", "2026-11-22 18:00"),
    67: ("soccer", "2026-11-22", "Atalanta", "Inter", "1X2", "2026-11-22 19:45"),
    68: ("soccer", "2026-11-22", "Getafe", "Ath Madrid", "1X2", "2026-11-22 20:00"),
    69: ("nfl", "2026-11-22", "LAC", "NYJ", "ML", "2026-11-22 21:05"),
    70: ("nfl", "2026-11-22", "DEN", "LV", "ML", "2026-11-22 21:25"),
    25308: ("nfl", "2026-12-20", "PIT", "BAL", "PROP", "2026-12-20 18:00"),
}
# (sport, game_date, home, away, stored kickoff, ESPN's kickoff), both UTC
KICKOFF_FIXES = [
    ("nfl", "2026-11-22", "NYG", "JAX", "2026-11-22 18:00:00", "2026-11-22 21:25:00"),
    ("nfl", "2026-11-22", "PHI", "PIT", "2026-11-22 21:25:00", "2026-11-22 18:00:00"),
]


def _pick_rows(con, where: str, params) -> list[dict]:
    cur = con.execute(f"SELECT id, source, market, selection, status, pnl, stake, created_at, quarantine FROM picks "
                      f"WHERE {where}", params)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def stage1b(dry_run: bool = False) -> dict | None:
    """The Stage 1b corrections, once. Returns their summary (None if already done). dry_run: work out the summary
    without changing anything or setting the flag."""
    if db.cache_get(STAGE1B, 24 * 3650) is not None:
        return None
    s = {"at": db.now(), "phantoms": [], "late_picks": [], "kickoffs": [], "skipped": []}
    with db.connect() as con:
        for sport, comp, gd, h, a, real in PHANTOMS:
            why = f"not a real fixture: the teams were matched wrongly (the game was {real})"
            key = (sport, gd, h, a)
            w = "sport=? AND game_date=? AND home=? AND away=?"
            n_pred = con.execute(f"SELECT COUNT(*) FROM predictions WHERE {w} AND comp=?", (*key, comp)).fetchone()[0]
            prs = _pick_rows(con, f"{w} AND COALESCE(source, '') != 'manual'", key)
            n_odds = con.execute(f"SELECT COUNT(*) FROM odds WHERE {w}", key).fetchone()[0]
            s["phantoms"].append({"game": f"{comp} {gd} {h} v {a}", "real": real, "predictions": n_pred,
                                  "picks": prs, "price_log_rows": n_odds})
            if not dry_run:
                con.execute(f"UPDATE predictions SET quarantine=? WHERE {w} AND comp=? AND quarantine IS NULL",
                            (why, *key, comp))
                con.execute(f"UPDATE picks SET quarantine=? WHERE {w} AND COALESCE(source, '') != 'manual' "
                            "AND quarantine IS NULL", (why, *key))
                con.execute(f"UPDATE odds SET quarantine=? WHERE {w} AND quarantine IS NULL", (why, *key))
        for pid, (sport, gd, h, a, market, ko) in LATE_PICKS.items():
            rows = _pick_rows(con, "id=? AND sport=? AND game_date=? AND home=? AND away=? AND market=? "
                                   "AND COALESCE(source, '') != 'manual'", (pid, sport, gd, h, a, market))
            if not rows:  # not this database's pick (or a bet logged by hand): left alone
                s["skipped"].append(pid)
                continue
            r = rows[0]
            at = db.parse_time(r["created_at"], db.RUN_TZ)
            if at is None or at < pd.Timestamp(ko):  # only if the stored time still shows it came at/after kickoff
                s["skipped"].append(pid)
                continue
            s["late_picks"].append({**r, "game": f"{h} v {a}", "kickoff_utc": ko, "created_utc": str(at)})
            if not dry_run:
                con.execute("UPDATE picks SET quarantine=? WHERE id=? AND quarantine IS NULL",
                            (f"logged at or after kickoff ({ko} UTC by ESPN; logged {at:%Y-%m-%d %H:%M} UTC)", pid))
        for sport, gd, h, a, old, new in KICKOFF_FIXES:
            cur = con.execute("SELECT kickoff FROM predictions WHERE sport=? AND game_date=? AND home=? AND away=?",
                              (sport, gd, h, a)).fetchone()
            if cur is None or db._utc(cur[0]) != pd.Timestamp(old):
                s["skipped"].append(f"{h} v {a} kickoff")
                continue
            s["kickoffs"].append({"sport": sport, "game_date": gd, "home": h, "away": a, "old": old, "new": new})
            if not dry_run:
                con.execute("UPDATE predictions SET kickoff=?, kickoff_src='espn', kickoff_est=0 WHERE sport=? AND "
                            "game_date=? AND home=? AND away=?", (new, sport, gd, h, a))
    if not dry_run:
        for k in s["kickoffs"]:  # the closing-price times and the price log's hours follow the kickoff
            k["rows_moved"] = db.move_kickoff(k["sport"], k["game_date"], k["home"], k["away"], k["new"])
        db.cache_put(STAGE1B, s)
    return s


def note(s: dict | None) -> str:
    """The run note for a repair that just ran ('' if none ran)."""
    if not s:
        return ""
    return (f"Records corrected once (Stage 1b): {sum(1 for p in s['phantoms'] if p['predictions'])} games that "
            f"never happened set aside with their {sum(len(p['picks']) for p in s['phantoms'])} pick(s); "
            f"{len(s['late_picks'])} pick(s) logged at or after kickoff set aside; {len(s['kickoffs'])} NFL kickoff "
            "time(s) corrected to ESPN's. Nothing was deleted.")


def issued_backfill() -> int:
    """Forecasts saved before calls were stored with them (before Dec 2026's Stage 1b): each one's call is worked out
    once from its saved numbers, with the code and fitted shape of that day, and stored marked 'recomputed', so
    later changes can't move it again. Touches only rows with no stored call (a forecast still before kickoff is
    stored as 'issued' by its next run anyway). Returns how many rows it stored."""
    from . import results
    with db.connect() as con:
        rows = pd.read_sql_query("SELECT * FROM predictions WHERE issued IS NULL AND call IS NULL", con)
    done = 0
    for r in rows.to_dict("records"):
        try:
            out = results.issue({k: (None if (v is not None and not isinstance(v, str) and pd.isna(v)) else v)
                                 for k, v in r.items()})
        except Exception as e:  # one unreadable row mustn't stop the rest
            print(f"  ! could not work out the call for {r['home']} v {r['away']} ({r['game_date']}): {e}")
            continue
        if out.get("call") is None:
            continue
        out["issued"] = "recomputed"
        sets = ", ".join(f"{c}=?" for c in results.ISSUED_COLS)
        with db.connect() as con:
            n = con.execute(f"UPDATE predictions SET {sets} WHERE sport=? AND home=? AND away=? AND game_date=? "
                            "AND issued IS NULL AND call IS NULL",
                            [out[c] for c in results.ISSUED_COLS] + [r["sport"], r["home"], r["away"],
                                                                      r["game_date"]]).rowcount
        done += n
    return done
