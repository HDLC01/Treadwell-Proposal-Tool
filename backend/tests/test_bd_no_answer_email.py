"""The No-answer email at a BD account (#990, spec #988: BD auto email 2/7), at the HTTP seam: the real app,
a real Postgres, Google faked (test_bd_gmail_api.py's FakeGoogle behind bd/gmail.py) and Claude a stand-in
runner (bd/gmail_drafts.set_runner), the business day pinned (the fixture seed's Wed 2026-11-04) and release
day pinned (settings.no_answer_tries_from, written by each test).

    POST  /api/bd/contacts/{id}/interactions   answers `no_answer_email` (null, or the company's email)
    PATCH /api/bd/interactions/{id}            the same
    GET   /api/bd/week                         each WeekRow has `tries` and `no_answer_email`
    POST  /api/bd/no-answer-emails/preview     Claude's words, for the contact's owner only
    POST  /api/bd/no-answer-emails             saved in the owner's Gmail drafts, never sent

The fixture seed (bd/ops/fixture_seed.py): 1 Avery Quill (salesperson), 2 Blair Fenn (salesperson), 3 Casey
Moret (assistant), 4 Devon Hale (manager), 5 Emery Stoll (admin). 21 Dana Whitlow is the only person at
Prairie Ridge Builders LLC (company 10), a BD contact of Avery's, dana.whitlow@prairieridge.example.com, notes
"Prefers a call before nine."; her answered call 101 (Oct 20) and voicemail 102 (Mon Nov 2). Avery's Friday
batch 201 holds 301 (Kaw Valley Cold Storage, a Maintenance account, open), 302 (Prairie Ridge, open) and 303
(Cedar Creek, done): 1 of 3 done. Priya's call 104 at Cedar Creek is an INCOMING call nobody answered (the
telephony's, Nov 3). Everything is made up.

Release day is Tue 2026-11-03 unless a test says otherwise, so Dana's voicemail of Nov 2 does not count.
"""
from __future__ import annotations

import base64
import email

import pytest

from bd import gmail
from bd import gmail_drafts as gd
from bd import no_answer as na
from test_bd_gmail_api import (DANA_EMAIL, GMAIL_ADDRESS, REFRESH, FakeClaude, claude, connect,  # noqa: F401
                               google, ok, on, refused)
from test_bd_serialize import NO_ANSWER_SPEC, check_shape
from test_bd_unconfirmed_values import confirm_url, filled

AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5
DANA, PRIYA, HAL = 21, 25, 30
PRAIRIE, KAW_VALLEY = 10, 17
PRAIRIE_NAME = "Prairie Ridge Builders LLC"
PRAIRIE_ROW = 302
AVERY_REF = {"id": AVERY, "name": "Avery Quill"}
PREVIEW = "/api/bd/no-answer-emails/preview"
SAVE = "/api/bd/no-answer-emails"
WORDS = {"subject": "Sorry I missed you", "body": "Hi Dana,\n\nI tried to reach you today. Happy to talk when it suits you."}
NO_ANSWER_REPLY = {"subject": "Sorry I missed you",
                   "body": "Hi Dana,\n\nI tried to reach you today. Happy to talk when it suits you."}
TRANSCRIPT = "Ring ring. The gate code is 4471."
OFF = "GMAIL_OFF"                       # NoAnswer.blocked with no BD_GMAIL_* on the server (#991)
# What blocks the email after each Gmail failure (#991): Google down leaves Avery connected; ended ends it.
AFTER_FAILURE = {"down": None, "not_connected": "GMAIL_NOT_CONNECTED", "ended": "GMAIL_ENDED"}


@pytest.fixture
def released(bd_seeded, bd_db):
    return release(bd_db, "2026-11-03")


def release(bd_db, day):
    """Release day (what migration 031 writes on the day it runs), pinned by the test."""
    bd_db.execute("insert into bd.settings (key, value) values ('no_answer_tries_from', to_jsonb(%s::text))"
                  " on conflict (key) do update set value = excluded.value", (day,))
    return day


def log(client, cid=DANA, kind="call", outcome="no_answer", **kw):
    body = {"kind": kind}
    if outcome is not None:
        body["outcome"] = outcome
    body.update(kw)
    return ok(client.post("/api/bd/contacts/%d/interactions" % cid, json=body))


