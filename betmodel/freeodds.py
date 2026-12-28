"""Free odds (no API keys, no credits), in the same shape as odds_api.prices() so the slates can use either.

  DraftKings  ESPN's public scoreboards (the feed the app already reads for scores): NFL moneyline, spread and
              total; soccer result and DraftKings' main goal total. Current prices before kickoff.
  Kalshi      a regulated US exchange with an official public API (no key): game winner, spread and total
              ladders. Its mid prices sit within about 1-2 points of Pinnacle's no-vig prices, so it stands in
              as the sharp price. A Kalshi price is used only when its bid/ask gap is tight (MAX_GAP), so thin
              or stale quotes can't make fake edges. Stored as fair decimal odds (1 / chance), book 'kalshi'.
  Polymarket  Polymarket US, the other regulated US exchange (polymarket.py): the same markets, book
              'polymarket'. The sharp price is the exchanges' mid prices averaged (odds_api.refs).

Places to bet: DraftKings ('draftkings'), and Kalshi / Polymarket US at what a bet costs there: the ask (or
1 - bid for the other side) plus the taker fee, as decimal odds (books 'kalshi_buy', 'polymarket_buy'). An
exchange price is checked against the OTHER venues (ref_probs): never against its own mid price, which it can
never beat once the fee is paid.

Records: {(home, away): {'date': kickoff UTC, 'h2h': {book: {H, A[, D]}}, 'spreads': {book: {H: (line, price),
A: ...}}, 'totals': {book: {OVER: (line, price), UNDER: ...}}, 'updated': {}, 'ladder': {exchange: {...}}}}
"""
from __future__ import annotations

import json
import re
import urllib.request

import numpy as np
import pandas as pd

from . import db, espn, odds as O

KALSHI_API = "https://api.elections.kalshi.com/trade-api/v2"
KALSHI = KALSHI_API + "/markets"
CLOSE_GAP = 0.05  # widest bid/ask accepted for a closing price
SERIES = {"NFL": ("KXNFLGAME", "KXNFLSPREAD", "KXNFLTOTAL"), "EPL": ("KXEPLGAME", None, "KXEPLTOTAL"),
          "LALIGA": ("KXLALIGAGAME", None, "KXLALIGATOTAL"), "SERIEA": ("KXSERIEAGAME", None, "KXSERIEATOTAL"),
          "UCL": ("KXUCLGAME", None, "KXUCLTOTAL"), "UEL": ("KXUELGAME", None, "KXUELTOTAL")}
NFL_CODES = {"JAC": "JAX", "LAR": "LA", "WSH": "WAS"}  # Kalshi -> nflverse
MAX_GAP = 0.04   # widest bid/ask (dollars on a $1 contract) for an exchange price to count (sharp price or bet)
CACHE_H = 0.05   # 3 minutes
KALSHI_FEE = 0.07  # Kalshi's taker fee: 0.07 x contracts x price x (1 - price), rounded up to the cent per order
EXCHANGES = {"kalshi_buy": "kalshi", "polymarket_buy": "polymarket"}  # place to bet -> its mid-price book
# Kalshi's half markets (halves.py): '{prefix}1H' / '{prefix}2H' (who wins the half: TIE or a team code, as in the
# game-winner series) and '{prefix}1HTOTAL' / '{prefix}2HTOTAL' (goals in the half, by floor_strike). The event code
# after the dash is the game-winner event's. Kalshi lists only the first half for the Europa League.
HALF_PREFIX = {"EPL": "KXEPL", "LALIGA": "KXLALIGA", "SERIEA": "KXSERIEA", "UCL": "KXUCL", "UEL": "KXUEL"}
HALF_LISTED = {"UEL": ("1H",)}


def half_series(comp: str) -> list[tuple[str, str, str]]:
    """[(half, result series, goals series)] that Kalshi lists for a soccer competition ([] for others)."""
    pre = HALF_PREFIX.get(comp)
    return [(h, f"{pre}{h}", f"{pre}{h}TOTAL") for h in HALF_LISTED.get(comp, ("1H", "2H"))] if pre else []


