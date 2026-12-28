"""The GitHub workflows: inputs never reach a shell directly, runs are one at a time per branch, the tests can't
publish, and the next-run wait accepts only 1-30 minutes."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

WF = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def _text(name):
    return (WF / name).read_text(encoding="utf-8")


def _run_blocks(text):
    """The shell scripts of a workflow's `run:` steps."""
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        m = re.match(r"^(\s*)(?:- )?run:\s*(.*)$", lines[i])
        if not m:
            i += 1
            continue
        indent, rest = len(m.group(1)), m.group(2)
        if rest.strip() in ("|", ">", "|-", ">-"):
            body, i = [], i + 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > indent):
                body.append(lines[i])
                i += 1
            out.append("\n".join(body))
        else:
            out.append(rest)
            i += 1
    return out


@pytest.mark.parametrize("name", sorted(p.name for p in WF.glob("oddsea*.yml")))
def test_no_expressions_inside_shell_scripts(name):
    """Inputs and event data reach a script only through env: (a value in ${{ }} inside a script is pasted into
    the shell as code)."""
    blocks = _run_blocks(_text(name))
    assert blocks, name
    for b in blocks:
        assert "${{" not in b, f"{name}: {b.strip()[:80]}"


@pytest.mark.parametrize("name", ["oddsea.yml", "oddsea-next.yml"])
def test_concurrency_is_per_branch(name):
    t = _text(name)
    assert "github.ref_name == 'main'" in t
    assert re.search(r"group: \$\{\{ github\.ref_name == 'main' && '[a-z-]+' \|\| format\('[a-z-]+-\{0\}', "
                     r"github\.ref_name\) \}\}", t)


def test_tests_workflow_can_only_read():
    t = _text("oddsea-tests.yml")
    assert re.search(r"^permissions:\n  contents: read\n(?!  \w)", t, re.M)
    for word in ("pages:", "deploy-pages", "upload-pages-artifact", "cloud job", "cloud run", "id-token"):
        assert word not in t


def test_model_runs_pass_the_default_branch():
    t = _text("oddsea.yml")
    assert "DEFAULT_BRANCH: ${{ github.event.repository.default_branch }}" in t
    assert 'python -m betmodel.cloud job "$KIND"' in t


def _wait_script():
    t = _text("oddsea-next.yml")
    m = re.search(r"- name: Wait\n(.*?)\n      - name:", t, re.S)
    assert m
    return [b for b in _run_blocks(m.group(1))][0]


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="needs bash (runs on GitHub)")
@pytest.mark.parametrize("given, minutes", [("18", 18), ("1", 1), ("30", 30), ("08", 8), ("0", 18), ("31", 18),
                                            ("", 18), ("5; rm -rf /", 18), ("$(id)", 18), ("-3", 18), ("1e3", 18)])
def test_wait_accepts_only_1_to_30_minutes(given, minutes):
    script = _wait_script().replace("sleep $(( WAIT * 60 ))", 'echo "WAIT=$WAIT"')
    r = subprocess.run(["bash", "-c", script], env={"WAIT": given, "PATH": "/usr/bin:/bin"},
                       capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().splitlines()[-1] == f"WAIT={minutes}"
