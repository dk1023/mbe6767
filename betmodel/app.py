"""OddSea (package: betmodel) Shiny app - a sports-app style board. Nothing runs until you press "Run model".

Start it with app.bat (or: python -m betmodel app).
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import json
import re

import numpy as np
import pandas as pd
from shiny import App, reactive, render, ui

from . import cloud, db, engine, halves as HV, history as H, odds as O, props as PR, slate, theme as T

LOCAL_TZ = _dt.datetime.now().astimezone().tzinfo
BOOKS = {"draftkings": "DraftKings", "kalshi_buy": "Kalshi", "polymarket_buy": "Polymarket", "fanduel": "FanDuel",
         "pinnacle": "Pinnacle (sharp)", "kalshi": "Kalshi mid (sharp)", "polymarket": "Polymarket mid (sharp)",
         "betfair_ex_eu": "Betfair Exchange", "Betfair Exchange": "Betfair Exchange", "consensus": "Consensus",
         "PaddyPower": "Paddy Power", "Bet365": "Bet365", "Avg": "Market average"}
BOOK_ORDER = ["draftkings", "kalshi_buy", "polymarket_buy", "kalshi", "polymarket", "fanduel", "pinnacle",
              "betfair_ex_eu", "Betfair Exchange", "PaddyPower", "Bet365", "consensus", "Avg"]
VENUE_OTHERS = {"kalshi_buy": "Polymarket's mid price and DraftKings' no-vig price",
                "polymarket_buy": "Kalshi's mid price and DraftKings' no-vig price"}
COMP_NAMES = {"NFL": "NFL", "EPL": "Premier League", "LALIGA": "La Liga", "SERIEA": "Serie A",
              "UCL": "Champions League", "UEL": "Europa League"}

CSS = T.CSS  # the stylesheet lives in theme.py (shared with the phone page)


# ---------------------------------------------------------------------------------- helpers
def amer(dec):
    return O.to_american(dec) if dec is not None and np.isfinite(dec) and dec > 1 else "-"


def pct(x, d=0):
    return "-" if x is None or not np.isfinite(x) else f"{100 * x:.{d}f}%"


def ev_span(ev):
    if ev is None or not np.isfinite(ev):
        return ui.span("-")
    if abs(ev) < 0.0005:  # not '-0.0%'
        return ui.span("0.0%", class_="ev-neg")
    return ui.span(f"{O.spct(ev)}", class_="ev-pos" if ev > 0 else "ev-neg")


SHARP_ONLY = ("kalshi", "polymarket")  # the exchanges' mid prices: the sharp reference, not prices you can bet


def local(ts):
    if ts is None or (not isinstance(ts, pd.Timestamp) and pd.isna(ts)):
        return None
    t = pd.Timestamp(ts)
    if pd.isna(t):
        return None
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return t.tz_convert(LOCAL_TZ)


def when(d):
    """Kickoff in the viewer's local time, e.g. 'Sun 22 Nov, 1:00 PM'."""
    t = local(d.get("kickoff"))
    if t is None:
        return pd.Timestamp(d["date"]).strftime("%a %d %b")
    return t.strftime("%a %d %b, %I:%M %p").replace(", 0", ", ")


def day_key(d):
    t = local(d.get("kickoff"))
    return (t.date() if t is not None else pd.Timestamp(d["date"]).date())


NFL_LOGO = "https://a.espncdn.com/i/teamlogos/nfl/500/{}.png"  # ESPN's own logo files, by its team code
NFL_ESPN_CODE = {"LA": "lar", "WAS": "wsh"}                     # nflverse -> ESPN where they differ


def team_meta(d, side):
    e = d.get("espn") or {}
    if d["sport"] == "nfl":
        name = e.get(f"{side}_short") or d[side]
        abbr = d[side]
        # a game the run's ESPN window didn't include (earlier in the week) still gets its team's logo
        lg = e.get(f"{side}_logo") or NFL_LOGO.format(NFL_ESPN_CODE.get(abbr, str(abbr).lower()))
    else:
        name = e.get(f"{side}_display") or d[side]
        abbr = d[side]
        lg = e.get(f"{side}_logo")
    return {"name": name, "abbr": abbr, "logo": lg, "rec": e.get(f"{side}_record") or "",
            "score": e.get(f"{side}_score")}


def status(d):
    e = d.get("espn") or {}
    st = e.get("state")
    if st == "in":
        return ui.span(f"LIVE  {e.get('status') or ''}", class_="live gstat")
    if st == "off" and e.get("status"):  # postponed / cancelled / abandoned: ESPN's word for it, never "Final"
        return ui.span(e["status"], class_="gstat")
    if st == "post" or d.get("final"):
        return ui.span("Final", class_="gstat")
    return ui.span(when(d), class_="gstat")


ESPN_LOGOS = "https://a.espncdn.com/i/teamlogos/"


def logo_src(url, px: int = 80):
    """ESPN's logo files are 500 pixels square (70-150 KB each); its own image service sends them at the size shown
    (about a tenth of the bytes). Any other address is used as it is."""
    if url and url.startswith(ESPN_LOGOS) and url.lower().endswith(".png") and "?" not in url:
        return f"https://a.espncdn.com/combiner/i?img=/i/teamlogos/{url[len(ESPN_LOGOS):]}&h={px}&w={px}"
    return url


def logo(url, fallback="", lazy=True, px: int = 80):
    """A team's logo (px: the size fetched, about 3x the size shown for sharp phone screens)."""
    if not url:  # no logo from ESPN: a neutral badge keeps the names lined up
        return ui.span(str(fallback)[:3].upper(), class_="nologo") if fallback else ui.span()
    return ui.tags.img(src=logo_src(url, px), loading="lazy" if lazy else "eager", decoding="async", alt="")


def side_name(d, home_margin):
    """'PHI by 3.5' from a home-margin number."""
    if abs(home_margin) < 0.05:
        return "Pick'em"
    return f"{d['home'] if home_margin > 0 else d['away']} by {abs(home_margin):.1f}"


def venue_price(b) -> str:
    """For a Kalshi / Polymarket bet, the contract price to pay at most (exchanges show prices, not odds), e.g.
    ' (buy at 48¢ or less; fee included in the odds)'; '' for a sportsbook."""
    from . import freeodds
    c = freeodds.contract_price((b or {}).get("odds"), (b or {}).get("book"))
    if c is None:
        return ""
    cs = f"{c:.0f}" if abs(c - round(c)) < 0.05 else f"{c:.1f}"
    return f" (buy at {cs}¢ or less; the odds include the fee)"


def tracked_note(p: dict, t: dict | None) -> str:
    """'Tracked at Over 45.5, -110 at DraftKings (logged on an earlier run)' when the bet logged earlier has another
    line, price or venue than this card shows now; '' when it's the same bet at the same price."""
    def num(x):
        try:
            x = float(x)
        except (TypeError, ValueError):
            return None
        return x if np.isfinite(x) else None
    if not t:
        return ""
    lp, lt = num(p.get("line")), num(t.get("line"))
    same_line = lp == lt or (lp is not None and lt is not None and abs(lp - lt) < 1e-9)
    if same_line and amer(num(p.get("odds"))) == amer(num(t.get("odds"))) and p.get("book") == t.get("book"):
        return ""
    return (f"Tracked at {engine.describe_bet(t)}, {amer(num(t.get('odds')))} at {BOOKS.get(t.get('book'), t.get('book'))} "
            "(logged on an earlier run; the record grades that bet)")


def venue_prices(d, b) -> list[tuple[str, float]]:
    """The same bet (market, side, line) at each place you bet - DraftKings, Kalshi, Polymarket - as
    [(book, decimal odds)], best price first. Only venues with that exact line count."""
    from .odds_api import BETTABLE
    if not d or not b:
        return []
    mkt, sel, line = b.get("market"), str(b.get("selection")), b.get("line")
    same = lambda a, c: a is not None and c is not None and abs(float(a) - float(c)) < 1e-9
    out = []
    if mkt == "PROP":
        from . import props as P
        pl, st, sd, _ = P.split_selection(sel) if "player" not in b else (b["player"], b["stat"], b["side"], None)
        out = [(x.get("book") or "draftkings", float(x["odds"])) for x in d.get("props") or []
               if x.get("player") == pl and x.get("stat") == st and x.get("side") == sd and same(x.get("line"), line)]
    elif d.get("sport") == "nfl":
        for bk, e in (d.get("books") or {}).items():
            price = None
            if mkt == "SPREAD" and e.get("spread"):
                s = e["spread"]
                if sel == d["home"] and same(s["home_pt"], line):
                    price = s["home_price"]
                elif sel == d["away"] and same(s["away_pt"], line):
                    price = s["away_price"]
            elif mkt == "TOTAL" and e.get("total") and same(e["total"]["pt"], line):
                price = e["total"]["over_price" if sel == "OVER" else "under_price"]
            elif mkt == "ML" and e.get("ml") and sel in (d["home"], d["away"]):
                price = e["ml"]["home_price" if sel == d["home"] else "away_price"]
            if price:
                out.append((bk, float(price)))
    elif mkt == "1X2" and sel in ("H", "D", "A"):
        out = [(bk, float(v["HDA".index(sel)])) for bk, v in (d.get("books1x2") or {}).items()]
    elif mkt == "OU25":
        i, oa = (0 if sel == "OVER" else 1), d.get("ou_alt") or {}
        src = oa.get("books") if line is not None and same(oa.get("line"), line) else (
            d.get("booksou") if line is None or same(line, 2.5) else {})
        out = [(bk, float(v[i])) for bk, v in (src or {}).items()]
    best = {}
    for bk, o in out:
        if bk in BETTABLE and o > 1 and o > best.get(bk, 0):
            best[bk] = o
    return sorted(best.items(), key=lambda t: -t[1])


def prices_line(d, b) -> str:
    """'Prices: Kalshi -108 (buy at 51¢ or less) · DraftKings -110 · Polymarket -112' when 2+ venues have the bet."""
    vs = venue_prices(d, b)
    if len(vs) < 2:
        return ""
    return "Prices: " + " · ".join(f"{BOOKS.get(bk, bk)} {amer(o)}{venue_price({'odds': o, 'book': bk})}"
                                   .replace("; the odds include the fee", "") for bk, o in vs)


def earlier_block(res, unit, onclick=None):
    """Bets to take: recommended bets from earlier runs that are still open and not started (engine.open_earlier),
    with the price they were found at. None when there are none."""
    rows = engine.open_earlier(res)
    if not rows:
        return None
    games = {engine.game_id(x): (i, x) for i, x in enumerate(res.games)}
    body, sheets, show = [], [], 6  # the first few; a button shows the rest (a long list pushed the rest down a phone)
    for n, p in enumerate(rows[:60]):
        gi = games.get(f"{p['sport']}|{p['home']}|{p['away']}")
        match = f"{p['away']} @ {p['home']}" if p["sport"] == "nfl" else f"{p['home']} v {p['away']}"
        when_txt = when(gi[1]) if gi else pd.Timestamp(p["game_date"]).strftime("%a %d %b")
        units = (p.get("stake") or 0) / unit if unit else 0
        nav = onclick(gi[0], gi[1]) if (onclick and gi) else None
        sid = sheet_id("e", n, p["sport"], p["home"], p["away"])
        try:  # tapping the row opens its sheet (and the sheet has the game page button)
            sh = logged_sheet(gi[1] if gi else None, p, sid, unit, open_js=nav)
        except Exception:
            sh = None
        if sh is not None:
            sheets.append(sh)
        body.append(ui.tags.tr(
            ui.tags.td(match, ui.tags.small(when_txt)),
            ui.tags.td(ui.tags.b(engine.describe_bet(p)),
                       ui.tags.small(f"found at {amer(p['odds'])} on {BOOKS.get(p['book'], p['book'])}"
                                     f"{venue_price(p)} · edge then {O.spct(p['edge'])}" if p.get("edge") is not None else "")),
            ui.tags.td(ui.tags.b(f"{amer(p['odds'])} or better"), ui.tags.small(f"{units:g}u")),
            onclick=f"bmSheet('{sid}', event)" if sh is not None else nav, class_="more" if n >= show else None,
            **({"tabindex": "0", "data-tap": ""} if sh is not None or nav else {})))
    more = (ui.tags.button(f"Show all {len(body)}", type="button", class_="morebtn",
                           onclick="this.closest('.earlier').classList.add('all'); this.remove();")
            if len(body) > show else None)
    return ui.div(ui.h6(f"Still open from earlier runs ({len(rows)})"), ui.tags.table(
        ui.tags.thead(ui.tags.tr(*[ui.tags.th(h) for h in ("Game", "Bet", "Take at")])),
        ui.tags.tbody(*body), class_="bk"), more,
        ui.div("Recommended on an earlier run and still open: this run didn't list them again, usually because it "
               "couldn't see their price (DraftKings' prop prices come from your PC). Each is still worth taking at "
               "the price shown or better; check it first. They're tracked in the Pick tracker. Tap one for the "
               "numbers behind it.", class_="note"),
        *sheets, class_="sect panel earlier")


def track_line() -> str:
    """The recommended bets' record so far, led by how often their price beat the exchanges' closing price (the
    sign of a real edge); '' until one has a closing price."""
    from . import picks as PK, tracker as TR
    try:
        allp = db.picks()
        st = TR.stats(PK.main_picks(allp)) if len(allp) else None
    except Exception:
        return ""
    if not st or not st["n_clv"]:
        return ""
    wl = f"{st['w']}-{st['l']}" + (f"-{st['p']}" if st["p"] else "")
    return (f"Recommended bets so far beat the exchanges' closing price {st['beat']} times in {st['n_clv']} "
            f"(average {O.spct(st['clv'])}) and went {wl} ({TR._money(st['pnl'])}). Beating the close is the sign "
            "of a real edge; win-loss over a few dozen bets is mostly luck.")


def bets_head(recs, unit):
    """The box over the Bets to take cards (PC app and phone page): how many bets, their total stake, the rule for
    taking them, and the recommended bets' closing-price record (track_line). With no bets, just the record."""
    rec = track_line()
    if not recs:
        return ui.div(ui.div(rec, class_="s"), class_="bm-sum") if rec else None
    tot = sum(float(p.get("units") or (p.get("stake") or 0) / unit) for p in recs)
    n = len(recs)
    return ui.div(ui.div(f"{n} bet{'' if n == 1 else 's'} to take · {tot:g}u (${tot * unit:,.2f}) in all", class_="t"),
                  ui.div("Take each one only at the price shown or better; if the price has moved past that, skip it.",
                         class_="s"),
                  ui.div(rec, class_="s") if rec else None, class_="bm-sum")


def ordered_books(books: dict):
    return sorted(books, key=lambda b: BOOK_ORDER.index(b) if b in BOOK_ORDER else 99)


def click(js_input, value):
    return f"Shiny.setInputValue('{js_input}', {json.dumps(value)}, {{priority: 'event'}})"


def status_bar(r):
    """The chips under the header: when the model ran, when scores last updated, games, bets, credits."""
    if r is None:
        return ui.div(ui.span("Nothing has run yet. Press ", ui.tags.b("Run model"), " - nothing runs until you do.",
                              class_="schip"), class_="statusline")
    ran = pd.Timestamp(r.ran_at)
    old = pd.Timestamp.now() - ran > pd.Timedelta(hours=12)
    chips = [ui.span(ui.span(class_="dot old" if old else "dot"), "Model run ",
                     ui.tags.b(ran.strftime("%a %d %b, %I:%M %p").replace(", 0", ", ")), class_="schip",
                     title="Prices and injuries are as of this run" + (" (over 12 hours ago)" if old else ""))]
    sc = getattr(r, "scores_at", None)
    if sc is not None:
        chips.append(ui.span("Scores ", ui.tags.b(pd.Timestamp(sc).strftime("%a %I:%M %p").replace(" 0", " ")),
                             " · free", class_="schip"))
    chips.append(ui.span(ui.tags.b(str(len(r.games))), " games", class_="schip"))
    n = len(engine.bettable(r))
    chips.append(ui.span(ui.tags.b(str(n)), " bet recommended" if n == 1 else " bets recommended",
                         class_="schip hl" if n else "schip"))
    if r.credits_left is not None:
        chips.append(ui.span(ui.tags.b(str(r.credits_left)), " Odds API credits left", class_="schip"))
    return ui.div(*chips, class_="statusline")


# ---------------------------------------------------------------------------------- game list
def outcome_chances(d, p=None) -> list[float] | None:
    """The chance of each result behind a game's call, in chance_parts order: the simulated games the call comes
    from (the blend of model and market). A game under way without them: the chances saved before kickoff (the
    NFL: the called side's saved chance and the rest). None without a prediction."""
    from . import results as R
    p = game_prediction(d) if p is None else p
    if not p:
        return None
    s = p.get("sim")
    if s and s.get("n"):
        h, dr, a = s["home_wins"] / s["n"], s["ties"] / s["n"], s["away_wins"] / s["n"]
    elif d["sport"] == "nfl":
        if p.get("prob") is None or p.get("result") not in ("H", "A"):
            return None
        h = float(p["prob"]) if p["result"] == "H" else 1 - float(p["prob"])
        a, dr = 1 - h, 0.0
    else:
        if engine.priced_before_kickoff(d):
            p3 = R.blend_soccer(d.get("p_model"), d.get("sharp_1x2"))[0]
        else:
            r = _stored_pregame(d)
            p3 = None if r is None else R.blend_soccer([r.p_home, r.p_draw, r.p_away], [r.m_home, r.m_draw, r.m_away])[0]
        if p3 is None or any(x is None or pd.isna(x) for x in p3):
            return None
        h, dr, a = (float(x) for x in p3)
    return [a, h] if d["sport"] == "nfl" else [h, dr, a]


def market_chances(d) -> list[float] | None:
    """The market's own chances (no vig), in chance_parts order; None without a market price."""
    if d["sport"] == "nfl":
        wk = d.get("win_market")
        return None if wk is None or not np.isfinite(wk) else [1 - float(wk), float(wk)]
    ps = d.get("sharp_1x2")
    return [float(x) for x in ps] if ps and all(x is not None and np.isfinite(x) for x in ps) else None


BET_VENUES = ("draftkings", "kalshi_buy", "polymarket_buy")  # where the user can bet


def data_quality(d) -> dict:
    """How complete a game's inputs were: level 'full' (market prices and the key team news), 'part' (priced, but
    something is missing or estimated), 'none' (no market price: the model alone). Plus what it had and lacked."""
    books = d.get("books") if d["sport"] == "nfl" else d.get("books1x2")
    venues = [BOOKS.get(b, b) for b in BET_VENUES if b in (books or {})]
    has_mkt = market_chances(d) is not None
    have, lack = [], []
    if venues:
        have.append(", ".join(venues))
    if d["sport"] == "nfl":
        (have if d.get("injuries") else lack).append("ESPN injury report")
        if d.get("weather"):
            have.append("weather forecast")
    else:
        ab = d.get("absences") or {}
        if d.get("lineup") or ab.get(d["home"]) or ab.get(d["away"]) or d.get("comp") == "EPL":
            have.append("absences")
        else:
            lack.append("absences and lineups")
    if d.get("kickoff_est"):
        lack.append("confirmed kickoff time")
    level = "none" if not has_mkt else "part" if lack else "full"
    return {"level": level, "venues": venues, "have": have, "lack": lack, "priced_at": d.get("priced_at")}


def priced_text(ts, short=False) -> str:
    t = local(ts)
    if t is None:
        return ""
    return t.strftime("%a %I:%M %p").replace(" 0", " ") if short else t.strftime("%a %d %b, %I:%M %p").replace(", 0", ", ")


def quality_line(d):
    """The card's last line: when its prices were taken, where, and what was missing (a dot: green complete, amber
    something missing, grey no market)."""
    q = data_quality(d)
    when_ = priced_text(q["priced_at"], short=True)
    if q["level"] == "none":
        txt = "No market price yet: model only"
    else:
        n = len(q["venues"])
        txt = (f"Prices {when_}" if when_ else "Priced") + (f" · {n} venue{'s' if n != 1 else ''}" if n else "")
        if q["lack"]:
            txt += " · no " + q["lack"][0]
    title = ("Inputs: " + "; ".join(q["have"]) if q["have"] else "No inputs") + \
            (". Missing: " + "; ".join(q["lack"]) if q["lack"] else "")
    return ui.div(ui.span(ui.span(class_=f"qdot {q['level']}" if q["level"] != "full" else "qdot"), txt, title=title),
                  class_="gmeta")


def chance_strip(d, p=None):
    """The card's chances: a thin bar split by result with each number written under it (what the call is made
    from), and the market's chance for the called side beside it for comparison."""
    probs = outcome_chances(d, p)
    if probs is None:
        return None
    parts = chance_parts(d)
    nums = chance_nums(probs, parts)
    return ui.div(chance_bar(probs, parts), ui.div(*nums, class_="plab"), class_="pstrip",
                  title="Chance of each result: the model blended with the market (what the call uses)")