def due_email(iid, **kw):
    """Dana's No-answer email, as Avery sees it. `blocked` (#991) is null only when it can be saved (Gmail set
    up and Avery's connected): a test with no `on` has Gmail drafts off on the server (OFF)."""
    out = {"id": iid, "company_id": PRAIRIE, "contact_id": DANA,
           "to": {"name": "Dana Whitlow", "email": DANA_EMAIL}, "owner": AVERY_REF,
           "tries": 1, "needed": 1, "state": "due", "kind": None, "blocked": None, "shown": False, "for_me": True}
    out.update(kw)
    return out


def week(client, query=""):
    return ok(client.get("/api/bd/week" + query))["week"]


def row(w, company_id):
    return next(r for r in w["rows"] if r["company"]["id"] == company_id)


def jo(bd_db):
    """A second person at Prairie Ridge, Blair's: Jo Ferris."""
    return bd_db.execute("insert into bd.contacts (company_id, name, email, phone, category, owner_id, source)"
                         " values (%s, 'Jo Ferris', 'jo.ferris@prairieridge.example.com', '913-555-0131', 'bd', %s,"
                         " 'manual') returning id", (PRAIRIE, BLAIR)).fetchone()["id"]


def shown(bd_db, iid):
    r = bd_db.execute("select shown_at from bd.no_answer_emails where company_id = %s and try_interaction_id = %s",
                      (PRAIRIE, iid)).fetchone()
    return r["shown_at"] if r else None


def saved_rows(bd_db):
    return bd_db.execute("select * from bd.no_answer_emails where saved_at is not null order by id").fetchall()


def count(bd_db, sql, *args):
    return bd_db.execute(sql, args).fetchone()["n"]


# ── 1. a missed call makes the email due, for the contact's owner ────────────────────────────────────
@pytest.mark.parametrize("kind, outcome", [("call", "no_answer"), ("voicemail", None), ("call", "voicemail")])
def test_a_call_nobody_answered_or_a_voicemail_we_left_makes_the_email_due_for_the_owner(released, bd_as_user,
                                                                                       kind, outcome):
    avery = bd_as_user(AVERY)
    got = log(avery, kind=kind, outcome=outcome)
    assert got["no_answer_email"] == due_email(got["interaction"]["id"], blocked=OFF)
    # The week's row for the account shows the tries and the same email, and stays open: nothing logged
    # takes a row off.
    w = week(avery)
    r = row(w, PRAIRIE)
    assert r["id"] == PRAIRIE_ROW and r["status"] == "open"
    assert r["tries"] == {"count": 1, "needed": 1}
    assert r["no_answer_email"] == due_email(got["interaction"]["id"], blocked=OFF)
    check_shape(r["no_answer_email"], NO_ANSWER_SPEC)
    assert (w["done_count"], w["total"]) == (1, 3)


@pytest.mark.parametrize("who, query", [(EMERY, "?owner=1"), (DEVON, "?owner=1")])
def test_anyone_else_looking_at_averys_week_sees_the_email_as_avery_s(released, bd_as_user, who, query):
    iid = log(bd_as_user(AVERY))["interaction"]["id"]
    assert row(week(bd_as_user(who), query), PRAIRIE)["no_answer_email"] == due_email(iid, for_me=False, blocked=None)


def test_an_admin_logging_a_try_on_averys_contact_gets_no_email_of_their_own(released, bd_as_user):
    """The email is always the contact owner's, whoever logged the try (answer 15)."""
    got = log(bd_as_user(EMERY))
    assert got["no_answer_email"] == due_email(got["interaction"]["id"], for_me=False, blocked=None)
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["no_answer_email"]["for_me"] is True


def test_a_try_to_anyone_at_the_company_counts_and_the_email_is_that_persons_owners(released, bd_as_user, bd_db):
    """Jo is Blair's, at Avery's Prairie Ridge: the try to Jo reached the count, so it is Blair's email, To Jo."""
    jid = jo(bd_db)
    got = log(bd_as_user(AVERY), cid=jid)
    assert got["no_answer_email"] == due_email(got["interaction"]["id"], contact_id=jid, for_me=False, blocked=None,
                                               to={"name": "Jo Ferris", "email": "jo.ferris@prairieridge.example.com"},
                                               owner={"id": BLAIR, "name": "Blair Fenn"})
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["no_answer_email"]["owner"]["id"] == BLAIR


