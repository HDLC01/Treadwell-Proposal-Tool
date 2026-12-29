"""Every setting the BD CRM reads, typed, in one place (backend/.env.example lists them under "BD CRM").

    from bd import config
    config.BD_DATABASE_URL, config.BD_ADMIN_EMAILS (a frozenset) ...

EVERY NAME STARTS WITH BD_. BD runs inside the proposal tool's process, so a BD setting must never
be mistaken for one of the tool's. BD never reads the tool's own SUPER_ADMIN_EMAIL, ADMIN_EMAILS,
DATABASE_URL or any other unprefixed name; tests/test_bd_config.py scans the package for that.
The one read-only exception is the email domain the tool's sign-in lets in (AUTH_ALLOWED_DOMAIN, as
supabase_client.ALLOWED_DOMAIN), which BD's People table adds logins on (#809): bd/auth.py's
sign_in_domain reads it, and no other BD module imports supabase_client (test_bd_config.py).

NO .env LOADING HERE. python-dotenv is not a BD dependency: the values come from the process
environment, which the container (and the tool's own start-up) fills.

Values are read ONCE, at import. reload() reads them again (a test that changes a variable calls
it through monkeypatch, then again afterwards). The two business-clock overrides are the exception
and are read LIVE on every call, because the test fixture that moves "today" must take effect at
once:

  BD_TODAY  a "YYYY-MM-DD" that replaces today's Central date everywhere (tests). Unset in staging
            and production. bizdate.today_central() is the only reader.
  BD_NOW    a full ISO timestamp that replaces "now" (tests that need a fixed time of day).

The cut-over command's two connection strings (python -m bd.ops.cutover, #812) are read live too, and
only by that command, so they are never held in this module and never reach the app:

  BD_CUTOVER_OLD_URL   the OLD BD database (its owner login), set only in the one-off container's
                       environment on cut-over or rollback day
  BD_CUTOVER_TOOL_URL  the tool's database as bd_app (the same value as BD_DATABASE_URL), likewise

The defaults (#805, #806):
  BD_ENABLED                  off     the switch. Off: every /api/bd/ route answers 503 "not turned
                                      on" before it touches the database. Staging sets it on
  BD_DATABASE_URL             unset   BD's Postgres login (bd_app). Unset: every BD route answers 503
  BD_DB_POOL_MIN / _MAX       1 / 5   the connection pool's sizes
  BD_WEEKLY_ENABLED           off     the Friday batch
  BD_WEEKLY_HOUR              16      hour (0-23, Central) from which the Friday batch may run,
                                      when BD's own settings hold no hour
  BD_CALL_SUMMARY_ENABLED     on      the call summary (#848): Claude summarises each recorded call
                                      and names its next step. Runs only with BD_ENABLED on too
  BD_CALL_SUMMARY_MODEL       sonnet  the Claude CLI's --model for the call summary (haiku if the
                                      subscription's allowance gets tight)
  BD_FIND_EMAIL_ENABLED       off     Find email (#998): the web search that asks Claude for a
                                      contact's missing email or phone, and its worker. No button
                                      since #1103: only the Nightly search starts one. Runs only with
                                      BD_ENABLED on too. Off: the Nightly search does nothing, the
                                      routes answer 409 "Find email is not turned on." and the
                                      contact page shows no results box. Staging sets
                                      it on (docker-compose.staging.yml); prod stays off until Hanz
                                      has tried it on Test contacts
  BD_FIND_EMAIL_MODEL         sonnet  the Claude CLI's --model for Find email (#997): the web-only
                                      Claude call that searches the web for a contact's missing
                                      email or phone
  BD_NIGHTLY_SEARCH_ENABLED   off     the Nightly search (#1069, spec #1064): overnight, Find email's
                                      search runs by itself for contacts missing an email or a phone
                                      and puts its best result into the field as an Unconfirmed email
                                      or phone. Runs only with BD_ENABLED and BD_FIND_EMAIL_ENABLED on
                                      too. Both compose files leave it off
  BD_NIGHTLY_SEARCH_OWNERS    empty   whose contacts it may touch: "everyone", or comma-separated
                                      contact-owner sign-in emails (staging: the fixture users). Empty
                                      (or nothing that reads as an email) = nothing runs, switch or not
  BD_NIGHTLY_SEARCH_START_HOUR 1      the night's window, in Central hours: it queues searches from
  BD_NIGHTLY_SEARCH_END_HOUR   5      the start hour (0-23) until the end hour (1-24); none after it,
                                      and a missed night is not made up during the day. An end hour
                                      not after the start hour leaves no window (nothing runs)
  BD_APOLLO_ENABLED           off     Apollo lookups (#1144, bd/apollo.py) in the Nightly search. Runs
                                      only with BD_ENABLED, BD_FIND_EMAIL_ENABLED and
                                      BD_NIGHTLY_SEARCH_ENABLED on too, and with a key set
  BD_APOLLO_API_KEY           unset   the Apollo key, from the server environment only. Secret: never
                                      stored, logged or shown. Staging gets none
  BD_APOLLO_STAND_IN          off     canned Apollo answers instead of Apollo (bd/apollo_stand_in.py),
                                      for staging. The word is the balance it reports: plenty,
                                      under50, empty or forbidden. Never beside a key (nothing runs);
                                      prod's compose file forces it off
  BD_APOLLO_WEEKLY_CREDITS    35      the most Apollo credits spent in a credit week (Saturday to
                                      Friday, Central)
  BD_APOLLO_MONTHLY_CREDITS   150     the most spent in a calendar month (Central)
  BD_APOLLO_TEAM_FLOOR        50      Apollo sits out the night when the team has fewer credits left
  BD_RECORDINGS_DIR           /app/data/bd_recordings
                                      where Record a Call's audio is kept (#884): a folder on the
                                      tool's data volume, outside the repo, one file per recorded
                                      call named by its id. Made when the first recording arrives
  BD_GMAIL_CLIENT_ID          unset   Gmail follow-up drafts (bd/gmail.py): the Google OAuth client
  BD_GMAIL_CLIENT_SECRET      unset   ("BD CRM Gmail drafts") and the Fernet key that encrypts each
  BD_GMAIL_TOKEN_KEY          unset   person's refresh token at rest. With any of the three unset
                                      (or the key not a Fernet key) the feature is OFF: the pages
                                      say so and no Google call is made. Secrets: never logged
  BD_SUPER_ADMIN_EMAIL        empty   BD's sign-in bootstrap: the one super admin
  BD_ADMIN_EMAILS             empty   BD's sign-in bootstrap: comma-separated admins
  BD_TELEPHONY_PROVIDER       unset   read only by the telephony status panel
  BD_QUO_API_KEY              unset   (the same)
  BD_QUO_WEBHOOK_SECRET       unset   (the same)
  BD_TEST_DATABASE_URL        unset   tests only: an ADMIN url the tests create their databases on
"""
from __future__ import annotations