def card_line(d, p=None):
    """Under the chances: the call (its tick or cross once final), the likeliest exact score with its own, much
    smaller, chance, and the market's chance for the same result."""
    from . import results as R
    p = game_prediction(d) if p is None else p
    if not p:
        return ui.div(ui.span("No prediction: no prices yet", class_="muted"), class_="gline")
    sc, sp = p.get("score_text"), p.get("score_prob")
    left = ui.span(ui.tags.b(R.result_words(p)), ui.span(class_="pmark"),
                   *([f" · likeliest score {sc}", f" ({sp:.1%})" if sp is not None else ""] if sc else []))
    mk = market_chances(d)
    idx = {k: n for n, (k, _) in enumerate(chance_parts(d))}.get({"H": "h", "D": "d", "A": "a"}.get(p.get("result")))
    right = "Market: no price yet" if mk is None else f"Market {pct(mk[idx])}" if idx is not None else ""
    return ui.div(left, ui.span(right, title="The market's own chance (no vig) for the same result"), class_="gline")


def game_card(i, d, active, onclick=None, sheet=None):
    """onclick: override for the static snapshot page (default talks to the live Shiny app). sheet: the id of the
    game's bet sheet, opened by tapping its bet line, with onclick as its game page button (the phone page: the
    sheet on the game's own page). Default: the app's game list keeps one per game (list_sheets).
    The card: league and kickoff, the teams (live score once under way), the chance of each result as a split bar
    with its numbers, the likeliest exact score kept apart from them, the market's view, the bet and its label,
    and when and where it was priced."""
    h, a = team_meta(d, "home"), team_meta(d, "away")
    st = (d.get("espn") or {}).get("state")
    show_score = st in ("in", "post")
    top = [ui.span(ui.span(COMP_NAMES.get(d["comp"], d["comp"]), class_="compchip"), " ", status(d))]
    if d.get("pick"):
        top.append(ui.span(f"VALUE {O.spct(d['best']['edge'])}", class_="vbadge"))
    loser = None  # dim the beaten side once it's final
    if st == "post":
        try:
            hs_, as_ = int(h["score"]), int(a["score"])
            loser = "home" if hs_ < as_ else "away" if as_ < hs_ else None
        except (TypeError, ValueError):
            pass

    def row(t, side):
        return ui.div(logo(t["logo"], t["abbr"]), ui.span(t["name"], class_="nm"), ui.span(t["rec"], class_="rec"),
                      ui.span(t["score"] if show_score and t["score"] is not None else "", class_="sc",
                              **{"data-side": side}), class_="trow lose" if side == loser else "trow")
    p = game_prediction(d)
    (first, fs), (second, ss) = ((a, "away"), (h, "home")) if d["sport"] == "nfl" else ((h, "home"), (a, "away"))
    gid = engine.game_id(d)
    return ui.div(ui.div(*top, class_="gtop"), row(first, fs), row(second, ss), chance_strip(d, p), card_line(d, p),
                  best_line(d, sheet or sheet_id("l", gid), onclick if sheet else None),
                  half_line(d, sheet_id("h", gid) if sheet else sheet_id("lh", gid), onclick if sheet else None),
                  quality_line(d),
                  class_="gcard active" if active else "gcard",
                  onclick=onclick or (f"bmActive({i}); " + click("pick_game", str(i)) + OPEN), id=f"c{i}",
                  tabindex="0", role="button",
                  **{"data-comp": d["comp"], "data-kind": game_kind(d), "data-tap": "",
                     "data-q": f"{h['name']} {a['name']} {d['home']} {d['away']} {COMP_NAMES.get(d['comp'], d['comp'])}"
                     .lower(),
                     "aria-label": f"{a['name']} at {h['name']}" if d["sport"] == "nfl" else f"{h['name']} v {a['name']}"})


# phones: the game page opens full-screen over the list (desktop shows it beside the list)
OPEN = "; document.body.classList.add('show-detail'); var gd = document.getElementById('game_detail'); if (gd) gd.scrollTop = 0;"
BACK = ui.div("‹ All games", class_="backlink mobile-only", onclick="document.body.classList.remove('show-detail')")


# ---------------------------------------------------------------------------------- detail pages
def detail_header(d):
    h, a = team_meta(d, "home"), team_meta(d, "away")
    e = d.get("espn") or {}
    show_score = e.get("state") in ("in", "post")
    left, right = (a, h) if d["sport"] == "nfl" else (h, a)
    mid = ui.div(ui.div(f"{left['score']} - {right['score']}" if show_score else ("@" if d["sport"] == "nfl" else "v"),
                        class_="score", **{"data-left": "away" if d["sport"] == "nfl" else "home"}),
                 ui.div(status(d), class_="when"),
                 ui.div(COMP_NAMES.get(d["comp"], d["comp"]), class_="when"), class_="hmid")

    def tm(t):  # lazy: a game page that isn't showing (the phone page keeps them hidden) fetches nothing
        return ui.div(logo(t["logo"], t["abbr"], px=160), ui.div(t["name"], class_="big"),
                      ui.div(t["rec"], class_="rec"), class_="hteam")
    return ui.div(tm(left), mid, tm(right), class_="dhead")


def prob_bar(parts):
    """parts: [(label, prob, color)]: a thin split bar (the numbers are written beside it, never on the colour)."""
    return ui.div(*[ui.div(f"{lab} {pct(p)}" if p >= 0.2 else pct(p) if p >= 0.09 else "",
                           style=f"width:{100 * p:.1f}%;background:{c}", title=f"{lab} {pct(p, 1)}")
                    for lab, p, c in parts], class_="bar")


def chance_parts(d) -> list[tuple[str, str]]:
    """The results in the order a game's bars show them, with their colour class: soccer home / draw / away, the
    NFL away / home (its pages read 'away @ home')."""
    if d["sport"] == "nfl":
        return [("a", d["away"]), ("h", d["home"])]
    return [("h", d["home"]), ("d", "Draw"), ("a", d["away"])]


def chance_bar(probs, parts, cls="pbar"):
    return ui.div(*[ui.tags.i(class_=k, style=f"width:{100 * max(p, 0):.1f}%", title=f"{nm} {pct(p, 1)}")
                    for (k, nm), p in zip(parts, probs)], class_=cls)


def chance_nums(probs, parts):
    """The numbers under a bar, left to right as its segments (name and chance; text never sits on the colour)."""
    return [ui.span(f"{nm} ", ui.tags.b(pct(p))) for (k, nm), p in zip(parts, probs)]


def chance_rows(d, rows):
    """A game page's chances, one labelled row per stream: rows = [(name, what it is, probs in chance_parts
    order)], under one legend."""
    parts = chance_parts(d)
    leg = ui.div(*[ui.span(ui.tags.i(class_=f"seg {k}"), nm) for k, nm in parts], class_="plegend")
    out = [leg]
    for name, sub, probs in rows:
        if probs is None or any(p is None or not np.isfinite(p) for p in probs):
            continue
        out.append(ui.div(ui.div(name, ui.tags.small(sub) if sub else None, class_="who"),
                          chance_bar(probs, parts), ui.div(*chance_nums(probs, parts), class_="nums"), class_="prow"))
    return out


def dist_rows(items, note=None):
    """A ranked list as bars: items = [(label, chance, colour class h / d / a)], widths relative to the largest."""
    items = [x for x in items if x[1] is not None and np.isfinite(x[1])]
    if not items:
        return None
    mx = max(p for _, p, _ in items) or 1
    cells = []
    for lab, p, k in items:
        cells += [ui.span(lab, class_="l"), ui.div(ui.tags.i(class_=k, style=f"width:{100 * p / mx:.1f}%"), class_="t"),
                  ui.span(pct(p, 1), class_="p")]
    return ui.div(ui.div(*cells, class_="dist"), ui.div(note, class_="note") if note else None)


def fav_line(d, home_line, names=False):
    """A spread from the favourite's side, e.g. 'CIN -6' (home line -6 -> home team; +6 -> away team -6)."""
    if home_line is None:
        return "-"
    if abs(home_line) < 1e-9:
        return "Pick'em"
    side = "home" if home_line < 0 else "away"
    nm = team_meta(d, side)["name"] if names else d[side]
    return f"{nm} {-abs(home_line):g}"


def sim_lines(d):
    """The simulation's own spread and total: {'line' (home), 'spread' text, 'total', 'dk' (DraftKings' spread)
    and 'dk_cover' ((home win, push, home lose) in the simulations at DraftKings' line)}."""
    from . import simulate as SIM
    s = (game_prediction(d) or {}).get("sim")
    if not s:
        return None
    L = SIM.fair_spread(s)
    out = {"line": L, "spread": fav_line(d, L, names=d["sport"] == "soccer"), "total": SIM.fair_total(s), "dk": None,
           "avg_margin": s["avg"][0] - s["avg"][1]}
    sp = ((d.get("books") or {}).get("draftkings") or {}).get("spread") if d["sport"] == "nfl" else None
    if sp and sp.get("home_pt") is not None:
        out["dk"], out["dk_cover"] = sp, SIM.cover(s, sp["home_pt"])
    return out


def spread_lines(d):
    """The simulation's spread and total, and how DraftKings' spread did in the simulations."""
    sl = sim_lines(d)
    if not sl:
        return None
    goals = " goals" if d["sport"] == "soccer" else ""
    rows = [ui.div(ui.tags.b("Simulated spread "), sl["spread"] + (" (goal handicap)" if goals else ""),
                   ui.span(" · "), ui.tags.b("simulated total "), f"{sl['total']:g}{goals}",
                   ui.tags.small("  (the lines where each side wins about half the simulations)", class_="muted"),
                   class_="why")]
    if sl.get("dk"):
        w, p, lo = sl["dk_cover"]
        hp = sl["dk"]["home_pt"]
        rows.append(ui.div(ui.tags.b("At DraftKings' line "), f"({fav_line(d, hp)}): ",
                           f"{d['home']} {hp:+g} covers {w:.0%} · {d['away']} {-hp:+g} covers {lo:.0%}"
                           + (f" · push {p:.0%}" if p >= 0.005 else "") + " of the simulations", class_="why"))
    return ui.div(*rows)


def sim_section(d):
    """The simulated games behind the prediction: how often each side won, and the most common final scores."""
    s = (game_prediction(d) or {}).get("sim")
    if not s:
        return None
    n, H, A = s["n"], d["home"], d["away"]
    if d["sport"] == "nfl":
        parts = [(A, s["away_wins"], "var(--c-away)"), (H, s["home_wins"], "var(--c-home)")]
        counts = f"{A} won {s['away_wins']:,} · {H} won {s['home_wins']:,}" + (f" · {s['ties']:,} ties" if s["ties"] else "")
        lab = lambda h, a: f"Tie {h}-{a}" if h == a else f"{H if h > a else A} {max(h, a)}-{min(h, a)}"
    else:
        parts = [(H, s["home_wins"], "var(--c-home)"), ("Draw", s["ties"], "var(--c-draw)"), (A, s["away_wins"], "var(--c-away)")]
        counts = f"{H} won {s['home_wins']:,} · {s['ties']:,} draws · {A} won {s['away_wins']:,}"
        lab = lambda h, a: f"{h}-{a}"
    chips = [ui.span(lab(h, a), ui.tags.small(f" {c:,}", class_="muted")) for h, a, c in s["top"][:6]]
    return ui.div(ui.h6(f"Simulated {n:,} times"),
                  prob_bar([(x, c / n, col) for x, c, col in parts]),
                  ui.div(counts, class_="barlabel"),
                  spread_lines(d),
                  ui.div(f"Most common exact scores (times out of {n:,})", class_="barlabel"),
                  ui.div(*chips, class_="scores"),
                  ui.div(("The prediction is the outcome that came up most often. Its score is the most common one near "
                          f"each team's average of {s['avg'][1]:.0f}-{s['avg'][0]:.0f} ({A}-{H}): exact NFL scores are "
                          "spread thin, and 3-point games like 20-17 top the list for almost any matchup. "
                          if d["sport"] == "nfl" else
                          "The prediction is the outcome that came up most often, with its most common score. ") +
                         ("The games are centred on the blend: the model mixed with the market (spreads 10% model / "
                          "90% market, totals 15% / 85%), the same numbers the prices use; that mix matched the "
                          "closing line on 2,388 past games, where the model on its own missed by 0.2 points more. "
                          "The model is OddSea's team ratings, fitted 70% on past closing spreads (market-anchored, "
                          "not independent). Win chances follow the model's margin distribution; for favourites that "
                          "runs a point or a few below the moneyline win probability above."
                          if d["sport"] == "nfl" else
                          "The results are matched to the blend: the model mixed with the market (95% market when a "
                          "sharp price exists), the same numbers the prices use; that mix called 54.4% of 2,614 past "
                          "matches right, the model on its own 53.3%. The model is OddSea's team ratings, fitted on "
                          "past market prices (market-anchored, not independent)."),
                         class_="note"),
                  class_="sect")


KIND_LABEL = {"rec": "RECOMMENDED", "lean": "LEAN", "neg": "LEAST-BAD", "away": "STAY AWAY"}
# the game list, best bets first (picks.bet_kind), then games with no prices, then the ones under way or finished
GROUPS = [("rec", "Recommended"), ("lean", "Lean"), ("neg", "Least-bad"), ("away", "Stay away"),
          ("none", "No prices yet"), ("started", "Under way or finished")]
GROUP_TITLE = dict(GROUPS)
GROUP_RANK = {k: n for n, (k, _) in enumerate(GROUPS)}
KIND_FILTER = [("ALL", "All bets"), ("rec", "Recommended"), ("lean", "Lean"), ("neg", "Least-bad"), ("away", "Stay away")]
KIND_CHOICES = dict(KIND_FILTER)


def kind_counts(games) -> dict:
    """How many games have each label ('ALL': all of them), for the filter buttons."""
    from collections import Counter
    n = Counter(game_kind(d) for d in games)
    n["ALL"] = len(games)
    return n


def kind_choices(counts: dict) -> dict:
    """The label filter's buttons with how many games each has, e.g. 'Stay away 5'."""
    return {k: f"{lab} {counts.get(k, 0)}" for k, lab in KIND_FILTER}
AWAY_NOTE = ("When they disagree this much, one of them is missing something (often an injury or a lineup change), "
             "and on games like this the market is usually the better forecaster: on gaps this size its chances "
             "scored better than the model's both before and after the rule began on Dec 9 2026. The 7-point and "
             "2.5-point cut-offs were chosen on the same past bets they're judged on, so how STAY AWAY bets do from "
             "here is the real test (Results keeps their record apart).")


def away_text(d) -> str:
    """Why a game is STAY AWAY, in words ('' when it isn't)."""
    from . import picks as PK
    t = PK.trap(d)
    if not t:
        return ""
    g, i = t
    if d["sport"] == "soccer":
        what = [f"{team_meta(d, 'home')['name']} win", "a draw", f"{team_meta(d, 'away')['name']} win"][i]
        return (f"The model and the market are {g * 100:.0f} points apart on this game: the model gives {what} "
                f"{d['p_model'][i]:.0%}, the market {d['sharp_1x2'][i]:.0%}.")
    return (f"The model and the market are {g:.1f} points apart on the margin: the model has "
            f"{side_name(d, d['mu_model'])}, the market {side_name(d, d['mu_market'])}.")


def away_short(d) -> str:
    """'model and market 9 pts apart' for a STAY AWAY game's card ('' when it isn't one)."""
    from . import picks as PK
    t = PK.trap(d)
    if not t:
        return ""
    return (f"model and market {t[0] * 100:.0f} pts apart" if d["sport"] == "soccer" else
            f"model and market {t[0]:.1f} pts apart on the margin")


_PRE = {"mtime": None, "rows": {}}


def _stored_pregame(d):
    """The prediction saved before kickoff (database, pre-kickoff rows only) for a game, or None."""
    try:
        m = db.DB_PATH.stat().st_mtime
    except OSError:
        return None
    if _PRE["mtime"] != m:
        p = db.pre_game(db.predictions())
        _PRE["rows"] = {(r.sport, r.game_date, r.home, r.away): r for r in p.itertuples()}
        _PRE["mtime"] = m
    return _PRE["rows"].get((d["sport"], pd.Timestamp(d["date"]).strftime("%Y-%m-%d"), d["home"], d["away"]))


_LEDGER = {"mtime": None, "by": {}}


def _forecast_log(d) -> list[dict]:
    """This game's forecasts in the ledger, oldest first. A run adds one only when the forecast moved (ledger.py:
    chances 2 points, the call or the bet), so the list is the forecast's history as it was issued."""
    from . import ledger as L
    try:
        m = db.DB_PATH.stat().st_mtime
    except OSError:
        return []
    if _LEDGER["mtime"] != m:
        by = {}
        try:
            for e in L.rows(entry_type="forecast"):
                by.setdefault(e["event_id"], []).append(e)
        except Exception:  # an older database without the ledger: no history, never a broken page
            by = {}
        _LEDGER["by"], _LEDGER["mtime"] = by, m
    return _LEDGER["by"].get(L.event_id(d["sport"], pd.Timestamp(d["date"]).strftime("%Y-%m-%d"), d["home"], d["away"]), [])


def _hours_before(h) -> str:
    if h is None or not np.isfinite(h):
        return ""
    if h < 0:
        return "after kickoff"
    return f"{h * 60:.0f} min before kickoff" if h < 1 else f"{h:.0f} h before kickoff" if h < 48 else f"{h / 24:.0f} days before"


def history_section(d):
    """How the forecast moved: each version the ledger kept (newest first) with the blend's chances, the change in
    the called result's chance since the version before, the call and the bet."""
    log = _forecast_log(d)
    if not log:
        return None
    parts = chance_parts(d)
    keys = {"h": "home", "d": "draw", "a": "away"}
    vers = []
    for e in log:
        try:
            pl = json.loads(e["payload"]) if isinstance(e["payload"], str) else (e["payload"] or {})
        except ValueError:
            continue
        b = (pl.get("streams") or {}).get("blend") or {}
        if d["sport"] == "nfl":
            ph = b.get("home")
            probs = None if ph is None else [1 - ph, ph]
        else:
            probs = [b.get(keys[k]) for k, _ in parts]
            probs = None if any(x is None for x in probs) else probs
        vers.append((e, probs, pl.get("call") or {}, pl.get("bet") or {}))
    rows = []
    for n in range(len(vers) - 1, max(-1, len(vers) - 9), -1):
        e, probs, call, bet = vers[n]
        chg = None
        idx = {k: i for i, (k, _) in enumerate(parts)}.get({"H": "h", "D": "d", "A": "a"}.get(call.get("result")))
        if n > 0 and probs and vers[n - 1][1] and idx is not None:
            chg = probs[idx] - vers[n - 1][1][idx]
        ch_txt = " / ".join(pct(p) for p in probs) if probs else "-"
        chg_txt = "" if chg is None else "0 pts" if abs(chg) < 0.005 else f"{100 * chg:+.0f} pts"
        lab = KIND_LABEL.get(bet.get("label"), "") if bet else ""
        try:
            btxt = engine.describe_bet({**bet, "home": d["home"], "away": d["away"]}) if bet.get("market") else ""
        except Exception:
            btxt = ""
        rows.append(ui.tags.tr(  # data-l: each cell's heading, shown beside it on a phone (no table header there)
            ui.tags.td(priced_text(e.get("as_of_utc"), short=True) or "-",
                       ui.tags.small(_hours_before(e.get("horizon_h")) + (" · from the records" if e.get("kind") == "imported"
                                                                         else ""))),
            ui.tags.td(ch_txt, **{"data-l": " / ".join(nm for _, nm in parts)}),
            ui.tags.td(chg_txt, class_="" if chg is None or abs(chg) < 0.005 else "up" if chg > 0 else "down",
                       **({"data-l": "Change"} if chg_txt else {})),
            ui.tags.td(call.get("text") or "-", ui.tags.small(f"{call['prob']:.0%}") if call.get("prob") is not None else None,
                       **{"data-l": "Call"}),
            ui.tags.td(ui.span(lab, class_=f"kchip {bet.get('label')}") if lab else "-", ui.tags.small(btxt) if btxt else None,
                       **{"data-l": "Bet"})))
    head = " / ".join(nm for _, nm in parts)
    return ui.div(ui.h6(f"Forecast history ({len(vers)} version{'s' if len(vers) != 1 else ''})"),
                  ui.tags.table(ui.tags.thead(ui.tags.tr(ui.tags.th("As of"), ui.tags.th(f"Chances ({head})"),
                                                         ui.tags.th("Change"), ui.tags.th("Call"), ui.tags.th("Bet"))),
                                ui.tags.tbody(*rows), class_="bk fhist"),
                  ui.div("Blend of model and market. A run adds a version only when a chance moves 2 points or the call "
                         "or bet changes; earlier versions are never rewritten (the forecast ledger, Results tab). "
                         "Change: the called result's chance against the version before.", class_="note"),
                  class_="sect")