def test_more_tries_keep_the_first_one_that_reached_the_count(released, bd_as_user):
    avery = bd_as_user(AVERY)
    first = log(avery)["interaction"]["id"]
    got = log(avery, kind="voicemail", outcome=None)
    assert got["no_answer_email"] == due_email(first, tries=2, blocked=OFF)
    assert row(week(avery), PRAIRIE)["tries"] == {"count": 2, "needed": 1}


def test_a_row_with_nothing_to_count_shows_no_tries_and_no_email(released, bd_as_user):
    w = week(bd_as_user(AVERY))
    assert row(w, PRAIRIE)["tries"] == {"count": 0, "needed": 1}
    assert row(w, PRAIRIE)["no_answer_email"] is None


# ── 2. what never counts, and what sets the count back to 0 ─────────────────────────────────────────
def test_a_note_never_counts(released, bd_as_user):
    got = log(bd_as_user(AVERY), kind="note", outcome=None, summary="Gate code is on the fridge.")
    assert got["no_answer_email"] is None
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["tries"] == {"count": 0, "needed": 1}


def test_an_assistants_note_never_counts(released, bd_as_user):
    got = log(bd_as_user(CASEY), kind="note", outcome=None, summary="Looked up the address.")
    assert got["no_answer_email"] is None


def test_an_entry_dated_before_release_day_never_counts(bd_seeded, bd_as_user, bd_db):
    release(bd_db, "2026-11-04")
    got = log(bd_as_user(AVERY), occurred_at="2026-11-03T10:00:00-06:00")
    assert got["no_answer_email"] is None
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["tries"] == {"count": 0, "needed": 1}


def test_release_day_on_or_before_an_entry_lets_it_count(bd_seeded, bd_as_user, bd_db):
    """Dana's voicemail 102 of Mon Nov 2 counts once release day is Nov 2: nothing new is logged."""
    release(bd_db, "2026-11-02")
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["no_answer_email"] == due_email(102, blocked=OFF)


def test_with_no_release_day_on_the_database_nothing_counts(bd_seeded, bd_as_user):
    """No settings row (a database 031 has not reached, or a fresh cut-over copy): the email stays asleep."""
    assert log(bd_as_user(AVERY))["no_answer_email"] is None
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["tries"] == {"count": 0, "needed": 1}


def test_a_call_they_made_to_us_is_not_a_try(released, bd_as_user):
    """An incoming call nobody picked up (Priya's call 104, direction in) is not something we did to reach them."""
    w = week(bd_as_user(AVERY))
    assert row(w, 14)["tries"] == {"count": 0, "needed": 1} and row(w, 14)["no_answer_email"] is None


def test_an_email_or_text_we_sent_is_not_a_try_yet(released, bd_as_user):
    """#992 adds emails and texts logged as "I sent it"; this ticket counts calls and voicemails only."""
    avery = bd_as_user(AVERY)
    assert log(avery, kind="email", outcome=None, direction="out")["no_answer_email"] is None
    assert log(avery, kind="sms", outcome=None, direction="out")["no_answer_email"] is None


@pytest.mark.parametrize("kind, outcome, direction", [
    ("call", "answered", None), ("call", "meeting_set", None), ("meeting", None, None), ("hosted", None, None),
    ("email", None, "in"), ("sms", None, "in"),
])
def test_a_real_conversation_sets_the_count_back_to_0_and_leaves_the_row_open(released, bd_as_user, kind, outcome,
                                                                              direction):
    avery = bd_as_user(AVERY)
    log(avery)
    kw = {"direction": direction} if direction else {}
    got = log(avery, kind=kind, outcome=outcome, **kw)
    assert got["no_answer_email"] is None
    r = row(week(avery), PRAIRIE)
    assert r["tries"] == {"count": 0, "needed": 1} and r["no_answer_email"] is None
    assert r["status"] == "open", "a reply never takes the row off: only Done does"


def test_a_real_conversation_with_anyone_at_the_company_sets_it_back(released, bd_as_user, bd_db):
    jid = jo(bd_db)
    log(bd_as_user(AVERY))
    assert log(bd_as_user(BLAIR), cid=jid, kind="call", outcome="answered")["no_answer_email"] is None
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["tries"] == {"count": 0, "needed": 1}


def test_a_voicemail_they_left_us_is_not_a_real_conversation(released, bd_as_user):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    got = log(avery, kind="voicemail", outcome=None, direction="in")
    assert got["no_answer_email"]["id"] == iid and got["no_answer_email"]["state"] == "due"


