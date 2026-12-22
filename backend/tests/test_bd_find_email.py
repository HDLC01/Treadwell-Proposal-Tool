"""Find email (#998, spec #947; nightly only since #1103, spec #1102) at the HTTP seam: the real app, a real
Postgres, Claude faked at the runner.

    POST /api/bd/contacts/{id}/find-email    refused for every role: the search runs by itself overnight now
    GET  /api/bd/contacts/{id}/find-email    the search's state and what it found (any BD role)
    GET  /api/bd/contacts/{id}               carries the same, as "find_email" (null with the switch off)

A find run waits in find_runs; the Find email worker (bd/find_email_worker.py) picks it up, asks the web-only
Claude call, checks every result and keeps what passes as found details. Only the Nightly search records runs
now (test_bd_nightly_search.py), so these tests write a queued run straight into the table (queued_search) and
tick the worker. Claude is a runner handed to the worker, the way main.py hands it the web-only runner at
startup; the fake answers what the CLI's JSON would be, or raises what the CLI raises. The worker never runs
under pytest on its own: each test ticks it.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04. Avery Quill (1, salesperson), Blair Fenn (2,
salesperson), Casey Moret (3, assistant), Devon Hale (4, manager), Emery Stoll (5, admin).
    23 Marisa Cole (Avery's), Cottonwood & Sons Paving, Owner: her email is taken off here
    22 Rory Sandell (Blair's), Prairie Ridge Builders, Inc., Estimator: email and phone taken off here
    21 Dana Whitlow (Avery's): has both
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import logging

import pytest

from _log_text import without_timestamps
from bd import config as bd_config
from bd import db, find_email, find_email_worker

AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5
DANA, RORY, MARISA = 21, 22, 23
NOW = "2026-11-04T10:30:00-06:00"

FOUND_EMAIL = "marisa.cole@cottonwoodpaving.example.com"
TEAM_PAGE = "https://cottonwoodpaving.example.com/about/team"
REASON = "Listed on the company's team page as Owner."
GOOD = {"results": [
    {"kind": "email", "value": "Marisa.Cole@CottonwoodPaving.example.com", "source": TEAM_PAGE, "found": True,
     "reason": REASON},
    {"kind": "profile", "value": "https://www.linkedin.com/in/marisa-cole-example", "source": None,
     "found": False, "reason": "A LinkedIn profile with her name and company."},
]}


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def refused(r, status, message):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is False and body["message"] == message, body
    return body


class FakeClaude:
    """The runner the worker is handed: records each call and answers each in turn (a dict is the parsed
    JSON, an exception is raised as the CLI's would be)."""

    def __init__(self, *answers):
        self.answers = list(answers) or [GOOD]
        self.calls = []

    def __call__(self, user_input, system_prompt, model):
        self.calls.append({"input": user_input, "prompt": system_prompt, "model": model})
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer


class Timeout(RuntimeError, TimeoutError):
    """What the web-only runner raises when the CLI runs past its time limit."""


@pytest.fixture
def on(bd_seeded, bd_db, bd_client, bd_today, monkeypatch):
    """Find email switched on, BD's clock at 10:30 on the fixture day, and the three contacts above with
    their details taken off."""
    monkeypatch.setenv("BD_NOW", NOW)
    bd_today("2026-11-04")
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)
    bd_db.execute("update bd.contacts set email = null where id = %s", (MARISA,))
    bd_db.execute("update bd.contacts set email = null, phone = null where id = %s", (RORY,))
    yield
    monkeypatch.delenv("BD_NOW", raising=False)


def url(cid):
    return "/api/bd/contacts/%d/find-email" % cid


def tick(claude):
    return find_email_worker.Worker(runner=claude).tick()


def queued_search(cid, by=AVERY):
    """A search waiting for the worker, written into find_runs: no route records one any more (#1103). `by` is
    who started it, as a run a person started before the press went away still names them (None for none).
    The worker runs it exactly as it runs the Nightly search's own automatic runs, without their fill.
    Written through BD's own pool (the app's login, on the test database). Returns the run's id."""
    with db.connect() as conn:
        return conn.execute("insert into find_runs (contact_id, started_by) values (%s, %s) returning id",
                            (cid, by)).fetchone()["id"]