def sources_section(d):
    """Where this game's numbers came from and when: prices (time and venues), kickoff time, team news, weather."""
    q = data_quality(d)
    items = []

    def item(k, ok, txt):
        items.extend([ui.tags.dt(k), ui.tags.dd(ui.span("✓ " if ok else "– ", class_="st" if ok else "st no"), txt)])
    pt = priced_text(q["priced_at"])
    started = not engine.priced_before_kickoff(d)
    item("Prices", q["level"] != "none",
         (f"{pt}" + (" (the last run before kickoff)" if started else "") if pt else "time not recorded") + " · " +
         (", ".join(q["venues"]) if q["venues"] else "no venue you can bet at priced it"))
    sharp = [BOOKS.get(b, b).replace(" (sharp)", "") for b in SHARP_ONLY
             if b in ((d.get("books") if d["sport"] == "nfl" else d.get("books1x2")) or {})]
    item("Market (no vig)", market_chances(d) is not None,
         ("the exchanges' mid prices: " + ", ".join(sharp)) if sharp else
         "from this run's prices, margin taken out" if market_chances(d) is not None else "none yet: the model alone")
    src = {"espn": "ESPN"}.get(str(d.get("kickoff_src") or ""), str(d.get("kickoff_src") or "") or "schedule")
    item("Kickoff", not d.get("kickoff_est"), f"{when(d)} · {'estimated' if d.get('kickoff_est') else 'from ' + src}")
    if d["sport"] == "nfl":
        inj = d.get("injuries") or {}
        item("Injuries", bool(inj), "ESPN's injury report at the time of the prices" if inj else "no report on this run")
        w = d.get("weather")
        item("Weather", bool(w), "forecast for the kickoff hour" + (" (indoors)" if w and (w.get("roof") or "") in ("dome", "closed")
                                                                     else "") if w else "no forecast")
    else:
        ab = d.get("absences") or {}
        has = bool(d.get("lineup") or ab.get(d["home"]) or ab.get(d["away"]) or d.get("comp") == "EPL")
        lu = (d.get("lineup") or {}).get("type")
        item("Absences", has, ("FPL (Premier League)" if d.get("comp") == "EPL" else "FotMob") if has
             else "not available on this run (FotMob isn't answering automated requests)")
        item("Lineups", lu == "confirmed", "confirmed" if lu == "confirmed" else "predicted" if lu else "not confirmed")
        hv = d.get("halves") or {}
        if hv:
            item("Half markets", True, "Kalshi")
    return ui.div(ui.h6("Sources and freshness"), ui.tags.dl(*items, class_="srcs"),
                  ui.div("Times are when the run read each source. Prices move; a bet is only good at the price shown "
                         "or better.", class_="note"), class_="sect")


def game_prediction(d, blend: bool = True):
    """The call after simulating the game 100,000 times: the outcome that came up most often, and its most common
    final score (soccer: home win / draw / away win and scoreline). blend=True (the headline): the model blended
    with the market, the mix the prices use, which matched the closing line on past games and beat the model
    (market-anchored ratings) on its own; blend=False: the model on its own. Same numbers and seed as the Results
    page. Once the game has kicked off, the headline is the call saved before kickoff, as it was issued."""
    from . import results as R
    names = {d["home"]: team_meta(d, "home")["name"], d["away"]: team_meta(d, "away")["name"]}
    key = pd.Timestamp(d["date"]).strftime("%Y-%m-%d")  # same seed as the Results page uses for this game
    if not engine.priced_before_kickoff(d):  # numbers from after kickoff: only the prediction saved before it
        r = _stored_pregame(d)
        if r is None:
            return None
        if blend:
            return R.stored_prediction(r, names)
        if d["sport"] == "nfl":
            mu, tau, p = r.model_margin, r.model_total, r.p_home
            if blend:
                mu, tau, p = R.blend_nfl(mu, tau, p, r.market_margin, r.market_total, r.m_home, r.total_adj)
            return R.predict_nfl(d["home"], d["away"], mu, tau, p, names, key=key)
        p3, target = [r.p_home, r.p_draw, r.p_away], None
        if blend:
            p3, target = R.blend_soccer(p3, [r.m_home, r.m_draw, r.m_away])
        return R.predict_soccer(d["home"], d["away"], p3, [r.xg_home, r.xg_away], names, key=key, target=target)
    if d["sport"] == "nfl":
        mu, tau, p = d.get("mu_model"), d.get("tau_model"), d.get("win_model")
        if blend:
            mu, tau, p = R.blend_nfl(mu, tau, p, d.get("mu_market"), d.get("tau_market"), d.get("win_market"),
                                     d.get("tau_adj"))
        return R.predict_nfl(d["home"], d["away"], mu, tau, p, names, key=key)
    p3, target = d.get("p_model"), None
    if blend:
        p3, target = R.blend_soccer(p3, d.get("sharp_1x2"))
    return R.predict_soccer(d["home"], d["away"], p3, d.get("xg"), names, key=key, target=target)


def pred_text(d, with_prob=True):
    """'Leeds United to win 54% · likeliest score 1-0 (12.7%)': the result's chance and the exact score's own
    chance kept apart."""
    from . import results as R
    return R.pred_words(game_prediction(d), with_prob)


def pred_value(d):
    """The headline's prediction: the result in big type with its chance in a small pill, then the likeliest exact
    score with its own (much smaller) chance, then which stream it is and what the model on its own says."""
    from . import results as R
    p = game_prediction(d)
    if p is None:
        return ui.div("-", class_="v")
    m = game_prediction(d, blend=False)
    has_mkt = d.get("mu_market") is not None if d["sport"] == "nfl" else bool(d.get("sharp_1x2"))
    if not has_mkt:
        alone = ui.div("Model only: no market price yet (market-anchored ratings)", class_="vsub")
    else:
        same = m and m.get("result") == p.get("result")
        alone = ui.div("Blend: market + model · model (market-anchored ratings): "
                       + ("same result" if same else R.result_words(m) if m else "-"), class_="vsub")
    sw = R.score_words(p)
    return ui.div(ui.div(R.result_words(p), ui.span(f"{p['prob']:.0%}", class_="vp") if p.get("prob") is not None
                         else None, class_="v"),
                  ui.div(sw[0].upper() + sw[1:], class_="vsub") if sw else None, alone)


def _kicked(d) -> bool:
    """The game has kicked off (by ESPN, or a known kickoff time that has passed), whenever its numbers were worked
    out. A game whose kickoff isn't known isn't shown as started (picks._started, which no bet passes, counts it
    as started)."""
    from . import picks as PK
    return PK.kickoff_status(d) == "started"


def _weather_note(d, b) -> str:
    """NFL totals: the rain / wind / turf points added to the total, in words ('' when none)."""
    adj = d.get("tau_adj")
    if d.get("sport") != "nfl" or b.get("market") != "TOTAL" or adj is None or abs(adj) < 0.5:
        return ""
    w = d.get("weather") or {}
    parts = []
    if (w.get("precip") or 0) >= 0.05:
        parts.append(f"rain {w['precip']:.1f} mm/h")
    if (w.get("wind") or 0) > 7:
        parts.append(f"{w['wind']:.0f} mph wind")
    if w.get("turf"):
        parts.append("turf")
    out = (f" Weather: {' and '.join(parts) or 'conditions'} move the total {adj:+.1f} pts; the closing total has "
           "under-priced this since 2014.")
    kb, kw, mn = d.get("tau_bet") or 0.0, d.get("tau_wx") or 0.0, d.get("wx_min")
    if kb:
        under = str(b.get("selection", "")).upper() == "UNDER"
        out += (f" The rain and wind part ({kb:+.1f}) counts toward this bet's edge: forecast moves of 2+ points "
                "beat the closing total 67% of the time in 2022-26 (63% in 2024-26)." if (kb < 0) == under else
                f" Rain and wind ({kb:+.1f}) work against this bet; the price is good enough anyway.")
    elif mn and abs(kw) >= mn and d.get("wx_hours") and not _kicked(d):
        out += (f" Rain and wind ({kw:+.1f}) start counting {d['wx_hours']:.0f} hours before kickoff, "
                "when the forecast is reliable; check back then.")
    return out


def why_text(d, b, kind) -> str:
    """One plain sentence on why this is the bet: the model vs the market vs the blend vs what the price needs (plus
    the weather on NFL totals)."""
    out = _why_text(d, b, kind)
    return out + _weather_note(d, b) if out else out


def _why_text(d, b, kind) -> str:
    from . import picks as PK
    if HV.is_half(b.get("market")):  # a soccer half bet (Kalshi): the market split into halves
        return HV.why(d, b)
    bet = engine.describe_bet({**b, "home": d["home"], "away": d["away"]})
    price, need = amer(b["odds"]), 1 / b["odds"]
    if b.get("book") in VENUE_OTHERS and b.get("p_win_mkt") is not None and kind != "neg":
        # an exchange's own price: the slate checked it against the other venues (never its own mid price)
        pw = b.get("p_win") if b.get("p_win") is not None else b["model_prob"]
        return (f"{BOOKS[b['book']]} sells {bet} at {price} with its fee included, which needs {need:.0%}. "
                f"{VENUE_OTHERS[b['book']]} put it at {b['p_win_mkt']:.0%} (an exchange's own price "
                f"never checks itself); with the model blended in, {pw:.0%}: edge {O.spct(b['edge'])}.")
    oa = d.get("ou_alt") or {}
    if (d.get("sport") == "soccer" and b.get("market") == "OU25" and b.get("line") is not None and oa.get("line")
            is not None and abs(float(b["line"]) - float(oa["line"])) < 1e-9 and oa.get("p_fair") is not None):
        over = str(b["selection"]).upper() == "OVER"  # DraftKings' other goal line (not 2.5)
        fl = (lambda q: q) if over else (lambda q: None if q is None else 1 - q)
        pk_, pm_, pf_ = fl(oa["p_mkt"]), fl(oa.get("p_model")), fl(oa["p_fair"])
        mod = f", the model {pm_:.0%} (it expects {d['xg'][0] + d['xg'][1]:.1f} goals)" if pm_ is not None else ""
        return (f"{bet}: market (the exchanges' own {float(oa['line']):g}-goal prices) {pk_:.0%}{mod}. {price} needs "
                f"{need:.0%}; blend {pf_:.0%}: edge {O.spct(b['edge'])}.")
    v = PK.bet_views(d, b)
    if v is None:
        return ""
    m_ = v["model"] if v["model"] is not None else v["fair"]
    k_ = v["mkt"]
    pts = ""
    if d["sport"] == "nfl" and b["market"] == "SPREAD" and d.get("mu_market") is not None:
        pts = f" (model {side_name(d, d['mu_model'])}, market {side_name(d, d['mu_market'])})"
    elif d["sport"] == "nfl" and b["market"] == "TOTAL" and d.get("tau_market") is not None:
        pts = f" (model total {d['tau_model']:.1f}, market {d['tau_market']:.1f})"
    elif d["sport"] == "soccer" and b["market"] == "OU25":
        pts = f" (model expects {d['xg'][0] + d['xg'][1]:.1f} goals)"
    books_txt = f", market {k_:.0%}" if k_ is not None else ""
    if kind == "neg":
        return (f"The model's most likely outcome: {bet}, model {m_:.0%}{books_txt}{pts}. "
                f"{price} needs {need:.0%}; the blend (mostly market) gives {v['fair']:.0%}, so there's no value "
                f"(expected {O.spct(v['ev'])} per bet).")
    if k_ is not None and abs(m_ - k_) < 0.015:
        sharp = [o for o in PK.options(d) if o["book"] in ("pinnacle", "betfair_ex_eu") and o["market"] == b["market"]
                 and str(o["selection"]) == str(b["selection"])]
        sh = ""
        if sharp:
            o = max(sharp, key=lambda o: o["odds"])
            sh = f"; the sharp price is {engine.describe_bet({**o, 'home': d['home'], 'away': d['away']})} {amer(o['odds'])}"
        return (f"The model agrees with the market (model {m_:.0%}, market {k_:.0%}), so the edge is the price: "
                f"{BOOKS.get(b['book'], b['book'])} has {bet} {price}{sh}. Blend {v['fair']:.0%} vs "
                f"{need:.0%} needed: edge {O.spct(b['edge'])}.")
    return (f"{bet}: model {m_:.0%}{books_txt}{pts}. {price} needs {need:.0%}; blend "
            f"{v['fair']:.0%}: edge {O.spct(b['edge'])}.")


def best_bet(d, cfg=None):
    """The model's single bet on a game, whether or not it clears the minimum edge.
    kind: rec (clears the minimum, tracked), lean (best value, positive edge below the minimum: the minimum 0.5u,
    the tier you bet after rec), neg = least-bad (no price has value: the outcome the model thinks is MOST LIKELY),
    away = stay away (a lean or least-bad game the model and the market disagree on: 'base' says which, 'bet' is
    the one not to play)."""
    from . import picks as PK
    if d.get("started"):  # already under way when the model ran: a 'bet' now would be picked with hindsight
        return None
    gb = PK.game_bet(d)
    if gb is None:
        return None
    src, b = gb
    cfg = cfg or slate.user_config()
    base = {"auto": "rec", "lean": "lean", "leastbad": "neg"}[src]
    kind = PK.bet_kind(d, src)
    units = slate.units_for(b["model_prob"], b["odds"], cfg) if kind == "rec" else 0.5 if kind == "lean" else 0.0
    return {"kind": kind, "base": base, "label": KIND_LABEL[kind],
            "bet": engine.describe_bet({**b, "home": d["home"], "away": d["away"]}),
            "price": amer(b["odds"]), "book": BOOKS.get(b["book"], b["book"]), "venue_price": venue_price(b),
            "prices": prices_line(d, b), "edge": b["edge"],
            "prob": b["model_prob"], "fair": amer(1 / b["model_prob"]) if b["model_prob"] > 0 else "-", "units": units,
            "min_edge": cfg["min_edge"]["nfl" if d["sport"] == "nfl" else "soccer"],
            "why": why_text(d, b, base), "block": b.get("block") or "",
            "away": away_text(d) if kind == "away" else "", "away_short": away_short(d) if kind == "away" else ""}


def game_kind(d) -> str:
    """A game's label: its best bet's kind (rec / lean / neg / away), or 'none' (no bookable prices, or it had
    already started when the model ran)."""
    bb = best_bet(d)
    return bb["kind"] if bb else "none"


def card_group(d) -> str:
    """Which part of the game list a game goes in: its label while it's still to come, then 'started'."""
    return "started" if d.get("final") or _kicked(d) else game_kind(d)


def order_games(items):
    """(index, game) pairs best bets first: Recommended, Lean, Least-bad, Stay away, no prices yet; the games under
    way or finished last. Kickoff order within each part (a run's games are in kickoff order)."""
    return sorted(items, key=lambda x: GROUP_RANK[card_group(x[1])])


def block_note(bb) -> str:
    """Why a lean that clears the minimum edge still isn't recommended ('' if it's simply below the minimum)."""
    blk = (bb or {}).get("block") or ""
    return "" if not blk or blk.startswith("below") else f"Not recommended: {blk}."


def best_line(d, sid=None, nav=None):
    """One line for the game card: the model's best bet and how strong it is. sid: its bet sheet (tapping the line
    opens it; where the page doesn't have it, the tap opens the game page as before). nav: the sheet's button to
    the game page, when the sheet has none of its own."""
    if d.get("started"):
        return ui.div("No bet: the game had started when the model ran", class_="bline muted")
    bb = best_bet(d)
    if bb is None:
        return ui.div("Best bet: no bookable prices yet", class_="bline")
    go = f", function () {{ {nav} }}" if nav else ""
    tap = ({"onclick": f"bmSheet('{sid}', event{go})", "title": "The numbers behind this bet"} if sid else {})
    why = ui.span("Why ›", class_="bwhy") if sid else None
    if bb["kind"] == "away":  # the reason first; the bet it would have been, muted, so it isn't read as a pick
        return ui.div(ui.span(bb["label"], class_="kchip away"), ui.span(bb["away_short"].capitalize(), class_="bb"),
                      ui.span(f"skip {bb['bet']} {bb['price']}", class_="bm"), result_chip(d), why,
                      class_="bline tap" if sid else "bline", **tap)
    # least-bad: likely, but the price charges for it (its value is shown, so 'likely' isn't mistaken for 'good').
    # The chance is the model's own ("model"), which can differ from the blended chances on the card above it.
    extra = f"model {bb['prob']:.0%} · value {O.spct(bb['edge'])}" if bb["kind"] == "neg" else f"edge {O.spct(bb['edge'])}"
    return ui.div(ui.span(bb["label"], class_=f"kchip {bb['kind']}"),
                  ui.span(f"{bb['bet']} {bb['price']}", class_="bb"),
                  ui.span(f"{bb['book']} · {extra}", class_="bm"), result_chip(d), why,
                  class_="bline tap" if sid else "bline", **tap)


def bet_side(d, b) -> str:
    """H / A / D / OVER / UNDER for grading (NFL bets name the team)."""
    s = str(b["selection"])
    if b["market"] in ("SPREAD", "ML"):
        return "H" if s == d["home"] else "A"
    return s


def grade_now(d) -> str | None:
    """won / lost / push for the game's best bet once ESPN shows it final; 'live' while in progress."""
    from . import picks as PK
    e = d.get("espn") or {}
    if e.get("state") not in ("in", "post") or d.get("started"):
        return None
    if e.get("state") == "in":
        return "live"
    gb = PK.game_bet(d)
    try:
        hs, as_ = int(e["home_score"]), int(e["away_score"])
    except (TypeError, ValueError, KeyError):
        return None
    if gb is None:
        return None
    b = gb[1]
    return PK.grade_simple(b["market"], bet_side(d, b), b.get("line"), hs, as_)


def result_chip(d):
    g = grade_now(d)
    if g in ("won", "lost", "push"):
        return ui.span({"won": "HIT", "lost": "MISS", "push": "PUSH"}[g], class_=f"res {g} bres")
    return ui.span(class_="bres")


def _kick_utc(d):
    ko = d.get("kickoff")
    if ko is None or pd.isna(ko):
        return None
    t = pd.Timestamp(ko)
    return t.tz_convert("UTC").tz_localize(None) if t.tzinfo is not None else t


def score_text(d):
    e = d.get("espn") or {}
    try:
        hs, as_ = int(e["home_score"]), int(e["away_score"])
    except (TypeError, ValueError, KeyError):
        return ""
    return f"{d['away']} {as_} - {d['home']} {hs}" if d["sport"] == "nfl" else f"{hs}-{as_}"


def now_cell(d):
    """Live score / final result for the every-game table (the phone page keeps it up to date itself)."""
    st = (d.get("espn") or {}).get("state")
    if st == "in":
        return ui.tags.td(ui.span("LIVE", class_="live"), ui.tags.small(score_text(d)), class_="nowcell")
    if st == "post":
        g = grade_now(d)
        chip = ui.span({"won": "HIT", "lost": "MISS", "push": "PUSH"}[g], class_=f"res {g}") if g in ("won", "lost", "push") \
            else ui.span("Final")
        return ui.tags.td(chip, ui.tags.small(score_text(d)), class_="nowcell")
    return ui.tags.td("", class_="nowcell")


def all_bets_table(games, onclick_for, unit, ran_at=None):
    """Every game with the model's prediction and best bet: upcoming ones, plus the last day's games that were
    priced before kickoff (with their live score or HIT / MISS). onclick_for(i, d) -> JS for the row."""
    import datetime as _dt
    rows = []
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    ran = None
    if ran_at is not None:
        ran = pd.Timestamp(ran_at)
        ran = (ran.tz_localize(_dt.datetime.now().astimezone().tzinfo) if ran.tzinfo is None else ran)
        ran = ran.tz_convert("UTC").tz_localize(None)

    def keep(d):
        st = (d.get("espn") or {}).get("state")
        if not d.get("final") and st not in ("in", "post"):
            return True
        k = _kick_utc(d)  # started / finished: kept for a day when its bet was priced before kickoff
        return k is not None and engine.priced_before_kickoff(d) and now - k < pd.Timedelta(hours=30)
    items = [(i, d) for i, d in enumerate(games) if keep(d)]
    # best bets first (Recommended, Lean, Least-bad, Stay away), the ones under way or finished last; by kickoff within
    items.sort(key=lambda x: (_kick_utc(x[1]) if _kick_utc(x[1]) is not None else pd.Timestamp(x[1]["date"])))
    items = order_games(items)
    for i, d in items:
        bb = best_bet(d)
        match = f"{d['away']} @ {d['home']}" if d["sport"] == "nfl" else f"{d['home']} v {d['away']}"
        if bb is None:
            cells = [ui.tags.td(ui.span("NO PRICES", class_="kchip neg")), ui.tags.td("-"), ui.tags.td(""),
                     ui.tags.td(""), ui.tags.td("")]
        elif bb["kind"] == "away":
            cells = [ui.tags.td(ui.span(bb["label"], class_="kchip away")),
                     ui.tags.td(ui.tags.b(bb["away_short"].capitalize()),
                                ui.tags.small(f"Skip: {bb['bet']} {bb['price']} at {bb['book']}"),
                                ui.tags.small("Why: " + bb["away"], class_="whys")),
                     ui.tags.td(f"{bb['prob']:.1%}", ui.tags.small(f"fair {bb['fair']}")),
                     ui.tags.td(ev_span(bb["edge"])), ui.tags.td("-")]
        else:
            stake = f"{bb['units']:g}u (${bb['units'] * unit:,.2f})" if bb["units"] else "-"  # 0.5u of $5 is $2.50
            cells = [ui.tags.td(ui.span(bb["label"], class_=f"kchip {bb['kind']}")),
                     ui.tags.td(ui.tags.b(f"{bb['bet']} {bb['price']}"),
                                ui.tags.small(bb["book"] + (bb.get("venue_price") or "")),
                                ui.tags.small(block_note(bb), class_="whys") if block_note(bb) else None,
                                ui.tags.small("Why: " + bb["why"], class_="whys") if bb.get("why") else None),
                     ui.tags.td(f"{bb['prob']:.1%}", ui.tags.small(f"fair {bb['fair']}")),
                     ui.tags.td(ev_span(bb["edge"])), ui.tags.td(stake)]
        rows.append(ui.tags.tr(ui.tags.td(when(d), ui.tags.small(COMP_NAMES.get(d["comp"], d["comp"]))),
                               ui.tags.td(match), ui.tags.td(ui.tags.b(pred_text(d, with_prob=False)),
                                                             ui.tags.small(pred_text(d).split("(")[-1].rstrip(")")
                                                                           if "(" in pred_text(d) else ""),
                                                             ui.tags.small(f"sim spread {sim_lines(d)['spread']}")
                                                             if sim_lines(d) else None),
                               *cells, now_cell(d), onclick=onclick_for(i, d), **{"data-gi": str(i)}))
    if not rows:
        return None
    return ui.div(ui.h6("Every game: the model's prediction and best bet"), ui.tags.table(
        ui.tags.thead(ui.tags.tr(*[ui.tags.th(x) for x in ["Kickoff", "Game", "Prediction", "", "Best bet",
                                                           "Chance", "Edge", "Stake", "Now"]])),
        ui.tags.tbody(*rows), class_="bk allbets"),
        ui.div("RECOMMENDED = a price at DraftKings, Kalshi or Polymarket beats the sharp price by your minimum edge on "
               "its own. The sharp price is Kalshi's and Polymarket's mid prices averaged; a Kalshi or Polymarket "
               "price (fee included) is checked against the other venues instead, never its own. The model can veto a "
               "bet but not create one; no longshots past +300 in the NFL; stale sharp prices "
               "skipped. Logged and tracked. LEAN = the best-value side that didn't pass those checks: small stake at "
               "most. LEAST-BAD = no price has value, so this is "
               "the outcome the model thinks is most likely to happen (often a favourite at a short price). Edges this "
               "small are mostly noise. STAY AWAY = a game that would be a lean or least-bad, but the model and the "
               "market are 7+ points apart on it (soccer) or 2.5+ points apart on the margin (NFL): one of them is "
               "missing something, so don't risk a unit on it. Best bets are listed first. Leans and least-bad bets "
               "are tracked at 0.5u on the Results page, kept apart from the RECOMMENDED record in the Pick tracker; "
               "stay-away games are shown there as not bet.",
               class_="note"), class_="sect panel")


