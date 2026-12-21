"""Customer questions and chasing (#975, spec #967): what the bell raises on its own clock.

Seam 1, through the real feed with a fake portal and a fake clock in Central (bell_world):

  * A Customer question nobody on staff has answered for 4 office hours (GLOSSARY: Monday to
    Friday, 7 AM to 5 PM Central) is raised again as Urgent, for the Project's estimator and the
    Estimating head (decisions 1 and 20 on #967). A typed staff reply clears it, and so does the
    card's Handled button. The portal's slim status read says when the oldest unanswered question
    was asked; the portal leaves out an out-of-office and never counts its signed-contract row as
    an answer (the portal's own tests prove that half).
  * A deposit still not in 7 days after approval is a Normal item for Billing (decision 10).
  * The portal's outbox gives three more Normal items: Follow-ups done, each "Decide the other
    scopes" reminder, and a Revision that cleared an approval with a deposit already in.
  * The system marks a card read when the fact behind it clears: a question answered, a deposit
    received.
  * Launch day stays quiet: what is already overdue at the first run is recorded read.

"A Customer's pause ended" is the Project scan's (#972, test_bell_worker.py's
test_a_sent_proposals_pause_ending_is_a_normal_item_for_its_estimator).
"""
from datetime import datetime, timedelta

import pytest

import bell
import notification_routing as routing
import notification_store
import project_facts
from bell_world import ADMIN, KYLE, KYLENE, RJ, WILL, client, launch  # noqa: F401
from bell_world import world as _world  # noqa: F401

CT = project_facts.biz_tz()


def central(day, hour, minute=0):
    """A moment in December 2026, Central. Dec 18 is a Friday, Dec 21 the Monday after."""
    return datetime(2026, 12, day, hour, minute, tzinfo=CT)


@pytest.fixture
def world(_world):
    _world.roles(billing=[KYLENE], company_owner=[WILL], estimating_head=[ADMIN])
    return _world


def events(world, type_):
    return [e for e in world.store.get("notification_events", []) if e["type"] == type_]


def rows_of(world, ev):
    return sorted((r["person_email"], r["level"], r.get("read_by"))
                  for r in world.store["notifications"] if r["event_id"] == ev["id"])


def people(world, ev):
    return sorted(p for p, _lvl, _by in rows_of(world, ev))


def sent_job(world, pid="p1", name="Jayhawk", **row):
    world.project(pid, name)
    world.sent(pid, name, estimator_email=KYLE, **row)
    return next(r for r in world.portal_rows if r["proposal_id"] == pid)


def ask(world, row, at=None):
    """The Customer asks a question: the outbox row, and the portal's status read now names it
    as the oldest unanswered one (unless an older one is still waiting)."""
    at = at or world.now
    world.customer_message(row["proposal_id"], row["project_name"], at=at)
    if not row.get("oldest_unanswered_at"):
        row["oldest_unanswered_at"] = at.isoformat()
    row["unanswered"] = int(row.get("unanswered") or 0) + 1


def reply(row):
    """A typed staff reply: the portal's status read has nothing unanswered on it any more."""
    row["oldest_unanswered_at"] = None
    row["unanswered"] = 0


def escalations(world):
    return events(world, "question_unanswered")


# ── the unanswered question ────────────────────────────────────────────────
def test_a_friday_430_question_is_urgent_at_1030_monday_for_the_estimator_and_the_head(world):
    world.now = central(18, 16, 30)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.tick()
    world.now = central(21, 10, 29)
    world.tick()
    assert escalations(world) == [], "raised before 4 office hours had passed"

    world.now = central(21, 10, 30)
    world.tick()

    [ev] = escalations(world)
    assert ev["level"] == routing.URGENT
    assert project_facts.to_central(ev["occurred_at"]) == central(21, 10, 30)
    assert people(world, ev) == sorted([ADMIN, KYLE])
    head = world.card("admin", "Jayhawk")
    assert head["pinned"] and head["level"] == "urgent" and head["unread"]
    assert head["body"] == "No staff reply in 4 office hours · asked Fri Dec 18, 4:30 PM"
    assert head["link"] == "/portal.html?open=p1&sec=chat"
    assert head["id"] in world.bell("admin")["popups"], "the Estimating head gets the pop-up"
    assert world.bell("rj")["cards"] == [] and world.bell("will")["cards"] == []