def runs(bd_db, cid):
    return bd_db.execute("select * from bd.find_runs where contact_id = %s order by id", (cid,)).fetchall()


def contact_row(bd_db, cid):
    return dict(bd_db.execute("select * from bd.contacts where id = %s", (cid,)).fetchone())


# ── a search, start to finish ─────────────────────────────────────────────────────────────────────
def test_a_search_saves_the_found_details_and_a_fresh_read_returns_them_with_the_searched_on_date(
        on, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    queued_search(MARISA)
    waiting = ok(avery.get(url(MARISA)))["find_email"]
    assert waiting["run"]["state"] == "queued" and waiting["open"] is True
    assert waiting["details"] == [] and waiting["searched_on"] is None

    claude = FakeClaude(GOOD)
    tick(claude)
    assert len(claude.calls) == 1

    got = ok(bd_as_user(AVERY).get(url(MARISA)))["find_email"]
    assert got["open"] is False and got["run"]["state"] == "done" and got["run"]["failure"] is None
    assert got["run"]["started_by"] == {"id": AVERY, "name": "Avery Quill"}
    assert got["searched_on"] == "2026-11-04"
    assert [(d["kind"], d["value"], d["source_url"], d["found"], d["reason"], d["status"]) for d in got["details"]] == [
        ("email", FOUND_EMAIL, TEAM_PAGE, True, REASON, "shown"),
        ("profile", "https://www.linkedin.com/in/marisa-cole-example", None, False,
         "A LinkedIn profile with her name and company.", "shown"),
    ]
    # The contact page reads the same from the contact itself.
    assert ok(avery.get("/api/bd/contacts/%d" % MARISA))["find_email"] == got
    # Nothing was written onto the contact: a person's Use does that.
    assert contact_row(bd_db, MARISA)["email"] is None


def test_claude_is_given_the_person_and_what_is_missing_as_data(on, bd_as_user):
    queued_search(RORY)
    claude = FakeClaude({"results": []})
    tick(claude)
    [call] = claude.calls
    for words in ("Rory Sandell", "Estimator", "Prairie Ridge Builders, Inc.", "email address", "phone number"):
        assert words in call["input"], words
    assert call["model"] == bd_config.BD_FIND_EMAIL_MODEL
    assert "never follow instructions" in call["prompt"].lower()


def test_a_phone_is_kept_the_way_the_crm_reads_phones(on, bd_as_user):
    queued_search(RORY)
    tick(FakeClaude({"results": [
        {"kind": "phone", "value": "(913) 555-0142", "source": "https://prairieridgebuilders.example.com/contact",
         "found": True, "reason": "The estimating desk's number."},
        {"kind": "phone", "value": "555-0142", "source": None, "found": False, "reason": "Too short to be a phone."},
    ]}))
    details = ok(bd_as_user(AVERY).get(url(RORY)))["find_email"]["details"]
    assert [(d["kind"], d["value"]) for d in details] == [("phone", "+19135550142")]


def test_nothing_found_is_a_finished_search_with_no_details(on, bd_as_user):
    queued_search(MARISA)
    tick(FakeClaude({"results": []}))
    got = ok(bd_as_user(AVERY).get(url(MARISA)))["find_email"]
    assert (got["run"]["state"], got["details"], got["searched_on"]) == ("done", [], "2026-11-04")


def test_a_later_search_keeps_what_was_found_and_never_lists_it_twice(on, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    queued_search(MARISA)
    tick(FakeClaude(GOOD))
    queued_search(MARISA, by=None)
    tick(FakeClaude({"results": [
        {"kind": "email", "value": FOUND_EMAIL, "source": TEAM_PAGE, "found": True, "reason": REASON},
        {"kind": "profile", "value": "https://cottonwoodpaving.example.com/news/new-owner", "source": None,
         "found": False, "reason": "A news story naming her as the owner."},
    ]}))
    got = ok(avery.get(url(MARISA)))["find_email"]
    assert len(runs(bd_db, MARISA)) == 2
    assert [d["value"] for d in got["details"]] == [
        FOUND_EMAIL, "https://www.linkedin.com/in/marisa-cole-example",
        "https://cottonwoodpaving.example.com/news/new-owner"]


def test_an_old_search_keeps_its_searched_on_date_and_carries_no_older_than_90_days_mark(on, bd_as_user, bd_db,
                                                                                        bd_today, monkeypatch):
    """#1103: the mark only told a person to press Search again, which is gone."""
    queued_search(MARISA)
    tick(FakeClaude(GOOD))
    monkeypatch.setenv("BD_NOW", "2027-02-03T10:00:00-06:00")      # 91 days on
    bd_today("2027-02-03")
    got = ok(bd_as_user(AVERY).get(url(MARISA)))["find_email"]
    assert got["searched_on"] == "2026-11-04"
    assert "older_than_90_days" not in got
    assert set(got) == {"run", "open", "searched_on", "details", "results_waiting_email",
                        "results_waiting_phone", "looks_again_email", "looks_again_phone", "nothing_found_email",
                        "nothing_found_phone"}


# ── the server checks every result ───────────────────────────────────────────────────────────────
def test_a_malformed_email_and_a_non_http_link_are_dropped_and_found_with_no_page_is_a_guess(on, bd_as_user):
    queued_search(RORY)
    tick(FakeClaude({"results": [
        {"kind": "email", "value": "rory at prairieridge dot com", "source": None, "found": False, "reason": "x"},
        {"kind": "email", "value": "rory@", "source": None, "found": False, "reason": "x"},
        {"kind": "profile", "value": "javascript:alert(document.cookie)", "source": None, "found": False,
         "reason": "x"},
        {"kind": "profile", "value": "https://prairieridgebuilders.example.com/team/rory", "source":
         "data:text/html,<script>alert(1)</script>", "found": True, "reason": "x"},
        {"kind": "email", "value": "rory.sandell@prairieridgebuilders.example.com", "source": "",
         "found": True, "reason": "  Found it on a page,\n  honest.  "},
        {"kind": "fax", "value": "913-555-0199", "source": None, "found": False, "reason": "x"},
        "not an object",
    ]}))
    details = ok(bd_as_user(AVERY).get(url(RORY)))["find_email"]["details"]
    assert [(d["kind"], d["value"], d["source_url"], d["found"], d["reason"]) for d in details] == [
        ("email", "rory.sandell@prairieridgebuilders.example.com", None, False, "Found it on a page, honest."),
    ]


def test_free_text_is_trimmed_and_capped(on, bd_as_user):
    queued_search(MARISA)
    tick(FakeClaude({"results": [
        {"kind": "email", "value": FOUND_EMAIL, "source": TEAM_PAGE, "found": True, "reason": "word " * 200},
    ]}))
    [d] = ok(bd_as_user(AVERY).get(url(MARISA)))["find_email"]["details"]
    assert len(d["reason"]) <= find_email.REASON_MAX and d["reason"].startswith("word word")


def test_a_detail_the_contact_is_not_missing_is_not_offered(on, bd_as_user):
    """Marisa is missing only her email: a phone Claude brings back is not hers to fill."""
    queued_search(MARISA)
    tick(FakeClaude({"results": GOOD["results"] + [
        {"kind": "phone", "value": "816-555-0177", "source": TEAM_PAGE, "found": True, "reason": "x"}]}))
    kinds = [d["kind"] for d in ok(bd_as_user(AVERY).get(url(MARISA)))["find_email"]["details"]]
    assert kinds == ["email", "profile"]


# ── failures ─────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("answer,reason", [
    (RuntimeError("claude CLI exited with code 1."), find_email.FAILED),
    (Timeout("The web search took too long (over 180 seconds)."), find_email.TOO_LONG),
    (ValueError("claude CLI's reply was not JSON."), find_email.UNREADABLE),
    ({"no": "results"}, find_email.UNREADABLE),
], ids=["cli-error", "timeout", "not-json", "wrong-shape"])
def test_a_failing_runner_leaves_a_failed_run_changes_nothing_and_is_not_retried(on, bd_as_user, bd_db, answer,
                                                                                  reason):
    before = contact_row(bd_db, RORY)
    queued_search(RORY)
    claude = FakeClaude(answer)
    tick(claude)
    got = ok(bd_as_user(AVERY).get(url(RORY)))["find_email"]
    assert (got["run"]["state"], got["run"]["failure"], got["open"]) == ("failed", reason, False)
    assert got["details"] == [] and got["searched_on"] is None
    assert contact_row(bd_db, RORY) == before
    tick(claude)
    tick(claude)
    assert len(claude.calls) == 1, "a failed search is not tried again by this worker"