def reco_box(d, unit):
    b = d.get("best")
    sid = sheet_id("g", engine.game_id(d))
    try:  # the bet's sheet (the numbers behind it); never let it break the game page
        sheet = game_sheet(d, sid, unit)
    except Exception:
        sheet = None
    more = (ui.tags.button("Full breakdown ›", type="button", class_="bs-open", onclick=f"bmSheet('{sid}')",
                           **{"aria-haspopup": "dialog"}) if sheet else None)
    if not d.get("pick") or not b:
        bb = best_bet(d)
        if bb is None:
            return ui.div("This game had already started when the model ran, so there's no bet on it."
                          if d.get("started") else "No bookable prices for this game yet.", class_="note")
        if bb["kind"] == "away":
            was = "lean" if bb["base"] == "lean" else "least-bad bet"
            return ui.div(ui.div(ui.span(bb["label"], class_="kchip away"), " Don't bet this game", class_="barlabel"),
                          ui.div(bb["away_short"].capitalize(), class_="b"),
                          ui.div(bb["away"]),
                          ui.div(AWAY_NOTE, class_="note"),
                          ui.div(f"Its {was} would have been {bb['bet']} {bb['price']} at {bb['book']}"
                                 f"{bb.get('venue_price') or ''} (model gives it {bb['prob']:.1%}, edge "
                                 f"{O.spct(bb['edge'])}): not worth risking a unit here.", class_="note"),
                          more, sheet, class_="reco lean-box away")
        why = ((block_note(bb) or f"Below your {bb['min_edge']:.0%} minimum edge, so it isn't logged as a pick.")
               + f" If you play it, keep it to the minimum 0.5u (${0.5 * unit:,.2f})." if bb["kind"] == "lean" else
               "No price on this game has value, so this is the outcome the model thinks is most likely to happen. "
               "Likely isn't the same as profitable: the books charge for it.")
        return ui.div(ui.div(ui.span(bb["label"], class_=f"kchip {bb['kind']}"), " Model's best bet on this game",
                             class_="barlabel"),
                      ui.div(f"{bb['bet']}  {bb['price']}", class_="b"),
                      ui.div(f"at {bb['book']}{bb.get('venue_price') or ''}  -  model gives it {bb['prob']:.1%} "
                             f"(fair price {bb['fair']})  -  edge {O.spct(bb['edge'])}"),
                      ui.div(bb["prices"], class_="note") if bb.get("prices") else None,
                      ui.div(ui.tags.b("Why: "), bb["why"], class_="why") if bb.get("why") else None,
                      ui.div(why, class_="note"), more, sheet, class_=f"reco lean-box {bb['kind']}")
    units = slate.units_for(b["model_prob"], b["odds"], slate.user_config())
    wtxt = why_text(d, b, "rec")
    return ui.div(ui.div("Recommended bet", class_="barlabel"),
                  ui.div(f"{engine.describe_bet({**b, 'home': d['home'], 'away': d['away']})}  {amer(b['odds'])}", class_="b"),
                  ui.div(f"at {BOOKS.get(b['book'], b['book'])}{venue_price(b)}  -  {units:g}u (${units * unit:,.2f})  -  "
                         f"edge {O.spct(b['edge'])}"),
                  ui.div(ui.tags.b("Why: "), wtxt, class_="why") if wtxt else None,
                  ui.div(prices_line(d, b), class_="note") if prices_line(d, b) else None,
                  ui.div(f"Fair price {amer(1 / b['model_prob'])}; only bet at {amer(b['odds'])} or better.", class_="note"),
                  more, sheet, class_="reco")


# ---------------------------------------------------------------------------------- bet sheets
# Tap a bet to open its sheet (theme.PAGE_JS bmSheet): the numbers behind it, why, the rules it passed, how bets
# like it have done so far, and for an NFL player prop his season game by game against the line (bmHist, drawn
# from ph_script's data). The PC app and the phone page share these. A sheet lives in a <template> beside its bet;
# a props-board line has none: bmProp builds its sheet from the line itself.
_REC: dict = {"t": 0.0, "v": None}
KIND_WORD = {"rec": "Recommended", "lean": "Lean", "neg": "Least-bad", "away": "Stay-away"}


def sheet_id(*parts) -> str:
    """An element id for a bet's sheet: 'bs-' and the parts, letters and digits only."""
    return "bs-" + re.sub(r"[^A-Za-z0-9]+", "-", "-".join(str(p) for p in parts)).strip("-")


def records() -> dict:
    """How each kind of bet has done so far (kept 2 minutes): (sport, kind) -> results.bet_record for game bets,
    one per game as on the Results page ('away': the stay-away games, never bet, kept out of 'lean' and 'neg'),
    and ('prop', 'OVER' / 'UNDER') for the tracked player props."""
    import time
    if _REC["v"] is not None and time.time() - _REC["t"] < 120:
        return _REC["v"]
    from . import results as R
    out = {}
    try:
        d = R.best_bets(with_preds=False)
        for sport in ("nfl", "soccer"):
            s = d[d["sport"] == sport] if len(d) else d
            if not len(s):
                continue
            for k, m in (("rec", s["source"] == "auto"), ("lean", (s["source"] == "lean") & ~s["stay_away"]),
                         ("neg", (s["source"] == "leastbad") & ~s["stay_away"]), ("away", s["stay_away"])):
                out[(sport, k)] = R.bet_record(s[m])
    except Exception:
        pass
    try:
        p = db.picks()
        p = p[(p["market"] == "PROP") & (p["source"] == "auto")]
        side = p["selection"].map(lambda s: PR.split_selection(s)[2])
        for sd in ("OVER", "UNDER"):
            q = p[side == sd]
            q = q.assign(u1=np.where(q["status"] == "won", q["odds"] - 1, np.where(q["status"] == "lost", -1.0, 0.0)))
            out[("prop", sd)] = R.bet_record(q)
    except Exception:
        pass
    try:  # soccer half bets (Kalshi): their own record, like the Results page's section
        h = R.half_bets()
        if len(h):
            out[("soccer", "half")] = R.bet_record(h)
    except Exception:
        pass
    _REC.update(t=time.time(), v=out)
    return out


def _wl(r) -> str:
    return f"{r['w']}-{r['l']}" + (f"-{r['p']}" if r.get("p") else "")


def _tile(k, v, s=None, tone=None):
    return ui.div(ui.div(k, class_="k"), ui.div(v, class_="v" + (f" {tone}" if tone else "")),
                  ui.div(s, class_="s") if s else None, class_="bs-tile")


def _sec(title, *body):
    body = [b for b in body if b]
    return ui.div(ui.h6(title), *body, class_="bs-sec") if body else None


def _rules(items):
    """[(passed, text)] -> the sheet's rule list: a tick or a cross on each (and the words, for screen readers)."""
    if not items:
        return None
    n_ok = sum(1 for ok, _ in items if ok)
    return _sec("Passed every rule" if n_ok == len(items) else f"Passed {n_ok} of {len(items)} rules",
                ui.tags.ul(*[ui.tags.li(ui.span("✓" if ok else "✗", class_="ck", **{"aria-hidden": "true"}),
                                        ui.span("Passed: " if ok else "Not passed: ", class_="sr"), ui.span(txt),
                                        class_="ok" if ok else "no") for ok, txt in items], class_="bs-checks"))


def _game_txt(d) -> str:
    match = (f"{d['away']} @ {d['home']}" if d["sport"] == "nfl" else
             f"{team_meta(d, 'home')['name']} v {team_meta(d, 'away')['name']}")
    return f"{match} · {when(d)}"


def _sheet(sid, head, *body, open_js=None):
    """The <template> a bet's sheet is copied from when it's tapped (bmSheet). open_js: a button to its game page."""
    foot = (ui.div(ui.tags.button("Open game page ›", type="button", class_="bs-go",
                                  onclick="bmSheetClose(); " + open_js), class_="bs-foot") if open_js else None)
    return ui.tags.template(ui.div(head, *[b for b in body if b], foot, class_="bs-in"), id=sid)


def _head(chip, chip_cls, game, title, sub):
    return ui.div(ui.div(ui.span(chip, class_=f"kchip {chip_cls}"), ui.span(game, class_="bs-game") if game else None,
                         class_="bs-top"),
                  ui.h5(title, class_="bs-title"), ui.div(sub, class_="bs-sub") if sub else None, class_="bs-head")


def _game_facts(d):
    """The game in a few lines: the prediction, model against market, injuries or lineups, weather."""
    rows = [("Prediction (blend)", pred_text(d))]
    if d["sport"] == "nfl":
        mk = d.get("mu_market")
        rows.append(("Margin", f"model {side_name(d, d['mu_model'])}" + (f" · market {side_name(d, mk)}"
                                                                         if mk is not None else "")))
        rows.append(("Total", f"model {d['tau_model']:.1f}" + (f" · market {d['tau_market']:.1f}"
                                                               if d.get("tau_market") else "")))
        qb, ip = d.get("qbs") or {}, d.get("inj_pts") or {}
        if qb.get("away") and qb.get("home"):
            rows.append(("Quarterbacks", f"{d['away']} {qb['away'][0]} · {d['home']} {qb['home'][0]}"))
        if ip:
            rows.append(("Injuries", f"{d['away']} {ip.get('away', 0):+.1f} pts · {d['home']} {ip.get('home', 0):+.1f} "
                                     "pts on their expected score"))
        wt = weather_text(d)
        if wt:
            rows.append(("Weather", wt))
    else:
        hn, an = team_meta(d, "home")["name"], team_meta(d, "away")["name"]
        xg, pm, ps = d.get("xg"), d.get("p_model"), d.get("sharp_1x2")
        if xg:
            rows.append(("Expected goals", f"{hn} {xg[0]:.1f} - {xg[1]:.1f} {an}"))
        if pm:
            rows.append(("Model", f"{hn} {pm[0]:.0%} · draw {pm[1]:.0%} · {an} {pm[2]:.0%} (market-anchored ratings)"))
        if ps:
            rows.append(("Market", f"{hn} {ps[0]:.0%} · draw {ps[1]:.0%} · {an} {ps[2]:.0%}"))
        lt = lineup_text(d, hn, an)
        if lt:
            rows.append(("Lineups", lt))
    return _sec("The game", ui.tags.dl(*[x for k, v in rows if v for x in (ui.tags.dt(k), ui.tags.dd(v))],
                                       class_="bs-dl"))


def game_sheet(d, sid, unit, open_js=None):
    """A game's bet sheet: its best bet (recommended, lean, least-bad or stay away), the model's and the market's
    chances against what the price needs, why, the rules, the game, and how bets of its kind have done."""
    from . import picks as PK
    bb, gb = best_bet(d), PK.game_bet(d)
    if bb is None or gb is None:
        return None
    b, kind = gb[1], bb["kind"]
    v = PK.bet_views(d, b) or {}
    need = 1 / b["odds"]
    sport = "NFL" if d["sport"] == "nfl" else "soccer"
    stake = (f"{bb['units']:g}u (${bb['units'] * unit:,.2f})" if bb["units"] else "")
    title = (f"Skip: {bb['bet']} {bb['price']}" if kind == "away" else f"{bb['bet']} {bb['price']}")
    head = _head(bb["label"], kind, _game_txt(d), title,
                 " · ".join(t for t in (f"at {bb['book']}{bb.get('venue_price') or ''}",
                                        "" if kind == "away" else stake) if t))
    m_, k_, f_ = v.get("model"), v.get("mkt"), v.get("fair")
    tiles = ui.div(
        _tile("Model", f"{m_:.0%}" if m_ is not None else "-", "market-anchored ratings, not independent"),
        _tile("Market", f"{k_:.0%}" if k_ is not None else "-", "Kalshi + Polymarket, no vig"),
        _tile("Blend", f"{(f_ if f_ is not None else bb['prob']):.0%}", "the chance used"),
        _tile("Price needs", f"{need:.0%}", f"{bb['price']} to break even"),
        _tile("Edge", O.spct(bb["edge"]), "expected profit per $1", tone="pos" if bb["edge"] > 0 else "neg"),
        class_="bs-tiles")
    why = _sec("Why",
               ui.p(bb["away"]) if kind == "away" and bb.get("away") else None,
               ui.p(AWAY_NOTE, class_="note") if kind == "away" else None,
               ui.p(bb["why"]) if bb.get("why") else None,
               ui.p("No price on this game has value, so this is the outcome the model thinks is most likely. "
                    "Likely isn't the same as profitable: the books charge for it.", class_="note")
               if kind == "neg" else None,
               ui.p(f"Below your {bb['min_edge']:.0%} minimum edge, so it isn't a pick. If you play it, keep it to the "
                    f"minimum 0.5u (${0.5 * unit:,.2f}).", class_="note")
               if kind == "lean" and not block_note(bb) else None)
    rules = _rules(slate.rule_list(d["sport"], b, slate.user_config())) if kind in ("rec", "lean") else None
    prices = _sec("Prices", ui.p(re.sub(r"^Prices:\s*", "", bb["prices"]))) if bb.get("prices") else None
    rc = records().get((d["sport"], kind))
    if kind == "away":
        rtxt = (f"Stay-away {sport} games so far (never bet): {_wl(rc)}. Betting them at 1 unit each would have made "
                f"{rc['units']:+.2f}u." if rc and rc.get("n") else "")
    else:
        rtxt = (f"{KIND_WORD[kind]} {sport} game bets so far: {_wl(rc)}, {rc['units']:+.2f}u at 1 unit each."
                if rc and rc.get("n") else "")
    record = _sec("How bets like this have done", ui.p(rtxt) if rtxt else ui.p("None graded yet.", class_="note"),
                  ui.p(track_line(), class_="note") if kind == "rec" and track_line() else None)
    return _sheet(sid, head, tiles, why, rules, _game_facts(d), prices, record, open_js=open_js)


def _phist(d, player, stat, line, side):
    """Where bmHist draws his season (from ph_script's data)."""
    if d is None or d.get("sport") not in ("nfl", "soccer") or line is None or pd.isna(line):
        return None
    return ui.div(class_="bs-sec phist", **{"data-g": engine.game_id(d), "data-p": player, "data-s": stat,
                                            "data-l": f"{float(line):g}",
                                            "data-side": "UNDER" if side == "UNDER" else "OVER"})


def _prop_record(side: str):
    r = records().get(("prop", side))
    if not r or not r.get("n"):
        return None
    paused = " (paused since Dec 27)" if side == "OVER" and not PR.rules(slate.user_config())["overs"] else ""
    return _sec("How bets like this have done",
                ui.p(f"Tracked prop {side.lower()}s so far{paused}: {_wl(r)}, {r['units']:+.2f}u at 1 unit each."))


def _pdesc(p, d=None) -> str:
    """A player prop in words, by its sport: 'Saka to score', 'Bryce Young over 233.5 passing yards'."""
    if (p.get("sport") or (d or {}).get("sport")) == "soccer":
        from . import props_soccer as PSO
        return PSO.describe(p)
    return PR.describe(p)


def prop_sheet(d, p, sid, unit, open_js=None):
    """A player prop's sheet: the price against the exchanges and the simulation, why, the rules, his season game
    by game against the line, and how tracked props on that side have done. p: a recommended prop or a game's
    props row."""
    player, stat, side = p["player"], p["stat"], p["side"]
    rec = bool(p.get("rec")) or p.get("source") == "auto"
    odds = float(p["odds"])
    e = p.get("edge_mkt", p.get("edge"))
    units = p.get("units") or ((p.get("stake") or 0) / unit if unit else 0)
    venue = "Polymarket" if p.get("book") == "polymarket_buy" else "DraftKings"
    head = _head("RECOMMENDED" if rec else "PLAYER PROP", "rec" if rec else "lean", _game_txt(d) if d else "",
                 f"{_pdesc(p, d)} {amer(odds)}",
                 f"at {venue}" + (f" · {units:g}u (${units * unit:,.2f})" if rec and units else ""))
    pm, pk, pp, ps = p.get("p_mkt"), p.get("p_kal"), p.get("p_poly"), p.get("p_sim")
    ex = " · ".join(t for t in ((f"Kalshi {pk:.0%}" if pk is not None else ""),
                                (f"Poly {pp:.0%}" if pp is not None else "")) if t) or "the exchanges"
    mid = p.get("sim_median") if p.get("sim_median") is not None else p.get("sim_mean")
    tiles = ui.div(
        _tile("Price needs", f"{1 / odds:.0%}", f"{amer(odds)} to break even"),
        _tile("Exchanges", f"{pm:.0%}" if pm is not None else "-", ex),
        _tile("Simulation", f"{ps:.0%}" if ps is not None else "-",
              f"his middle game {mid:.0f}" if mid is not None and stat != "td" else "the model's own games"),
        _tile("Edge", O.spct(e) if e is not None else "-", "vs the exchanges",
              tone=None if e is None else "pos" if e > 0 else "neg"),
        class_="bs-tiles")
    wtxt = PR.why({**p, "edge": e}) if e is not None else ""
    blk = str(p.get("block") or "")
    why = _sec("Why", ui.p(wtxt) if wtxt else None,
               ui.p(f"Not a bet: {blk}.", class_="note") if blk and not rec else None)
    items = PR.rule_list(p, slate.user_config())
    if rec:
        items.append((True, "One prop per player, at most three a game (they move together)"))
    return _sheet(sid, head, tiles, why, _rules(items), _phist(d, player, stat, p.get("line"), side),
                  _prop_record("UNDER" if side == "UNDER" else "OVER"), open_js=open_js)


def logged_sheet(d, p, sid, unit, open_js=None):
    """A bet logged on an earlier run that's still open: what it was found at and, for a player prop, his season
    against the line."""
    prop = p["market"] == "PROP"
    units = (p.get("stake") or 0) / unit if unit else 0
    mp = p.get("model_prob")
    title = (_pdesc(p, d) if prop else engine.describe_bet(p)) + f" {amer(p['odds'])}"
    head = _head("STILL OPEN", "lean", _game_txt(d) if d else "", title,
                 f"found at {BOOKS.get(p['book'], p['book'])} · {units:g}u (${units * unit:,.2f})")
    tiles = ui.div(_tile("Take it at", f"{amer(p['odds'])}", "or better"),
                   _tile("Its chance then", f"{mp:.0%}" if mp else "-", "exchanges" if prop else "model + market"),
                   _tile("Edge then", O.spct(p["edge"]) if p.get("edge") is not None else "-", "when it was found"),
                   _tile("Fair price", amer(1 / mp) if mp else "-", "no edge at this price"), class_="bs-tiles")
    note = _sec("Why it's here", ui.p(
        "Recommended on an earlier run and still open: this run didn't list it again, usually because it couldn't see "
        "its price (DraftKings' prop prices come from your PC). It's still worth taking at the price shown or "
        "better; check it first. It's tracked in the Pick tracker."))
    hist = rec = None
    if prop:
        player, stat, side, _ = PR.split_selection(p.get("selection"))
        hist, rec = _phist(d, player, stat, p.get("line"), side), _prop_record("UNDER" if side == "UNDER" else "OVER")
    return _sheet(sid, head, tiles, note, hist, rec, _game_facts(d) if d and not prop else None, open_js=open_js)


# ---------------------------------------------------------------------------------- soccer halves (Kalshi)
def _half_units(p, unit) -> float:
    u = p.get("units") or ((p.get("stake") or 0) / unit if unit else 0)
    return u or min(slate.units_for(p["model_prob"], float(p["odds"]), slate.user_config()), HV.MAX_UNITS)


