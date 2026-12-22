"""After the round's email (#995, spec #988: BD auto email 7/7): the BD hold-off, one email a week, the archived
409 and the restore day, and one email per round when two salespeople own people at one account.

THE BD HOLD-OFF. After a BD account's round's email of any kind (a saved No-answer email, a header Draft email, or
our own "I sent it" email that reached the count), the Friday batch and Give me another leave the account out until
the email's Central day plus the emailed person's own cadence (their override as it stands now, if it ran through
the email's day), else the BD follow-up cadence (settings.bd_cadence, quarterly: 91 days). A Real conversation with
anyone there after the email ends it at once, and so does a restore (only emails from the restore day count). A
Friday batch reads it as of the Monday its list starts. It only stops new picks: a row left open still carries over (carried rows skip the priority exclusions, #1012).
The Done tab shows the later of the cadence date and the hold-off's end. A Maintenance account is never held off
(its 120 days restart from the email, #994).

Seams: the pure rule (priority.hold_off_until and its browser twin BDCore.holdOffUntil, through the shared table
of tests/test_bd_core_js.py), the BD HTTP API (the real app, a real Postgres, Google faked, Claude a stand-in) for
the Friday batch (POST /api/bd/admin/weekly/run), Give me another (POST /api/bd/week/ten-more) and the Done tab
(GET /api/bd/contacts/accounts?category=done).

The fixture seed (bd/ops/fixture_seed.py), today Wed 2026-11-04: Avery (1) owns Dana 21, the only person at
Prairie Ridge Builders LLC (10, a BD account; answered call Oct 20, voicemail 102 on Mon Nov 2), Marisa 23
(Cottonwood 12), Priya 25 (Cedar Creek 14), Lena 27 (Bluestem 16) and the maintenance people Hal 30 and Nora 31
at Kaw Valley (17). Avery's Friday batch 201 (week of Nov 2) holds 301 (Kaw Valley, open), 302 (Prairie Ridge,
open) and 303 (Cedar Creek, done). Release day is Mon Nov 2 here, so voicemail 102 makes Dana's email due.
Everything is made up.

Criteria -> tests:
  1 hold-off: own cadence, BD default, Friday batch and Give me another, carried row, the twin
      test_hold_off_until_in_python, test_the_hold_off_exclusion_in_python, test_new_picks_in_python,
      test_the_friday_batch_skips_the_account_after_its_rounds_email,
      test_without_the_email_the_same_friday_batch_picks_it,
      test_give_me_another_skips_it_until_the_bd_cadence_comes_round,
      test_the_persons_own_cadence_sets_the_end,
      test_the_friday_batch_reads_the_hold_off_as_of_its_lists_monday,
      test_a_held_off_row_left_open_still_carries_over,
      test_a_maintenance_account_is_never_held_off,
      tests/test_bd_core_js.py test_hold_off_until, test_the_hold_off_exclusion,
      test_new_picks_leave_a_held_off_company_out_until_its_end_day
  2 a Real conversation ends it
      test_a_real_conversation_ends_the_hold_off_at_once, test_a_real_conversation_with_anyone_there_ends_it
  3 next_week, due next Monday with no new try, every account
      test_a_maintenance_accounts_second_email_that_week_waits_for_monday,
      tests/test_bd_no_answer_email.py test_after_the_save_a_new_try_that_week_waits_for_next_monday,
      tests/test_bd_no_answer_kinds.py test_the_own_email_fills_the_companys_week
  4 the Done tab's later date, never "waiting" while held off
      test_the_done_tab_shows_the_hold_offs_end_when_it_is_later,
      test_the_done_tab_never_says_waiting_while_the_hold_off_applies,
      test_the_done_tab_shows_the_cadence_date_when_it_is_later
  5 archived: nothing due, 409; the count never reads contacts.archived_at; the restore day
      test_an_archived_account_owes_no_email_and_preview_and_save_answer_409,
      test_the_count_never_reads_a_persons_old_archived_at, test_after_a_restore_only_tries_from_that_day_count,
      test_a_restore_after_the_saved_email_ends_the_hold_off
  6 one email per round across owners
      test_the_first_rounds_email_restarts_the_count_so_blair_gets_no_second_email
  7 glossary
      test_the_glossary_says_what_the_hold_off_does
"""
from __future__ import annotations

import datetime as dt
import pathlib

import pytest