def _get(url: str, tries: int = 3):
    """GET a JSON reply. Kalshi answers bursts with HTTP 429 (too many requests): that's waited out and tried again
    at most twice (its Retry-After if it gives one, up to 10 s); any other error is raised at once."""
    import time
    import urllib.error
    for k in range(tries):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (oddsea)"})
        try:
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 429 or k == tries - 1:
                raise
            try:
                wait = min(float(e.headers.get("Retry-After")), 10.0)
            except (TypeError, ValueError, AttributeError):
                wait = 1.5 * (k + 1)
            time.sleep(max(wait, 0.5))


def kalshi_markets(series: str) -> list[dict]:
    """Every open market in a Kalshi series (cached 3 minutes; only the fields used here)."""
    key = f"kalshi:{series}"
    hit = db.cache_get(key, CACHE_H)
    if hit is not None:
        return hit
    out, cursor = [], ""
    for _ in range(20):
        js = _get(f"{KALSHI}?series_ticker={series}&status=open&limit=1000" + (f"&cursor={cursor}" if cursor else ""))
        out += js.get("markets") or []
        cursor = js.get("cursor") or ""
        if not cursor:
            break
    slim = [{k: m.get(k) for k in ("ticker", "event_ticker", "yes_sub_title", "floor_strike", "yes_bid_dollars",
                                   "yes_ask_dollars", "rules_primary", "occurrence_datetime")} for m in out]
    db.cache_put(key, slim)
    return slim


def warm(comps: list[str], workers: int = 8) -> None:
    """Fetch every Kalshi series these competitions use at the same time (a run's later lookups then come from
    the 3-minute cache instead of one request after another)."""
    from concurrent.futures import ThreadPoolExecutor
    series = ([s for c in comps for s in SERIES.get(c, ()) if s] +
              [s for c in comps for _, rs, ts in half_series(c) for s in (rs, ts)])

    def one(s):
        try:
            kalshi_markets(s)
        except Exception:
            pass  # the normal lookup tries again and reports any problem
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(one, series))


def _ba(m: dict):
    """(bid, ask) for Yes, or None when the quote is too wide (or empty) to trust."""
    try:
        b, a = float(m["yes_bid_dollars"]), float(m["yes_ask_dollars"])
    except (TypeError, ValueError, KeyError):
        return None
    if a <= 0 or b <= 0 or a < b or a - b > MAX_GAP + 1e-9:  # tolerance: 0.31 - 0.27 is 0.04000000000000004
        return None
    return b, a


def _mid(m: dict):
    """Mid price as a chance, or None when the quote is too wide (or empty) to trust."""
    q = _ba(m)
    return None if q is None else (q[0] + q[1]) / 2


def kalshi_fee() -> float:
    """Kalshi's taker fee coefficient (settings.json "fees": {"kalshi": x} overrides it)."""
    try:
        from .slate import user_config
        v = (user_config().get("fees") or {}).get("kalshi")
        return KALSHI_FEE if v is None else float(v)
    except Exception:
        return KALSHI_FEE


def buy_odds(price, coef: float = KALSHI_FEE) -> float | None:
    """Decimal odds for buying a contract at `price` dollars, the taker fee included (Kalshi rounds the fee up to
    the cent per order: about 0.1-0.2% more on a $5 bet, which the minimum edge covers)."""
    try:
        p = float(price)
    except (TypeError, ValueError):
        return None
    if not 0 < p < 1:
        return None
    return 1 / (p + coef * p * (1 - p))


def _code(m: dict) -> str:  # 'KXNFLGAME-26NOV30CARTB' -> '26NOV30CARTB'
    return str(m.get("event_ticker") or "").split("-", 1)[-1]


def _suffix(m: dict) -> str:  # 'KXNFLGAME-26NOV30CARTB-TB' -> 'TB'
    return str(m.get("ticker") or "").rsplit("-", 1)[-1]


def _kick(m: dict, code: str):
    """Approximate kickoff (UTC). Kalshi's occurrence time is about 3 hours after kickoff, so this is only used
    for games ESPN doesn't list; grading always uses the model's own kickoff time."""
    t = m.get("occurrence_datetime")
    if t:
        try:
            return pd.Timestamp(t).tz_convert(None) - pd.Timedelta(hours=3)
        except (TypeError, ValueError):
            pass
    try:
        return pd.to_datetime(code[:7], format="%y%b%d")
    except ValueError:
        return None


