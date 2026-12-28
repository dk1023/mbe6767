"""Checks on a built phone page before it's published (cloud._job runs them; tests/test_pagecheck.py tests them).

A page that fails is not published: the last good page stays up, and the run fails so the problem shows on GitHub.
The checks are about the page being whole and safe, not about its numbers:
  * index.html is there, of a sane size, and ends with </html> (a cut-off file doesn't);
  * it parses, and has every section the page's own code switches between;
  * the data the page's scripts read (window.BM, window.OS) is valid JSON;
  * status.json is valid, names the same build as the page, and has a readable build time;
  * every part of the page loaded when first opened (g/<build>/*.js: game pages, the bigger tabs, the players'
    seasons) is there, belongs to this build, has the expected form, parses, isn't empty, and fills the element
    that names it;
  * no access key, or a piece of one, appears in any of these files.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

REQUIRED_IDS = ("games", "bets", "results", "history", "tracker", "game_list", "game_detail")
MIN_BYTES, MAX_BYTES = 20_000, 15_000_000
KEY_PATTERNS = (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"), re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
                re.compile(r"Bearer\s+[A-Za-z0-9_\-.]{20,}"))
_DATA = re.compile(r"window\.BM = (.*?);\nwindow\.OS = (.*?);</script>", re.S)
# the two forms a part of the page takes (snapshot._frag, and the players' seasons in snapshot.build_page)
_FRAG = re.compile(r'bmPanel\(("[^"\\]*"), (".*")\);\s*', re.S)
_PH = re.compile(r"\(function \(\) \{ var s = document\.createElement\('script'\); s\.type = 'application/json'; "
                 r"s\.id = 'bmph'; s\.textContent = (\".*\"); document\.body\.appendChild\(s\); \}\)\(\);\s*", re.S)


class _Ids(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids: dict[str, int] = {}
        self.srcs: dict[str, str] = {}   # data-src -> the id of the element it fills

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        for k, v in attrs:
            if k == "id" and v:
                self.ids[v] = self.ids.get(v, 0) + 1
        if a.get("data-src"):
            self.srcs[a["data-src"]] = a.get("id") or ""


def _keys_in(text: str, secret_bits=()) -> str | None:
    if any(p.search(text) for p in KEY_PATTERNS):
        return "something that looks like an access key"
    if any(b and len(b) >= 6 and b in text for b in secret_bits):
        return "part of a saved access key"
    return None


def check_parts(folder: Path, html: str, secret_bits=()) -> list[str]:
    """Problems with the parts of the page in `folder` that index.html (already read) loads when first opened."""
    out = []
    p = _Ids()
    try:
        p.feed(html)
        p.close()
    except Exception:
        return out  # check_html reports a page that doesn't parse
    m = _DATA.search(html)
    try:
        cfg = json.loads(m.group(2)) if m else {}
    except ValueError:
        cfg = {}
    cfg = cfg if isinstance(cfg, dict) else {}
    build = cfg.get("build")
    want = dict(p.srcs)
    if cfg.get("ph"):
        want[cfg["ph"]] = None
    for rel, el in sorted(want.items()):
        parts = PurePosixPath(rel).parts
        if (PurePosixPath(rel).is_absolute() or ".." in parts or len(parts) != 3 or parts[0] != "g"
                or (build and parts[1] != build) or not rel.endswith(".js")):
            out.append(f"the page loads {rel}, which isn't one of this build's parts (g/{build}/…)")
            continue
        try:
            text = (Path(folder) / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            out.append(f"the page part {rel} is missing")
            continue
        if el is None:  # the players' seasons: a script that adds them to the page as JSON
            mm = _PH.fullmatch(text)
            try:
                ok = bool(mm) and isinstance(json.loads(json.loads(mm.group(1))), dict)
            except (ValueError, TypeError):
                ok = False
            if not ok:
                out.append(f"the page part {rel} isn't the players' seasons it should be")
        else:
            mm = _FRAG.fullmatch(text)
            try:
                target, body = (json.loads(mm.group(1)), json.loads(mm.group(2))) if mm else (None, None)
            except ValueError:
                target, body = None, None
            if body is None:
                out.append(f"the page part {rel} doesn't have the form bmPanel(id, html)")
            elif target != el:
                out.append(f"the page part {rel} fills '{target}', but the element that loads it is '{el}'")
            elif not str(body).strip():
                out.append(f"the page part {rel} is empty")
        found = _keys_in(text, secret_bits)
        if found:
            out.append(f"the page part {rel} contains {found}")
    return out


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
    """Problems with the built page in `folder` (index.html, status.json and the parts index.html loads when they're
    first opened); an empty list means it passed."""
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
    return check_html(html, status, secret_bits) + check_parts(folder, html, secret_bits)