import os


def _str(name: str, default: str = "") -> str:
    v = os.environ.get(name)
    return default if v is None else v.strip()


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or not v.strip():
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int, lo: int | None = None, hi: int | None = None) -> int:
    v = os.environ.get(name)
    try:
        n = int(str(v).strip()) if v is not None and str(v).strip() else default
    except ValueError:
        n = default
    if lo is not None and n < lo:
        n = default
    if hi is not None and n > hi:
        n = default
    return n


def _emails(name: str) -> frozenset:
    return frozenset(e.strip().lower() for e in _str(name).split(",") if e.strip())


def reload() -> None:
    """(Re)read every setting into this module's globals."""
    g = globals()
    # ── the switch ──
    g["BD_ENABLED"] = _bool("BD_ENABLED", False)
    # ── database ──
    g["BD_DATABASE_URL"] = _str("BD_DATABASE_URL")
    g["BD_DB_POOL_MIN"] = _int("BD_DB_POOL_MIN", 1, lo=0)
    g["BD_DB_POOL_MAX"] = _int("BD_DB_POOL_MAX", 5, lo=1)
    g["BD_TEST_DATABASE_URL"] = _str("BD_TEST_DATABASE_URL")
    # ── BD roles from the environment (sign-in bootstrap) ──
    g["BD_SUPER_ADMIN_EMAIL"] = _str("BD_SUPER_ADMIN_EMAIL").lower()
    g["BD_ADMIN_EMAILS"] = _emails("BD_ADMIN_EMAILS")
    # ── phone / texts (the telephony status panel) ──
    g["BD_TELEPHONY_PROVIDER"] = _str("BD_TELEPHONY_PROVIDER").lower()
    g["BD_QUO_API_KEY"] = _str("BD_QUO_API_KEY")
    g["BD_QUO_WEBHOOK_SECRET"] = _str("BD_QUO_WEBHOOK_SECRET")
    # ── the Friday batch ──
    g["BD_WEEKLY_ENABLED"] = _bool("BD_WEEKLY_ENABLED", False)
    g["BD_WEEKLY_HOUR"] = _int("BD_WEEKLY_HOUR", 16, lo=0, hi=23)
    # ── the call summary (#848) ──
    g["BD_CALL_SUMMARY_ENABLED"] = _bool("BD_CALL_SUMMARY_ENABLED", True)
    g["BD_CALL_SUMMARY_MODEL"] = _str("BD_CALL_SUMMARY_MODEL") or "sonnet"
    # ── Find email (#997, #998, spec #947) ──
    g["BD_FIND_EMAIL_ENABLED"] = _bool("BD_FIND_EMAIL_ENABLED", False)
    g["BD_FIND_EMAIL_MODEL"] = _str("BD_FIND_EMAIL_MODEL") or "sonnet"
    # ── the Nightly search (#1069, spec #1064) ──
    g["BD_NIGHTLY_SEARCH_ENABLED"] = _bool("BD_NIGHTLY_SEARCH_ENABLED", False)
    g["BD_NIGHTLY_SEARCH_OWNERS"] = _str("BD_NIGHTLY_SEARCH_OWNERS")
    g["BD_NIGHTLY_SEARCH_START_HOUR"] = _int("BD_NIGHTLY_SEARCH_START_HOUR", 1, lo=0, hi=23)
    g["BD_NIGHTLY_SEARCH_END_HOUR"] = _int("BD_NIGHTLY_SEARCH_END_HOUR", 5, lo=1, hi=24)
    # ── Apollo lookups (#1144) ──
    g["BD_APOLLO_ENABLED"] = _bool("BD_APOLLO_ENABLED", False)
    g["BD_APOLLO_API_KEY"] = _str("BD_APOLLO_API_KEY")
    stand_in = _str("BD_APOLLO_STAND_IN").lower()
    g["BD_APOLLO_STAND_IN"] = "" if stand_in in ("off", "0", "false", "no") else stand_in
    g["BD_APOLLO_WEEKLY_CREDITS"] = _int("BD_APOLLO_WEEKLY_CREDITS", 35, lo=0)
    g["BD_APOLLO_MONTHLY_CREDITS"] = _int("BD_APOLLO_MONTHLY_CREDITS", 150, lo=0)
    g["BD_APOLLO_TEAM_FLOOR"] = _int("BD_APOLLO_TEAM_FLOOR", 50, lo=0)
    # ── Record a Call's audio (#884) ──
    g["BD_RECORDINGS_DIR"] = _str("BD_RECORDINGS_DIR") or "/app/data/bd_recordings"
    # ── Gmail follow-up drafts (bd/gmail.py, bd/gmail_drafts.py) ──
    g["BD_GMAIL_CLIENT_ID"] = _str("BD_GMAIL_CLIENT_ID")
    g["BD_GMAIL_CLIENT_SECRET"] = _str("BD_GMAIL_CLIENT_SECRET")
    g["BD_GMAIL_TOKEN_KEY"] = _str("BD_GMAIL_TOKEN_KEY")


