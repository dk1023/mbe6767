"""Walk-forward evaluation of every forecast stream on identical games, with paired, week-clustered bootstrap CIs.

    python -m betmodel evaluate [--out DIR] [--soccer-start 2025-08-15] [--nfl-seasons 2023,2024,2025,2026]

Streams (each model is refit weekly on results before that week, the way the live model is refit):
  soccer  oddsea        shipped settings (tuned.json). Its ratings are fitted on past CLOSING prices
                        (market_weight), so it is a market-informed model, not an independent one.
          independent   the same Dixon-Coles model with market_weight=0: fitted on goals and shots only.
          elo           market-free Elo baseline (betmodel/elo.py).
          market_early  football-data's pre-closing prices (Pinnacle, else Betfair, else average), collected
                        about 1-2 days before kick-off; the exact collection time is not recorded.
          market_close  closing prices (Pinnacle, else Betfair, else average).
          blend         the shipped log pool: blend_w on oddsea, the rest on market_early.
  nfl     oddsea        shipped settings: the rating target mixes results, EPA and closing lines (w_market).
          independent   w_market=0: results and EPA only.
          elo           Elo baseline.
          blend         shipped spread/total blend weights applied to the CLOSING line (the best case for it).
          market_close  closing spread / total / moneyline (the free history has no earlier NFL prices).

Fixed horizons (24h / 6h / 1h) are not in the free history and are reported as unavailable. The forecast ledger
(betmodel/ledger.py) records them from its start date; games after that date are the untouched holdout.
Nothing here is a betting result: these are forecast-accuracy scores.
"""
from __future__ import annotations

import hashlib
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import elo as E
from . import odds as O

SEED = 20261228
NB = 2000
OUTCOMES = ("home", "draw", "away")


def tuned() -> dict:
    return json.loads(Path(__file__).with_name("tuned.json").read_text())


def frame_hash(df: pd.DataFrame) -> str:
    return hashlib.sha256(df.to_csv(index=False).encode()).hexdigest()[:12]


def devig_rows(Q: np.ndarray) -> np.ndarray:
    Q = np.asarray(Q, float)
    out = np.full(Q.shape, np.nan)
    ok = np.all(np.isfinite(Q), axis=1) & np.all(Q > 1.0, axis=1)
    if ok.any():
        out[ok] = np.array([O.devig(r, "shin") for r in Q[ok]])
    return out


# ------------------------------------------------------------------------------------------- scoring rules
def logloss_rows(P: np.ndarray, y: np.ndarray) -> np.ndarray:
    return -np.log(np.clip(P[np.arange(len(y)), y], 1e-12, 1.0))


def brier_rows(P: np.ndarray, y: np.ndarray) -> np.ndarray:
    Y = np.zeros_like(P)
    Y[np.arange(len(y)), y] = 1.0
    return ((P - Y) ** 2).sum(axis=1)


def binary_rows(p: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    p = np.clip(np.asarray(p, float), 1e-12, 1 - 1e-12)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p)), (p - y) ** 2


def calibration(p: np.ndarray, hit: np.ndarray, bins: int = 10) -> dict:
    """Equal-width bins: mean forecast vs observed rate, with counts, plus the expected calibration error."""
    p, hit = np.asarray(p, float), np.asarray(hit, float)
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, bins - 1)
    rows, ece = [], 0.0
    for b in range(bins):
        m = idx == b
        if m.any():
            rows.append({"bin": f"{edges[b]:.1f}-{edges[b + 1]:.1f}", "n": int(m.sum()),
                         "forecast": float(p[m].mean()), "observed": float(hit[m].mean())})
            ece += m.sum() / len(p) * abs(p[m].mean() - hit[m].mean())
    return {"bins": rows, "ece": float(ece), "n": int(len(p))}


