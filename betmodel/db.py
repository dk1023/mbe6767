"""Local SQLite database (data/betmodel.db).

Tables
  picks         every recommendation (and any bet you log by hand), graded automatically
  injuries      the injury/availability list, stored again only when it changes
  injury_snaps  every run's check of that list (time, size, fingerprint, whether it was stored)
  odds          snapshot of prices seen at recommendation time (line-movement history)
  api_cache     cached API responses (keeps API-Football inside its free quota)
  api_calls     per-day request counter
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path

import pandas as pd

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "betmodel.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS picks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    sport TEXT NOT NULL, comp TEXT, game_date TEXT NOT NULL,
    home TEXT NOT NULL, away TEXT NOT NULL,
    market TEXT NOT NULL,          -- 1X2 | OU25 | SPREAD | TOTAL | ML | PROP
    selection TEXT NOT NULL,       -- H/D/A, OVER/UNDER, team code, or player|stat|side|kind (PROP)
    line REAL,                     -- spread/total line for the selection (NULL for 1X2/ML)
    odds REAL NOT NULL,            -- decimal price recorded
    book TEXT,
    model_prob REAL, fair_odds REAL, edge REAL,
    stake REAL NOT NULL,           -- currency units
    source TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'open',   -- open | won | lost | push | void
    score TEXT, close_odds REAL, close_line REAL, clv REAL, pnl REAL, settled_at TEXT,
    UNIQUE (sport, game_date, home, away, market, selection, source)
);
CREATE TABLE IF NOT EXISTS injuries (
    snap_at TEXT, sport TEXT, team TEXT, player TEXT, pos TEXT, status TEXT,
    p_out REAL, value REAL, source TEXT
);
CREATE TABLE IF NOT EXISTS injury_snaps (
    snap_at TEXT, sport TEXT, n INTEGER, digest TEXT, stored INTEGER
);
CREATE TABLE IF NOT EXISTS odds (
    snap_at TEXT, sport TEXT, comp TEXT, game_date TEXT, home TEXT, away TEXT,
    market TEXT, selection TEXT, line REAL, odds REAL, book TEXT
);
CREATE TABLE IF NOT EXISTS predictions (
    sport TEXT, comp TEXT, game_date TEXT, home TEXT, away TEXT, kickoff TEXT, predicted_at TEXT,
    model_margin REAL, market_margin REAL, model_total REAL, market_total REAL,
    p_home REAL, p_draw REAL, p_away REAL, m_home REAL, m_draw REAL, m_away REAL,
    xg_home REAL, xg_away REAL,
    home_score INTEGER, away_score INTEGER, state TEXT, espn_id TEXT,
    PRIMARY KEY (sport, home, away, game_date)
);
CREATE TABLE IF NOT EXISTS kalshi_games (
    sport TEXT, game_date TEXT, home TEXT, away TEXT, kickoff TEXT, code TEXT,
    s_game TEXT, s_spread TEXT, s_total TEXT, home_k TEXT, away_k TEXT,
    PRIMARY KEY (sport, game_date, home, away)
);
CREATE TABLE IF NOT EXISTS pm_games (
    sport TEXT, game_date TEXT, home TEXT, away TEXT, kickoff TEXT, event TEXT, h_ab TEXT, a_ab TEXT,
    PRIMARY KEY (sport, game_date, home, away)
);
CREATE TABLE IF NOT EXISTS api_cache (key TEXT PRIMARY KEY, saved REAL, body TEXT);
CREATE TABLE IF NOT EXISTS api_calls (day TEXT, source TEXT, n INTEGER, PRIMARY KEY (day, source));
"""


# price log columns added after the first version of the odds table (added to older databases on first use)
ODDS_EXTRA = {"kickoff": "TEXT", "hrs": "REAL", "updated": "TEXT", "p_fair": "REAL", "p_mkt": "REAL", "edge": "REAL",
              "edge_mkt": "REAL", "rec": "INTEGER", "clv": "REAL", "close_line": "REAL", "close_odds": "REAL",
              "graded_at": "TEXT",
              "quarantine": "TEXT"}  # why a logged price is left out of every study (NULL: counted)