from bd import appsettings, hold_off, priority, weekly
from bd import no_answer as na
from test_bd_core_js import HOLD_EXCLUSION_CASES, HOLD_OFF_CASES, HOLD_PEOPLE, TODAY
from test_bd_gmail_api import claude, connect, google, ok, on, refused  # noqa: F401
from test_bd_no_answer_email import (AVERY, BLAIR, DANA, EMERY, KAW_VALLEY, PRAIRIE, PRAIRIE_NAME, PRAIRIE_ROW,
                                     PREVIEW, SAVE, WORDS, jo, log, release)

ROOT = pathlib.Path(__file__).resolve().parents[2]
NORA = 31
HEADER = "/api/bd/contacts/%d/gmail-draft"
HEADER_WORDS = {"subject": "Checking in", "body": "Hi Dana,\n\nChecking in about the warehouse floor."}
HOLD_END = "2027-02-03"          # Wed Nov 4 + 91 days (quarterly)
DONE = "/api/bd/contacts/accounts?category=done"


@pytest.fixture
def due(on, bd_seeded, bd_db):
    """Release day Mon Nov 2: Dana's voicemail 102 makes Prairie Ridge's email due, Avery's."""
    return release(bd_db, "2026-11-02")


def emailed(client, bd_client, kind="no_answer"):
    """Prairie Ridge's round's email on Wed Nov 4, of `kind`."""
    if kind == "own_email":
        return log(client, kind="email", outcome=None, direction="out")
    connect(bd_client, client)
    if kind == "header_draft":
        return ok(client.post(HEADER % DANA, json=dict(HEADER_WORDS, interaction_id=None)))
    return ok(client.post(SAVE, json=dict(WORDS, contact_id=DANA)))


def done(client, task_id=PRAIRIE_ROW):
    ok(client.post("/api/bd/tasks/%d/done" % task_id, json={}))


def friday(bd_as_user, bd_db, bd_today, day="2026-11-06"):
    """Avery's Friday batch for the next week, built by an admin's run on `day`: [(company, carried from)]."""
    bd_today(day)
    batch = ok(bd_as_user(EMERY).post("/api/bd/admin/weekly/run", json={"owner": AVERY}))["batches"][0]["id"]
    return [(r["company_id"], r["carried_from_task_id"]) for r in bd_db.execute(
        "select c.company_id, t.carried_from_task_id from bd.tasks t join bd.contacts c on c.id = t.contact_id"
        " where t.batch_id = %s order by t.id", (batch,)).fetchall()]


def presses(client, bd_db):
    """Give me another until nobody is left: the companies it added, in order."""
    out = []
    for _ in range(20):
        r = client.post("/api/bd/week/ten-more", json={})
        if r.status_code == 409:
            return out
        tid = ok(r)["task_id"]
        out.append(bd_db.execute("select c.company_id from bd.tasks t join bd.contacts c on c.id = t.contact_id"
                                 " where t.id = %s", (tid,)).fetchone()["company_id"])
    raise AssertionError("Give me another never ran out")


def own_cadence(bd_db, cid, word, until="2027-03-01"):
    bd_db.execute("update bd.contacts set cadence_override = %s, cadence_override_until = %s where id = %s",
                  (word, until, cid))


def done_line(client, company=PRAIRIE):
    items = ok(client.get(DONE))["items"]
    (found,) = [x for x in items if x["id"] == company]
    return found


# ── the pure rule, in Python, row for row with the browser twin ─────────────────────────────────────
@pytest.mark.parametrize("cid, args, want", HOLD_OFF_CASES, ids=[c[0] for c in HOLD_OFF_CASES])
def test_hold_off_until_in_python(cid, args, want):
    assert priority.hold_off_until(*args) == want


@pytest.mark.parametrize("cid, c, facts, excluded, why", HOLD_EXCLUSION_CASES, ids=[c[0] for c in HOLD_EXCLUSION_CASES])
def test_the_hold_off_exclusion_in_python(cid, c, facts, excluded, why):
    got = priority.score(c, facts, TODAY)
    assert (got["excluded"], got["exclude_reason"]) == (excluded, why)
    assert (got["score"], got["reasons"]) == (40, ["Never contacted"])


@pytest.mark.parametrize("today, want", [(TODAY, [2, 3, 4, 5, 6]), (HOLD_END, [1, 2, 3, 4, 5, 6])])
def test_new_picks_in_python(today, want):
    ranked = weekly.rank_contacts(HOLD_PEOPLE, {}, today)
    assert sorted(p["contact_id"] for p in weekly.pick_weekly(ranked)) == want
    assert sorted(p["contact_id"] for p in weekly.pick_next(ranked)) == want