class Boot:
    """Week-clustered bootstrap over one fixed set of games: weeks resampled with replacement NB times.
    Games in a week share news, weather and market moves, so resampling single games would overstate certainty."""

    def __init__(self, weeks, nb: int = NB, seed: int = SEED):
        keys, self.inv = np.unique(np.asarray(weeks).astype(str), return_inverse=True)
        self.k = len(keys)
        rng = np.random.default_rng(seed)
        self.W = rng.multinomial(self.k, np.full(self.k, 1.0 / self.k), size=nb).astype(float)
        self.n_w = np.bincount(self.inv, minlength=self.k).astype(float)

    def reps(self, v) -> np.ndarray:
        s = np.bincount(self.inv, weights=np.asarray(v, float), minlength=self.k)
        return (self.W @ s) / np.maximum(self.W @ self.n_w, 1e-12)

    def mean(self, v) -> list:
        lo, hi = np.percentile(self.reps(v), [2.5, 97.5])
        return [float(np.mean(v)), float(lo), float(hi)]

    def diff(self, a, b) -> list:
        return self.mean(np.asarray(a, float) - np.asarray(b, float))

    def rmse_diff(self, ea, eb) -> list:
        ea2, eb2 = np.asarray(ea, float) ** 2, np.asarray(eb, float) ** 2
        r = np.sqrt(self.reps(ea2)) - np.sqrt(self.reps(eb2))
        lo, hi = np.percentile(r, [2.5, 97.5])
        return [float(np.sqrt(ea2.mean()) - np.sqrt(eb2.mean())), float(lo), float(hi)]


def verdict(ci: list) -> str:
    """For 'stream minus benchmark' on a lower-is-better score."""
    _, lo, hi = ci
    return "better" if hi < 0 else "worse" if lo > 0 else "no clear difference"


