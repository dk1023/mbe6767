"""Model vs books vs what actually happened, for every finished game the model priced."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import db, odds as O

COMP_NAMES = {"NFL": "NFL", "EPL": "Premier League", "LALIGA": "La Liga", "SERIEA": "Serie A",
              "UCL": "Champions League", "UEL": "Europa League"}


def usd(x: float) -> str:
    """Signed dollars with the sign in front: '+$2.73', '-$0.35' (not '$-0.35')."""
    return f"{'-' if x < -0.004 else '+'}${abs(x):,.2f}"


def _side(home, away, m):
    if m is None or pd.isna(m):
        return "-"
    if abs(m) < 0.05:
        return "Pick'em"
    return f"{home if m > 0 else away} by {abs(m):.1f}"


def table() -> tuple[pd.DataFrame, dict]:
    """(rows for display, summary stats). Only games ESPN shows as final, predicted before kickoff."""
    p = db.pre_game(db.predictions())
    p = p[(p["state"] == "post") & p["home_score"].notna()]
    rows, nfl, soc = [], [], []
    for r in p.itertuples():
        hs, as_ = int(r.home_score), int(r.away_score)
        base = {"date": pd.Timestamp(r.game_date).strftime("%a %d %b"), "league": COMP_NAMES.get(r.comp, r.comp),
                "sport": r.sport}
        if r.sport == "nfl":
            actual = hs - as_
            me = abs(actual - r.model_margin)
            be = abs(actual - r.market_margin) if pd.notna(r.market_margin) else np.nan
            closer = ("Model" if me < be - 0.25 else "Books" if be < me - 0.25 else "Tie") if np.isfinite(be) else "-"
            lean, lean_res = "", ""
            if pd.notna(r.market_margin) and abs(r.model_margin - r.market_margin) >= 1.0:
                home_lean = r.model_margin > r.market_margin
                lean = f"{r.home if home_lean else r.away} vs line"
                cov = actual - r.market_margin
                lean_res = "push" if abs(cov) < 1e-9 else ("won" if (cov > 0) == home_lean else "lost")
            tot_res = ""
            if pd.notna(r.market_total) and abs(r.model_total - r.market_total) >= 1.5:
                over = r.model_total > r.market_total
                d = (hs + as_) - r.market_total
                tot_res = f"{'Over' if over else 'Under'}: " + ("push" if abs(d) < 1e-9 else "won" if (d > 0) == over else "lost")
            rows.append({**base, "match": f"{r.away} @ {r.home}", "final": f"{r.away} {as_} - {r.home} {hs}",
                         "result": _side(r.home, r.away, actual).replace(".0", ""),
                         "model said": _side(r.home, r.away, r.model_margin),
                         "books said": _side(r.home, r.away, r.market_margin),
                         "closer": closer, "model lean ATS": f"{lean} - {lean_res}" if lean else "no lean",
                         "model total lean": tot_res or "no lean"})
            nfl.append({"me": me, "be": be, "closer": closer, "lean": lean_res, "tot": tot_res.split(": ")[-1] if tot_res else ""})
        else:
            out = 0 if hs > as_ else 1 if hs == as_ else 2
            pm = [r.p_home, r.p_draw, r.p_away]
            pk = [r.m_home, r.m_draw, r.m_away]
            have_k = all(pd.notna(x) for x in pk)
            y = np.eye(3)[out]
            brier_m = float(np.sum((np.array(pm) - y) ** 2))
            brier_k = float(np.sum((np.array(pk, float) - y) ** 2)) if have_k else np.nan
            fav_hit = int(np.argmax(pm)) == out
            label = ["home win", "draw", "away win"][out]
            closer = ("Model" if pm[out] > pk[out] + 0.01 else "Books" if pk[out] > pm[out] + 0.01 else "Tie") if have_k else "-"
            rows.append({**base, "match": f"{r.home} v {r.away}", "final": f"{r.home} {hs} - {as_} {r.away}",
                         "result": label,
                         "model said": f"{pm[0]:.0%} / {pm[1]:.0%} / {pm[2]:.0%}",
                         "books said": f"{pk[0]:.0%} / {pk[1]:.0%} / {pk[2]:.0%}" if have_k else "-",
                         "closer": closer,
                         "model lean ATS": f"model gave the result {pm[out]:.0%}" + (f" vs books {pk[out]:.0%}" if have_k else ""),
                         "model total lean": (f"xG {r.xg_home:.1f}-{r.xg_away:.1f}" if pd.notna(r.xg_home) else "")})
            soc.append({"pm": pm[out], "pk": pk[out] if have_k else np.nan, "bm": brier_m, "bk": brier_k, "fav": fav_hit,
                        "closer": closer})
    stats = {}
    if nfl:
        n = pd.DataFrame(nfl)
        lw, ll = (n["lean"] == "won").sum(), (n["lean"] == "lost").sum()
        tw, tl = (n["tot"] == "won").sum(), (n["tot"] == "lost").sum()
        stats["nfl"] = {"games": len(n), "model_closer": int((n["closer"] == "Model").sum()),
                        "books_closer": int((n["closer"] == "Books").sum()),
                        "model_err": float(n["me"].mean()), "books_err": float(n["be"].mean()),
                        "lean_record": f"{lw}-{ll}", "total_record": f"{tw}-{tl}"}
    if soc:
        s = pd.DataFrame(soc)
        stats["soccer"] = {"games": len(s), "model_closer": int((s["closer"] == "Model").sum()),
                           "books_closer": int((s["closer"] == "Books").sum()),
                           "brier_model": float(s["bm"].mean()), "brier_books": float(s["bk"].mean()),
                           "fav_hit": float(s["fav"].mean())}
    out = pd.DataFrame(rows)
    return (out.iloc[::-1].reset_index(drop=True) if len(out) else out), stats


# ------------------------------------------------------------------ the model's prediction for a game
def _call(s: dict, exact: str) -> str:
    """The most common simulated outcome. In a dead heat (top two within 0.5% of the runs, which is simulation
    noise) the model's exact favourite decides, so noise can't flip a coin-flip game's call."""
    counts = {"H": s["home_wins"], "A": s["away_wins"]}
    if s["sport"] == "soccer":
        counts["D"] = s["ties"]
    top = sorted(counts.items(), key=lambda kv: -kv[1])
    if len(top) > 1 and top[0][1] - top[1][1] < 0.005 * s["n"] and exact in counts:
        return exact
    return top[0][0]