def test_a_maintenance_account_has_no_email_yet(released, bd_as_user):
    """#994 brings Maintenance accounts (2 tries); until then this ticket is BD accounts only."""
    avery = bd_as_user(AVERY)
    assert log(avery, cid=HAL)["no_answer_email"] is None
    r = row(week(avery), KAW_VALLEY)
    assert r["tries"] is None and r["no_answer_email"] is None


def test_an_archived_account_has_no_email_due(on, released, bd_as_user):
    avery = bd_as_user(AVERY)
    log(avery)
    ok(avery.post("/api/bd/contacts/accounts/10/archive", json={"archived": True}))
    assert na_state(avery) is None
    restore = "Restore %s first." % PRAIRIE_NAME
    refused(avery.post(PREVIEW, json={"contact_id": DANA}), 409, restore)
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, restore)


def test_after_a_restore_only_tries_from_the_restore_day_count(on, released, bd_as_user):
    """Restored from archive on Wed 11-04 (#1018): Tuesday's miss, before it was archived, no longer counts."""
    avery = bd_as_user(AVERY)
    log(avery, occurred_at="2026-11-03T15:00:00-06:00")
    ok(avery.post("/api/bd/contacts/accounts/10/archive", json={"archived": True}))
    ok(avery.post("/api/bd/contacts/accounts/10/archive", json={"archived": False}))
    assert na_state(avery) is None
    r = row(week(avery), PRAIRIE)
    assert r["tries"] == {"count": 0, "needed": 1} and r["no_answer_email"] is None
    iid = log(avery)["interaction"]["id"]
    assert na_state(avery) == due_email(iid, blocked="GMAIL_NOT_CONNECTED")


def test_patch_answers_the_email_too(released, bd_as_user):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    got = ok(avery.patch("/api/bd/interactions/%d" % iid, json={"outcome": "answered"}))
    assert got["no_answer_email"] is None
    got = ok(avery.patch("/api/bd/interactions/%d" % iid, json={"outcome": "no_answer"}))
    assert got["no_answer_email"] == due_email(iid, blocked=OFF)


# ── 3. the preview: Claude's words, for the owner only ──────────────────────────────────────────────
def test_the_preview_writes_the_no_answer_email_for_the_owner_and_saves_only_the_shown_mark(on, released, bd_as_user,
                                                                                           bd_db):
    on["claude"].answer = NO_ANSWER_REPLY
    avery = bd_as_user(AVERY)
    iid = log(avery, summary="", transcript=TRANSCRIPT)["interaction"]["id"]
    events = count(bd_db, "select count(*) as n from bd.events")
    got = ok(avery.post(PREVIEW, json={"contact_id": DANA}))
    assert got["email"] == {"id": iid, "contact_id": DANA, "to": DANA_EMAIL, "subject": NO_ANSWER_REPLY["subject"],
                            "body": NO_ANSWER_REPLY["body"]}
    call = on["claude"].calls[0]
    assert call["prompt"] == na.NO_ANSWER_PROMPT
    assert "I tried to reach you today" in call["prompt"] and "never thank" in call["prompt"].lower()
    assert "Dana Whitlow, Prairie Ridge Builders LLC" in call["input"] and "Prefers a call before nine." in call["input"]
    assert "a call nobody answered" in call["input"], "this round's tries are there, even with no words"
    assert "Talked through the spring floor schedule." in call["input"], "the last few logged entries"
    assert TRANSCRIPT not in call["input"], "never a transcript"
    assert on["google"].seen == [], "Gmail is not asked to preview"
    assert count(bd_db, "select count(*) as n from bd.events") == events
    first = shown(bd_db, iid)
    assert first is not None and saved_rows(bd_db) == []
    ok(avery.post(PREVIEW, json={"contact_id": DANA}))
    assert shown(bd_db, iid) == first, "shown once: the first time is kept"


@pytest.mark.parametrize("who", [EMERY, BLAIR])
def test_anyone_but_the_owner_is_told_whose_email_it_is(on, released, bd_as_user, who):
    log(bd_as_user(AVERY))
    refused(bd_as_user(who).post(PREVIEW, json={"contact_id": DANA}), 403, na.NOT_YOURS % "Avery")
    refused(bd_as_user(who).post(SAVE, json=dict(WORDS, contact_id=DANA)), 403, na.NOT_YOURS % "Avery")
    assert on["claude"].calls == [] and on["google"].seen == []


