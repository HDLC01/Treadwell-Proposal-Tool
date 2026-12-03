"""Project Analytics' Claude runner (#880): the container's CLI through main._autofill_via_cli, the one
place a claude argv is built, handed to backend/pva_claude.py at startup.

These run the REAL runner with subprocess.run faked (as tests/test_bd_call_summary_runner.py does)
and look at the argv, the stdin, the environment and the log. The feature itself, with this runner
faked one level up, is tests/test_pva_claude.py. PUBLIC REPO: every name is made up.
"""
from __future__ import annotations

import json
import logging
import subprocess

import pytest

import main
import pva_claude

PAYLOAD = json.dumps({"jobs": {"1": {"job": {"name": "Example Depot"}, "estimates": {}}}})
REPLY = {"1": {"pick": "a", "reason": "Same building name and the newest bid"}}


class _Proc:
    returncode = 0
    stderr = ""
    stdout = json.dumps(REPLY)


@pytest.fixture
def argv(monkeypatch):
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        seen["kwargs"] = kwargs
        return _Proc()

    monkeypatch.setattr(subprocess, "run", fake_run)
    return seen


def test_the_runner_keeps_every_isolation_flag_and_sends_the_payload_on_stdin(argv, monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "REAL-VALUE")
    monkeypatch.setenv("RAKEN_CLIENT_SECRET", "REAL-VALUE")
    assert main._pva_claude_via_cli(PAYLOAD, pva_claude.TIE_PROMPT) == REPLY
    cmd, kw = argv["cmd"], argv["kwargs"]
    assert cmd[cmd.index("--tools") + 1] == "" and cmd[cmd.index("--tools") + 2].startswith("--")
    assert "--strict-mcp-config" in cmd and "--mcp-config" not in cmd and "--bare" not in cmd
    assert kw["input"] == PAYLOAD, "the names go on stdin"
    assert all("Example Depot" not in part for part in cmd), "never into argv"
    assert cmd[cmd.index("--append-system-prompt") + 1] == pva_claude.TIE_PROMPT
    assert "SUPABASE_SERVICE_ROLE_KEY" not in kw["env"] and "RAKEN_CLIENT_SECRET" not in kw["env"]
    assert kw["timeout"] >= 60


def test_the_runner_never_logs_the_reply(argv, caplog):
    caplog.set_level(logging.DEBUG)
    main._pva_claude_via_cli(PAYLOAD, pva_claude.NOTE_PROMPT)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "Same building" not in text and "Example Depot" not in text


def test_the_startup_hook_hands_pva_claude_this_runner(monkeypatch):
    monkeypatch.setattr(pva_claude, "_RUNNER", None)
    main._start_pva_claude()
    assert pva_claude._RUNNER is None, "never the real runner under pytest"
    monkeypatch.setattr(pva_claude, "_under_pytest", lambda: False)
    monkeypatch.setenv("PVA_CLAUDE_ENABLED", "off")
    main._start_pva_claude()
    assert pva_claude._RUNNER is None, "switched off"
    monkeypatch.delenv("PVA_CLAUDE_ENABLED")
    main._start_pva_claude()
    assert pva_claude._RUNNER is main._pva_claude_via_cli
