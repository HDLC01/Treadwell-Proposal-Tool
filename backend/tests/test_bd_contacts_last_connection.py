"""Last connection (#858, GLOSSARY.md): the date something last moved forward with a contact, in the
BD API's payloads (seam 2 of #857).

A Last connection is the latest live talk (a call where someone talked), meeting or hosted event, or
an email or text the contact SENT US. Emails and texts we sent, voicemails, calls nobody answered and
notes never count. It is each person's own (`last_connection_at` on the Contact, on a person under a
Contacts-page account and on a person on a This Week row); a company row (a Contacts-page account, a
This Week row) carries the latest across the people there. The Last live talk (`last_live_at`) and
the score do not change: an email the contact sent moves the Last connection only.

On the fixture seed (bd/ops/fixture_seed.py, today Wed 2026-11-04), worked by hand:
    Rory Sandell (22)   Blair's, never contacted: every kind is logged on him from nothing
    Dana Whitlow (21)   Avery's, Prairie Ridge Builders LLC (10): live call Oct 20 15:00 UTC
                        (10:00 CDT), voicemail Nov 2: Last connection Oct 20
    Priya Nandan (25)   Avery's, Cedar Creek Concrete (14): only an incoming call nobody answered
                        (Nov 3): No connection yet
    Hal Brecken (30)    Avery's maintenance, Kaw Valley Cold Storage (17): hosted Jun 10, live call
                        Aug 20 15:00 UTC (10:00 CDT): Last connection Aug 20
    Nora Lindqvist (31) Avery's maintenance, Kaw Valley: nothing logged
Everything is made up: example.com emails, 555-01xx phones.
"""
from __future__ import annotations

import pytest

AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5      # salespeople, assistant, manager, admin
RORY, DANA, PRIYA, HAL, NORA = 22, 21, 25, 30, 31
AT = "2026-11-03T09:15:00-06:00"          # Tue Nov 3, 9:15 Central