# Kalshi closing price for a bet: kclose = its fair chance at Kalshi's last pre-kickoff price,
# kclv = expected profit per 1 staked at that chance (closing-line value vs a sharp close)
KALSHI_EXTRA = {"kclv": "REAL", "kclose": "REAL", "kgraded_at": "TEXT"}
# predictions, added over time:
#   total_adj       NFL: the rain / wind / turf points added to the total before the game (situations.py)
#   predicted_utc   when the forecast was made, in UTC (predicted_at is the run's New York clock time)
#   kickoff_src     where the kickoff time came from: espn, fixtures (football-data), fixturedownload, nflverse,
#                   kalshi (an estimate from its market's close time) or default (a made-up time on the right day)
#   kickoff_est     1 when the kickoff is an estimate: such a game counts as 'kickoff unknown' until ESPN confirms it
#   quarantine      why the row is left out of every record (NULL: counted), e.g. a fixture that doesn't exist
#   call ...        the forecast as issued, stored when it was made so a later change of settings can't rewrite it:
#                   call (H/D/A), call_text, call_prob (chance of that result), call_score (home-away),
#                   score_prob (chance of that exact score), mcall (the market-anchored rating's own call),
#                   b_home/b_draw/b_away, b_margin, b_total (the blend), issued ('issued', or 'recomputed' for
#                   rows from before Dec 2026, worked out once from their stored inputs), issued_hash (settings
#                   fingerprint), model_version
PRED_EXTRA = {"total_adj": "REAL", "predicted_utc": "TEXT", "kickoff_src": "TEXT", "kickoff_est": "INTEGER",
              "quarantine": "TEXT", "call": "TEXT", "call_text": "TEXT", "call_prob": "REAL", "call_score": "TEXT",
              "score_prob": "REAL", "mcall": "TEXT", "b_home": "REAL", "b_draw": "REAL", "b_away": "REAL",
              "b_margin": "REAL", "b_total": "REAL", "issued": "TEXT", "issued_hash": "TEXT", "model_version": "TEXT"}
# player props (props.py): which Kalshi markets price the bet, as JSON {s: series, t: tickers, k: steps, x: k, ko}
PROP_EXTRA = {"kref": "TEXT"}
# origin: 'run' (logged by a model run before kickoff), 'manual' (a bet you logged), NULL (logged before Dec 2026);
# quarantine: why the pick is left out of every record and isn't graded (NULL: counted)
PICK_EXTRA = {"origin": "TEXT", "quarantine": "TEXT"}
_migrated = False


def connect() -> sqlite3.Connection:
    global _migrated
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    if not _migrated:
        for table, cols in (("odds", {**ODDS_EXTRA, **KALSHI_EXTRA}),
                            ("picks", {**KALSHI_EXTRA, **PROP_EXTRA, **PICK_EXTRA}), ("predictions", PRED_EXTRA)):
            have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            for c, t in cols.items():
                if c not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {c} {t}")
        con.commit()
        _migrated = True
    return con