def test_the_403_words(on, released):
    assert na.NOT_YOURS % "Avery" == "This email is Avery's to write. It goes out from their Gmail."


@pytest.mark.parametrize("who", [CASEY, DEVON])
def test_roles_that_cannot_send_are_refused_at_the_door(on, released, bd_as_user, who):
    log(bd_as_user(AVERY))
    assert bd_as_user(who).post(PREVIEW, json={"contact_id": DANA}).status_code == 403
    assert bd_as_user(who).post(SAVE, json=dict(WORDS, contact_id=DANA)).status_code == 403


def test_nothing_due_is_a_409(on, released, bd_as_user):
    avery = bd_as_user(AVERY)
    refused(avery.post(PREVIEW, json={"contact_id": DANA}), 409, na.NOTHING_DUE)
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, na.NOTHING_DUE)
    assert na.NOTHING_DUE == "There is no email to write for this company right now."
    assert on["claude"].calls == []


@pytest.mark.parametrize("body, status", [({}, 400), ({"contact_id": "x"}, 400), ({"contact_id": 999999}, 404)])
def test_the_contact_must_be_named(on, released, bd_as_user, body, status):
    assert bd_as_user(AVERY).post(PREVIEW, json=body).status_code == status


def test_claude_failing_is_a_plain_503_and_the_owner_can_write_it_himself(on, released, bd_as_user, bd_client):
    avery = bd_as_user(AVERY)
    log(avery)
    on["claude"].answer = RuntimeError("the CLI died")
    refused(avery.post(PREVIEW, json={"contact_id": DANA}), 503, gd.CLAUDE_FAILED)
    connect(bd_client, avery)
    assert ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))["draft"]["to"] == DANA_EMAIL


def test_no_claude_on_the_server_is_a_plain_503(on, released, bd_as_user, monkeypatch):
    log(bd_as_user(AVERY))
    gd.set_runner(None)
    from bd import call_summary_worker
    monkeypatch.setattr(call_summary_worker, "runner", lambda: None)
    refused(bd_as_user(AVERY).post(PREVIEW, json={"contact_id": DANA}), 503, gd.CLAUDE_MISSING)


def test_ten_previews_a_minute_per_person_shared_with_the_other_drafts(on, released, bd_as_user):
    avery = bd_as_user(AVERY)
    log(avery)
    for _ in range(gd.PREVIEWS_PER_MINUTE - 1):
        ok(avery.post(PREVIEW, json={"contact_id": DANA}))
    ok(avery.post("/api/bd/contacts/%d/gmail-draft/preview" % DANA))
    refused(avery.post(PREVIEW, json={"contact_id": DANA}), 429, gd.TOO_MANY)


def test_with_gmail_off_both_say_so(released, bd_as_user, google, claude):  # noqa: F811
    log(bd_as_user(AVERY))
    refused(bd_as_user(AVERY).post(PREVIEW, json={"contact_id": DANA}), 409, gd.OFF)
    refused(bd_as_user(AVERY).post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, gd.OFF)
    assert claude.calls == [] and google.seen == []


@pytest.mark.parametrize("value, words", [(None, gd.NO_EMAIL), ("dana at prairieridge", gd.BAD_EMAIL)])
def test_an_address_that_cannot_take_the_email(on, released, bd_as_user, bd_client, bd_db, value, words):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    bd_db.execute("update bd.contacts set email = %s where id = %s", (value, DANA))
    assert refused(avery.post(PREVIEW, json={"contact_id": DANA}), 409, words)["fields"] == {"to": words}
    assert refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, words)["fields"] == {"to": words}
    assert on["claude"].calls == [] and saved_rows(bd_db) == []


