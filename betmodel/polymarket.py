"""Polymarket US (polymarket.us, the CFTC-regulated US exchange): free game prices from its official public API
(gateway.polymarket.us, no key needed to read).

  events   /v1/events?seriesId=..       a league's upcoming games, each with its headline market (NFL: the
                                        winner; soccer: home / draw / away)
  markets  /v1/markets?slug=..&slug=..  the NFL spread and total ladders and the soccer 2.5-goal total, by their
                                        slugs, which follow the game's (asc-<game>-neg-3pt5, tsc-<game>-total-44pt5)
A market quotes its "long" side (the away team in NFL, Yes, Over); the other side is bought at 1 - best bid.
A price is used only when the bid/ask gap is tight (freeodds.MAX_GAP), like Kalshi's.

Fee: takers pay coefficient x contracts x price x (1 - price). Each market carries its coefficient: 0.11, the app's
rate below $10,000 of 30-day taker volume (docs.polymarket.us/fees: 0.10 / 0.09 / 0.0695 at higher volume, and
0.0695 in an account's first 7 days). Buy prices here include it, so they compare straight with a sportsbook's
decimal odds. settings.json "fees": {"polymarket": 0.0695} overrides it (for example in your first week).

Records are in freeodds' shape: books 'polymarket' (mid prices, as fair odds: a sharp reference, like 'kalshi')
and 'polymarket_buy' (what a bet costs there, fee included: a place to bet), plus 'ladder' (mid chances at every
tight line, used to check another venue's price at the same line).
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from . import db

API = "https://gateway.polymarket.us/v1"
SERIES = {"NFL": 2, "EPL": 11, "LALIGA": 20, "SERIEA": 19, "UCL": 12, "UEL": 130}  # from /v1/sports
FEE = 0.11            # taker fee coefficient when a market doesn't carry one (Tier 1 on the app)
CACHE_H = 0.05        # 3 minutes, like Kalshi's
BATCH = 80            # slugs per markets request
SPREAD_N = range(0, 21)   # NFL spread ladder asked for: 0.5 to 20.5 either way
TOTAL_N = range(30, 61)   # NFL total ladder asked for: 30.5 to 60.5
NFL_CODES = {"LAR": "LA", "JAC": "JAX", "WSH": "WAS"}  # Polymarket -> nflverse, where they differ


def _get(path: str):
    req = urllib.request.Request(API + path, headers={"User-Agent": "Mozilla/5.0 (oddsea)"})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code != 429 or i == 2:
                raise
            time.sleep(1 + 2 * i)  # rate limited (25 requests a second): wait, then try again, as their docs say


def fee_override() -> float | None:
    """settings.json "fees": {"polymarket": x}, if set (read once per lookup, not per market)."""
    try:
        from .slate import user_config
        v = (user_config().get("fees") or {}).get("polymarket")
        return None if v is None else float(v)
    except Exception:
        return None


def fee_coef(m: dict | None, override: float | None = None) -> float:
    """The taker fee coefficient: the settings override if given, else the market's own, else FEE."""
    if override is not None:
        return override
    try:
        return float((m or {}).get("fee"))
    except (TypeError, ValueError):
        return FEE


def buy_odds(price, coef: float = FEE) -> float | None:
    """Decimal odds for buying one side at `price` (dollars per $1 contract), the taker fee included."""
    try:
        p = float(price)
    except (TypeError, ValueError):
        return None
    if not 0 < p < 1:
        return None
    return 1 / (p + coef * p * (1 - p))


def _slim(m: dict) -> dict:
    q = lambda k: (m.get(k) or {}).get("value")
    long_team = next(((s.get("team") or {}).get("abbreviation") for s in m.get("marketSides") or [] if s.get("long")),
                     None)
    return {"slug": m.get("slug"), "type": m.get("sportsMarketType"), "line": m.get("line"), "bid": q("bestBidQuote"),
            "ask": q("bestAskQuote"), "fee": m.get("feeCoefficient"), "long_team": long_team}


def _quote(m: dict | None):
    """(bid, ask) when the quote is tight enough to trust, else None."""
    from .freeodds import MAX_GAP
    if not m:
        return None
    try:
        b, a = float(m["bid"]), float(m["ask"])
    except (TypeError, ValueError, KeyError):
        return None
    if not (0 < b <= a < 1) or a - b > MAX_GAP + 1e-9:
        return None
    return b, a