def test_a_7pm_friday_question_starts_counting_at_7am_monday(world):
    world.now = central(18, 19, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(21, 10, 59)
    world.tick()
    assert escalations(world) == []
    world.now = central(21, 11, 0)
    world.tick()
    assert len(escalations(world)) == 1


def test_a_typed_staff_reply_clears_the_escalation_and_the_question(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 13, 0)
    world.tick()
    assert world.card("kyle", "Jayhawk")["pinned"]

    reply(row)
    world.now = central(15, 13, 5)
    world.tick()

    [ev] = escalations(world)
    assert rows_of(world, ev) == [(ADMIN, "urgent", "system"), (KYLE, "urgent", "system")]
    [question] = events(world, "customer_question")
    assert all(by == "system" for _p, _l, by in rows_of(world, question)), \
        "the answered question still waits for a person"
    kyle = world.card("kyle", "Jayhawk")
    assert not kyle["pinned"] and not kyle["unread"]
    assert world.bell("kyle")["badge"] == 0 and world.bell("admin")["badge"] == 0
    world.now = central(15, 15, 0)
    world.tick()
    assert len(escalations(world)) == 1, "the cleared escalation came back"


def test_a_reply_inside_the_4_hours_means_no_escalation_and_the_question_is_read(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.tick()
    world.now = central(15, 11, 0)
    reply(row)
    world.tick()
    world.now = central(15, 16, 0)
    world.tick()
    assert escalations(world) == []
    assert not world.card("kyle", "Jayhawk")["unread"]


def test_a_question_followed_only_by_the_signed_contract_row_still_escalates(world):
    """The approval writes the signed contract as a staff text; the portal never counts it as an
    answer, so its status read still names the question, and the bell believes it."""
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 9, 30)
    world.approved("p1", "Jayhawk")
    world.tick()
    world.now = central(15, 13, 0)
    world.tick()
    assert people(world, escalations(world)[0]) == sorted([ADMIN, KYLE])


def test_a_later_question_still_waiting_keeps_the_older_answered_ones_read(world):
    """Two questions, the first answered, the second not: the first card line is read by the
    system, the second still waits (the portal's oldest unanswered is the second)."""
    world.now = central(15, 8, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.tick()
    world.now = central(15, 9, 0)
    row["oldest_unanswered_at"] = None
    ask(world, row)
    world.tick()
    first, second = sorted(events(world, "customer_question"), key=lambda e: e["id"])
    assert all(by == "system" for _p, _l, by in rows_of(world, first))
    assert all(by is None for _p, _l, by in rows_of(world, second))
    assert world.card("kyle", "Jayhawk")["pinned"]


def test_a_new_question_after_a_reply_escalates_on_its_own_clock(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 13, 0)
    world.tick()
    reply(row)
    world.now = central(16, 8, 0)
    ask(world, row)
    world.tick()
    assert len(escalations(world)) == 1
    world.now = central(16, 12, 0)
    world.tick()
    assert len(escalations(world)) == 2
    assert world.card("admin", "Jayhawk")["pinned"]


def test_the_handled_button_clears_it_for_everyone_and_it_does_not_come_back(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 13, 0)
    card = world.card("kyle", "Jayhawk")
    assert card["handle"] is True, "an escalated question offers Handled"

    out = world.post("kyle", "handled", {"card": card["id"]})

    assert out["ok"] and out["found"] is True
    [ev] = escalations(world)
    assert rows_of(world, ev) == [(ADMIN, "urgent", "system"), (KYLE, "urgent", "system")]
    assert not world.card("admin", "Jayhawk")["pinned"]
    assert world.card("kyle", "Jayhawk").get("handle") is False
    world.now = central(16, 13, 0)
    world.tick()
    assert len(escalations(world)) == 1 and not world.card("admin", "Jayhawk")["unread"]


def test_handled_before_the_4_hours_means_no_escalation_later(world):
    """A phone call answered it: Handled on the question's own card, before the 4 hours."""
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    card = world.card("kyle", "Jayhawk")
    assert card["handle"] is True and card["pinned"]
    world.post("kyle", "handled", {"card": card["id"]})
    assert not world.card("kyle", "Jayhawk")["unread"]
    world.now = central(15, 16, 0)
    world.tick()
    assert escalations(world) == []
    assert world.bell("admin")["cards"] == []


def test_handled_on_a_card_that_is_not_yours_changes_nothing(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    kyle = world.card("kyle", "Jayhawk")
    out = world.post("rj", "handled", {"card": kyle["id"]})
    assert out["found"] is False
    assert world.card("kyle", "Jayhawk")["pinned"]


def test_a_card_with_no_open_question_offers_no_handled(world):
    sent_job(world)
    launch(world)
    world.opened("p1", "Jayhawk")
    assert world.card("kyle", "Jayhawk")["handle"] is False


def test_while_the_portal_cannot_be_read_nothing_is_escalated_or_cleared(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.tick()
    world.portal_down = True
    world.now = central(15, 14, 0)
    world.tick()
    assert escalations(world) == [], "raised from a status read the portal did not give"
    world.portal_down = False
    world.tick()
    assert len(escalations(world)) == 1


def test_an_out_of_office_is_never_a_question(world):
    """The portal writes no outbox row for an out-of-office and leaves it out of the oldest
    unanswered time, so the status read names nothing and nothing rings."""
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.now = central(15, 16, 0)
    world.tick()
    assert escalations(world) == [] and world.bell("kyle")["cards"] == []


def test_a_handled_question_still_waiting_after_90_days_is_not_raised_again(world):
    """Retention keeps the Handled line a question still waiting rests on: deleting it would
    raise the same question again as news. The closed escalation itself may go."""
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 13, 0)
    world.post("kyle", "handled", {"card": world.card("kyle", "Jayhawk")["id"]})
    world.outbox.clear()                        # the portal prunes what the cursor passed
    world.now += timedelta(days=91)
    world.tick()                                # the day's retention runs here
    world.tick()
    assert len(events(world, "question_handled")) == 1, "the Handled line was deleted"
    assert all(by == "system" for ev in escalations(world) for _p, _l, by in rows_of(world, ev))
    assert len(escalations(world)) <= 1
    assert world.bell("kyle")["badge"] == 0 and world.bell("admin")["badge"] == 0


# ── Handled, after review (#975) ─────────────────────────────────────────────
def handled(world, who="kyle", title="Jayhawk"):
    card = world.card(who, title)
    assert card["handle"] is True, "Handled is not offered"
    return world.post(who, "handled", {"card": card["id"]})


def test_after_handled_a_new_question_gets_its_own_4_office_hours(world):
    """The portal's oldest unanswered time stays on the handled question until somebody types a
    reply, so the second question is timed from its own line (story 37)."""
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 10, 0)
    handled(world)
    world.now = central(15, 11, 0)
    ask(world, row)
    assert row["oldest_unanswered_at"] == central(15, 9, 0).isoformat()
    world.tick()
    world.now = central(15, 14, 59)
    world.tick()
    assert escalations(world) == []

    world.now = central(15, 15, 0)
    world.tick()

    [ev] = escalations(world)
    assert people(world, ev) == sorted([ADMIN, KYLE])
    head = world.card("admin", "Jayhawk")
    assert head["pinned"] and head["body"] == \
        "No staff reply in 4 office hours · asked Tue Dec 15, 11:00 AM"


def test_handled_twice_and_a_third_question_still_rings(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 10, 0)
    handled(world)
    world.now = central(15, 11, 0)
    ask(world, row)
    world.now = central(15, 12, 0)
    handled(world)
    world.now = central(15, 16, 30)
    world.tick()
    assert escalations(world) == []
    assert world.card("kyle", "Jayhawk")["handle"] is False

    world.now = central(16, 8, 0)
    ask(world, row)
    world.now = central(16, 12, 0)
    world.tick()
    assert len(escalations(world)) == 1


def test_handled_is_still_offered_after_the_estimator_reads_the_question(world):
    """Kyle clicks the card to read the question, then answers it by phone: the button must not
    vanish at the moment he read it, or the 4-hour escalation fires anyway."""
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 9, 5)
    world.post("kyle", "read", {"card": world.card("kyle", "Jayhawk")["id"]})
    card = world.card("kyle", "Jayhawk")
    assert not card["unread"] and card["handle"] is True

    handled(world)
    world.now = central(15, 13, 0)
    world.tick()
    assert escalations(world) == []


def test_handled_is_offered_when_a_newer_line_is_the_cards_newest(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 9, 30)
    world.opened("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")
    assert card["kind"] != "customer_question" and card["handle"] is True


def test_billing_holding_the_card_for_a_deposit_line_cannot_press_handled(world):
    """Kylene has the Project's card from the deposit item, not from the question: Handled is
    neither offered to her nor accepted from her, and Kyle's question still escalates."""
    world.now = central(15, 10, 0)
    row = approved_job(world, central(1, 9, 0))
    launch(world)
    ask(world, row)
    kylene = world.card("kylene", "Jayhawk")
    assert kylene["handle"] is False

    out = world.post("kylene", "handled", {"card": kylene["id"]})

    assert out["found"] is False
    assert events(world, "question_handled") == []
    assert world.card("kyle", "Jayhawk")["pinned"]
    world.now = central(15, 14, 0)
    world.tick()
    assert people(world, escalations(world)[0]) == sorted([ADMIN, KYLE])


def test_handled_while_the_status_read_is_down_still_holds(world):
    """The question came in through the outbox while the status read failed: Handled is still
    offered (the line is unread) and still stops the escalation, without the status read."""
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    world.down_paths.add("/api/admin/proposal-status")
    ask(world, row)
    handled(world)
    world.down_paths.clear()
    world.now = central(15, 13, 0)
    world.tick()
    assert escalations(world) == []
    assert world.bell("admin")["cards"] == []


def test_an_escalation_a_handled_press_missed_is_closed_by_the_next_scan(world, monkeypatch):
    """A scan records the escalation while Handled is being pressed, after it collected the lines
    to close: the Handled line still says the question is dealt with, so the next scan closes it."""
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 13, 0)
    world.tick()
    real = notification_store.close_events
    monkeypatch.setattr(notification_store, "close_events", lambda ids, now=None: 0)
    handled(world)
    monkeypatch.setattr(notification_store, "close_events", real)
    [ev] = escalations(world)
    assert all(by is None for _p, _l, by in rows_of(world, ev))

    world.now = central(15, 13, 5)
    world.tick()

    assert rows_of(world, ev) == [(ADMIN, "urgent", "system"), (KYLE, "urgent", "system")]