def test_the_rules_cadence_words_are_the_settings_words():
    """priority keeps its own copy so it stays pure: it must never drift from appsettings'."""
    assert priority.CADENCE_FREQ == appsettings.CADENCE_FREQ


# ── 1. the Friday batch and Give me another ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("kind", ["no_answer", "header_draft", "own_email"])
def test_the_friday_batch_skips_the_account_after_its_rounds_email(due, bd_as_user, bd_client, bd_db, bd_today, kind):
    avery = bd_as_user(AVERY)
    if kind == "own_email":
        release(bd_db, "2026-11-03")          # voicemail 102 no longer counts: the "I sent it" email is the try
    emailed(avery, bd_client, kind)
    done(avery)
    picked = friday(bd_as_user, bd_db, bd_today)
    assert PRAIRIE not in [co for co, _ in picked]
    assert len(picked) >= 4, "the rest of Avery's list is still picked"


def test_without_the_email_the_same_friday_batch_picks_it(due, bd_as_user, bd_db, bd_today):
    done(bd_as_user(AVERY))
    assert (PRAIRIE, None) in friday(bd_as_user, bd_db, bd_today)


def test_give_me_another_skips_it_until_the_bd_cadence_comes_round(due, bd_as_user, bd_client, bd_db, bd_today):
    avery = bd_as_user(AVERY)
    emailed(avery, bd_client)
    bd_today("2027-02-02")
    assert PRAIRIE not in presses(avery, bd_db)
    bd_today(HOLD_END)
    assert PRAIRIE in presses(avery, bd_db)


def test_the_persons_own_cadence_sets_the_end(due, bd_as_user, bd_client, bd_db, bd_today):
    """Dana has "every month until March": Prairie Ridge comes back in a month (Dec 4), not in three."""
    own_cadence(bd_db, DANA, "monthly")
    avery = bd_as_user(AVERY)
    emailed(avery, bd_client)
    bd_today("2026-12-03")
    assert PRAIRIE not in presses(avery, bd_db)
    bd_today("2026-12-04")
    assert PRAIRIE in presses(avery, bd_db)


@pytest.mark.parametrize("saved, picked", [("2026-11-02T16:00:00-06:00", True), ("2026-11-03T16:00:00-06:00", False)],
                         ids=["ends_on_the_lists_monday", "ends_on_its_tuesday"])
def test_the_friday_batch_reads_the_hold_off_as_of_its_lists_monday(due, bd_as_user, bd_client, bd_db, bd_today,
                                                                     saved, picked):
    """Dana is weekly. The email saved Mon Nov 2 ends the hold-off Mon Nov 9, so Fri Nov 6's batch for the week of
    Nov 9 takes Prairie Ridge; saved Tue Nov 3 it ends Tue Nov 10, and that batch leaves it out."""
    own_cadence(bd_db, DANA, "weekly")
    avery = bd_as_user(AVERY)
    emailed(avery, bd_client)
    bd_db.execute("update bd.no_answer_emails set saved_at = %s where company_id = %s", (saved, PRAIRIE))
    done(avery)
    end = dt.date.fromisoformat(saved[:10]) + dt.timedelta(days=7)
    assert hold_off.load(bd_db, [PRAIRIE]) == {PRAIRIE: end}
    assert ((PRAIRIE, None) in friday(bd_as_user, bd_db, bd_today)) is picked


def test_a_held_off_row_left_open_still_carries_over(due, bd_as_user, bd_client, bd_db, bd_today):
    emailed(bd_as_user(AVERY), bd_client)
    picked = friday(bd_as_user, bd_db, bd_today)
    assert [x for x in picked if x[0] == PRAIRIE] == [(PRAIRIE, PRAIRIE_ROW)], "carried once, never picked again"


def test_a_maintenance_account_is_never_held_off(due, bd_as_user, bd_db):
    """Kaw Valley's second "I sent it" email To Nora is its round's email (own_email), but a Maintenance account
    waits on its 120 days instead; Prairie Ridge's own email holds it off."""
    release(bd_db, "2026-11-03")
    avery = bd_as_user(AVERY)
    for _ in range(2):
        log(avery, cid=NORA, kind="email", outcome=None, direction="out")
    assert na.for_company(bd_db, KAW_VALLEY, AVERY)["kind"] == "own_email"
    assert hold_off.load(bd_db, [KAW_VALLEY, PRAIRIE]) == {}
    log(avery, kind="email", outcome=None, direction="out")
    assert hold_off.load(bd_db, [KAW_VALLEY, PRAIRIE]) == {PRAIRIE: dt.date(2027, 2, 3)}