# --------------------------------------------------------------------------------------------------- soccer
def soccer(df: pd.DataFrame, start: str, end: str | None = None, nb: int = NB, verbose: bool = True) -> tuple[dict, pd.DataFrame]:
    from . import backtest_soccer as BS
    from .soccer import SoccerParams, implied_rates

    cfg = tuned().get("soccer", {})
    base, w_blend = cfg.get("params", {}), float(cfg.get("blend_w", 0.05))
    runs, secs = {}, {}
    for name, over in (("oddsea", {}), ("independent", {"market_weight": 0.0})):
        t0 = time.time()
        runs[name] = BS.walk_forward(df, start, end, SoccerParams(**{**base, **over}), verbose=verbose)
        secs[name] = round(time.time() - t0, 1)
    key = ["date", "comp", "home", "away"]
    m = runs["oddsea"].merge(runs["independent"][key + ["pH", "pD", "pA", "lh", "la", "pO25"]], on=key,
                             how="inner", suffixes=("", "_ind"))
    m = m.merge(E.soccer_walk(df, start, end, comps=BS.EVAL_COMPS), on=key, how="left")
    m["y"] = np.where(m.hg > m.ag, 0, np.where(m.hg == m.ag, 1, 2))
    m["week"] = pd.to_datetime(m.date).dt.to_period("W").astype(str)
    P = {"oddsea": m[["pH", "pD", "pA"]].to_numpy(float),
         "independent": m[["pH_ind", "pD_ind", "pA_ind"]].to_numpy(float),
         "elo": m[["pH_elo", "pD_elo", "pA_elo"]].to_numpy(float),
         "market_early": devig_rows(m[["oH", "oD", "oA"]].to_numpy(float)),
         "market_close": devig_rows(m[["cH", "cD", "cA"]].to_numpy(float))}
    P["blend"] = np.where(np.isfinite(P["market_early"]).all(1, keepdims=True),
                          O.pool(P["oddsea"], np.nan_to_num(P["market_early"], nan=1 / 3), w_blend), np.nan)
    for s, X in P.items():
        m[[f"{s}_{o}" for o in OUTCOMES]] = X
    res: dict = {"start": str(start), "end": str(end or m.date.max().date()), "runtime_s": secs,
                 "blend_w": w_blend, "params_oddsea": base, "n_matches": int(len(m)),
                 "coverage": {s: float(np.isfinite(X).all(1).mean()) for s, X in P.items()}}

    dom = (~m.comp.isin(list(E.UEFA))).to_numpy() & np.all([np.isfinite(X).all(1) for X in P.values()], axis=0)
    d, y = m[dom], m.y.to_numpy()[dom]
    bt = Boot(d.week, nb)
    res["domestic"] = {"n": int(dom.sum()), "n_weeks": bt.k, "dates": [str(d.date.min().date()), str(d.date.max().date())],
                       "excluded_no_prices": int((~m.comp.isin(list(E.UEFA))).sum() - dom.sum())}
    ll = {s: logloss_rows(X[dom], y) for s, X in P.items()}
    br = {s: brier_rows(X[dom], y) for s, X in P.items()}
    tab = {}
    for s, X in P.items():
        hits = np.zeros_like(X[dom])
        hits[np.arange(len(y)), y] = 1
        tab[s] = {"logloss": bt.mean(ll[s]), "brier": bt.mean(br[s]),
                  "accuracy": float((X[dom].argmax(1) == y).mean()),
                  "calibration": calibration(X[dom].ravel(), hits.ravel())}
    res["domestic"]["streams"] = tab
    res["domestic"]["vs_close"] = {s: {"logloss": bt.diff(ll[s], ll["market_close"]), "brier": bt.diff(br[s], br["market_close"])}
                                   for s in P if s != "market_close"}
    res["domestic"]["vs_elo"] = {s: {"logloss": bt.diff(ll[s], ll["elo"]), "brier": bt.diff(br[s], br["elo"])}
                                 for s in P if s != "elo"}
    res["domestic"]["oddsea_minus_independent"] = {"logloss": bt.diff(ll["oddsea"], ll["independent"]),
                                                    "brier": bt.diff(br["oddsea"], br["independent"])}
    seg = {}
    for col in ("comp", "season"):
        seg[col] = {}
        for k, idx in d.groupby(col).indices.items():
            b2 = Boot(d.week.to_numpy()[idx], nb)
            seg[col][str(k)] = {"n": int(len(idx)), **{s: float(ll[s][idx].mean()) for s in P},
                                "oddsea_vs_close": b2.diff(ll["oddsea"][idx], ll["market_close"][idx]),
                                "independent_vs_close": b2.diff(ll["independent"][idx], ll["market_close"][idx]),
                                "independent_vs_elo": b2.diff(ll["independent"][idx], ll["elo"][idx])}
    res["domestic"]["segments"] = seg

    # over/under 2.5 goals
    q = devig_rows(d[["cO25", "cU25"]].to_numpy(float))[:, 0]
    ok = np.isfinite(q)
    yo = ((d.hg + d.ag) > 2.5).to_numpy(float)[ok]
    b3 = Boot(d.week.to_numpy()[ok], nb)
    ou = {"oddsea": d.pO25.to_numpy(float)[ok], "independent": d.pO25_ind.to_numpy(float)[ok], "market_close": q[ok]}
    oul = {s: binary_rows(p, yo)[0] for s, p in ou.items()}
    res["ou25"] = {"n": int(ok.sum()), **{s: {"logloss": b3.mean(v)} for s, v in oul.items()},
                   "vs_close": {s: b3.diff(oul[s], oul["market_close"]) for s in ("oddsea", "independent")}}

    # goals: totals and margins (market goals backed out of the closing 1X2 + 2.5 prices)
    mh, ma = implied_rates(d)
    tot, mar = (d.hg + d.ag).to_numpy(float), (d.hg - d.ag).to_numpy(float)
    gp = {"oddsea": (d.lh + d.la, d.lh - d.la), "independent": (d.lh_ind + d.la_ind, d.lh_ind - d.la_ind),
          "market_close": (mh + ma, mh - ma), "naive": (d.goals_base, None)}
    g = {}
    okg = np.isfinite(mh) & np.isfinite(d.goals_base.to_numpy(float))
    b4 = Boot(d.week.to_numpy()[okg], nb)
    for s, (pt, pm) in gp.items():
        et = (tot - np.asarray(pt, float))[okg]
        g[s] = {"total_mae": b4.mean(np.abs(et)), "total_rmse": float(np.sqrt((et ** 2).mean()))}
        if pm is not None:
            em = (mar - np.asarray(pm, float))[okg]
            g[s].update({"margin_mae": b4.mean(np.abs(em)), "margin_rmse": float(np.sqrt((em ** 2).mean()))})
    g["n"] = int(okg.sum())
    g["independent_vs_close_total_rmse"] = b4.rmse_diff((tot - np.asarray(gp["independent"][0], float))[okg],
                                                         (tot - np.asarray(gp["market_close"][0], float))[okg])
    g["independent_vs_naive_total_rmse"] = b4.rmse_diff((tot - np.asarray(gp["independent"][0], float))[okg],
                                                        (tot - d.goals_base.to_numpy(float))[okg])
    res["goals"] = g

    # UEFA: the feed has no prices, so models are compared with Elo only
    u = m.comp.isin(list(E.UEFA)).to_numpy() & np.all([np.isfinite(P[s]).all(1) for s in ("oddsea", "independent", "elo")], axis=0)
    if u.any():
        yu = m.y.to_numpy()[u]
        b5 = Boot(m.week.to_numpy()[u], nb)
        lu = {s: logloss_rows(P[s][u], yu) for s in ("oddsea", "independent", "elo")}
        res["uefa"] = {"n": int(u.sum()), **{s: b5.mean(v) for s, v in lu.items()},
                       "oddsea_vs_elo": b5.diff(lu["oddsea"], lu["elo"]),
                       "independent_vs_elo": b5.diff(lu["independent"], lu["elo"]),
                       "note": "no prices in the UEFA feed (fixturedownload.com): no market benchmark"}
    return res, m


