"""The phone page's parts loaded when first opened (snapshot.build_page / save) and the checks on them (pagecheck),
plus the game cards' chances, data quality and logos, and the Results tab's performance card. No network."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from betmodel import app as A, pagecheck as PC, perf, snapshot

BUILD = "20261228T211731Z-1"
D1 = f"g/{BUILD}/d1.js"
PH = f"g/{BUILD}/ph.js"


def _page(srcs=(), ph=None, build=BUILD):
    filler = "<p>" + "x" * 30_000 + "</p>"
    sections = "".join(f'<div id="{i}"></div>' for i in PC.REQUIRED_IDS)
    lazy = "".join(f'<div id="{el}" class="dsnap" data-src="{src}"></div>' for el, src in srcs)
    os_cfg = json.dumps({"repo": "o/r", "build": build, "ph": ph})
    return ("<!doctype html>\n<html lang=\"en\"><head><title>OddSea</title></head><body>"
            f"{sections}{lazy}{filler}<script>window.BM = [];\nwindow.OS = {os_cfg};</script></body></html>")


def _site(folder, parts: dict, srcs=(("d1", D1),), ph=None):
    for rel, text in parts.items():
        p = folder / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (folder / "index.html").write_text(_page(srcs, ph), encoding="utf-8")
    (folder / "status.json").write_text(json.dumps({"build": BUILD, "built": "2026-12-28T21:17:31Z"}), encoding="utf-8")
    return folder


# ------------------------------------------------------------------ parts of the page and their checks
def test_parts_in_the_written_form_pass(tmp_path):
    parts = {D1: snapshot._frag("d1", "<div>Tottenham v Brighton</div>"), PH: snapshot._ph_part({"Jahmyr Gibbs": [1, 2]})}
    assert PC.check_site(_site(tmp_path, parts, ph=PH)) == []


def test_a_part_round_trips_any_html(tmp_path):
    html = '<div title="a &quot;b&quot;">x</div><script>var y = "</script>";</script> \u2028 é'
    text = snapshot._frag("d1", html)
    m = PC._FRAG.fullmatch(text)
    assert m and json.loads(m.group(1)) == "d1" and json.loads(m.group(2)) == html


def test_a_missing_part_fails(tmp_path):
    assert any("missing" in p for p in PC.check_site(_site(tmp_path, {})))


def test_a_part_for_another_element_fails(tmp_path):
    probs = PC.check_site(_site(tmp_path, {D1: snapshot._frag("d2", "<div>x</div>")}))
    assert any("fills 'd2'" in p for p in probs)


def test_an_empty_part_fails(tmp_path):
    assert any("empty" in p for p in PC.check_site(_site(tmp_path, {D1: snapshot._frag("d1", "   ")})))


def test_a_part_that_is_not_a_part_fails(tmp_path):
    assert any("form" in p for p in PC.check_site(_site(tmp_path, {D1: "alert(1);\n"})))


@pytest.mark.parametrize("src", ["g/20200101T000000Z-9/d1.js", "../index.js", "/g/x/d1.js", f"g/{BUILD}/d1.html",
                                 f"g/{BUILD}/sub/d1.js"])
def test_a_part_outside_this_build_fails(tmp_path, src):
    probs = PC.check_site(_site(tmp_path, {}, srcs=(("d1", src),)))
    assert any("isn't one of this build's parts" in p for p in probs)


def test_a_key_in_a_part_fails(tmp_path):
    leak = "github" + "_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz"
    assert any("access key" in p for p in PC.check_site(_site(tmp_path, {D1: snapshot._frag("d1", f"<p>{leak}</p>")})))
    probs = PC.check_site(_site(tmp_path, {D1: snapshot._frag("d1", "<p>k3yP13ce</p>")}), secret_bits=["k3yP13ce"])
    assert any("saved access key" in p for p in probs)


def test_the_players_seasons_must_be_json(tmp_path):
    bad = snapshot._ph_part({"a": 1}).replace('{\\"a\\":1}', "{not json")
    probs = PC.check_site(_site(tmp_path, {D1: snapshot._frag("d1", "<p>x</p>"), PH: bad}, ph=PH))
    assert any("players' seasons" in p for p in probs)


def test_save_writes_the_parts_and_clears_old_builds(tmp_path, monkeypatch):
    out = tmp_path / "snapshot" / "index.html"
    monkeypatch.setattr(snapshot, "OUT", out)
    monkeypatch.setattr(snapshot, "_build_id", lambda: BUILD)
    monkeypatch.setattr(snapshot, "status_data", lambda res, build: {"build": build})
    seen = {}

    def fake_build(res, build, lazy=True):
        seen["lazy"] = lazy
        return "<!doctype html>\n<html></html>", ({f"g/{build}/d1.js": snapshot._frag("d1", "<p>x</p>")} if lazy else {})
    monkeypatch.setattr(snapshot, "build_page", fake_build)
    g = out.parent / "g"
    for b in ("20261228T100000Z-1", "20261228T110000Z-2", "20261228T120000Z-3", "20261228T130000Z-4", "notes"):
        (g / b).mkdir(parents=True)
    snapshot.save(object())
    assert seen["lazy"] is True and (out.parent / D1).read_text(encoding="utf-8").startswith("bmPanel(")
    assert out.exists() and json.loads((out.parent / "status.json").read_text(encoding="utf-8"))["build"] == BUILD
    left = sorted(p.name for p in g.iterdir())
    # this build, the newest earlier ones (a page still open uses its own), and anything not named like a build
    assert left == ["20261228T120000Z-3", "20261228T130000Z-4", BUILD, "notes"]
    assert not list(out.parent.rglob("*.tmp"))
    snapshot.save(object(), lazy=False)
    assert seen["lazy"] is False


# ------------------------------------------------------------------ game cards
def test_logo_src_asks_espn_for_the_size_shown():
    u = "https://a.espncdn.com/i/teamlogos/soccer/500/367.png"
    assert A.logo_src(u, 80) == "https://a.espncdn.com/combiner/i?img=/i/teamlogos/soccer/500/367.png&h=80&w=80"
    for other in ("https://example.com/x.png", u + "?x=1", "", None):
        assert A.logo_src(other) == other


def test_outcome_chances_follow_the_simulation_and_add_up():
    soc = A.outcome_chances({"sport": "soccer"}, {"sim": {"n": 1000, "home_wins": 510, "ties": 260, "away_wins": 230}})
    assert soc == pytest.approx([0.51, 0.26, 0.23]) and sum(soc) == pytest.approx(1)
    nfl = A.outcome_chances({"sport": "nfl"}, {"sim": {"n": 1000, "home_wins": 740, "ties": 0, "away_wins": 260}})
    assert nfl == pytest.approx([0.26, 0.74])   # away first, as the card shows them
    saved = A.outcome_chances({"sport": "nfl"}, {"sim": None, "prob": 0.7, "result": "A"})
    assert saved == pytest.approx([0.7, 0.3])
    assert A.outcome_chances({"sport": "nfl"}, {"sim": None, "prob": None, "result": "H"}) is None
    assert A.outcome_chances({"sport": "nfl"}, {}) is None


def test_data_quality_levels():
    nfl = {"sport": "nfl", "home": "DET", "away": "NYG", "books": {"draftkings": {}, "kalshi_buy": {}},
           "win_market": 0.74, "injuries": {"DET": []}, "weather": {"roof": "dome"}}
    q = A.data_quality(nfl)
    assert q["level"] == "full" and len(q["venues"]) == 2 and not q["lack"]
    assert A.data_quality({**nfl, "injuries": {}})["level"] == "part"
    assert A.data_quality({**nfl, "win_market": None})["level"] == "none"
    assert A.data_quality({**nfl, "win_market": float("nan")})["level"] == "none"
    assert "confirmed kickoff time" in A.data_quality({**nfl, "kickoff_est": True})["lack"]
    soc = {"sport": "soccer", "comp": "SERIEA", "home": "Roma", "away": "Lazio", "books1x2": {"draftkings": {}},
           "sharp_1x2": [0.4, 0.3, 0.3], "absences": {}}
    assert A.data_quality(soc)["lack"] == ["absences and lineups"]
    assert A.data_quality({**soc, "comp": "EPL"})["level"] == "full"   # FPL covers the Premier League
    assert A.data_quality({**soc, "absences": {"Roma": ["x"]}})["level"] == "full"
    assert A.data_quality({**soc, "sharp_1x2": [0.4, None, 0.3]})["level"] == "none"


# ------------------------------------------------------------------ performance card
def _finished(n=40, seed=3):
    rng = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        ph = float(rng.uniform(0.2, 0.8))
        hs, as_ = (2, 1) if rng.random() < ph else (0, 1)
        rows.append({"sport": "nfl", "game_date": f"2026-12-{1 + i % 27:02d}", "home_score": hs * 10 + 3,
                     "away_score": as_ * 10 + 3 if as_ != hs else 0, "b_home": ph, "m_home": ph, "p_home": ph,
                     "b_draw": np.nan, "b_away": np.nan, "m_draw": np.nan, "m_away": np.nan, "p_draw": np.nan,
                     "p_away": np.nan})
        p3 = [0.5, 0.25, 0.25]
        rows.append({"sport": "soccer", "game_date": f"2026-12-{1 + i % 27:02d}", "home_score": 1, "away_score": i % 2,
                     **{f"{k}_{o}": v for k in ("b", "m", "p") for o, v in zip(("home", "draw", "away"), p3)}})
    return pd.DataFrame(rows)


def test_perf_scores_the_same_games_for_every_forecast(monkeypatch):
    monkeypatch.setattr(perf, "_finished", lambda: _finished())
    dd = perf.data(boots=200)
    for sport in ("nfl", "soccer"):
        s = dd["sports"][sport]
        assert s["n"] == 40
        b = {k: v["brier"] for k, v in s["scores"].items()}
        assert b["blend"] == pytest.approx(b["market"]) == pytest.approx(b["model"])   # identical chances here
        assert s["lo"] <= 0 <= s["hi"] and perf.verdict(s) == "no clear difference"
    # soccer: home won half the games (1-0) and drew the rest at 50/25/25 -> Brier (0.25+.0625+.0625 + .25+.5625+.0625)/2
    assert dd["sports"]["soccer"]["scores"]["blend"]["brier"] == pytest.approx(0.625)
    assert sum(b["n"] for b in dd["cal"]["bins"]) == dd["cal"]["n"] == 40 + 40 * 3
    assert all(0 <= b["observed"] <= 1 and b["lo"] <= b["forecast"] <= b["hi"] for b in dd["cal"]["bins"])


def test_perf_card_is_absent_before_any_finished_game(monkeypatch):
    monkeypatch.setattr(perf, "_finished", lambda: _finished(0))
    assert perf.data() is None and perf.view() is None


def test_perf_numbers_read_cleanly():
    assert perf._f3(-0.0001) == "0.000" and perf._f3(0.0004) == "0.000" and perf._f3(0.0123) == "+0.012"
    assert perf.verdict({"lo": -0.01, "hi": -0.001}) == "the blend scored better"
    assert perf.verdict({"lo": 0.001, "hi": 0.01}) == "the market scored better"