# Declared for readers and linters; reload() below fills them in.
BD_ENABLED: bool
BD_DATABASE_URL: str
BD_DB_POOL_MIN: int
BD_DB_POOL_MAX: int
BD_TEST_DATABASE_URL: str
BD_SUPER_ADMIN_EMAIL: str
BD_ADMIN_EMAILS: frozenset
BD_TELEPHONY_PROVIDER: str
BD_QUO_API_KEY: str
BD_QUO_WEBHOOK_SECRET: str
BD_WEEKLY_ENABLED: bool
BD_WEEKLY_HOUR: int
BD_CALL_SUMMARY_ENABLED: bool
BD_CALL_SUMMARY_MODEL: str
BD_FIND_EMAIL_ENABLED: bool
BD_FIND_EMAIL_MODEL: str
BD_NIGHTLY_SEARCH_ENABLED: bool
BD_NIGHTLY_SEARCH_OWNERS: str
BD_NIGHTLY_SEARCH_START_HOUR: int
BD_NIGHTLY_SEARCH_END_HOUR: int
BD_APOLLO_ENABLED: bool
BD_APOLLO_API_KEY: str
BD_APOLLO_STAND_IN: str
BD_APOLLO_WEEKLY_CREDITS: int
BD_APOLLO_MONTHLY_CREDITS: int
BD_APOLLO_TEAM_FLOOR: int
BD_RECORDINGS_DIR: str
BD_GMAIL_CLIENT_ID: str
BD_GMAIL_CLIENT_SECRET: str
BD_GMAIL_TOKEN_KEY: str

reload()


# ── the business-clock overrides (read live) ─────────────────────────────────────────────────
def bd_today_override() -> str:
    """The BD_TODAY override as typed ("" when unset). Read on every call."""
    return (os.environ.get("BD_TODAY") or "").strip()


def bd_now_override() -> str:
    """The BD_NOW override as typed ("" when unset). Read on every call."""
    return (os.environ.get("BD_NOW") or "").strip()


# ── the cut-over command's connection strings (read live, by bd/ops/cutover.py only) ───────────
def cutover_old_url() -> str:
    """BD_CUTOVER_OLD_URL ("" when unset). Read on every call; never logged or printed."""
    return (os.environ.get("BD_CUTOVER_OLD_URL") or "").strip()


def cutover_tool_url() -> str:
    """BD_CUTOVER_TOOL_URL ("" when unset). Read on every call; never logged or printed."""
    return (os.environ.get("BD_CUTOVER_TOOL_URL") or "").strip()