# ── 2. a Real conversation ends it ──────────────────────────────────────────────────────────────────
def test_a_real_conversation_ends_the_hold_off_at_once(due, bd_as_user, bd_client, bd_db, bd_today):
    avery = bd_as_user(AVERY)
    emailed(avery, bd_client)
    bd_today("2026-11-11")
    assert PRAIRIE not in presses(avery, bd_db)
    log(avery, kind="email", outcome=None, direction="in", summary="Call me next week.")
    assert presses(avery, bd_db) == [PRAIRIE]


def test_a_real_conversation_with_anyone_there_ends_it(due, bd_as_user, bd_client, bd_db, bd_today):
    """Jo is Blair's, at Avery's Prairie Ridge: her email to Blair ends the hold-off on Avery's list too."""
    jid = jo(bd_db)
    avery = bd_as_user(AVERY)
    emailed(avery, bd_client)
    done(avery)
    bd_today("2026-11-05")
    log(bd_as_user(BLAIR), cid=jid, kind="email", outcome=None, direction="in")
    assert (PRAIRIE, None) in friday(bd_as_user, bd_db, bd_today)


# ── 3. one email a week, for every account ──────────────────────────────────────────────────────────
def test_a_maintenance_accounts_second_email_that_week_waits_for_monday(due, bd_as_user, bd_client, bd_db, bd_today):
    """Nora's 2 tries make Kaw Valley's email due; saved, then Ruth's 2 tries the same week wait for Monday."""
    ruth = bd_db.execute("insert into bd.contacts (company_id, name, email, phone, category, owner_id, source) values"
                         " (%s, 'Ruth Example', 'ruth@kawvalley.example.com', '785-555-0112', 'maintenance', %s,"
                         " 'manual') returning id", (KAW_VALLEY, AVERY)).fetchone()["id"]
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    for _ in range(2):
        log(avery, cid=NORA)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=NORA)))
    log(avery, cid=ruth)
    later = log(avery, cid=ruth, kind="voicemail", outcome=None)
    email = later["no_answer_email"]
    assert (email["state"], email["contact_id"], email["tries"]) == ("next_week", ruth, 2)
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=ruth)), 409, na.WEEK_USED)
    bd_today("2026-11-09")
    email = na.for_company(bd_db, KAW_VALLEY, AVERY)
    assert (email["state"], email["contact_id"]) == ("due", ruth), "due on Monday with no new try"


# ── 4. the Done tab ─────────────────────────────────────────────────────────────────────────────────
def test_the_done_tab_shows_the_hold_offs_end_when_it_is_later(due, bd_as_user, bd_client):
    """Dana's cadence date is Jan 19 (Oct 20 + 91); the hold-off ends Feb 3."""
    avery = bd_as_user(AVERY)
    done(avery)
    assert (done_line(avery)["due_again_from"], done_line(avery)["waiting"]) == ("2027-01-19", False)
    emailed(avery, bd_client)
    x = done_line(avery)
    assert (x["tab"], x["due_again_from"], x["waiting"]) == ("bd", HOLD_END, False)


def test_the_done_tab_never_says_waiting_while_the_hold_off_applies(due, bd_as_user, bd_client, bd_db, bd_today):
    """Dana's last live talk moved to Jun 1: her cadence date (Aug 31) has passed, so without the hold-off the line
    would read "Due, waiting for a spot on the 10"."""
    bd_db.execute("update bd.interactions set occurred_at = '2026-06-01T10:00:00-05:00' where id = 101")
    avery = bd_as_user(AVERY)
    done(avery)
    assert done_line(avery)["waiting"] is True
    emailed(avery, bd_client)
    assert (done_line(avery)["due_again_from"], done_line(avery)["waiting"]) == (HOLD_END, False)
    bd_today("2027-02-02")
    assert (done_line(avery)["due_again_from"], done_line(avery)["waiting"]) == (HOLD_END, False)
    bd_today("2027-02-04")
    assert done_line(avery)["waiting"] is True, "the hold-off is over: back to the cadence rule"


def test_the_done_tab_shows_the_cadence_date_when_it_is_later(due, bd_as_user, bd_db):
    """Avery's "I sent it" email To Jo (weekly until March) holds Prairie Ridge off until Nov 11; Dana's cadence
    date, Jan 19, is later and stays."""
    release(bd_db, "2026-11-03")
    jid = jo(bd_db)
    own_cadence(bd_db, jid, "weekly")
    avery = bd_as_user(AVERY)
    log(avery, cid=jid, kind="email", outcome=None, direction="out")
    assert hold_off.load(bd_db, [PRAIRIE])[PRAIRIE].isoformat() == "2026-11-11"
    done(avery)
    assert (done_line(avery)["due_again_from"], done_line(avery)["waiting"]) == ("2027-01-19", False)