def log(client, cid, kind, outcome=None, direction=None, at=AT):
    body = {"kind": kind, "occurred_at": at, "summary": "Made-up test entry."}
    if outcome:
        body["outcome"] = outcome
    if direction:
        body["direction"] = direction
    r = client.post("/api/bd/contacts/%d/interactions" % cid, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def contact(client, cid):
    r = client.get("/api/bd/contacts/%d" % cid)
    assert r.status_code == 200, r.text
    return r.json()["contact"]


# ── the counting rule, one kind and direction at a time ──────────────────────────────────────
@pytest.mark.parametrize("kind, outcome, direction", [
    ("call", "answered", "out"), ("call", "answered", "in"), ("meeting", None, None), ("hosted", None, None),
    ("email", None, "in"), ("sms", None, "in"),
], ids=["answered-call-out", "answered-call-in", "meeting", "hosted-event", "incoming-email", "incoming-text"])
def test_these_count_as_a_connection(bd_seeded, bd_as_user, kind, outcome, direction):
    blair = bd_as_user(BLAIR)
    assert contact(blair, RORY)["last_connection_at"] is None
    out = log(blair, RORY, kind, outcome, direction)
    assert out["contact"]["last_connection_at"] == AT
    assert contact(blair, RORY)["last_connection_at"] == AT


@pytest.mark.parametrize("kind, outcome, direction", [
    ("email", None, "out"), ("sms", None, "out"), ("voicemail", None, None), ("call", "no_answer", "out"),
    ("call", "no_answer", "in"), ("note", None, None),
], ids=["outgoing-email", "outgoing-text", "voicemail", "unanswered-call-out", "unanswered-call-in", "note"])
def test_these_never_count_as_a_connection(bd_seeded, bd_as_user, kind, outcome, direction):
    blair = bd_as_user(BLAIR)
    log(blair, RORY, kind, outcome, direction)
    assert contact(blair, RORY)["last_connection_at"] is None


def test_an_email_the_contact_sent_moves_the_last_connection_but_not_the_last_live_talk(bd_seeded, bd_as_user):
    """Dana: live call Oct 20, then she emails us on Nov 3. Her Last connection is Nov 3; her Last
    live talk, cadence and next due date stay on Oct 20's call."""
    avery = bd_as_user(AVERY)
    before = contact(avery, DANA)
    assert before["last_connection_at"] == "2026-10-20T10:00:00-05:00"
    log(avery, DANA, "email", direction="in")
    after = contact(avery, DANA)
    assert after["last_connection_at"] == AT
    for key in ("last_live_at", "next_due_date", "cadence_status", "touches_this_year", "attempts_since_live"):
        assert after[key] == before[key], key


# ── They sent it (#867): the direction of a logged email or text, on logging and on editing ──
def patch(client, iid, body):
    r = client.patch("/api/bd/interactions/%d" % iid, json=body)
    assert r.status_code == 200, r.text
    return r.json()["interaction"]


@pytest.mark.parametrize("kind", ["email", "sms"])
def test_an_email_or_text_is_logged_as_i_sent_it_unless_they_sent_it(bd_seeded, bd_as_user, kind):
    """Nothing said is "I sent it" (out), and does not count; "They sent it" (in) does."""
    blair = bd_as_user(BLAIR)
    mine = log(blair, RORY, kind)["interaction"]
    assert mine["direction"] == "out"
    assert contact(blair, RORY)["last_connection_at"] is None
    theirs = log(blair, RORY, kind, direction="in")["interaction"]
    assert theirs["direction"] == "in"
    assert contact(blair, RORY)["last_connection_at"] == AT


@pytest.mark.parametrize("kind", ["email", "sms"])
def test_editing_an_email_or_text_to_they_sent_it_moves_the_last_connection_and_back(bd_seeded, bd_as_user, kind):
    """Rory's text, logged as sent by Blair, was really his reply: Blair edits it to "They sent it"
    and his Last connection moves to it; edited back to "I sent it", it goes again. The words stay."""
    blair = bd_as_user(BLAIR)
    iid = log(blair, RORY, kind)["interaction"]["id"]
    got = patch(blair, iid, {"direction": "in"})
    assert (got["kind"], got["direction"], got["summary"]) == (kind, "in", "Made-up test entry.")
    assert contact(blair, RORY)["last_connection_at"] == AT
    got = patch(blair, iid, {"direction": "out", "summary": "Sent the price sheet."})
    assert (got["direction"], got["summary"]) == ("out", "Sent the price sheet.")
    assert contact(blair, RORY)["last_connection_at"] is None


def test_editing_only_the_words_keeps_the_direction(bd_seeded, bd_as_user):
    blair = bd_as_user(BLAIR)
    iid = log(blair, RORY, "email", direction="in")["interaction"]["id"]
    assert patch(blair, iid, {"summary": "Asked for a price."})["direction"] == "in"
    assert contact(blair, RORY)["last_connection_at"] == AT


def test_a_kind_change_keeps_they_sent_it_where_the_new_kind_has_a_direction(bd_seeded, bd_as_user):
    """Their email turned into their text stays theirs; turned into a note it has no direction and
    no longer counts; a direction sent with a meeting, hosted event or note is left off."""
    blair = bd_as_user(BLAIR)
    iid = log(blair, RORY, "email", direction="in")["interaction"]["id"]
    assert patch(blair, iid, {"kind": "sms"})["direction"] == "in"
    assert contact(blair, RORY)["last_connection_at"] == AT
    assert patch(blair, iid, {"kind": "note", "direction": "in"})["direction"] is None
    assert contact(blair, RORY)["last_connection_at"] is None
    assert patch(blair, iid, {"kind": "email", "direction": "in"})["direction"] == "in"
    assert contact(blair, RORY)["last_connection_at"] == AT


@pytest.mark.parametrize("kind, outcome", [("call", "answered"), ("call", "no_answer"), ("voicemail", None)])
def test_a_direction_sent_for_a_call_or_voicemail_is_left_off(bd_seeded, bd_as_user, kind, outcome):
    """Calls are unchanged (#867): "They sent it" is for an email or text. A call or voicemail Blair
    logged, PATCHed with direction "in", stays his (out) and moves nothing."""
    blair = bd_as_user(BLAIR)
    iid = log(blair, RORY, kind, outcome)["interaction"]["id"]
    before = contact(blair, RORY)["last_connection_at"]
    got = patch(blair, iid, {"direction": "in", "summary": "Still mine."})
    assert (got["kind"], got["direction"], got["summary"]) == (kind, "out", "Still mine.")
    assert contact(blair, RORY)["last_connection_at"] == before


def test_a_bad_direction_is_400_and_changes_nothing(bd_seeded, bd_as_user):
    blair = bd_as_user(BLAIR)
    iid = log(blair, RORY, "email", direction="in")["interaction"]["id"]
    r = blair.patch("/api/bd/interactions/%d" % iid, json={"direction": "sideways"})
    assert r.status_code == 400, r.text
    assert r.json()["fields"] == {"direction": "Use in or out."}
    assert contact(blair, RORY)["last_connection_at"] == AT


@pytest.mark.parametrize("who, status", [(BLAIR, 403), (CASEY, 403), (DEVON, 403), (EMERY, 200), (AVERY, 200)])
def test_only_the_person_who_logged_it_or_an_admin_changes_the_direction(bd_seeded, bd_as_user, who, status):
    """Avery's email to Dana: another salesperson (Blair), the assistant and the manager may not
    make it Dana's; Avery and a BD admin may."""
    iid = log(bd_as_user(AVERY), DANA, "email")["interaction"]["id"]
    r = bd_as_user(who).patch("/api/bd/interactions/%d" % iid, json={"direction": "in"})
    assert r.status_code == status, r.text
    assert contact(bd_as_user(AVERY), DANA)["last_connection_at"] == (AT if status == 200 else DANA_TALK)


# ── a company row is the latest across its people ────────────────────────────────────────────
HAL_TALK = "2026-08-20T10:00:00-05:00"
DANA_TALK = "2026-10-20T10:00:00-05:00"


def account(client, category, company_id):
    r = client.get("/api/bd/contacts/accounts?category=%s" % category)
    assert r.status_code == 200, r.text
    rows = [a for a in r.json()["items"] if a["id"] == company_id]
    assert len(rows) == 1, rows
    return rows[0]


def week_row(client, company_id):
    r = client.get("/api/bd/week")
    assert r.status_code == 200, r.text
    rows = [w for w in r.json()["week"]["rows"] if w["company"]["id"] == company_id]
    assert len(rows) == 1, rows
    return rows[0]


def people(row):
    return {p["id"]: p["last_connection_at"] for p in row["people"]}


def test_the_contacts_page_carries_each_persons_and_each_accounts_last_connection(bd_seeded, bd_as_user):
    """Kaw Valley (maintenance tab): Hal's live call Aug 20, nothing with Nora. Nora texts us on Nov 3:
    the account reads Nov 3, Hal keeps Aug 20 and the account's last live talk stays Aug 20. On the
    BD tab, Prairie Ridge LLC reads Dana's Oct 20 call and Cedar Creek (one unanswered call) nothing."""
    avery = bd_as_user(AVERY)
    kaw = account(avery, "maintenance", 17)
    assert kaw["last_connection_at"] == HAL_TALK and people(kaw) == {HAL: HAL_TALK, NORA: None}
    assert account(avery, "bd", 10)["last_connection_at"] == DANA_TALK
    cedar = account(avery, "bd", 14)
    assert cedar["last_connection_at"] is None and people(cedar) == {PRIYA: None}

    log(avery, NORA, "sms", direction="in")
    kaw = account(avery, "maintenance", 17)
    assert kaw["last_connection_at"] == AT and people(kaw) == {HAL: HAL_TALK, NORA: AT}
    assert kaw["last_live_at"] == HAL_TALK


def test_this_weeks_rows_carry_the_companys_and_each_persons_last_connection(bd_seeded, bd_as_user):
    """Avery's week: Kaw Valley (Hal, due), Prairie Ridge (Dana), Cedar Creek (Priya). Nora's text
    moves Kaw Valley's row to Nov 3 (she is at the company, whoever the row leads with); the row's
    last live talk stays on Hal's call."""
    avery = bd_as_user(AVERY)
    assert week_row(avery, 10)["last_connection_at"] == DANA_TALK
    assert people(week_row(avery, 10))[DANA] == DANA_TALK
    assert week_row(avery, 14)["last_connection_at"] is None
    kaw = week_row(avery, 17)
    assert kaw["last_connection_at"] == HAL_TALK and people(kaw)[HAL] == HAL_TALK

    log(avery, NORA, "sms", direction="in")
    kaw = week_row(avery, 17)
    assert kaw["last_connection_at"] == AT and people(kaw)[HAL] == HAL_TALK
    assert kaw["last_live_at"] == HAL_TALK
