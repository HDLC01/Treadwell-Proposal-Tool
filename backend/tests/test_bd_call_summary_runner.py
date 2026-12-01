"""The call summary's runner (#848): the container's Claude CLI through main._autofill_via_cli, the one
place a claude argv is built, with the model from BD_CALL_SUMMARY_MODEL instead of AUTOFILL_MODEL.

These run the REAL runner with subprocess.run faked (the way tests/test_autofill_tool_isolation.py does)
and look at the argv, the stdin and the log. No database: the worker side is
tests/test_bd_call_summary.py, with this runner faked one level up.
"""
from __future__ import annotations

import json
import logging
import subprocess

import pytest

import main
from bd import call_summary, call_summary_worker

TRANSCRIPT = "Avery: Hi Marisa.\nMarisa: Send me the sealer spec sheet and call me after the 15th."
REPLY = {"summary": "Marisa wants the sealer spec sheet.", "outcome": "answered", "next_step": None}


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


def _model(cmd):
    return cmd[cmd.index("--model") + 1]


def test_the_summary_runner_passes_the_model_it_is_given_not_autofills(argv, monkeypatch):
    monkeypatch.setenv("AUTOFILL_MODEL", "opus")
    assert main._bd_call_summary_via_cli(TRANSCRIPT, call_summary.SYSTEM_PROMPT, "haiku") == REPLY
    assert _model(argv["cmd"]) == "haiku"


def test_autofill_still_reads_autofill_model(argv, monkeypatch):
    monkeypatch.setenv("AUTOFILL_MODEL", "opus")
    main._autofill_via_cli("lead notes")
    assert _model(argv["cmd"]) == "opus"
    monkeypatch.delenv("AUTOFILL_MODEL")
    main._autofill_via_cli("lead notes")
    assert _model(argv["cmd"]) == "sonnet"


def test_the_summary_runner_keeps_every_isolation_flag(argv, monkeypatch):
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "REAL-VALUE")
    main._bd_call_summary_via_cli(TRANSCRIPT, call_summary.SYSTEM_PROMPT, "sonnet")
    cmd, kw = argv["cmd"], argv["kwargs"]
    assert cmd[cmd.index("--tools") + 1] == "" and cmd[cmd.index("--tools") + 2].startswith("--")
    assert "--strict-mcp-config" in cmd and "--mcp-config" not in cmd and "--bare" not in cmd
    assert kw["input"] == TRANSCRIPT, "the transcript goes on stdin"
    assert all(TRANSCRIPT not in part for part in cmd), "never into argv"
    assert cmd[cmd.index("--append-system-prompt") + 1] == call_summary.SYSTEM_PROMPT
    assert "SUPABASE_SERVICE_ROLE_KEY" not in kw["env"]
    assert kw["timeout"] >= 60


def test_the_summary_runner_never_logs_the_reply(argv, caplog):
    caplog.set_level(logging.DEBUG)
    main._bd_call_summary_via_cli(TRANSCRIPT, call_summary.SYSTEM_PROMPT, "sonnet")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "sealer" not in text and "Marisa" not in text


def test_autofill_still_logs_its_reply(argv, caplog):
    """Unchanged for Autofill: its log line is how a bad autofill is debugged on prod."""
    caplog.set_level(logging.INFO)
    main._autofill_via_cli("lead notes")
    assert any("sealer" in r.getMessage() for r in caplog.records)


def test_the_startup_hook_hands_the_worker_this_runner(monkeypatch):
    monkeypatch.setattr(call_summary_worker, "_RUNNER", None)
    main._start_bd_call_summary()
    assert call_summary_worker.runner() is main._bd_call_summary_via_cli
    assert call_summary_worker.current() is None, "never a thread under pytest"
