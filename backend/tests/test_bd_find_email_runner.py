"""Find email's web-only Claude runner (#997, spec #947) may search the web and read web pages, and nothing else.

Every other Claude call in the tool runs with no tools at all (main._autofill_via_cli, pinned by
tests/test_autofill_tool_isolation.py, which this ticket leaves unchanged). Find email reads the public
web, so it gets its own runner: claude_web_runner.run_web_only, handed to BD at startup as
main._bd_find_email_via_cli. A web page Claude reads is untrusted text, the same as a lead email, so
everything else the no-tools call guards is guarded here too.

These run the REAL runner with subprocess.run faked, the way the no-tools guard does, and look at the
argv, the environment, the stdin and the log. Nothing here makes a paid call.
"""
from __future__ import annotations

import json
import logging
import pathlib
import subprocess

import pytest

import main
from bd import config, find_email_worker

WEB_TOOLS = {"WebSearch", "WebFetch"}
PROMPT = "Find this person's missing email on the public web. Reply with JSON."
CONTACT = "Dana Smith-UNIQUE-7c1e, Project Manager, Acme Builders, Wichita KS. Missing: email."
REPLY = {"results": [{"kind": "email", "value": "dana.smith@acmebuilders.com",
                      "source": "https://acmebuilders.com/team", "found": True,
                      "reason": "Listed on the team page"}]}


class _Proc:
    returncode = 0
    stderr = ""
    stdout = json.dumps(REPLY)


@pytest.fixture
def argv(monkeypatch):
    """Run the real runner, capturing the argv and keyword arguments it used."""
    seen = {}

    def fake_run(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        seen["kwargs"] = kwargs
        return _Proc()

    monkeypatch.setattr(subprocess, "run", fake_run)
    return seen


def _call(argv, text=CONTACT, model="sonnet"):
    assert main._bd_find_email_via_cli(text, PROMPT, model) == REPLY
    return argv["cmd"]


def _value(cmd, flag):
    assert flag in cmd, f"{flag} is missing from the web-only call"
    return cmd[cmd.index(flag) + 1]


def _tool_names(value):
    return {t for t in value.replace(",", " ").split() if t}


# ── the tools: exactly web search and web page reading ─────────────────────────────────────────

def test_the_available_tools_are_exactly_web_search_and_web_read(argv):
    """`--tools` is the available set. Anything else named here is registered, and a registered
    tool can be granted by a settings file or a prompt."""
    assert _tool_names(_value(_call(argv), "--tools")) == WEB_TOOLS


def test_the_pre_approved_tools_are_exactly_web_search_and_web_read(argv):
    """Nobody is there to say yes, so an available tool that is not pre-approved is refused without
    an error. Both must be pre-approved, and nothing else may be."""
    assert _tool_names(_value(_call(argv), "--allowedTools")) == WEB_TOOLS


def test_each_tool_list_is_followed_by_another_flag(argv):
    """Both flags are variadic: a bare value after them is read as one more TOOL NAME. Each list must
    be one value followed by a flag, or a reorder in a diff quietly widens the call."""
    cmd = _call(argv)
    for flag in ("--tools", "--allowedTools"):
        after = cmd[cmd.index(flag) + 2]
        assert after.startswith("--"), f"{after!r} follows {flag} and would be read as a tool name"


def test_no_other_way_to_grant_a_tool_is_used(argv):
    cmd = _call(argv)
    for flag in ("--allowed-tools", "--add-dir", "--mcp-config", "--plugin-dir", "--agents"):
        assert flag not in cmd, f"{flag} can hand the web-only call more than the web"
    settings = json.loads(_value(cmd, "--settings"))
    assert not settings.get("permissions", {}).get("allow"), "the settings pre-approve something more"


# ── every other guard of the no-tools call ─────────────────────────────────────────────────────

def test_no_mcp_servers_are_reachable(argv):
    cmd = _call(argv)
    assert "--strict-mcp-config" in cmd
    assert "--mcp-config" not in cmd


def test_permission_checks_are_never_bypassed_and_bare_is_not_used(argv):
    cmd = _call(argv)
    for flag in ("--dangerously-skip-permissions", "--allow-dangerously-skip-permissions", "--bare"):
        assert flag not in cmd
    if "--permission-mode" in cmd:
        assert _value(cmd, "--permission-mode") != "bypassPermissions"
    assert "bypassPermissions" not in _value(cmd, "--settings")


def test_the_contact_goes_on_stdin_and_never_into_a_flag(argv):
    cmd = _call(argv)
    assert argv["kwargs"].get("input") == CONTACT
    for i, part in enumerate(cmd):
        assert "UNIQUE-7c1e" not in part, f"the untrusted input was spliced into argv[{i}]"
    assert _value(cmd, "--append-system-prompt") == PROMPT


def test_no_app_credential_reaches_the_child(argv, monkeypatch):
    """The names are the real ones: the tool's and BD's own. A web page that talks Claude into
    reading the environment must find none of them."""
    secrets = ("SERVICE_TOKEN", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_JWT_SECRET", "SUPABASE_DATA_KEY",
               "DROPBOX_APP_SECRET", "DROPBOX_REFRESH_TOKEN", "BASISBOARD_API_KEY", "DATABASE_URL",
               "BD_DATABASE_URL", "BD_GMAIL_CLIENT_SECRET", "BD_GMAIL_TOKEN_KEY", "BD_QUO_API_KEY",
               "BD_QUO_WEBHOOK_SECRET", "PORTAL_BANK_KEY")
    for name in secrets:
        monkeypatch.setenv(name, f"REAL-VALUE-OF-{name}")
    _call(argv)
    env = argv["kwargs"].get("env")
    assert env is not None, "no env= was passed, so the child inherited every secret this process holds"
    assert not [n for n in secrets if n in env]
    assert not [v for v in env.values() if "REAL-VALUE-OF-" in v]


def test_the_cli_can_still_sign_in(argv, monkeypatch):
    """The counterweight: scrub the OAuth token and the search dies on prod."""
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "sk-ant-oat01-live")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/root/.claude")
    monkeypatch.setenv("PATH", "/usr/local/bin:/usr/bin")
    _call(argv)
    env = argv["kwargs"]["env"]
    assert env.get("CLAUDE_CODE_OAUTH_TOKEN") == "sk-ant-oat01-live"
    assert env.get("CLAUDE_CONFIG_DIR") == "/root/.claude" and "PATH" in env


