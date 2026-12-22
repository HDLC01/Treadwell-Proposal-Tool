"""Our own emails and texts, and the other two kinds of round's email (#992, spec #988: BD auto email 4/7), at the
HTTP seam: the real app, a real Postgres, Google faked (test_bd_gmail_api.py's FakeGoogle behind bd/gmail.py) and
Claude a stand-in runner, the business day pinned (the fixture seed's Wed 2026-11-04) and release day pinned to
Tue 2026-11-03 (test_bd_no_answer_email.py's `released`).

    POST  /api/bd/contacts/{id}/interactions   an email or text logged as "I sent it" is an Unanswered try; an
                                               "I sent it" email that reaches the count is the round's email
                                               (kind own_email): no email is due and the row stays open
    PATCH / DELETE /api/bd/interactions/{id}   worked out on read: changing that entry undoes the round's email
    GET   /api/bd/contacts/{id}                `tries` and `no_answer_email` for the contact's company
    POST  /api/bd/contacts/{id}/gmail-draft    the header's Draft email, saved by the email's owner while one is
                                               due, is the round's email (kind header_draft) and claims the week
    POST  /api/bd/interactions/{id}/gmail-draft the thank-you Follow-up email draft never touches the count

The fixture seed: 1 Avery Quill (salesperson), 2 Blair Fenn (salesperson), 3 Casey Moret (assistant), 5 Emery Stoll
(admin). 21 Dana Whitlow is Avery's, the only person at Prairie Ridge Builders LLC (company 10, a BD account);
Avery's row 302 is open, and Avery's week is 1 of 3 done. jo() adds Jo Ferris there, Blair's. Everything is made up.
"""
from __future__ import annotations

import pytest

from bd import gmail
from bd import gmail_drafts as gd
from bd import no_answer as na
from test_bd_gmail_api import (DANA_EMAIL, REFRESH, FakeClaude, claude, connect, google, ok, on,  # noqa: F401
                               refused)
from test_bd_no_answer_email import (AVERY, AVERY_REF, BLAIR, CASEY, DANA, EMERY, PRAIRIE, PRAIRIE_ROW, PREVIEW,
                                     SAVE, WORDS, count, due_email, jo, log, na_state, released, row,  # noqa: F401
                                     saved_rows, week)
from test_bd_serialize import NO_ANSWER_SPEC, check_shape

JO_TO = {"name": "Jo Ferris", "email": "jo.ferris@prairieridge.example.com"}
BLAIR_REF = {"id": BLAIR, "name": "Blair Fenn"}
HEADER = "/api/bd/contacts/%d/gmail-draft"
HEADER_WORDS = {"subject": "Checking in", "body": "Hi Dana,\n\nChecking in about the warehouse floor."}


def sent(client, cid=DANA, kind="email", **kw):
    """An email (or text) logged as "I sent it"."""
    return log(client, cid=cid, kind=kind, outcome=None, direction="out", **kw)


def own_email(iid, **kw):
    """The round's email when an "I sent it" email reached the count: nothing due, the row open."""
    return due_email(iid, tries=0, state="saved", kind="own_email", **kw)


def contact(client, cid=DANA):
    return ok(client.get("/api/bd/contacts/%d" % cid))


def header_save(client, cid=DANA, words=HEADER_WORDS):
    return ok(client.post(HEADER % cid, json=dict(words, interaction_id=None)))