def half_sheet(d, p, sid, unit, open_js=None):
    """A soccer half bet's sheet (Kalshi): the exchanges' full-match prices split into halves, the model's own split
    and the blend against what the price needs; why and which contract to buy; the rules; the game; and how half
    bets have done. p: the half bet (d['halves']['best'], or a Bets to take card)."""
    p = {**p, "home": d["home"], "away": d["away"]}  # an offer from d['halves'] has no team names of its own
    odds, hv = float(p["odds"]), d.get("halves") or {}
    units = _half_units(p, unit)
    head = _head("RECOMMENDED", "rec", _game_txt(d), f"{HV.describe(p)} {amer(odds)}",
                 f"at Kalshi · {units:g}u (${units * unit:,.2f})")
    pk, pm_, pf = p.get("p_win_mkt"), p.get("p_model"), p.get("p_win", p.get("model_prob"))
    tiles = ui.div(
        _tile("Market split", f"{pk:.0%}" if pk is not None else "-", "full-match prices, split"),
        _tile("Model alone", f"{pm_:.0%}" if pm_ is not None else "-", "its own expected goals"),
        _tile("Blended", f"{pf:.0%}" if pf is not None else "-", "the chance used"),
        _tile("Price needs", f"{1 / odds:.0%}", f"{amer(odds)} to break even"),
        _tile("Edge", O.spct(p["edge"]), "expected profit per $1", tone="pos" if p["edge"] > 0 else "neg"),
        class_="bs-tiles")
    xm, xo = hv.get("xg_mkt"), hv.get("xg_model")
    hn, an = team_meta(d, "home")["name"], team_meta(d, "away")["name"]
    split = (f"Expected goals for the match: the market {hn} {xm[0]:.1f} - {xm[1]:.1f} {an}"
             + (f", the model {xo[0]:.1f} - {xo[1]:.1f}" if xo else "") + f"; {HV.SHARE:.0%} of them in the first half."
             if xm else "")
    how = HV.how_to(p)
    why = _sec("Why", ui.p(HV.why(d, p)), ui.p(split, class_="note") if split else None, ui.p(how) if how else None,
               ui.p("Kalshi's own half price can't check itself, and Polymarket's and DraftKings' half prices can't be "
                    "read, so the check is the exchanges' full-match prices split into halves.", class_="note"))
    rules = _rules(slate.rule_list("soccer", p, slate.user_config()) + [(True, "At most one half bet a match")])
    rc = records().get(("soccer", "half"))
    rtxt = f"Soccer half bets so far: {_wl(rc)}, {rc['units']:+.2f}u at 1 unit each." if rc and rc.get("n") else ""
    record = _sec("How bets like this have done", ui.p(rtxt) if rtxt else ui.p("None graded yet.", class_="note"))
    return _sheet(sid, head, tiles, why, rules, _game_facts(d), record, open_js=open_js)


def half_line(d, sid=None, nav=None):
    """The game card's second line when Kalshi has a recommended half bet on the match (None otherwise). sid: its
    sheet (tapping the line opens it); nav: the sheet's button to the game page."""
    hv = d.get("halves") or {}
    b = hv.get("best") if hv.get("pick") else None
    if not b or d.get("started"):
        return None
    go = f", function () {{ {nav} }}" if nav else ""
    tap = {"onclick": f"bmSheet('{sid}', event{go})", "title": "The numbers behind this bet"} if sid else {}
    b = {**b, "home": d["home"], "away": d["away"]}
    return ui.div(ui.span("HALF", class_="kchip rec"),
                  ui.span(f"{HV.describe(b)} {amer(b['odds'])}", class_="bb"),
                  ui.span(f"Kalshi · edge {O.spct(b['edge'])}", class_="bm"),
                  ui.span("Why ›", class_="bwhy") if sid else None, class_="bline tap" if sid else "bline", **tap)


def halves_section(d, unit):
    """The game page's soccer half markets (Kalshi): the recommended half bet, if any, with its sheet, then each half's
    chances against Kalshi's prices (folded away when there's no bet). None when Kalshi has no half prices."""
    hv = d.get("halves") or {}
    offers = hv.get("offers") or []
    if not offers or d.get("started"):
        return None
    b = hv.get("best") if hv.get("pick") else None
    hn, an = team_meta(d, "home")["name"], team_meta(d, "away")["name"]

    def is_bet(o):
        if b is None or o["market"] != b["market"] or str(o["selection"]) != str(b["selection"]):
            return False
        return (o.get("line") is None and b.get("line") is None) or (
            o.get("line") is not None and b.get("line") is not None and abs(float(o["line"]) - float(b["line"])) < 1e-9)

    def name(o):
        s = str(o["selection"])
        return f"{s.title()} {float(o['line']):g}" if HV.is_total(o["market"]) else {"H": hn, "D": "Draw", "A": an}.get(s, s)

    def order(o):
        if HV.is_total(o["market"]):
            return 1, float(o["line"]), 0 if o["selection"] == "OVER" else 1
        return 0, "HDA".index(str(o["selection"])) if str(o["selection"]) in "HDA" else 9, 0
    tables = []
    for h in HV.HALVES:
        hs = sorted((o for o in offers if HV.half_of(o["market"]) == h), key=order)
        if not hs:
            continue
        rows = [ui.tags.tr(ui.tags.td(name(o), " ", ui.span("BET", class_="kchip rec") if is_bet(o) else None),
                           ui.tags.td(pct(o["p_win"]), ui.tags.small(f"market {pct(o['p_win_mkt'])} · model "
                                                                     f"{pct(o['p_model'])}")),
                           ui.tags.td(amer(o["odds"]), ui.tags.small(f"{'Yes' if o['contract'] == 'yes' else 'No'} "
                                                                     f"{100 * o['price']:.0f}¢")),
                           ui.tags.td(ev_span(o["edge"])), class_="hvbet" if is_bet(o) else None) for o in hs]
        tables.append(ui.div(ui.div(HV.WORD[h].capitalize(), class_="barlabel"), ui.tags.table(
            ui.tags.thead(ui.tags.tr(*[ui.tags.th(x) for x in ("Bet", "Chance", "Kalshi", "EV")])),
            ui.tags.tbody(*rows), class_="bk")))
    box = None
    if b:
        sid = sheet_id("h", engine.game_id(d))
        try:  # never let the sheet break the game page
            sheet = half_sheet(d, b, sid, unit)
        except Exception:
            sheet = None
        b = {**b, "home": d["home"], "away": d["away"]}  # for the bet's words (an offer has no team names)
        units = _half_units(b, unit)
        box = ui.div(ui.div(ui.span("RECOMMENDED", class_="kchip rec"), " Half bet at Kalshi", class_="barlabel"),
                     ui.div(f"{HV.describe(b)}  {amer(b['odds'])}", class_="b"),
                     ui.div(f"{units:g}u (${units * unit:,.2f})  -  edge {O.spct(b['edge'])}"),
                     ui.div(ui.tags.b("Why: "), HV.why(d, b), class_="why"),
                     ui.div(HV.how_to(b), class_="note"),
                     ui.tags.button("Full breakdown ›", type="button", class_="bs-open", onclick=f"bmSheet('{sid}')",
                                    **{"aria-haspopup": "dialog"}) if sheet else None, sheet, class_="reco")
    xm = hv.get("xg_mkt")
    note = ui.div(("OddSea's chance is the exchanges' full-match prices split into halves (the market expects "
                   f"{xm[0] + xm[1]:.1f} goals, {HV.SHARE:.0%} of them in the first half), with the model blended in as "
                   "for the full match. " if xm else "") + "Kalshi's prices include its fee; an under is No on the over. "
                  "Positive EV in green; a bet also has to pass the same rules as any other.", class_="note")
    return ui.div(ui.h6("Halves (Kalshi)"), box,
                  ui.tags.details(ui.tags.summary(f"Kalshi's half prices ({len(offers)})" + ("" if b else ": no bet")),
                                  ui.div(*tables, class_="hcharts"), note, class_="hv-log", open=True if b else None),
                  class_="sect")


def card_sheet(p, gd, n, unit, open_js=None):
    """(sheet template, its id) for a Bets to take card (a recommended bet), or (None, '') when there's none."""
    sid = sheet_id("c", n, p.get("sport"), p.get("home"), p.get("away"))
    try:
        if p["market"] == "PROP":
            return prop_sheet(gd, {**p, "rec": True}, sid, unit, open_js), sid
        if HV.is_half(p["market"]):  # a soccer half bet: its own sheet (not the game's main bet)
            return (half_sheet(gd, p, sid, unit, open_js), sid) if gd else (None, "")
        return (game_sheet(gd, sid, unit, open_js), sid) if gd else (None, "")
    except Exception:
        return None, ""


def card_tap(p, gd, n, unit, nav=None):
    """What tapping a Bets to take card does (PC app and phone page): (its sheet, the card's attributes, the hint
    under it). It opens the bet's sheet, which has a button to the game page (nav); with no sheet, the game page."""
    sheet, sid = card_sheet(p, gd, n, unit, open_js=nav)
    if sheet is not None:
        return sheet, {"onclick": f"bmSheet('{sid}', event)", "tabindex": "0", "data-tap": ""}, "Tap for the full breakdown ›"
    if nav:
        return None, {"onclick": nav, "tabindex": "0", "data-tap": ""}, "Open game page ›"
    return None, {}, ""


def list_sheets(items, unit, nav_for):
    """The app's game list keeps each game's bet sheet (id 'bs-l-...') so tapping a card's bet line opens it
    without opening the game. nav_for(i, d): the sheet's button to the game page."""
    out = []
    for i, d in items:
        try:
            out.append(game_sheet(d, sheet_id("l", engine.game_id(d)), unit, open_js=nav_for(i, d)))
        except Exception:
            pass
        hv = d.get("halves") or {}
        if hv.get("pick") and hv.get("best") and not d.get("started"):  # its half bet's line opens this one
            try:
                out.append(half_sheet(d, hv["best"], sheet_id("lh", engine.game_id(d)), unit, open_js=nav_for(i, d)))
            except Exception:
                pass
    return [t for t in out if t is not None]


def ph_data(games) -> dict:
    """{game id: {player: his season}} for each game with player seasons, read by the prop sheets (theme.PAGE_JS
    hist): NFL players from props.attach_history plus their injury-report status, soccer players from
    props_soccer.player_seasons (with ESPN's lineup role and expected minutes)."""
    out = {}
    for d in games:
        if d.get("sport") not in ("nfl", "soccer") or not d.get("phist"):
            continue
        if d["sport"] == "soccer":
            out[engine.game_id(d)] = d["phist"]
            continue
        inj = {}
        for t in (d["home"], d["away"]):
            for x in (d.get("injuries") or {}).get(t) or []:
                inj[PR.norm(x.get("player"))] = x
        g = {}
        for nm, h in d["phist"].items():
            i = inj.get(PR.norm(nm)) or {}
            g[nm] = {**h, "inj": i.get("status") or "",
                     "snap": round(float(i["snap_share"]) * 100) if i.get("snap_share") is not None else None}
        out[engine.game_id(d)] = g
    return out


def ph_script(games):
    """The prop sheets' player data as one JSON script (id bmph), or None when no game has any."""
    data = ph_data(games)
    if not data:
        return None
    return ui.tags.script(ui.HTML(json.dumps(data, separators=(",", ":")).replace("</", "<\\/")),
                          type="application/json", id="bmph")


def _final_scores(d):
    e = d.get("espn") or {}
    if e.get("state") not in ("post", "in"):
        return None
    try:
        return int(e["home_score"]), int(e["away_score"]), e.get("state")
    except (TypeError, ValueError):
        return None


def verdict_nfl(d):
    fs = _final_scores(d)
    if not fs:
        return None
    hs, as_, st = fs
    act = hs - as_
    mk = d.get("mu_market")
    what = "Final" if st == "post" else "Live"
    txt = f"{what}: {side_name(d, act).replace('.0', '') if act else 'tied'}. Model said {side_name(d, d['mu_model'])}"
    if mk is not None:
        me, be = abs(act - d["mu_model"]), abs(act - mk)
        txt += f", market {side_name(d, mk)}."
        if st == "post":
            txt += (" Model was closer." if me < be - 0.25 else " Market was closer." if be < me - 0.25 else " Both equally close.")
            if abs(d["mu_model"] - mk) >= 1:
                lean_home = d["mu_model"] > mk
                who = d["home"] if lean_home else d["away"]
                if abs(act - mk) < 1e-9:  # landed exactly on the line: a push, neither won nor lost
                    txt += f" Model lean ({who} vs the line) pushed."
                else:
                    won = (act - mk > 0) == lean_home
                    txt += f" Model lean ({who} vs the line) {'won' if won else 'lost'}."
    return ui.div(txt, class_="verdict")


def verdict_soccer(d, hn, an):
    fs = _final_scores(d)
    if not fs:
        return None
    hs, as_, st = fs
    out = 0 if hs > as_ else 1 if hs == as_ else 2
    lab = [f"{hn} win", "draw", f"{an} win"][out]
    pm, ps = d["p_model"], d.get("sharp_1x2")
    txt = f"{'Final' if st == 'post' else 'Live'} {hs}-{as_} ({lab})."
    if st == "post":
        txt += f" Model gave this {pct(pm[out])}" + (f", market {pct(ps[out])}." if ps else ".")
        txt += f" Model expected {d['xg'][0]:.1f}-{d['xg'][1]:.1f} on xG."
    return ui.div(txt, class_="verdict")


def weather_line(d):
    t = weather_text(d)
    return ui.div(t, class_="sub") if t else None


def weather_text(d) -> str:
    """The NFL game's weather sentence ('' when there's no forecast)."""
    w = d.get("weather")
    if not w:
        return ""
    roof = w.get("roof") or ""
    if roof in ("dome", "closed"):
        txt = "Indoors (roof closed): no weather effect."
    elif roof == "retractable/unknown":
        txt = "Retractable roof: treated as closed, no wind effect."
    elif w.get("wind") is None:
        txt = "Outdoors: no forecast yet, average conditions assumed."
    else:
        t = f", {w['temp']:.0f}°F" if w.get("temp") is not None else ""
        rain = w.get("precip")
        r_txt = (", dry" if rain is not None and rain < 0.1 else
                 f", rain {rain:.1f} mm/h" if rain is not None else "")
        snow = ", snow" if (w.get("snow") or 0) > 0.1 else ""
        txt = f"Weather at kickoff: wind {w['wind']:.0f} mph{t}{r_txt}{snow}."
    adj = d.get("tau_adj")
    counted = d.get("wx_counted", True)  # False: the forecast is too far out for its rain and wind to count yet
    if adj is not None and abs(adj) >= 0.05:
        why = [x for x, on in (("rain", counted and (w.get("precip") or 0) >= 0.05),
                                ("wind", counted and (w.get("wind") or 0) > 7), ("turf", w.get("turf"))) if on]
        txt += (f" Total {adj:+.1f} pts for {', '.join(why) or 'conditions'}: the closing total has under-priced "
                "these since 2014.")
        kw, mn = d.get("tau_wx") or 0.0, d.get("wx_min")
        if d.get("tau_bet"):
            txt += " Rain and wind count toward the bet."
        elif counted and mn and abs(kw) >= mn and d.get("wx_hours") and not _kicked(d):
            txt += f" Rain and wind ({kw:+.1f}) count toward the bet from {d['wx_hours']:.0f} h before kickoff."
    if not counted and abs(d.get("tau_wx") or 0.0) >= 0.5 and d.get("wx_hours") and not _kicked(d):
        txt += (f" The forecast's rain and wind ({d['tau_wx']:+.1f} pts on the total) count from "
                f"{d['wx_hours']:.0f} h before kickoff, when forecasts have held up; further out they haven't.")
    return txt


def lineup_line(d, hn, an):
    t = lineup_text(d, hn, an)
    return ui.div(t, class_="sub") if t else None


def lineup_text(d, hn, an) -> str:
    """Soccer: what the player-rating lineup model did to each side's expected goals ('' without lineups)."""
    info = d.get("lineup_adj")
    if not info:
        return ""
    mh, ma = d.get("mult", (1.0, 1.0))
    kind = "confirmed" if info.get("type") == "confirmed" else "predicted"
    fx = lambda m: f"{(m - 1):+.0%}" if abs(m - 1) >= 0.005 else "no change"
    parts = [f"Lineup model ({kind} XIs vs each team's usual side): {hn} xG {fx(mh)}, {an} xG {fx(ma)}."]
    for side, nm in (("home", hn), ("away", an)):
        miss = info.get(side, {}).get("missing") or []
        if miss:
            parts.append(f"{nm} without regulars: " + ", ".join(n for n, _ in miss[:4]) + ".")
    return " ".join(parts)


def nfl_detail(d, unit):
    H, A = d["home"], d["away"]
    mu, mk, fair = d["mu_model"], d.get("mu_market"), d["mu_fair"]
    diff = (mu - mk) if mk is not None else None
    sub = ""
    if diff is not None:
        sub = (f"The model rates {H if diff > 0 else A} {abs(diff):.1f} points better than the market does."
               if abs(diff) >= 0.5 else "The model agrees with the market here.")
    sl = sim_lines(d)
    head = ui.div(
        ui.div(ui.div(ui.div("Prediction (blend)", class_="k"), pred_value(d)),
               (ui.div(ui.div("Simulated spread", class_="k"),
                       ui.div(sl["spread"], ui.span(f"model {side_name(d, mu)}", class_="vp"), class_="v"))
                if sl else
                ui.div(ui.div("Model projection", class_="k"), ui.div(side_name(d, mu), class_="v"))),
               ui.div(ui.div("Sharp market (no vig)", class_="k"), ui.div(side_name(d, mk) if mk is not None else "-", class_="v")),
               ui.div(ui.div("Projected total", class_="k"),
                      ui.div(f"{sl['total']:g}" if sl else f"{d['tau_model']:.1f}",
                             ui.span(f"model {d['tau_model']:.1f}" + (f" · market {d['tau_market']:.1f}"
                                                                      if d.get("tau_market") else ""), class_="vp"),
                             class_="v")),
               class_="row2"),
        ui.div(sub, class_="sub"), weather_line(d), verdict_nfl(d), class_="headline")

    wm, wk, wf = d["win_model"], d.get("win_market"), d.get("win_fair")
    two = lambda p: None if p is None else [1 - p, p]  # away / home, as the bars read
    bars = ui.div(ui.h6("Win probability"),
                  *chance_rows(d, [("Model", "market-anchored ratings", two(wm)),
                                   ("Market", "no vig", two(wk)),
                                   ("Blend", "used for the call and prices", two(wf) if wk is not None else None)]),
                  class_="sect")

    rows_s, rows_t, rows_m = [], [], []
    for b in ordered_books(d["books"]):
        if b in SHARP_ONLY:
            continue  # the exchanges' mid prices are the sharp reference (shown above), not a price to bet
        e = d["books"][b]
        nm = BOOKS.get(b, b)
        if "spread" in e:
            s = e["spread"]
            rows_s.append(ui.tags.tr(
                ui.tags.td(nm),
                ui.tags.td(f"{A} {s['away_pt']:+g} ({amer(s['away_price'])})", ui.tags.small(f"covers {pct(s['away_cover'], 1)}")),
                ui.tags.td(ev_span(s["away_ev"])),
                ui.tags.td(f"{H} {s['home_pt']:+g} ({amer(s['home_price'])})", ui.tags.small(f"covers {pct(s['home_cover'], 1)}"
                                                                                           + (f", push {pct(s['push'], 1)}" if s['push'] > 0.001 else ""))),
                ui.tags.td(ev_span(s["home_ev"]))))
        if "total" in e:
            t = e["total"]
            rows_t.append(ui.tags.tr(
                ui.tags.td(nm),
                ui.tags.td(f"Over {t['pt']:g} ({amer(t['over_price'])})", ui.tags.small(f"hits {pct(t['over'], 1)}")),
                ui.tags.td(ev_span(t["over_ev"])),
                ui.tags.td(f"Under {t['pt']:g} ({amer(t['under_price'])})", ui.tags.small(f"hits {pct(t['under'], 1)}")),
                ui.tags.td(ev_span(t["under_ev"]))))
        if "ml" in e:
            ml = e["ml"]
            rows_m.append(ui.tags.tr(
                ui.tags.td(nm),
                ui.tags.td(f"{A} {amer(ml['away_price'])}", ui.tags.small(f"implied {pct(1 / ml['away_price'], 1)}")),
                ui.tags.td(ev_span(ml["away_ev"])),
                ui.tags.td(f"{H} {amer(ml['home_price'])}", ui.tags.small(f"implied {pct(1 / ml['home_price'], 1)}")),
                ui.tags.td(ev_span(ml["home_ev"]))))

    def table(title, rows, note=None):
        if not rows:
            return None
        return ui.div(ui.h6(title), ui.tags.table(
            ui.tags.thead(ui.tags.tr(ui.tags.th("Book"), ui.tags.th(A if title != "Total" else "Over"), ui.tags.th("EV"),
                                     ui.tags.th(H if title != "Total" else "Under"), ui.tags.th("EV"))),
            ui.tags.tbody(*rows), class_="bk"), ui.div(note, class_="note") if note else None, class_="sect")

    margins = ui.div(ui.h6("Most likely final margins"),
                     dist_rows([("Tie" if k == 0 else f"{H if k > 0 else A} by {abs(k)}", p, "d" if k == 0 else "h" if k > 0
                                 else "a") for k, p in d.get("top_margins") or []],
                               "The chance of that exact margin, from the model's margin distribution; each is small, "
                               "and they are not the chance of winning."),
                     class_="sect") if d.get("top_margins") else None

    def injcol(team, side):
        qb, qv = d["qbs"][side]
        lst = d["injuries"].get(team) or []
        items = [ui.div(ui.span(p.get("status"), class_=f"chip {p.get('status')}"),
                        f"{p.get('player')} ({p.get('pos')})", ui.tags.small(f" {pct(p.get('snap_share') or 0)} of snaps",
                                                                            class_="muted"), class_="injrow")
                 for p in lst if (p.get("snap_share") or 0) >= 0.1][:8]
        return ui.div(ui.tags.b(team), ui.div(f"QB: {qb}", class_="injrow"),
                      ui.div(f"Injury effect on {team}'s score: {d['inj_pts'][side]:+.1f} pts", class_="injrow"),
                      *(items or [ui.div("No significant injuries listed", class_="injrow")]))

    inj = ui.div(ui.h6("Quarterbacks & injuries (ESPN, live)"), ui.div(injcol(A, "away"), injcol(H, "home"), class_="inj"),
                 class_="sect")
    note = ui.div(f"EV and cover chances use the fair line {side_name(d, fair)}: spreads 10% model / 90% sharp market, "
                  "totals 15% / 85%, the mixes that tested best against closing lines. Positive EV in green.", class_="note")
    return ui.div(BACK, detail_header(d), head, reco_box(d, unit), bars, sim_section(d),
                  table("Spread", rows_s), table("Total", rows_t), table("Moneyline", rows_m),
                  props_board(d), margins, inj, history_section(d), sources_section(d), note, class_="detail")