def _main_line(points):
    """From [(line, P(over line))], the line whose chance is closest to 50% (the 'main' line)."""
    pts = [(x, p) for x, p in points if p is not None and 0.03 < p < 0.97]
    return min(pts, key=lambda t: abs(t[1] - 0.5)) if pts else None


def contract_price(odds, book) -> float | None:
    """For a Kalshi / Polymarket bet: the contract price in cents that costs `odds` once the taker fee is added
    (what to look for on the exchange, which shows prices, not odds). None for other books."""
    if book not in EXCHANGES:
        return None
    try:
        t = 1 / float(odds)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if book == "kalshi_buy":
        c = kalshi_fee()
    else:
        from .polymarket import FEE, fee_override
        ov = fee_override()
        c = FEE if ov is None else ov
    disc = (1 + c) ** 2 - 4 * c * t  # p + c p (1 - p) = t, solved for p
    if not 0 < t < 1 or c <= 0 or disc < 0:
        return None
    return 100 * ((1 + c) - disc ** 0.5) / (2 * c)


def _main_pt(pts: list):
    """From [(line, chance, *more)], the entry whose chance is closest to 50% (the 'main' line)."""
    ok = [t for t in pts if t[1] is not None and 0.03 < t[1] < 0.97]
    return min(ok, key=lambda t: abs(t[1] - 0.5)) if ok else None


def kalshi_nfl() -> dict:
    """{(home, away): {'date', 'h2h', 'spreads', 'totals'}} from Kalshi's NFL winner / spread / total markets:
    mid prices as fair odds (the sharp price), plus '*_buy' (what a bet costs at Kalshi, fee included) and
    'ladder' (mid chances at every tight line, home team's terms)."""
    cf = kalshi_fee()
    ev = {}
    for m in kalshi_markets("KXNFLGAME"):
        ev.setdefault(_code(m), {})[_suffix(m)] = m
    out, bycode = {}, {}
    for code, ms in ev.items():
        if len(ms) != 2:
            continue
        t1, t2 = list(ms)
        teams = code[7:]  # NFL codes are away + home, e.g. 26NOV23CINWAS
        if teams == t1 + t2:
            away, home = t1, t2
        elif teams == t2 + t1:
            away, home = t2, t1
        else:
            continue
        rec = {"date": _kick(ms[home], code), "h2h": {}, "spreads": {}, "totals": {}, "_h": home, "_a": away,
               "h2h_buy": {}, "spreads_buy": {}, "totals_buy": {}, "ladder": {},
               "kalshi": {"code": code, "s_game": "KXNFLGAME", "s_spread": "KXNFLSPREAD", "s_total": "KXNFLTOTAL",
                          "home_k": home, "away_k": away}}
        ph, pa = _mid(ms[home]), _mid(ms[away])
        if ph and pa:
            ph = ph / (ph + pa)
            rec["h2h"] = {"H": 1 / ph, "A": 1 / (1 - ph)}
            rec["ladder"]["ML"] = {"H": ph, "A": 1 - ph}
            qh, qa = _ba(ms[home]), _ba(ms[away])  # each team's own Yes (a tie settles both No)
            bh, ba = buy_odds(qh[1], cf), buy_odds(qa[1], cf)
            if bh and ba:
                rec["h2h_buy"] = {"H": bh, "A": ba}
        out[(NFL_CODES.get(home, home), NFL_CODES.get(away, away))] = rec
        bycode[code] = rec
    # spreads: 'X wins by over s' -> chance the home margin beats a line; Yes buys X -s, No buys the other team +s
    pts = {}
    for m in kalshi_markets("KXNFLSPREAD"):
        r, mt = bycode.get(_code(m)), re.match(r"([A-Z]+)(\d+)$", _suffix(m))
        q, s = _ba(m), m.get("floor_strike")
        if r is None or not mt or q is None or s is None:
            continue
        b, a = q
        p, s = (b + a) / 2, float(s)
        if mt.group(1) == r["_h"]:    # P(home margin > s); buy home -s at the ask, away +s at 1 - bid
            pts.setdefault(_code(m), []).append((s, p, a, 1 - b))
        elif mt.group(1) == r["_a"]:  # P(home margin > -s); buy home +s at 1 - bid, away -s at the ask
            pts.setdefault(_code(m), []).append((-s, 1 - p, 1 - b, a))
    for code, pl in pts.items():
        bycode[code]["ladder"]["SPREAD"] = {round(-x, 1): p for x, p, _, _ in pl}  # home line -> P(home covers)
        b = _main_pt(pl)
        if b:
            x, p, bh, ba = b  # home -x covers with chance p
            bycode[code]["spreads"] = {"H": (-x, 1 / p), "A": (x, 1 / (1 - p))}
            oh, oa = buy_odds(bh, cf), buy_odds(ba, cf)
            if oh and oa:
                bycode[code]["spreads_buy"] = {"H": (-x, oh), "A": (x, oa)}
    tp = {}
    for m in kalshi_markets("KXNFLTOTAL"):
        q, s = _ba(m), m.get("floor_strike")
        if _code(m) in bycode and q is not None and s is not None:
            b, a = q
            tp.setdefault(_code(m), []).append((float(s), (b + a) / 2, a, 1 - b))  # over at the ask, under 1 - bid
    for code, pl in tp.items():
        bycode[code]["ladder"]["TOTAL"] = {round(s, 1): p for s, p, _, _ in pl}
        b = _main_pt(pl)
        if b:
            s, p, bo, bu = b
            bycode[code]["totals"] = {"OVER": (s, 1 / p), "UNDER": (s, 1 / (1 - p))}
            oo, ou = buy_odds(bo, cf), buy_odds(bu, cf)
            if oo and ou:
                bycode[code]["totals_buy"] = {"OVER": (s, oo), "UNDER": (s, ou)}
    for r in out.values():
        r.pop("_h"), r.pop("_a")
    return out