def save_kalshi_games(rows: list[dict]) -> None:
    """Which Kalshi markets belong to each game, with the model's kickoff time (to fetch closing prices later)."""
    if not rows:
        return
    cols = ["sport", "game_date", "home", "away", "kickoff", "code", "s_game", "s_spread", "s_total", "home_k", "away_k"]
    with connect() as con:
        con.executemany(f"INSERT OR REPLACE INTO kalshi_games ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                        [[r.get(c) for c in cols] for r in rows])


def save_pm_games(rows: list[dict]) -> None:
    """Which Polymarket US event each game is (its slug and team codes), with the model's kickoff time, to fetch
    its closing prices later."""
    if not rows:
        return
    cols = ["sport", "game_date", "home", "away", "kickoff", "event", "h_ab", "a_ab"]
    with connect() as con:
        con.executemany(f"INSERT OR REPLACE INTO pm_games ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                        [[r.get(c) for c in cols] for r in rows])


def now() -> str:
    return pd.Timestamp.now().strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------------ API cache / budget
def cache_get(key: str, ttl_h: float):
    with connect() as con:
        r = con.execute("SELECT saved, body FROM api_cache WHERE key=?", (key,)).fetchone()
    if r and time.time() - r[0] < ttl_h * 3600:
        return json.loads(r[1])
    return None


def cache_put(key: str, obj) -> None:
    with connect() as con:
        con.execute("INSERT OR REPLACE INTO api_cache VALUES (?,?,?)", (key, time.time(), json.dumps(obj)))


def _utc_day() -> str:
    return pd.Timestamp.utcnow().strftime("%Y-%m-%d")


def api_calls_today(source: str) -> int:
    with connect() as con:
        r = con.execute("SELECT n FROM api_calls WHERE day=? AND source=?", (_utc_day(), source)).fetchone()
    return r[0] if r else 0


def count_api_call(source: str) -> None:
    with connect() as con:
        con.execute("INSERT INTO api_calls VALUES (?,?,1) ON CONFLICT(day, source) DO UPDATE SET n=n+1",
                    (_utc_day(), source))


# ------------------------------------------------------------------ snapshots
def _injury_digest(rows) -> str:
    """A fingerprint of an injury list that ignores its order."""
    norm = sorted(json.dumps([None if (isinstance(x, float) and x != x) else x for x in r], default=str) for r in rows)
    return hashlib.sha256("\n".join(norm).encode()).hexdigest()[:16]


def save_injuries(sport: str, rows: list[tuple]) -> bool:
    """rows: (team, player, pos, status, p_out, value, source). The list is stored only when it differs from the
    last list stored for this sport, so the injuries table keeps every change without a copy per run. Every check
    is logged in injury_snaps (time, sport, players listed, fingerprint, whether stored), so the list in force at
    any run is the last one stored at or before it. Returns True if this list was stored."""
    t = now()
    rows = [tuple(r) for r in rows]
    digest = _injury_digest(rows)
    with connect() as con:
        last = con.execute("SELECT digest FROM injury_snaps WHERE sport=? AND stored=1 ORDER BY rowid DESC LIMIT 1",
                           (sport,)).fetchone()
        if last is None:  # the first check since the log began: compare with the newest snapshot stored before it
            at = con.execute("SELECT MAX(snap_at) FROM injuries WHERE sport=?", (sport,)).fetchone()[0]
            if at is not None:
                prev = con.execute("SELECT team, player, pos, status, p_out, value, source FROM injuries "
                                   "WHERE sport=? AND snap_at=?", (sport, at)).fetchall()
                last = (_injury_digest(prev),)
        store = last is None or last[0] != digest
        if store:
            con.executemany("INSERT INTO injuries VALUES (?,?,?,?,?,?,?,?,?)", [(t, sport, *r) for r in rows])
        con.execute("INSERT INTO injury_snaps (snap_at, sport, n, digest, stored) VALUES (?,?,?,?,?)",
                    (t, sport, len(rows), digest, int(store)))
    return store


ODDS_FIELDS = ["sport", "comp", "game_date", "home", "away", "market", "selection", "line", "odds", "book",
               "kickoff", "hrs", "updated", "p_fair", "p_mkt", "edge", "edge_mkt", "rec"]


ODDS_KEY = ["sport", "game_date", "home", "away", "market", "selection", "line", "book"]


def _same_price(a, b, tol: float) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) <= tol


def save_odds(rows: list[dict]) -> None:
    """Price log: every price a run saw, with the edge the model gave it (graded against the close later).
    A price is only logged again when it (or the model's chance for it) has moved since it was last logged,
    so runs every couple of hours don't fill the log with copies."""
    if not rows:
        return
    t = now()
    with connect() as con:
        con.execute(f"CREATE INDEX IF NOT EXISTS odds_key ON odds ({', '.join(ODDS_KEY)})")
        fresh = []
        for r in rows:
            where = " AND ".join(f"{c} IS ?" for c in ODDS_KEY)
            last = con.execute(f"SELECT odds, p_fair FROM odds WHERE {where} ORDER BY rowid DESC LIMIT 1",
                               [r.get(c) for c in ODDS_KEY]).fetchone()
            if last and _same_price(last[0], r.get("odds"), 1e-9) and _same_price(last[1], r.get("p_fair"), 0.005):
                continue
            fresh.append(r)
        con.executemany(f"INSERT INTO odds (snap_at, {', '.join(ODDS_FIELDS)}) "
                        f"VALUES (?, {', '.join('?' * len(ODDS_FIELDS))})",
                        [(t, *[r.get(c) for c in ODDS_FIELDS]) for r in fresh])


# ------------------------------------------------------------------ times
RUN_TZ = "America/New_York"  # the clock run times (predicted_at) are written in: the GitHub runs set TZ to it
# a time of day is required: 'YYYY-MM-DD HH:MM[:SS[.ffffff]]' ('T' allowed), with an optional zone (Z, +hh:mm)
_TS = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?(?:Z|[+-]\d{2}(?::?\d{2})?)?")


def _present(x) -> bool:
    return x is not None and not (isinstance(x, float) and x != x) and not (isinstance(x, str) and not x.strip())


def _truthy(x) -> bool:
    if not _present(x):
        return False
    try:
        return bool(int(x))
    except (TypeError, ValueError):
        return str(x).strip().lower() in ("true", "yes")


def parse_time(t, naive_tz: str = "UTC") -> pd.Timestamp | None:
    """A stored time as naive UTC, read strictly. Text must be a date AND a time of day ('YYYY-MM-DD HH:MM[:SS]',
    an optional zone); a date alone, or anything else, is None. A time without a zone is in naive_tz ('UTC' for
    kickoffs, RUN_TZ for run clocks), and one that doesn't exist or happens twice there (the hour the clocks
    change) is None too: an unknown time is never guessed."""
    if not _present(t):
        return None
    if isinstance(t, str):
        s = t.strip()
        if not _TS.fullmatch(s):
            return None
        try:
            ts = pd.Timestamp(s)
        except (TypeError, ValueError):
            return None
    else:
        try:
            ts = pd.Timestamp(t)
        except (TypeError, ValueError):
            return None
    if pd.isna(ts):
        return None
    if ts.tzinfo is None:
        try:
            ts = ts.tz_localize(naive_tz, ambiguous="raise", nonexistent="raise")
        except Exception:  # pytz / zoneinfo raise different errors for the hour the clocks change
            return None
    return ts.tz_convert("UTC").tz_localize(None)


def _utc(t) -> pd.Timestamp | None:
    """A stored kickoff as naive UTC, or None if it's missing or unreadable (see parse_time)."""
    return parse_time(t, "UTC")


def now_utc() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC").tz_localize(None)


def kicked_off(kickoff) -> bool:
    """True only when the kickoff time is known and has passed."""
    k = _utc(kickoff)
    return k is not None and k <= now_utc()


# ------------------------------------------------------------------ predictions (model vs result)
PRED_KEY = ["sport", "home", "away", "game_date"]
PRED_RESULT = ["home_score", "away_score", "state", "espn_id"]
PRED_FORECAST = ["comp", "kickoff", "predicted_at", "predicted_utc", "kickoff_src", "kickoff_est", "model_margin",
                 "market_margin", "model_total", "market_total", "p_home", "p_draw", "p_away", "m_home", "m_draw",
                 "m_away", "xg_home", "xg_away", "total_adj", "call", "call_text", "call_prob", "call_score",
                 "score_prob", "mcall", "b_home", "b_draw", "b_away", "b_margin", "b_total", "issued", "issued_hash",
                 "model_version"]
PRED_COLS = PRED_KEY + PRED_FORECAST + PRED_RESULT
STARTED_STATES = ("in", "post", "off")  # 'off': listed as over but not played to its end (postponed, say)
TIMING_WORDS = {"valid": "made before kickoff", "late": "made at or after kickoff",
                "unknown": "no reliable kickoff or forecast time", "quarantined": "set aside"}


def forecast_timing(kickoff, predicted_at, predicted_utc=None, kickoff_est=None) -> str:
    """'valid' (made before kickoff), 'late' (at kickoff or after) or 'unknown' (a time is missing, unreadable or
    ambiguous, or the kickoff is only an estimate). Only 'valid' forecasts count anywhere."""
    if _truthy(kickoff_est):
        return "unknown"
    ko = parse_time(kickoff, "UTC")
    at = parse_time(predicted_utc, "UTC") if _present(predicted_utc) else parse_time(predicted_at, RUN_TZ)
    if ko is None or at is None:
        return "unknown"
    return "valid" if at < ko else "late"


def timing(p: pd.DataFrame) -> pd.Series:
    """Each prediction's standing: 'valid', 'late', 'unknown' (forecast_timing) or 'quarantined' (set aside, see
    its quarantine column)."""
    if p.empty:
        return pd.Series([], index=p.index, dtype=object)

    def one(r):
        if _present(r.get("quarantine")):
            return "quarantined"
        return forecast_timing(r.get("kickoff"), r.get("predicted_at"), r.get("predicted_utc"), r.get("kickoff_est"))
    return p.apply(one, axis=1).astype(object)


def pre_game(p: pd.DataFrame) -> pd.DataFrame:
    """Only predictions shown to be made BEFORE kickoff (timing 'valid'). Rows made at or after kickoff, rows whose
    kickoff or forecast time is missing, unreadable or only an estimate, and rows set aside (quarantine) are left out
    of every record. (Until Nov 30 2026 the first run after kickoff could overwrite a prediction with in-game
    prices; until Dec 2026 a row whose time couldn't be read was counted.)"""
    if p.empty:
        return p
    if "predicted_at" not in p or "kickoff" not in p:
        return p.iloc[:0]
    return p[timing(p) == "valid"]


def timing_counts(p: pd.DataFrame) -> dict:
    """{'valid': n, 'late': n, 'unknown': n, 'quarantined': n} over a predictions frame."""
    t = timing(p)
    return {k: int((t == k).sum()) for k in TIMING_WORDS}


def save_prediction(p: dict) -> str:
    """Save a game's forecast before kickoff ('new', 'updated'). From kickoff on - by ESPN's state, or a kickoff
    time that is known (not an estimate), the stored one or this run's - the forecast is frozen ('frozen'): only
    the score, state, ESPN id and an ESPN-confirmed kickoff time are updated, and a run that no longer sees the game
    blanks nothing. A game with no stored forecast gets none once it has started, or while its kickoff time is
    unknown ('refused'): a forecast has to be shown to come from before the game."""
    key = [p["sport"], p["home"], p["away"], p["game_date"]]
    now = now_utc()
    inc_ko, inc_est = _utc(p.get("kickoff")), _truthy(p.get("kickoff_est"))
    p = {**p, "kickoff": None if inc_ko is None else str(inc_ko), "kickoff_est": int(inc_est)}  # stored as UTC text
    where = "sport=? AND home=? AND away=? AND game_date=?"
    with connect() as con:
        cur = con.execute(f"SELECT state, kickoff, kickoff_est, kickoff_src FROM predictions WHERE {where}",
                          key).fetchone()
        st_ko, st_est = (_utc(cur[1]), _truthy(cur[2])) if cur else (None, False)
        started = (p.get("state") in STARTED_STATES or (cur is not None and cur[0] in STARTED_STATES)
                   or (inc_ko is not None and not inc_est and inc_ko <= now)
                   or (st_ko is not None and not st_est and st_ko <= now))
        if cur is None:
            if started or inc_ko is None:
                return "refused"
            con.execute(f"INSERT INTO predictions ({', '.join(PRED_COLS)}) VALUES ({', '.join('?' * len(PRED_COLS))})",
                        [p.get(c) for c in PRED_COLS])
            return "new"
        sets = ["home_score=COALESCE(?, home_score)", "away_score=COALESCE(?, away_score)",
                "state=COALESCE(?, state)", "espn_id=COALESCE(?, espn_id)"]
        vals = [p.get("home_score"), p.get("away_score"), p.get("state"), p.get("espn_id")]
        if started:
            # ESPN's kickoff corrects the stored one even now: whether the forecast came before the game depends on it
            if (p.get("kickoff_src") == "espn" and not inc_est and inc_ko is not None
                    and (st_ko is None or st_est or abs(inc_ko - st_ko) > pd.Timedelta(minutes=1))):
                sets += ["kickoff=?", "kickoff_src=?", "kickoff_est=?"]
                vals += [str(inc_ko), "espn", 0]
            con.execute(f"UPDATE predictions SET {', '.join(sets)} WHERE {where}", vals + key)
            return "frozen"
        fc = [c for c in PRED_FORECAST if c not in ("kickoff", "kickoff_src", "kickoff_est")]
        sets += [f"{c}=?" for c in fc]
        vals += [p.get(c) for c in fc]
        # the stored kickoff stays when this run has none, when it's ESPN's and this run's isn't, and when this
        # run's is only an estimate and the stored one isn't
        keep = (inc_ko is None or (cur[3] == "espn" and p.get("kickoff_src") != "espn" and st_ko is not None)
                or (inc_est and st_ko is not None and not st_est))
        if not keep:
            sets += ["kickoff=?", "kickoff_src=?", "kickoff_est=?"]
            vals += [p.get("kickoff"), p.get("kickoff_src"), int(inc_est)]
        con.execute(f"UPDATE predictions SET {', '.join(sets)} WHERE {where}", vals + key)
        return "updated"


def update_score(sport, home, away, game_date, home_score, away_score, state) -> None:
    """Record a score / state from ESPN (missing values keep what's stored)."""
    with connect() as con:
        con.execute("UPDATE predictions SET home_score=COALESCE(?, home_score), away_score=COALESCE(?, away_score), "
                    "state=COALESCE(?, state) WHERE sport=? AND home=? AND away=? AND game_date=?",
                    (home_score, away_score, state, sport, home, away, game_date))


def predictions(include_quarantined: bool = False) -> pd.DataFrame:
    """Every saved prediction (set-aside rows only with include_quarantined), whatever its timing: records use
    pre_game() on top."""
    with connect() as con:
        q = "SELECT * FROM predictions" + ("" if include_quarantined else " WHERE quarantine IS NULL") + " ORDER BY kickoff"
        return pd.read_sql_query(q, con)


def move_kickoff(sport: str, game_date: str, home: str, away: str, kickoff) -> int:
    """A game's kickoff is ESPN's `kickoff`: rows stored with another time (an estimate, a default time, a time that
    moved) or none are brought into line. The exchanges' closing prices are taken at the kickoff in kalshi_games /
    pm_games, so a closing price already taken at the wrong time is cleared to be taken again, and the price log's
    hours-before-kickoff are worked out again. Rows already within a minute of it are left alone. Returns rows
    changed."""
    new = _utc(kickoff)
    if new is None:
        return 0
    key = [sport, game_date, home, away]
    w = "sport=? AND game_date=? AND home=? AND away=?"
    ko = str(new)

    def off(stored) -> bool:
        t = _utc(stored)
        return t is None or abs(t - new) > pd.Timedelta(minutes=1)
    n = 0
    with connect() as con:
        close_moved = False
        for t in ("kalshi_games", "pm_games"):
            bad = [(ko, rid) for rid, k in con.execute(f"SELECT rowid, kickoff FROM {t} WHERE {w}", key) if off(k)]
            if bad:
                con.executemany(f"UPDATE {t} SET kickoff=? WHERE rowid=?", bad)
                n += len(bad)
                close_moved = True
        if close_moved:  # closing prices taken at the wrong time: taken again at the right one
            n += con.execute(f"UPDATE picks SET kclv=NULL, kclose=NULL, kgraded_at=NULL WHERE {w} AND market != 'PROP' "
                             "AND kgraded_at IS NOT NULL", key).rowcount
        upd = []
        for rid, snap, k in con.execute(f"SELECT rowid, snap_at, kickoff FROM odds WHERE {w}", key).fetchall():
            if not off(k):
                continue
            at = parse_time(snap, RUN_TZ)  # the price log's snap_at is the run's New York clock time
            upd.append((ko, None if at is None else round((new - at).total_seconds() / 3600, 2), rid))
        con.executemany("UPDATE odds SET kickoff=?, hrs=?, kclv=NULL, kclose=NULL, kgraded_at=NULL WHERE rowid=?", upd)
        n += len(upd)
    return n


# ------------------------------------------------------------------ picks
PICK_COLS = ["sport", "comp", "game_date", "home", "away", "market", "selection", "line", "odds", "book",
             "model_prob", "fair_odds", "edge", "stake", "source"]


def add_pick(p: dict, origin: str | None = None) -> bool:
    """Insert a pick; returns False if the same pick was already logged (first price is kept). origin: 'run' for
    a model run's bets (the caller checks the game hasn't started: picks.log), 'manual' for a bet you logged."""
    origin = origin or ("manual" if p.get("source") == "manual" else "run")
    vals = [p.get(c) for c in PICK_COLS]
    with connect() as con:
        cur = con.execute(f"INSERT OR IGNORE INTO picks (created_at, {', '.join(PICK_COLS)}, origin) "
                          f"VALUES (?, {', '.join('?' * len(PICK_COLS))}, ?)", [now(), *vals, origin])
        if cur.rowcount > 0 and p.get("kref"):  # a player prop: the Kalshi markets that price it
            con.execute("UPDATE picks SET kref=? WHERE id=?", (p["kref"], cur.lastrowid))
        return cur.rowcount > 0


def picks(status: str | None = None, include_quarantined: bool = False) -> pd.DataFrame:
    """Logged picks, oldest game first. Set-aside picks (quarantine) are left out unless include_quarantined: they
    count in no record and aren't graded."""
    where = [] if include_quarantined else ["quarantine IS NULL"]
    if status:
        where.append("status=?")
    with connect() as con:
        q = "SELECT * FROM picks" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY game_date, id"
        return pd.read_sql_query(q, con, params=(status,) if status else ())


def update_pick(pid: int, **fields) -> None:
    keys = ", ".join(f"{k}=?" for k in fields)
    with connect() as con:
        con.execute(f"UPDATE picks SET {keys} WHERE id=?", [*fields.values(), pid])


DELETED = DB_PATH.parent / "deleted_picks.json"  # bets deleted on this PC: a GitHub pull mustn't bring them back
_PICK_KEY = "sport, game_date, home, away, market, selection, source"


def deleted_picks() -> list:
    try:
        return list(json.loads(DELETED.read_text(encoding="utf-8")).get("keys") or [])
    except (OSError, ValueError):
        return []


def delete_pick(pid: int) -> None:
    with connect() as con:
        key = con.execute(f"SELECT {_PICK_KEY} FROM picks WHERE id=?", (pid,)).fetchone()
        con.execute("DELETE FROM picks WHERE id=?", (pid,))
    if key is not None:
        try:
            keys = deleted_picks()
            if list(key) not in keys:
                DELETED.write_text(json.dumps({"keys": keys + [list(key)]}), encoding="utf-8")
        except OSError:
            pass