def sim_pick(x) -> dict:
    """The simulation's side of one DraftKings line (the likelier one; 'YES' for an anytime TD), with its chance,
    DraftKings' price for that side, Kalshi's chance for it (its own price, and the over-bias-corrected one used for
    value), and the value of DraftKings' price at Kalshi's chance."""
    p, kal, poly = x.get("p_over"), x.get("kalshi"), x.get("poly")

    def side_of(q, corr, over):  # (that exchange's own chance for the side, the value used: over bias out)
        if q is None:
            return None, None
        return (q, min(q, corr(q))) if over else (1 - q, min(1 - q, 1 - corr(q)))
    if x["stat"] == "td":
        side, ch, dk = "YES", p, x.get("over_odds")
    elif p >= 0.5:
        side, ch, dk = "OVER", p, x.get("over_odds")
    else:
        side, ch, dk = "UNDER", 1 - p, x.get("under_odds")
    over = side != "UNDER"
    ks, kc = side_of(kal, PR.corrected, over)
    ps, pc = side_of(poly, PR.pm_corrected, over)
    mc = PR.mixed(kc, pc)  # both exchanges, weighted as for bets
    return {"side": side, "chance": ch, "dk": dk, "kal": ks, "kal_c": kc, "poly": ps, "mix_c": mc,
            "value": mc * dk - 1 if mc is not None and dk else None}


def _stat_label(x) -> str:
    if x["stat"] == "td":
        return "Anytime TD"
    lab = PR.STATS.get(x["stat"], (x["stat"],))[0]
    return lab[:1].upper() + lab[1:]


def _avg(x) -> str:
    return f"{x['mean']:.0f}" if x["mean"] >= 10 else f"{x['mean']:.1f}"


def _mid_avg(x) -> str:
    """'sim median 63 · avg 70': the middle simulated game says which side most games land on; yards are skewed,
    so the average sits above it (a few big games pull it up)."""
    if x["stat"] == "td" or x.get("median") is None:
        return f"sim avg {_avg(x)}"
    med = x["median"]
    return f"sim median {med:.0f} · avg {_avg(x)}"


def _bet_keys(d) -> set:
    return {(x["player"], x["stat"], "YES" if x["stat"] == "td" else x["side"], round(float(x["line"]), 1))
            for x in d.get("props") or [] if x.get("rec")}


def props_board(d):
    """Player props, sportsbook style: each player's DraftKings lines with the simulation's pick (side, chance, fair
    price), Kalshi's chance for that side, and a BET tag where the line passes the Kalshi price check."""
    from itertools import groupby
    from . import playersim as PS
    lines = [x for x in d.get("sim_lines") or [] if x.get("p_over") is not None]
    if not lines:
        return props_section(d)  # no simulation on this run: the price table (or price checks) alone
    bets = _bet_keys(d)
    checks = {(x["player"], x["stat"], x["side"], round(float(x["line"]), 1)): x for x in d.get("prop_checks") or []}
    n = f"{PS.N_SIMS:,}"

    def team_table(rows):
        body = []
        for (team, player), xs in groupby(rows, key=lambda x: (x["team"], x["player"])):
            xs = list(xs)
            body.append(ui.tags.tr(ui.tags.td(ui.tags.b(player), ui.tags.small(f"{team} · {xs[0].get('pos') or ''}"),
                                              colspan="3"), class_="pgroup"))
            seen = set()
            for x in xs:  # his last 5 games and the matchup go under the first line of each stat
                body.append(_board_row(x, bets, checks, first=x["stat"] not in seen))
                seen.add(x["stat"])
        if not body:
            return ui.div("No DraftKings player lines for this team on this run.", class_="note")
        return ui.tags.table(  # short headers: they don't wrap, and the table must fit a phone
            ui.tags.thead(ui.tags.tr(*[ui.tags.th(h) for h in ("Prop", "DK", "Sim pick")])),
            ui.tags.tbody(*body), class_="bk props")

    # one button per team; the switch is plain JavaScript on the button itself, so it works on the phone page too
    pick = ("(function(b){var box=b.closest('.pboard');box.querySelectorAll('.pteam').forEach(function(t)"
            "{t.style.display=t.getAttribute('data-team')===b.getAttribute('data-team')?'':'none'});"
            "box.querySelectorAll('.ptabs button').forEach(function(x){x.classList.toggle('on',x===b)})})(this)")
    sides = [(d["away"], "away"), (d["home"], "home")]
    first = next((t for t, _ in sides if any(x["team"] == t for x in lines)), d["away"])
    tabs = ui.div(*[ui.tags.button(f"{t} {team_meta(d, side)['name']}" if team_meta(d, side)["name"] != t else t,
                                   type="button", class_="on" if t == first else None, onclick=pick,
                                   **{"data-team": t}) for t, side in sides], class_="chips ptabs")
    tables = [ui.div(team_table([x for x in lines if x["team"] == t]), class_="pteam",
                     style=None if t == first else "display:none", **{"data-team": t}) for t, _ in sides]
    return ui.div(ui.h6("Player props"), ui.div("Tap a line for his season against it.", class_="phint"), tabs,
                  *tables, _board_note(n), class_="sect pboard",
                  **{"data-g": engine.game_id(d), "data-gt": _game_txt(d)})


def _bp(x, side) -> dict:
    """A tappable prop line's attributes: bmProp opens its sheet (his season against this line)."""
    return {"data-bp": "", "tabindex": "0", "data-p": x["player"], "data-s": x["stat"],
            "data-l": f"{float(x['line']):g}", "data-side": "UNDER" if side == "UNDER" else "OVER"}


def _board_note(n: str):
    return ui.div(f"Sim pick: the side the model's {n} simulated games favour, with its chance and fair price (each "
                  "player's earlier games, scaled to this game's expected score and the opposing defense). Under each "
                  "stat: his last 5 games, newest first, and what the opposing defense has allowed his position this "
                  "season against what those offenses usually get (+12%: 12% more), with its rank. Both are context: "
                  "on 11,101 settled props neither added anything to the exchanges' price, which already reflects "
                  "them. The pick follows the median, his "
                  "middle simulated game, not the average: yards are lopsided (a few big games pull the average up), "
                  "so a player can average more than the line and still finish under it in most games. Kalshi / Poly: "
                  "each exchange's chance for that same side; value is DraftKings' price at their combined chance (over "
                  "bias taken out). BET: the line also beats the exchanges' price by your minimum edge with every rule "
                  "passing; those are the only props tracked (unders only, +200 or shorter: overs are paused). CHECK: no "
                  "DraftKings price was seen, so that's the price "
                  "to look for in the app. On this season's settled props the simulation was less accurate than Kalshi "
                  "(Brier 0.164 vs 0.151), so a sim pick on its own isn't a tested bet; it vetoes a bet when it gives "
                  "that side 5 to 15 points less than the exchanges.", class_="note")


def _board_row(x, bets, checks, first: bool = False):
    """One line of the props board: the prop, DraftKings' prices, the sim's pick, Kalshi's chance and value. first:
    the stat's first line, which also shows his last 5 games and the matchup."""
    s = sim_pick(x)
    ctx = PR.context_text(x.get("ctx"), x["stat"], short=True) if first else ""
    key = (x["player"], x["stat"], s["side"], round(float(x["line"]), 1))
    if x["stat"] == "td":
        dk_txt = [f"Yes {amer(x['over_odds'])}"] if x.get("over_odds") else ["no price"]
        sims = f"scored in {x['p_over']:.0%} of sims"
    else:
        dk_txt = ([f"O {amer(x['over_odds'])}", ui.tags.br(), f"U {amer(x['under_odds'])}"]
                  if x.get("over_odds") and x.get("under_odds") else ["no price"])
        sims = f"over in {x['p_over']:.0%} of sims"
    tag = (ui.span(f"BET {s['side']}", class_="kchip rec") if key in bets else
           ui.span(f"CHECK {amer(checks[key]['need'])}", class_="kchip lean") if key in checks else None)
    ex = " · ".join(t for t in ((f"Kalshi {s['kal']:.0%}" if s["kal"] is not None else ""),
                                 (f"Poly {s['poly']:.0%}" if s.get("poly") is not None else "")) if t)
    return ui.tags.tr(
        ui.tags.td(_stat_label(x) + ("" if x["stat"] == "td" else f" {x['line']:g}"), ui.tags.small(_mid_avg(x)),
                   ui.tags.small(ctx, class_="pctx") if ctx else None),
        ui.tags.td(*dk_txt, style="white-space:nowrap"),
        ui.tags.td(ui.span(s["side"], class_="kchip lean"), ui.tags.b(f" {s['chance']:.0%} "), tag,
                   ui.tags.small(f"fair {amer(1 / max(s['chance'], 1e-9))} · {sims}"),
                   ui.tags.small((ex + (f" · value {O.spct(s['value'])}" if s["value"] is not None else ""))
                                 if ex else "no exchange price")), **_bp(x, s["side"]))


def sim_picks_block(games):
    """Bets to take: the simulation's picks that Kalshi agrees with and DraftKings prices at positive value (by
    Kalshi's chance), best value first. Not tracked; the tracked props are the BET ones (cards above). Only the
    sides and prices the prop rules allow (no overs while they're paused, nothing longer than +200)."""
    rows, pr = [], PR.rules(slate.user_config())
    for d in games:
        if d.get("sport") != "nfl" or _kicked(d):
            continue
        bets = _bet_keys(d)
        for x in d.get("sim_lines") or []:
            if x.get("p_over") is None:
                continue
            s = sim_pick(x)
            key = (x["player"], x["stat"], s["side"], round(float(x["line"]), 1))
            ex = PR.mixed(s["kal"], s.get("poly"))  # the exchanges' own chance for the side
            if s["dk"] and ex is not None and ex >= 0.5 and s["value"] is not None and s["value"] > 0 \
                    and key not in bets and (s["side"] == "UNDER" or pr["overs"]) and s["dk"] <= pr["max_odds"] + 1e-9:
                rows.append((s["value"], d, x, s))  # the prop rules' sides and prices (overs are paused)
    if not rows:
        return None
    rows.sort(key=lambda t: -t[0])
    body = []
    for v, d, x, s in rows[:8]:
        what = (f"{x['player']} anytime TD" if x["stat"] == "td" else
                f"{x['player']} {s['side'].lower()} {x['line']:g} {_stat_label(x).lower()}")
        exs = " · ".join(t for t in ((f"Kalshi {s['kal']:.0%}" if s["kal"] is not None else ""),
                                      (f"Poly {s['poly']:.0%}" if s.get("poly") is not None else "")) if t)
        body.append(ui.tags.tr(ui.tags.td(f"{d['away']} @ {d['home']}", ui.tags.small(when(d))),
                               ui.tags.td(ui.span("SIM PICK", class_="kchip lean"), " ", ui.tags.b(what),
                                          ui.tags.small(f"sim {s['chance']:.0%} · {exs}")),
                               ui.tags.td(amer(s["dk"]), ui.tags.small(f"value {O.spct(v)}")),
                               **_bp(x, s["side"]), **{"data-g": engine.game_id(d), "data-gt": _game_txt(d)}))
    return ui.div(ui.h6("Sim picks: player props the simulation and the exchanges both like"), ui.tags.table(
        ui.tags.thead(ui.tags.tr(*[ui.tags.th(h) for h in ("Game", "Pick", "DraftKings")])),
        ui.tags.tbody(*body), class_="bk"),
        ui.div("The simulation's side, where the exchanges (Kalshi, Polymarket) favour the same side and DraftKings' "
               "price is worth more than their chance says (value). These clear no minimum edge, so they're like leans: "
               "small stakes at most, "
               "not tracked. Unders only while prop overs are paused. A prop becomes a recommended bet (cards above) "
               "only when its value reaches your minimum edge with every rule passing.", class_="note"),
        class_="sect panel")


def _poss(name: str) -> str:
    return f"{name}'" if name.endswith("s") else f"{name}'s"


def sim_sentence(x) -> str:
    """'From the model's 20,000 simulated games: Jalen Coker's receiving yards were over 46.5 in 31% of them
    (average 41). Kalshi: 46%.'"""
    from . import playersim as PS, props as P
    n = f"{PS.N_SIMS:,}"
    kal = f" Kalshi: {x['kalshi']:.0%}." if x.get("kalshi") is not None else ""
    if x["stat"] == "td":
        return f"From the model's {n} simulated games: {x['player']} scored a touchdown in {x['p_over']:.0%} of them.{kal}"
    lab = P.STATS.get(x["stat"], (x["stat"],))[0]
    avg = f"{x['mean']:.0f}" if x["mean"] >= 10 else f"{x['mean']:.1f}"
    return (f"From the model's {n} simulated games: {_poss(x['player'])} {lab} were over {x['line']:g} in "
            f"{x['p_over']:.0%} of them (average {avg}).{kal}")


def sim_lines_section(d):
    """Every player's DraftKings lines played out in the simulation: how often he went over each one."""
    from itertools import groupby
    rows = [x for x in d.get("sim_lines") or [] if x.get("p_over") is not None]
    if not rows:
        return None
    blocks = []
    for (team, player), xs in groupby(rows, key=lambda x: (x["team"], x["player"])):
        xs = list(xs)
        blocks.append(ui.div(ui.div(ui.tags.b(player), ui.tags.small(f"  {team} {xs[0].get('pos') or ''}".rstrip(),
                                                                       class_="muted")),
                             *[ui.div(sim_sentence(x), class_="sub", style="margin:2px 0 0 0") for x in xs],
                             style="margin:10px 0"))
    return ui.div(ui.h6("Simulated player lines"), *blocks, ui.div(
        "Each player's numbers come from his earlier games (this season and last, recent ones counting more), scaled "
        "to this game's expected score and played out in the simulated games, where his team's score moves his "
        "volume. Lines are DraftKings'. Tested on this season's settled Kalshi props, these chances are less "
        "accurate than Kalshi's (Brier 0.164 against 0.151; 0.211 is a blind guess), so they're shown for "
        "information: the simulation only vetoes a prop bet when it gives that side 5 to 15 points less than Kalshi.",
        class_="note"), class_="sect")


CHECKS_NOTE = ("DraftKings' prop prices weren't available on this run: its feed turns GitHub's servers away, and your "
               "PC sends them only while it's on. ESPN still shows DraftKings' lines, so these are the lines where the "
               "exchanges' price (Kalshi, Polymarket) says DraftKings' usual price could be a bet. Open the prop in the "
               "DraftKings app and bet it only on this exact line, at this price or better. Price checks aren't tracked.")


def _k_txt(x) -> str:
    """The exchanges' chance for a prop side: their own price, then the value used (over bias out) when it differs."""
    raw, adj = x.get("p_raw"), x["p_mkt"]
    src = ("Kalshi + Poly" if x.get("p_kal") is not None and x.get("p_poly") is not None else
           "Poly" if x.get("p_poly") is not None and x.get("p_kal") is None else "Kalshi")
    return f"{src} {raw:.1%}" + (f" → {adj:.1%}" if raw is not None and abs(raw - adj) >= 0.0005 else "")


def price_checks_block(games):
    """Bets to take: the run's player-prop price checks (when there were no DraftKings prices), likeliest first."""
    rows = sorted(((x["need"], d, x) for d in games if d.get("sport") == "nfl" and not _kicked(d)
                   for x in d.get("prop_checks") or []), key=lambda t: t[0])
    if not rows:
        return None
    body = [ui.tags.tr(ui.tags.td(f"{d['away']} @ {d['home']}", ui.tags.small(when(d))),
                       ui.tags.td(ui.tags.b(PR.describe(x)), ui.tags.small(x.get("team") or "")),
                       ui.tags.td(ui.tags.b(f"{amer(need)} or better"), ui.tags.small(_k_txt(x))),
                       **_bp(x, x.get("side")), **{"data-g": engine.game_id(d), "data-gt": _game_txt(d)})
            for need, d, x in rows[:12]]
    return ui.div(ui.h6("Price checks: player props to check in the DraftKings app"), ui.tags.table(
        ui.tags.thead(ui.tags.tr(*[ui.tags.th(h) for h in ("Game", "Prop", "Bet it at")])),
        ui.tags.tbody(*body), class_="bk"), ui.div(CHECKS_NOTE, class_="note"), class_="sect panel")


def _checks_section(d):
    rows = [ui.tags.tr(ui.tags.td(ui.tags.b(PR.describe(x)), ui.tags.small(x.get("team") or "")),
                       ui.tags.td(f"line {x['line']:g}", ui.tags.small("price not seen")),
                       ui.tags.td(_k_txt(x), ui.tags.small(f"fair {amer(1 / x['p_mkt'])}" if x["p_mkt"] > 0 else "")),
                       ui.tags.td(ui.tags.b(f"{amer(x['need'])} or better")), **_bp(x, x.get("side")))
            for x in d.get("prop_checks") or []]
    return ui.div(ui.h6("Player props: price checks"), ui.div("Tap a line for his season against it.", class_="phint"),
                  ui.tags.table(
        ui.tags.thead(ui.tags.tr(*[ui.tags.th(h) for h in ("Prop", "DraftKings", "Exchanges", "Bet it at")])),
        ui.tags.tbody(*rows), class_="bk"), ui.div(CHECKS_NOTE, class_="note"), class_="sect",
        **{"data-g": engine.game_id(d), "data-gt": _game_txt(d)})


def props_section(d):
    """Player props on an NFL game: each DraftKings price against Kalshi's chance for it, best edges first."""
    ps = d.get("props") or []
    if not ps and d.get("prop_checks") and not d.get("started"):
        return _checks_section(d)
    if not ps:
        if d.get("props_n") is None or d.get("started"):
            return None
        return ui.div(ui.h6("Player props"), ui.div(
            "No player props to compare yet: DraftKings usually posts yards and receptions 2 to 4 days before kickoff, "
            "and Kalshi lists the same players about then.", class_="note"), class_="sect")
    me, pr = PR.min_edge(slate.user_config()), PR.rules(slate.user_config())
    rows = []
    for x in ps[:12]:
        raw, adj = x.get("p_raw"), x["p_mkt"]
        k_txt = f"{raw:.1%}" + (f" → {adj:.1%}" if raw is not None and abs(raw - adj) >= 0.0005 else "")
        blk = x.get("block") or ""
        tag = (ui.span("RECOMMENDED", class_="kchip rec") if x.get("rec") else
               None if blk.startswith("below") else ui.tags.small(f"Not a bet: {blk}", class_="muted"))
        venue = "Polymarket" if x.get("book") == "polymarket_buy" else "DraftKings"
        rows.append(ui.tags.tr(
            ui.tags.td(ui.tags.b(PR.describe(x)), ui.tags.small(x.get("team") or ""), tag),
            ui.tags.td(amer(x["odds"]), ui.tags.small(f"{venue} · needs {1 / x['odds']:.1%}")),
            ui.tags.td(k_txt, ui.tags.small((f"fair {amer(1 / adj)}" if adj > 0 else "")
                                            + (f" · Poly {x['p_poly']:.0%}" if x.get("p_poly") is not None else "")
                                            + (f" · sim {x['p_sim']:.0%}" if x.get("p_sim") is not None else ""))),
            ui.tags.td(ev_span(x["edge_mkt"])), **_bp(x, x.get("side"))))
    return ui.div(ui.h6("Player props: DraftKings and Polymarket vs the exchanges"),
                  ui.div("Tap a line for his season against it.", class_="phint"), ui.tags.table(
        ui.tags.thead(ui.tags.tr(*[ui.tags.th(h) for h in ("Prop", "Price", "Exchanges", "Edge")])),
        ui.tags.tbody(*rows), class_="bk"),
        ui.div(f"The best {len(rows)} of {d.get('props_n', len(ps))} prop prices on this game (DraftKings, and Polymarket "
               f"with its fee included) that Kalshi also prices. Most sit 5-10% below Kalshi: that's the margin. A prop is "
               f"recommended at +{me:.0%} or more, measured after taking out Kalshi's over bias (its overs have hit 1-3 "
               "points less often than priced) and still positive at the worse side of its bid/ask, priced "
               f"{amer(pr['min_odds'])} to {amer(pr['max_odds'])}, with the player not on the injury report; one per "
               "player, at most three a game. A DraftKings price must also beat Polymarket's chance for it when "
               "Polymarket prices it."
               + ("" if pr["overs"] else " Overs (milestones and anytime TDs too) are paused: the tracked prop overs "
                  "went 6-19 even though they beat the exchanges' closing price, while unders went 55-51. Their "
                  "prices are still logged, so they keep being measured."), class_="note"), class_="sect",
        **{"data-g": engine.game_id(d), "data-gt": _game_txt(d)})


