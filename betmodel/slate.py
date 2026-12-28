"""Build priced slates (all upcoming games) and the picks worth logging.

Price sources, best first:
  1. The Odds API (if key): DraftKings / FanDuel prices to bet, Pinnacle / Betfair as the sharp anchor
  2. football-data.co.uk fixtures: Paddy Power (FanDuel's sister book) to bet, Betfair Exchange as anchor
  3. nflverse consensus NFL lines
A pick is only made when a market reference exists - the backtests show model-only disagreement
with the market is mostly noise.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from . import db, freeodds, halves as HV, odds as O, odds_api

ROOT = Path(__file__).resolve().parent.parent
# Rules a bet must pass to be RECOMMENDED (on top of the minimum edge):
#   price_only     the edge must hold against the sharp books' no-vig price alone; the model can veto a bet
#                  (by lowering the blended chance) but can't create one - its own view doesn't beat the close
#   max_odds       no prices longer than this (decimal; 4.0 = +300): longshot edges are mostly de-vig noise
#   min_prob_gap   the win chance must beat the price's break-even by at least this much (0.010 = 1 point), so
#                  longer prices need bigger edges (a +200 price needs 3%+)
#   max_stale_min  skip when the sharp price is this many minutes older than the DraftKings / FanDuel price
#   weather_edges  let the forecast rain + wind move on an NFL total count in that price check...
#   weather_min_pts  ...when it moves the total at least this much (2024-26: 2+ point moves beat the close 63% of
#                  19, smaller ones lost: the market now prices wind and light rain)
#   weather_hours  ...and only this close to kickoff (forecasts made a few hours before kickoff held up; ones made
#                  a day before didn't: 48% of 21). The prediction uses the weather at any time.
#   weather_max_units  optional stake cap for those (None = stake like any other bet; forecast-tested, so no cap)
#   (min_prob_gap 1.0 point: with Kalshi as the sharp price there's no vig to remove, so the old 1.5-point
#    allowance for de-vig error isn't needed; longshots stay capped by max_odds)
PICK_RULES = {"price_only": True, "max_odds": {"nfl": 4.0, "soccer": 6.0}, "min_prob_gap": 0.010, "max_stale_min": 30,
              "weather_edges": True, "weather_min_pts": 2.0, "weather_hours": 6, "weather_max_units": None}
DEFAULTS = {"bankroll": 1000, "unit": 10, "kelly_fraction": 0.25, "max_stake_pct": 0.03,
            "min_edge": {"soccer": 0.03, "nfl": 0.03},
            "soccer_comps": ["EPL", "LALIGA", "SERIEA", "UCL", "UEL"], "soccer_days": 3,
            "odds_api_key": "", "api_football_key": ""}


def user_config() -> dict:
    """Defaults, then settings.json (unit, bankroll, edges... no keys; the GitHub runs read it too),
    then config.json (this PC's own file, which also holds the keys)."""
    c = json.loads(json.dumps(DEFAULTS))  # a copy (nested settings included)
    for name in ("settings.json", "config.json"):
        p = ROOT / name
        if p.exists():
            try:
                got = json.loads(p.read_text(encoding="utf-8-sig"))
            except ValueError as e:
                print(f"  ! {name} could not be read ({e}); using the other settings")
                continue
            for k, v in got.items():  # nested settings merge: {"min_edge": {"nfl": 0.04}} keeps soccer's default
                c[k] = {**c[k], **v} if isinstance(c.get(k), dict) and isinstance(v, dict) else v
    return c


def tuned() -> dict:
    p = Path(__file__).resolve().parent / "tuned.json"
    return json.loads(p.read_text()) if p.exists() else {}


def units_for(p, dec, cfg) -> float:
    """Quarter-Kelly stake expressed in units, rounded to the nearest 0.5u (min 0.5u, max 3u)."""
    dollars = cfg["bankroll"] * O.kelly(p, dec, cfg["kelly_fraction"], cfg["max_stake_pct"])
    u = dollars / cfg.get("unit", 10)
    return float(min(3.0, max(0.5, round(u * 2) / 2)))


PROP_KELLY = 0.5  # player props stake at half the game bets' Kelly fraction (an eighth Kelly at the default quarter)


def prop_units(p, dec, cfg, cap: float = 1.0) -> float:
    """A player prop's stake: the same Kelly sizing at PROP_KELLY of the fraction, rounded to the nearest 0.5u,
    between 0.5u and `cap` (1u while the props record is new). The old rule, Kelly capped at 1u, made nearly every
    prop a flat 1u, so a +300 longshot got the same stake as a -110 prop; Kelly gives a longshot with the same edge
    a smaller stake (its result swings far more), and this keeps that difference under the cap."""
    dollars = cfg["bankroll"] * O.kelly(p, dec, cfg["kelly_fraction"] * PROP_KELLY, cfg["max_stake_pct"])
    u = dollars / cfg.get("unit", 10)
    return float(min(cap, max(0.5, round(u * 2) / 2)))


def _stake(p, dec, cfg):
    """Dollar stake = units x unit size."""
    return round(units_for(p, dec, cfg) * cfg.get("unit", 10), 2)


def _ok(x):
    x = np.asarray(x, float)
    return x.size > 0 and np.all(np.isfinite(x)) and np.all(x > 1)


def live_prices(comp: str, resolve, cfg: dict, known: dict | None = None) -> dict:
    """Live prices for a competition. Free by default (DraftKings via ESPN + Kalshi as the sharp price, no keys,
    no credits); set "odds_source": "odds_api" in config.json to use The Odds API instead. known: the fixture
    list's games, {(home, away): (kickoff, source, estimate?)}, which an exchange-only game must match."""
    if (cfg or {}).get("odds_source", "free") == "odds_api":
        return odds_api.prices(comp, resolve)
    from . import freeodds
    return freeodds.prices(comp, resolve, days=int((cfg or {}).get("soccer_days", 3)), known=known)


def pick_rules(cfg: dict) -> dict:
    user = cfg.get("pick_rules") or {}
    r = {**PICK_RULES, **user}
    if isinstance(user.get("max_odds"), dict):  # {"max_odds": {"nfl": 3.5}} keeps soccer's cap
        r["max_odds"] = {**PICK_RULES["max_odds"], **user["max_odds"]}
    if not isinstance(r["max_odds"], dict):
        r["max_odds"] = {"nfl": r["max_odds"], "soccer": r["max_odds"]}
    return r


def block_reason(sport: str, o: dict, cfg: dict) -> str:
    """Why an offer can't be a RECOMMENDED bet ('' if it can). o needs: odds, edge (blended chance),
    edge_mkt (sharp books alone, None if no sharp price), p_win / p_win_mkt (pushes left out), stale."""
    r = pick_rules(cfg)
    me = (cfg.get("min_edge") or {}).get(sport, DEFAULTS["min_edge"][sport])
    nums = [o.get("edge"), o.get("odds")] + [o.get(k) for k in ("edge_mkt", "p_win", "p_win_mkt") if o.get(k) is not None]
    if any(v is None or not np.isfinite(float(v)) for v in nums):  # NaN passes every '<' check below
        return "a price or chance couldn't be worked out"
    if o["edge"] < me:
        return "below your minimum edge"
    if o.get("book") not in odds_api.BETTABLE:
        return f"that price is at {o.get('book')}, not a sportsbook you use"
    if r["price_only"]:
        if o.get("edge_mkt") is None:
            return "no sharp price to check it against"
        if o["edge_mkt"] < me:
            return (f"the edge comes from the model's opinion, not the price: against the sharp books alone "
                    f"it's {o['edge_mkt']:+.1%}")
    mx = r["max_odds"].get(sport)
    if mx and o["odds"] > mx + 1e-9:
        return f"longshot price (longer than {O.to_american(mx)}), where edges are mostly noise"
    ps = [x for x in (o.get("p_win"), o.get("p_win_mkt")) if x is not None]
    gap = (min(ps) if ps else 0.0) - 1 / o["odds"]
    if gap < r["min_prob_gap"]:
        return f"its chance is only {100 * gap:.1f} points above the price's break-even, too thin to trust"
    if o.get("stale"):
        return "the sharp price was older than this book's price, so the edge may not be real"
    return ""


def rule_list(sport: str, o: dict, cfg: dict) -> list[tuple[bool, str]]:
    """block_reason's rules one by one with this bet's numbers, for its bet sheet: [(passed, text)]. Display only:
    block_reason decides (keep the two in step)."""
    r = pick_rules(cfg)
    me = (cfg.get("min_edge") or {}).get(sport, DEFAULTS["min_edge"][sport])
    try:
        odds, edge = float(o["odds"]), float(o["edge"])
    except (KeyError, TypeError, ValueError):
        return []
    em = o.get("edge_mkt")
    out = [(edge >= me, f"Edge {edge:+.1%} with the model blended in (your minimum {me:.0%})")]
    if r["price_only"]:
        out.append((em is not None and em >= me,
                    f"Edge {em:+.1%} against the sharp price alone: the price itself has to be good, not just the "
                    "model's view" if em is not None else "No sharp price to check it against"))
    mx = r["max_odds"].get(sport)
    if mx:
        out.append((odds <= mx + 1e-9, f"Priced {O.to_american(odds)}: no longshots past {O.to_american(mx)}"))
    ps = [x for x in (o.get("p_win"), o.get("p_win_mkt")) if x is not None]
    if ps:
        gap = min(ps) - 1 / odds
        out.append((gap >= r["min_prob_gap"], f"Its chance is {abs(100 * gap):.1f} points {'above' if gap >= 0 else 'below'} "
                                              f"what the price needs (at least {100 * r['min_prob_gap']:.0f} above)"))
    out.append((not o.get("stale"), f"The sharp price was fresh (no more than {r['max_stale_min']} minutes older than "
                                    "this book's)"))
    out.append((o.get("book") in odds_api.BETTABLE, "At a place you bet (DraftKings, Kalshi or Polymarket)"))
    return out


def choose_best(evals: list[dict], sport: str, cfg: dict) -> dict | None:
    """The game's best offer. A recommendable one wins (ranked by the smaller of its blended and sharp-only
    edges, which is what's shown and staked); otherwise the highest blended edge, kept as a lean with the
    reason it wasn't recommended."""
    evals = [o for o in evals if o.get("book") in odds_api.BETTABLE]  # only prices you can actually bet
    if not evals:
        return None
    for o in evals:
        o["block"] = block_reason(sport, o, cfg)
    ok = [o for o in evals if not o["block"]]
    low = lambda a, b: a if b is None else min(a, b)
    if ok:
        b = dict(max(ok, key=lambda o: low(o["edge"], o.get("edge_mkt"))))
        b["edge_fair"], b["edge"] = b["edge"], low(b["edge"], b.get("edge_mkt"))
        b["model_prob"] = low(b["p_win"], b.get("p_win_mkt"))
    else:
        b = dict(max(evals, key=lambda o: o["edge"]))
    return {k: v for k, v in b.items() if not k.startswith("_")}


def _stale(updated: dict, mkt_key: str, book: str, sharp_book: str | None, rules: dict) -> bool:
    """True when the sharp book's price is more than max_stale_min older than this book's (both known)."""
    if not updated or not sharp_book or book == sharp_book:
        return False
    a, b = updated.get((mkt_key, book)), updated.get((mkt_key, sharp_book))
    return bool(a is not None and b is not None and (a - b) > pd.Timedelta(minutes=rules["max_stale_min"]))


def _hrs_to(kickoff) -> float | None:
    if kickoff is None or pd.isna(kickoff):
        return None
    k = pd.Timestamp(kickoff)
    k = k.tz_convert(None) if k.tzinfo is not None else k
    return round((k - pd.Timestamp.now(tz="UTC").tz_localize(None)).total_seconds() / 3600, 2)


def _log_prices(rows: list[dict], kalshi_rows: list[dict] | None = None, pm_rows: list[dict] | None = None) -> None:
    try:  # the log must never break a run
        db.save_odds(rows)
        db.save_kalshi_games(kalshi_rows or [])
        db.save_pm_games(pm_rows or [])
    except Exception as e:
        print(f"  ! price log: {e}")


# ============================================================================== SOCCER
def soccer_slate(m, df, comps, days, av=None, cfg=None, details: list | None = None, lu_state=None, m_ind=None):
    """details: if a list is passed, a full per-game record (every book's prices, score grid,
    absences, lineups) is appended for each match - used by the app's game pages.
    lu_state: lineup.LiveState - when given, a match with a FotMob lineup is adjusted by the
    player-rating lineup model instead of the injury list (the XI already reflects absences)."""
    from . import lineup as LU
    from . import data_soccer as ds
    cfg = cfg or user_config()
    w = tuned().get("soccer", {}).get("blend_w", 0.1)
    now = pd.Timestamp.today().normalize()
    horizon = now + pd.Timedelta(days=days + 1)
    games = {}  # (home, away) -> dict

    now_utc = pd.Timestamp.now(tz="UTC").tz_localize(None)

    def add(date, comp, h, a, neutral=False, kickoff_utc=None, src=None, est=False):
        """The game, created if it's one of the model's teams within the window. Its kickoff: a real time replaces an
        estimate and a later real time replaces an earlier one (ESPN's comes last), but an estimate (a default time,
        an exchange's rough time) never replaces a real one, and only a real time that has passed drops the game."""
        known = kickoff_utc is not None and pd.notna(kickoff_utc)
        if known and not est and kickoff_utc < now_utc:
            return None  # already started
        if h in m.teams and a in m.teams and now - pd.Timedelta(days=1) <= date <= horizon:
            games.setdefault((h, a), {"date": date, "comp": comp, "neutral": neutral, "book": {}, "sharp": {},
                                      "kickoff": None, "kickoff_src": None, "kickoff_est": True,
                                      "books1x2": {}, "booksou": {}})
        g_ = games.get((h, a))
        if g_ is not None and known and (not est or g_.get("kickoff") is None or g_.get("kickoff_est")):
            g_["kickoff"], g_["kickoff_src"], g_["kickoff_est"] = kickoff_utc, src, bool(est)
        return g_

    # fixture list + UK prices from football-data
    fx_names: dict = {}  # comp -> the fixture list's team names (they help say which clubs a competition has)
    try:
        raw = ds._get("https://www.football-data.co.uk/fixtures.csv", ds.DATA_DIR / "fixtures.csv", 3)
        fx = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig")
        inv = {v: k for k, v in ds.MAIN_LEAGUES.items()}
        fx["comp"] = fx["Div"].map(inv)
        fx["date"] = pd.to_datetime(fx["Date"], dayfirst=True)
        # kickoff times are UK local time; a missing time gets noon on the day, marked as an estimate
        tm = fx["Time"] if "Time" in fx else pd.Series(np.nan, index=fx.index)
        fx["ko_est"] = tm.isna() | (tm.astype(str).str.strip() == "")
        ko = pd.to_datetime(fx["Date"] + " " + tm.where(~fx["ko_est"], "12:00").astype(str),
                            dayfirst=True, errors="coerce")
        fx["ko_utc"] = ko.dt.tz_localize("Europe/London", ambiguous="NaT", nonexistent="NaT").dt.tz_convert(None)
        for r in fx[fx["comp"].isin(comps)].to_dict("records"):
            fx_names.setdefault(r["comp"], set()).update(x for x in (r["HomeTeam"], r["AwayTeam"]) if isinstance(x, str))
            g = add(r["date"], r["comp"], r["HomeTeam"], r["AwayTeam"], kickoff_utc=r["ko_utc"],
                    src="default" if r["ko_est"] else "fixtures", est=bool(r["ko_est"]))
            if not g:
                continue
            for name, cols in [("PaddyPower", ("PPH", "PPD", "PPA")), ("Bet365", ("B365H", "B365D", "B365A")),
                               ("Avg", ("AvgH", "AvgD", "AvgA"))]:
                v = [r.get(c, np.nan) for c in cols]
                if _ok(v):
                    g["book"].setdefault("1X2", (name, v))
                    g["books1x2"][name] = v
            for cols in [("BFEH", "BFED", "BFEA"), ("AvgH", "AvgD", "AvgA")]:
                v = [r.get(c, np.nan) for c in cols]
                if _ok(v):
                    g["sharp"].setdefault("1X2", v)
                    if cols[0] == "BFEH":
                        g["books1x2"]["Betfair Exchange"] = v
            for name, cols in [("Bet365", ("B365>2.5", "B365<2.5")), ("Avg", ("Avg>2.5", "Avg<2.5"))]:
                v = [r.get(c, np.nan) for c in cols]
                if _ok(v):
                    g["book"].setdefault("OU25", (name, v))
                    g["booksou"][name] = v
            for cols in [("BFE>2.5", "BFE<2.5"), ("Avg>2.5", "Avg<2.5")]:
                v = [r.get(c, np.nan) for c in cols]
                if _ok(v):
                    g["sharp"].setdefault("OU25", v)
                    if cols[0] == "BFE>2.5":
                        g["booksou"]["Betfair Exchange"] = v
    except Exception as e:
        print(f"  ! domestic fixtures unavailable: {e}")
    # UEFA fixtures
    up = df[df["comp"].isin(comps) & df["hg"].isna() & df["comp"].isin(["UCL", "UEL", "UECL"])]
    for r in up.itertuples():  # fixturedownload times are UTC
        add(r.date, r.comp, r.home, r.away, bool(r.neutral), kickoff_utc=r.date, src="fixturedownload")
    # DraftKings + a sharp price (free: ESPN + Kalshi; or The Odds API): overrides the UK proxies when present.
    # Live names are matched only among the competition's own clubs, and an exchange-only game must be on ESPN or
    # the fixture list (freeodds.prices)
    for comp in comps:
        teams_c = ds.comp_teams(df, comp, m.teams, extra=fx_names.get(comp, ()))
        known = {k: (g_["kickoff"], g_.get("kickoff_src"), g_.get("kickoff_est"))
                 for k, g_ in games.items() if g_["comp"] == comp and g_.get("kickoff") is not None}
        try:
            pr = live_prices(comp, lambda n, t=teams_c: ds.resolve_team(n, t), cfg, known)
        except Exception as e:
            print(f"  ! live odds {comp}: {e}")
            continue
        for (h, a), rec in pr.items():
            est = bool(rec.get("date_est"))
            if not est and rec["date"] < now_utc:
                games.pop((h, a), None)
                continue
            g = add(rec["date"], comp, h, a, kickoff_utc=rec["date"], src=rec.get("date_src") or "odds_api",
                    est=est) or games.get((h, a))
            if not g:
                continue
            # live books replace the UK proxies on the game page
            if rec["h2h"]:
                g["books1x2"] = {b: [v[s] for s in "HDA"] for b, v in rec["h2h"].items() if all(s in v for s in "HDA")}
            ou = {b: [v["OVER"][1], v["UNDER"][1]] for b, v in rec["totals"].items()
                  if "OVER" in v and "UNDER" in v and v["OVER"][0] == 2.5}
            if ou:
                g["booksou"] = ou
            bets = [odds_api.best_bettable(rec["h2h"], s) for s in "HDA"]
            if all(bets):
                g["book"]["1X2"] = ("/".join(sorted({b[1] for b in bets})), [b[0] for b in bets], [b[1] for b in bets])
            g["updated"] = rec.get("updated") or {}
            g["rec"] = rec  # every venue's prices and ladders: an exchange's price is checked against the others
            if rec.get("kalshi"):
                g["kalshi"] = rec["kalshi"]
            if rec.get("pm"):
                g["pm"] = rec["pm"]
            # the sharp price: Pinnacle / Betfair, else Kalshi's and Polymarket's mid prices averaged. Only these
            # live prices count as the sharp price for a bet (sharp_live); football-data's Betfair / average odds
            # are a snapshot from its last update, kept for the prediction but never to check a price against
            rs = [(b, v) for b, v in odds_api.refs(rec["h2h"]) if all(s in v for s in "HDA")]
            if rs:
                g["sharp"]["1X2"] = list(1 / np.mean([O.devig([v[s] for s in "HDA"], "shin") for _, v in rs], axis=0))
                g.setdefault("sharp_book", {})["h2h"] = "+".join(b for b, _ in rs)
                g.setdefault("sharp_live", set()).add("1X2")
            ov, un = odds_api.best_bettable(rec["totals"], "OVER", 2.5), odds_api.best_bettable(rec["totals"], "UNDER", 2.5)
            if ov and un:
                g["book"]["OU25"] = (f"{ov[1]}/{un[1]}", [ov[0], un[0]], [ov[1], un[1]])
            rs = [(b, v) for b, v in odds_api.refs(rec["totals"]) if "OVER" in v and "UNDER" in v and v["OVER"][0] == 2.5]
            if rs:
                po_ = float(np.mean([O.devig([v["OVER"][1], v["UNDER"][1]], "shin")[0] for _, v in rs]))
                g["sharp"]["OU25"] = [1 / po_, 1 / (1 - po_)]
                g.setdefault("sharp_book", {})["totals"] = "+".join(b for b, _ in rs)
                g.setdefault("sharp_live", set()).add("OU25")
            # every place to bet, each price on its own (the best price can fail a check another venue passes)
            g["bet1x2"] = {b: [v[s] for s in "HDA"] for b, v in rec["h2h"].items()
                           if b in odds_api.BETTABLE and all(s in v for s in "HDA")}
            g["betou"] = {b: [v["OVER"][1], v["UNDER"][1]] for b, v in rec["totals"].items()
                          if b in odds_api.BETTABLE and "OVER" in v and "UNDER" in v and v["OVER"][0] == 2.5}
            # DraftKings' main goal total when it isn't 2.5 (about a third are 3.5): priced from the exchanges'
            # own ladders at that line
            dk_t = rec["totals"].get("draftkings") or {}
            g.pop("ou_alt", None)
            if "OVER" in dk_t and "UNDER" in dk_t and dk_t["OVER"][0] != 2.5 and abs(dk_t["OVER"][0] % 1 - 0.5) < 1e-9:
                ln_ = float(dk_t["OVER"][0])
                kl = freeodds.ladder_chances(rec, "OU25", "OVER", ln_)
                if kl and kl[0] + kl[2] > 0:
                    g["ou_alt"] = {"line": ln_, "p_mkt": kl[0] / (kl[0] + kl[2]),
                                   "books": {"draftkings": [dk_t["OVER"][1], dk_t["UNDER"][1]]}}

    rows, cands, price_rows, kalshi_rows, pm_rows = [], [], [], [], []
    for (h, a), g in sorted(games.items(), key=lambda kv: kv[1]["date"]):
        mh, ma, why = av.multipliers(h, a) if av else (1.0, 1.0, [])
        lu_adj = None
        if lu_state is not None and av is not None and (h, a) in av.lineups:
            try:
                lu_adj = LU.live_adjust(lu_state, av.lineups[(h, a)])
            except Exception as e:
                print(f"  ! lineup model {h} v {a}: {e}")
            if lu_adj:
                mh, ma, info = lu_adj
                lu_adj = info
                why = [f"{t}: missing regulars " + ", ".join(n for n, _ in info[s]["missing"])
                       for s, t in (("home", h), ("away", a)) if info[s]["missing"]]
        mk = m.predict(h, a, g["comp"], g["neutral"], (mh, ma))
        mk_model = mk
        ind = None  # the market-free stream: same model and availability inputs, fitted without past prices
        if m_ind is not None:
            try:
                mi = m_ind.predict(h, a, g["comp"], g["neutral"], (mh, ma))
                xi = mi.x12()
                ind = {"home": float(xi[0]), "draw": float(xi[1]), "away": float(xi[2]),
                       "xg": [float(mi.lh), float(mi.la)], "over25": float(mi.total(2.5)[0])}
            except Exception as e:
                print(f"  ! market-free soccer model {h} v {a}: {e}")
        p = p_model = mk.x12()
        po_model = mk.total(2.5)[0]
        if "1X2" in g["sharp"]:
            p = O.pool(p, O.devig(g["sharp"]["1X2"], "shin"), w)
            mk = mk.reweight(p)
        po = mk.total(2.5)[0]
        if "OU25" in g["sharp"]:
            po = float(O.pool([po, 1 - po], O.devig(g["sharp"]["OU25"], "shin"), w)[0])
        row = {"date": g["date"], "comp": g["comp"], "home": h, "away": a, "pH": p[0], "pD": p[1], "pA": p[2],
               "pO25": po, "xg": f"{mk.lh:.2f}-{mk.la:.2f}", "inj": (mh, ma), "why": why, "best": ""}
        # sharp market alone (no model), to check that an edge comes from the price
        pk = O.devig(g["sharp"]["1X2"], "shin") if "1X2" in g["sharp"] else None
        pok = O.devig(g["sharp"]["OU25"], "shin") if "OU25" in g["sharp"] else None
        upd, sbk = g.get("updated") or {}, g.get("sharp_book") or {}

        def evaluate(market, s, i, price, book):
            if price is None or not np.isfinite(price) or price <= 1:
                return None
            pf = float(p[i] if market == "1X2" else (po if i == 0 else 1 - po))
            pmk = pk if market == "1X2" else pok
            pmk = None if pmk is None or market not in g.get("sharp_live", ()) else float(pmk[i])
            venue = freeodds.EXCHANGES.get(book)
            if venue and g.get("rec"):  # an exchange's own price: checked against the OTHER venues, never itself
                ref = freeodds.ref_probs(g["rec"], market, s, None if market == "1X2" else 2.5, venue)
                pmk = None if ref is None else float(ref[i])
                if ref is not None:
                    own = list(map(float, p_model)) if market == "1X2" else [float(po_model), 1 - float(po_model)]
                    pf = float(O.pool(own, ref, w)[i])
            mk_key = "h2h" if market == "1X2" else "totals"
            return {"market": market, "selection": s, "odds": float(price), "book": book,
                    "line": None if market == "1X2" else 2.5, "edge": O.edge(pf, price), "model_prob": pf, "p_win": pf,
                    "edge_mkt": None if pmk is None else O.edge(pmk, price), "p_win_mkt": pmk,
                    "stale": _stale(upd, mk_key, book, sbk.get(mk_key), pick_rules(cfg)), "_upd": upd.get((mk_key, book))}

        evals = []
        if "1X2" in g["sharp"]:
            for bk, v in (g.get("bet1x2") or {}).items():
                evals += [evaluate("1X2", s, i, v[i], bk) for i, s in enumerate("HDA")]
        if "OU25" in g["sharp"]:
            for bk, v in (g.get("betou") or {}).items():
                evals += [evaluate("OU25", s, i, v[i], bk) for i, s in enumerate(["OVER", "UNDER"])]
        alt = g.get("ou_alt")
        alt_evals = []
        if alt:  # DraftKings' other goal line: the model's own chance there pooled with the exchanges' like 2.5
            ln_ = alt["line"]
            pm_ = float(mk_model.total(ln_)[0])
            pf_ = float(O.pool([pm_, 1 - pm_], [alt["p_mkt"], 1 - alt["p_mkt"]], w)[0])
            alt["p_model"], alt["p_fair"] = pm_, pf_
            for i, sname in enumerate(["OVER", "UNDER"]):
                price = float(alt["books"]["draftkings"][i])
                f_, k_ = (pf_, alt["p_mkt"]) if i == 0 else (1 - pf_, 1 - alt["p_mkt"])
                if price > 1:
                    alt_evals.append({"market": "OU25", "selection": sname, "odds": price, "book": "draftkings",
                                      "line": ln_, "edge": O.edge(f_, price), "model_prob": f_, "p_win": f_,
                                      "edge_mkt": O.edge(k_, price), "p_win_mkt": k_, "stale": False, "_upd": None})
            evals += alt_evals
        best = choose_best([e for e in evals if e], "soccer", cfg)
        if best:
            row["best"] = (f"{best['market']} {best['selection']} {O.to_american(best['odds'])} "
                           f"({best['book']}) {best['edge']:+.1%}")
            if not best.get("block"):
                cands.append({**best, "sport": "soccer", "comp": g["comp"], "game_date": g["date"].strftime("%Y-%m-%d"),
                              "home": h, "away": a, "fair_odds": 1 / best["model_prob"],
                              "stake": _stake(best["model_prob"], best["odds"], cfg),
                              "units": units_for(best["model_prob"], best["odds"], cfg), "source": "auto"})
        # the half markets (halves.py): Kalshi's half prices against the exchanges' live full-match prices split into
        # halves, with the model blended in; at most one half bet a match, under the same rules as any other bet
        hv, hq = None, (g.get("rec") or {}).get("halves")
        if hq and pk is not None and pok is not None and {"1X2", "OU25"} <= set(g.get("sharp_live", ())):
            try:  # an extra: a problem here never costs the match its other numbers
                hv = HV.price_match(hq, (mk_model.lh, mk_model.la), pk, float(pok[0]), w, freeodds.kalshi_fee())
                if hv:
                    hb = choose_best(hv["offers"], "soccer", cfg)
                    hv["best"], hv["pick"] = hb, bool(hb and not hb.get("block"))
                    if hv["pick"]:
                        hu = min(units_for(hb["model_prob"], hb["odds"], cfg), HV.MAX_UNITS)  # capped while new
                        cands.append({**hb, "sport": "soccer", "comp": g["comp"],
                                      "game_date": g["date"].strftime("%Y-%m-%d"), "home": h, "away": a,
                                      "fair_odds": 1 / hb["model_prob"],
                                      "stake": round(hu * cfg.get("unit", 10), 2), "units": hu, "source": "auto"})
            except Exception as e:
                print(f"  ! half markets {h} v {a}: {e}")
                hv = None
        ko = g.get("kickoff")
        # which Kalshi markets this game is, and which Polymarket event, with the kickoff their closing prices are
        # taken at: never an estimated one (a game whose time is only a guess waits for ESPN's)
        ko_real = ko is not None and pd.notna(ko) and not g.get("kickoff_est")
        if g.get("kalshi") and ko_real:
            kalshi_rows.append({"sport": "soccer", "game_date": g["date"].strftime("%Y-%m-%d"), "home": h, "away": a,
                                "kickoff": str(pd.Timestamp(ko)), **g["kalshi"]})
        if g.get("pm") and ko_real:
            pm_rows.append({"sport": "soccer", "game_date": g["date"].strftime("%Y-%m-%d"), "home": h, "away": a,
                            "kickoff": str(pd.Timestamp(ko)), **g["pm"]})
        if ko is None or pd.isna(ko) or pd.Timestamp(ko) > now_utc:  # price log: every book's pre-game prices
            hrs = _hrs_to(ko)
            refs = set(odds_api.REFS)  # (not the exchanges' mid prices: the reference itself, never graded or bet)
            allo = ([("1X2", s, i, v[i], bk) for bk, v in (g.get("books1x2") or {}).items() if bk not in refs
                     for i, s in enumerate("HDA")] +
                    [("OU25", s, i, v[i], bk) for bk, v in (g.get("booksou") or {}).items() if bk not in refs
                     for i, s in enumerate(["OVER", "UNDER"])])
            for e in [evaluate(*o) for o in allo] + alt_evals:
                if e is None:
                    continue
                rec = bool(best and not best.get("block") and e["book"] == best["book"]
                           and e["market"] == best["market"] and e["selection"] == best["selection"]
                           and e["line"] == best.get("line"))
                price_rows.append({"sport": "soccer", "comp": g["comp"], "game_date": g["date"].strftime("%Y-%m-%d"),
                                   "home": h, "away": a, "market": e["market"], "selection": e["selection"],
                                   "line": e["line"], "odds": e["odds"], "book": e["book"],
                                   "kickoff": None if ko is None or pd.isna(ko) else str(ko), "hrs": hrs,
                                   "updated": None if e["_upd"] is None else str(e["_upd"]),
                                   "p_fair": e["p_win"], "p_mkt": e["p_win_mkt"], "edge": e["edge"],
                                   "edge_mkt": e["edge_mkt"], "rec": int(rec)})
            hb, mx = (hv or {}).get("best") or {}, pick_rules(cfg)["max_odds"].get("soccer")
            for e in (hv or {}).get("offers") or []:  # Kalshi's half prices (longshots past the cap can't be bets)
                if mx and e["odds"] > mx + 1e-9:
                    continue
                rec = bool(hv.get("pick") and e["market"] == hb.get("market") and e["selection"] == hb.get("selection")
                           and e["line"] == hb.get("line"))
                price_rows.append({"sport": "soccer", "comp": g["comp"], "game_date": g["date"].strftime("%Y-%m-%d"),
                                   "home": h, "away": a, "market": e["market"], "selection": e["selection"],
                                   "line": e["line"], "odds": e["odds"], "book": e["book"],
                                   "kickoff": None if ko is None or pd.isna(ko) else str(ko), "hrs": hrs,
                                   "updated": None, "p_fair": e["p_win"], "p_mkt": e["p_win_mkt"], "edge": e["edge"],
                                   "edge_mkt": e["edge_mkt"], "rec": int(rec)})
        rows.append(row)
        if details is not None:
            ab = av.absences if av else {}
            details.append({
                "sport": "soccer", "comp": g["comp"], "home": h, "away": a, "date": g["date"],
                "kickoff": g.get("kickoff"), "kickoff_src": g.get("kickoff_src"),
                "kickoff_est": bool(g.get("kickoff_est")) or g.get("kickoff") is None,
                "xg": (mk_model.lh, mk_model.la), "mult": (mh, ma),
                "p_model": list(map(float, p_model)), "p_fair": list(map(float, p)),
                "po_model": float(po_model), "po_fair": float(po),
                "sharp_1x2": O.devig(g["sharp"]["1X2"], "shin").tolist() if "1X2" in g["sharp"] else None,
                "sharp_ou": O.devig(g["sharp"]["OU25"], "shin").tolist() if "OU25" in g["sharp"] else None,
                "books1x2": g["books1x2"], "booksou": g["booksou"],
                "ou_alt": ({k: v for k, v in alt.items() if k in ("line", "p_mkt", "p_model", "p_fair", "books")}
                           if alt else None),
                "btts": mk.btts(), "ah_line": mk.fair_ah_line(), "total_line": mk.fair_total_line(),
                "ou": {ln: mk.total(ln)[0] for ln in (1.5, 2.5, 3.5)},
                "scores": mk.top_scores(9),
                "absences": {t: [vars(x) for x in ab.get(t, [])] for t in (h, a)},
                "lineup": (av.lineups.get((h, a)) if av else None),
                "lineup_adj": lu_adj,
                "best": best,
                "pick": bool(best and not best.get("block")),
                "halves": hv,  # Kalshi's half markets priced (halves.price_match), or None
                "ind": ind,  # market-free model (no past prices in its fit), or None
            })
    _log_prices(price_rows, kalshi_rows, pm_rows)
    return pd.DataFrame(rows), cands


# ============================================================================== NFL
def _nfl_abbr(name: str) -> str:
    if name not in odds_api.NFL_TEAMS:
        raise SystemExit(f"unknown NFL team {name}")
    return odds_api.NFL_TEAMS[name]


def _describe(b) -> str:
    if not b:
        return ""
    line = "" if b["line"] is None else f" {b['line']:+g}" if b["market"] == "SPREAD" else f" {b['line']:g}"
    return f"{b['market']} {b['selection']}{line} {O.to_american(b['odds'])} ({b['book']}) {b['edge']:+.1%}"


def nfl_slate(m, g, week=None, cfg=None, details: list | None = None, m_ind=None):
    cfg = cfg or user_config()
    tc = tuned().get("nfl", {})
    ws, wt = tc.get("spread_blend_w", 0.1), tc.get("total_blend_w", 0.1)
    up = g[g["result"].isna()]
    if up.empty:
        return pd.DataFrame(), [], None
    season = up["season"].min()
    wk = week or int(up[up["season"] == season]["week"].min())
    games = g[(g["season"] == season) & (g["week"] == wk)]
    try:
        live = live_prices("NFL", _nfl_abbr, cfg)
    except Exception as e:
        print(f"  ! live odds NFL: {e}")
        live = {}
    rows, cands, price_rows, kalshi_rows, pm_rows = [], [], [], [], []
    from . import weather
    for r in games.itertuples():
        ko_src, ko_est = "nflverse", False
        try:  # nflverse kickoff times are US Eastern
            ko = pd.Timestamp(f"{r.gameday} {r.gametime}").tz_localize("America/New_York").tz_convert(None)
        except Exception:  # no time yet (a game still to be flexed): noon Eastern stands in, as an estimate
            ko, ko_src, ko_est = pd.Timestamp(r.gameday) + pd.Timedelta(hours=17), "default", True
        roof = getattr(r, "roof", None)
        precip = snow = None
        if pd.notna(getattr(r, "wind", np.nan)):  # already played: observed conditions
            wind, temp = float(r.wind), float(r.temp) if pd.notna(r.temp) else None
        else:
            wx = weather.kickoff_weather(r.home_team, ko, roof, bool(r.neutral))
            wind, temp, precip, snow = wx["wind"], wx["temp"], wx["precip"], wx["snow"]
        # rain, wind and turf the closing total under-prices (situations.py); only before kickoff, from the forecast
        from . import situations
        sit = situations.features(SimpleNamespace(**{**r._asdict(), "wind": wind, "temp": temp, "precip": precip,
                                                     "snow": snow}))
        parts = situations.totals_parts(sit) if pd.isna(r.result) else {}
        t_wx_all = float(sum(v for k, v in parts.items() if k in situations.BET_FACTORS))  # rain + wind, any lead
        # the weather parts count only from a forecast made within weather_hours of kickoff: forecasts made a day
        # or more before didn't hold up (situations.BET_FACTORS), and a rain forecast days out is mostly noise
        h_wx = _hrs_to(ko)
        wx_counted = not (h_wx is not None and h_wx > float(pick_rules(cfg).get("weather_hours") or 1e9))
        if not wx_counted:
            parts = {k: v for k, v in parts.items() if k not in situations.WX_FACTORS}
        t_adj = float(sum(parts.values()))
        t_bet = float(sum(v for k, v in parts.items() if k in situations.BET_FACTORS))  # rain + wind only
        ih, ia = m.game_injuries(r, "home"), m.game_injuries(r, "away")
        mu, tau = m.expected(r.home_team, r.away_team, r.neutral,
                             (r.home_rest - r.away_rest) if pd.notna(r.home_rest) and pd.notna(r.away_rest) else 0,
                             r.home_backup, r.away_backup,
                             home_qb=r.home_qb_id, away_qb=r.away_qb_id, inj_home=ih, inj_away=ia,
                             roof=roof, wind=wind)
        ind = None  # the market-free stream: same inputs, ratings fitted without closing lines
        if m_ind is not None:
            try:
                mu_i, tau_i = m_ind.expected(
                    r.home_team, r.away_team, r.neutral,
                    (r.home_rest - r.away_rest) if pd.notna(r.home_rest) and pd.notna(r.away_rest) else 0,
                    r.home_backup, r.away_backup, home_qb=r.home_qb_id, away_qb=r.away_qb_id,
                    inj_home=ih, inj_away=ia, roof=roof, wind=wind)
                ind = {"margin": float(mu_i), "total": float(tau_i), "home": float(m_ind.win_prob(mu_i))}
            except Exception as e:
                print(f"  ! market-free NFL model {r.home_team} v {r.away_team}: {e}")
        inj_pts = m.injury_points(ih, ia)
        lv = live.get((r.home_team, r.away_team))
        # market anchor: Pinnacle if available, else nflverse consensus
        mkt_mu, mkt_tau = r.spread_line, r.total_line
        offers = []  # (market, selection, line, price, book)
        if pd.notna(r.spread_line):  # consensus line, juice-adjusted
            ho = O.parse_odds(r.home_spread_odds) if pd.notna(r.home_spread_odds) else 1.909
            ao = O.parse_odds(r.away_spread_odds) if pd.notna(r.away_spread_odds) else 1.909
            mkt_mu = m.mu_from_market(-r.spread_line, O.devig([ho, ao], "mult")[0])
        if pd.notna(r.total_line):
            oo = O.parse_odds(r.over_odds) if pd.notna(r.over_odds) else 1.909
            uo = O.parse_odds(r.under_odds) if pd.notna(r.under_odds) else 1.909
            mkt_tau = m.tau_from_market(r.total_line, O.devig([oo, uo], "mult")[0])
        # which sharp numbers are live (an exchange / sharp book now): nflverse's consensus line is a daily snapshot,
        # kept for the prediction but never the price a bet is checked against (a bet needs a live sharp price)
        mu_live = tau_live = ml_live = False
        if lv:  # the sharp price (Pinnacle; free: Kalshi's and Polymarket's mid prices averaged) overrides consensus
            mus = [m.mu_from_market(v["H"][0], O.devig([v["H"][1], v["A"][1]], "mult")[0])
                   for _, v in odds_api.refs(lv["spreads"]) if "H" in v and "A" in v]
            if mus:
                mkt_mu, mu_live = float(np.mean(mus)), True
            taus = [m.tau_from_market(v["OVER"][0], O.devig([v["OVER"][1], v["UNDER"][1]], "mult")[0])
                    for _, v in odds_api.refs(lv["totals"]) if "OVER" in v and "UNDER" in v]
            if taus:
                mkt_tau, tau_live = float(np.mean(taus)), True
            for b in odds_api.BETTABLE:
                for s, v in lv["spreads"].get(b, {}).items():
                    offers.append(("SPREAD", s, v[0], v[1], b))
                for s, v in lv["totals"].get(b, {}).items():
                    offers.append(("TOTAL", s, v[0], v[1], b))
                for s, v in lv["h2h"].get(b, {}).items():
                    offers.append(("ML", s, None, v, b))
        elif pd.notna(r.spread_line):
            ho = O.parse_odds(r.home_spread_odds) if pd.notna(r.home_spread_odds) else 1.909
            ao = O.parse_odds(r.away_spread_odds) if pd.notna(r.away_spread_odds) else 1.909
            offers += [("SPREAD", "H", -r.spread_line, ho, "consensus"), ("SPREAD", "A", r.spread_line, ao, "consensus")]
            if pd.notna(r.total_line):
                oo = O.parse_odds(r.over_odds) if pd.notna(r.over_odds) else 1.909
                uo = O.parse_odds(r.under_odds) if pd.notna(r.under_odds) else 1.909
                offers += [("TOTAL", "OVER", r.total_line, oo, "consensus"), ("TOTAL", "UNDER", r.total_line, uo, "consensus")]
            if pd.notna(r.home_moneyline) and pd.notna(r.away_moneyline):
                offers += [("ML", "H", None, O.parse_odds(r.home_moneyline), "consensus"),
                           ("ML", "A", None, O.parse_odds(r.away_moneyline), "consensus")]
        mu_b = ws * mu + (1 - ws) * mkt_mu if pd.notna(mkt_mu) else mu
        tau_b = (wt * tau + (1 - wt) * mkt_tau if pd.notna(mkt_tau) else tau) + t_adj
        md, td = m.margin_dist(mu_b), m.total_dist(tau_b)
        # moneyline: anchor on the sharp moneyline itself (spread->win conversions overrate big dogs),
        # pooled with the model's own win probability at the backtest weight
        ml_ref = None
        if lv:
            shs = [O.devig([v["H"], v["A"]], "shin")[0] for _, v in odds_api.refs(lv["h2h"]) if "H" in v and "A" in v]
            if shs:
                ml_ref, ml_live = float(np.mean(shs)), True
        if ml_ref is None and pd.notna(r.home_moneyline) and pd.notna(r.away_moneyline):
            ml_ref = O.devig([O.parse_odds(r.home_moneyline), O.parse_odds(r.away_moneyline)], "shin")[0]
        pm = m.win_prob(mu)
        hw = float(O.pool([pm, 1 - pm], [ml_ref, 1 - ml_ref], ws)[0]) if ml_ref is not None else m.win_prob(mu_b)
        hl = 1 - hw
        # the sharp market's own numbers (no model), to check that an edge comes from the price
        md_k = m.margin_dist(mkt_mu) if pd.notna(mkt_mu) else None
        # weather in the price check (pick rule weather_edges): the sharp total gets the rain + wind part, so a big
        # enough forecast move can make the game's one recommended bet a total, like any other edge
        pr = pick_rules(cfg)
        h_ko = _hrs_to(ko)
        wx_due = h_ko is None or 0 < h_ko <= float(pr.get("weather_hours") or 1e9)  # before kickoff only
        wx_min = float(pr.get("weather_min_pts") or 0.0)
        k_adj = t_bet if pr.get("weather_edges") and abs(t_bet) >= max(wx_min, 0.5) and wx_due else 0.0
        td_k = m.total_dist(mkt_tau + k_adj) if pd.notna(mkt_tau) else None
        started = not ko_est and ko < pd.Timestamp.now(tz="UTC").tz_localize(None)  # an estimate shows nothing
        upd = (lv or {}).get("updated") or {}
        sharp_bk = {k: odds_api.sharp(lv[k])[0] for k in ("spreads", "totals", "h2h")} if lv else {}
        md_m, td_m = m.margin_dist(mu), m.total_dist(tau + t_adj)  # the model's own numbers (exchange price checks)

        def evaluate(mkt, s, line, price, book):
            if price is None or not np.isfinite(price) or price <= 1:
                return None
            if mkt == "SPREAD":
                f = m.line_probs(md, line, 1 if s == "H" else -1)
                k = m.line_probs(md_k, line, 1 if s == "H" else -1) if md_k is not None else None
            elif mkt == "TOTAL":
                f = m.line_probs(td, -line) if s == "OVER" else m.line_probs(td, line, -1)
                k = None if td_k is None else (m.line_probs(td_k, -line) if s == "OVER" else m.line_probs(td_k, line, -1))
            else:
                f = (hw, 0.0, hl) if s == "H" else (hl, 0.0, hw)
                k = None if ml_ref is None else ((ml_ref, 0.0, 1 - ml_ref) if s == "H" else (1 - ml_ref, 0.0, ml_ref))
            venue = freeodds.EXCHANGES.get(book)
            live_k = mu_live if mkt == "SPREAD" else tau_live if mkt == "TOTAL" else ml_live
            if not venue and lv and mkt in ("SPREAD", "TOTAL") and not (mkt == "TOTAL" and k_adj):
                # DraftKings' line priced by the exchanges at that exact line (pushes on whole numbers included),
                # rather than converted from their main line through the margin / total shape
                kl = freeodds.ladder_chances(lv, mkt, s, line)
                if kl is not None:
                    k, live_k = kl, True
            if not venue and not live_k:
                k = None  # only nflverse's consensus (not live): no sharp price to check this one against
            if venue and lv:  # an exchange's own price: checked against the OTHER venues at its line, never itself
                k = None
                ref = freeodds.ref_probs(lv, mkt, s, line, venue)
                if ref is not None:
                    pr = ref[0]  # home / over
                    if mkt == "TOTAL" and k_adj:  # the forecast rain + wind part counts here too
                        ow, _, ol = m.line_probs(m.total_dist(m.tau_from_market(line, pr) + k_adj), -line)
                        pr = ow / max(ow + ol, 1e-9)
                    pr = pr if s in ("H", "OVER") else 1 - pr
                    if mkt == "SPREAD":
                        w_, _, l_ = m.line_probs(md_m, line, 1 if s == "H" else -1)
                    elif mkt == "TOTAL":
                        w_, _, l_ = m.line_probs(td_m, -line) if s == "OVER" else m.line_probs(td_m, line, -1)
                    else:
                        w_ = pm if s == "H" else 1 - pm
                        l_ = 1 - w_
                    own = w_ / max(w_ + l_, 1e-9)
                    fb = float(O.pool([own, 1 - own], [pr, 1 - pr], wt if mkt == "TOTAL" else ws)[0])
                    f, k = (fb, 0.0, 1 - fb), (pr, 0.0, 1 - pr)
            ex = lambda t: t[0] / (t[0] + t[2]) if t[0] + t[2] > 0 else 0.0  # win chance, pushes left out
            mk_key = {"SPREAD": "spreads", "TOTAL": "totals", "ML": "h2h"}[mkt]
            return {"market": mkt, "selection": r.home_team if s == "H" else r.away_team if s == "A" else s,
                    "line": line, "odds": float(price), "book": book,
                    "edge": f[0] * (price - 1) - f[2], "model_prob": ex(f), "p_win": ex(f),
                    "edge_mkt": None if k is None else k[0] * (price - 1) - k[2], "p_win_mkt": None if k is None else ex(k),
                    "stale": _stale(upd, mk_key, book, sharp_bk.get(mk_key), pick_rules(cfg)),
                    "_upd": upd.get((mk_key, book))}

        best = choose_best([e for e in (evaluate(*o) for o in offers) if e], "nfl", cfg)
        # which Kalshi markets this game is, and which Polymarket event, for its closing prices (taken at kickoff:
        # never at an estimated one)
        if lv and lv.get("kalshi") and not ko_est:
            kalshi_rows.append({"sport": "nfl", "game_date": str(r.gameday)[:10], "home": r.home_team,
                                "away": r.away_team, "kickoff": str(ko), **lv["kalshi"]})
        if lv and lv.get("pm") and not ko_est:
            pm_rows.append({"sport": "nfl", "game_date": str(r.gameday)[:10], "home": r.home_team,
                            "away": r.away_team, "kickoff": str(ko), **lv["pm"]})
        if lv and not started and pd.isna(r.result):  # price log: every book's pre-game prices
            hrs = _hrs_to(ko)
            # (not the exchanges' mid prices: they're the reference itself, never graded or bet)
            for b in (set(lv["spreads"]) | set(lv["totals"]) | set(lv["h2h"])) - set(odds_api.REFS):
                allo = ([("SPREAD", s, v[0], v[1], b) for s, v in lv["spreads"].get(b, {}).items()] +
                        [("TOTAL", s, v[0], v[1], b) for s, v in lv["totals"].get(b, {}).items()] +
                        [("ML", s, None, v, b) for s, v in lv["h2h"].get(b, {}).items()])
                for o in allo:
                    e = evaluate(*o)
                    if e is None:
                        continue
                    rec = bool(best and not best.get("block") and e["book"] == best["book"] and e["market"] == best["market"]
                               and str(e["selection"]) == str(best["selection"]) and e["line"] == best["line"])
                    price_rows.append({"sport": "nfl", "comp": "NFL", "game_date": str(r.gameday)[:10],
                                       "home": r.home_team, "away": r.away_team, "market": e["market"],
                                       "selection": e["selection"], "line": e["line"], "odds": e["odds"], "book": b,
                                       "kickoff": str(ko), "hrs": hrs,
                                       "updated": None if e["_upd"] is None else str(e["_upd"]),
                                       "p_fair": e["p_win"], "p_mkt": e["p_win_mkt"], "edge": e["edge"],
                                       "edge_mkt": e["edge_mkt"], "rec": int(rec)})
        row = {"game": f"{r.away_team} @ {r.home_team}", "date": r.gameday,
               "QBs": f"{r.away_qb_name} / {r.home_qb_name}",
               "model": f"{r.home_team} {-mu:+.1f}", "market": f"{r.home_team} {-mkt_mu:+.1f}" if pd.notna(mkt_mu) else "",
               "inj pts": f"{inj_pts[1]:+.1f}/{inj_pts[0]:+.1f}", "model tot": round(tau, 1),
               "mkt tot": round(mkt_tau, 1) if pd.notna(mkt_tau) else "", "home win": f"{100 * hw / (hw + hl):.0f}%",
               "best bet": _describe(best)}
        if pd.notna(r.result):
            row["final"] = f"{int(r.away_score)}-{int(r.home_score)}"
        elif started:
            row["final"] = "in progress"
        elif best and not best.get("block"):
            units = units_for(best["model_prob"], best["odds"], cfg)
            cap = pick_rules(cfg).get("weather_max_units")
            if cap and best["market"] == "TOTAL" and k_adj:  # optional extra cap on weather-driven totals (off)
                units = min(units, float(cap))
            cands.append({**best, "sport": "nfl", "comp": "NFL", "game_date": str(r.gameday),
                          "home": r.home_team, "away": r.away_team, "fair_odds": 1 / max(best["model_prob"], 1e-9),
                          "stake": round(units * cfg.get("unit", 10), 2), "units": units, "source": "auto"})
        rows.append(row)
        if details is not None:
            details.append(_nfl_detail(m, r, lv, mu, tau, mkt_mu, mkt_tau, mu_b, tau_b, md, td, hw, pm, ml_ref,
                                       ih, ia, inj_pts, best, ko, started, cfg))
            details[-1]["kickoff_src"], details[-1]["kickoff_est"] = ko_src, ko_est
            details[-1]["ind"] = ind
            details[-1]["weather"] = {"roof": roof if isinstance(roof, str) else "retractable/unknown",
                                      "wind": wind, "temp": temp, "precip": precip, "snow": snow,
                                      "turf": bool(sit.get("turf")), "pts": 2 * m.weather_points(roof, wind)}
            details[-1]["tau_adj"] = float(t_adj)
            details[-1]["tau_bet"] = float(k_adj)  # the part that counted in the price check (0 = none)
            details[-1]["tau_wx"] = float(t_wx_all)  # rain + wind part from the forecast, counted or not
            details[-1]["wx_counted"] = bool(wx_counted)  # False: too far from kickoff for the forecast to count
            details[-1]["wx_hours"] = None if pr.get("weather_hours") is None else float(pr["weather_hours"])
            details[-1]["wx_min"] = max(wx_min, 0.5) if pr.get("weather_edges") else None
            add_view_probs(m, details[-1])
    _log_prices(price_rows, kalshi_rows, pm_rows)
    return pd.DataFrame(rows), cands, (season, wk)


def add_view_probs(m, d: dict) -> None:
    """For every book's spread and total, the cover / over chance under the model's OWN numbers (_model) and
    under the sharp market's (_mkt), next to the blended ones already stored. Used to pick the bet the model
    itself thinks is most likely and to explain each bet."""
    for key, mu_, tau_ in (("model", d.get("mu_model"), d.get("tau_model")),
                           ("mkt", d.get("mu_market"), d.get("tau_market"))):
        md_ = m.margin_dist(mu_) if mu_ is not None else None
        td_ = m.total_dist(tau_) if tau_ is not None else None
        for e in (d.get("books") or {}).values():
            s, t = e.get("spread"), e.get("total")
            if s and md_ is not None:
                hw_, hp_, _ = m.line_probs(md_, s["home_pt"], 1)
                aw_, ap_, _ = m.line_probs(md_, s["away_pt"], -1)
                s[f"home_cover_{key}"], s[f"away_cover_{key}"] = hw_, aw_
                s[f"home_push_{key}"], s[f"away_push_{key}"] = hp_, ap_
            if t and td_ is not None:
                ow, op_, _ = m.line_probs(td_, -t["pt"])
                uw, _, _ = m.line_probs(td_, t["pt"], -1)
                t[f"over_{key}"], t[f"under_{key}"], t[f"push_{key}"] = ow, uw, op_


def _nfl_detail(m, r, lv, mu, tau, mkt_mu, mkt_tau, mu_b, tau_b, md, td, hw, pm, ml_ref, ih, ia, inj_pts,
                best, ko, started, cfg):
    """Everything the game page shows: each book's numbers with the model's cover chance and EV."""
    from . import nfl_injuries as ni
    books = {}
    src = {}
    if lv:
        for b in set(lv["spreads"]) | set(lv["totals"]) | set(lv["h2h"]):
            src[b] = (lv["spreads"].get(b, {}), lv["totals"].get(b, {}), lv["h2h"].get(b, {}))
    elif pd.notna(r.spread_line):
        p = lambda x: O.parse_odds(x) if pd.notna(x) else 1.909
        src["consensus"] = ({"H": (-r.spread_line, p(r.home_spread_odds)), "A": (r.spread_line, p(r.away_spread_odds))},
                            {"OVER": (r.total_line, p(r.over_odds)), "UNDER": (r.total_line, p(r.under_odds))}
                            if pd.notna(r.total_line) else {},
                            {"H": p(r.home_moneyline), "A": p(r.away_moneyline)}
                            if pd.notna(r.home_moneyline) and pd.notna(r.away_moneyline) else {})
    for b, (sp, to, ml) in src.items():
        e = {}
        if "H" in sp and "A" in sp:
            hw_, hp_, hl_ = m.line_probs(md, sp["H"][0], 1)
            aw_, ap_, al_ = m.line_probs(md, sp["A"][0], -1)
            e["spread"] = {"home_pt": sp["H"][0], "home_price": sp["H"][1], "away_pt": sp["A"][0], "away_price": sp["A"][1],
                           "home_cover": hw_, "away_cover": aw_, "push": hp_,
                           "home_ev": hw_ * (sp["H"][1] - 1) - hl_, "away_ev": aw_ * (sp["A"][1] - 1) - al_}
        if "OVER" in to and "UNDER" in to:
            ow, op_, ol = m.line_probs(td, -to["OVER"][0])
            uw, up_, ul = m.line_probs(td, to["UNDER"][0], -1)
            e["total"] = {"pt": to["OVER"][0], "over_price": to["OVER"][1], "under_price": to["UNDER"][1],
                          "over": ow, "under": uw, "push": op_,
                          "over_ev": ow * (to["OVER"][1] - 1) - ol, "under_ev": uw * (to["UNDER"][1] - 1) - ul}
        if "H" in ml and "A" in ml:
            e["ml"] = {"home_price": ml["H"], "away_price": ml["A"],
                       "home_ev": hw * ml["H"] - 1, "away_ev": (1 - hw) * ml["A"] - 1}
        books[b] = e
    top = sorted(md.items(), key=lambda kv: -kv[1])[:8]
    inj = {}
    for team in (r.home_team, r.away_team):
        if team in ni.LIVE:
            inj[team] = ni.LIVE[team]
        elif ni.DETAIL is not None:
            d = ni.DETAIL[(ni.DETAIL["season"] == r.season) & (ni.DETAIL["week"] == r.week) & (ni.DETAIL["team"] == team)]
            inj[team] = d.rename(columns={"pos": "pos"}).to_dict("records")
        else:
            inj[team] = []
    qbv = lambda q: float(m.qb.get(q, 0.0)) if isinstance(q, str) else 0.0
    return {
        "sport": "nfl", "comp": "NFL", "home": r.home_team, "away": r.away_team, "date": pd.Timestamp(r.gameday),
        "kickoff": ko, "started": bool(started), "final": (f"{int(r.away_score)}-{int(r.home_score)}" if pd.notna(r.result) else None),
        "mu_model": float(mu), "tau_model": float(tau), "mu_market": float(mkt_mu) if pd.notna(mkt_mu) else None,
        "tau_market": float(mkt_tau) if pd.notna(mkt_tau) else None, "mu_fair": float(mu_b), "tau_fair": float(tau_b),
        "win_fair": float(hw), "win_model": float(pm), "win_market": float(ml_ref) if ml_ref is not None else None,
        "books": books, "top_margins": [(int(k), float(v)) for k, v in top],
        "qbs": {"home": (r.home_qb_name, qbv(r.home_qb_id)), "away": (r.away_qb_name, qbv(r.away_qb_id))},
        "injuries": inj, "inj_pts": {"home": float(inj_pts[0]), "away": float(inj_pts[1])},
        "rest": {"home": r.home_rest, "away": r.away_rest},
        "best": best, "pick": bool(best and not best.get("block") and not started and pd.isna(r.result)),
    }
