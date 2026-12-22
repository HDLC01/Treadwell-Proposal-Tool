"""The web-only Claude runner (#997, spec #947): the one Claude call in the tool that may search the web
and read web pages, and nothing else. BD's Find email uses it; main.py hands it to BD at startup
(main._bd_find_email_via_cli), because BD never imports main.py.

It is a SECOND place that builds a `claude -p` command, on purpose. Every other Claude call goes through
main._autofill_via_cli, which runs with no tools at all (`--tools ""`) and is pinned that way by
tests/test_autofill_tool_isolation.py. Widening that one function would widen autofill, the lead inbox,
verbal intake, Project Analytics and the Call summary with it, so the web call is built here instead
and guarded by its own test, tests/test_bd_find_email_runner.py. That test also fails if a third place
starts building a Claude command anywhere in the backend.

SECURITY. Both halves of what Claude reads are untrusted: the contact's details came from a workbook
import, and every web page it opens was written by a stranger. So the call keeps every guard of the
no-tools call and adds the web on top, nothing more:

  * `--tools "WebSearch,WebFetch"`   the available set is exactly web search and web page reading.
    Every other built-in tool (shell, file read and write, ...) is never registered, so no settings
    file or prompt can grant it back.
  * `--allowedTools "WebSearch,WebFetch"`   both are pre-approved. Nobody is there to say yes, and an
    available tool that is not pre-approved is refused without an error.
    Both flags are variadic: each takes ONE comma-separated value and is followed by another flag,
    so a bare argument can never be swallowed as one more tool name.
  * `--settings` denies WebFetch on LinkedIn, Facebook, X, Instagram and the other social sites in
    SOCIAL_SITES, and their subdomains. They are only ever linked: they block automated reading and
    reading them breaks their terms. The prompt says so too, but the prompt is not the control.
  * `--strict-mcp-config` with no `--mcp-config`: zero MCP servers.
  * `env` is the caller's scrubbed environment (main._cli_env: no app credential), and is required:
    there is no default that inherits this process's environment.
  * The untrusted input goes on stdin, never into a flag. In a flag it would become instructions.
  * Never `--bare` (it stops the CLI reading the OAuth token the container signs in with) and never a
    permission bypass.
  * Only the return code and the reply's length reach the log: the reply is about a real person.
"""
from __future__ import annotations

import json
import logging
import subprocess
from typing import Any, Dict, Mapping

log = logging.getLogger("claude_web_runner")

# The two tools, in both the available list and the pre-approved list. Nothing else, ever.
WEB_TOOLS = ("WebSearch", "WebFetch")

# Social sites Claude may link to but never read. Each is denied as the domain and as its subdomains.
SOCIAL_SITES = (
    "linkedin.com", "facebook.com", "fb.com", "x.com", "twitter.com", "instagram.com",
    "threads.net", "tiktok.com", "pinterest.com", "snapchat.com", "reddit.com", "nextdoor.com",
)


class WebSearchTimeout(RuntimeError, TimeoutError):
    """The CLI ran past its time limit. Still a RuntimeError, like every other failure here, and also a
    TimeoutError, so BD's Find email worker can tell a person "it took too long" without importing this
    module (BD never imports main.py or the modules it uses to run Claude)."""


def _settings() -> str:
    deny = []
    for site in SOCIAL_SITES:
        deny += [f"WebFetch(domain:{site})", f"WebFetch(domain:*.{site})"]
    return json.dumps({"permissions": {"deny": deny}})


def _parse(out: str) -> Dict[str, Any]:
    """The reply's JSON object. A ```json fence, prose before it and anything after it (web-search
    replies often end with a source list) are taken off. Raises ValueError when there is no object, or
    when the reply is a JSON list: a list is refused, never cut down to one of its items."""
    if out.startswith("```"):
        out = out.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    # A reply that IS a list starts with "[". Prose before an object may hold a "[" ("found [1]:"),
    # so only the reply's own first character decides that it is a list.
    start = 0 if out.startswith("[") else out.find("{")
    if start < 0:
        raise ValueError("no JSON object in the reply")
    value, _end = json.JSONDecoder().raw_decode(out, start)
    if not isinstance(value, dict):
        raise ValueError("the reply is not a JSON object")
    return value


def _claude_ran(returncode: int, out: str, err: str) -> None:
    """The same Claude sign-in as every other call: a refusal here raises the admin's System alert
    too, a run that worked ends it (#977, system_alerts.claude_ran). Never raises."""
    try:
        import system_alerts
        system_alerts.claude_ran(returncode, out, err)
    except Exception as exc:  # noqa: BLE001 - the alert is not worth the search
        log.warning("Claude web CLI: the system alert was not noted (%s)", type(exc).__name__)


def run_web_only(user_input: str, system_prompt: str, *, model: str, timeout: int,
                 env: Mapping[str, str] | None) -> Dict[str, Any]:
    """Run `claude -p` with web search and web page reading only, and return its parsed JSON reply.

    `env` must be the scrubbed environment (main._cli_env()); None is refused rather than letting the
    child inherit every credential this process holds. Raises RuntimeError with a plain reason when
    the CLI fails or runs past `timeout` seconds; neither the reply nor the input is in the message.
    """
    if env is None:
        raise ValueError("the web-only Claude call needs the scrubbed environment")
    tools = ",".join(WEB_TOOLS)
    try:
        proc = subprocess.run(
            [
                "claude", "-p",
                "--model", model,
                # See SECURITY above. Each variadic flag gets one value, then another flag.
                "--tools", tools,
                "--allowedTools", tools,
                "--settings", _settings(),
                "--strict-mcp-config",
                "--output-format", "text",
                "--append-system-prompt", system_prompt,
            ],
            input=user_input,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            env=dict(env),
        )
    except subprocess.TimeoutExpired:
        log.info("Claude web CLI took longer than %s seconds", timeout)
        raise WebSearchTimeout(f"The web search took too long (over {timeout} seconds).") from None

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    log.info("Claude web CLI returncode=%s, stdout %s chars, stderr %s chars",
             proc.returncode, len(out), len(err))
    _claude_ran(proc.returncode, out, err)
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI exited with code {proc.returncode}.")
    if not out:
        raise ValueError("claude CLI returned an empty reply.")
    try:
        return _parse(out)
    except ValueError:
        raise ValueError("claude CLI's reply was not JSON.") from None