def predict_nfl(home, away, mu, tau, p_home=None, names=None, key: str = "") -> dict | None:
    """The model's call after simulating the game 10,000 times (simulate.nfl): the team that won most often,
    with the final score that came up most often among its wins. prob = its share of the 10,000."""
    if mu is None or tau is None or pd.isna(mu) or pd.isna(tau):
        return None
    from . import simulate
    nm = names or {}
    ph = None if p_home is None or pd.isna(p_home) else float(p_home)
    s = simulate.nfl(round(float(mu), 3), round(float(tau), 3), None if ph is None else round(ph, 4), f"{home}|{away}|{key}")
    res = _call(s, "H" if mu >= 0 else "A")
    winner = home if res == "H" else away
    m = s["mode_home"] if res == "H" else s["mode_away"]
    h, a = (m[0], m[1]) if m else (int(round((tau + mu) / 2)), int(round((tau - mu) / 2)))
    wins = s["home_wins"] if res == "H" else s["away_wins"]
    return {"winner": winner, "result": res, "score": (h, a), "prob": wins / s["n"], "sim": s,
            "text": f"{nm.get(winner, winner)} {max(h, a)}-{min(h, a)}"}


def _ok(x) -> bool:
    return x is not None and not pd.isna(x)


def blend_weights() -> tuple[float, float, float]:
    """Weight on the model when blended with the market (NFL spread, NFL total, soccer 1X2), from tuned.json:
    the mixes the prices use, chosen in the backtests."""
    from .slate import tuned
    t = tuned()
    return (t.get("nfl", {}).get("spread_blend_w", 0.1), t.get("nfl", {}).get("total_blend_w", 0.15),
            t.get("soccer", {}).get("blend_w", 0.05))


def blend_nfl(mu, tau, p, mk_mu, mk_tau, mk_p, tau_adj=None):
    """The model's margin, total and home win chance blended with the market's (each kept as is without one),
    plus the rain / wind / turf points the market under-prices on the total (situations.py).
    On 2,388 past games the blend was as accurate as the closing line and clearly better than the model alone."""
    ws, wt, _ = blend_weights()
    mu_b = ws * float(mu) + (1 - ws) * float(mk_mu) if _ok(mu) and _ok(mk_mu) else mu
    tau_b = wt * float(tau) + (1 - wt) * float(mk_tau) if _ok(tau) and _ok(mk_tau) else tau
    if _ok(tau_b) and _ok(tau_adj):
        tau_b = float(tau_b) + float(tau_adj)
    p_b = float(O.pool([float(p), 1 - float(p)], [float(mk_p), 1 - float(mk_p)], ws)[0]) if _ok(p) and _ok(mk_p) else p
    return mu_b, tau_b, p_b


