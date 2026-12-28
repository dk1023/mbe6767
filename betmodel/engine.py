"""One full model run: load data, fit both models, pull live availability (ESPN / FotMob / FPL),
grade old picks, price every game, log new picks. Shared by the Shiny app and the `daily` command."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from . import data_soccer as ds, db, espn, nfl, nfl_injuries, odds_api, picks, slate, soccer_injuries as si
from .soccer import SoccerModel, SoccerParams


@dataclass
class RunResult:
    ran_at: pd.Timestamp
    nfl_rows: pd.DataFrame
    nfl_week: tuple | None
    soccer_rows: pd.DataFrame
    recommended: list            # all bets clearing the minimum edge right now
    new_ids: set                 # keys of picks logged this run
    settled: list
    games: list = field(default_factory=list)   # per-game detail records for the game pages
    notes: list = field(default_factory=list)
    credits_left: str | None = None
    scores_at: pd.Timestamp | None = None    # last free ESPN score update


def _key(p):
    return (p["sport"], p["game_date"], p["home"], p["away"], p["market"], str(p["selection"]))


def game_id(d: dict) -> str:
    return f"{d['sport']}|{d['home']}|{d['away']}"


# The market-free stream: the shipped model refit with no past prices in its target (soccer's ratings otherwise
# come from past closing prices; NFL's mix in closing lines). Stored next to every forecast in the ledger so the
# shipped, market-free, market and blended forecasts can be compared on the same games. It doesn't change any bet.
INDEPENDENT = {"soccer": {"market_weight": 0.0}, "nfl": {"w_market": 0.0}}


def _independent(fit, label: str, notes: list):
    """Fit the market-free model; a failure only costs that stream (noted), never the run."""
    import time
    t = time.time()
    try:
        m = fit()
        print(f"  market-free {label} model fitted in {time.time() - t:.1f}s")
        return m
    except Exception as e:
        notes.append(f"Market-free {label} model unavailable this run ({type(e).__name__}: {e})")
        return None


def run(progress=lambda frac, msg: None, cfg: dict | None = None, log_picks: bool = True,
        publish: bool = True) -> RunResult:
    cfg = cfg or slate.user_config()
    tuned = slate.tuned()
    notes = []
    try:  # one-time corrections of stored records (each runs once, lists what it changed, deletes nothing)
        from . import repairs
        if rn := repairs.note(repairs.stage1b()):
            notes.append(rn)
        # before this run's fit: older forecasts' calls are worked out under the shape they were shown with
        if nb := repairs.issued_backfill():
            notes.append(f"Stored the calls of {nb} earlier forecast(s), worked out once from their saved numbers "
                         "(marked 'recomputed': calls weren't stored with forecasts before Dec 2026)")
    except Exception as e:
        notes.append(f"Record corrections failed on this run ({type(e).__name__}: {e}); they'll be tried again")
    try:  # the forecast ledger starts once, before this run logs anything, so this run's entries count as live
        from . import ledger
        if imp := ledger.import_history():
            notes.append(f"Forecast ledger started {imp['start_utc']}: copied in {imp['imported']['forecast']} earlier "
                         f"forecast(s), {imp['imported']['pick']} pick(s), {imp['imported']['grade']} grade(s) and "
                         f"{imp['imported']['result']} result(s), marked 'imported'")
    except Exception as e:
        notes.append(f"Forecast ledger couldn't start ({type(e).__name__}: {e}); it'll be tried again")
    fit_as_of = pd.Timestamp(db.now())  # the fits see only what's known now (not the last scheduled game's date)
    if cfg.get("odds_source", "free") != "odds_api":  # Kalshi's and Polymarket's price lists, in the background
        import threading
        from . import freeodds, polymarket
        comps = ["NFL"] + list(cfg["soccer_comps"])
        threading.Thread(target=freeodds.warm, args=(comps,), daemon=True).start()
        threading.Thread(target=polymarket.warm, args=(comps,), daemon=True).start()
    progress(0.04, "Loading NFL schedule, lines, QBs and injury reports")
    g = nfl.load_games()
    nm = nfl.NFLModel(nfl.NFLParams(**tuned.get("nfl", {}).get("params", {}))).fit(g, as_of=fit_as_of)
    nm_ind = _independent(lambda: nfl.NFLModel(nfl.NFLParams(**{**tuned.get("nfl", {}).get("params", {}),
                                                                 **INDEPENDENT["nfl"]})).fit(g, as_of=fit_as_of),
                          "NFL", notes)
    try:  # the 100,000-game simulations match the model's own margin shape
        from . import simulate
        simulate.save_margin_shape(nm)
    except Exception as e:
        print(f"  ! could not save the NFL margin shape: {e}")

    progress(0.20, "Live scores and NFL injury statuses from ESPN")
    espn_games = espn.all_games(["NFL"] + list(cfg["soccer_comps"]))
    if hn := espn.health_note():  # a dead feed would otherwise just look like "no games"
        notes.append(hn)
    up = g[g["result"].isna()]
    raw_inj = None  # ESPN's injury report as listed (player props skip anyone on it)
    if not up.empty:
        season = int(up["season"].min())
        week = int(up[up["season"] == season]["week"].min())
        # injury reports from games still to be played (a finished game's report is last week's news)
        ids = [e["espn_id"] for e in espn_games if e["comp"] == "NFL" and e.get("state") == "pre"]
        try:
            live = espn.nfl_injuries(ids)
            raw_inj = live
            g = nfl_injuries.apply_live(g, live, season, week)
            notes.append(f"ESPN: live injury statuses for {len(live)} NFL teams")
        except Exception as e:
            notes.append(f"ESPN NFL injuries unavailable: {e}")

    progress(0.32, "Loading soccer results from 23 leagues + UEFA")
    df = ds.load_all(verbose=False)
    progress(0.45, "Fitting soccer ratings")
    sm = SoccerModel(SoccerParams(**tuned.get("soccer", {}).get("params", {}))).fit(df, as_of=fit_as_of)
    sm_ind = _independent(lambda: SoccerModel(SoccerParams(**{**tuned.get("soccer", {}).get("params", {}),
                                                              **INDEPENDENT["soccer"]})).fit(df, as_of=fit_as_of),
                          "soccer", notes)
    ctm = {c: ds.comp_teams(df, c, sm.teams) for c in cfg["soccer_comps"]}  # each competition's own clubs
    details: list = []
    progress(0.63, "Pricing the NFL week: DraftKings, Kalshi and Polymarket vs the sharp price")
    try:
        nrows, ncands, sw = slate.nfl_slate(nm, g, None, cfg, details, m_ind=nm_ind)
        _stamp(details)
    except Exception as e:  # keep the last run's NFL week rather than stopping the whole run
        import traceback
        traceback.print_exc()
        details[:] = [d for d in details if d.get("sport") != "nfl"]
        prev = load_last()
        details += [d for d in (prev.games if prev else []) if d.get("sport") == "nfl"]
        nrows, ncands, sw = pd.DataFrame(), [], (prev.nfl_week if prev else None)
        notes.append(f"NFL pricing failed on this run ({type(e).__name__}: {e}); showing the NFL games from the last run")
    progress(0.68, "Player props: DraftKings vs Kalshi")
    pcands = []
    try:  # props are an extra: a problem here never costs the run its game bets
        from . import props
        note = props.recalibrate()  # Kalshi's over bias, refitted weekly from newly settled games
        if note:
            notes.append(note)
        pcands, pnotes = props.nfl_props(details, cfg, raw_inj if raw_inj is not None else nfl_injuries.RAW,
                                         espn_games)
        notes += pnotes
    except Exception as e:
        import traceback
        traceback.print_exc()
        notes.append(f"Player props failed on this run ({type(e).__name__}: {e})")
    progress(0.72, "Injuries and lineups: FotMob + Fantasy Premier League")
    av = si.load(df, sm.teams, cfg["soccer_comps"], cfg["soccer_days"])
    progress(0.80, "Player ratings: adding new matches from FotMob, valuing lineups")
    lu_state = None
    try:
        from . import lineup
        lu_state = lineup.current(update=True)
    except Exception as e:
        print(f"  ! lineup model unavailable ({e}); using the injury list instead")
    progress(0.86, "Pricing soccer matches")
    n0 = len(details)
    try:
        srows, scands = slate.soccer_slate(sm, df, cfg["soccer_comps"], cfg["soccer_days"], av, cfg, details, lu_state,
                                           m_ind=sm_ind)
        _stamp(details[n0:])
        from . import freeodds
        if un := freeodds.unmatched_note():
            notes.append(un)
        nh = [d for d in details[n0:] if d.get("halves")]
        if nh:
            notes.append(f"Half markets: Kalshi prices the halves of {len(nh)} match(es); "
                         f"{sum(1 for d in nh if d['halves'].get('pick'))} half bet(s) recommended")
    except Exception as e:  # one bad price must not stop the whole run: keep the last run's soccer games instead
        import traceback
        traceback.print_exc()
        del details[n0:]
        srows, scands = pd.DataFrame(), []
        prev = load_last()
        kept = [d for d in (prev.games if prev else []) if d.get("sport") == "soccer"
                and (_ko_utc(d) is None or _ko_utc(d) > pd.Timestamp.now(tz="UTC").tz_localize(None)
                     - pd.Timedelta(hours=CARRY_H))]
        details += kept
        notes.append(f"Soccer pricing failed on this run ({type(e).__name__}: {e}); showing the {len(kept)} soccer "
                     "games from the last run")
    spcands = []
    progress(0.87, "Soccer player props: ESPN player history, DraftKings vs Kalshi")
    try:  # the players' match history (ESPN) behind the soccer prop model, and its price log's results
        from . import soccer_stats
        hn = soccer_stats.update()
        if hn:
            notes.append(hn)
        n_sg = soccer_stats.grade_log()
        if n_sg:
            notes.append(f"Soccer prop log: {n_sg:,} DraftKings prices graded against what happened")
    except Exception as e:
        import traceback
        traceback.print_exc()
        notes.append(f"Soccer player history failed on this run ({type(e).__name__}: {e})")
    try:  # soccer player props: like the NFL props, an extra that never costs the run its other bets
        from . import props_soccer
        _attach_espn(details[n0:], espn_games, sm.teams, ctm)  # ESPN's match ids, for its lineups
        spcands, spnotes = props_soccer.soccer_props(details[n0:], cfg, lambda nm: ds.resolve_team(nm, sm.teams))
        notes += spnotes
    except Exception as e:
        import traceback
        traceback.print_exc()
        notes.append(f"Soccer props failed on this run ({type(e).__name__}: {e})")
    n_carry = _carry_started(details, load_last())
    if n_carry:
        notes.append(f"Kept the pre-kickoff prediction and bet for {n_carry} game(s) under way or finished")
    try:  # the prop sheets' player seasons: games carried over without them, and never a game's own week
        _player_seasons(details, sw)
    except Exception as e:
        print(f"  ! player seasons for the prop sheets: {e}")
    _attach_espn(details, espn_games, sm.teams, ctm)
    notes += _reconcile_kickoffs(details)  # ESPN's kickoff times: no bet or forecast rests on a guessed one
    progress(0.90, "Grading finished picks")
    settled = picks.settle(df, g, espn_games, _espn_index(details))
    try:  # price log: grade earlier runs' prices against the closing line (free data only)
        from . import pricelog
        n_graded = pricelog.grade(nm, g, df)
        if n_graded:
            notes.append(f"Price log: graded {n_graded:,} logged prices against the closing line")
        n_re = pricelog.reopen_blank_closes()  # once: blank grades left by failed requests get another try
        if n_re:
            notes.append(f"Closing prices: {n_re:,} grades left blank by failed requests are being graded again")
        n_k = pricelog.grade_kalshi()
        if n_k:
            notes.append(f"Graded {n_k:,} prices and bets against the exchanges' closing prices (Kalshi, Polymarket)")
        from . import props
        n_p = props.grade_kalshi()
        if n_p:
            notes.append(f"Graded {n_p:,} player-prop prices and bets against the exchanges' closing prices")
    except Exception as e:
        notes.append(f"Price log grading failed: {e}")

    recommended = sorted(ncands + scands + pcands + spcands, key=lambda c: c["game_date"])
    new = picks.log(recommended, details) if log_picks else []  # only on games shown not to have started
    if log_picks:
        try:
            n_lean = picks.log_leans(details, cfg)
            notes.append(f"Tracking the model's best bet on {n_lean} other game(s) as leans (0.5u, kept separate)")
        except Exception as e:
            notes.append(f"Lean tracking failed: {e}")
    res = RunResult(pd.Timestamp.now(), nrows, sw, srows, recommended, {_key(p) for p in new}, settled,
                    sorted(details, key=lambda d: (pd.Timestamp(d["kickoff"]) if d.get("kickoff") is not None
                                                   and pd.notna(d.get("kickoff")) else d["date"])),
                    notes + av.notes,
                    odds_api.remaining_credits() if cfg.get("odds_source", "free") == "odds_api" else None)
    ran_utc = db.now_utc()  # when these forecasts are saved: a forecast counts only if that's before kickoff
    saved: dict = {}
    issued = []  # (row, detail) of forecasts saved before kickoff this run: they go in the ledger
    for d in res.games:
        try:
            row = _prediction_row(d, res.ran_at, ran_utc)
            st = db.save_prediction(row)
            saved[st] = saved.get(st, 0) + 1
            if st in ("new", "updated"):
                issued.append((row, d))
        except Exception as e:
            print(f"  ! could not save prediction {d['home']} v {d['away']}: {e}")
    if saved.get("refused"):
        res.notes.append(f"{saved['refused']} game(s) got no saved forecast: first seen after kickoff, or kickoff "
                         "time not known yet")
    try:
        if ns := refresh_stuck():
            res.notes.append(f"ESPN: recorded how {ns} earlier game(s) ended after they had left the slate")
    except Exception as e:
        print(f"  ! games stuck short of a final: {e}")
    from . import ledger
    if ln := ledger.run_hook(issued):
        res.notes.append(ln)
    _save_last(res)
    if publish:
        progress(0.96, "Saving / publishing the snapshot page")
        try:
            from . import snapshot  # imports the app's page builders
            res.notes.append(snapshot.save_and_publish(res))
        except Exception as e:
            res.notes.append(f"Snapshot failed: {e}")
    progress(1.0, "Done")
    return res


LAST_RUN = Path(__file__).resolve().parent.parent / "data" / "last_run.pkl"
CARRY_H = 36  # hours after kickoff a soccer game stays on the pages once the new slate no longer prices it


def _ko_utc(d: dict):
    e = d.get("espn") or {}
    t = e.get("date_utc") if e.get("date_utc") is not None else d.get("kickoff")
    if t is None or (not isinstance(t, str) and pd.isna(t)):
        return None
    t = pd.Timestamp(t)
    return t.tz_convert("UTC").tz_localize(None) if t.tzinfo is not None else t


def _utc_now() -> pd.Timestamp:
    return pd.Timestamp.now(tz="UTC").tz_localize(None)


def priced_before_kickoff(d: dict) -> bool:
    """True when a game's numbers (prediction, prices, bet) were worked out before it kicked off: `pregame`, set
    when the record was priced. Records from before Nov 30 2026 have neither it nor `priced_at`; for those,
    `started` says whether the run came after kickoff."""
    if "pregame" in d:
        return bool(d["pregame"])
    pa = d.get("priced_at")
    if pa is None:
        return not d.get("started")
    ko = _ko_utc(d)
    return ko is None or pd.Timestamp(pa) < ko


def bettable(res: "RunResult") -> list:
    """The run's recommended bets that can still be placed (their game hasn't kicked off). A started game's
    recommendation stays on its game card with its live / final result."""
    games = {game_id(d): d for d in res.games}
    return [p for p in res.recommended
            if not ((d := games.get(f"{p['sport']}|{p['home']}|{p['away']}")) is not None and picks._started(d))]


def open_earlier(res: "RunResult") -> list:
    """Recommended bets logged on EARLIER runs that are still open and whose game hasn't kicked off. They're not in
    this run's list when this run couldn't see their price (DraftKings' props need your PC on) or the price moved;
    each is still worth taking at its logged price or better. Props today's rules no longer recommend (props.paused:
    overs while they're paused, longshots) are left out; the Pick tracker still grades them."""
    from . import props as PR
    try:
        d = db.picks("open")
    except Exception:
        return []
    if d is None or len(d) == 0:
        return []
    d = d[d["source"] == "auto"]
    now_keys = {_key(p) for p in res.recommended}
    games = {game_id(x): x for x in res.games}
    today = pd.Timestamp.today().normalize()
    cfg = slate.user_config()
    out = []
    for p in d.to_dict("records"):
        if _key(p) in now_keys or pd.Timestamp(p["game_date"]) < today - pd.Timedelta(days=1) or PR.paused(p, cfg):
            continue
        g = games.get(f"{p['sport']}|{p['home']}|{p['away']}")
        if g is not None and picks._started(g):
            continue
        out.append(p)
    return sorted(out, key=lambda p: (str(p["game_date"]), str(p["home"])))


def tracked_at(res: "RunResult") -> dict:
    """{bet key: the open RECOMMENDED pick logged for it on an earlier run}, for this run's recommended bets that
    weren't logged now. The card shows today's line and price; the record grades the one logged first."""
    try:
        d = db.picks("open")
    except Exception:
        return {}
    if d is None or len(d) == 0:
        return {}
    want = {_key(p) for p in res.recommended} - set(res.new_ids or ())
    return {k: p for p in d[d["source"] == "auto"].to_dict("records") if (k := _key(p)) in want}


def _stamp(details: list) -> None:
    """Mark records priced just now, and whether that was before their kickoff."""
    now = _utc_now()
    for d in details:
        d.setdefault("priced_at", now)
        d.setdefault("pregame", priced_before_kickoff(d))


def _gkey(d: dict) -> tuple:
    return d["sport"], d["home"], d["away"], pd.Timestamp(d["date"]).strftime("%Y-%m-%d")


def _carry_started(details: list, prev, hours: float = CARRY_H) -> int:
    """From kickoff on, a game keeps the prediction, prices and bet it had BEFORE kickoff. A run during or after
    the game would otherwise re-price it with in-game prices (and, once it's final, with a model that has seen
    the result), so its bet would vanish and its prediction change. For every game that has kicked off, the
    previous run's pre-kickoff record replaces the new one (NFL games stay in their week's slate; soccer games
    drop out of the new slate at kickoff and are kept until `hours` after it). A game first seen after kickoff
    has no honest pre-game record and stays as priced ('the game had started when the model ran')."""
    if prev is None:
        return 0
    now = _utc_now()
    old = {}
    for d in prev.games:
        if priced_before_kickoff(d):
            d.setdefault("pregame", True)  # (records from before this rule are judged by `started`, once)
            old[_gkey(d)] = d
    n = 0
    for i, d in enumerate(details):  # kicked off and re-priced this run: swap in the pre-kickoff record
        ko = _ko_utc(d)
        k = _gkey(d)
        if ko is None or ko > now or priced_before_kickoff(d) or k not in old:
            continue
        keep = old.pop(k)
        if d.get("final"):
            keep["final"] = d["final"]  # the result itself is news worth keeping
        details[i] = keep
        n += 1
    have = {_gkey(d) for d in details}
    for k, d in old.items():  # soccer games that left the slate at kickoff
        ko = _ko_utc(d)
        if d.get("sport") == "soccer" and k not in have and ko is not None and now - pd.Timedelta(hours=hours) <= ko <= now:
            details.append(d)
            n += 1
    return n


def _player_seasons(details: list, sw) -> int:
    """The prop sheets' player seasons (d['phist']). Games that have none get one: a game carried over from kickoff
    keeps its pre-kickoff record, and records priced before the seasons were saved have none. Then every game's
    seasons stop before the game itself, so a game that has been played (and posted) never shows in its own
    players' seasons: NFL games by the week sw = (season, week), soccer matches by the match day. Returns how many
    players were filled in."""
    n = 0
    if sw:
        miss = {(d["home"], d["away"]): d for d in details if d.get("sport") == "nfl" and not d.get("phist")
                and (d.get("sim_lines") or d.get("props") or d.get("prop_checks"))}
        if miss:
            from . import props
            n += props.attach_history(miss, props.projector()[0])
        season, wk = int(sw[0]), int(sw[1])
        for d in details:
            if d.get("sport") == "nfl":
                for h in (d.get("phist") or {}).values():
                    if h.get("season") == season and h.get("rows"):
                        h["rows"] = [r for r in h["rows"] if int(r[0]) < wk]
    soc = [d for d in details if d.get("sport") == "soccer" and d.get("sprops") and not d.get("phist")]
    if soc:
        try:
            from . import props_soccer as PSO, soccer_stats as SS
            m = SS.Model()
            for d in soc:
                ph = PSO.player_seasons(d["sprops"], m, _ko_utc(d) or pd.Timestamp(d["date"]))
                if ph:
                    d["phist"] = ph
                    n += len(ph)
        except Exception as e:
            print(f"  ! soccer player seasons: {e}")
    for d in details:
        if d.get("sport") == "soccer" and d.get("phist"):
            day = str(_ko_utc(d) or pd.Timestamp(d["date"]))[:10]
            for h in d["phist"].values():
                if h.get("rows"):
                    h["rows"] = [r for r in h["rows"] if str(r[0]) < day]
    return n


def _save_last(res: RunResult) -> None:
    from . import safepickle
    safepickle.dump(res, LAST_RUN)


def load_last() -> RunResult | None:
    """The most recent saved run (full model run, possibly with newer scores), or None. Loaded with the locked-down
    loader: the file can come from a download, and a tampered one is refused instead of run."""
    from . import safepickle
    try:
        return safepickle.load(LAST_RUN)
    except safepickle.Blocked as e:
        print(f"  ! the saved run wasn't loaded: {e}")
        return None
    except Exception:
        return None


def _espn_index(details) -> dict:
    return {(d["sport"], d["home"], d["away"]): d["espn"] for d in details if d.get("espn")}


def _prediction_row(d: dict, ran_at, ran_utc=None, issue: bool = True) -> dict:
    """The game's forecast row. predicted_at is the run's clock time (New York), predicted_utc the moment it was
    saved (UTC): a forecast counts only if that's before a known kickoff. The score goes in only once ESPN shows the
    game under way or over ('pre' and 'off' games show 0-0 or nothing, which isn't a score). With issue, the call
    itself (results.issue) goes in too; a forecast already frozen at kickoff keeps the one it had."""
    e = d.get("espn") or {}
    ko = db._utc(d.get("kickoff"))
    row = {"sport": d["sport"], "comp": d["comp"], "game_date": pd.Timestamp(d["date"]).strftime("%Y-%m-%d"),
           "home": d["home"], "away": d["away"],
           "kickoff": None if ko is None else str(ko), "kickoff_src": d.get("kickoff_src"),
           "kickoff_est": int(bool(d.get("kickoff_est")) or ko is None),
           "predicted_at": str(ran_at),
           "predicted_utc": None if ran_utc is None else pd.Timestamp(ran_utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
           "state": e.get("state"), "espn_id": e.get("espn_id")}
    if e.get("state") in ("in", "post"):
        try:
            row["home_score"], row["away_score"] = int(e.get("home_score")), int(e.get("away_score"))
        except (TypeError, ValueError):
            pass
    if d["sport"] == "nfl":
        row.update(model_margin=d["mu_model"], market_margin=d.get("mu_market"), model_total=d["tau_model"],
                   market_total=d.get("tau_market"), p_home=d["win_model"], m_home=d.get("win_market"),
                   total_adj=d.get("tau_adj"))
    else:
        pm, ps = d["p_model"], d.get("sharp_1x2") or [None] * 3
        row.update(p_home=pm[0], p_draw=pm[1], p_away=pm[2], m_home=ps[0], m_draw=ps[1], m_away=ps[2],
                   xg_home=d["xg"][0], xg_away=d["xg"][1], model_total=d["xg"][0] + d["xg"][1])
    if issue:  # the call as issued, stored with it (records read it back as is: results.stored_prediction)
        from . import results
        try:
            row.update(results.issue(row))
        except Exception as ex:  # no stored call: the records work it out later and mark it 'recomputed'
            print(f"  ! could not store the call for {d['home']} v {d['away']}: {type(ex).__name__}: {ex}")
    return row


STUCK_DAYS_PER_RUN = 6  # ESPN scoreboards fetched per run for past games stuck short of a final


def refresh_stuck(max_days: int = STUCK_DAYS_PER_RUN) -> int:
    """Past games whose stored row isn't final (state missing, 'pre' or 'in' 5+ hours after kickoff), usually
    because the game left the slate before ESPN showed it over. Their ESPN days (New York dates) are fetched again,
    oldest first, at most max_days scoreboards a run and each day at most once a day, and the final score (or the
    'off' state of a game not played to its end) is recorded, matched by ESPN id only. Returns rows updated."""
    p = db.predictions()
    if p.empty:
        return 0
    now = db.now_utc()
    ko = p["kickoff"].map(db._utc)
    stuck = p[(p["state"].isna() | p["state"].isin(["pre", "in"])) & p["espn_id"].notna() & ko.notna()].copy()
    stuck["ko"] = ko[stuck.index]
    stuck = stuck[(stuck["ko"] < now - pd.Timedelta(hours=5)) & (stuck["ko"] > now - pd.Timedelta(days=120))]
    if stuck.empty:
        return 0
    stuck["day"] = [t.tz_localize("UTC").tz_convert(db.RUN_TZ).strftime("%Y%m%d") for t in stuck["ko"]]
    dates: dict = {}
    for r in stuck.sort_values("ko")[["comp", "day"]].drop_duplicates().itertuples():
        if sum(map(len, dates.values())) >= max_days:
            break
        if db.cache_get(f"stuck:{r.comp}:{r.day}", 24) is None:  # tried in the last day: someone else's turn
            dates.setdefault(r.comp, []).append(r.day)
    by_id = {}
    for comp, days in dates.items():
        for day in days:
            db.cache_put(f"stuck:{comp}:{day}", 1)
        try:
            by_id.update({str(g["espn_id"]): g for g in espn.scoreboard(comp, dates=days)})
        except Exception as e:
            print(f"  ! ESPN {comp} (games stuck short of a final): {e}")
    n = 0
    for r in stuck.itertuples():
        g = by_id.get(str(r.espn_id).split(".")[0])
        if not g or g.get("state") not in ("post", "off"):
            continue
        try:
            hs, as_ = (int(g["home_score"]), int(g["away_score"])) if g["state"] == "post" else (None, None)
        except (TypeError, ValueError):
            continue
        db.update_score(r.sport, r.home, r.away, r.game_date, hs, as_, g["state"])
        n += 1
    return n


def refresh_scores(progress=lambda frac, msg: None, publish: bool | str = True) -> RunResult:
    """FREE update: ESPN only - no Odds API credits, no model refit. Pulls live / final scores for the
    games in the last run, grades picks, records results against the model's predictions, and
    republishes the snapshot page. publish='auto' (the app's automatic updates) uploads to GitHub at most
    every 15 minutes; the phone page fetches live scores itself in between."""
    res = load_last()
    if res is None:
        raise RuntimeError("Run the model once first - the free update needs a run's predictions to compare against.")
    progress(0.1, "Fetching live and final scores from ESPN (free)")
    dates: dict = {}
    for d in res.games:
        e = d.get("espn") or {}
        t = e.get("date_utc") if e.get("date_utc") is not None else d.get("kickoff")
        t = pd.Timestamp(t) if t is not None and pd.notna(t) else pd.Timestamp(d["date"])
        for off in (-1, 0, 1):  # ESPN days are US dates; cover the UTC boundary
            dates.setdefault(d["comp"], []).append((t + pd.Timedelta(days=off)).strftime("%Y%m%d"))
    fresh = espn.all_games(list(dates), dates)
    hn = espn.health_note()
    by_id = {g["espn_id"]: g for g in fresh}
    updated = 0
    for d in res.games:
        old = d.get("espn")
        if old and old.get("espn_id") in by_id:
            d["espn"] = by_id[old["espn_id"]]
            updated += 1
            e = d["espn"]
            try:  # a score only once the game is under way or over ('pre' / 'off' games show 0-0 or nothing)
                hs, as_ = (int(e["home_score"]), int(e["away_score"])) if e.get("state") in ("in", "post") else (None, None)
            except (TypeError, ValueError):
                hs = as_ = None
            db.update_score(d["sport"], d["home"], d["away"], pd.Timestamp(d["date"]).strftime("%Y-%m-%d"),
                            hs, as_, e.get("state"))
            if e.get("state") == "post" and d["sport"] == "nfl" and hs is not None:
                d["final"] = f"{as_}-{hs}"
    try:  # games that left the slate before ESPN showed them over
        refresh_stuck()
    except Exception as e:
        print(f"  ! games stuck short of a final: {e}")
    progress(0.6, "Grading finished picks from ESPN finals")
    res.settled = picks.settle(None, None, fresh, _espn_index(res.games))
    try:  # closing-line value vs Kalshi's last pre-kickoff price (free) for games that have kicked off
        from . import pricelog, props
        pricelog.grade_kalshi(max_games=25)
        props.grade_kalshi(max_rows=150)
    except Exception as e:
        print(f"  ! Kalshi closing prices: {e}")
    res.scores_at = pd.Timestamp.now()
    res.notes = [n for n in res.notes if not n.startswith(("Snapshot", "Scores updated", espn.HEALTH_PREFIX))]
    live = sum(1 for d in res.games if (d.get("espn") or {}).get("state") == "in")
    done = sum(1 for d in res.games if (d.get("espn") or {}).get("state") == "post")
    res.notes.insert(0, f"Scores updated {res.scores_at:%a %d %b %I:%M %p} from ESPN (free, no API credits): "
                        f"{updated} games checked, {live} live, {done} final.")
    if hn:
        res.notes.insert(1, hn)
    from . import ledger
    res.notes = [n for n in res.notes if not n.startswith("Ledger")]
    if ln := ledger.scores_hook():
        res.notes.append(ln)
    _save_last(res)
    if publish:
        progress(0.85, "Publishing the snapshot page")
        try:
            from . import snapshot
            res.notes.append(snapshot.save_and_publish(res, min_gap_min=15 if publish == "auto" else 0))
        except Exception as e:
            res.notes.append(f"Snapshot failed: {e}")
    progress(1.0, "Done")
    return res


def scores_signature(res) -> tuple:
    """What a score update can change, to skip redrawing the app when nothing moved."""
    return tuple(((d.get("espn") or {}).get("state"), (d.get("espn") or {}).get("home_score"),
                  (d.get("espn") or {}).get("away_score"), (d.get("espn") or {}).get("status"))
                 for d in (res.games if res else []))


def _attach_espn(details, espn_games, soccer_teams, comp_teams: dict | None = None):
    """Each game's ESPN record (id, state, score, kickoff): the same teams, named within the game's own competition
    (comp_teams: {comp: its clubs}, so a club is never matched to a same-sounding club elsewhere), on ESPN's listing
    nearest the game's date and no more than a day from it. None when ESPN doesn't list it."""
    idx: dict = {}
    for e in espn_games:
        if e["comp"] == "NFL":
            idx.setdefault(("nfl", e["home_name"], e["away_name"]), []).append(e)
            continue
        teams = (comp_teams or {}).get(e["comp"]) or soccer_teams
        try:
            h = ds.resolve_team(e["home_name"], teams)
            a = ds.resolve_team(e["away_name"], teams)
        except SystemExit:
            continue
        idx.setdefault(("soccer", h, a), []).append(e)
    for d in details:
        try:
            day = pd.Timestamp(d["date"]).normalize()
        except (KeyError, TypeError, ValueError):
            day = None
        best = None
        for e in idx.get((d["sport"], d["home"], d["away"]), []):
            t = db._utc(e.get("date_utc"))
            if t is None or day is None:
                continue
            gap = abs(t.normalize() - day)
            if gap <= pd.Timedelta(days=1) and (best is None or gap < best[0]):
                best = (gap, e)
        d["espn"] = best[1] if best else None


def _reconcile_kickoffs(details: list) -> list[str]:
    """ESPN's kickoff is the game's kickoff: it replaces the fixture list's, nflverse's or an exchange's time (an
    estimate, a default time, or one that moved). The stored rows for the game (the exchanges' closing-price times,
    the price log's hours before kickoff) follow it (db.move_kickoff). Returns notes for times that moved."""
    notes = []
    for d in details:
        t = db._utc((d.get("espn") or {}).get("date_utc"))
        if t is None:
            continue
        old = db._utc(d.get("kickoff"))
        was_est = bool(d.get("kickoff_est")) or old is None
        moved = old is not None and abs(t - old) > pd.Timedelta(minutes=1)
        if not (moved or was_est or d.get("kickoff_src") != "espn"):
            continue
        d["kickoff"], d["kickoff_src"], d["kickoff_est"] = t, "espn", False
        if (moved or was_est) and d.get("priced_at") is not None:  # priced this run: before kickoff by ESPN's time?
            d["pregame"] = pd.Timestamp(d["priced_at"]) < t
        if moved and not was_est:
            notes.append(f"{d['home']} v {d['away']}: kickoff moved from {old:%a %d %b %H:%M} to {t:%a %d %b %H:%M} "
                         "UTC (ESPN); closing prices are taken at the new time")
        if moved or was_est:
            try:
                db.move_kickoff(d["sport"], pd.Timestamp(d["date"]).strftime("%Y-%m-%d"), d["home"], d["away"], t)
            except Exception as e:
                print(f"  ! moving the kickoff of {d['home']} v {d['away']}: {e}")
    return notes


def describe_bet(p: dict) -> str:
    """Plain-English bet, e.g. 'TB +4.5', 'Chelsea to win', 'Over 2.5 goals', 'Bryce Young over 233.5 passing yards'."""
    m, s, line = p["market"], str(p["selection"]), p.get("line")
    if m == "PROP":
        if p.get("sport") == "soccer":
            from . import props_soccer
            return props_soccer.describe(p)
        from . import props
        return props.describe(p)
    if m == "1X2":
        return {"H": f"{p['home']} to win", "D": "Draw", "A": f"{p['away']} to win"}.get(s, s)
    if m == "OU25":  # soccer goal total (2.5 unless DraftKings' line is another)
        return f"{s.title()} {2.5 if line is None or pd.isna(line) else float(line):g} goals"
    if m == "SPREAD":
        return f"{s} {line:+g}"
    if m == "TOTAL":
        return f"{s.title()} {line:g} points"
    if m == "ML":
        return f"{s} moneyline"
    from . import halves
    if halves.is_half(m):  # 'Chelsea to win the 1st half', 'Over 1.5 goals in the 2nd half'
        return halves.describe(p)
    return f"{m} {s}"