def test_an_unconfirmed_email_waits_until_it_is_confirmed(on, released, bd_as_user, bd_client, bd_db):
    """#1068: no draft goes To an address the Nightly search filled in until a person confirms it. Read at each
    request, so one confirmed between the preview and the save is allowed at the save."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    did = filled(bd_db, DANA, "email", DANA_EMAIL)
    on["google"].seen.clear()
    assert refused(avery.post(PREVIEW, json={"contact_id": DANA}), 409, gd.CONFIRM_FIRST)["fields"] == {
        "to": gd.CONFIRM_FIRST}
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, gd.CONFIRM_FIRST)
    assert on["claude"].calls == [] and on["google"].seen == []
    ok(avery.post(confirm_url(DANA, did)))
    assert ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))["draft"]["to"] == DANA_EMAIL


# ── 4. the save: in the owner's Gmail, never sent, the row left open ───────────────────────────────
def test_the_save_puts_it_in_the_owners_gmail_leaves_the_row_open_and_starts_the_count_again(on, released, bd_as_user,
                                                                                            bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].seen.clear()
    iid = log(avery)["interaction"]["id"]
    before_contact = bd_db.execute("select * from bd.contacts_summary where id = %s", (DANA,)).fetchone()
    interactions = count(bd_db, "select count(*) as n from bd.interactions")
    got = ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    assert got["draft"] == {"id": "r-5571", "contact_id": DANA, "from": GMAIL_ADDRESS, "to": DANA_EMAIL,
                            "subject": WORDS["subject"],
                            "gmail_url": "https://mail.google.com/mail/?authuser=avery.quill@example.com"
                                         "#drafts?compose=18c2f3a9b7d4e1f0"}
    assert got["event"]["action"] == "no_answer_email_drafted" and got["event"]["by"] == AVERY_REF
    assert got["event"]["at"].startswith("2026-11-04T")
    # The row stays open, for the Saved view's Mark <Company> Done.
    assert got["row"] == {"task_id": PRAIRIE_ROW, "status": "open", "company": {"id": PRAIRIE, "name": PRAIRIE_NAME}}
    # Exactly a fresh access token, the signature READ, a new draft. Never a send (the google fixture checks).
    assert on["google"].calls() == [("POST", gmail.TOKEN_URL), ("GET", gmail.SEND_AS_URL), ("POST", gmail.DRAFTS_URL)]
    msg = email.message_from_bytes(base64.urlsafe_b64decode(on["google"].draft_body["message"]["raw"]))
    assert msg["To"] == "Dana Whitlow <%s>" % DANA_EMAIL and msg["From"] == "Avery Quill <%s>" % GMAIL_ADDRESS
    assert msg["Subject"] == WORDS["subject"] and msg["In-Reply-To"] is None
    text = msg.get_payload()[0].get_payload(decode=True).decode()
    assert text.startswith(WORDS["body"]) and "-- \nAvery Quill" in text
    # The history: "No-answer email drafted", by Avery. Never an interaction, never a touch, never pace.
    items = ok(avery.get("/api/bd/contacts/%d/interactions" % DANA))["items"]
    assert items[0]["type"] == "event" and items[0]["event"] == {
        "action": "no_answer_email_drafted", "by": AVERY_REF, "detail": None}
    assert count(bd_db, "select count(*) as n from bd.interactions") == interactions
    assert bd_db.execute("select * from bd.contacts_summary where id = %s", (DANA,)).fetchone() == before_contact
    # Kept: who saved it, when, the try that reached the count, Gmail's id.
    (r,) = saved_rows(bd_db)
    assert (r["company_id"], r["contact_id"], r["owner_id"], r["kind"], r["try_interaction_id"], r["saved_by"],
            r["gmail_draft_id"], str(r["week_start"])) == (PRAIRIE, DANA, AVERY, "no_answer", iid, AVERY, "r-5571",
                                                          "2026-11-02")
    # The row stays open and "N of 10 done" does not move; the count starts again from 0.
    w = week(avery)
    pr = row(w, PRAIRIE)
    assert pr["status"] == "open" and (w["done_count"], w["total"]) == (1, 3)
    assert pr["tries"] == {"count": 0, "needed": 1}
    assert pr["no_answer_email"] == due_email(iid, tries=0, state="saved", kind="no_answer")


def test_mark_company_done_after_the_save_marks_the_row_done_and_only_it_does(on, released, bd_as_user, bd_client):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    task = ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))["row"]["task_id"]
    assert row(week(avery), PRAIRIE)["status"] == "open"
    done = ok(avery.post("/api/bd/tasks/%d/done" % task))
    assert done["task"]["status"] == "done" and done["task"]["done_by_name"] == "Avery Quill"
    assert (done["done_count"], done["total"]) == (2, 3)


def test_the_save_checks_again_that_the_email_is_still_due(on, released, bd_as_user, bd_client, bd_db):
    """Dana called back while the pop-up was open: nothing is due any more, and nothing reaches Gmail."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].seen.clear()
    iid = log(avery)["interaction"]["id"]
    ok(avery.post(PREVIEW, json={"contact_id": DANA}))
    log(avery, kind="email", outcome=None, direction="in")
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, na.NOTHING_DUE)
    # The try changed to Talked, or deleted, is the same.
    bd_db.execute("delete from bd.interactions where kind = 'email' and contact_id = %s", (DANA,))
    ok(avery.patch("/api/bd/interactions/%d" % iid, json={"outcome": "answered"}))
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, na.NOTHING_DUE)
    assert on["google"].seen == [] and saved_rows(bd_db) == []