def soccer_detail(d, unit):
    H, A = d["home"], d["away"]
    hn, an = team_meta(d, "home")["name"], team_meta(d, "away")["name"]
    pm, pf, ps = d["p_model"], d["p_fair"], d.get("sharp_1x2")
    fav = max(range(3), key=lambda i: pm[i])
    head = ui.div(
        ui.div(ui.div(ui.div("Prediction (blend)", class_="k"), pred_value(d)),
               ui.div(ui.div("Expected goals (model)", class_="k"), ui.div(f"{d['xg'][0]:.2f} - {d['xg'][1]:.2f}", class_="v")),
               ui.div(ui.div("Model (market-anchored)", class_="k"),
                      ui.div(f"{pct(pm[0])} / {pct(pm[1])} / {pct(pm[2])}", class_="v")),
               ui.div(ui.div("Market (no vig)", class_="k"),
                      ui.div(f"{pct(ps[0])} / {pct(ps[1])} / {pct(ps[2])}" if ps else "-", class_="v")), class_="row2"),
        ui.div(f"Home / draw / away. Model's most likely result: {[hn + ' win', 'draw', an + ' win'][fav]}; "
               f"fair Asian handicap {H} {d['ah_line']:+.2f}, fair total {d['total_line']:.2f} goals.", class_="sub"),
        lineup_line(d, hn, an), verdict_soccer(d, hn, an), class_="headline")
    bars = ui.div(ui.h6("Result probability"),
                  *chance_rows(d, [("Model", "market-anchored ratings", list(pm) if pm else None),
                                   ("Market", "no vig", list(ps) if ps else None),
                                   ("Blend", "used for the call and prices", list(pf) if ps and pf else None)]),
                  class_="sect")
    r1 = []
    for b in ordered_books(d["books1x2"]):
        if b in SHARP_ONLY:
            continue  # the exchanges' mid prices are the sharp reference ('Market (no vig)' above), not a price to bet
        v = d["books1x2"][b]
        r1.append(ui.tags.tr(ui.tags.td(BOOKS.get(b, b)),
                             *[ui.tags.td(amer(v[i]), ui.tags.small(ev_span(pf[i] * v[i] - 1))) for i in range(3)]))
    t1 = ui.div(ui.h6("Match result - price and EV"), ui.tags.table(
        ui.tags.thead(ui.tags.tr(ui.tags.th("Book"), ui.tags.th(H), ui.tags.th("Draw"), ui.tags.th(A))),
        ui.tags.tbody(*r1), class_="bk"), class_="sect") if r1 else None
    r2 = []
    for b in ordered_books(d["booksou"]):
        if b in SHARP_ONLY:
            continue
        o, u = d["booksou"][b]
        r2.append(ui.tags.tr(ui.tags.td(BOOKS.get(b, b)),
                             ui.tags.td(amer(o), ui.tags.small(ev_span(d["po_fair"] * o - 1))),
                             ui.tags.td(amer(u), ui.tags.small(ev_span((1 - d["po_fair"]) * u - 1)))))
    t2 = ui.div(ui.h6(f"Over / under 2.5 goals - model over {pct(d['po_fair'])}"), ui.tags.table(
        ui.tags.thead(ui.tags.tr(ui.tags.th("Book"), ui.tags.th("Over 2.5"), ui.tags.th("Under 2.5"))),
        ui.tags.tbody(*r2), class_="bk"), class_="sect") if r2 else None
    extra = ui.div(ui.h6("Other markets (model)"),
                   ui.div(f"Both teams to score {pct(d['btts'])}  ·  Over 1.5 {pct(d['ou'][1.5])}  ·  "
                          f"Over 3.5 {pct(d['ou'][3.5])}"),
                   ui.div(ui.div(f"Most likely exact scores ({H} first, blended with the market)", class_="barlabel"),
                          dist_rows([(f"{x}-{y}", p, "h" if x > y else "a" if y > x else "d") for x, y, p in d["scores"]],
                                    "The chance of that exact score: much smaller than the chance of the result it "
                                    "belongs to (Result probability above).")),
                   class_="sect")

    lu = d.get("lineup")
    lu_type = (lu or {}).get("type")

    def abs_col(team, name, side):
        lst = sorted(d["absences"].get(team, []), key=lambda x: -(x["att_share"] + x["min_share"] * 0.1))
        items = [ui.div(ui.span("out" if x["p_out"] >= 0.9 else "doubt", class_=f"chip {'out' if x['p_out'] >= 0.9 else 'doubt'}"),
                        f"{x['player']}", ui.tags.small(f" {x['reason'][:40]}", class_="muted"), class_="injrow")
                 for x in lst[:8]]
        starters = ((lu or {}).get(side) or {}).get("starters") or []
        xi = ui.div(ui.tags.small(("Confirmed XI: " if lu_type == "confirmed" else "Predicted XI: ") +
                                  ", ".join(p["name"].split()[-1] for p in starters)), class_="injrow") if starters else None
        m = d["mult"][0 if side == "home" else 1]
        empty = "No notable absences" if has_avail else "No absence data on this run"
        return ui.div(ui.tags.b(name), ui.div(f"Availability effect on {name}'s xG: x{m:.2f}", class_="injrow"),
                      *(items or [ui.div(empty, class_="injrow")]), xi)
    # FotMob (lineups, most leagues' absences) stopped answering automated requests on Dec 3 2026; FPL still covers the
    # Premier League's injuries. With neither for this match, say there's no data rather than 'no absences'.
    has_avail = bool(lu or d["absences"].get(H) or d["absences"].get(A) or d.get("comp") == "EPL")
    avail = ui.div(ui.h6("Lineups & absences (FotMob / FPL)" + (" - lineups confirmed" if lu_type == "confirmed" else "")),
                   ui.div(abs_col(H, hn, "home"), abs_col(A, an, "away"), class_="inj"),
                   None if has_avail else ui.div("FotMob isn't answering automated requests, so lineups and absences "
                                                 "aren't known for this match; the prices still reflect them.",
                                                 class_="note"), class_="sect")
    note = ui.div("EV uses the model + market chance (about 10% model, 90% the exchanges' mid prices), the mix that "
                  "tested best; a green EV can come from the model's view alone, which isn't a bet. Positive EV in green.",
                  class_="note")
    oa, t3 = d.get("ou_alt"), None
    if oa and oa.get("p_fair") is not None and (oa.get("books") or {}).get("draftkings"):
        o_, u_ = oa["books"]["draftkings"]
        ln = f"{oa['line']:g}"
        t3 = ui.div(ui.h6(f"Over / under {ln} goals (DraftKings' main line) - over {pct(oa['p_fair'])}"), ui.tags.table(
            ui.tags.thead(ui.tags.tr(ui.tags.th("Book"), ui.tags.th(f"Over {ln}"), ui.tags.th(f"Under {ln}"))),
            ui.tags.tbody(ui.tags.tr(ui.tags.td("DraftKings"),
                                     ui.tags.td(amer(o_), ui.tags.small(ev_span(oa["p_fair"] * o_ - 1))),
                                     ui.tags.td(amer(u_), ui.tags.small(ev_span((1 - oa["p_fair"]) * u_ - 1))))),
            class_="bk"), ui.div(f"Priced from the market: the exchanges' own {ln}-goal prices (Kalshi, Polymarket: "
                                 f"over {pct(oa['p_mkt'])}); the model (market-anchored ratings) says "
                                 f"{pct(oa.get('p_model'))}.", class_="note"),
            class_="sect")
    try:  # the half markets (Kalshi): right under the main bet when one is a bet, else after the other markets
        hs = halves_section(d, unit)
    except Exception:
        hs = None
    hpick = bool((d.get("halves") or {}).get("pick"))
    return ui.div(BACK, detail_header(d), head, reco_box(d, unit), hs if hpick else None, bars, sim_section(d), t1, t2,
                  t3, extra, None if hpick else hs, soccer_props_board(d), avail, history_section(d), sources_section(d),
                  note, class_="detail")


SOCCER_PROP_TABS = [("goal", "Goals"), ("assist", "Assists"), ("soa", "Goal or assist"), ("shots", "Shots"),
                    ("sot", "On target")]


def soccer_prop_chance(r):
    """The model's chance shown for a soccer prop: goals from the FotMob simulation while its data is fresh, the
    rest (and goals otherwise) from the ESPN player model (soccer_stats)."""
    if (r.get("stat") or "goal") == "goal" and r.get("p_sim") is not None:
        return r["p_sim"]
    return r.get("p_mod")


def _soccer_overs() -> bool:
    """Whether soccer prop overs (every soccer prop bet) can be recommended (props_soccer.RULES)."""
    from . import props_soccer as PSO
    return bool(PSO.RULES.get("overs", True))


def soccer_props_board(d):
    """Soccer player props, sportsbook style: a button per team and per prop (goals, assists, goal or assist, shots,
    shots on target). Each player's DraftKings prices (1+, 2+, ...) with the model's chance if he plays, and Kalshi's
    chance and value where Kalshi lists the prop; BET where every rule passes."""
    rows = [r for r in d.get("sprops") or [] if r.get("odds")]
    if not rows:
        return None
    hn, an = team_meta(d, "home")["name"], team_meta(d, "away")["name"]
    sides = [(d["home"], hn), (d["away"], an)]
    stats = [(s, lab) for s, lab in SOCCER_PROP_TABS if any((r.get("stat") or "goal") == s for r in rows)]
    t0 = next((t for t, _ in sides if any(r["team"] == t for r in rows)), d["home"])
    s0 = next((s for s, _ in stats if any(r["team"] == t0 and (r.get("stat") or "goal") == s for r in rows)), stats[0][0])

    def label(st, k):  # (a tapped price's sheet reads its milestone back from this: 'N+', else 1)
        if st == "goal":
            return "To score" if k == 1 else f"{k}+"
        return "Yes" if st == "soa" and k == 1 else f"{k}+"

    def chance_txt(p):   # the long shots' chances would round to "0%"
        return "<1%" if p < 0.005 else ">99%" if p > 0.995 else f"{p:.0%}"

    def player_row(name, xs):
        r0, st = xs[0], xs[0].get("stat") or "goal"
        bits = [str(r0.get("grp") or r0.get("pos") or "")]
        mins = r0.get("mins_mod") if r0.get("mins_mod") is not None else r0.get("mins")
        if r0.get("role") == "out":
            bits.append("not in the squad")
        elif mins is not None:
            bits.append(f"~{mins:.0f} min" + {"start": " (starting)", "bench": " (on the bench)"}.get(r0.get("role"), ""))
        lines = []
        for r in sorted(xs, key=lambda x: x["k"]):
            p = soccer_prop_chance(r)
            lines.append(ui.div(
                ui.span(label(st, r["k"]), class_="k"), ui.tags.b(amer(r["odds"])),
                ui.tags.i(f"model {chance_txt(p)}") if p is not None else None,
                ui.tags.i(f"Kalshi {r['kal']:.0%} · {O.spct(r['edge'])}", class_="v" if r.get("edge", 0) > 0 else None)
                if r.get("kal") is not None else None,
                ui.span("BET", class_="kchip rec") if r.get("rec") else None, class_="ms"))
        # a row opens his sheet (theme.PAGE_JS bmSoc: the player from <b>, the stat from its table's data-stat)
        return ui.tags.tr(ui.tags.td(ui.tags.b(name), ui.tags.small(" · ".join(b for b in bits if b))), ui.tags.td(*lines),
                          tabindex="0")

    tables = []
    for t, _ in sides:
        for s, lab in stats:
            by: dict = {}
            for r in rows:
                if r["team"] == t and (r.get("stat") or "goal") == s:
                    by.setdefault(r["player"], []).append(r)
            order = sorted(by.items(), key=lambda kv: (-(soccer_prop_chance(min(kv[1], key=lambda x: x["k"])) or 0), kv[0]))
            body = (ui.tags.table(ui.tags.thead(ui.tags.tr(ui.tags.th("Player"), ui.tags.th("DraftKings · model · Kalshi"))),
                                  ui.tags.tbody(*[player_row(n, v) for n, v in order]), class_="bk props")
                    if order else ui.div(f"No DraftKings {lab.lower()} prices for this team.", class_="note"))
            tables.append(ui.div(body, class_="pteam", style=None if (t, s) == (t0, s0) else "display:none",
                                 **{"data-team": t, "data-stat": s}))
    tabs = ui.div(*[ui.tags.button(nm, type="button", class_="on" if t == t0 else None, onclick="bmProps(this,'team')",
                                   **{"data-v": t}) for t, nm in sides], class_="chips ptabs")
    stabs = ui.div(*[ui.tags.button(lab, type="button", class_="on" if s == s0 else None, onclick="bmProps(this,'stat')",
                                    **{"data-v": s}) for s, lab in stats], class_="chips ptabs pstats")
    hint = ui.div("Tap a price for his matches this season against it.", class_="phint") if d.get("phist") else None
    board = ui.div(ui.h6("Player props"), hint, tabs, stabs, *tables, ui.div(
        "DraftKings' price for each milestone, the model's chance if he plays, and Kalshi's chance and value where "
        "Kalshi lists the prop (goalscorers; assists and goal-or-assist in the Premier and Champions League). The "
        "model: his shots, shots on target, goals and assists per 90 from ESPN's box scores (this season and last) "
        "times his expected minutes, scaled to the opponent; minutes from ESPN's lineup once it's out (about an hour "
        "before kickoff), else his recent starts. On this season's matches it was calibrated (shots 1+: 48% said, "
        "48% happened; assists 1+: 6.4% said, 6.2%). Goals use the FotMob simulation while its data is fresh. "
        "DraftKings is usually well above the model: these prices are one-way with a big margin (its goalscorer "
        "prices add up to about 3 scorers a team where the match model expects about 1.5 goals), and it prices bench "
        "players as if they start. The model above DraftKings is rare; Results tracks whether those win more than "
        "the price says. The model never makes a bet: BET means DraftKings beats Kalshi's price by your soccer "
        "minimum edge with every rule passing (tracked). Shots have no exchange price, so they're never bets; their "
        "prices are logged to test the model against DraftKings (Results)."
        + ("" if _soccer_overs() else " No soccer prop is a bet for now: they're all overs (to score, an assist), "
           "and prop overs are paused after going 1-9 here and 6-19 in the NFL. Prices are still logged."),
        class_="note"),
        class_="sect pboard spboard", **{"data-team": t0, "data-stat": s0, "data-g": engine.game_id(d),
                                         "data-gt": _game_txt(d)})
    # htmltools indents every tag on its own line; with thousands of price lines that's about half the board's
    # size. Between these tags the spaces show nothing (the chips and price lines are flex rows), so they go.
    return ui.HTML(re.sub(r">\s+<", "><", str(board)))


# ---------------------------------------------------------------------------------- UI
# Free ESPN score update whenever the app is opened or you come back to its tab (at most every 2 minutes),
# and every 3 minutes while a game on screen is live. No Odds API credits; the model itself never re-runs.
AUTO_UPDATE_JS = """
(function () {
  var last = 0;
  function trig(force) {
    if (!window.Shiny || !Shiny.setInputValue) return;
    var now = Date.now();
    if (!force && now - last < 120000) return;
    last = now;
    Shiny.setInputValue('auto_upd', now, {priority: 'event'});
  }
  document.addEventListener('visibilitychange', function () {
    if (document.visibilityState === 'visible') trig(false);
  });
  window.addEventListener('focus', function () { trig(false); });
  (function hook() {  // Shiny signals 'connected' through jQuery
    if (window.jQuery) {
      jQuery(document).on('shiny:connected', function () { setTimeout(function () { trig(true); }, 1200); });
    } else { setTimeout(hook, 100); }
  })();
  setInterval(function () {
    if (document.visibilityState === 'visible' && document.querySelector('.live')) trig(true);
  }, 180000);
})();
"""



app_ui = ui.page_navbar(
    ui.nav_panel(
        "Games",
        ui.div(ui.input_action_button("upd_m", "Update scores (free)", class_="btn-upd-m"),
               ui.input_action_button("run_m", "Run model", class_="btn-run-m"), class_="run-m-wrap"),
        ui.output_ui("run_status"),
        ui.input_radio_buttons("league", None, {"ALL": "All", **COMP_NAMES}, selected="ALL", inline=True),
        ui.input_radio_buttons("kind", None, KIND_CHOICES, selected="ALL", inline=True),
        ui.layout_columns(ui.output_ui("game_list"), ui.output_ui("game_detail"),
                          col_widths={"sm": (12, 12), "lg": (5, 7)}),
        value="games",
    ),
    ui.nav_panel(
        "Bets to take",
        ui.div(ui.input_action_button("upd_m2", "Update scores (free)", class_="btn-upd-m"),
               ui.input_action_button("run_m2", "Run model", class_="btn-run-m"), class_="run-m-wrap"),
        ui.output_ui("run_status2"),
        ui.output_ui("bet_cards"),
        ui.output_ui("run_notes"),
        value="bets",
    ),
    ui.nav_panel(
        "Results",
        ui.div("Finished games: the model's bet on each one and whether it hit. Updated by either button - the "
               "free score update is enough.", class_="pagehint"),
        ui.output_ui("results_view"),
        ui.output_ui("pricelog_view"),
        value="results",
    ),
    ui.nav_panel(
        "Model history",
        ui.div(H.INTRO, class_="hintro"),
        ui.div(
            ui.input_radio_buttons("h_sport", None, {"nfl": "NFL", "soccer": "Soccer"}, selected="nfl", inline=True),
            ui.output_ui("h_filters"),
            ui.input_action_button("h_build", "Rebuild history (free, ~3 min)", class_="btn-upd-m",
                                   style="flex:0 0 auto;margin:0"),
            class_="hfilt"),
        ui.output_text("h_status"),
        ui.output_ui("h_view"),
        value="history",
    ),
    ui.nav_panel(
        "Pick tracker",
        ui.div(ui.input_action_button("grade", "Grade finished games"), ui.output_text("grade_status"),
               class_="statusline", style="margin-top:14px"),
        ui.output_ui("tracker_view"),
        value="tracker",
    ),
    ui.nav_panel(
        "Settings",
        ui.layout_columns(
            ui.card(
                ui.card_header("Staking"),
                ui.input_numeric("unit", "Unit size ($)", 10, min=1, step=1),
                ui.input_numeric("bankroll", "Bankroll ($) - sets unit sizing via quarter-Kelly", 1000, min=10, step=50),
                ui.div("Stakes are quarter-Kelly rounded to the nearest 0.5 unit (min 0.5u, max 3u).", class_="note"),
            ),
            ui.card(
                ui.card_header("What to recommend"),
                ui.input_numeric("edge_nfl", "Minimum edge NFL (%)", 3, min=0, step=0.5),
                ui.input_numeric("edge_soccer", "Minimum edge soccer (%)", 3, min=0, step=0.5),
                ui.input_numeric("soccer_days", "Soccer: days ahead", 3, min=1, max=10),
                ui.input_checkbox_group("comps", "Soccer competitions",
                                        {k: v for k, v in COMP_NAMES.items() if k != "NFL"},
                                        selected=["EPL", "LALIGA", "SERIEA", "UCL", "UEL"]),
            ),
            ui.card(
                ui.card_header("Data sources"),
                ui.output_ui("cloud_status"),
                ui.output_ui("key_status"),
                ui.div("Live: ESPN (scores, NFL injuries, logos), FotMob (soccer injuries, suspensions, lineups), "
                       "Fantasy Premier League, nflverse, football-data.co.uk. Add or change keys with keys.bat.",
                       class_="note"),
            ),
            col_widths={"sm": (12, 12, 12), "lg": (4, 4, 4)},
        ),
        ui.input_action_button("save", "Save settings", class_="btn-primary"),
        ui.output_text("save_status"),
        value="settings",
    ),
    ui.nav_spacer(),
    ui.nav_control(T.theme_button()),
    ui.nav_control(ui.input_action_button("upd", "Update scores (free)", class_="btn-upd",
                                          title="ESPN only - no Odds API credits")),
    ui.nav_control(ui.input_action_button("run", "Run model", class_="btn-run",
                                          title="Full re-price - free: DraftKings via ESPN, sharp prices via Kalshi and Polymarket")),
    id="nav",
    title=T.brand(),
    window_title=T.APP_NAME,
    navbar_options=ui.navbar_options(underline=False),
    header=ui.TagList(ui.head_content(ui.HTML(T.FONTS), ui.tags.script(ui.HTML(T.PAGE_JS))),
                      ui.tags.style(ui.HTML(T.CSS)), ui.tags.script(ui.HTML(AUTO_UPDATE_JS)),
                      ui.output_ui("ph_json")),  # the prop sheets' player data: above the tabs, so always drawn
    fillable=False,
)


