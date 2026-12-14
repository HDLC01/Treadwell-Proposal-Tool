"""Find email's Claude runner, as BD holds it (#997, spec #947).

THE RUNNER is handed in by main.py at startup (main._start_bd_find_email calls
set_runner(main._bd_find_email_via_cli)), the way the call summary's is: BD never imports main.py. It is
the web-only runner (backend/claude_web_runner.py): web search and web page reading and nothing else,
social sites denied, no MCP servers, a scrubbed environment, the input on stdin and the reply kept out
of the log. Never the no-tools runner the call summary uses.

The model is BD_FIND_EMAIL_MODEL (default sonnet), read from bd/config.py on every run.

Nothing on a page uses this yet. The background worker that runs a contact's find comes with #998 and
lives here; it calls run().
"""
from __future__ import annotations

from typing import Any, Callable, Dict

from . import config

_RUNNER: Callable[..., Any] | None = None


def set_runner(fn: Callable[..., Any] | None) -> None:
    """main.py's web-only Claude runner: fn(user_input, system_prompt, model) -> the parsed JSON reply."""
    global _RUNNER
    _RUNNER = fn


def runner() -> Callable[..., Any] | None:
    return _RUNNER


def run(user_input: str, system_prompt: str) -> Dict[str, Any]:
    """Ask Claude, through the runner main.py handed over, with the model from BD_FIND_EMAIL_MODEL.
    Raises RuntimeError when no runner was handed in (tests, or a process that never ran startup)."""
    fn = _RUNNER
    if fn is None:
        raise RuntimeError("Find email has no Claude runner.")
    return fn(user_input, system_prompt, config.BD_FIND_EMAIL_MODEL)