def kalshi_soccer(comp: str, resolve) -> dict:
    """{(home, away): {'date', 'h2h': {H, D, A}, 'totals': over/under 2.5}} from Kalshi's soccer markets (mid
    prices), plus '*_buy' (what a bet costs at Kalshi, fee included) and 'ladder' (mid chances)."""
    cf = kalshi_fee()
    gser, _, tser = SERIES[comp]
    ev = {}
    for m in kalshi_markets(gser):
        ev.setdefault(_code(m), {})[_suffix(m)] = m
    out, bycode = {}, {}
    for code, ms in ev.items():
        tie = ms.get("TIE")
        sides = [k for k in ms if k != "TIE"]
        if tie is None or len(sides) != 2:
            continue
        teams = code[7:]  # soccer codes are home + away
        if teams == sides[0] + sides[1]:
            hk, ak = sides
        elif teams == sides[1] + sides[0]:
            ak, hk = sides
        else:
            continue
        # "If Tie is the result of the Besiktas vs Be'er Sheva professional ..." / "If Besiktas wins the Besiktas vs ..."
        txt = " ".join(str(m.get("rules_primary") or "") for m in (tie, ms[hk], ms[ak]))
        names = re.search(r"(?:result of|wins) the (.+?) vs\.? (.+?) professional", txt)
        tries = ([(names.group(1).strip(), names.group(2).strip())] if names else []) + \
                [(ms[hk].get("yes_sub_title"), ms[ak].get("yes_sub_title"))]  # the short labels as a second try
        h = a = None
        for hn, an in tries:
            try:
                h, a = resolve(hn), resolve(an)
                break
            except (SystemExit, Exception):
                h = a = None
        if h is None:
            continue
        rec = {"date": _kick(tie, code), "h2h": {}, "spreads": {}, "totals": {},
               "h2h_buy": {}, "spreads_buy": {}, "totals_buy": {}, "ladder": {},
               "kalshi": {"code": code, "s_game": gser, "s_spread": None, "s_total": tser, "home_k": hk, "away_k": ak}}
        ph, pdr, pa = _mid(ms[hk]), _mid(tie), _mid(ms[ak])
        if ph and pdr and pa:
            s = ph + pdr + pa
            rec["h2h"] = {"H": s / ph, "D": s / pdr, "A": s / pa}
            rec["ladder"]["1X2"] = {"H": ph / s, "D": pdr / s, "A": pa / s}
            buys = {k: buy_odds(_ba(mk)[1], cf) for k, mk in (("H", ms[hk]), ("D", tie), ("A", ms[ak]))}
            if all(buys.values()):
                rec["h2h_buy"] = buys
        out[(h, a)] = rec
        bycode[code] = rec
    if tser:
        for m in kalshi_markets(tser):
            r, q, fs = bycode.get(_code(m)), _ba(m), m.get("floor_strike")
            if r is None or q is None or fs is None:
                continue
            b, a = q
            p = (b + a) / 2
            r["ladder"].setdefault("OU25", {})[round(float(fs), 1)] = p  # every goal line (DraftKings' may be 3.5)
            if float(fs) == 2.5:
                r["totals"] = {"OVER": (2.5, 1 / p), "UNDER": (2.5, 1 / (1 - p))}
                oo, ou = buy_odds(a, cf), buy_odds(1 - b, cf)
                if oo and ou:
                    r["totals_buy"] = {"OVER": (2.5, oo), "UNDER": (2.5, ou)}
    try:  # the half markets: an extra, so a problem here never costs the full-match prices
        _kalshi_halves(comp, bycode)
    except Exception as e:
        print(f"  ! Kalshi half markets {comp}: {e}")
    return out