# ── 5. archived, and the restore day ────────────────────────────────────────────────────────────────
def test_an_archived_account_owes_no_email_and_preview_and_save_answer_409(due, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": True}))
    assert na.for_company(bd_db, PRAIRIE, AVERY) is None
    restore = "Restore %s first." % PRAIRIE_NAME
    refused(avery.post(PREVIEW, json={"contact_id": DANA}), 409, restore)
    refused(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)), 409, restore)


def test_an_archived_account_is_never_held_off(due, bd_as_user, bd_client, bd_db):
    """Emailed, then archived: it is on no list, so it is not held off either."""
    avery = bd_as_user(AVERY)
    emailed(avery, bd_client)
    assert hold_off.load(bd_db, [PRAIRIE]) == {PRAIRIE: dt.date(2027, 2, 3)}
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": True}))
    assert hold_off.load(bd_db, [PRAIRIE]) == {}


@pytest.mark.parametrize("kind", ["no_answer", "own_email"])
def test_a_restore_after_the_saved_email_ends_the_hold_off(due, bd_as_user, bd_client, bd_db, bd_today, kind):
    """On restore the cadence starts fresh from the restore day (#1018): an email before it holds nothing off, of
    either kind, and Give me another takes Prairie Ridge again."""
    if kind == "own_email":
        release(bd_db, "2026-11-03")
    avery = bd_as_user(AVERY)
    emailed(avery, bd_client, kind)
    assert PRAIRIE in hold_off.load(bd_db, [PRAIRIE])
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": True}))
    bd_today("2026-11-05")
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": False}))
    assert hold_off.load(bd_db, [PRAIRIE]) == {}
    bd_today("2026-11-09")
    assert PRAIRIE in presses(avery, bd_db)


def test_the_count_never_reads_a_persons_old_archived_at(due, bd_as_user, bd_db):
    """contacts.archived_at went inert with #1017: a value left there changes nothing."""
    bd_db.execute("update bd.contacts set archived_at = '2026-10-01T10:00:00-05:00' where id = %s", (DANA,))
    email = na.for_company(bd_db, PRAIRIE, AVERY)
    assert (email["id"], email["state"]) == (102, "due")


def test_after_a_restore_only_tries_from_that_day_count(due, bd_as_user, bd_db, bd_today):
    avery = bd_as_user(AVERY)
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": True}))
    bd_today("2026-11-05")
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": False}))
    assert na.for_company(bd_db, PRAIRIE, AVERY) is None, "Monday's voicemail is before the restore day"
    log(avery, occurred_at="2026-11-04T15:00:00-06:00")
    assert na.for_company(bd_db, PRAIRIE, AVERY) is None, "back-dated before the restore day: still no try"
    iid = log(avery)["interaction"]["id"]
    assert na.for_company(bd_db, PRAIRIE, AVERY)["id"] == iid


# ── 6. one email per round, whoever owns the people ─────────────────────────────────────────────────
def test_the_first_rounds_email_restarts_the_count_so_blair_gets_no_second_email(due, bd_as_user, bd_client, bd_db,
                                                                                bd_today):
    jid = jo(bd_db)
    avery, blair = bd_as_user(AVERY), bd_as_user(BLAIR)
    log(blair, cid=jid)                                       # Jo, Blair's: a second try in Avery's round
    connect(bd_client, avery)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=DANA)))
    email = na.for_company(bd_db, PRAIRIE, BLAIR)
    assert (email["state"], email["owner"]["id"], email["for_me"], email["tries"]) == ("saved", AVERY, False, 0)
    refused(blair.post(PREVIEW, json={"contact_id": jid}), 409, na.NOTHING_DUE)
    bd_today("2026-11-09")
    assert na.for_company(bd_db, PRAIRIE, BLAIR) is None, "next week too: Jo's try was answered by Avery's email"


# ── 7. the words ────────────────────────────────────────────────────────────────────────────────────
def test_the_glossary_says_what_the_hold_off_does():
    text = (ROOT / "GLOSSARY.md").read_text(encoding="utf-8")
    entry = lambda name: text.split("**%s**:" % name, 1)[1].split("\n**", 1)[0]       # noqa: E731
    assert "held off after its round's email" in entry("Give me another")
    assert "later of" in entry("Done tab") and "hold-off" in entry("Done tab")
    assert "hold-off" in entry("Real conversation")
