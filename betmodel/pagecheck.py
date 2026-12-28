"""Checks on a built phone page before it's published (cloud._job runs them; tests/test_pagecheck.py tests them).

A page that fails is not published: the last good page stays up, and the run fails so the problem shows on GitHub.
The checks are about the page being whole and safe, not about its numbers:
  * index.html is there, of a sane size, and ends with </html> (a cut-off file doesn't);
  * it parses, and has every section the page's own code switches between;
  * the data the page's scripts read (window.BM, window.OS) is valid JSON;
  * status.json is valid, names the same build as the page, and has a readable build time;
  * no access key, or a piece of one, appears in either file.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

REQUIRED_IDS = ("games", "bets", "results", "history", "tracker", "game_list", "game_detail")
MIN_BYTES, MAX_BYTES = 20_000, 15_000_000
KEY_PATTERNS = (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
                re.compile(r"Bearer\s+[A-Za-z0-9_\-.]{20,}"))
_DATA = re.compile(r"window\.BM = (.*?);\nwindow\.OS = (.*?);</script>", re.S)


class _Ids(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids: dict[str, int] = {}

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            if k == "id" and v:
                self.ids[v] = self.ids.get(v, 0) + 1


def _parse_time(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def check_html(html: str, status: dict | None, secret_bits=()) -> list[str]:
    """Problems with a page (its HTML and its status.json, already read); an empty list means it passed."""
    out = []
    size = len(html.encode("utf-8"))
    if size < MIN_BYTES:
        out.append(f"index.html is only {size:,} bytes (under {MIN_BYTES:,}: probably empty or broken)")
    if size > MAX_BYTES:
        out.append(f"index.html is {size / 1e6:.1f} MB (over {MAX_BYTES / 1e6:.0f} MB: too big for a phone)")
    if not html.lstrip().lower().startswith("<!doctype html"):
        out.append("index.html doesn't start with <!doctype html>")
    if not html.rstrip().lower().endswith("</html>"):
        out.append("index.html doesn't end with </html> (the file is cut off)")
    p = _Ids()
    try:
        p.feed(html)
        p.close()
    except Exception as e:  # html.parser is forgiving; this only happens on badly broken markup
        out.append(f"index.html doesn't parse: {e}")
    missing = [i for i in REQUIRED_IDS if i not in p.ids]
    if missing:
        out.append("index.html is missing the page section(s) " + ", ".join(missing))
    doubled = [i for i in REQUIRED_IDS if p.ids.get(i, 0) > 1]
    if doubled:
        out.append("index.html has more than one element with id " + ", ".join(doubled))
    m = _DATA.search(html)
    build = None
    if not m:
        out.append("index.html has no game data for its scripts (window.BM / window.OS)")
    else:
        for name, raw in (("window.BM", m.group(1)), ("window.OS", m.group(2))):
            try:
                val = json.loads(raw)
            except ValueError as e:
                out.append(f"{name} isn't valid JSON: {e}")
                continue
            if name == "window.OS":
                build = (val or {}).get("build")
    if status is None:
        out.append("status.json is missing or isn't valid JSON")
    else:
        if not status.get("build"):
            out.append("status.json has no build id")
        elif build and status.get("build") != build:
            out.append(f"status.json names build {status.get('build')}, the page {build}")
        if _parse_time(status.get("built")) is None:
            out.append("status.json has no readable build time")
    text = html + "\n" + json.dumps(status or {})
    for pat in KEY_PATTERNS:
        if pat.search(text):
            out.append("the page contains something that looks like an access key")
            break
    for b in secret_bits:
        if b and len(b) >= 6 and b in text:
            out.append("the page contains part of a saved access key")
            break
    return out


def check_site(folder: Path, secret_bits=()) -> list[str]:
    """Problems with the built page in `folder` (index.html and status.json); an empty list means it passed."""
    index = Path(folder) / "index.html"
    if not index.exists():
        return [f"{index.name} wasn't built"]
    try:
        html = index.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return [f"{index.name} can't be read: {e}"]
    try:
        status = json.loads((Path(folder) / "status.json").read_text(encoding="utf-8"))
        status = status if isinstance(status, dict) else None
    except (OSError, ValueError):
        status = None
    return check_html(html, status, secret_bits)