def test_a_second_tab_gets_already_saved_and_no_second_gmail_draft(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    on["google"].seen.clear()
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, na.ALREADY_SAVED)
    assert na.ALREADY_SAVED == "This email is already saved."
    assert [u for _m, u in on["google"].calls()].count(gmail.DRAFTS_URL) == 1
    assert len(saved_rows(bd_db)) == 1


def test_the_week_is_claimed_before_gmail_is_asked(on, released, bd_as_user, bd_client, monkeypatch):
    """A second tab's save that arrives while the first is still at Google is refused, not a second draft."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    inner = {}
    real = gd._make_draft

    def slow_google(user, to, subject, body, link=None):
        try:
            na.save(user, DANA, WORDS["subject"], WORDS["body"])
        except Exception as exc:  # noqa: BLE001
            inner["error"] = exc
        return real(user, to, subject, body, link)

    monkeypatch.setattr(gd, "_make_draft", slow_google)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    assert getattr(inner["error"], "status", None) == 409 and inner["error"].message == na.ALREADY_SAVED


@pytest.mark.parametrize("problem", ["down", "not_connected", "ended"])
def test_a_gmail_failure_gives_the_claim_back(on, released, bd_as_user, bd_client, bd_db, problem):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    if problem != "not_connected":
        connect(bd_client, avery)
    if problem == "down":
        on["google"].drafts_status = 500
        refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 503, gd.GMAIL_DOWN)
    elif problem == "ended":
        on["google"].revoked.add(REFRESH)
        assert refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, gd.ENDED)["fields"] == {
            "gmail": gd.ENDED}
    else:
        assert refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, gd.CONNECT_FIRST)["fields"] == {
            "gmail": gd.CONNECT_FIRST}
    assert saved_rows(bd_db) == []
    assert row(week(avery), PRAIRIE)["no_answer_email"] == due_email(iid, blocked=AFTER_FAILURE[problem])
    assert count(bd_db, "select count(*) as n from bd.events where kind = 'no_answer_email_drafted'") == 0


def test_after_gmail_was_down_a_retry_saves(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    on["google"].drafts_status = 500
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 503, gd.GMAIL_DOWN)
    on["google"].drafts_status = 200
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    assert len(saved_rows(bd_db)) == 1


def test_the_save_checks_the_subject_and_body(on, released, bd_as_user):
    log(bd_as_user(AVERY))
    got = refused(bd_as_user(AVERY).post(SAVE, json={"contact_id": DANA, "subject": " ", "body": ""}), 400,
                  "Some fields need fixing.")
    assert got["fields"] == {"subject": "Type a subject.", "body": "Type the email."}


def test_after_the_save_a_new_try_that_week_waits_for_next_monday(on, released, bd_as_user, bd_client, bd_today):
    """One email per company a week: a later try's email is `next_week` until Monday, then due with no new try."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    again = log(avery)
    assert again["no_answer_email"] == due_email(again["interaction"]["id"], state="next_week")
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, na.WEEK_USED)
    assert na.WEEK_USED == "This company already had its email this week."
    bd_today("2026-11-09")
    assert na_state(avery) == due_email(again["interaction"]["id"])
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))


def test_a_try_logged_before_the_save_never_starts_a_new_round_even_when_it_is_dated_later_today(
        on, released, bd_as_user, bd_client, bd_today):
    """A try can be dated any time today, so one dated late tonight is still before the save that answered
    it: it never counts again, this week or next, and the company is never stuck on an email it cannot save."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    late = log(avery, occurred_at="2026-11-04T23:58:00-06:00")["interaction"]["id"]
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    r = row(week(avery), PRAIRIE)
    assert r["tries"] == {"count": 0, "needed": 1}
    assert r["no_answer_email"] == due_email(late, tries=0, state="saved", kind="no_answer")
    bd_today("2026-11-09")
    assert na_state(avery) is None
    again = log(avery)["interaction"]["id"]
    assert na_state(avery) == due_email(again)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))


def test_a_try_logged_before_the_save_and_dated_after_it_does_not_count_either(on, released, bd_as_user, bd_client):
    """Two misses logged before the save: the save answered both, whatever times they carry."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    first = log(avery)["interaction"]["id"]
    log(avery, occurred_at="2026-11-04T23:59:00-06:00")
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    assert row(week(avery), PRAIRIE)["no_answer_email"] == due_email(first, tries=0, state="saved", kind="no_answer")


