"""Soccer half markets: who wins the 1st / 2nd half, and the goals in each half, bet at Kalshi.

How a half is priced. Each team's expected goals for the match are split between the halves, SHARE (44.1%) in the
first half: that's the share of goals scored before half-time in football-data's results (16 leagues, 2023-27,
over 21,000 matches), and it barely moves with how many goals a match is expected to have. Each half is then a grid
of independent Poisson scores. Checked on 5,860 top-five-league matches priced from their closing odds: first-half
home / draw / away came out 34.0 / 40.2 / 25.8% against 34.0 / 40.0 / 26.0% that happened, and its goal lines were
as close. Second halves have a few more goals than independent Poisson says (0.5 goals: 78.0% predicted, 79.2%
happened), so their over/under chances get a fitted correction, CORR_2H (it held up out of sample on 2025-27);
their results don't need one.

The three chances, as for full-match bets:
  market   the exchanges' full-match prices (Kalshi's and Polymarket's mid prices for the result and over/under 2.5)
           turned into each team's expected goals, then split as above. This is the check on a Kalshi half price:
           Polymarket and DraftKings' half prices can't be read, and Kalshi's own half price can't check itself.
  model    the model's own expected goals for each team, split the same way
  blended  the two pooled like the full-match chances (slate's blend weight, about 10% model)

A Kalshi half price (fee included) is a bet when it passes the same rules as any other bet (slate.block_reason: the
edge against the market alone and blended both clear your minimum, no longshots, a real gap over the break-even),
at most one a match. Expect few: Kalshi's half prices mostly sit where this split puts them. Leans and least-bad
bets stay on the full-match markets.
"""
from __future__ import annotations

import numpy as np
from scipy.stats import poisson

SHARE = 0.441  # share of each team's expected goals in the first half (the second half gets the rest)
# second-half over chances: corrected = sigmoid(a + b * logit(independent Poisson chance)), per goal line
CORR_2H = {0.5: (-0.0557, 1.1037), 1.5: (0.0361, 0.9916), 2.5: (-0.0696, 0.9775), 3.5: (-0.2604, 0.9568)}
LINES = (0.5, 1.5, 2.5, 3.5)
MAX_UNITS = 1.0  # stake cap for half bets while their record is new, as props had (the user's choice, Dec 27 2026)
HALVES = ("1H", "2H")
RESULT = {"1H": "1H", "2H": "2H"}        # market code: who wins the half (selection H / D / A)
TOTAL = {"1H": "1HOU", "2H": "2HOU"}     # market code: goals in the half (selection OVER / UNDER, with its line)
MARKETS = ("1H", "2H", "1HOU", "2HOU")
WORD = {"1H": "1st half", "2H": "2nd half"}
LABEL = {"1H": "Soccer 1st-half result", "2H": "Soccer 2nd-half result", "1HOU": "Soccer 1st-half goals",
         "2HOU": "Soccer 2nd-half goals"}
_G = 11  # goals 0-10 per team in a half (beyond that is under one in a million)


def is_half(market) -> bool:
    return str(market) in MARKETS


def half_of(market) -> str:
    """'1H' or '2H' for a half market code."""
    return str(market)[:2]


def is_total(market) -> bool:
    return str(market).endswith("OU")


def series_prefix(s_game) -> str | None:
    """Kalshi's series prefix for a competition from its game-winner series: 'KXEPLGAME' -> 'KXEPL'."""
    s = str(s_game or "")
    return s[:-4] if s.endswith("GAME") and len(s) > 4 else None


def _logit(p):
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def _sig(z):
    return 1 / (1 + np.exp(-np.asarray(z, float)))


def half_chances(lh: float, la: float) -> dict:
    """{'1H': {'res': [home, draw, away], 'ou': {line: P(over)}}, '2H': {...}} from each team's expected goals for
    the whole match. The goal ladder never rises with the line."""
    g = np.arange(_G)
    i, j = np.indices((_G, _G))
    out = {}
    for half, frac in (("1H", SHARE), ("2H", 1 - SHARE)):
        m = np.outer(poisson.pmf(g, lh * frac), poisson.pmf(g, la * frac))
        m /= m.sum()
        res = [float(m[i > j].sum()), float(np.trace(m)), float(m[i < j].sum())]
        ou, last = {}, 1.0
        for ln in LINES:
            p = float(m[(i + j) > ln].sum())
            if half == "2H":
                a, b = CORR_2H[ln]
                p = float(_sig(a + b * _logit(p)))
            p = min(p, last)
            ou[ln], last = p, p
        out[half] = {"res": res, "ou": ou}
    return out


def _dc(lh: float, la: float):
    """(P(home win), P(away win), P(over 2.5)) under Dixon-Coles (rho -0.04), as soccer._implied_grid."""
    from .soccer import MAX_GOALS
    g = np.arange(MAX_GOALS)
    m = np.outer(poisson.pmf(g, lh), poisson.pmf(g, la))
    r = -0.04
    m[0, 0] *= 1 - lh * la * r
    m[0, 1] *= 1 + lh * r
    m[1, 0] *= 1 + la * r
    m[1, 1] *= 1 - r
    m /= m.sum()
    i, j = np.indices(m.shape)
    return float(m[i > j].sum()), float(m[i < j].sum()), float(m[(i + j) > 2.5].sum())