def events(comp: str, days: int = 9) -> list[dict]:
    """A league's games starting from 4 hours ago to `days` ahead, with their headline markets (cached 3 min)."""
    sid = SERIES.get(comp)
    if sid is None:
        return []
    key = f"pmus:ev:{comp}"
    hit = db.cache_get(key, CACHE_H)
    if hit is not None:
        return hit
    now = pd.Timestamp.now(tz="UTC")
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    lo, hi = (now - pd.Timedelta(hours=4)).strftime(fmt), (now + pd.Timedelta(days=days)).strftime(fmt)
    out, off = [], 0
    for _ in range(10):
        js = _get(f"/events?seriesId={sid}&closed=false&limit=100&offset={off}&startTimeMin={lo}&startTimeMax={hi}")
        evs = js.get("events") or []
        for e in evs:
            out.append({"slug": e.get("slug"), "start": e.get("startTime") or e.get("startDate"),
                        "teams": [{k: t.get(k) for k in ("name", "abbreviation", "safeName", "alias")}
                                  for t in e.get("teams") or []],
                        "markets": [_slim(m) for m in e.get("markets") or []]})
        if len(evs) < 100:
            break
        off += 100
    db.cache_put(key, out)
    return out


def by_slug(slugs: list[str], workers: int = 4) -> dict:
    """{slug: market} for the slugs that exist (the API leaves unknown ones out). Batched, cached 3 minutes."""
    parts = [slugs[i:i + BATCH] for i in range(0, len(slugs), BATCH)]

    def one(part):
        key = "pmus:mk:" + hashlib.md5("|".join(part).encode()).hexdigest()
        hit = db.cache_get(key, CACHE_H)
        if hit is not None:
            return hit
        js = _get(f"/markets?closed=false&limit={2 * BATCH}&" + "&".join(f"slug={s}" for s in part))
        ms = [_slim(m) for m in js.get("markets") or []]
        db.cache_put(key, ms)
        return ms
    out = {}
    with ThreadPoolExecutor(workers) as ex:
        for ms in ex.map(one, parts):
            out.update({m["slug"]: m for m in ms if m.get("slug")})
    return out


def _start(e: dict):
    try:
        return pd.Timestamp(e["start"]).tz_convert(None)
    except (TypeError, ValueError, KeyError):
        return None


def _main(ladder: dict):
    """The line whose chance is closest to 50% (the 'main' line), from {line: (chance, ...)}."""
    pts = [(x, v) for x, v in ladder.items() if 0.03 < v[0] < 0.97]
    return min(pts, key=lambda t: abs(t[1][0] - 0.5)) if pts else None


def nfl(days: int = 9) -> dict:
    """{(home, away): record} for the NFL (team codes as nflverse's)."""
    from .odds_api import NFL_TEAMS
    games = {}
    for e in events("NFL", days):
        sl = str(e.get("slug") or "")
        bits = sl.split("-")  # nfl-car-tb-2026-11-30: the away team first
        if len(bits) < 6 or bits[0] != "nfl":
            continue
        a_ab, h_ab = bits[1], bits[2]

        def code(ab):
            for t in e["teams"]:
                if str(t.get("abbreviation") or "").lower() == ab and t.get("name") in NFL_TEAMS:
                    return NFL_TEAMS[t["name"]]
            return NFL_CODES.get(ab.upper(), ab.upper())
        ml = next((m for m in e["markets"] if m.get("type") == "football_team_full_game_winner"), None)
        games[sl] = {"home": code(h_ab), "away": code(a_ab), "h_ab": h_ab, "date": _start(e), "ml": ml}
    slugs = []
    for sl in games:
        slugs += [f"asc-{sl}-{s}-{n}pt5" for n in SPREAD_N for s in ("neg", "pos")]
        slugs += [f"tsc-{sl}-total-{n}pt5" for n in TOTAL_N]
    ms = by_slug(slugs) if slugs else {}
    ov = fee_override()
    out = {}
    for sl, g in games.items():
        rec = {"date": g["date"], "h2h": {}, "spreads": {}, "totals": {}, "ladder": {"polymarket": {}}}
        lad = rec["ladder"]["polymarket"]
        m = g["ml"]
        q = _quote(m)
        if q:
            b, a = q
            long_home = str(m.get("long_team") or "").lower() == g["h_ab"]
            ph = (b + a) / 2 if long_home else 1 - (b + a) / 2
            c = fee_coef(m, ov)
            rec["h2h"]["polymarket"] = {"H": 1 / ph, "A": 1 / (1 - ph)}
            rec["h2h"]["polymarket_buy"] = {"H": buy_odds(a if long_home else 1 - b, c),
                                            "A": buy_odds(1 - b if long_home else a, c)}
            lad["ML"] = {"H": ph, "A": 1 - ph}
        sp = {}  # home line -> (P(home covers), price to buy home, price to buy away, fee)
        for n in SPREAD_N:
            for s in ("neg", "pos"):
                m = ms.get(f"asc-{sl}-{s}-{n}pt5")
                q = _quote(m)
                if not q or m.get("line") is None:
                    continue
                b, a = q
                ln, p = float(m["line"]), (b + a) / 2
                if str(m.get("long_team") or "").lower() == g["h_ab"]:  # Yes = the home team covers `ln`
                    sp[round(ln, 1)] = (p, a, 1 - b, fee_coef(m, ov))
                else:                                                    # Yes = the away team covers `ln`
                    sp[round(-ln, 1)] = (1 - p, 1 - b, a, fee_coef(m, ov))
        if sp:
            lad["SPREAD"] = {h: v[0] for h, v in sp.items()}
            mn = _main(sp)
            if mn:
                h, (p, bh, ba, c) = mn
                rec["spreads"]["polymarket"] = {"H": (h, 1 / p), "A": (-h, 1 / (1 - p))}
                rec["spreads"]["polymarket_buy"] = {"H": (h, buy_odds(bh, c)), "A": (-h, buy_odds(ba, c))}
        tt = {}  # total line -> (P(over), price to buy over, price to buy under, fee)
        for n in TOTAL_N:
            m = ms.get(f"tsc-{sl}-total-{n}pt5")
            q = _quote(m)
            if q and m.get("line") is not None:
                b, a = q
                tt[round(float(m["line"]), 1)] = ((b + a) / 2, a, 1 - b, fee_coef(m, ov))
        if tt:
            lad["TOTAL"] = {t: v[0] for t, v in tt.items()}
            mn = _main(tt)
            if mn:
                t, (p, bo, bu, c) = mn
                rec["totals"]["polymarket"] = {"OVER": (t, 1 / p), "UNDER": (t, 1 / (1 - p))}
                rec["totals"]["polymarket_buy"] = {"OVER": (t, buy_odds(bo, c)), "UNDER": (t, buy_odds(bu, c))}
        for mk in ("h2h", "spreads", "totals"):  # drop a side whose buy price couldn't be worked out
            v = rec[mk].get("polymarket_buy")
            if v and any((x[1] if isinstance(x, tuple) else x) is None for x in v.values()):
                rec[mk].pop("polymarket_buy")
        if rec["h2h"] or rec["spreads"] or rec["totals"]:
            out[(g["home"], g["away"])] = rec
    return out


