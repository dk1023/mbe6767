"""The checks a built page must pass before it's published (pagecheck.py)."""
from __future__ import annotations

import json

import pytest

from betmodel import pagecheck as PC

BUILD = "20261227T222603Z-1"


def _page(build=BUILD, ids=PC.REQUIRED_IDS, extra="", bm='[{"g": 1}]', end="</html>"):
    filler = "<p>" + "x" * 30_000 + "</p>"
    sections = "".join(f'<div id="{i}"></div>' for i in ids)
    os_cfg = json.dumps({"repo": "o/r", "build": build})
    return ("<!doctype html>\n<html lang=\"en\"><head><title>OddSea</title></head><body>"
            f"{sections}{filler}{extra}<script>window.BM = {bm};\nwindow.OS = {os_cfg};</script></body>{end}")


def _status(build=BUILD, built="2026-12-27T22:26:03Z"):
    return {"build": build, "built": built, "games": []}


def test_a_good_page_passes():
    assert PC.check_html(_page(), _status()) == []


def test_a_cut_off_page_fails():
    html = _page()
    probs = PC.check_html(html[: len(html) // 2], _status())
    assert any("cut off" in p for p in probs)


def test_a_tiny_page_fails():
    assert any("only" in p for p in PC.check_html("<!doctype html><html></html>", _status()))


@pytest.mark.parametrize("missing", ["games", "results", "game_detail"])
def test_missing_sections_fail(missing):
    ids = [i for i in PC.REQUIRED_IDS if i != missing]
    assert any(missing in p for p in PC.check_html(_page(ids=ids), _status()))


def test_doubled_sections_fail():
    assert any("more than one" in p for p in PC.check_html(_page(ids=PC.REQUIRED_IDS + ("games",)), _status()))


def test_broken_script_data_fails():
    assert any("window.BM" in p for p in PC.check_html(_page(bm="[{'g': 1}]"), _status()))


def test_status_must_match_the_page():
    assert any("names build" in p for p in PC.check_html(_page(), _status(build="other")))
    assert any("build time" in p for p in PC.check_html(_page(), _status(built="yesterday")))
    assert any("status.json" in p for p in PC.check_html(_page(), None))


# fake keys, built from pieces so this file itself never looks like it holds one (code uploads are scanned for that)
@pytest.mark.parametrize("leak", ["github" + "_pat_11ABCDEFG0123456789_abcdefghijklmnopqrstuvwxyz",
                                  "gh" + "s_0123456789abcdefghijklmnopqrstuvwxyzAB",
                                  "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123"])
def test_anything_like_a_key_fails(leak):
    assert any("access key" in p for p in PC.check_html(_page(extra=f"<!-- {leak} -->"), _status()))


def test_a_saved_key_piece_fails():
    assert any("saved access key" in p for p in
               PC.check_html(_page(extra="<p>k3yP13ce</p>"), _status(), secret_bits=["k3yP13ce"]))


def test_check_site_reads_the_folder(tmp_path):
    (tmp_path / "index.html").write_text(_page(), encoding="utf-8")
    (tmp_path / "status.json").write_text(json.dumps(_status()), encoding="utf-8")
    assert PC.check_site(tmp_path) == []
    (tmp_path / "status.json").write_text("{not json", encoding="utf-8")
    assert PC.check_site(tmp_path)
    assert PC.check_site(tmp_path / "nothing-here") == ["index.html wasn't built"]