# ------------------------------------------------------------------------------------------------------ NFL
def nfl(g: pd.DataFrame, seasons: list[int], nb: int = NB, verbose: bool = True) -> tuple[dict, pd.DataFrame]:
    from . import backtest_nfl as BN
    from .nfl import NFLParams

    cfg = tuned().get("nfl", {})
    base = cfg.get("params", {})
    ws, wt = float(cfg.get("spread_blend_w", 0.1)), float(cfg.get("total_blend_w", 0.15))
    runs, secs = {}, {}
    for name, over in (("oddsea", {}), ("independent", {"w_market": 0.0})):
        t0 = time.time()
        runs[name] = BN.walk_forward(g, seasons, NFLParams(**{**base, **over}), verbose=verbose)
        secs[name] = round(time.time() - t0, 1)
    m = runs["oddsea"].merge(runs["independent"][["game_id", "model_margin", "model_total", "p_home_ml"]],
                             on="game_id", how="inner", suffixes=("", "_ind"))
    m = m.merge(E.nfl_walk(g, seasons), on="game_id", how="left")
    m["week_key"] = m.season.astype(str) + "-" + m.week.astype(str)
    m["blend_margin"] = ws * m.model_margin + (1 - ws) * m.spread_line
    m["blend_total"] = wt * m.model_total + (1 - wt) * m.total_line
    res: dict = {"seasons": seasons, "runtime_s": secs, "params_oddsea": base, "spread_blend_w": ws,
                 "total_blend_w": wt, "n_games": int(len(m))}

    d = m.dropna(subset=["spread_line", "total_line", "margin_elo", "total_base"]).reset_index(drop=True)
    bt = Boot(d.week_key, nb)
    res["points"] = {"n": int(len(d)), "dates": [str(pd.Timestamp(d.date.min()).date()), str(pd.Timestamp(d.date.max()).date())]}
    mg = {"oddsea": d.model_margin, "independent": d.model_margin_ind, "elo": d.margin_elo, "blend": d.blend_margin,
          "market_close": d.spread_line}
    tt = {"oddsea": d.model_total, "independent": d.model_total_ind, "naive": d.total_base, "blend": d.blend_total,
          "market_close": d.total_line}
    em = {s: (d.result - v).to_numpy(float) for s, v in mg.items()}
    et = {s: (d.total - v).to_numpy(float) for s, v in tt.items()}
    res["points"]["margin"] = {s: {"mae": bt.mean(np.abs(e)), "rmse": float(np.sqrt((e ** 2).mean()))} for s, e in em.items()}
    res["points"]["total"] = {s: {"mae": bt.mean(np.abs(e)), "rmse": float(np.sqrt((e ** 2).mean()))} for s, e in et.items()}
    res["points"]["margin_rmse_vs_close"] = {s: bt.rmse_diff(em[s], em["market_close"]) for s in mg if s != "market_close"}
    res["points"]["margin_rmse_vs_elo"] = {s: bt.rmse_diff(em[s], em["elo"]) for s in mg if s != "elo"}
    res["points"]["total_rmse_vs_close"] = {s: bt.rmse_diff(et[s], et["market_close"]) for s in tt if s != "market_close"}
    res["points"]["total_rmse_vs_naive"] = {s: bt.rmse_diff(et[s], et["naive"]) for s in tt if s != "naive"}
    seg = {}
    for s_, idx in d.groupby("season").indices.items():
        b2 = Boot(d.week_key.to_numpy()[idx], nb)
        seg[str(s_)] = {"n": int(len(idx)),
                        **{f"margin_rmse_{s}": float(np.sqrt((em[s][idx] ** 2).mean())) for s in mg},
                        "oddsea_vs_close": b2.rmse_diff(em["oddsea"][idx], em["market_close"][idx]),
                        "independent_vs_close": b2.rmse_diff(em["independent"][idx], em["market_close"][idx]),
                        "independent_vs_elo": b2.rmse_diff(em["independent"][idx], em["elo"][idx])}
    res["points"]["by_season"] = seg

    # winner: moneyline-implied chance vs model chances (ties dropped)
    w = d.dropna(subset=["home_ml", "away_ml"])
    w = w[w.result != 0].reset_index(drop=True)
    pk = np.array([O.devig([O.parse_odds(h), O.parse_odds(a)], "shin")[0] for h, a in zip(w.home_ml, w.away_ml)])
    ok = np.isfinite(pk)
    w, pk = w[ok].reset_index(drop=True), pk[ok]
    yw = (w.result > 0).to_numpy(float)
    pw = {"oddsea": w.p_home_ml.to_numpy(float), "independent": w.p_home_ml_ind.to_numpy(float),
          "elo": w.p_home_elo.to_numpy(float), "market_close": pk}
    b3 = Boot(w.week_key, nb)
    ll = {s: binary_rows(p, yw)[0] for s, p in pw.items()}
    br = {s: binary_rows(p, yw)[1] for s, p in pw.items()}
    res["winner"] = {"n": int(len(w)),
                     "streams": {s: {"logloss": b3.mean(ll[s]), "brier": b3.mean(br[s]),
                                     "accuracy": float(((pw[s] > 0.5) == (yw > 0.5)).mean()),
                                     "calibration": calibration(pw[s], yw)} for s in pw},
                     "vs_close": {s: {"logloss": b3.diff(ll[s], ll["market_close"]), "brier": b3.diff(br[s], br["market_close"])}
                                  for s in pw if s != "market_close"},
                     "vs_elo": {s: {"logloss": b3.diff(ll[s], ll["elo"])} for s in pw if s != "elo"},
                     "oddsea_minus_independent": b3.diff(ll["oddsea"], ll["independent"])}
    return res, m