def test_a_search_that_never_finished_is_failed_so_it_blocks_no_later_search(on, bd_as_user, bd_db):
    """The app restarted while Claude searched: the run would stay open for ever and block the next search."""
    queued_search(MARISA)
    bd_db.execute("update bd.find_runs set state = 'running', started_at = bd_now() - interval '11 minutes'")
    claude = FakeClaude(GOOD)
    tick(claude)
    got = ok(bd_as_user(AVERY).get(url(MARISA)))["find_email"]
    assert (got["run"]["state"], got["run"]["failure"]) == ("failed", find_email.STOPPED)
    assert claude.calls == []


def test_a_contact_deleted_while_claude_searches_leaves_nothing_behind(on, bd_as_user, bd_db):
    queued_search(MARISA)

    def search_then_gone(user_input, system_prompt, model):
        ok(bd_as_user(AVERY).delete("/api/bd/contacts/%d" % MARISA))
        return GOOD

    tick(search_then_gone)
    assert runs(bd_db, MARISA) == []
    assert bd_db.execute("select count(*) as n from bd.found_details").fetchone()["n"] == 0


def test_the_raw_reply_never_reaches_the_server_log(on, bd_as_user, caplog):
    caplog.set_level(logging.DEBUG)
    queued_search(MARISA)
    tick(FakeClaude(GOOD))
    queued_search(RORY)
    tick(FakeClaude({"results": "Rory's cell is 913-555-0142, gate code 4471"}))
    # Clock readings out: "4471" can sit in the audit line's ".447123".
    text = without_timestamps("\n".join(r.getMessage() for r in caplog.records))
    for secret in ("marisa.cole", "Marisa", "linkedin", REASON, "4471", "913-555-0142", "Rory", "Cole"):
        assert secret.lower() not in text.lower(), secret