def _kalshi_halves(comp: str, bycode: dict) -> None:
    """Adds rec['halves'] = {'1H': {'res': {H/D/A: (bid, ask)}, 'tot': {line: (bid, ask)}}, '2H': ...} to each game
    Kalshi prices a half of (tight quotes only, as every Kalshi price here: _ba)."""
    for half, rs, ts in half_series(comp):
        for m in kalshi_markets(rs):
            r = bycode.get(_code(m))
            q = _ba(m)
            if r is None or q is None:
                continue
            k, sfx = r["kalshi"], _suffix(m)
            sel = "D" if sfx == "TIE" else "H" if sfx == k["home_k"] else "A" if sfx == k["away_k"] else None
            if sel:
                r.setdefault("halves", {}).setdefault(half, {}).setdefault("res", {})[sel] = q
        for m in kalshi_markets(ts):
            r, q, fs = bycode.get(_code(m)), _ba(m), m.get("floor_strike")
            if r is None or q is None or fs is None:
                continue
            r.setdefault("halves", {}).setdefault(half, {}).setdefault("tot", {})[round(float(fs), 1)] = q


UNMATCHED: dict = {}  # comp -> exchange-only games left out on the last prices() call (for the run notes)


def unmatched_note() -> str:
    """'Exchange games left out: ...' when the last prices() calls dropped games no fixture list has."""
    bits = [f"{comp}: " + ", ".join(f"{h} v {a}" for h, a in v[:4]) + (f" and {len(v) - 4} more" if len(v) > 4 else "")
            for comp, v in sorted(UNMATCHED.items()) if v]
    return ("Exchange games left out because neither ESPN nor the fixture list has them (a team name may have been "
            "matched to the wrong club): " + "; ".join(bits)) if bits else ""


def _in_window(t, days: int) -> bool:
    """A kickoff the slate could show: from yesterday to `days` + 1 days ahead (slate.soccer_slate's window). An
    exchange game further out isn't on ESPN's scoreboard or the fixture list yet and the slate would leave it off
    anyway, so its absence there says nothing about a team matched to the wrong club."""
    t = pd.Timestamp(t)
    if t.tzinfo is not None:
        t = t.tz_convert(None)
    today = pd.Timestamp.today().normalize()
    return today - pd.Timedelta(days=1) <= t <= today + pd.Timedelta(days=days + 1)