# ── unknown is not answered; clocks from two machines ───────────────────────
def test_while_the_portal_cannot_count_the_unanswered_an_escalation_stays_open(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    world.now = central(15, 13, 0)
    world.tick()
    [ev] = escalations(world)
    row.update(unanswered=None, oldest_unanswered_at=None)      # the portal's count failed

    world.now = central(15, 13, 5)
    world.tick()

    assert all(by is None for _p, _l, by in rows_of(world, ev)), "closed on an unknown count"
    [question] = events(world, "customer_question")
    assert all(by is None for _p, _l, by in rows_of(world, question))
    assert world.card("kyle", "Jayhawk")["pinned"]


def test_a_question_the_portal_cannot_count_is_never_raised(world):
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    row["unanswered"] = None
    world.now = central(15, 16, 0)
    world.tick()
    assert escalations(world) == []


def test_a_question_line_stamped_just_before_the_portals_own_time_stays_open(world):
    """The outbox line and the message are stamped by two clocks: a line 30 seconds older than
    the portal's oldest unanswered time is that same question, still waiting."""
    world.now = central(15, 9, 0)
    row = sent_job(world)
    launch(world)
    ask(world, row)
    row["oldest_unanswered_at"] = (central(15, 9, 0) + timedelta(seconds=30)).isoformat()
    world.now = central(15, 9, 5)
    world.tick()
    [question] = events(world, "customer_question")
    assert all(by is None for _p, _l, by in rows_of(world, question))


def test_a_question_newer_than_the_status_read_is_not_closed_as_answered(world):
    """The status read was made a moment before the question was saved, so it says nothing
    waits: a line that new is left for the next scan, which sees the question."""
    world.now = central(15, 9, 0)
    sent_job(world, unanswered=0, oldest_unanswered_at=None)
    launch(world)
    world.customer_message("p1", "Jayhawk", at=world.now - timedelta(seconds=20))
    world.tick()
    [question] = events(world, "customer_question")
    assert all(by is None for _p, _l, by in rows_of(world, question))
    world.now = central(15, 9, 10)
    world.tick()                                # still nothing waiting: it was answered
    assert all(by == "system" for _p, _l, by in rows_of(world, question))


def test_a_question_already_overdue_at_launch_is_recorded_read(world):
    """Story 86: launch day starts quiet. The question was asked two days before the bell first
    ran; its escalation is recorded, by the system, already read: no pin, no badge, no email."""
    world.now = central(15, 10, 0)
    sent_job(world, oldest_unanswered_at=central(11, 9, 0).isoformat(), unanswered=1)
    launch(world)
    [ev] = escalations(world)
    assert all(by == "system" for _p, _l, by in rows_of(world, ev))
    assert world.bell("kyle")["badge"] == 0 and world.bell("kyle")["urgent"] == 0
    assert world.bell("admin")["popups"] == []


# ── the deposit still not in ───────────────────────────────────────────────
def approved_job(world, at, **row):
    return sent_job(world, proposal_status="approved", approved_at=at.isoformat(),
                    deposit_status="pending", deposit_required=True, **row)


def test_a_deposit_not_in_7_days_after_approval_is_a_normal_item_for_billing(world):
    world.now = central(15, 10, 0)
    approved_job(world, central(15, 9, 0))
    launch(world)
    world.now = central(22, 8, 59)
    world.tick()
    assert events(world, "deposit_unpaid") == []

    world.now = central(22, 9, 0)
    world.tick()

    [ev] = events(world, "deposit_unpaid")
    assert ev["level"] == routing.NORMAL and people(world, ev) == [KYLENE]
    card = world.card("kylene", "Jayhawk")
    assert card["level"] == "normal" and not card["pinned"] and card["unread"]
    assert card["body"] == "Deposit not in yet 7 days after approval · approved Dec 15"
    assert world.bell("kylene")["badge"] == 1
    assert world.bell("kyle")["cards"] == [] and world.bell("will")["cards"] == []
    world.now = central(23, 9, 0)
    world.tick()
    assert len(events(world, "deposit_unpaid")) == 1, "raised again the next day"


def test_a_deposit_received_marks_the_card_read(world):
    world.now = central(15, 10, 0)
    row = approved_job(world, central(15, 9, 0))
    launch(world)
    world.now = central(22, 10, 0)
    world.tick()
    row["deposit_status"] = "received"
    world.tick()
    [ev] = events(world, "deposit_unpaid")
    assert rows_of(world, ev) == [(KYLENE, "normal", "system")]
    assert world.bell("kylene")["badge"] == 0


def test_a_deposit_on_its_way_still_counts_until_it_arrives(world):
    world.now = central(15, 10, 0)
    approved_job(world, central(15, 9, 0))
    world.portal_rows[0]["deposit_status"] = "submitted"
    launch(world)
    world.now = central(22, 10, 0)
    card = world.card("kylene", "Jayhawk")
    assert card["body"] == ("Deposit not in yet 7 days after approval · details sent, not "
                            "received · approved Dec 15")


def test_a_job_with_no_deposit_is_never_chased(world):
    world.now = central(15, 10, 0)
    approved_job(world, central(15, 9, 0))
    world.portal_rows[0]["deposit_required"] = False
    launch(world)
    world.now = central(28, 10, 0)
    world.tick()
    assert events(world, "deposit_unpaid") == []


def test_a_portal_that_does_not_say_whether_a_deposit_is_due_chases_nothing(world):
    """An older portal's status read has no `deposit_required`: unknown is not "due", so a job
    that takes no deposit is never chased by mistake while the two repos ship one after the other."""
    world.now = central(15, 10, 0)
    approved_job(world, central(15, 9, 0))
    del world.portal_rows[0]["deposit_required"]
    launch(world)
    world.now = central(28, 10, 0)
    world.tick()
    assert events(world, "deposit_unpaid") == []


def test_a_no_deposit_job_with_an_invoice_raised_anyway_is_chased(world):
    """Staff deciding after the fact that money is due (the digest's and the board's rule)."""
    world.now = central(15, 10, 0)
    approved_job(world, central(15, 9, 0))
    world.portal_rows[0].update(deposit_required=False,
                                deposit_requested_at=central(16, 9, 0).isoformat())
    launch(world)
    world.now = central(22, 10, 0)
    world.tick()
    assert len(events(world, "deposit_unpaid")) == 1


def test_a_revision_that_clears_the_approval_closes_the_unpaid_item(world):
    world.now = central(15, 10, 0)
    row = approved_job(world, central(15, 9, 0))
    launch(world)
    world.now = central(22, 10, 0)
    world.tick()
    row.update(proposal_status="sent", approved_at=None)
    world.tick()
    [ev] = events(world, "deposit_unpaid")
    assert rows_of(world, ev) == [(KYLENE, "normal", "system")]


def test_a_lost_proposal_that_keeps_its_approval_time_is_not_chased(world):
    world.now = central(15, 10, 0)
    approved_job(world, central(15, 9, 0))
    world.portal_rows[0]["proposal_status"] = "closed_lost"
    launch(world)
    world.now = central(28, 10, 0)
    world.tick()
    assert events(world, "deposit_unpaid") == []


def test_a_fact_already_recorded_is_not_built_again_every_scan(world, monkeypatch):
    """Building an item reads the Projects list (and each Project past it); a deposit never
    marked received holds for weeks, and the scan runs every few minutes."""
    import bell_outbox
    built = []
    real = bell_outbox.summaries_for
    monkeypatch.setattr(bell_outbox, "summaries_for",
                        lambda pids: built.append(list(pids)) or real(pids))
    world.now = central(15, 10, 0)
    approved_job(world, central(1, 9, 0))
    launch(world)
    assert built == [["p1"]]
    for minutes in (5, 10, 15):
        world.now = central(15, 10, minutes)
        world.tick()
    assert built == [["p1"]]
    assert len(events(world, "deposit_unpaid")) == 1


def test_retention_lets_a_settled_item_go_and_keeps_one_still_holding(world):
    """Retention keeps only the timers' events whose fact still holds: a deposit since received
    goes after 90 days, one still not in stays (deleting it would chase it again as new)."""
    world.now = central(15, 10, 0)
    paid = approved_job(world, central(15, 9, 0))
    approved_job(world, central(15, 9, 0), pid="p2", name="Sysco")
    launch(world)
    world.now = central(22, 10, 0)
    world.tick()
    assert len(events(world, "deposit_unpaid")) == 2
    paid["deposit_status"] = "received"
    world.tick()
    world.post("kylene", "read", {"card": world.card("kylene", "Sysco")["id"]})

    world.now += timedelta(days=91)
    world.tick()                                # the day's retention runs here
    world.tick()

    left = events(world, "deposit_unpaid")
    assert [e["proposal_id"] for e in left] == ["p2"]
    assert world.bell("kylene")["badge"] == 0


def test_a_deposit_already_overdue_at_launch_is_recorded_read(world):
    world.now = central(15, 10, 0)
    approved_job(world, central(1, 9, 0))
    launch(world)
    [ev] = events(world, "deposit_unpaid")
    assert rows_of(world, ev) == [(KYLENE, "normal", "system")]
    assert world.bell("kylene")["badge"] == 0


# ── the portal's outbox: follow-ups done, the scope decision, a cleared approval ──
def test_follow_ups_done_is_a_normal_item_for_the_estimator(world):
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "followups_done", actor_kind="system", project="Jayhawk",
                     step="not_opened", sent=2, emailed=[KYLE])
    card = world.card("kyle", "Jayhawk")
    assert card["level"] == "normal" and card["unread"] and not card["pinned"]
    assert card["body"] == "Follow-ups done, call them now · they haven't opened it"
    assert card["link"] == "/portal.html?open=p1&sec=followup"
    [ev] = events(world, "followups_done")
    assert people(world, ev) == [KYLE]