# ---------------------------------------------------------------------------------- server
def server(input, output, session):
    result = reactive.value(engine.load_last())  # show the last saved run; nothing is re-run on open
    selected = reactive.value(None)
    tracker_tick = reactive.value(0)
    grade_msg = reactive.value("")
    save_msg = reactive.value("")

    @reactive.effect
    def _load_settings():  # once, from config.json
        c = slate.user_config()
        ui.update_numeric("unit", value=c.get("unit", 10))
        ui.update_numeric("bankroll", value=c.get("bankroll", 1000))
        ui.update_numeric("edge_nfl", value=round(100 * c["min_edge"]["nfl"], 2))
        ui.update_numeric("edge_soccer", value=round(100 * c["min_edge"]["soccer"], 2))
        ui.update_numeric("soccer_days", value=c.get("soccer_days", 3))
        ui.update_checkbox_group("comps", selected=c.get("soccer_comps"))

    async def _with_progress(fn, first_msg):
        """Run a slow job in a worker thread while the progress bar shows its current step."""
        state = {"f": 0.01, "m": first_msg}
        with ui.Progress(min=0, max=1) as p:
            p.set(state["f"], message=state["m"])
            fut = asyncio.get_running_loop().run_in_executor(None, lambda: fn(lambda f, m: state.update(f=f, m=m)))
            while not fut.done():
                p.set(state["f"], message=state["m"])
                await asyncio.sleep(0.4)
            return await fut

    running = {"on": False, "auto": False}
    RUN_BTNS, UPD_BTNS = ("run", "run_m", "run_m2"), ("upd", "upd_m", "upd_m2")

    async def _job(fn, first_msg, busy_label):
        for _ in range(150):  # a background score update finishes in seconds: wait for it, don't drop the tap
            if not (running["on"] and running["auto"]):
                break
            await asyncio.sleep(0.2)
        if running["on"]:  # ignore extra taps while something is running
            return None
        running["on"] = True
        for b in RUN_BTNS + UPD_BTNS:
            ui.update_action_button(b, disabled=True)
        try:
            return await _with_progress(fn, first_msg)
        except Exception as e:
            ui.notification_show(f"{busy_label} failed: {e}", type="error", duration=15)
            return None
        finally:
            running["on"] = False
            for b in RUN_BTNS + UPD_BTNS:
                ui.update_action_button(b, disabled=False)

    @reactive.effect
    @reactive.event(input.run, input.run_m, input.run_m2)
    async def _run():
        if cloud.enabled():  # runs on GitHub (works with the PC off too); results are copied back here
            res = await _job(lambda cb: cloud.trigger("run", cb), "Starting the model on GitHub...", "Run")
        else:
            res = await _job(lambda cb: engine.run(cb), "Starting full run (free odds)...", "Run")
        if res is not None:
            result.set(res)
            selected.set(None)
            tracker_tick.set(tracker_tick() + 1)

    @reactive.effect
    @reactive.event(input.upd, input.upd_m, input.upd_m2)
    async def _update():
        if cloud.enabled():
            res = await _job(lambda cb: cloud.trigger("scores", cb), "Updating scores on GitHub...", "Score update")
        else:
            res = await _job(lambda cb: engine.refresh_scores(cb), "Updating scores from ESPN (free)...", "Score update")
        if res is not None:
            result.set(res)
            tracker_tick.set(tracker_tick() + 1)
            ui.notification_show(res.notes[0] if res.notes else "Scores updated", duration=6)

    async def _cloud_pull():
        """Cloud mode: copy newer results from GitHub (a scheduled run, or one started on the phone)."""
        if running["on"]:
            return
        running["on"] = running["auto"] = True
        try:
            changed = await asyncio.get_running_loop().run_in_executor(None, cloud.pull)
        except Exception:
            changed = False
        finally:
            running["on"] = running["auto"] = False
        res = engine.load_last() if changed else None
        if res is not None:
            result.set(res)
            tracker_tick.set(tracker_tick() + 1)
            hist_tick.set(hist_tick() + 1)
            ui.notification_show("New results from GitHub", duration=4)

    @reactive.effect
    @reactive.event(input.auto_upd)
    async def _auto_update():
        """Quiet free score update (ESPN) when the app is opened / refocused. Redraws only if something moved."""
        if cloud.enabled():
            await _cloud_pull()
            return
        r = result()
        if r is None or running["on"]:
            return
        sc = getattr(r, "scores_at", None) or r.ran_at
        if sc is not None and pd.Timestamp.now() - pd.Timestamp(sc) < pd.Timedelta(seconds=100):
            return
        before = engine.scores_signature(r)
        running["on"] = running["auto"] = True
        try:
            res = await asyncio.get_running_loop().run_in_executor(None, lambda: engine.refresh_scores(publish="auto"))
        except Exception:
            res = None
        finally:
            running["on"] = running["auto"] = False
        if res is None:
            return
        if engine.scores_signature(res) != before or res.settled:
            result.set(res)
            tracker_tick.set(tracker_tick() + 1)
            ui.notification_show("Scores updated from ESPN" + (f" - graded {len(res.settled)} bet(s)" if res.settled else ""),
                                 duration=4)
        else:
            r.scores_at = res.scores_at  # nothing moved: just refresh the 'updated' time
            scores_seen.set(res.scores_at)

    scores_seen = reactive.value(None)

    def status_chips():
        scores_seen()
        return status_bar(result())

    @render.ui
    def run_status():
        return status_chips()

    @render.ui
    def run_status2():
        return status_chips()

    def league_games():
        r = result()
        if r is None:
            return []
        lg = input.league()
        return [(i, d) for i, d in enumerate(r.games) if lg == "ALL" or d["comp"] == lg]

    def filtered():
        """The league's games with the chosen label, best bets first (the order the list shows them in)."""
        k = input.kind()
        return order_games([(i, d) for i, d in league_games() if k == "ALL" or game_kind(d) == k])

    @reactive.effect
    def _kind_counts():  # the label buttons show how many of the league's games have each label
        n = kind_counts([d for _, d in league_games()])
        with reactive.isolate():
            sel = input.kind()
        ui.update_radio_buttons("kind", choices=kind_choices(n), selected=sel, inline=True)

    @reactive.effect
    @reactive.event(input.pick_game)
    def _pick():
        selected.set(int(input.pick_game()))

    @reactive.effect
    @reactive.event(input.goto_game)
    def _goto():
        r = result()
        if r is None:
            return
        target = input.goto_game()
        for i, d in enumerate(r.games):
            if engine.game_id(d) == target:
                selected.set(i)
                ui.update_radio_buttons("league", selected="ALL")
                ui.update_radio_buttons("kind", selected="ALL")
                ui.update_navs("nav", selected="games")
                break

    def current_index():
        items = filtered()
        if not items:
            return None
        sel = selected()
        if sel is not None and any(i == sel for i, _ in items):
            return sel
        return items[0][0]

    @render.ui
    def game_list():
        r = result()
        if r is None:
            return ui.div(ui.h4("Ready when you are"),
                          ui.p("Press Run model. In about a minute it pulls DraftKings' lines (via ESPN), sharp "
                               "prices from Kalshi and Polymarket, injuries and lineups from ESPN, and prices every game. "
                               "All free: no API credits."),
                          class_="empty")
        items = filtered()
        if not items:
            return ui.div("No games with this label for this league in the window." if input.kind() != "ALL"
                          else "No upcoming games for this league in the window.", class_="empty")
        with reactive.isolate():  # tapping a card highlights it in the browser; don't redraw the whole list
            cur = current_index()
        n = {}
        for _, d in items:
            n[card_group(d)] = n.get(card_group(d), 0) + 1
        out, last = [], None
        for i, d in items:  # best bets first, under a heading per label (each card shows its kickoff day and time)
            g = card_group(d)
            if g != last:
                out.append(ui.div(f"{GROUP_TITLE[g]} · {n[g]}", class_="daygroup"))
                last = g
            out.append(game_card(i, d, i == cur))
        unit = slate.user_config().get("unit", 10)  # each card's bet line opens its sheet (kept here, list_sheets)
        return ui.div(*out, *list_sheets(items, unit, lambda i, d: f"bmActive({i}); " + click("pick_game", str(i)) + OPEN))

    @render.ui
    def ph_json():  # each NFL player's season for the prop sheets (theme.PAGE_JS reads it when a sheet opens)
        r = result()
        return ph_script(r.games) if r is not None else None

    @render.ui
    def game_detail():
        r = result()
        if r is None:
            return None
        i = current_index()
        if i is None:
            return None
        d = r.games[i]
        unit = slate.user_config().get("unit", 10)
        try:
            return nfl_detail(d, unit) if d["sport"] == "nfl" else soccer_detail(d, unit)
        except Exception as e:  # never let one odd game break the page
            return ui.div(f"Could not draw this game: {e}", class_="empty")

    @render.ui
    def bet_cards():
        r = result()
        if r is None:
            return ui.div(ui.h4("Ready when you are"), ui.p("Press Run model to see the bets worth taking."),
                          class_="empty")
        unit = slate.user_config().get("unit", 10)
        every = all_bets_table(r.games, lambda i, d: f"bmActive({i}); " + click("goto_game", engine.game_id(d)) + OPEN,
                               unit, r.ran_at)
        gidx = {engine.game_id(x): j for j, x in enumerate(r.games)}
        recs = engine.bettable(r)  # a recommendation whose game has kicked off stays on its game card
        earlier = earlier_block(r, unit, lambda i, d: f"bmActive({i}); " + click("goto_game", engine.game_id(d)) + OPEN)
        checks = ui.div(earlier, price_checks_block(r.games), sim_picks_block(r.games))
        if not recs:
            c = slate.user_config()
            return ui.div(ui.div(ui.h4("No new bets on this run" if earlier else "No bets clear the bar right now"),
                                 ui.p(f"Nothing new beats the sharp price by the minimum edge (NFL "
                                      f"{c['min_edge']['nfl']:.0%}, soccer {c['min_edge']['soccer']:.0%}). That's normal. "
                                      + ("Bets found on earlier runs that are still open are listed below. " if earlier
                                         else "") + "The model's best bet on every game is listed below anyway."),
                                 class_="empty"), bets_head(recs, unit), checks, every)
        cards = []
        tracked = engine.tracked_at(r)
        for n_, p in enumerate(recs):
            is_new = engine._key(p) in r.new_ids
            ttxt = "" if is_new else tracked_note(p, tracked.get(engine._key(p)))
            match = f"{p['away']} @ {p['home']}" if p["sport"] == "nfl" else f"{p['home']} v {p['away']}"
            units = p.get("units") or p["stake"] / unit
            gid = f"{p['sport']}|{p['home']}|{p['away']}"
            gd = next((x for x in r.games if engine.game_id(x) == gid), None)
            prop, half = p["market"] == "PROP", HV.is_half(p["market"])
            wtxt = PR.why(p) if prop else (why_text(gd, p, "rec") if gd else "")
            src = "exchanges" if prop else "model"
            sheet, tap, hint = card_tap(p, gd, n_, unit, (f"bmActive({gidx[gid]}); " if gid in gidx else "")
                                        + click("goto_game", gid) + OPEN)
            cards.append(ui.div(
                ui.div(ui.span(f"{COMP_NAMES.get(p['comp'], p['comp'])} - {pd.Timestamp(p['game_date']):%a %d %b}"),
                       " ", ui.span("PLAYER PROP", class_="badge-old") if prop else None,
                       ui.span("HALF", class_="badge-old") if half else None,
                       " ", ui.span("NEW", class_="badge-new") if is_new else ui.span("tracked", class_="badge-old"),
                       class_="gtop"),
                ui.div(match, style="margin-top:6px;font-weight:600"),
                ui.div(ui.tags.b("Prediction: "), pred_text(gd), class_="note") if gd and not prop else None,
                ui.div(engine.describe_bet(p), class_="bet"),
                ui.div(f"{amer(p['odds'])} at {BOOKS.get(p['book'], p['book'])}" + ("" if half else venue_price(p))),
                ui.div(HV.how_to(p), class_="note") if half else None,
                ui.div(ttxt, class_="note") if ttxt else None,
                ui.div(prices_line(gd, p), class_="note") if gd and prices_line(gd, p) else None,
                ui.div(f"{units:g}u  -  ${units * unit:,.2f}", class_="stake"),
                ui.div(ui.tags.b("Why: "), wtxt, class_="why") if wtxt else None,
                ui.div(ui.HTML(f"Edge <b>{O.spct(p['edge'])}</b> - {src} {p['model_prob']:.1%} vs price {1 / p['odds']:.1%}"
                               f"<br>Fair price {amer(1 / p['model_prob'])}; only bet at {amer(p['odds'])} or better"),
                       ui.tags.br() if hint else None, ui.span(hint, class_="tapmore") if hint else None, class_="note"),
                sheet, class_=f"bm-card {p['sport']}", **tap))
        return ui.div(bets_head(recs, unit), ui.div(*cards, class_="bm-cards"), checks, every)

    @render.ui
    def run_notes():
        r = result()
        if r is None:
            return None
        lines = [f"Graded: {s}" for s in r.settled] + list(r.notes)
        return ui.div(*[ui.div(x) for x in lines], class_="note") if lines else None

    # ---- results (model vs books vs actual)
    @render.ui
    def results_view():
        tracker_tick()
        from . import results as R
        return R.view(slate.user_config().get("unit", 10))

    # ---- model history (past seasons replayed + live predictions vs actual results)
    hist_tick = reactive.value(0)

    @reactive.calc
    def hist_frame():
        hist_tick()
        tracker_tick()
        return H.frame()

    @render.ui
    def h_filters():
        d = hist_frame()
        sp = input.h_sport()
        d = d[d["sport"] == sp] if len(d) else d
        seasons = sorted(d["season"].dropna().unique(), reverse=True) if len(d) else []
        out = [ui.input_select("h_season", None, {"ALL": "All seasons", **{s: s for s in seasons}}, width="150px")]
        if sp == "soccer":
            out.insert(0, ui.input_select("h_comp", None, {"ALL": "All leagues", **{c: H.COMPS[c] for c in H.SOCCER}},
                                          width="190px"))
        return ui.div(*out)

    @render.text
    def h_status():
        b = H.built_at()
        return f"History last built {b}. Rebuild after a few weeks to add newly finished games." if b else \
            "History not built yet - press Rebuild history (free, no API credits)."

    @render.ui
    def h_view():
        d = hist_frame()
        sp = input.h_sport()
        if d.empty:
            return ui.div("No history yet. Press Rebuild history - it replays past seasons using free data only.",
                          class_="empty")
        d = d[d["sport"] == sp]
        label = []
        try:
            comp = input.h_comp() if sp == "soccer" else "ALL"
        except Exception:
            comp = "ALL"
        try:
            season = input.h_season()
        except Exception:
            season = "ALL"
        if comp and comp != "ALL":
            d = d[d["comp"] == comp]
            label.append(H.COMPS.get(comp, comp))
        if season and season != "ALL":
            d = d[d["season"] == season]
            label.append(season)
        return H.view(d, sp, " · ".join(label) or "all seasons")

    @reactive.effect
    @reactive.event(input.h_build)
    async def _h_build():
        if cloud.enabled():
            n = await _job(lambda cb: (cloud.trigger("history", cb), len(H.frame()))[1],
                           "Rebuilding the history on GitHub...", "History build")
        else:
            n = await _job(lambda cb: H.build(cb), "Replaying past seasons (no API credits)...", "History build")
        if n is not None:
            hist_tick.set(hist_tick() + 1)
            ui.notification_show(f"History built: {n:,} games", duration=6)

    # ---- tracker: only the bets that cleared the edge (tracker.py, the same view as the phone page)
    @render.ui
    def tracker_view():
        tracker_tick()
        from . import tracker as TR
        r = result()
        c = slate.user_config()
        return TR.view(c.get("unit", 10), r.games if r else None, c.get("min_edge"))

    @render.ui
    def pricelog_view():
        tracker_tick()
        from . import pricelog
        try:
            return pricelog.view()
        except Exception as e:
            return ui.div(f"Price log unavailable: {e}", class_="note")

    @reactive.effect
    @reactive.event(input.grade)
    async def _grade():
        from . import data_soccer as ds, espn, nfl, picks
        if cloud.enabled():  # grading happens in the runs on GitHub: run a score update there
            res = await _job(lambda cb: cloud.trigger("scores", cb), "Grading on GitHub...", "Grading")
            if res is not None:
                result.set(res)
                grade_msg.set(f"  Graded {len(res.settled)} pick(s)." if res.settled else "  Nothing new to grade yet.")
                tracker_tick.set(tracker_tick() + 1)
            return

        def job(cb):
            cb(0.2, "Loading NFL scores...")
            g = nfl.load_games()
            cb(0.5, "Loading soccer scores...")
            df = ds.load_all(verbose=False)
            cb(0.8, "Checking ESPN finals...")
            eg = espn.all_games(["NFL"] + list(slate.user_config()["soccer_comps"]))
            last = engine.load_last()  # the last run's ESPN games: player props and fresh NFL finals grade from them
            return picks.settle(df, g, eg, engine._espn_index(last.games) if last is not None else None)
        # through _job: one at a time, and a data source that fails shows a message instead of ending the session
        msgs = await _job(job, "Loading final scores...", "Grading")
        if msgs is None:
            return
        grade_msg.set(f"  Graded {len(msgs)} pick(s)." if msgs else "  Nothing new to grade yet.")
        tracker_tick.set(tracker_tick() + 1)

    @render.text
    def grade_status():
        return grade_msg()

    # ---- settings
    @render.ui
    def key_status():
        c = slate.user_config()
        if c.get("odds_source", "free") == "odds_api":
            ok = "connected" if c.get("odds_api_key") else "not set"
            odds_txt = f"Odds: The Odds API (key {ok}; uses credits)"
        else:
            odds_txt = ("Odds: free. DraftKings via ESPN, sharp prices from Kalshi and Polymarket US (no key, "
                        "no credits)")
        return ui.div(ui.p(odds_txt), ui.p("ESPN, Kalshi, Polymarket US, FPL: connected (no key needed). FotMob: "
                                           "refusing automated requests since Dec 2026, so soccer lineups and "
                                           "absences outside the Premier League aren't known for now."))

    @reactive.effect
    @reactive.event(input.save)
    async def _save():
        path = slate.ROOT / "config.json"
        c = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else dict(slate.DEFAULTS)
        # the two game edges are updated in place: other minimums in there (props, soccer_props) are kept
        me = {**(c.get("min_edge") if isinstance(c.get("min_edge"), dict) else {}),
              "nfl": float(input.edge_nfl() or 0) / 100, "soccer": float(input.edge_soccer() or 0) / 100}
        c.update({"unit": float(input.unit() or 10), "bankroll": float(input.bankroll() or 1000), "min_edge": me,
                  "soccer_days": int(input.soccer_days() or 3), "soccer_comps": list(input.comps())})
        path.write_text(json.dumps(c, indent=2), encoding="utf-8")
        save_msg.set("  Saved. The next run uses these settings.")
        try:  # settings.json (no keys in it) is what the runs on GitHub read
            sent = await asyncio.get_running_loop().run_in_executor(None, lambda: cloud.save_settings(c))
        except Exception as e:
            sent = f"Couldn't write settings.json: {e}"
        if sent:
            save_msg.set(f"  Saved. The next run uses these settings. {sent}")
        tracker_tick.set(tracker_tick() + 1)

    cloud_tick = reactive.value(0)

    @render.ui
    def cloud_status():
        cloud_tick()
        c = cloud._config()
        url = cloud.page_url()
        if "cloud" not in c:  # `python -m betmodel cloud setup` hasn't been run
            return ui.div(ui.tags.b("Runs on this PC. "), "To run on GitHub as well (with the PC off, on a schedule and "
                          "from the phone page's Run button), set it up once: python -m betmodel cloud setup", class_="note")
        on = bool(c.get("cloud"))
        return ui.div(
            ui.input_switch("cloud_on", "Run on GitHub (works with the PC off)", value=on),
            ui.div("Run model and Update scores start the run on GitHub and copy the results here. " if on else
                   "Run model and Update scores run on this PC, and those results stay on this PC. ",
                   "GitHub also runs by itself (the model every 2 hours, and about every 20 minutes in the 6 hours "
                   "before kickoffs as each run lines up the next; scores every 15 minutes); the phone page starts one "
                   "itself when its prices are old before a game. ",
                   ui.tags.a("Open the phone page", href=url, target="_blank") if url else None, class_="note"))

    @reactive.effect
    @reactive.event(input.cloud_on, ignore_init=True)
    async def _cloud_switch():
        on = bool(input.cloud_on())
        if on == bool(cloud._config().get("cloud")):
            return
        cloud._set_config(cloud=on)
        cloud_tick.set(cloud_tick() + 1)
        ui.notification_show("Runs now happen on GitHub" if on else "Runs now happen on this PC", duration=5)
        if on:
            await _cloud_pull()

    @render.text
    def save_status():
        return save_msg()


app = App(app_ui, server)