def _confirm(key, approx, listed: dict, known: dict | None):
    """(kickoff, source, estimate?) for an exchange-only game: ESPN's listing of the same teams within a day of the
    exchange's rough time, else the fixture list's (`known`). None when neither has it."""
    t0 = pd.Timestamp(approx)
    near = [t for t in listed.get(key, []) if t is not None and abs(pd.Timestamp(t) - t0) <= pd.Timedelta(days=1)]
    if near:
        return min(near, key=lambda t: abs(pd.Timestamp(t) - t0)), "espn", False
    k = (known or {}).get(key)
    if k is not None and k[0] is not None and pd.notna(k[0]) and abs(pd.Timestamp(k[0]) - t0) <= pd.Timedelta(days=1):
        return k[0], k[1], bool(k[2])
    return None


def prices(comp: str, resolve, days: int = 3, known: dict | None = None) -> dict:
    """DraftKings (ESPN) + Kalshi + Polymarket US for one competition, keyed (home, away) in the model's team
    names. Each game's 'date' is its kickoff (UTC), with 'date_src' (where that time came from) and 'date_est' (True
    when it's only the exchange's rough time). Soccer: a game only the exchanges list is kept only when ESPN (any
    state) or the fixture list (`known`: {(home, away): (kickoff, source, estimate?)}) has the same teams within a
    day, and it takes that kickoff; the rest are left out (see UNMATCHED)."""
    out, listed = {}, {}
    UNMATCHED[comp] = []
    try:
        games = espn.scoreboard(comp, days=days)
    except Exception as e:
        print(f"  ! ESPN odds {comp}: {e}")
        games = []
    for e in games:
        try:
            h, a = (e["home_name"], e["away_name"]) if comp == "NFL" else (resolve(e["home_name"]), resolve(e["away_name"]))
        except (SystemExit, Exception):
            continue
        listed.setdefault((h, a), []).append(e.get("date_utc"))
        dk = e.get("dk")
        if not dk or e.get("state") != "pre":
            continue
        rec = out.setdefault((h, a), {"date": e["date_utc"], "date_src": "espn", "date_est": False,
                                      "h2h": {}, "spreads": {}, "totals": {}, "updated": {}})
        for mk in ("h2h", "spreads", "totals"):
            if dk.get(mk):
                rec[mk]["draftkings"] = dk[mk]
    try:
        ks = kalshi_nfl() if comp == "NFL" else kalshi_soccer(comp, resolve)
    except Exception as e:
        print(f"  ! Kalshi {comp}: {e}")
        ks = {}
    for key, k in ks.items():
        rec = out.get(key)
        if rec is None:
            if k.get("date") is None:
                continue
            if comp == "NFL":  # the NFL slate prices nflverse's schedule: an exchange-only game is never used alone
                when = (k["date"], "kalshi", True)
            else:
                when = _confirm(key, k["date"], listed, known)
                if when is None:
                    if _in_window(k["date"], days):  # further out: listed nowhere yet, and off the slate anyway
                        UNMATCHED[comp].append(key)
                    continue
            rec = out.setdefault(key, {"date": when[0], "date_src": when[1], "date_est": when[2],
                                       "h2h": {}, "spreads": {}, "totals": {}, "updated": {}})
        elif k.get("date") is not None and abs(pd.Timestamp(rec["date"]) - pd.Timestamp(k["date"])) > pd.Timedelta(days=2):
            continue  # same teams, different game
        for mk in ("h2h", "spreads", "totals"):
            if k.get(mk):
                rec[mk]["kalshi"] = k[mk]
            if k.get(mk + "_buy"):
                rec[mk]["kalshi_buy"] = k[mk + "_buy"]
        if k.get("ladder"):
            rec.setdefault("ladder", {})["kalshi"] = k["ladder"]
        rec["kalshi"] = k.get("kalshi")
        if k.get("halves"):
            rec["halves"] = k["halves"]  # Kalshi's half-market quotes (halves.py)
    try:  # Polymarket US: joins the games already listed (its team codes never create a game on their own)
        from . import polymarket as PM
        ps = PM.nfl() if comp == "NFL" else PM.soccer(comp, resolve)
    except Exception as e:
        print(f"  ! Polymarket {comp}: {e}")
        ps = {}
    for key, p in ps.items():
        rec = out.get(key)
        if rec is None or (p.get("date") is not None and
                           abs(pd.Timestamp(rec["date"]) - pd.Timestamp(p["date"])) > pd.Timedelta(days=2)):
            continue
        for mk in ("h2h", "spreads", "totals"):
            for b, v in (p.get(mk) or {}).items():
                if v:
                    rec[mk][b] = v
        if (p.get("ladder") or {}).get("polymarket"):
            rec.setdefault("ladder", {})["polymarket"] = p["ladder"]["polymarket"]
        if p.get("pm"):
            rec["pm"] = p["pm"]  # which Polymarket event it is (for its closing prices)
    return out


