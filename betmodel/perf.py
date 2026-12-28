"""The Results tab's performance card: how the forecasts saved before kickoff matched what happened.

* Calibration of the blend (the chances the calls use): when it said about 60%, how often did that happen.
* The blend, the market (no vig) and the model scored on the same finished games, by sport: Brier score (lower is
  better) and how often the likeliest result happened, with a 95% interval for the blend minus the market
  (a paired bootstrap over games, fixed seed so the page shows the same numbers for the same games).

Every row is a forecast saved before kickoff (db.pre_game), never a backtest; the period mixes model versions (the
forecast ledger records each one's). Nothing here is a claim that the model beats the market.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from htmltools import Tag, tags

from . import db

def _svg(name, *args, **kw):
    return Tag(name, *args, **kw)


STREAMS = (("blend", "Blend", "b"), ("market", "Market (no vig)", "m"), ("model", "Model", "p"))
BINS = 10


def _finished() -> pd.DataFrame:
    p = db.pre_game(db.predictions())
    return p[(p["state"] == "post") & p["home_score"].notna()]


def _probs(r, pre: str, sport: str):
    """A row's chances for one stream: soccer [home, draw, away], NFL [home win]; None if any is missing."""
    cols = {"b": ("b_home", "b_draw", "b_away"), "m": ("m_home", "m_draw", "m_away"), "p": ("p_home", "p_draw", "p_away")}[pre]
    if sport == "nfl":
        cols = cols[:1]
    v = [getattr(r, c, None) for c in cols]
    if any(x is None or pd.isna(x) for x in v):
        return None
    return [float(x) for x in v]


def data(boots: int = 2000, seed: int = 7) -> dict | None:
    """The card's numbers, or None before any game has finished."""
    p = _finished()
    if not len(p):
        return None
    out = {"from": str(p["game_date"].min()), "to": str(p["game_date"].max()), "sports": {}}
    cal_p, cal_y = [], []
    rng = np.random.default_rng(seed)
    for sport in ("nfl", "soccer"):
        g = p[p["sport"] == sport]
        rows = []  # games with all three streams: the same games for every score
        for r in g.itertuples():
            hs, as_ = int(r.home_score), int(r.away_score)
            if sport == "nfl" and hs == as_:
                continue  # a tie: no home win or loss to score
            y = [1.0 if hs > as_ else 0.0] if sport == "nfl" else list(np.eye(3)[0 if hs > as_ else 1 if hs == as_ else 2])
            ps = {k: _probs(r, pre, sport) for k, _, pre in STREAMS}
            if ps["blend"] is not None:
                cal_p.extend(ps["blend"])
                cal_y.extend(y)
            if all(v is not None for v in ps.values()):
                rows.append((ps, y))
        if not rows:
            continue
        sc = {}
        for k, name, _ in STREAMS:
            P = np.array([x[0][k] for x in rows])
            Y = np.array([x[1] for x in rows])
            if sport == "nfl":  # two outcomes: the home-win chance and its complement
                P = np.hstack([P, 1 - P])
                Y = np.hstack([Y, 1 - Y])
            br = ((P - Y) ** 2).sum(axis=1)
            hit = (P.argmax(axis=1) == Y.argmax(axis=1)).astype(float)
            sc[k] = {"name": name, "brier": float(br.mean()), "hit": float(hit.mean()), "rows": br}
        diff = sc["blend"]["rows"] - sc["market"]["rows"]
        idx = rng.integers(0, len(diff), size=(boots, len(diff)))
        means = diff[idx].mean(axis=1)
        lo, hi = np.percentile(means, [2.5, 97.5])
        out["sports"][sport] = {"n": len(rows), "scores": {k: {kk: vv for kk, vv in v.items() if kk != "rows"}
                                                            for k, v in sc.items()},
                                "diff": float(diff.mean()), "lo": float(lo), "hi": float(hi)}
    cp, cy = np.array(cal_p), np.array(cal_y)
    bins = []
    if len(cp):
        edges = np.linspace(0, 1, BINS + 1)
        ix = np.clip(np.digitize(cp, edges[1:-1]), 0, BINS - 1)
        for b in range(BINS):
            m = ix == b
            if m.any():
                bins.append({"lo": float(edges[b]), "hi": float(edges[b + 1]), "n": int(m.sum()),
                             "forecast": float(cp[m].mean()), "observed": float(cy[m].mean())})
    out["cal"] = {"bins": bins, "n": int(len(cp)),
                  "ece": float(sum(b["n"] * abs(b["forecast"] - b["observed"]) for b in bins) / len(cp)) if len(cp) else None}
    return out