def test_a_scope_groups_follow_ups_done_opens_the_scope_the_portal_names(world):
    """The group's note lives on its home scope, which may be approved or paused: the card opens
    the open scope the portal's email button opens."""
    sent_job(world, "s1", "Acme Labs")
    launch(world)
    world.outbox_row("s1", "followups_done", actor_kind="system", project="Acme Labs",
                     step="not_opened", sent=2, emailed=[KYLE], link_proposal_id="s2")
    assert world.card("kyle", "Acme Labs")["link"] == "/portal.html?open=s2&sec=followup"


def test_decide_the_other_scopes_is_raised_again_with_each_reminder(world):
    sent_job(world, "s1", "Acme Labs")
    launch(world)
    world.outbox_row("s1", "scope_decision", actor_kind="system", project="Acme Labs",
                     reminder=0, scopes=["Lab 1", "Lab 2"], link_proposal_id="s2")
    card = world.card("kyle", "Acme Labs")
    assert card["body"] == "Decide the other scopes: Lab 1, Lab 2"
    assert card["link"] == "/portal.html?open=s2&sec=followup"
    world.post("kyle", "read", {"card": card["id"]})
    assert not world.card("kyle", "Acme Labs")["unread"]

    world.outbox_row("s1", "scope_decision", actor_kind="system", project="Acme Labs",
                     reminder=1, scopes=["Lab 1", "Lab 2"], link_proposal_id="s2")

    card = world.card("kyle", "Acme Labs")
    assert card["unread"] and card["level"] == "normal"
    assert card["body"] == "Decide the other scopes: Lab 1, Lab 2 · reminder 1"
    assert len(events(world, "decide_scopes")) == 2