def _dk_novig(rec: dict, market: str, sel: str, line):
    """DraftKings' no-vig chances for a market at the bet's line (same shape as ref_probs), or None."""
    try:
        if market in ("ML", "1X2"):
            v = (rec.get("h2h") or {}).get("draftkings") or {}
            sels = "HA" if market == "ML" else "HDA"
            return list(O.devig([v[s] for s in sels], "shin")) if all(s in v for s in sels) else None
        if market == "SPREAD":
            v = (rec.get("spreads") or {}).get("draftkings") or {}
            hl = float(line) if sel == "H" else -float(line)
            if "H" in v and "A" in v and abs(float(v["H"][0]) - hl) < 1e-6:
                return list(O.devig([v["H"][1], v["A"][1]], "mult"))
            return None
        if market in ("TOTAL", "OU25"):
            v = (rec.get("totals") or {}).get("draftkings") or {}
            if "OVER" in v and "UNDER" in v and abs(float(v["OVER"][0]) - float(line)) < 1e-6:
                return list(O.devig([v["OVER"][1], v["UNDER"][1]], "mult"))
    except (TypeError, ValueError, KeyError):
        return None
    return None


def _ladder_one(L: dict, market: str, sel: str, line):
    """(win, push, lose) for a bet at its exact line from one exchange's ladder of mid prices, or None. Half-point
    lines read straight off it; a whole-number line uses the half-point steps either side, whose difference is the
    push chance (what a converted main-line price gets least right, at 3, 7 or 42)."""
    if line is None:
        return None
    t = float(line)
    if market == "SPREAD":
        S = L.get("SPREAD") or {}  # home line h -> P(home covers h) = P(home margin > -h)
        t = -t if sel == "H" else t  # home covers when margin > t; the away side when margin < t
        win_side = sel == "H"
        over = lambda s: S.get(round(-s, 1))
    elif market in ("TOTAL", "OU25"):
        T = L.get(market) or {}
        win_side = sel == "OVER"
        over = lambda s: T.get(round(s, 1))
    else:
        return None
    if abs(t % 1 - 0.5) < 1e-9:
        q = over(t)
        if q is None:
            return None
        return (q, 0.0, 1 - q) if win_side else (1 - q, 0.0, q)
    hi, lo = over(t + 0.5), over(t - 0.5)
    if hi is None or lo is None or lo < hi - 0.02:
        return None  # a step missing, or the ladder out of order (stale)
    push = max(lo - hi, 0.0)
    return (hi, push, 1 - lo) if win_side else (1 - lo, push, hi)


def ladder_chances(rec: dict, market: str, sel: str, line, exclude: str | None = None):
    """(win, push, lose) for a bet at its exact line from the exchanges' own ladders, averaged over those that price
    it (Kalshi and Polymarket count the same: on 136 NFL games this season their closing moneylines were equally
    accurate, median gap 0.13 points), leaving out `exclude`. None when neither prices that line."""
    outs = [c for b in ("kalshi", "polymarket") if b != exclude
            for c in [_ladder_one((rec.get("ladder") or {}).get(b) or {}, market, sel, line)] if c]
    if not outs:
        return None
    return tuple(float(np.mean([c[i] for c in outs])) for i in range(3))


