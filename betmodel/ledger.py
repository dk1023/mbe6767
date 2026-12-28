"""The forecast ledger: an append-only, hash-chained record of every forecast OddSea issues, every bet it
publishes, and how each game and bet ended.

Nothing in it is ever changed or deleted: SQLite triggers refuse UPDATE and DELETE on the table. A correction is
a new entry that names the one it supersedes. Each entry's hash covers its content and the previous entry's hash,
so a later edit, deletion or reordering breaks the chain from that point on. `python -m betmodel ledger verify`
recomputes it, and the published page carries the newest hash (the chain head) so outside copies can be checked.

Entry types
  forecast  a game's forecast when first made and again whenever it changes materially (a chance moves 2 points,
            a margin or total 0.5 NFL points or 0.15 goals, the call, the bet or the code changes): the shipped
            market-anchored model, the market, the blend, the market-free model, the call with its most likely
            exact score, and the game's one bet with its label (rec / lean / neg = least-bad / away = stay away).
  pick      a published bet: a recommended bet when it's logged, or a game's tracked lean when its selection
            changes. Price changes alone are not new picks; the grade carries the final price.
  grade     how a pick was settled (won / lost / push / void), withdrawn before kick-off, or removed; a later
            correction appends a new grade that supersedes the old one.
  result    a game's confirmed final score (ESPN 'post'), or that it was called off; corrections supersede.
Kind 'live' entries are written by the run that made them. Kind 'imported' entries were copied once from the
older tables when the ledger started: they were recorded before the chain existed, so the chain only proves they
haven't changed since the import. Times are UTC ('...Z'); horizon_h = hours from forecast to the kickoff known then.
The ledger's start time is the start of the untouched evaluation holdout.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import pandas as pd

from . import db

GENESIS = "0" * 64
FIELDS = ("seq", "entry_type", "kind", "event_id", "sport", "comp", "home", "away", "kickoff_utc", "as_of_utc",
          "recorded_utc", "horizon_h", "model_version", "param_hash", "ref", "supersedes", "payload")
TYPES = ("forecast", "pick", "grade", "result")
KINDS = ("live", "imported")
START_FLAG = "ledger:start:v1"  # api_cache key holding the ledger's start (UTC) and the import's counts
PROB_STEP, PTS_STEP, GOALS_STEP = 0.02, 0.5, 0.15
PROB_KEYS = ("home", "draw", "away", "over25")
FINAL_GRADES = ("won", "lost", "push", "void")

SCHEMA = """
CREATE TABLE IF NOT EXISTS ledger (
    seq INTEGER PRIMARY KEY,
    entry_type TEXT NOT NULL CHECK (entry_type IN ('forecast', 'pick', 'grade', 'result')),
    kind TEXT NOT NULL CHECK (kind IN ('live', 'imported')),
    event_id TEXT NOT NULL,
    sport TEXT NOT NULL, comp TEXT, home TEXT NOT NULL, away TEXT NOT NULL,
    kickoff_utc TEXT, as_of_utc TEXT NOT NULL, recorded_utc TEXT NOT NULL, horizon_h REAL,
    model_version TEXT, param_hash TEXT, ref TEXT, supersedes INTEGER,
    payload TEXT NOT NULL, prev_hash TEXT NOT NULL, row_hash TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS ledger_event ON ledger (event_id, entry_type, seq);
CREATE INDEX IF NOT EXISTS ledger_ref ON ledger (ref, entry_type, seq);
CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger
BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ledger_no_delete BEFORE DELETE ON ledger
BEGIN SELECT RAISE(ABORT, 'the ledger is append-only'); END;
"""


# ----------------------------------------------------------------------------------------------- the chain
def _clean(x):
    """JSON-safe, deterministic values: floats rounded to 4 places, NaN/inf -> None, numpy -> python."""
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        x = x.item()
    if isinstance(x, float):
        return None if not math.isfinite(x) else round(x, 4) + 0.0
    if x is None or isinstance(x, (bool, int, str)):
        return x
    if isinstance(x, pd.Timestamp):
        return iso(x)
    return str(x)


def canon(obj) -> str:
    return json.dumps(_clean(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def entry_hash(prev_hash: str, rec: dict) -> str:
    body = json.dumps({k: rec.get(k) for k in FIELDS}, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256((prev_hash + "\n" + body).encode()).hexdigest()


def iso(t) -> str | None:
    ts = db.parse_time(t, "UTC") if not isinstance(t, pd.Timestamp) else t
    if ts is None or pd.isna(ts):
        return None
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def ensure(con) -> None:
    con.executescript(SCHEMA)


def append(entries: list[dict], con=None) -> int:
    """Append entries in order (one transaction): numbers, timestamps and chains them. Returns how many."""
    if not entries:
        return 0
    own = con is None
    con = con or db.connect()
    try:
        ensure(con)
        con.commit()
        con.execute("BEGIN IMMEDIATE")
        last = con.execute("SELECT seq, row_hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
        seq, prev = (last[0], last[1]) if last else (0, GENESIS)
        now = iso(db.now_utc())
        for e in entries:
            if e.get("entry_type") not in TYPES or e.get("kind") not in KINDS:
                raise ValueError(f"bad ledger entry type/kind: {e.get('entry_type')}/{e.get('kind')}")
            seq += 1
            rec = dict.fromkeys(FIELDS)
            rec.update({k: e.get(k) for k in FIELDS if k in e})
            rec.update(seq=seq, recorded_utc=now, payload=canon(e.get("payload") or {}))
            if rec["horizon_h"] is not None:
                rec["horizon_h"] = round(float(rec["horizon_h"]), 3) + 0.0
            if rec["supersedes"] is not None:
                rec["supersedes"] = int(rec["supersedes"])
            h = entry_hash(prev, rec)
            con.execute(f"INSERT INTO ledger ({', '.join(FIELDS)}, prev_hash, row_hash) "
                        f"VALUES ({', '.join('?' * (len(FIELDS) + 2))})", [rec[k] for k in FIELDS] + [prev, h])
            prev = h
        con.commit()
        return len(entries)
    except Exception:
        con.rollback()
        raise
    finally:
        if own:
            con.close()


def rows(con=None, entry_type: str | None = None) -> list[dict]:
    own = con is None
    con = con or db.connect()
    try:
        ensure(con)
        q = f"SELECT {', '.join(FIELDS)}, prev_hash, row_hash FROM ledger"
        cur = con.execute(q + (" WHERE entry_type=?" if entry_type else "") + " ORDER BY seq",
                          (entry_type,) if entry_type else ())
        names = [c[0] for c in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]
    finally:
        if own:
            con.close()


def verify(entries) -> tuple[bool, int, str]:
    """Recompute the chain over entries in order (database rows or an exported JSONL). (ok, n, message)."""
    prev, n = GENESIS, 0
    for i, e in enumerate(entries, start=1):
        if e.get("seq") != i:
            return False, n, f"entry {i}: sequence number {e.get('seq')} (an entry is missing or out of order)"
        if e.get("prev_hash") != prev:
            return False, n, f"entry {i}: doesn't link to entry {i - 1} (something before it was changed or removed)"
        if entry_hash(prev, e) != e.get("row_hash"):
            return False, n, f"entry {i}: its content doesn't match its hash (it was changed after it was written)"
        prev, n = e["row_hash"], i
    return True, n, f"{n} entries, chain intact; head {prev[:16]}"


def head(con=None) -> dict:
    own = con is None
    con = con or db.connect()
    try:
        ensure(con)
        r = con.execute("SELECT seq, row_hash, recorded_utc FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
        return {"seq": r[0], "row_hash": r[1], "recorded_utc": r[2]} if r else {"seq": 0, "row_hash": GENESIS}
    finally:
        if own:
            con.close()


def start_info() -> dict | None:
    return db.cache_get(START_FLAG, 1e9)


# --------------------------------------------------------------------------------------------- the entries
def event_id(sport: str, game_date: str, home: str, away: str) -> str:
    """The game's key in the records (predictions table): sport, scheduled date, home and away. ESPN's id goes in
    the payload when known; a postponed game that gets a new date becomes a new event (the old one is called off)."""
    return f"{sport}:{game_date}:{home}|{away}"


def _f(x):
    try:
        return None if x is None or pd.isna(x) else float(x)
    except (TypeError, ValueError):
        return None


def _forecast_time(row: dict) -> pd.Timestamp | None:
    if row.get("predicted_utc") not in (None, "") and not (isinstance(row.get("predicted_utc"), float)
                                                         and math.isnan(row["predicted_utc"])):
        return db.parse_time(row.get("predicted_utc"), "UTC")
    return db.parse_time(row.get("predicted_at"), db.RUN_TZ)


def _bet(d: dict | None) -> dict | None:
    if not d:
        return None
    try:
        from . import picks
        gb = picks.game_bet(d)
        if not gb:
            return None
        src, b = gb
        out = {"label": picks.bet_kind(d, src), "source": src}
        out.update({k: b.get(k) for k in ("market", "selection", "line", "odds", "book", "edge", "model_prob")
                    if k in b})
        return out
    except Exception:
        return None


def forecast_entry(row: dict, d: dict | None = None, kind: str = "live") -> dict | None:
    """A forecast entry from a stored prediction row (with its issued call) and, for live runs, the game's detail
    record (market-free stream and bet). None when the forecast time can't be read."""
    at = _forecast_time(row)
    if at is None:
        return None
    ko = db.parse_time(row.get("kickoff"), "UTC")
    sport = row["sport"]
    if sport == "soccer":
        streams = {"anchored": {"home": _f(row.get("p_home")), "draw": _f(row.get("p_draw")), "away": _f(row.get("p_away")),
                                "xg": [_f(row.get("xg_home")), _f(row.get("xg_away"))]},
                   "market": {"home": _f(row.get("m_home")), "draw": _f(row.get("m_draw")), "away": _f(row.get("m_away"))},
                   "blend": {"home": _f(row.get("b_home")), "draw": _f(row.get("b_draw")), "away": _f(row.get("b_away")),
                             "margin": _f(row.get("b_margin")), "total": _f(row.get("b_total"))}}
    else:
        streams = {"anchored": {"home": _f(row.get("p_home")), "margin": _f(row.get("model_margin")),
                                "total": _f(row.get("model_total"))},
                   "market": {"home": _f(row.get("m_home")), "margin": _f(row.get("market_margin")),
                              "total": _f(row.get("market_total"))},
                   "blend": {"home": _f(row.get("b_home")), "margin": _f(row.get("b_margin")), "total": _f(row.get("b_total"))}}
    ind = (d or {}).get("ind")
    if ind:
        streams["independent"] = dict(ind)
    payload = {"streams": streams,
               "call": {"result": row.get("call"), "text": row.get("call_text"), "prob": _f(row.get("call_prob")),
                        "score": row.get("call_score"), "score_prob": _f(row.get("score_prob")),
                        "model_call": row.get("mcall"), "issued": row.get("issued")},
               "bet": _bet(d), "kickoff_src": row.get("kickoff_src"),
               "kickoff_est": int(bool(row.get("kickoff_est"))) if row.get("kickoff_est") is not None else None,
               "provider_ids": {"espn": str(row["espn_id"]).split(".")[0]} if row.get("espn_id") not in (None, "")
               and not (isinstance(row.get("espn_id"), float) and math.isnan(row["espn_id"])) else {}}
    return {"entry_type": "forecast", "kind": kind, "event_id": event_id(sport, row["game_date"], row["home"], row["away"]),
            "sport": sport, "comp": row.get("comp"), "home": row["home"], "away": row["away"],
            "kickoff_utc": iso(ko), "as_of_utc": iso(at),
            "horizon_h": None if ko is None else (ko - at).total_seconds() / 3600,
            "model_version": row.get("model_version"), "param_hash": row.get("issued_hash"), "payload": payload}


def _bet_key(b) -> tuple | None:
    return None if not b else (b.get("label"), b.get("market"), str(b.get("selection")), _f(b.get("line")))


def changed(prev: dict | None, cur: dict) -> bool:
    """Whether a new forecast differs materially from the event's last recorded one."""
    if prev is None or prev.get("kind") != cur.get("kind"):  # every game's first live forecast is recorded
        return True
    if any(prev.get(k) != cur.get(k) for k in ("model_version", "param_hash", "kickoff_utc")):
        return True
    pp = json.loads(prev["payload"]) if isinstance(prev["payload"], str) else prev["payload"]
    cp = json.loads(canon(cur["payload"]))
    if _bet_key(pp.get("bet")) != _bet_key(cp.get("bet")):
        return True
    pc, cc = pp.get("call") or {}, cp.get("call") or {}
    if (pc.get("result"), pc.get("score")) != (cc.get("result"), cc.get("score")):
        return True
    ps, cs = pp.get("streams") or {}, cp.get("streams") or {}
    for s in set(ps) | set(cs):
        a, b = ps.get(s) or {}, cs.get(s) or {}
        for k in set(a) | set(b):
            x, y = a.get(k), b.get(k)
            xs = x if isinstance(x, list) else [x]
            ys = y if isinstance(y, list) else [y]
            if len(xs) != len(ys):
                return True
            step = PROB_STEP if k in PROB_KEYS else PTS_STEP if cur["sport"] == "nfl" else GOALS_STEP
            for u, v in zip(xs, ys):
                if (u is None) != (v is None) or (u is not None and abs(u - v) >= step - 1e-12):
                    return True
    return False


def _latest(con, entry_type: str, by: str) -> dict:
    """{event_id or ref: newest entry of that type}."""
    cur = con.execute(f"SELECT {', '.join(FIELDS)} FROM ledger WHERE seq IN (SELECT MAX(seq) FROM ledger "
                      f"WHERE entry_type=? GROUP BY {by})", (entry_type,))
    names = [c[0] for c in cur.description]
    return {r[names.index(by)]: dict(zip(names, r)) for r in cur.fetchall()}


def record_forecasts(pairs: list[tuple[dict, dict | None]], kind: str = "live", con=None) -> int:
    """Append the run's forecasts that are new or changed materially. pairs: (prediction row, game detail)."""
    own = con is None
    con = con or db.connect()
    try:
        ensure(con)
        last = _latest(con, "forecast", "event_id")
        new = []
        for row, d in pairs:
            e = forecast_entry(row, d, kind)
            if e and changed(last.get(e["event_id"]), e):
                new.append(e)
                last[e["event_id"]] = {**e, "payload": canon(e["payload"])}
        return append(new, con)
    finally:
        if own:
            con.close()


def _pred_index(con) -> dict:
    cur = con.execute("SELECT sport, game_date, home, away, comp, kickoff, p_home, p_draw, p_away, m_home, m_draw, "
                      "m_away, model_margin, market_margin, state, home_score, away_score, espn_id, quarantine "
                      "FROM predictions")
    names = [c[0] for c in cur.description]
    return {(r[0], r[1], r[2], r[3]): dict(zip(names, r)) for r in cur.fetchall()}


def _label(source: str, pr: dict | None) -> str:
    """A pick's label as the Results page shows it: rec, lean, neg (least-bad) or away (stay away)."""
    if source == "auto":
        return "rec"
    base = {"lean": "lean", "leastbad": "neg"}.get(source, source)
    if not pr:
        return base
    try:
        from . import picks
        d = ({"sport": "soccer", "p_model": [pr["p_home"], pr["p_draw"], pr["p_away"]],
              "sharp_1x2": [pr["m_home"], pr["m_draw"], pr["m_away"]]} if pr["sport"] == "soccer"
             else {"sport": "nfl", "mu_model": pr["model_margin"], "mu_market": pr["market_margin"]})
        return "away" if picks.trap(d) else base
    except Exception:
        return base


def sync_outcomes(kind: str = "live", con=None) -> dict:
    """Append what the picks and predictions tables show that the ledger doesn't have yet: new picks (and lean
    changes), grades (and corrections, withdrawals, removals), final results (and corrections)."""
    own = con is None
    con = con or db.connect()
    out = {"pick": 0, "grade": 0, "result": 0}
    try:
        ensure(con)
        preds = _pred_index(con)
        cur = con.execute("SELECT id, created_at, sport, comp, game_date, home, away, market, selection, line, odds, "
                          "book, model_prob, edge, stake, source, status, score, pnl, settled_at, close_odds, clv, "
                          "origin, quarantine FROM picks WHERE quarantine IS NULL AND COALESCE(origin, '') <> 'manual' "
                          "AND source IN ('auto', 'lean', 'leastbad') ORDER BY id")
        names = [c[0] for c in cur.description]
        pk = [dict(zip(names, r)) for r in cur.fetchall()]
        last_pick, last_grade = _latest(con, "pick", "ref"), _latest(con, "grade", "ref")
        new: list[dict] = []
        seen = set()
        for p in pk:
            ev = event_id(p["sport"], p["game_date"], p["home"], p["away"])
            ref = f"pick:{p['id']}" if p["source"] == "auto" else f"lean:{ev}"
            seen.add(ref)
            pr = preds.get((p["sport"], p["game_date"], p["home"], p["away"]))
            base = {"event_id": ev, "sport": p["sport"], "comp": p["comp"], "home": p["home"], "away": p["away"],
                    "kickoff_utc": iso((pr or {}).get("kickoff")), "kind": kind, "ref": ref}
            bet = {"market": p["market"], "selection": p["selection"], "line": _f(p["line"]), "source": p["source"],
                   "label": _label(p["source"], pr)}
            lp, lg = last_pick.get(ref), last_grade.get(ref)
            lpp = json.loads(lp["payload"]) if lp else {}
            lgp = json.loads(lg["payload"]) if lg else None
            closed = (lp is not None and lg is not None and lg["seq"] > lp["seq"]
                      and lgp.get("status") in ("withdrawn", "removed"))
            sel = (bet["market"], str(bet["selection"]), bet["line"], bet["label"])
            new_pick = lp is None or closed or \
                (lpp.get("market"), str(lpp.get("selection")), lpp.get("line"), lpp.get("label")) != sel
            if new_pick:
                at = db.parse_time(p["created_at"], db.RUN_TZ)
                ko = db.parse_time((pr or {}).get("kickoff"), "UTC")
                new.append({**base, "entry_type": "pick", "as_of_utc": iso(at) or iso(db.now_utc()),
                            "horizon_h": None if (ko is None or at is None) else (ko - at).total_seconds() / 3600,
                            "supersedes": lp["seq"] if lp else None,
                            "payload": {**bet, "odds": _f(p["odds"]), "book": p["book"],
                                        "model_prob": _f(p["model_prob"]), "edge": _f(p["edge"]),
                                        "stake": _f(p["stake"]), "pick_id": p["id"]}})
            if p["status"] in FINAL_GRADES:
                g = json.loads(canon({"status": p["status"], "pnl": _f(p["pnl"]), "stake": _f(p["stake"]),
                                      "odds": _f(p["odds"]), "score": p["score"], "close_odds": _f(p["close_odds"]),
                                      "clv": _f(p["clv"]), "pick_id": p["id"]}))
                graded_current = not new_pick and lg is not None and lg["seq"] > lp["seq"]
                if not graded_current or lgp != g:
                    at = db.parse_time(p["settled_at"], db.RUN_TZ) if p["settled_at"] else None
                    new.append({**base, "entry_type": "grade", "as_of_utc": iso(at) or iso(db.now_utc()),
                                "supersedes": lg["seq"] if lg else None, "payload": g})
        # picks the tables no longer hold: a lean dropped before kick-off, a bet removed
        for ref, lp in last_pick.items():
            if ref in seen:
                continue
            lg = last_grade.get(ref)
            if lg is not None and lg["seq"] > lp["seq"]:
                continue  # already graded or closed after its last pick entry
            st = "withdrawn" if ref.startswith("lean:") else "removed"
            new.append({k: lp[k] for k in ("event_id", "sport", "comp", "home", "away", "kickoff_utc")} |
                       {"entry_type": "grade", "kind": kind, "ref": ref, "as_of_utc": iso(db.now_utc()),
                        "supersedes": lg["seq"] if lg else None, "payload": {"status": st}})
        # game results
        last_res = _latest(con, "result", "event_id")
        for key, pr in preds.items():
            if pr.get("quarantine"):
                continue
            if pr["state"] == "post" and pr["home_score"] is not None and pr["away_score"] is not None:
                r = {"status": "final", "home_score": int(pr["home_score"]), "away_score": int(pr["away_score"])}
            elif pr["state"] == "off":
                r = {"status": "called_off"}
            else:
                continue
            if pr.get("espn_id"):
                r["espn_id"] = str(pr["espn_id"]).split(".")[0]
            ev = event_id(*key)
            lr = last_res.get(ev)
            if lr is not None and json.loads(lr["payload"]) == json.loads(canon(r)):
                continue
            new.append({"entry_type": "result", "kind": kind, "event_id": ev, "sport": key[0], "comp": pr["comp"],
                        "home": key[2], "away": key[3], "kickoff_utc": iso(pr["kickoff"]), "as_of_utc": iso(db.now_utc()),
                        "supersedes": lr["seq"] if lr else None, "payload": r})
        for e in new:
            out[e["entry_type"]] = out.get(e["entry_type"], 0) + 1
        append(new, con)
        return out
    finally:
        if own:
            con.close()


def import_history() -> dict | None:
    """Once: copy the stored pre-game forecasts, picks, grades and results in as 'imported' entries, and record the
    ledger's start. Returns the counts, or None when already done."""
    if start_info():
        return None
    p = db.pre_game(db.predictions())
    pairs = []
    if len(p):
        p = p.assign(_at=[_forecast_time(r) for r in p.to_dict("records")]).sort_values("_at")
        pairs = [(r, None) for r in p.drop(columns="_at").to_dict("records")]
    with db.connect() as con:
        n_f = record_forecasts(pairs, "imported", con)
        n_o = sync_outcomes("imported", con)
    info = {"start_utc": iso(db.now_utc()), "imported": {"forecast": n_f, **n_o}}
    db.cache_put(START_FLAG, info)
    return info


def run_hook(pairs: list[tuple[dict, dict | None]]) -> str | None:
    """Called by each model run after its forecasts are saved: start the ledger once, append the run's forecasts
    and the latest picks, grades and results. A failure is reported, never fatal."""
    try:
        imp = import_history()
        n = record_forecasts(pairs)
        o = sync_outcomes()
        msg = (f"Ledger: {n} forecast(s), {o['pick']} pick(s), {o['grade']} grade(s), {o['result']} result(s) added; "
               f"head {head()['row_hash'][:12]}")
        if imp:
            msg = (f"Ledger started {imp['start_utc']}: imported {imp['imported']['forecast']} earlier forecast(s), "
                   f"{imp['imported']['pick']} pick(s), {imp['imported']['grade']} grade(s), "
                   f"{imp['imported']['result']} result(s). " + msg)
        return msg
    except Exception as e:
        return f"Ledger update failed ({type(e).__name__}: {e}); the run's other records are unaffected"


def scores_hook() -> str | None:
    """Called by the scores-only runs: grades and results only."""
    try:
        if not start_info():
            return None
        o = sync_outcomes()
        return f"Ledger: {o['grade']} grade(s), {o['result']} result(s) added" if o["grade"] or o["result"] else None
    except Exception as e:
        return f"Ledger update failed ({type(e).__name__}: {e})"


# ----------------------------------------------------------------------------------------------- exports
def export(out_dir: Path, con=None) -> dict:
    """ledger.jsonl (every entry with its hashes, for verification), ledger.csv (flat, for reading) and
    ledger_head.json (the chain head and counts)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rs = rows(con)
    tmp = out_dir / "ledger.jsonl.tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for r in rs:
            f.write(json.dumps(r, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n")
    tmp.replace(out_dir / "ledger.jsonl")
    flat = []
    for r in rs:
        p = json.loads(r["payload"])
        s = p.get("streams") or {}
        flat.append({k: r[k] for k in FIELDS if k != "payload"} | {
            "status": p.get("status"), "label": (p.get("bet") or {}).get("label") or p.get("label"),
            "market": p.get("market") or (p.get("bet") or {}).get("market"),
            "selection": p.get("selection") or (p.get("bet") or {}).get("selection"),
            "odds": p.get("odds") or (p.get("bet") or {}).get("odds"),
            "home_score": p.get("home_score"), "away_score": p.get("away_score"),
            **{f"{st}_{k}": (s.get(st) or {}).get(k) for st in ("anchored", "market", "blend", "independent")
               for k in ("home", "draw", "away")},
            "row_hash": r["row_hash"]})
    pd.DataFrame(flat).to_csv(out_dir / "ledger.csv.tmp", index=False)
    (out_dir / "ledger.csv.tmp").replace(out_dir / "ledger.csv")
    ok, n, msg = verify(rs)
    counts = {}
    for r in rs:
        counts.setdefault(r["entry_type"], {}).setdefault(r["kind"], 0)
        counts[r["entry_type"]][r["kind"]] += 1
    hd = {"seq": rs[-1]["seq"] if rs else 0, "row_hash": rs[-1]["row_hash"] if rs else GENESIS,
          "recorded_utc": rs[-1]["recorded_utc"] if rs else None, "chain_ok": ok, "check": msg,
          "start": start_info(), "counts": counts,
          "first_live_utc": next((r["recorded_utc"] for r in rs if r["kind"] == "live"), None)}
    (out_dir / "ledger_head.json").write_text(json.dumps(hd, indent=1), encoding="utf-8")
    return hd


def horizons(rs: list[dict] | None = None, hours=(24, 6, 1, 0)) -> pd.DataFrame:
    """Live forecasts only, scored at fixed horizons: for each finished game and horizon H, the newest forecast
    recorded at least H hours before kick-off (0 = the last one before kick-off). Brier and log-loss of each stream
    on the games where every compared stream is present. Imported forecasts are left out (only their last version
    survives, so they don't have horizons)."""
    import numpy as np
    rs = rs if rs is not None else rows()
    res = {r["event_id"]: json.loads(r["payload"]) for r in rs if r["entry_type"] == "result"}
    fc = [r for r in rs if r["entry_type"] == "forecast" and r["kind"] == "live" and r["kickoff_utc"]]
    out = []
    for H in hours:
        best: dict = {}
        for r in fc:
            if r["horizon_h"] is None or r["horizon_h"] < H or r["horizon_h"] <= 0:
                continue
            if r["event_id"] not in best or r["seq"] > best[r["event_id"]]["seq"]:
                best[r["event_id"]] = r
        for ev, r in best.items():
            rr = res.get(ev)
            if not rr or rr.get("status") != "final":
                continue
            hs, as_ = rr["home_score"], rr["away_score"]
            s = json.loads(r["payload"]).get("streams") or {}
            for st, v in s.items():
                if r["sport"] == "soccer" and all(v.get(k) is not None for k in ("home", "draw", "away")):
                    P = np.array([v["home"], v["draw"], v["away"]], float)
                    y = 0 if hs > as_ else 1 if hs == as_ else 2
                elif r["sport"] == "nfl" and v.get("home") is not None and hs != as_:
                    P = np.array([v["home"], 1 - v["home"]], float)
                    y = 0 if hs > as_ else 1
                else:
                    continue
                Y = np.zeros_like(P)
                Y[y] = 1
                out.append({"horizon_h": H, "sport": r["sport"], "event_id": ev, "stream": st,
                            "logloss": float(-np.log(max(P[y], 1e-12))), "brier": float(((P - Y) ** 2).sum())})
    return pd.DataFrame(out)


def main(argv: list[str]) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m betmodel ledger")
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("verify", help="recompute the hash chain (the database, or --file an exported ledger.jsonl)"
                  ).add_argument("--file")
    sp.add_parser("status", help="counts by type and kind, start date, chain head")
    sp.add_parser("export", help="write ledger.jsonl / ledger.csv / ledger_head.json").add_argument("--out", default="audit/ledger")
    sp.add_parser("horizons", help="live forecasts scored at 24h / 6h / 1h / last pre-game")
    a = ap.parse_args(argv)
    if a.cmd == "verify":
        if a.file:
            with open(a.file, encoding="utf-8") as f:
                ents = [json.loads(line) for line in f if line.strip()]
        else:
            ents = rows()
        ok, n, msg = verify(ents)
        print(("OK: " if ok else "BROKEN: ") + msg)
        sys.exit(0 if ok else 1)
    if a.cmd == "status":
        rs = rows()
        ok, n, msg = verify(rs)
        print(f"start: {start_info()}\nchain: {msg if ok else 'BROKEN: ' + msg}")
        print(pd.DataFrame(rs).groupby(["entry_type", "kind"]).size().to_string() if rs else "empty")
    elif a.cmd == "export":
        hd = export(Path(a.out))
        print(f"Wrote {a.out}: {hd['seq']} entries, head {hd['row_hash'][:16]}, {hd['check']}")
    elif a.cmd == "horizons":
        h = horizons()
        if h.empty:
            print("No finished games with live forecasts yet: horizons start filling in as games after the ledger's "
                  "start finish.")
            return
        t = h.groupby(["sport", "horizon_h", "stream"]).agg(n=("logloss", "size"), logloss=("logloss", "mean"),
                                                          brier=("brier", "mean"))
        print(t.to_string(float_format=lambda x: f"{x:.4f}"))