def rates_from_market(p3, p_over25) -> tuple[float, float] | None:
    """Each team's expected goals behind a full-match result (home, draw, away; no vig) and over-2.5 chance: the
    nearest point of soccer's lookup grid (the one the half-split backtest used), refined a little. None when the
    chances aren't usable."""
    try:
        t = np.array([float(p3[0]), float(p3[2]), float(p_over25)])
    except (TypeError, ValueError, IndexError):
        return None
    if not np.all(np.isfinite(t)) or np.any(t <= 0) or np.any(t >= 1) or t[0] + t[1] >= 1:
        return None
    from scipy.optimize import minimize
    from .soccer import _implied_grid
    tree, LH, LA = _implied_grid()
    _, k = tree.query(t)
    x0 = np.log([LH[k], LA[k]])
    err = lambda x: float(np.sum((np.array(_dc(*np.exp(x))) - t) ** 2))
    try:
        r = minimize(err, x0, method="Nelder-Mead", options={"xatol": 1e-4, "fatol": 1e-12, "maxiter": 300})
        x = r.x if r.fun <= err(x0) else x0
    except Exception:
        x = x0
    lh, la = np.exp(x)
    return (float(lh), float(la)) if 0.05 < lh < 6 and 0.05 < la < 6 else None


def _pool2(pm: float, pk: float, w: float) -> float:
    from . import odds as O
    return float(O.pool([pm, 1 - pm], [pk, 1 - pk], w)[0])


def blend(model: dict, market: dict, w: float) -> dict:
    """The model's and the market's half chances pooled like the full-match chances (odds.pool, model weight w)."""
    from . import odds as O
    out = {}
    for h in HALVES:
        out[h] = {"res": [float(x) for x in O.pool(model[h]["res"], market[h]["res"], w)],
                  "ou": {ln: _pool2(model[h]["ou"][ln], market[h]["ou"][ln], w) for ln in LINES}}
    return out


def tidy_quotes(halves: dict | None) -> dict:
    """Kalshi's half quotes with incoherent ones dropped (a sign of a stale quote, which could fake an edge): a
    half's result prices whose bids add up to more than $1.02 or asks to less than $0.98, or a goal ladder whose
    mid prices rise with the line by more than 2 cents."""
    out = {}
    for h, q in (halves or {}).items():
        res = dict(q.get("res") or {})
        if len(res) == 3 and (sum(b for b, _ in res.values()) > 1.02 or sum(a for _, a in res.values()) < 0.98):
            res = {}
        tot = dict(q.get("tot") or {})
        mids = [(ln, (b + a) / 2) for ln, (b, a) in sorted(tot.items())]
        if any(m2 > m1 + 0.02 for (_, m1), (_, m2) in zip(mids, mids[1:])):
            tot = {}
        if res or tot:
            out[h] = {"res": res, "tot": tot}
    return out


def price_match(quotes: dict | None, model_rates, p3_mkt, po_mkt, w: float, fee: float) -> dict | None:
    """d['halves'] for one match: every chance three ways, Kalshi's quotes, and each Kalshi price as a bet
    ('offers', with the same fields slate.choose_best reads), or None when Kalshi has no usable half prices or
    the market can't be read. quotes: freeodds' rec['halves'] {'1H': {'res': {H/D/A: (bid, ask)}, 'tot': {line:
    (bid, ask)}}}; model_rates: the model's (home, away) expected goals; p3_mkt / po_mkt: the exchanges' full-match
    result chances and over-2.5 chance, no vig; w: the model's weight in the blend; fee: Kalshi's fee coefficient."""
    from . import odds as O
    from .freeodds import buy_odds
    q = tidy_quotes(quotes)
    if not q or p3_mkt is None or po_mkt is None:
        return None
    r_mkt = rates_from_market(p3_mkt, po_mkt)
    if r_mkt is None:
        return None
    try:
        r_mod = (float(model_rates[0]), float(model_rates[1]))
    except (TypeError, ValueError, IndexError):
        return None
    if not all(np.isfinite(r_mod)) or min(r_mod) <= 0:
        return None
    ch_mod, ch_mkt = half_chances(*r_mod), half_chances(*r_mkt)
    ch_fair = blend(ch_mod, ch_mkt, w)
    offers = []

    def add(market, sel, line, price, contract, pf, pk, pm, bid, ask):
        odds = buy_odds(price, fee)
        if odds is None or not np.isfinite(odds) or odds <= 1:
            return
        offers.append({"market": market, "selection": sel, "line": line, "odds": float(odds), "book": "kalshi_buy",
                       "edge": O.edge(pf, odds), "model_prob": pf, "p_win": pf, "edge_mkt": O.edge(pk, odds),
                       "p_win_mkt": pk, "p_model": pm, "stale": False, "price": float(price), "contract": contract,
                       "bid": float(bid), "ask": float(ask)})
    for h, hq in q.items():
        if h not in HALVES:
            continue
        for sel, (bid, ask) in (hq.get("res") or {}).items():
            k = "HDA".index(sel)
            add(RESULT[h], sel, None, ask, "yes", ch_fair[h]["res"][k], ch_mkt[h]["res"][k], ch_mod[h]["res"][k],
                bid, ask)
        for ln, (bid, ask) in sorted((hq.get("tot") or {}).items()):
            ln = float(ln)
            if ln not in ch_fair[h]["ou"]:
                continue
            pf, pk, pm = ch_fair[h]["ou"][ln], ch_mkt[h]["ou"][ln], ch_mod[h]["ou"][ln]
            add(TOTAL[h], "OVER", ln, ask, "yes", pf, pk, pm, bid, ask)            # Yes on 'over': the ask
            add(TOTAL[h], "UNDER", ln, 1 - bid, "no", 1 - pf, 1 - pk, 1 - pm, bid, ask)  # No on 'over': 1 - bid
    if not offers:
        return None
    return {"share": SHARE, "xg_model": r_mod, "xg_mkt": r_mkt, "model": ch_mod, "mkt": ch_mkt, "fair": ch_fair,
            "quotes": q, "offers": offers, "best": None, "pick": False}