def ref_probs(rec: dict, market: str, sel: str, line, venue: str | None = None) -> list | None:
    """A bet's market as the venues OTHER than `venue` price it, averaged: each other exchange's mid price at the
    same line (from its ladder), and DraftKings' no-vig price at the same line. An exchange's own price is never
    the check on itself (after the fee it can never beat its own mid), and DraftKings alone isn't enough: at least
    one other exchange must have a tight price there. Returns the whole market: [home, away] (ML; SPREAD at the
    bet's line, home team's terms), [home, draw, away] (1X2) or [over, under] (TOTAL, OU25); else None."""
    lad = rec.get("ladder") or {}
    rows = []
    try:
        hl = None if market != "SPREAD" or line is None else round(float(line) if sel == "H" else -float(line), 1)
        ln = None if line is None else round(float(line), 1)
    except (TypeError, ValueError):
        return None
    for b in ("kalshi", "polymarket"):
        if b == venue:
            continue
        L = lad.get(b) or {}
        v = None
        if market == "ML" and L.get("ML"):
            v = [L["ML"]["H"], L["ML"]["A"]]
        elif market == "1X2" and L.get("1X2"):
            v = [L["1X2"][s] for s in "HDA"]
        elif market == "SPREAD" and hl is not None and hl in (L.get("SPREAD") or {}):
            p = L["SPREAD"][hl]
            v = [p, 1 - p]
        elif market in ("TOTAL", "OU25") and ln is not None and ln in (L.get(market) or {}):
            p = L[market][ln]
            v = [p, 1 - p]
        if v:
            rows.append(v)
    if not rows:
        return None
    dk = _dk_novig(rec, market, sel, line)
    if dk is not None and len(dk) == len(rows[0]) and all(np.isfinite(dk)):
        rows.append(dk)
    return [float(x) for x in np.mean(np.asarray(rows, float), axis=0)]


# ------------------------------------------------------------------------------- closing prices (for grading)
def event_markets(event_ticker: str) -> list[dict]:
    """Every market in a Kalshi event, open or finished (cached 30 days)."""
    key = f"kalshi:ev:{event_ticker}"
    hit = db.cache_get(key, 24 * 30)
    if hit is not None:
        return hit
    js = _get(f"{KALSHI}?event_ticker={event_ticker}&limit=1000")
    ms = [{k: m.get(k) for k in ("ticker", "yes_sub_title", "floor_strike")} for m in js.get("markets") or []]
    if ms:
        db.cache_put(key, ms)
    return ms


def _dollars(node):
    node = node or {}
    v = node.get("close_dollars")
    if v is None and node.get("close") is not None:  # older responses: cents
        v = float(node["close"]) / 100
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


_CLOSE_FAILS = [0]  # closing-price requests that failed (Kalshi's or Polymarket's): see close_fails()


def close_fails() -> int:
    """How many closing-price lookups have failed on a request so far (rate limits, timeouts). The grading compares
    this before and after a bet to leave it for the next run instead of saving it as unknown for good."""
    return _CLOSE_FAILS[0]


def note_close_fail() -> None:
    _CLOSE_FAILS[0] += 1


def close_mid(series: str, ticker: str | None, kickoff) -> float | None:
    """Kalshi's last mid price before kickoff (1-minute candles, else hourly), as a chance; None if unknown.
    Cached for good once fetched (call only after kickoff); a failed request isn't cached (see close_fails)."""
    if not ticker:
        return None
    ko = pd.Timestamp(kickoff)
    ko = ko.tz_localize("UTC") if ko.tzinfo is None else ko
    end = int(ko.timestamp())
    key = f"kalshi:close:{ticker}:{end}"
    hit = db.cache_get(key, 24 * 365)
    if hit is not None:
        return hit.get("p")
    p, failed = None, False
    for interval, back_h in ((1, 2), (60, 24)):
        try:
            js = _get(f"{KALSHI_API}/series/{series}/markets/{ticker}/candlesticks"
                      f"?start_ts={end - back_h * 3600}&end_ts={end}&period_interval={interval}")
        except Exception:
            failed = True
            continue
        for c in reversed(js.get("candlesticks") or []):
            if int(c.get("end_period_ts") or 0) > end:
                continue
            b, a = _dollars(c.get("yes_bid")), _dollars(c.get("yes_ask"))
            if b is not None and a is not None and 0 < b <= a and a - b <= CLOSE_GAP + 1e-9:
                p = (a + b) / 2
                break
        if p is not None:
            break
    if p is None and failed:
        note_close_fail()
        return None  # not remembered: a request failed (often Kalshi's rate limit), so it's tried again later
    db.cache_put(key, {"p": p})
    return p