def blend_soccer(p3, m3):
    """(home/draw/away chances blended with the market, target for the simulation or None without a market)."""
    if p3 is None or not all(_ok(x) for x in p3) or m3 is None or not all(_ok(x) for x in m3):
        return p3, None
    pb = O.pool([float(x) for x in p3], [float(x) for x in m3], blend_weights()[2])
    return [float(x) for x in pb], tuple(round(float(x), 4) for x in pb)


def predict_soccer(home, away, p3, xg, names=None, rho: float = -0.05, key: str = "",
                   target: tuple | None = None) -> dict | None:
    """The call after simulating the match 100,000 times from the model's expected goals (simulate.soccer), its
    results matched to `target` (the model + market blend) when given: the result that came up most often
    (home win / draw / away win) and its most common scoreline."""
    if p3 is None or any(x is None or pd.isna(x) for x in p3):
        return None
    nm = names or {}
    s = None
    if xg is not None and all(x is not None and pd.notna(x) for x in xg):
        from . import simulate
        s = simulate.soccer(round(float(xg[0]), 3), round(float(xg[1]), 3), rho, f"{home}|{away}|{key}", target=target)
    if s:
        res = _call(s, "HDA"[int(np.argmax(p3))])
        m = {"H": s["mode_home"], "D": s["mode_draw"], "A": s["mode_away"]}[res]
        hg, ag = (m[0], m[1]) if m else (None, None)
        prob = {"H": s["home_wins"], "D": s["ties"], "A": s["away_wins"]}[res] / s["n"]
    else:  # no expected goals: the model's most likely result, no scoreline
        res, hg, ag = "HDA"[int(np.argmax(p3))], None, None
        prob = float(max(p3))
    who = {"H": nm.get(home, home), "D": "Draw", "A": nm.get(away, away)}[res]
    sc = f" {hg}-{ag}" if hg is not None else ""
    if res == "A" and hg is not None:
        sc = f" {ag}-{hg}"  # winner's goals first
    return {"winner": {"H": home, "D": None, "A": away}[res], "result": res, "score": (hg, ag),
            "prob": prob, "sim": s, "text": f"{who}{sc}"}


def prediction_hit(pred: dict | None, hs, as_) -> bool | None:
    if pred is None or hs is None or as_ is None or pd.isna(hs) or pd.isna(as_):
        return None
    actual = "H" if hs > as_ else "A" if as_ > hs else "D"
    return pred["result"] == actual


# ------------------------------------------------------------------ the model's best bet on every game
KINDS = {"auto": ("rec", "RECOMMENDED"), "lean": ("lean", "LEAN"), "leastbad": ("neg", "LEAST-BAD")}
AWAY = ("away", "STAY AWAY")  # a lean / least-bad bet on a game the model and the market were far apart on
SPORTS = [("nfl", "NFL"), ("soccer", "Soccer")]


def _stay_away(r) -> bool:
    """STAY AWAY (picks.trap) from the stored pre-game prediction: a lean / least-bad bet on a game the model and
    the market were at least picks.TRAP_GAP apart on before kickoff."""
    from . import picks as PK
    if r.source not in ("lean", "leastbad"):
        return False
    g = (PK.model_market_gap("soccer", (r.p_home, r.p_draw, r.p_away), (r.m_home, r.m_draw, r.m_away))
         if r.sport == "soccer" else PK.model_market_gap("nfl", r.model_margin, r.market_margin))
    return bool(g) and g[0] >= PK.TRAP_GAP.get(r.sport, np.inf) - 1e-9