def test_a_scope_decision_without_a_named_scope_opens_its_own_proposal(world):
    sent_job(world, "s1", "Acme Labs")
    launch(world)
    world.outbox_row("s1", "scope_decision", actor_kind="system", project="Acme Labs",
                     reminder=0, scopes=[])
    card = world.card("kyle", "Acme Labs")
    assert card["link"] == "/portal.html?open=s1&sec=followup"
    assert card["body"] == "Decide the other scopes"


def test_a_scope_id_from_the_portal_never_escapes_its_query_value(world):
    sent_job(world, "s1", "Acme Labs")
    launch(world)
    world.outbox_row("s1", "scope_decision", actor_kind="system", project="Acme Labs",
                     reminder=0, scopes=["Lab 1"], link_proposal_id="s2&sec=x#y")
    assert world.card("kyle", "Acme Labs")["link"] == \
        "/portal.html?open=s2%26sec%3Dx%23y&sec=followup"


def test_a_gc_projects_scope_decision_opens_the_gc_board(world):
    world.project("g1", "Hangar", audience="gc")
    world.sent("g1", "Hangar", estimator_email=KYLE)
    launch(world)
    world.outbox_row("g1", "scope_decision", actor_kind="system", project="Hangar",
                     reminder=0, scopes=["Bay 2"], link_proposal_id="g1")
    link = world.card("kyle", "Hangar")["link"]
    assert link.split("?")[0] == bell._board_link("g1", {"audience": "gc"}).split("?")[0]
    assert link.split("?")[0] != "/portal.html"