# ------------------------------------------------------------------------------------------------- report
def _ci(t: list, d: int = 4) -> str:
    return f"{t[0]:+.{d}f} [{t[1]:+.{d}f}, {t[2]:+.{d}f}]"


def _v(t: list, d: int = 4) -> str:
    return f"{t[0]:.{d}f} [{t[1]:.{d}f}, {t[2]:.{d}f}]"


SOCCER_ABOUT = {"oddsea": "shipped model; ratings fitted on past closing prices (market-informed)",
                "independent": "same model, goals + shots only (no market data)",
                "elo": "Elo baseline (results only)",
                "market_early": "pre-closing prices, ~1-2 days out (time not recorded)",
                "market_close": "closing prices",
                "blend": "shipped pool of oddsea + early prices"}
NFL_ABOUT = {"oddsea": "shipped model; target mixes results, EPA, closing lines",
             "independent": "same model, results + EPA only (no market data)",
             "elo": "Elo baseline (results only)", "naive": "average total of the past year",
             "blend": "shipped blend weights on the closing line (best case)",
             "market_close": "closing spread / total / moneyline"}


def report(meta: dict, rs: dict | None, rn: dict | None) -> str:
    L = ["# OddSea forecast evaluation", "",
         f"Generated {meta['generated_utc']} UTC from code `{meta['model_version']}` (python {meta['python']}, "
         f"pandas {meta['pandas']}, numpy {meta['numpy']}). Bootstrap: {meta['nb']} week-clustered resamples, seed {SEED}.",
         f"Reproduce: `{meta['command']}`", "",
         "## How to read this", "",
         "- Every model is refit each week using only results from before that week, the way the live model is refit. "
         "Elo ratings are frozen at the same points.",
         "- All streams in a table are scored on the same games. Differences are *stream minus benchmark*. For log-loss, "
         "Brier, MAE and RMSE lower is better, so a difference whose whole 95% interval is below zero means the stream beat "
         "the benchmark; above zero means it did worse; an interval that crosses zero means the data can't tell them apart.",
         "- **This is development data, not a holdout.** tuned.json was chosen on these same seasons (its own note: soccer "
         "2024-26, NFL 2019-26), so the shipped model's numbers here are optimistic. The untouched holdout is every game "
         "the forecast ledger records from its start date on.",
         "- These are forecast-accuracy scores, not betting results.", ""]
    L += ["## Forecast horizons", "",
          "| Horizon | Soccer | NFL |", "|---|---|---|",
          "| 24 h, 6 h, 1 h before kick-off | unavailable in the free history | unavailable |",
          "| ~1-2 days (football-data's collection time; exact time not recorded) | `market_early`, `blend` | unavailable |",
          "| Closing | `market_close` | `market_close` |",
          "| Model refit point | start of the forecast week | start of the game week |", "",
          "From the ledger's start date, every forecast is stored with its own timestamp, so 24 h / 6 h / 1 h / last "
          "pre-game comparisons become possible for live forecasts (`python -m betmodel ledger horizons`).", ""]
    if rs:
        dm = rs["domestic"]
        L += [f"## Soccer: home / draw / away, domestic leagues",
              "", f"{dm['n']} matches in {dm['n_weeks']} weeks, {dm['dates'][0]} to {dm['dates'][1]}, every stream "
              f"priced ({dm['excluded_no_prices']} domestic matches left out for missing prices). Walk-forward from "
              f"{rs['start']}; model runtimes {rs['runtime_s']} s.", "",
              "| Stream | What it is | Log-loss [95% CI] | Brier | Accuracy | Calibration error |", "|---|---|---|---|---|---|"]
        for s, t in dm["streams"].items():
            L.append(f"| `{s}` | {SOCCER_ABOUT[s]} | {_v(t['logloss'])} | {t['brier'][0]:.4f} | {t['accuracy']:.1%} | {t['calibration']['ece']:.3f} |")
        L += ["", "**Paired differences, stream minus closing prices** (lower is better)", "",
              "| Stream | Log-loss diff [95% CI] | Verdict | Brier diff [95% CI] | Verdict |", "|---|---|---|---|---|"]
        for s, t in dm["vs_close"].items():
            L.append(f"| `{s}` | {_ci(t['logloss'])} | {verdict(t['logloss'])} | {_ci(t['brier'])} | {verdict(t['brier'])} |")
        L += ["", "**Paired differences, stream minus Elo**", "", "| Stream | Log-loss diff [95% CI] | Verdict |", "|---|---|---|"]
        for s, t in dm["vs_elo"].items():
            L.append(f"| `{s}` | {_ci(t['logloss'])} | {verdict(t['logloss'])} |")
        omi = dm["oddsea_minus_independent"]["logloss"]
        L += ["", f"**Does fitting on past closing prices help?** oddsea minus independent, log-loss {_ci(omi)}: "
              f"{verdict(omi)} for oddsea.", "", "**By league and season** (log-loss; differences with 95% CI)", "",
              "| Segment | n | oddsea | independent | elo | close | oddsea - close | independent - close | independent - elo |",
              "|---|---|---|---|---|---|---|---|---|"]
        for col, segs in dm["segments"].items():
            for k, v in segs.items():
                L.append(f"| {k} | {v['n']} | {v['oddsea']:.4f} | {v['independent']:.4f} | {v['elo']:.4f} | "
                         f"{v['market_close']:.4f} | {_ci(v['oddsea_vs_close'])} | {_ci(v['independent_vs_close'])} | "
                         f"{_ci(v['independent_vs_elo'])} |")
        ou = rs["ou25"]
        L += ["", f"**Over/under 2.5 goals** ({ou['n']} matches): log-loss oddsea {_v(ou['oddsea']['logloss'])}, independent "
              f"{_v(ou['independent']['logloss'])}, close {_v(ou['market_close']['logloss'])}. Minus close: oddsea "
              f"{_ci(ou['vs_close']['oddsea'])} ({verdict(ou['vs_close']['oddsea'])}), independent "
              f"{_ci(ou['vs_close']['independent'])} ({verdict(ou['vs_close']['independent'])}).", ""]
        g = rs["goals"]
        L += [f"**Goals** ({g['n']} matches; market goals backed out of the closing 1X2 and 2.5 prices; naive = league "
              "average of the past year)", "", "| Stream | Total goals MAE | Total RMSE | Margin MAE | Margin RMSE |", "|---|---|---|---|---|"]
        for s in ("oddsea", "independent", "market_close", "naive"):
            t = g[s]
            mg_ = f"{_v(t['margin_mae'], 3)} | {t['margin_rmse']:.3f}" if "margin_mae" in t else "n/a | n/a"
            L.append(f"| `{s}` | {_v(t['total_mae'], 3)} | {t['total_rmse']:.3f} | {mg_} |")
        L += ["", f"Total-goals RMSE, independent minus close {_ci(g['independent_vs_close_total_rmse'], 3)} "
              f"({verdict(g['independent_vs_close_total_rmse'])}); independent minus naive "
              f"{_ci(g['independent_vs_naive_total_rmse'], 3)} ({verdict(g['independent_vs_naive_total_rmse'])}).", ""]
        if "uefa" in rs:
            u = rs["uefa"]
            L += [f"**UEFA** ({u['n']} matches; {u['note']}): log-loss oddsea {_v(u['oddsea'])}, independent "
                  f"{_v(u['independent'])}, elo {_v(u['elo'])}. Minus Elo: oddsea {_ci(u['oddsea_vs_elo'])} "
                  f"({verdict(u['oddsea_vs_elo'])}), independent {_ci(u['independent_vs_elo'])} ({verdict(u['independent_vs_elo'])}).", ""]
        L += ["**Calibration** (home, draw and away chances pooled: mean forecast -> observed rate, n)", ""]
        for s in ("oddsea", "independent", "elo", "market_close"):
            c = dm["streams"][s]["calibration"]
            L.append(f"- `{s}` (error {c['ece']:.3f}): " + "; ".join(
                f"{b['forecast']:.2f}->{b['observed']:.2f} ({b['n']})" for b in c["bins"]))
        L.append("")
    if rn:
        pt, wn = rn["points"], rn["winner"]
        L += ["## NFL", "", f"{pt['n']} games with closing lines, {pt['dates'][0]} to {pt['dates'][1]} (seasons "
              f"{', '.join(map(str, rn['seasons']))}); model runtimes {rn['runtime_s']} s.", "",
              "| Stream | What it is | Margin MAE [95% CI] | Margin RMSE | Total MAE [95% CI] | Total RMSE |", "|---|---|---|---|---|---|"]
        for s in ("oddsea", "independent", "elo", "naive", "blend", "market_close"):
            mm, tt = pt["margin"].get(s), pt["total"].get(s)
            ms = f"{_v(mm['mae'], 2)} | {mm['rmse']:.2f}" if mm else "n/a | n/a"
            ts = f"{_v(tt['mae'], 2)} | {tt['rmse']:.2f}" if tt else "n/a | n/a"
            L.append(f"| `{s}` | {NFL_ABOUT[s]} | {ms} | {ts} |")
        L += ["", "**Paired RMSE differences** (stream minus benchmark, points; lower is better)", "",
              "| Stream | Margin vs close | Verdict | Margin vs Elo | Verdict | Total vs close | Verdict |", "|---|---|---|---|---|---|---|"]
        for s in ("oddsea", "independent", "elo", "blend"):
            a = pt["margin_rmse_vs_close"].get(s)
            b = pt["margin_rmse_vs_elo"].get(s)
            c = pt["total_rmse_vs_close"].get(s)
            L.append(f"| `{s}` | {_ci(a, 2)} | {verdict(a)} | {_ci(b, 2) + ' | ' + verdict(b) if b else 'n/a | '} | "
                     f"{_ci(c, 2) + ' | ' + verdict(c) if c else 'n/a | '} |")
        L += ["", "**By season** (margin RMSE; differences with 95% CI)", "",
              "| Season | n | oddsea | independent | elo | close | oddsea - close | independent - close | independent - elo |",
              "|---|---|---|---|---|---|---|---|---|"]
        for k, v in pt["by_season"].items():
            L.append(f"| {k} | {v['n']} | {v['margin_rmse_oddsea']:.2f} | {v['margin_rmse_independent']:.2f} | "
                     f"{v['margin_rmse_elo']:.2f} | {v['margin_rmse_market_close']:.2f} | {_ci(v['oddsea_vs_close'], 2)} | "
                     f"{_ci(v['independent_vs_close'], 2)} | {_ci(v['independent_vs_elo'], 2)} |")
        L += ["", f"**Winner** ({wn['n']} games with closing moneylines, ties left out)", "",
              "| Stream | Log-loss [95% CI] | Brier | Accuracy | Calibration error | Log-loss minus close | Verdict |", "|---|---|---|---|---|---|---|"]
        for s, t in wn["streams"].items():
            vc = wn["vs_close"].get(s)
            L.append(f"| `{s}` | {_v(t['logloss'])} | {t['brier'][0]:.4f} | {t['accuracy']:.1%} | {t['calibration']['ece']:.3f} | "
                     f"{_ci(vc['logloss']) if vc else '-'} | {verdict(vc['logloss']) if vc else '-'} |")
        L += ["", f"Does fitting on closing lines help? oddsea minus independent, log-loss {_ci(wn['oddsea_minus_independent'])}: "
              f"{verdict(wn['oddsea_minus_independent'])} for oddsea.", ""]
    L += ["## Limits of this report", "",
          "- Development data (see above); the ledger period is the holdout.",
          "- Soccer prices are football-data.co.uk's (Pinnacle, else Betfair Exchange, else market average); its "
          "pre-closing prices are taken on a collection day, not at a fixed horizon. UEFA matches have no prices.",
          "- NFL history has closing lines only. Injury and quarterback inputs come from nflverse game records; whether "
          "every input was public before kick-off is not verified game by game.",
          "- The soccer models are refit at the start of each week, so midweek lineup news is not in these forecasts; "
          "the live model refits every run.", ""]
    return "\n".join(L)