def best_bets(with_preds: bool = True) -> pd.DataFrame:
    """One bet per game: the recommended bet if there was one, otherwise the tracked lean / least-bad bet.
    Adds u1 = profit if exactly 1 unit had been staked (won: odds - 1, lost: -1, push: 0), and stay_away (the
    game was a STAY AWAY: see picks.trap). with_preds=False skips re-simulating each game's prediction (the
    records alone: the bet sheets' label records)."""
    d = db.picks()
    if d.empty:
        return d
    d = d[d["source"].isin(list(KINDS)) & (d["market"] != "PROP")].copy()  # game bets (props: Pick tracker)
    d["prio"] = d["source"].map({"auto": 0, "lean": 1, "leastbad": 2})
    d = d.sort_values(["prio", "id"]).drop_duplicates(["sport", "game_date", "home", "away"], keep="first")
    d["u1"] = np.where(d["status"] == "won", d["odds"] - 1, np.where(d["status"] == "lost", -1.0, 0.0))
    p = db.pre_game(db.predictions())  # a prediction made after kickoff isn't a prediction
    cols = ["model_margin", "market_margin", "model_total", "market_total", "p_home", "p_draw", "p_away", "m_home",
            "m_draw", "m_away", "xg_home", "xg_away", "home_score", "away_score", "total_adj"]
    if len(p):
        d = d.merge(p[["sport", "home", "away", "game_date", "kickoff", *cols]],
                    on=["sport", "home", "away", "game_date"], how="left")
    else:
        for c in cols:
            d[c] = np.nan
    d = d.sort_values(["game_date", "id"]).reset_index(drop=True)
    d["stay_away"] = np.array([_stay_away(r) for r in d.itertuples()], dtype=bool)
    if not with_preds:
        return d
    preds, hits, mhits = [], [], []
    for r in d.itertuples():
        hs, as_ = r.home_score, r.away_score
        if (pd.isna(hs) or pd.isna(as_)) and isinstance(r.score, str):  # fall back to the graded score text
            hs, as_ = _parse_score(r.sport, r.score)
        graded = r.status in ("won", "lost", "push")
        pr = row_prediction(r)
        preds.append(pr)
        hits.append(prediction_hit(pr, hs, as_) if graded else None)
        mhits.append(prediction_hit(row_prediction(r, blend=False), hs, as_) if graded else None)
    d["pred"], d["pred_hit"], d["pred_model_hit"] = preds, hits, mhits
    return d


# ------------------------------------------------------------------ betting the prediction itself
PRED_MARKETS = {"nfl": (("ML", "Winner (moneyline)"), ("SPREAD", "Spread side"), ("TOTAL", "Total side")),
                "soccer": (("1X2", "Result"), ("OU25", "Over/under 2.5 goals"))}  # OU25: the 2.5 line only
# the same bets over past seasons, at the closing price (walk-forward backtests, Nov 2026)
PRED_BACKTEST = {"ML": "2018-26: right 66.4% of 2,390, -3.6% at the closing moneyline",
                 "SPREAD": "2018-26: 50.0% of 2,341 at -110, -4.5%",
                 "TOTAL": "2018-26: 51.2% of 2,377 at -110, -2.3%",
                 "1X2": "2024-26: right 54.3% of 2,609, +1.4% at Pinnacle's close (DraftKings pays less)",
                 "OU25": ""}


def _pred_bet_text(r) -> str:
    """Short form of a prediction bet for the Results table: 'LV +6.5 (-113)', 'U 37.5 (-118)', 'CLE ML (-265)'."""
    from .odds import to_american
    p = to_american(r.odds) if pd.notna(r.odds) and r.odds > 1 else "-"
    if r.market == "ML":
        return f"{r.selection} ML ({p})"
    if r.market == "SPREAD":
        return f"{r.selection} {float(r.line):+g} ({p})"
    if r.market in ("TOTAL", "OU25"):
        return f"{'O' if str(r.selection) == 'OVER' else 'U'} {float(r.line):g} ({p})"
    who = {"H": r.home, "D": "Draw", "A": r.away}.get(str(r.selection), str(r.selection))
    return f"{who} ({p})"


def final_scores() -> dict:
    """(sport, game_date, home, away) -> (home score, away score) for finished games: the stored result, else the
    score the game's tracked bet was graded on."""
    out = {}
    p = db.predictions()
    p = p[(p["state"] == "post") & p["home_score"].notna() & p["away_score"].notna()]
    for r in p.itertuples():
        out[(r.sport, r.game_date, r.home, r.away)] = (int(r.home_score), int(r.away_score))
    k = db.picks()
    if len(k):
        for r in k[k["status"].isin(["won", "lost", "push"]) & (k["market"] != "PROP")].itertuples():
            key = (r.sport, r.game_date, r.home, r.away)
            if key not in out and isinstance(r.score, str):
                hs, as_ = _parse_score(r.sport, r.score)
                if hs is not None:
                    out[key] = (hs, as_)
    return out