def test_the_portals_follow_up_tasks_are_not_read_any_more(world, monkeypatch):
    """Each reminder is its own outbox row now, so the task list is nobody's bell source."""
    asked = []
    portal = bell._HOOKS["portal"]

    def spy(path, method="GET", body=None):
        asked.append(path.partition("?")[0])
        return portal(path, method, body)
    monkeypatch.setitem(bell._HOOKS, "portal", spy)
    world.followup_tasks.append({"id": 7, "stage": "decision", "proposal_id": "p1",
                                 "project_name": "Jayhawk", "due_at": "2026-12-01T12:00:00Z"})
    sent_job(world)
    launch(world)
    world.tick()
    assert "/api/admin/followup-tasks" not in asked
    assert world.bell("kyle")["cards"] == []


def test_a_revision_clearing_an_approval_after_a_deposit_tells_the_estimator_and_billing(world):
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "approval_cleared", actor_kind="staff", actor_email=RJ,
                     project="Jayhawk", revision_no=2, deposit_status="received", by=RJ)
    world.tick()
    [ev] = events(world, "approval_cleared")
    assert ev["level"] == routing.NORMAL and people(world, ev) == sorted([KYLE, KYLENE])
    card = world.card("kylene", "Jayhawk")
    assert card["body"] == "Revision 2 cleared the approval · the deposit was received · by RJ"
    assert card["level"] == "normal" and not card["pinned"]