def _chart(bins: list[dict]):
    """A reliability chart: each bin's average forecast (across) against how often it happened (up), the diagonal
    where they'd be equal. One series; exact numbers in the table under it and in each point's tooltip."""
    W, H, L, R, T, B = 320, 232, 40, 12, 10, 34
    x = lambda v: L + v * (W - L - R)
    y = lambda v: T + (1 - v) * (H - T - B)
    el = []
    for v in (0, .25, .5, .75, 1):
        el.append(_svg("line", x1=f"{L}", x2=f"{W - R}", y1=f"{y(v):.1f}", y2=f"{y(v):.1f}", class_="grid"))
        el.append(_svg("text", f"{v:.0%}", x=f"{L - 6}", y=f"{y(v) + 3.5:.1f}", class_="tick", **{"text-anchor": "end"}))
        el.append(_svg("text", f"{v:.0%}", x=f"{x(v):.1f}", y=f"{H - B + 15}", class_="tick", **{"text-anchor": "middle"}))
    el.append(_svg("line", x1=f"{x(0):.1f}", y1=f"{y(0):.1f}", x2=f"{x(1):.1f}", y2=f"{y(1):.1f}", class_="ref"))
    el.append(_svg("text", "equal", x=f"{x(.86):.1f}", y=f"{y(.93):.1f}", class_="reflab", **{"text-anchor": "end"}))
    for b in bins:
        el.append(_svg("circle", tags.title(f"Said {b['lo']:.0%}-{b['hi']:.0%} (average {b['forecast']:.0%}): happened "
                                         f"{b['observed']:.0%} of {b['n']:,}"),
                              cx=f"{x(b['forecast']):.1f}", cy=f"{y(b['observed']):.1f}", r="4.5", class_="pt",
                              tabindex="0"))
    el.append(_svg("text", "Forecast chance", x=f"{(L + W - R) / 2:.0f}", y=f"{H - 3}", class_="cap",
                        **{"text-anchor": "middle"}))
    el.append(_svg("text", "How often it happened", x="10", y=f"{(T + H - B) / 2:.0f}", class_="cap",
                        transform=f"rotate(-90 10 {(T + H - B) / 2:.0f})", **{"text-anchor": "middle"}))
    return tags.svg(*el, viewBox=f"0 0 {W} {H}", class_="cal", role="img",
                    **{"aria-label": "Reliability chart of the blend's forecast chances against how often they happened"})


def _f3(v: float) -> str:
    """A Brier difference: signed, three places, and 0.000 rather than -0.000."""
    s = f"{v:+.3f}"
    return "0.000" if s in ("+0.000", "-0.000") else s


def verdict(s: dict) -> str:
    """What a sport's blend-minus-market interval says (lower Brier is better)."""
    if s["lo"] <= 0 <= s["hi"]:
        return "no clear difference"
    return "the blend scored better" if s["hi"] < 0 else "the market scored better"


def view():
    """The card (None before any game has finished)."""
    try:
        dd = data()
    except Exception:
        return None
    if not dd:
        return None
    cal = dd["cal"]
    rows = []
    for sport, nm in (("nfl", "NFL"), ("soccer", "Soccer")):
        s = dd["sports"].get(sport)
        if not s:
            continue
        rows.append(tags.tr(tags.td(nm, tags.small(f"{s['n']:,} games with all three"), colspan="3"), class_="psport"))
        for k, name, _ in STREAMS:
            v = s["scores"][k]
            rows.append(tags.tr(tags.td(name), tags.td(f"{v['brier']:.3f}", class_="num"),
                                tags.td(f"{v['hit']:.0%}", class_="num")))
        rows.append(tags.tr(tags.td(f"Blend minus market: {_f3(s['diff'])} (95% range {_f3(s['lo'])} to {_f3(s['hi'])}): "
                                    f"{verdict(s)}", colspan="3"), class_="pdiff"))
    table = tags.table(tags.thead(tags.tr(tags.th("Forecast"), tags.th("Brier"), tags.th("Likeliest happened"))),
                       tags.tbody(*rows), class_="bk ptable")
    cal_rows = [tags.tr(tags.td(f"{b['lo']:.0%}-{b['hi']:.0%}"), tags.td(f"{b['forecast']:.1%}"),
                        tags.td(f"{b['observed']:.1%}"), tags.td(f"{b['n']:,}")) for b in cal["bins"]]
    return tags.div(
        tags.h3("How the forecasts have done"),
        tags.p(f"Forecasts saved before kickoff for games finished {dd['from']} to {dd['to']}; none is a backtest. "
               "Model versions changed over this period (each forecast's version is in the ledger)."),
        tags.div(tags.div(tags.h6("Calibration (blend)"), _chart(cal["bins"]),
                          tags.p(f"{cal['n']:,} forecast chances: soccer's home, draw and away for each match, and the "
                                 "NFL home team's win chance. A point above the line: it happened more often than said."
                                 + (f" Average gap: {cal['ece']:.1%}." if cal.get("ece") is not None else ""),
                                 class_="note"),
                          tags.details(tags.summary("Table"), tags.table(
                              tags.thead(tags.tr(tags.th("Said"), tags.th("Average"), tags.th("Happened"),
                                                 tags.th("Count"))), tags.tbody(*cal_rows), class_="bk")),
                          class_="pcol"),
                 tags.div(tags.h6("Same games, three forecasts"), table,
                          tags.p("Brier score: the squared gaps between the chances and what happened, added over the "
                                 "outcomes (soccer: home, draw, away; NFL: win and loss); lower is better. Likeliest "
                                 "happened: how often the result given the highest chance came in. The range is a "
                                 "paired bootstrap over the same games; while it spans zero, the record can't tell "
                                 "the two apart.", class_="note"),
                          class_="pcol"),
                 class_="pgrid"),
        class_="perf-card", id="perf")