def prediction_bets() -> pd.DataFrame:
    """Betting the prediction itself, on every finished game in the price log: in each market, the side the
    prediction (model + market blend) rates better than even, at DraftKings' last price before kickoff. NFL: the
    winner on the moneyline, the spread side, the total side; soccer: the result, over/under 2.5 goals. Built
    only from chances and prices logged before kickoff. u1 = profit on 1 unit; kclv = vs the exchanges' closing
    prices."""
    from . import picks as PK
    with db.connect() as con:
        o = pd.read_sql_query("SELECT snap_at, sport, comp, game_date, home, away, market, selection, line, odds, "
                              "p_fair, kclv FROM odds WHERE book='draftkings' AND hrs > 0 AND p_fair IS NOT NULL", con)
    if o.empty:
        return o
    o = o[(o["market"] != "OU25") | o["line"].isna() | (o["line"].round(2) == 2.5)]  # the 2.5 goal line only
    g = ["sport", "game_date", "home", "away", "market"]
    # Only changed prices are logged, so a market's last snapshot often has one side only (that used to pick a
    # 13.0 draw as 'the side the prediction favours'). Each side's own last price, at the market's last line
    # (spreads read from the home side), then the side the prediction favours.
    o["hl"] = np.where((o["market"] == "SPREAD") & (o["selection"] != o["home"]), -o["line"], o["line"])
    o["hl"] = o["hl"].fillna(-999.0).round(2)
    o = o.sort_values("snap_at")
    o = o[o["hl"] == o.groupby(g)["hl"].transform("last")]
    o = o.groupby(g + ["selection"]).tail(1)
    o = o.sort_values("p_fair").groupby(g).tail(1)
    sc = final_scores()
    rows = []
    for r in o.itertuples():
        s = sc.get((r.sport, r.game_date, r.home, r.away))
        if s is None:
            continue
        side = ("H" if r.selection == r.home else "A") if r.market in ("ML", "SPREAD") else str(r.selection)
        st = PK.grade_simple(r.market, side, r.line, *s)
        rows.append({"sport": r.sport, "comp": r.comp, "game_date": r.game_date, "home": r.home, "away": r.away,
                     "market": r.market, "selection": r.selection, "line": r.line, "odds": float(r.odds),
                     "p_fair": float(r.p_fair), "status": st, "kclv": r.kclv,
                     "u1": float(r.odds) - 1 if st == "won" else -1.0 if st == "lost" else 0.0})
    return pd.DataFrame(rows)


def _parse_score(sport, s):
    import re
    nums = [int(x) for x in re.findall(r"\d+", s or "")]
    if len(nums) < 2:
        return None, None
    return (nums[1], nums[0]) if sport == "nfl" else (nums[0], nums[1])  # NFL text is 'AWAY a - HOME h'


def row_prediction(r, blend: bool = True) -> dict | None:
    """A stored game's prediction: the model blended with the market it saw before the game (the headline call),
    or the model alone (blend=False). Same numbers and simulations as the game page."""
    key = str(r.game_date)
    if r.sport == "nfl":
        mu, tau, p = r.model_margin, r.model_total, r.p_home
        if blend:
            mu, tau, p = blend_nfl(mu, tau, p, r.market_margin, getattr(r, "market_total", None), r.m_home,
                                   getattr(r, "total_adj", None))
        return predict_nfl(r.home, r.away, mu, tau, p, key=key)
    p3, target = [r.p_home, r.p_draw, r.p_away], None
    if blend:
        p3, target = blend_soccer(p3, [r.m_home, r.m_draw, r.m_away])
    return predict_soccer(r.home, r.away, p3, [r.xg_home, r.xg_away], key=key, target=target)


def pred_record(d: pd.DataFrame, col: str = "pred_hit") -> dict:
    h = [x for x in d[col] if x is not None] if len(d) and col in d else []
    w = sum(1 for x in h if x)
    return {"w": w, "l": len(h) - w, "n": len(h), "pct": w / len(h) if h else None}


def bet_record(d: pd.DataFrame) -> dict:
    s = d[d["status"].isin(["won", "lost", "push"])] if len(d) else d
    w, l, pu = (int((s["status"] == x).sum()) for x in ("won", "lost", "push")) if len(s) else (0, 0, 0)
    u = float(s["u1"].sum()) if len(s) else 0.0
    return {"w": w, "l": l, "p": pu, "n": len(s), "units": u, "roi": u / len(s) if len(s) else None,
            "hit": w / (w + l) if (w + l) else None,
            "open": int((d["status"] == "open").sum()) if len(d) else 0}


