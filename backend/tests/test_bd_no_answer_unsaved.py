"""An unsaved No-answer email keeps the company on the list until it is written (#991, spec #988: BD auto email
3/7), at the HTTP seam: the real app, a real Postgres, Google faked (test_bd_gmail_api.py's FakeGoogle behind
bd/gmail.py) and Claude a stand-in runner, the business day pinned (the fixture seed's Wed 2026-11-04) and
release day pinned to Tue 2026-11-03 (test_bd_no_answer_email.py's `released`).

    NoAnswer.blocked   why a due email cannot be saved yet, worked out on read for the email's OWNER:
                       GMAIL_OFF, NO_EMAIL, BAD_EMAIL, UNCONFIRMED_EMAIL, GMAIL_NOT_CONNECTED, GMAIL_ENDED, or null
    NoAnswer.shown     whether its pop-up was ever shown (the preview records it), so it opens by itself once
    GET /api/bd/contacts/{id}               `no_answer_email` (and `tries`) for the contact's company
    GET /api/bd/contacts/accounts?category=done   each Done tab line's `no_answer_email`

The fixture seed: Avery Quill (1) owns Dana Whitlow (21), the only person at Prairie Ridge Builders LLC
(company 10, a BD account), on Avery's Friday batch 201 as row 302 (open). Next week's list is built on
Fri Nov 6 as the Friday worker does (weekly.build_batch): 301 and 302 carry over. Everything is made up.
"""
from __future__ import annotations

import pytest

from bd import gmail_drafts as gd
from bd import no_answer as na
from bd import weekly
from test_bd_gmail_api import (DANA_EMAIL, FakeClaude, claude, connect, google, ok, on, refused)  # noqa: F401
from test_bd_no_answer_email import (AVERY, BLAIR, CASEY, DANA, DEVON, EMERY, PRAIRIE, PRAIRIE_ROW, PREVIEW, SAVE,
                                     WORDS, due_email, log, release, released, row, week)  # noqa: F401
from test_bd_serialize import NO_ANSWER_SPEC, check_shape
from test_bd_unconfirmed_values import confirm_url, filled

CONTACT = "/api/bd/contacts/%d" % DANA
DONE_TAB = "/api/bd/contacts/accounts?category=done"
BLOCKS = ("GMAIL_OFF", "NO_EMAIL", "BAD_EMAIL", "UNCONFIRMED_EMAIL", "GMAIL_NOT_CONNECTED", "GMAIL_ENDED")


def email_of(client):
    """Prairie Ridge's NoAnswer as This Week's row shows it to `client` (Avery's week)."""
    return row(week(client), PRAIRIE)["no_answer_email"]


def ended(bd_db, uid=AVERY):
    """Google ended the person's connection (what bd/gmail_drafts._ended writes)."""
    bd_db.execute("update bd.gmail_connections set refresh_token_enc = null, disconnected_at = now(),"
                  " disconnected_reason = 'expired' where user_id = %s", (uid,))


def set_email(bd_db, value):
    bd_db.execute("update bd.contacts set email = %s where id = %s", (value, DANA))


def done_line(client, company_id=PRAIRIE):
    items = ok(client.get(DONE_TAB))["items"]
    return next((a for a in items if a["id"] == company_id), None)


# ── 1. blocked: why the due email cannot be saved yet ─────────────────────────────────────────────
def test_with_gmail_drafts_off_on_the_server_the_email_is_blocked_gmail_off(released, bd_as_user):
    """No BD_GMAIL_* on the server: the row says "Gmail drafts are not set up on this server yet." The email is
    still due and the row stays open."""
    avery = bd_as_user(AVERY)
    got = log(avery)
    iid = got["interaction"]["id"]
    assert got["no_answer_email"] == due_email(iid, blocked="GMAIL_OFF", shown=False)
    r = row(week(avery), PRAIRIE)
    assert r["status"] == "open" and r["no_answer_email"]["blocked"] == "GMAIL_OFF"
    check_shape(r["no_answer_email"], NO_ANSWER_SPEC)


def test_gmail_never_connected_is_gmail_not_connected_and_connecting_clears_it_at_once(on, released, bd_as_user,
                                                                                     bd_client):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    assert email_of(avery) == due_email(iid, blocked="GMAIL_NOT_CONNECTED", shown=False)
    connect(bd_client, avery)
    assert email_of(avery) == due_email(iid, blocked=None, shown=False), "worked out on read: no save needed"