def test_a_try_back_dated_to_before_the_save_does_not_start_a_new_round(on, released, bd_as_user, bd_client):
    """Yesterday's missed call logged after today's save: the email already said we tried."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    first = log(avery)["interaction"]["id"]
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    log(avery, occurred_at="2026-11-03T15:00:00-06:00")
    assert na_state(avery) == due_email(first, tries=0, state="saved", kind="no_answer")


def stale_claim(bd_db, iid, minutes):
    """A save that claimed the week `minutes` ago and never heard back from Google (the worker died)."""
    bd_db.execute("insert into bd.no_answer_emails (company_id, contact_id, owner_id, try_interaction_id, week_start,"
                  " saved_at, saved_by) values (%s, %s, %s, %s, '2026-11-02', bd_now() - make_interval(mins => %s),"
                  " %s)", (PRAIRIE, DANA, AVERY, iid, minutes, AVERY))


def waiting_claim(bd_db, iid):
    """Another tab's save, a moment after the try was logged, still waiting on Google."""
    bd_db.execute("insert into bd.no_answer_emails (company_id, contact_id, owner_id, try_interaction_id, week_start,"
                  " saved_at, saved_by) select %s, %s, %s, id, '2026-11-02', created_at + interval '1 second', %s"
                  " from bd.interactions where id = %s", (PRAIRIE, DANA, AVERY, AVERY, iid))


def test_a_claim_gmail_never_answered_is_given_back_after_ten_minutes(on, released, bd_as_user, bd_client, bd_db):
    """The CRM never says "saved" for an email that never reached Gmail: an old claim with no Gmail draft is
    not a save, and the owner can save the email again."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    iid = log(avery)["interaction"]["id"]
    stale_claim(bd_db, iid, na.CLAIM_GIVEN_BACK_AFTER_MIN + 1)
    r = row(week(avery), PRAIRIE)
    assert r["tries"] == {"count": 1, "needed": 1} and r["no_answer_email"] == due_email(iid)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    (saved,) = saved_rows(bd_db)
    assert (saved["try_interaction_id"], saved["gmail_draft_id"]) == (iid, "r-5571")


def test_another_tabs_save_still_waiting_on_gmail_is_not_given_back(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    iid = log(avery)["interaction"]["id"]
    waiting_claim(bd_db, iid)
    assert na_state(avery) == due_email(iid, tries=0, state="saved", kind="no_answer")
    on["google"].seen.clear()
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, na.ALREADY_SAVED)
    assert on["google"].seen == []


def test_a_claim_gmail_never_answered_does_not_use_up_the_week(on, released, bd_as_user, bd_client, bd_db):
    """A stale claim on an older try that week does not block the save of the email due now."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    old = log(avery)["interaction"]["id"]
    stale_claim(bd_db, old - 1000, na.CLAIM_GIVEN_BACK_AFTER_MIN + 1)
    assert na_state(avery) == due_email(old)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    assert [r["try_interaction_id"] for r in saved_rows(bd_db)] == [old]


def na_state(client):
    """Dana's company's email as the interactions route would answer it now (a note never counts)."""
    return log(client, kind="note", outcome=None, summary="Checking the state.")["no_answer_email"]


# ── 5. Done and Not this week still take the row off by hand ───────────────────────────────────────
@pytest.mark.parametrize("button, status", [("done", "done"), ("snooze", "snoozed")])
def test_done_and_not_this_week_still_work_while_an_email_is_due(released, bd_as_user, button, status):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    body = {"return_week": "1_week"} if button == "snooze" else {}
    assert ok(avery.post("/api/bd/tasks/%d/%s" % (PRAIRIE_ROW, button), json=body))["task"]["status"] == status
    r = row(week(avery), PRAIRIE)
    assert r["status"] == status and r["no_answer_email"] == due_email(iid, blocked=OFF), "the email stays due"