def test_the_new_rules_are_routed_as_the_spec_says():
    assert routing.RULES["question_unanswered"].level == routing.URGENT
    assert routing.RULES["question_unanswered"].to == (routing.ESTIMATOR, routing.ESTIMATING_HEAD)
    assert routing.RULES["deposit_unpaid"].level == routing.NORMAL
    assert routing.RULES["deposit_unpaid"].to == (routing.BILLING,)
    assert routing.RULES["followups_done"].to == (routing.ESTIMATOR,)
    assert routing.RULES["approval_cleared"].to == (routing.ESTIMATOR, routing.BILLING)
    assert routing.RULES["decide_scopes"].level == routing.NORMAL


# ── office hours ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("start, due", [
    (central(15, 9, 0), central(15, 13, 0)),        # a Tuesday morning: same day
    (central(15, 15, 0), central(16, 9, 0)),        # 2 hours today, 2 tomorrow
    (central(18, 16, 30), central(21, 10, 30)),     # Friday 4:30 PM: Monday 10:30 AM
    (central(18, 19, 0), central(21, 11, 0)),       # Friday 7 PM: from Monday 7 AM
    (central(19, 12, 0), central(21, 11, 0)),       # a Saturday: from Monday 7 AM
    (central(15, 5, 0), central(15, 11, 0)),        # before opening: from 7 AM
    (central(15, 17, 0), central(16, 11, 0)),       # at closing: from tomorrow 7 AM
])
def test_four_office_hours_after(start, due):
    assert project_facts.add_office_hours(start, 4) == due