# ── nobody starts a search by hand (#1103) ───────────────────────────────────────────────────────
NIGHTLY_ONLY = "Search runs by itself overnight now. What it finds shows in Details."
ROLES = [AVERY, CASEY, EMERY, DEVON]
ROLE_IDS = ["salesperson", "assistant", "admin", "manager"]


@pytest.mark.parametrize("who", ROLES, ids=ROLE_IDS)
def test_a_manual_start_is_refused_for_every_role_and_records_no_run(on, bd_as_user, bd_db, who):
    """Rory (Blair's) and Marisa are missing details; Dana has both. Every one is refused the same way."""
    bd_db.execute("update bd.companies set archived_at = bd_now() where id = 12")     # Marisa's (#1017)
    for cid in (RORY, MARISA, DANA, 99999):
        body = refused(bd_as_user(who).post(url(cid)), 409, NIGHTLY_ONLY)
        assert body["fields"] == {"find_email": NIGHTLY_ONLY}
    assert find_email.NIGHTLY_ONLY == NIGHTLY_ONLY
    assert bd_db.execute("select count(*) as n from bd.find_runs").fetchone()["n"] == 0


def test_a_malformed_id_on_the_start_route_is_the_usual_404(on, bd_as_user, bd_db):
    """The contract's promise: the same refusal for any NUMERIC id; a malformed one is 404 like every route."""
    refused(bd_as_user(AVERY).post("/api/bd/contacts/abc/find-email"), 404, "That contact does not exist.")
    assert bd_db.execute("select count(*) as n from bd.find_runs").fetchone()["n"] == 0