def soccer(comp: str, resolve, days: int = 9) -> dict:
    """{(home, away): record} for one soccer competition (team names resolved to the model's by `resolve`)."""
    games = {}
    for e in events(comp, days):
        sl = str(e.get("slug") or "")
        bits = sl.split("-")  # epl-liv-sun-2026-12-02: the home team first
        if len(bits) < 6:
            continue
        h_ab, a_ab = bits[1], bits[2]

        def name(ab):
            t = next((t for t in e["teams"] if str(t.get("abbreviation") or "").lower() == ab), None)
            for nm in ([t.get("name"), t.get("safeName"), t.get("alias")] if t else []):
                if not nm:
                    continue
                try:
                    return resolve(nm)
                except (SystemExit, Exception):
                    continue
            return None
        h, a = name(h_ab), name(a_ab)
        if h is None or a is None or h == a:
            continue
        win = {str(m.get("slug") or "").rsplit("-", 1)[-1]: m for m in e["markets"]
               if m.get("type") == "soccer_team_full_time_winner"}
        games[sl] = {"home": h, "away": a, "date": _start(e), "H": win.get(h_ab), "D": win.get("draw"),
                     "A": win.get(a_ab)}
    ms = by_slug([f"tsc-{sl}-2pt5" for sl in games]) if games else {}
    ov = fee_override()
    out = {}
    for sl, g in games.items():
        rec = {"date": g["date"], "h2h": {}, "spreads": {}, "totals": {}, "ladder": {"polymarket": {}}}
        lad = rec["ladder"]["polymarket"]
        qs = {s: _quote(g[s]) for s in "HDA"}
        if all(qs.values()):
            mids = {s: (qs[s][0] + qs[s][1]) / 2 for s in "HDA"}
            tot = sum(mids.values())
            rec["h2h"]["polymarket"] = {s: tot / mids[s] for s in "HDA"}
            rec["h2h"]["polymarket_buy"] = {s: buy_odds(qs[s][1], fee_coef(g[s], ov)) for s in "HDA"}
            lad["1X2"] = {s: mids[s] / tot for s in "HDA"}
        m = ms.get(f"tsc-{sl}-2pt5")
        q = _quote(m)
        if q:
            b, a = q
            p, c = (b + a) / 2, fee_coef(m, ov)
            rec["totals"]["polymarket"] = {"OVER": (2.5, 1 / p), "UNDER": (2.5, 1 / (1 - p))}
            rec["totals"]["polymarket_buy"] = {"OVER": (2.5, buy_odds(a, c)), "UNDER": (2.5, buy_odds(1 - b, c))}
            lad["OU25"] = {2.5: p}
        if rec["h2h"] or rec["totals"]:
            out[(g["home"], g["away"])] = rec
    return out


def warm(comps: list[str]) -> None:
    """Fetch every competition's games at once (a run's later lookups then come from the 3-minute cache)."""
    with ThreadPoolExecutor(6) as ex:
        list(ex.map(lambda c: _safe(events, c), comps))


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None  # the normal lookup tries again and reports any problem