def test_the_runner_refuses_to_run_without_a_scrubbed_environment(argv):
    """The web runner cannot be called the lazy way, letting the child inherit everything."""
    import claude_web_runner
    with pytest.raises(ValueError):
        claude_web_runner.run_web_only(CONTACT, PROMPT, model="sonnet", timeout=60, env=None)
    assert "cmd" not in argv, "the CLI ran with no environment given"


def test_the_reply_is_json(argv, monkeypatch):
    """Prose or a code fence around the JSON still comes back as the parsed object."""
    _Proc.stdout = "Here is what I found:\n```json\n" + json.dumps(REPLY) + "\n```"
    try:
        assert main._bd_find_email_via_cli(CONTACT, PROMPT, "sonnet") == REPLY
    finally:
        _Proc.stdout = json.dumps(REPLY)


@pytest.mark.parametrize("stdout", [
    # A web-search reply often ends with the pages it read.
    json.dumps(REPLY) + "\n\nSources:\n- https://acmebuilders.com/team",
    "Here is what I found:\n" + json.dumps(REPLY) + "\n\nSources: https://acmebuilders.com/{team}",
    "```json\n" + json.dumps(REPLY) + "\n```\nI checked two pages.",
    "I found one email [1]:\n" + json.dumps(REPLY) + "\n[1] https://acmebuilders.com/team",
])
def test_a_reply_with_a_source_list_after_the_json_still_counts(argv, stdout):
    """A successful paid search must not be marked failed because Claude listed its sources after
    the JSON, even when that list has a brace in it."""
    _Proc.stdout = stdout
    try:
        assert main._bd_find_email_via_cli(CONTACT, PROMPT, "sonnet") == REPLY
    finally:
        _Proc.stdout = json.dumps(REPLY)


@pytest.mark.parametrize("stdout", [
    json.dumps(REPLY["results"]),
    json.dumps(REPLY["results"] * 2),
    "No luck finding anything.",
])
def test_a_reply_that_is_not_one_json_object_is_refused(argv, stdout):
    """A list is not the object the prompt asks for. It is refused, never cut down to its first item."""
    _Proc.stdout = stdout
    try:
        with pytest.raises(ValueError, match="not JSON"):
            main._bd_find_email_via_cli(CONTACT, PROMPT, "sonnet")
    finally:
        _Proc.stdout = json.dumps(REPLY)


def test_the_time_limit_is_long_enough_for_a_web_search(argv):
    _call(argv)
    assert argv["kwargs"]["timeout"] >= 120


# ── social sites are denied in the call's own settings ─────────────────────────────────────────

@pytest.mark.parametrize("site", ["linkedin.com", "facebook.com", "x.com", "twitter.com", "instagram.com",
                                  "tiktok.com", "threads.net"])
def test_reading_a_social_site_is_denied_in_the_calls_settings(argv, site):
    """Not only the prompt: the settings this call is started with deny reading the site, and the
    sites' subdomains (www.linkedin.com), so a page that talks Claude into it is still refused."""
    deny = json.loads(_value(_call(argv), "--settings"))["permissions"]["deny"]
    assert f"WebFetch(domain:{site})" in deny
    assert f"WebFetch(domain:*.{site})" in deny


