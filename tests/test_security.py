"""Security checks: saved files can't run code when loaded, the page's live script escapes text, the newest saved
data is picked by upload time, code uploads are checked for key shapes, and the workflows hold only the access each
job uses. No network: GitHub calls are replaced by fakes."""
from __future__ import annotations

import pickle
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from betmodel import cloud, engine, safepickle, snapshot

ROOT = Path(__file__).resolve().parent.parent
FIRED = []


def _boom(*a):
    FIRED.append(a)


class _Evil:
    def __reduce__(self):
        return (_boom, ("ran",))


def _run_result():
    df = pd.DataFrame({"home": pd.array(["Arsenal", "Chelsea"], dtype="string"), "p": [0.51, 0.27],
                       "when": pd.to_datetime(["2026-12-28 15:00", "2026-12-29 20:00"])})
    return engine.RunResult(ran_at=pd.Timestamp("2026-12-28 15:08"), nfl_rows=df.copy(), nfl_week=(2026, 17),
                            soccer_rows=df.set_index("home"), recommended=[{"edge": 0.03, "line": None}],
                            new_ids={("soccer", "2026-12-28", "Arsenal", "Chelsea", "1X2", "H")},
                            settled=[], games=[{"xg": [1.4, 1.1], "s": slice(0, 2)}], notes=["n"],
                            scores_at=pd.Timestamp("2026-12-28 15:14"))


def test_saved_run_round_trips(tmp_path):
    p = tmp_path / "last_run.pkl"
    safepickle.dump(_run_result(), p)
    back = safepickle.load(p)
    assert isinstance(back, engine.RunResult)
    pd.testing.assert_frame_equal(back.nfl_rows, _run_result().nfl_rows)
    pd.testing.assert_frame_equal(back.soccer_rows, _run_result().soccer_rows)
    assert back.new_ids == _run_result().new_ids and back.scores_at == pd.Timestamp("2026-12-28 15:14")
    assert not (tmp_path / "last_run.pkl.tmp").exists()


def test_tampered_file_is_refused_not_run(tmp_path, monkeypatch):
    FIRED.clear()
    with pytest.raises(safepickle.Blocked):
        safepickle.loads(pickle.dumps(_Evil()))
    assert FIRED == []
    p = tmp_path / "last_run.pkl"
    p.write_bytes(pickle.dumps({"x": _Evil()}))
    monkeypatch.setattr(engine, "LAST_RUN", p)
    assert engine.load_last() is None and FIRED == []
    for evil in (pickle.dumps(print), b"cos\nsystem\n(S'echo x'\ntR."):
        with pytest.raises(safepickle.Blocked):
            safepickle.loads(evil)


def test_live_script_escapes_text():
    js = snapshot.LIVE_JS
    assert "function esc(" in js
    for raw in ("+ g.match +", "+ g.bet.txt +", "+ g.predtxt +", "g.away + ' '", "g.home + ' '"):
        assert raw not in js, raw


def test_newest_saved_data_goes_by_upload_time():
    rel = {"assets": [{"name": "state-20991231T000000Z.tar.gz", "created_at": "2026-12-01T10:00:00Z"},
                      {"name": "state-20261228T200322Z.tar.gz", "created_at": "2026-12-28T20:04:01Z"},
                      {"name": "state-20261228T180000Z.tar.gz", "created_at": "2026-12-28T18:01:00Z"},
                      {"name": "files-20261201T000000Z.tar.gz", "created_at": "2026-12-29T00:00:00Z"}]}
    assert [a["name"] for a in cloud._assets(rel, "state")] == [
        "state-20261228T200322Z.tar.gz", "state-20261228T180000Z.tar.gz", "state-20991231T000000Z.tar.gz"]


def test_key_shapes_are_caught_and_the_code_is_clean():
    fakes = {"a GitHub key": "gh" + "p_" + "A1b2" * 9, "a payment key": "sk" + "_live_" + "Z9" * 12,
             "a webhook secret": "wh" + "sec_" + "q" * 32, "a private key": "-----BEGIN RSA " + "PRIVATE KEY-----"}
    for what, fake in fakes.items():
        with pytest.raises(RuntimeError, match=what):
            cloud._scan_shapes({"x.py": f"token = '{fake}'".encode()})
    cloud._scan_shapes({k: v for k, v in _code_files().items()})  # the real code has none


def _code_files() -> dict[str, bytes]:
    out = {}
    for pat in cloud.CODE:
        for p in sorted(ROOT.glob(pat)):
            if p.is_file() and p.name != "config.json":
                out[p.relative_to(ROOT).as_posix()] = p.read_bytes()
    return out


def test_keepalive_uses_the_api_not_git(monkeypatch):
    calls = []
    age = {"days": 50}

    def fake_gh(method, path, tk, data=None, **kw):
        calls.append((method, path, data))
        if method == "GET" and "/commits/" in path:
            when = datetime.now(timezone.utc) - timedelta(days=age["days"])
            return {"sha": "c0ffee", "commit": {"committer": {"date": when.strftime("%Y-%m-%dT%H:%M:%SZ")},
                                                "tree": {"sha": "7ree"}}}
        if method == "POST":
            return {"sha": "new1"}
        return {}

    monkeypatch.setattr(cloud, "_gh", fake_gh)
    for k, v in {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "someone/repo", "GH_TOKEN": "x",
                 "GITHUB_REF_NAME": "main"}.items():
        monkeypatch.setenv(k, v)
    cloud._keepalive()
    assert ("POST", "/repos/someone/repo/git/commits",
            {"message": calls[1][2]["message"], "tree": "7ree", "parents": ["c0ffee"]}) == calls[1]
    assert calls[2] == ("PATCH", "/repos/someone/repo/git/refs/heads/main", {"sha": "new1"})
    calls.clear()
    age["days"] = 10
    cloud._keepalive()
    assert [c[0] for c in calls] == ["GET"]


def _wf(name):
    return (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["oddsea.yml", "oddsea-tests.yml", "oddsea-next.yml"])
def test_actions_are_pinned_and_checkout_keeps_no_key(name):
    t = _wf(name)
    for u in re.findall(r"uses: (\S+)", t):
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u), u
    if "actions/checkout@" in t:
        assert "persist-credentials: false" in t


def test_model_workflow_gives_each_job_only_what_it_uses():
    t = _wf("oddsea.yml")
    assert re.search(r"^permissions: \{\}", t, re.M)
    update = t.split("\n  update:", 1)[1].split("\n  deploy:", 1)[0]
    deploy = t.split("\n  deploy:", 1)[1]
    assert "contents: write" in update and "actions: write" in update
    assert "pages:" not in update.split("steps:")[0] and "id-token" not in update
    assert "pages: write" in deploy and "id-token: write" in deploy and "contents:" not in deploy