def test_a_connection_google_ended_is_gmail_ended(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    ended(bd_db)
    assert email_of(avery)["blocked"] == "GMAIL_ENDED"


def test_a_connection_the_person_disconnected_is_gmail_not_connected(on, released, bd_as_user, bd_client):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    ok(avery.post("/api/bd/gmail/disconnect", json={}))
    assert email_of(avery)["blocked"] == "GMAIL_NOT_CONNECTED"


@pytest.mark.parametrize("value, why", [(None, "NO_EMAIL"), ("   ", "NO_EMAIL"), ("dana at prairieridge", "BAD_EMAIL")])
def test_no_email_or_a_bad_one_on_the_person_tried(on, released, bd_as_user, bd_client, bd_db, value, why):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    set_email(bd_db, value)
    got = email_of(avery)
    assert got["state"] == "due" and got["blocked"] == why
    assert row(week(avery), PRAIRIE)["status"] == "open"


def test_an_unconfirmed_email_is_blocked_until_it_is_confirmed(on, released, bd_as_user, bd_client, bd_db):
    """#1068: the Nightly search filled it in and nobody confirmed it. The row's button reads "Confirm the email
    first"; once Confirmed it is null with no other change."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    did = filled(bd_db, DANA, "email", DANA_EMAIL)
    assert email_of(avery)["blocked"] == "UNCONFIRMED_EMAIL"
    ok(avery.post(confirm_url(DANA, did)))
    assert email_of(avery)["blocked"] is None


def test_the_address_comes_before_the_connection_and_gmail_off_before_both(on, released, bd_as_user, bd_db,
                                                                           monkeypatch):
    """The order a save meets them in: the server's set-up, then the address, then the owner's connection.
    Fixing the address first, then connecting, is the way through."""
    avery = bd_as_user(AVERY)
    log(avery)
    set_email(bd_db, None)
    assert email_of(avery)["blocked"] == "NO_EMAIL", "not connected either, but the address comes first"
    from bd import config as bd_config
    monkeypatch.setattr(bd_config, "BD_GMAIL_CLIENT_ID", "")
    assert email_of(avery)["blocked"] == "GMAIL_OFF"


def test_blocked_is_the_owners_gmail_not_the_viewers(on, released, bd_as_user, bd_client):
    """Emery (an admin) connected and Avery not: Avery's own read says Connect Gmail. Emery, looking at Avery's
    week, reads null: why Avery's save would be refused is Avery's alone, and Emery gets no button for it."""
    avery, emery = bd_as_user(AVERY), bd_as_user(EMERY)
    connect(bd_client, emery)
    iid = log(avery)["interaction"]["id"]
    assert email_of(avery)["blocked"] == "GMAIL_NOT_CONNECTED", "Emery's connection does not make it savable"
    assert row(week(emery, "?owner=1"), PRAIRIE)["no_answer_email"] == due_email(
        iid, blocked=None, shown=False, for_me=False)
    assert ok(emery.get(CONTACT))["no_answer_email"]["blocked"] is None


def test_the_email_of_a_person_owned_by_someone_else_uses_their_connection(on, released, bd_as_user, bd_client,
                                                                           bd_db):
    """Jo is Blair's, at Avery's Prairie Ridge: Avery's connection does not make Blair's email savable. Blair,
    its owner, reads Connect Gmail on Jo's page; Avery, connected, reads null and no button."""
    from test_bd_no_answer_email import jo
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    jid = jo(bd_db)
    log(avery, cid=jid)
    got = email_of(avery)
    assert (got["owner"]["id"], got["for_me"], got["blocked"]) == (BLAIR, False, None)
    mine = ok(bd_as_user(BLAIR).get("/api/bd/contacts/%d" % jid))["no_answer_email"]
    assert (mine["for_me"], mine["blocked"]) == (True, "GMAIL_NOT_CONNECTED")


def test_an_email_with_stray_whitespace_that_matches_a_filled_detail_is_still_unconfirmed(on, released, bd_as_user,
                                                                                          bd_client, bd_db):
    """The address is compared as the preview compares it (trimmed of every kind of whitespace, lower-cased), so
    a value stored with a trailing tab or newline never reads Write the email while the preview would refuse
    it with "Confirm the email first."."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    filled(bd_db, DANA, "email", DANA_EMAIL)
    set_email(bd_db, DANA_EMAIL.upper() + "\t\n")
    assert email_of(avery)["blocked"] == "UNCONFIRMED_EMAIL"
    refused(avery.post(PREVIEW, json={"contact_id": DANA}), 409, gd.CONFIRM_FIRST)


def test_every_blocked_reason_is_in_the_contract_and_has_a_button_on_the_week():
    """Every value `blocked` can take is named in docs/bd/api-contract.md's NoAnswer, in the order a save meets
    them, and This Week's row has a case for it: a new reason added to the server alone fails here."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[2]
    doc = (root / "docs" / "bd" / "api-contract.md").read_text(encoding="utf-8")
    para = doc[doc.index("- `blocked` (#991)"):]
    para = para[:para.index("\n- ")]
    assert tuple(dict.fromkeys(re.findall(r"`([A-Z][A-Z_]+)`", para))) == na.BLOCKED == BLOCKS
    week_js = (root / "frontend" / "bd" / "js" / "bd-week.js").read_text(encoding="utf-8")
    for why in na.BLOCKED:
        assert 'case "%s"' % why in week_js, why


def test_a_saved_email_is_never_blocked(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    ended(bd_db)
    got = email_of(avery)
    assert got["state"] == "saved" and got["blocked"] is None


def test_a_next_week_email_is_never_blocked(on, released, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    log(avery)
    set_email(bd_db, None)
    got = email_of(avery)
    assert got["state"] == "next_week" and got["blocked"] is None


def test_the_preview_still_writes_it_when_gmail_is_not_connected(on, released, bd_as_user):
    """GMAIL_NOT_CONNECTED and GMAIL_ENDED never stop Claude: the pop-up opens with the words, and its save
    offers Connect Gmail (the words wait in the tab)."""
    avery = bd_as_user(AVERY)
    log(avery)
    assert ok(avery.post(PREVIEW, json={"contact_id": DANA}))["email"]["subject"]
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, gd.CONNECT_FIRST)
    got = email_of(avery)
    assert got["state"] == "due" and got["blocked"] == "GMAIL_NOT_CONNECTED", "the claim was given back"


# ── 2. shown: the pop-up opens by itself once per email ───────────────────────────────────────────
def test_an_email_is_shown_once_its_preview_was_asked_and_stays_shown_on_every_read(on, released, bd_as_user):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    assert email_of(avery)["shown"] is False
    ok(avery.post(PREVIEW, json={"contact_id": DANA}))
    assert email_of(avery)["shown"] is True
    assert email_of(avery)["shown"] is True, "a reload does not open it again"
    assert ok(avery.get(CONTACT))["no_answer_email"] == due_email(iid, blocked="GMAIL_NOT_CONNECTED", shown=True)


def test_someone_else_asking_never_marks_it_shown(on, released, bd_as_user):
    """Emery's preview is refused (it is Avery's): nothing is recorded, so Avery's page still opens it."""
    avery = bd_as_user(AVERY)
    log(avery)
    refused(bd_as_user(EMERY).post(PREVIEW, json={"contact_id": DANA}), 403,
            "This email is Avery's to write. It goes out from their Gmail.")
    assert email_of(avery)["shown"] is False


def test_the_next_rounds_email_is_a_new_one_never_shown(on, released, bd_as_user, bd_client, bd_today):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    ok(avery.post(PREVIEW, json={"contact_id": DANA}))
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    bd_today("2026-11-09")
    again = log(avery)["interaction"]["id"]
    got = ok(avery.get(CONTACT))["no_answer_email"]           # no list is built for the new week here
    assert (got["id"], got["state"], got["shown"]) == (again, "due", False)


# ── 3. the contact page and the Done tab say it too ───────────────────────────────────────────────
@pytest.mark.parametrize("who, for_me", [(AVERY, True), (EMERY, False), (CASEY, False), (DEVON, False), (BLAIR, False)])
def test_the_contact_answers_the_companys_email_for_whoever_reads_it(released, bd_as_user, who, for_me):
    iid = log(bd_as_user(AVERY))["interaction"]["id"]
    got = ok(bd_as_user(who).get(CONTACT))
    # `blocked` is the owner's alone: everyone else reads null.
    assert got["no_answer_email"] == due_email(iid, blocked="GMAIL_OFF" if for_me else None, shown=False,
                                               for_me=for_me)
    assert got["tries"] == {"count": 1, "needed": 1}


def test_the_contact_answers_null_with_nothing_due(released, bd_as_user):
    got = ok(bd_as_user(AVERY).get(CONTACT))
    assert got["no_answer_email"] is None and got["tries"] == {"count": 0, "needed": 1}


# ── 4. Done and Custom cadence while the email is due: no warning, and it stays due ───────────────
@pytest.mark.parametrize("button, status", [("done", "done"), ("snooze", "snoozed")])
def test_done_while_the_email_is_due_keeps_it_due_on_the_row_the_contact_and_the_done_tab(
        released, bd_as_user, button, status):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    want = due_email(iid, blocked="GMAIL_OFF", shown=False)
    body = {"return_week": "1_week"} if button == "snooze" else {}     # Custom cadence names its week (#1107)
    got = ok(avery.post("/api/bd/tasks/%d/%s" % (PRAIRIE_ROW, button), json=body))
    assert got["task"]["status"] == status, "no refusal and no question first"
    r = row(week(avery), PRAIRIE)
    assert r["status"] == status and r["no_answer_email"] == want
    assert ok(avery.get(CONTACT))["no_answer_email"] == want
    line = done_line(avery)
    if status == "done":
        assert line["no_answer_email"] == want
        assert done_line(bd_as_user(EMERY))["no_answer_email"] == dict(want, for_me=False, blocked=None)
    else:
        assert line is None, "Custom cadence is not Done: the Done tab does not list it"


def test_a_done_tab_line_with_nothing_due_has_no_email(released, bd_as_user):
    """Cedar Creek's row 303 is Done in the seed and owes nothing."""
    line = done_line(bd_as_user(AVERY), 14)
    assert line is not None and line["no_answer_email"] is None


def test_the_email_leaves_the_done_tab_line_once_it_is_saved(on, released, bd_as_user, bd_client):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    log(avery)
    ok(avery.post("/api/bd/tasks/%d/done" % PRAIRIE_ROW, json={}))
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    assert done_line(avery)["no_answer_email"]["state"] == "saved"
    assert row(week(avery), PRAIRIE)["status"] == "done", "the save never reopens a row"


def test_a_real_conversation_after_done_clears_the_email_on_the_done_tab(released, bd_as_user):
    avery = bd_as_user(AVERY)
    log(avery)
    ok(avery.post("/api/bd/tasks/%d/done" % PRAIRIE_ROW, json={}))
    log(avery, kind="email", outcome=None, direction="in", summary="Dana wrote back.")
    assert done_line(avery)["no_answer_email"] is None


# ── 5. Friday carry-over and the weekend ──────────────────────────────────────────────────────────
@pytest.fixture
def missed(released, bd_as_user):
    """Avery missed Dana on Wed Nov 4 and left the row open."""
    return log(bd_as_user(AVERY))["interaction"]["id"]


def build(bd_db, bd_today):
    bd_today("2026-11-06")
    return weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]


def test_a_row_with_its_email_due_carries_over_on_friday_with_its_badge(missed, bd_as_user, bd_db, bd_today):
    build(bd_db, bd_today)
    avery = bd_as_user(AVERY)
    old = row(week(avery, "?week_start=2026-11-02"), PRAIRIE)
    assert old["status"] == "carried"
    new = row(week(avery, "?week_start=2026-11-09"), PRAIRIE)
    assert (new["status"], new["carried_from_week"]) == ("open", "2026-11-02")
    assert new["no_answer_email"] == due_email(missed, blocked="GMAIL_OFF", shown=False)
    bd_today("2026-11-09")
    mon = row(week(avery), PRAIRIE)
    assert mon["status"] == "open" and mon["no_answer_email"] == due_email(missed, blocked="GMAIL_OFF", shown=False)


def test_an_email_saved_on_the_weekend_leaves_next_weeks_carried_row_open(on, missed, bd_as_user, bd_client, bd_db,
                                                                         bd_today):
    build(bd_db, bd_today)
    bd_today("2026-11-07")                                   # Saturday
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    got = ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    assert got["row"]["status"] == "carried", "the save marks no row done"
    new = row(week(avery, "?week_start=2026-11-09"), PRAIRIE)
    assert new["status"] == "open"
    bd_today("2026-11-09")
    mon = row(week(avery), PRAIRIE)
    assert mon["status"] == "open" and mon["no_answer_email"] is None
    assert (week(avery)["done_count"]) == 0


def test_only_done_on_the_old_row_before_monday_takes_the_copy_off(on, missed, bd_as_user, bd_client, bd_db,
                                                                   bd_today):
    build(bd_db, bd_today)
    bd_today("2026-11-07")
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    assert any(r["company"]["id"] == PRAIRIE for r in week(avery, "?week_start=2026-11-09")["rows"])
    ok(avery.post("/api/bd/tasks/%d/done" % PRAIRIE_ROW, json={}))
    assert not any(r["company"]["id"] == PRAIRIE for r in week(avery, "?week_start=2026-11-09")["rows"])