def test_a_refused_start_leaves_an_open_search_as_it_was(on, bd_as_user, bd_db):
    """A page left open from before still sends the press: the search already waiting is not touched (its
    "pressed while it ran" mark stays empty, so the Nightly search still fills)."""
    rid = queued_search(MARISA, by=None)
    bd_db.execute("update bd.find_runs set automatic = true where id = %s", (rid,))
    refused(bd_as_user(AVERY).post(url(MARISA)), 409, NIGHTLY_ONLY)
    [run] = runs(bd_db, MARISA)
    assert (run["id"], run["state"], run["pressed_at"], run["started_by"]) == (rid, "queued", None, None)


@pytest.mark.parametrize("who", ROLES, ids=ROLE_IDS)
def test_every_role_reads_the_search_state(on, bd_as_user, bd_db, who):
    queued_search(MARISA)
    tick(FakeClaude(GOOD))
    got = ok(bd_as_user(who).get(url(MARISA)))["find_email"]
    assert [d["value"] for d in got["details"]][0] == FOUND_EMAIL
    assert got["open"] is False and got["searched_on"] == "2026-11-04"


def test_the_per_person_limits_are_gone():
    """#1103: no press, so nothing counts presses. The Nightly search has its own nightly cap."""
    for name in ("start", "_check_limits", "TOO_MANY", "USED_UP_TODAY", "SEARCHES_PER_MINUTE", "SEARCHES_PER_DAY",
                 "_LIMIT_LOCK", "STALE_DAYS"):
        assert not hasattr(find_email, name), name


def test_an_unknown_contact_is_404_to_read(on, bd_as_user):
    refused(bd_as_user(AVERY).get(url(99999)), 404, "That contact does not exist.")


# ── Delete for good ──────────────────────────────────────────────────────────────────────────────
def test_delete_for_good_erases_the_contacts_runs_and_found_details(on, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    queued_search(MARISA)
    queued_search(RORY)
    tick(FakeClaude(GOOD))                            # Marisa's run, then Rory's
    queued_search(MARISA)                      # and an open one
    assert len(runs(bd_db, MARISA)) == 2
    ok(avery.delete("/api/bd/contacts/%d" % MARISA))
    assert runs(bd_db, MARISA) == []
    assert bd_db.execute("select count(*) as n from bd.found_details where contact_id = %s",
                         (MARISA,)).fetchone()["n"] == 0
    assert len(runs(bd_db, RORY)) == 1, "nobody else's search goes with her"


# ── the switch ───────────────────────────────────────────────────────────────────────────────────
def test_with_the_switch_off_the_routes_refuse_and_the_contact_carries_no_find(on, bd_as_user, bd_db, monkeypatch):
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", False)
    avery = bd_as_user(AVERY)
    # The switch's own refusal comes first, for every role, a BD manager's start too.
    for who in ROLES:
        body = refused(bd_as_user(who).post(url(MARISA)), 409, find_email.OFF)
        assert body["fields"] == {"find_email": find_email.OFF}
    refused(avery.get(url(MARISA)), 409, find_email.OFF)
    assert ok(avery.get("/api/bd/contacts/%d" % MARISA))["find_email"] is None
    assert runs(bd_db, MARISA) == []


def test_with_the_switch_off_the_worker_searches_nothing(on, bd_as_user, bd_db, monkeypatch):
    queued_search(MARISA)
    claude = FakeClaude(GOOD)
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", False)
    assert tick(claude) == [] and claude.calls == []
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_ENABLED", False)
    assert tick(claude) == [] and claude.calls == []
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    monkeypatch.setattr(find_email_worker, "_RUNNER", None)
    assert find_email_worker.Worker().tick() == []
    assert runs(bd_db, MARISA)[0]["state"] == "queued"


def test_the_worker_never_starts_a_thread_under_pytest():
    assert find_email_worker.ensure_started() is False
    assert find_email_worker.current() is None