def _rec_txt(r):
    return f"{r['w']}-{r['l']}" + (f"-{r['p']}" if r["p"] else "")


def _said(r) -> tuple[str, str]:
    if r.sport == "nfl":
        return _side(r.home, r.away, r.model_margin), _side(r.home, r.away, r.market_margin)
    pm = [r.p_home, r.p_draw, r.p_away]
    pk = [r.m_home, r.m_draw, r.m_away]
    f = lambda v: f"{v[0]:.0%} / {v[1]:.0%} / {v[2]:.0%}" if all(pd.notna(x) for x in v) else "-"
    return f(pm), f(pk)


def view(unit: float = 10.0, limit: int = 200):
    """The Results page: record up top, then a section per sport with every graded best bet
    (green = hit, red = miss) and the running total if 1 unit had gone on each. STAY AWAY games count as not
    bet: they're in no record or profit total, only in 'Saved by staying away' (what betting them would have done)."""
    from htmltools import tags
    from . import engine
    from .odds import to_american
    d = best_bets()
    if d.empty or not d["status"].isin(["won", "lost", "push"]).any():
        return tags.div("No graded bets yet. After games finish, press Update scores (free).", class_="empty")
    amer = lambda x: to_american(x) if pd.notna(x) and x > 1 else "-"

    def kpi(k, v, sub, tone=None):
        return tags.div(tags.div(k, class_="k"), tags.div(v, class_="v"), tags.div(sub, class_="s"),
                        class_=f"rkpi {tone}" if tone else "rkpi")

    def money(r):
        return f"{r['units']:+.2f}u ({usd(r['units'] * unit)})"

    def skipped_txt(r) -> str:
        """What leaving the stay-away games alone did: 'skipping saved 5.60u' (or cost)."""
        s = -r["units"]
        return f"skipping {'saved' if s >= 0 else 'cost'} {abs(s):.2f}u ({usd(abs(s) * unit)})"

    bet = d[~d["stay_away"]]  # stay-away games were never bet: left out of every record and profit total
    tot = bet_record(bet)
    sk = bet_record(d[d["stay_away"]])  # ...and shown only as what betting them would have done
    ptot = pred_record(d)  # predictions aren't bets: every game counts
    pmod = pred_record(d, "pred_model_hit")
    rec = bet_record(d[d["source"] == "auto"])
    top = tags.div(
        tags.div(tags.h4("How the bets did"),
                 tags.div("Recommended bets are the ones worth money: a price at DraftKings, Kalshi or Polymarket "
                          "beats the sharp price (the exchanges' mid prices, no vig; an exchange's own price is checked "
                          "against the other venues) by your minimum edge. Every other game shows the model's lean or "
                          "least-bad bet, which "
                          "aren't expected to profit. STAY AWAY marks the ones where the model and the market were far "
                          "apart before the game: those count as not bet, so they're in no record or profit here; "
                          "'Saved by staying away' shows what betting them would have done (games before Dec 10 2026, "
                          "when the label began, are marked by the same rule from their pre-game numbers). Profit "
                          "assumes exactly 1 unit on every bet. The prediction column "
                          "is OddSea's call on who wins (soccer: home win / draw / away win): the model blended with "
                          "the market it saw before the game, about 90% market, which matched the books' closing line "
                          "on 5,000 past games. 'Model alone' is the model's own call. Only predictions made before "
                          "kickoff count. Player props have their own record in the Pick tracker.", class_="note"),
                 class_="rhead"),
        tags.div(kpi("Recommended game bets", _rec_txt(rec) if rec["n"] else "-",
                     (f"{money(rec)} at 1u each" + (f" · {rec['open']} open" if rec["open"] else "")) if rec["n"]
                     else f"{rec['open']} open, none graded yet",
                     tone=("pos" if rec["units"] >= 0 else "neg") if rec["n"] else None),
                 kpi("Every bet (incl. leans & least-bad)", _rec_txt(tot),
                     f"{tot['hit']:.1%} hit · {tot['open']} still open" if tot["hit"] is not None else f"{tot['open']} open"),
                 kpi("1 unit on every bet", money(tot), f"ROI {O.spct(tot['roi'])} on {tot['n']} bets" if tot["roi"] is not None else "",
                     tone=("pos" if tot["units"] >= 0 else "neg") if tot["n"] else None),
                 kpi("Saved by staying away", f"{-sk['units']:+.2f}u ({usd(-sk['units'] * unit)})" if sk["n"] else "-",
                     (f"not bet: {_rec_txt(sk)} on {sk['n']} games" if sk["n"] else "")
                     + (" · " if sk["n"] and sk["open"] else "") + (f"{sk['open']} to come" if sk["open"] else ""),
                     tone=("pos" if sk["units"] <= 0 else "neg") if sk["n"] else None)
                 if sk["n"] or sk["open"] else None,
                 kpi("Predictions right", f"{ptot['w']}-{ptot['l']}" if ptot["n"] else "-",
                     (f"{ptot['pct']:.0%} called the result" if ptot["pct"] is not None else "")
                     + (f" · model alone {pmod['w']}-{pmod['l']}" if pmod["n"] else "")),
                 *[kpi(lbl, _rec_txt(r), f"{money(r)}") for sp, lbl in SPORTS
                   for r in [bet_record(bet[bet["sport"] == sp])] if r["n"]],
                 class_="rkpis"))
    sections = [top]
    pb = prediction_bets()
    pbets = {}  # game -> [(short text, status)] for the per-game line
    if len(pb):
        cards = []
        for sp, label in SPORTS:
            for mk, mlabel in PRED_MARKETS[sp]:
                x = pb[(pb["sport"] == sp) & (pb["market"] == mk)]
                if x.empty:
                    continue
                w, l, pu = (int((x["status"] == s).sum()) for s in ("won", "lost", "push"))
                u = float(x["u1"].sum())
                kc = x["kclv"].dropna()
                sub = f"{u:+.2f}u ({usd(u * unit)}) · ROI {O.spct(u / len(x))}" + (
                    f" · vs the exchanges' close {O.spct(kc.mean())}" if len(kc) else "")
                past = PRED_BACKTEST.get(mk)
                cards.append(tags.div(tags.div(f"{label}: {mlabel}", class_="k"),
                                      tags.div(f"{w}-{l}" + (f"-{pu}" if pu else ""), class_="v"),
                                      tags.div(sub, class_="s"),
                                      tags.div(f"Past seasons {past}", class_="s") if past else None,
                                      class_=f"rkpi {'pos' if u >= 0 else 'neg'}"))
        order = {"ML": 0, "1X2": 0, "SPREAD": 1, "TOTAL": 2, "OU25": 2}
        for r in pb.assign(_o=pb["market"].map(order)).sort_values("_o").itertuples():
            pbets.setdefault((r.sport, r.game_date, r.home, r.away), []).append((_pred_bet_text(r), r.status))
        sections.append(tags.div(
            tags.div(tags.h4("If you bet the prediction"),
                     tags.div("The bet the prediction points to in each market (the side it gives better than even: "
                              "the winner, the spread side, the total side), at DraftKings' last price before kickoff, "
                              "1 unit each. Picking the likelier side isn't the same as beating the price: a side the "
                              "prediction gives 52% at -113 (needs 53.1%) still loses money over time, even when it "
                              "wins. 'Past seasons' is the long-run test; the live record here is only weeks old.",
                              class_="note"), class_="rhead"),
            tags.div(*cards, class_="rkpis"), class_="rsec"))
    for sp, label in SPORTS:
        x = d[d["sport"] == sp]
        if x.empty:
            continue
        r = bet_record(x[~x["stay_away"]])  # stay-away games were never bet
        kinds = []
        for src, (cls, lab) in KINDS.items():
            kr = bet_record(x[x["source"].eq(src) & ~x["stay_away"]])
            if kr["n"] or kr["open"]:
                kinds.append(tags.div(tags.span(lab, class_=f"kchip {cls}"),
                                      tags.b(f" {_rec_txt(kr)}" if kr["n"] else " -"),
                                      tags.span(f"  {kr['units']:+.2f}u" if kr["n"] else f"  {kr['open']} open",
                                                class_="ku"), class_="kindrow"))
        ks = bet_record(x[x["stay_away"]])  # what the skipped bets would have done
        if ks["n"] or ks["open"]:
            kinds.append(tags.div(tags.span(AWAY[1], class_=f"kchip {AWAY[0]}"),
                                  tags.b(f" {_rec_txt(ks)}" if ks["n"] else " -"),
                                  tags.span("  not bet" + (f" · {skipped_txt(ks)}" if ks["n"] else "")
                                            + (f" · {ks['open']} to come" if ks["open"] else ""), class_="ku"),
                                  class_="kindrow"))
        g = x[x["status"].isin(["won", "lost", "push"])].copy()
        g["run"] = g["u1"].where(~g["stay_away"], 0.0).cumsum()  # a skipped game leaves the running total alone
        rows = []
        for t in g.iloc[::-1].head(limit).itertuples():
            skip = bool(t.stay_away)
            cls, lab = AWAY if skip else KINDS[t.source]
            res = {"won": "HIT", "lost": "MISS", "push": "PUSH"}[t.status]
            ms, bs = _said(t)
            pr = t.pred
            mark = "" if t.pred_hit is None else (" ✓" if t.pred_hit else " ✗")
            pb_ = pbets.get((t.sport, t.game_date, t.home, t.away)) or []
            pcell = tags.td(tags.span((pr["text"] if pr else ms) + mark,
                                      class_="pok" if t.pred_hit else "pbad" if t.pred_hit is False else ""),
                            tags.small((f"{pr['prob']:.0%} · " if pr and pr.get("prob") is not None else "") + f"books {bs}"),
                            tags.small("Its bets: " + " · ".join(
                                f"{txt} {'✓' if st == 'won' else '✗' if st == 'lost' else '(push)'}" for txt, st in pb_))
                            if pb_ else None)
            match = f"{t.away} @ {t.home}" if sp == "nfl" else f"{t.home} v {t.away}"
            rows.append(tags.tr(
                tags.td(pd.Timestamp(t.game_date).strftime("%a %d %b")),
                tags.td(match, tags.small(COMP_NAMES.get(t.comp, t.comp)) if sp == "soccer" else None),
                tags.td(t.score or ""),
                tags.td(tags.span(lab, class_=f"kchip {cls}"), " ",
                        tags.b(f"{engine.describe_bet(t._asdict())} {amer(t.odds)}"),
                        tags.small(f"edge {O.spct(t.edge)}" if pd.notna(t.edge) else "")),
                tags.td(tags.span("NOT BET", class_="res skip"),
                        tags.small(f"would have {dict(won='hit', lost='missed', push='pushed')[t.status]}")) if skip
                else tags.td(tags.span(res, class_=f"res {t.status}")),
                tags.td("-", tags.small(f"{t.u1:+.2f}u if bet")) if skip else tags.td(f"{t.u1:+.2f}u"),
                tags.td(f"{t.run:+.2f}u"),
                pcell,
                class_="rrow skipped" if skip else f"rrow {t.status}"))
        pr_ = pred_record(x)
        sections.append(tags.div(
            tags.div(tags.h4(label), tags.div(
                tags.span(f"{_rec_txt(r)}", class_="big"),
                tags.span(f"{r['hit']:.1%} hit" if r["hit"] is not None else ""),
                tags.span(f"1u each: {money(r)}", class_="pos" if r["units"] >= 0 else "neg"),
                tags.span(f"predictions {pr_['w']}-{pr_['l']}" if pr_["n"] else ""),
                tags.span(f"{r['open']} open" if r["open"] else ""), class_="srec"), class_="shead"),
            tags.div(*kinds, class_="kinds"),
            tags.div(tags.table(tags.thead(tags.tr(*[tags.th(h) for h in
                                                     ["Date", "Game", "Final", "Best bet", "Result", "1u P/L",
                                                      "Running", "Prediction"]])),
                                tags.tbody(*rows), class_="bk rtable"), class_="sect") if rows else
            tags.div("Nothing graded yet.", class_="note"),
            class_="rsec"))
    return tags.div(*sections)


# Styles for this page live in theme.py (shared by the app and the phone page).


def summary_lines(stats: dict) -> list[tuple[str, str]]:
    """(label, value) pairs for the KPI boxes."""
    out = []
    if "nfl" in stats:
        s = stats["nfl"]
        out += [("NFL: closer to the final margin", f"Model {s['model_closer']} - Books {s['books_closer']}"),
                ("NFL: avg miss (points)", f"Model {s['model_err']:.1f} - Books {s['books_err']:.1f}"),
                ("NFL: model leans vs the line", f"Spread {s['lean_record']}  |  Total {s['total_record']}")]
    if "soccer" in stats:
        s = stats["soccer"]
        out += [("Soccer: more weight on the actual result", f"Model {s['model_closer']} - Books {s['books_closer']}"),
                ("Soccer: Brier score (lower is better)", f"Model {s['brier_model']:.3f} - Books {s['brier_books']:.3f}"),
                ("Soccer: model favourite won", f"{s['fav_hit']:.0%} of {s['games']}")]
    return out