def grade(market: str, side: str, line, halves) -> str | None:
    """won / lost / push for a half bet from ((home, away) 1st half, (home, away) 2nd half); None if unknown."""
    try:
        hh, ha = halves[0] if half_of(market) == "1H" else halves[1]
        hh, ha = int(hh), int(ha)
    except (TypeError, ValueError, IndexError):
        return None
    if is_total(market):
        try:
            ln = float(line)
        except (TypeError, ValueError):
            return None
        v = (hh + ha - ln) if side == "OVER" else (ln - (hh + ha))
        return "won" if v > 0 else "lost" if v < 0 else "push"
    res = "H" if hh > ha else "A" if ha > hh else "D"
    return "won" if side == res else "lost"


def describe(p: dict) -> str:
    """'Chelsea to win the 1st half', 'Draw in the 2nd half', 'Over 1.5 goals in the 1st half'."""
    m, s = str(p["market"]), str(p["selection"])
    w = WORD.get(half_of(m), m)
    if is_total(m):
        try:
            return f"{s.title()} {float(p.get('line')):g} goals in the {w}"
        except (TypeError, ValueError):
            return f"{s.title()} goals in the {w}"
    return {"H": f"{p.get('home')} to win the {w}", "D": f"Draw in the {w}",
            "A": f"{p.get('away')} to win the {w}"}.get(s, f"{m} {s}")


def contract_text(p: dict) -> str:
    """Which Kalshi contract a half bet is: "Yes on Chelsea winning the 1st half", "No on over 1.5 goals in the
    2nd half" (No on the over is the under)."""
    m, s = str(p["market"]), str(p["selection"])
    w = WORD.get(half_of(m), m)
    if is_total(m):
        try:
            ln = f"{float(p.get('line')):g}"
        except (TypeError, ValueError):
            ln = "the line"
        return f"Yes on over {ln} goals in the {w}" if s == "OVER" else f"No on over {ln} goals in the {w}"
    return {"H": f"Yes on {p.get('home')} winning the {w}", "D": f"Yes on a tie in the {w}",
            "A": f"Yes on {p.get('away')} winning the {w}"}.get(s, f"{m} {s}")


def how_to(p: dict) -> str:
    """'On Kalshi, buy No on over 1.5 goals in the 1st half at 48¢ or less (the odds include the fee).'"""
    from .freeodds import contract_price
    c = contract_price(p.get("odds"), "kalshi_buy")
    if c is None:
        return ""
    cs = f"{c:.0f}" if abs(c - round(c)) < 0.05 else f"{c:.1f}"
    return f"On Kalshi, buy {contract_text(p)} at {cs}¢ or less (the odds include the fee)."


def why(d: dict, b: dict) -> str:
    """One plain sentence on a half bet: Kalshi's price, what it needs, the market split and the blend."""
    from . import odds as O
    bet = describe({**b, "home": d.get("home"), "away": d.get("away")})
    odds = float(b["odds"])
    need = 1 / odds
    pk, pf = b.get("p_win_mkt"), b.get("p_win", b.get("model_prob"))
    hv = d.get("halves") or {}
    xg = hv.get("xg_mkt")
    xg_txt = (f" (the market's expected goals, {xg[0]:.1f} - {xg[1]:.1f}, with {SHARE:.0%} of them in the first half)"
              if xg else f" ({SHARE:.0%} of goals come in the first half)")
    if pk is None or pf is None:
        return f"Kalshi sells {bet} at {O.to_american(odds)} with its fee included, which needs {need:.0%}."
    return (f"Kalshi sells {bet} at {O.to_american(odds)} with its fee included, which needs {need:.0%}. The exchanges' "
            f"full-match prices, split into halves{xg_txt}, put it at {pk:.0%}; with the model blended in, {pf:.0%}: "
            f"edge {O.spct(b['edge'])}.")