# ── 1. the contact page answers the count and the email ─────────────────────────────────────────────
def test_the_contacts_get_answers_the_tries_and_the_email_of_the_contacts_company(released, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    got = contact(avery)
    assert got["tries"] == {"count": 0, "needed": 1} and got["no_answer_email"] is None
    iid = log(avery)["interaction"]["id"]
    got = contact(avery)
    assert got["tries"] == {"count": 1, "needed": 1}
    assert got["no_answer_email"] == due_email(iid, blocked="GMAIL_OFF")
    check_shape(got["no_answer_email"], NO_ANSWER_SPEC)
    # Jo, at the same company, shows the company's email too: it is To Dana.
    assert contact(avery, jo(bd_db))["no_answer_email"]["contact_id"] == DANA


def test_an_admin_logging_on_averys_contact_leaves_the_email_averys_and_an_assistant_sees_whose(released, bd_as_user):
    """The admin's own answer is not for_me (no pop-up, no button for them); Avery's contact and row show it as
    his; the assistant sees whose it is and gets no button (for_me false, blocked null)."""
    got = log(bd_as_user(EMERY))
    iid = got["interaction"]["id"]
    assert got["no_answer_email"] == due_email(iid, for_me=False, blocked=None)
    assert contact(bd_as_user(AVERY))["no_answer_email"] == due_email(iid, blocked="GMAIL_OFF")
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["no_answer_email"]["for_me"] is True
    seen = contact(bd_as_user(CASEY))["no_answer_email"]
    assert seen == due_email(iid, for_me=False, blocked=None)
    assert seen["owner"] == AVERY_REF


# ── 2. emails and texts we sent are Unanswered tries ────────────────────────────────────────────────
def test_a_text_we_sent_is_an_unanswered_try_and_reaches_the_count(released, bd_as_user):
    """Only an email can be the round's email: a text that reaches the count makes the No-answer email due."""
    avery = bd_as_user(AVERY)
    got = sent(avery, kind="sms")
    assert got["no_answer_email"] == due_email(got["interaction"]["id"], blocked="GMAIL_OFF")
    assert row(week(avery), PRAIRIE)["tries"] == {"count": 1, "needed": 1}


def test_tries_to_different_people_at_the_company_add_up_emails_and_texts_included(released, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    jid = jo(bd_db)
    first = log(avery)["interaction"]["id"]
    sent(avery, cid=jid, kind="sms")
    got = sent(avery, cid=jid)
    assert got["no_answer_email"] == due_email(first, tries=3, blocked="GMAIL_OFF")
    assert row(week(avery), PRAIRIE)["tries"] == {"count": 3, "needed": 1}


def test_an_email_or_text_they_sent_us_is_not_a_try(released, bd_as_user):
    avery = bd_as_user(AVERY)
    assert log(avery, kind="email", outcome=None, direction="in")["no_answer_email"] is None
    assert log(avery, kind="sms", outcome=None, direction="in")["no_answer_email"] is None
    assert row(week(avery), PRAIRIE)["tries"] == {"count": 0, "needed": 1}


def test_an_i_sent_it_email_that_reaches_the_count_is_the_rounds_email_and_the_row_stays_open(released, bd_as_user):
    avery = bd_as_user(AVERY)
    got = sent(avery)
    iid = got["interaction"]["id"]
    assert got["no_answer_email"] == own_email(iid)
    check_shape(got["no_answer_email"], NO_ANSWER_SPEC)
    w = week(avery)
    r = row(w, PRAIRIE)
    assert r["no_answer_email"] == own_email(iid)
    assert r["tries"] == {"count": 0, "needed": 1}, "the round's email starts the count again"
    assert r["status"] == "open" and (w["done_count"], w["total"]) == (1, 3), "it never takes the row off"
    assert contact(avery)["no_answer_email"] == own_email(iid)


def test_the_own_email_is_never_stored_and_nothing_can_be_previewed_or_saved(on, released, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    sent(avery)
    assert bd_db.execute("select count(*) as n from bd.no_answer_emails").fetchone()["n"] == 0
    refused(avery.post(PREVIEW, json={"contact_id": DANA}), 409, na.NOTHING_DUE)
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, na.ALREADY_SAVED)


def test_an_i_sent_it_email_that_does_not_reach_the_count_is_just_a_try(released, bd_as_user):
    """The email is already due from a missed call: the email Avery sends afterwards is one more try, not the
    round's email (only the try that REACHES the count is), so the No-answer email stays due."""
    avery = bd_as_user(AVERY)
    first = log(avery)["interaction"]["id"]
    got = sent(avery)
    assert got["no_answer_email"] == due_email(first, tries=2, blocked="GMAIL_OFF")


def test_the_own_email_fills_the_companys_week(released, bd_as_user, bd_today):
    """Any round's email fills the week (answer 20): a missed call later this week waits for Monday."""
    avery = bd_as_user(AVERY)
    sent(avery, occurred_at="2026-11-04T09:00:00-06:00")
    got = log(avery, occurred_at="2026-11-04T10:00:00-06:00")
    assert got["no_answer_email"] == due_email(got["interaction"]["id"], state="next_week")
    bd_today("2026-11-09")
    assert na_state(avery) == due_email(got["interaction"]["id"], blocked="GMAIL_OFF")


def test_editing_the_own_email_into_a_missed_call_makes_the_email_due_again(released, bd_as_user):
    avery = bd_as_user(AVERY)
    iid = sent(avery)["interaction"]["id"]
    got = ok(avery.patch("/api/bd/interactions/%d" % iid, json={"kind": "call", "outcome": "no_answer"}))
    assert got["no_answer_email"] == due_email(iid, blocked="GMAIL_OFF")
    got = ok(avery.patch("/api/bd/interactions/%d" % iid, json={"kind": "email", "direction": "out"}))
    assert got["no_answer_email"] == own_email(iid)


def test_deleting_the_own_email_makes_the_email_due_again(released, bd_as_user):
    """The own email filled the week, so Wednesday's later miss waited for Monday; with the email deleted, that
    miss's email is due now."""
    avery = bd_as_user(AVERY)
    mine = sent(avery, occurred_at="2026-11-04T09:00:00-06:00")["interaction"]["id"]
    miss = log(avery, occurred_at="2026-11-04T10:00:00-06:00")["interaction"]["id"]
    assert na_state(avery)["state"] == "next_week"
    ok(bd_as_user(EMERY).delete("/api/bd/interactions/%d" % mine))
    assert na_state(avery) == due_email(miss, blocked="GMAIL_OFF")
    assert row(week(avery), PRAIRIE)["status"] == "open"


def test_an_own_email_to_jo_is_blairs_rounds_email(released, bd_as_user, bd_db):
    jid = jo(bd_db)
    got = sent(bd_as_user(AVERY), cid=jid)
    assert got["no_answer_email"] == own_email(got["interaction"]["id"], contact_id=jid, to=JO_TO, owner=BLAIR_REF,
                                               for_me=False)


# ── 3. the first "I sent it" email To the same person after a saved email is that email being sent ────────
def _saved_no_answer(on, avery, bd_client):
    connect(bd_client, avery)
    iid = log(avery)["interaction"]["id"]
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    return iid


def test_the_first_i_sent_it_email_to_the_same_person_after_the_save_is_no_try(on, released, bd_as_user, bd_client):
    avery = bd_as_user(AVERY)
    call = _saved_no_answer(on, avery, bd_client)
    got = sent(avery)
    assert got["no_answer_email"] == due_email(call, tries=0, state="saved", kind="no_answer")
    assert row(week(avery), PRAIRIE)["tries"] == {"count": 0, "needed": 1}


def test_a_later_i_sent_it_email_does_count(on, released, bd_as_user, bd_client):
    """The second email To Dana is a try; at a BD account it reaches the count, so it is the round's email."""
    avery = bd_as_user(AVERY)
    _saved_no_answer(on, avery, bd_client)
    sent(avery)
    later = sent(avery)
    assert later["no_answer_email"] == own_email(later["interaction"]["id"])


def test_another_try_first_means_the_email_counts(on, released, bd_as_user, bd_client):
    """A missed call after the save comes before the email: the email is a try like any other."""
    avery = bd_as_user(AVERY)
    _saved_no_answer(on, avery, bd_client)
    miss = log(avery)["interaction"]["id"]
    got = sent(avery)
    assert got["no_answer_email"] == due_email(miss, tries=2, state="next_week")


def test_a_text_or_an_email_to_someone_else_after_the_save_counts(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    jid = jo(bd_db)
    _saved_no_answer(on, avery, bd_client)
    text = sent(avery, kind="sms")
    assert text["no_answer_email"] == due_email(text["interaction"]["id"], state="next_week")
    other = sent(avery, cid=jid)
    assert other["no_answer_email"]["tries"] == 2


def test_an_i_sent_it_email_to_someone_else_first_after_the_save_counts(on, released, bd_as_user, bd_client, bd_db):
    """The email went To Dana; the first entry after it is an "I sent it" email To Jo. That is not the saved
    email being sent: it is a try, and at a BD account it is the round's email (Jo's, so Blair's)."""
    avery = bd_as_user(AVERY)
    jid = jo(bd_db)
    _saved_no_answer(on, avery, bd_client)
    got = sent(avery, cid=jid)
    assert got["no_answer_email"] == own_email(got["interaction"]["id"], contact_id=jid, to=JO_TO, owner=BLAIR_REF,
                                               for_me=False)


def _saved_early(on, avery, bd_client, bd_db):
    """Tuesday's miss, its No-answer email saved at the very start of Wednesday (a fixed moment, so the entries
    the test dates later that day come after it whatever the wall clock says)."""
    connect(bd_client, avery)
    log(avery, occurred_at="2026-11-03T15:00:00-06:00")
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    bd_db.execute("update bd.no_answer_emails set saved_at = '2026-11-04T00:00:01-06:00' where saved_at is not null")


def test_a_real_conversation_after_the_save_ends_the_skip(on, released, bd_as_user, bd_client, bd_db):
    """Dana answered a later call: a new round. The email Avery then sends her is that round's try, so at a BD
    account it is the round's email, never the saved one being sent."""
    avery = bd_as_user(AVERY)
    _saved_early(on, avery, bd_client, bd_db)
    log(avery, outcome="answered", occurred_at="2026-11-04T09:00:00-06:00")
    got = sent(avery, occurred_at="2026-11-04T10:00:00-06:00")
    assert got["no_answer_email"] == own_email(got["interaction"]["id"])


def test_a_real_conversation_with_someone_else_after_the_save_ends_the_skip_too(on, released, bd_as_user, bd_client,
                                                                                bd_db):
    """Spec #988's case: after the save, a miss to Jo, then Jo calls back. Avery's email To Dana came after
    another try, so it counts."""
    avery = bd_as_user(AVERY)
    jid = jo(bd_db)
    _saved_early(on, avery, bd_client, bd_db)
    log(avery, cid=jid, occurred_at="2026-11-04T09:00:00-06:00")
    log(avery, cid=jid, outcome="answered", direction="in", occurred_at="2026-11-04T10:00:00-06:00")
    got = sent(avery, occurred_at="2026-11-04T11:00:00-06:00")
    assert got["no_answer_email"] == own_email(got["interaction"]["id"])


def test_a_restore_after_the_save_ends_the_skip(on, released, bd_as_user, bd_client, bd_today):
    """Saved Wednesday, archived and restored Thursday: the restore starts afresh, so Thursday's email To Dana
    is the new round's try (the round's email), not the saved one being sent."""
    avery = bd_as_user(AVERY)
    _saved_no_answer(on, avery, bd_client)
    bd_today("2026-11-05")
    ok(avery.post("/api/bd/contacts/accounts/10/archive", json={"archived": True}))
    ok(avery.post("/api/bd/contacts/accounts/10/archive", json={"archived": False}))
    got = sent(avery)
    assert got["no_answer_email"] == own_email(got["interaction"]["id"])


# ── 4. the header's Draft email while a No-answer email is due ──────────────────────────────────────
def test_a_header_draft_saved_by_the_owner_while_one_is_due_is_the_rounds_email(on, released, bd_as_user, bd_client,
                                                                                 bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    iid = log(avery)["interaction"]["id"]
    got = header_save(avery)
    assert got["event"]["action"] == "email_drafted", "the header's own history line, as today"
    (r,) = saved_rows(bd_db)
    assert (r["kind"], r["company_id"], r["contact_id"], r["owner_id"], r["try_interaction_id"], r["saved_by"],
            r["gmail_draft_id"], str(r["week_start"])) == ("header_draft", PRAIRIE, DANA, AVERY, iid, AVERY,
                                                          got["draft"]["id"], "2026-11-02")
    w = week(avery)
    pr = row(w, PRAIRIE)
    assert pr["no_answer_email"] == due_email(iid, tries=0, state="saved", kind="header_draft")
    assert pr["tries"] == {"count": 0, "needed": 1}
    assert pr["status"] == "open" and (w["done_count"], w["total"]) == (1, 3), "it never takes the row off"
    # Nothing is due any more: the pop-up has nothing to write, and the week is used.
    refused(avery.post(PREVIEW, json={"contact_id": DANA}), 409, na.NOTHING_DUE)
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, na.ALREADY_SAVED)
    later = log(avery)
    assert later["no_answer_email"] == due_email(later["interaction"]["id"], state="next_week")


def test_a_header_draft_to_someone_else_at_the_company_counts_and_names_them(on, released, bd_as_user, bd_client,
                                                                             bd_db):
    """Avery owns Dana's email and saves a header Draft email on Jo's page: it ends the round, To Jo."""
    jid = jo(bd_db)
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    iid = log(avery)["interaction"]["id"]
    header_save(avery, cid=jid, words={"subject": "Hello", "body": "Hi Jo,\n\nChecking in."})
    (r,) = saved_rows(bd_db)
    assert (r["kind"], r["contact_id"], r["try_interaction_id"]) == ("header_draft", jid, iid)
    assert na_state(avery) == due_email(iid, tries=0, state="saved", kind="header_draft", contact_id=jid, to=JO_TO)


def test_then_the_first_i_sent_it_email_to_that_person_is_no_try(on, released, bd_as_user, bd_client):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    iid = log(avery)["interaction"]["id"]
    header_save(avery)
    got = sent(avery)
    assert got["no_answer_email"] == due_email(iid, tries=0, state="saved", kind="header_draft")


def test_a_header_draft_by_anyone_else_changes_nothing(on, released, bd_as_user, bd_client, bd_db):
    """Emery (an admin) drafts from Dana's header while Avery's email is due: still due, nothing kept."""
    iid = log(bd_as_user(AVERY))["interaction"]["id"]
    emery = bd_as_user(EMERY)
    on["google"].email = "emery.stoll@example.com"
    connect(bd_client, emery)
    header_save(emery)
    assert saved_rows(bd_db) == []
    assert na_state(bd_as_user(AVERY)) == due_email(iid, blocked="GMAIL_NOT_CONNECTED")


def test_a_header_draft_with_nothing_due_changes_nothing(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    header_save(avery)
    assert bd_db.execute("select count(*) as n from bd.no_answer_emails").fetchone()["n"] == 0
    got = log(avery)
    assert got["no_answer_email"] == due_email(got["interaction"]["id"]), "the week was never claimed"


def test_a_header_draft_when_this_weeks_email_is_already_saved_saves_as_today(on, released, bd_as_user, bd_client,
                                                                             bd_db):
    """The No-answer email was saved (another tab, say) and a later miss waits for Monday: the header Draft email
    still reaches Gmail, and nothing more is kept."""
    avery = bd_as_user(AVERY)
    _saved_no_answer(on, avery, bd_client)
    log(avery)
    got = header_save(avery)
    assert got["draft"]["id"]
    assert [r["kind"] for r in saved_rows(bd_db)] == ["no_answer"]


def test_a_header_draft_after_an_own_email_changes_nothing(on, released, bd_as_user, bd_client, bd_db):
    """Avery's own email ended the round (nothing stored): a header Draft email reaches Gmail and claims nothing,
    and nor does one while a later miss waits for Monday."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    mine = sent(avery, occurred_at="2026-11-04T09:00:00-06:00")["interaction"]["id"]
    assert header_save(avery)["draft"]["id"]
    assert saved_rows(bd_db) == []
    assert na_state(avery) == own_email(mine)
    miss = log(avery, occurred_at="2026-11-04T10:00:00-06:00")["interaction"]["id"]
    assert header_save(avery)["draft"]["id"]
    assert saved_rows(bd_db) == []
    assert na_state(avery) == due_email(miss, state="next_week")


@pytest.mark.parametrize("problem", ["down", "ended"])
def test_a_header_draft_gmail_refused_gives_the_claim_back(on, released, bd_as_user, bd_client, bd_db, problem):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    iid = log(avery)["interaction"]["id"]
    if problem == "down":
        on["google"].drafts_status = 500
        refused(avery.post(HEADER % DANA, json=dict(HEADER_WORDS, interaction_id=None)), 503, gd.GMAIL_DOWN)
    else:
        on["google"].revoked.add(REFRESH)
        refused(avery.post(HEADER % DANA, json=dict(HEADER_WORDS, interaction_id=None)), 409, gd.ENDED)
    assert saved_rows(bd_db) == []
    assert na_state(avery)["state"] == "due" and na_state(avery)["id"] == iid


def test_a_header_draft_refused_before_google_gives_the_claim_back(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    refused(avery.post(HEADER % DANA, json={"subject": "", "body": "x", "interaction_id": None}), 400,
            "Some fields need fixing.")
    assert saved_rows(bd_db) == []
    assert na_state(avery)["state"] == "due"


def test_the_header_drafts_preview_changes_nothing(on, released, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    ok(avery.post("/api/bd/contacts/%d/gmail-draft/preview" % DANA))
    assert bd_db.execute("select count(*) as n from bd.no_answer_emails").fetchone()["n"] == 0
    assert na_state(avery)["id"] == iid and na_state(avery)["state"] == "due"


def test_a_thank_you_follow_up_draft_never_touches_the_count(on, released, bd_as_user, bd_client, bd_db):
    """A call's Draft follow-up email (the thank-you) saved while the No-answer email is due: still due."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    iid = log(avery)["interaction"]["id"]
    talk = 101                                    # Dana's answered call of Oct 20
    ok(avery.post("/api/bd/interactions/%d/gmail-draft" % talk, json=HEADER_WORDS))
    assert bd_db.execute("select count(*) as n from bd.no_answer_emails").fetchone()["n"] == 0
    assert na_state(avery) == due_email(iid)
    assert [u for _m, u in on["google"].calls()].count(gmail.DRAFTS_URL) == 1


# ── 5. Claude reads the emails and texts in the round ───────────────────────────────────────────────
def test_claude_is_told_about_a_text_we_sent_in_the_round(on, released, bd_as_user):
    avery = bd_as_user(AVERY)
    sent(avery, kind="sms", summary="Asked if Thursday works.")
    ok(avery.post(PREVIEW, json={"contact_id": DANA}))
    call = on["claude"].calls[0]
    assert "- a text we sent: Asked if Thursday works." in call["input"]
    assert "email or text" in call["prompt"]