def run(out: Path, soccer_start: str = "2025-08-15", soccer_end: str | None = None,
        nfl_seasons: tuple[int, ...] = (2023, 2024, 2025, 2026), nb: int = NB, only: str | None = None,
        offline: bool = False, command: str = "", verbose: bool = True) -> dict:
    from . import results

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    age = 1e9 if offline else None
    meta = {"generated_utc": pd.Timestamp.now("UTC").strftime("%Y-%m-%d %H:%M"), "model_version": results.model_version(),
            "python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__, "nb": nb,
            "command": command or "python -m betmodel evaluate", "offline": offline, "data": {}}
    rs = rn = None
    if only in (None, "soccer"):
        from . import data_soccer as ds
        df = ds.load_all(**({"max_age_h": age} if age else {}), verbose=verbose)
        meta["data"]["soccer"] = {"rows": int(len(df)), "sha256_12": frame_hash(df),
                                  "dates": [str(df.date.min().date()), str(df.date.max().date())]}
        rs, games = soccer(df, soccer_start, soccer_end, nb, verbose)
        games.to_csv(out / "games_soccer.csv", index=False)
    if only in (None, "nfl"):
        from . import nfl as N
        g = N.load_games(**({"max_age_h": age} if age else {}))
        meta["data"]["nfl"] = {"rows": int(len(g)), "sha256_12": frame_hash(g),
                               "dates": [str(g.date.min().date()), str(g.date.max().date())]}
        rn, games = nfl(g, list(nfl_seasons), nb, verbose)
        games.to_csv(out / "games_nfl.csv", index=False)
    full = {"meta": meta, "soccer": rs, "nfl": rn}
    (out / "results.json").write_text(json.dumps(full, indent=1, default=str), encoding="utf-8")
    (out / "REPORT.md").write_text(report(meta, rs, rn), encoding="utf-8")
    return full


def main(argv: list[str] | None = None) -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m betmodel evaluate")
    ap.add_argument("--out", default="audit/eval")
    ap.add_argument("--soccer-start", default="2025-08-15")
    ap.add_argument("--soccer-end")
    ap.add_argument("--nfl-seasons", default="2023,2024,2025,2026")
    ap.add_argument("--boot", type=int, default=NB)
    ap.add_argument("--only", choices=["soccer", "nfl"])
    ap.add_argument("--offline", action="store_true", help="use cached data files however old (reproducible reruns)")
    a = ap.parse_args(argv)
    cmd = "python -m betmodel evaluate " + " ".join(argv if argv is not None else sys.argv[1:])
    full = run(Path(a.out), a.soccer_start, a.soccer_end, tuple(int(x) for x in a.nfl_seasons.split(",")), a.boot,
               a.only, a.offline, cmd.strip())
    print(f"Wrote {Path(a.out) / 'REPORT.md'} and results.json")
    if full["soccer"]:
        print("soccer domestic n =", full["soccer"]["domestic"]["n"])
    if full["nfl"]:
        print("nfl games n =", full["nfl"]["points"]["n"])