def test_the_deny_list_never_blocks_the_web_itself(argv):
    """The counterweight: a bare `WebFetch` or `WebSearch` in the deny list would switch the feature
    off while every check above still passed."""
    deny = json.loads(_value(_call(argv), "--settings"))["permissions"]["deny"]
    assert "WebFetch" not in deny and "WebSearch" not in deny
    assert all(rule.startswith("WebFetch(domain:") for rule in deny)


# ── the reply stays out of the log ─────────────────────────────────────────────────────────────

def test_the_reply_never_reaches_the_log(argv, caplog):
    caplog.set_level(logging.DEBUG)
    _call(argv)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "acmebuilders" not in text and "Dana" not in text and "UNIQUE-7c1e" not in text
    assert "returncode=0" in text, "the return code is still logged"


def test_a_failed_run_keeps_its_output_out_of_the_log_and_the_error(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    class _Failed:
        returncode = 1
        stdout = "dana.smith@acmebuilders.com"
        stderr = "error while reading https://acmebuilders.com/team about Dana"

    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: _Failed())
    with pytest.raises(RuntimeError) as err:
        main._bd_find_email_via_cli(CONTACT, PROMPT, "sonnet")
    text = "\n".join(r.getMessage() for r in caplog.records) + str(err.value)
    assert "acmebuilders" not in text and "Dana" not in text


def test_a_timeout_is_a_plain_failure_without_the_input(monkeypatch):
    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"), output="dana.smith@acmebuilders.com")

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(RuntimeError) as err:
        main._bd_find_email_via_cli(CONTACT, PROMPT, "sonnet")
    assert "took too long" in str(err.value)
    assert "acmebuilders" not in str(err.value) and PROMPT not in str(err.value)
    # BD's worker tells a person "it took too long" by this, without importing the runner (#998).
    assert isinstance(err.value, TimeoutError)


# ── the model comes from its own setting, Sonnet by default ────────────────────────────────────

@pytest.fixture
def handed_in(argv, monkeypatch):
    """BD with the runner main.py hands it at startup, and the setting re-read around the test."""
    main._start_bd_find_email()
    yield argv
    find_email_worker.set_runner(None)
    monkeypatch.undo()
    config.reload()


def test_bd_runs_the_web_only_call_main_hands_it(handed_in):
    assert find_email_worker.run(CONTACT, PROMPT) == REPLY
    assert _tool_names(_value(handed_in["cmd"], "--tools")) == WEB_TOOLS


def test_the_model_defaults_to_sonnet_not_autofills(handed_in, monkeypatch):
    monkeypatch.delenv("BD_FIND_EMAIL_MODEL", raising=False)
    monkeypatch.setenv("AUTOFILL_MODEL", "opus")
    monkeypatch.setenv("BD_CALL_SUMMARY_MODEL", "haiku")
    config.reload()
    find_email_worker.run(CONTACT, PROMPT)
    assert _value(handed_in["cmd"], "--model") == "sonnet"


def test_the_model_comes_from_its_own_setting(handed_in, monkeypatch):
    monkeypatch.setenv("BD_FIND_EMAIL_MODEL", "opus")
    config.reload()
    find_email_worker.run(CONTACT, PROMPT)
    assert _value(handed_in["cmd"], "--model") == "opus"


def test_without_a_runner_bd_does_not_search(argv):
    find_email_worker.set_runner(None)
    with pytest.raises(RuntimeError):
        find_email_worker.run(CONTACT, PROMPT)
    assert "cmd" not in argv


# ── the no-tools path is not widened ───────────────────────────────────────────────────────────

def test_the_no_tools_call_still_has_no_tools(argv):
    main._autofill_via_cli("lead notes from a stranger")
    cmd = argv["cmd"]
    assert cmd[cmd.index("--tools") + 1] == ""
    assert "--allowedTools" not in cmd and "--settings" not in cmd


def test_only_the_two_runners_build_a_claude_argv():
    """A canary, source-level on purpose, like the no-tools guard's: the tests above secure two
    construction sites. A third, anywhere in the backend, would be guarded by nothing."""
    backend = pathlib.Path(main.__file__).resolve().parent
    builders = {}
    for path in backend.rglob("*.py"):
        rel = path.relative_to(backend)
        if rel.parts[0] in ("tests", ".venv") or "__pycache__" in rel.parts:
            continue
        n = path.read_text(encoding="utf-8", errors="replace").count('"claude", "-p"')
        if n:
            builders[rel.as_posix()] = n
    assert builders == {"main.py": 1, "claude_web_runner.py": 1}, builders
