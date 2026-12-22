"""The Urgent email and quiet hours (#976, spec #967, decisions 2 and 9).

Seam 1, through the real feed with a fake portal and a fake clock in Central (bell_world). The fake
portal's staff alert endpoint (POST /api/admin/staff-alert) records what the tool asked it to send.

  * Each Urgent row is emailed ONCE (its emailed at is stamped), through the portal's staff alert
    endpoint, naming its notify step.
  * Only to people the portal did not already email about the same moment (the outbox row's
    "emailed" list; a held night-time email counts as emailed there).
  * Only if the card is still unread 15 minutes after the bell got it. Read within 15 minutes means
    no email.
  * Quiet hours (GLOSSARY): a weekday 8 PM to 7 AM Central, and the whole weekend. An email that
    falls in them waits until 7 AM, and goes then only if the card is still unread. The card still
    shows the real time.
  * A recipient with no sign-in is emailed at once (no 15-minute wait; quiet hours still hold it)
    and gets no bell card.
  * Launch day stays quiet: rows recorded as the first run's baseline are never emailed.
  * BELL_URGENT_EMAIL_ENABLED=off (staging's default) sends nothing, and so does the worker off.
"""
from datetime import datetime, timedelta

import pytest

import notification_store
import project_facts
from bell_world import ADMIN, GONE, KYLE, KYLENE, WILL, launch  # noqa: F401
from bell_world import world as _world  # noqa: F401

CT = project_facts.biz_tz()
OUTSIDE = "owner@partner.example"      # on a role list, with no Treadwell sign-in


def central(day, hour, minute=0):
    """December 2026, Central. Dec 15 is a Tuesday, Dec 18 a Friday, Dec 21 the Monday after."""
    return datetime(2026, 12, day, hour, minute, tzinfo=CT)


@pytest.fixture
def world(_world, monkeypatch):
    monkeypatch.delenv("BELL_URGENT_EMAIL_ENABLED", raising=False)
    _world.roles(billing=[KYLENE], company_owner=[WILL], estimating_head=[ADMIN])
    return _world


def sent_job(world, pid="p1", name="Jayhawk", **row):
    world.project(pid, name)
    world.sent(pid, name, estimator_email=KYLE, **row)


def at(world, when):
    world.now = when
    world.tick()


def asked(world):
    return [(a["step"], sorted(a["to"])) for a in world.alerts]


def rows(world, person):
    return [r for r in world.store.get("notifications", []) if r["person_email"] == person]


# ── once, 15 minutes later, to whoever the portal did not email ─────────────
def test_an_unread_question_is_emailed_once_15_minutes_later(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "customer_message", actor_email="dana@customer.example",
                     project="Jayhawk", source="chat", author="dana@customer.example",
                     preview="When can you start?", emailed=[])
    at(world, central(15, 10, 1))
    at(world, central(15, 10, 15))
    assert world.alerts == [], "not before 15 minutes"
    at(world, central(15, 10, 16))
    assert asked(world) == [("question", [KYLE])]
    [alert] = world.alerts
    assert alert["title"] == "Dana · Jayhawk", "who wrote it, then the Project"
    assert alert["body"] == "When can you start?"
    assert alert["link"].startswith("/portal.html?open=p1")
    assert alert["proposal_id"] == "p1" and alert["is_test"] is False
    at(world, central(15, 10, 30))
    at(world, central(15, 14, 0))
    assert len(world.alerts) == 1, "each Urgent row is emailed once"
    [row] = [r for r in rows(world, KYLE) if r["level"] == "urgent"]
    assert row["emailed_at"] and row.get("read_at") is None, "the card stays pinned and unread"


def test_nobody_the_portal_already_emailed_is_emailed_again(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.outbox[-1]["emailed"] = [KYLE]
    at(world, central(15, 10, 1))
    at(world, central(15, 12, 0))
    assert world.alerts == []


def test_an_approval_goes_only_to_the_people_the_portal_left_out(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE])
    at(world, central(15, 10, 1))
    at(world, central(15, 10, 20))
    assert asked(world) == [("approved", sorted([KYLENE, WILL]))]


def test_a_card_read_within_15_minutes_is_not_emailed(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    card = world.card("kylene", "Jayhawk", tick=False)
    world.now = central(15, 10, 10)
    world.post("kylene", "read", {"card": card["id"]})
    at(world, central(15, 10, 20))
    assert asked(world) == [("approved", sorted([KYLE, WILL]))], "Kylene read it in time"


def test_a_closed_pop_up_is_seen_not_read_and_is_still_emailed(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    feed = world.bell("kyle", tick=False)
    world.post("kyle", "seen", {"card": feed["popups"][0], "up_to": 0})
    at(world, central(15, 10, 20))
    assert asked(world) == [("question", [KYLE])]


# ── quiet hours ──────────────────────────────────────────────────────────────
def test_a_10pm_question_shows_10pm_and_is_emailed_at_7am_if_still_unread(world):
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.now = central(15, 22, 0)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 22, 1))
    assert world.card("kyle", "Jayhawk", tick=False)["time_label"] == "10:00 PM"
    at(world, central(15, 23, 0))
    at(world, central(16, 6, 59))
    assert world.alerts == [], "quiet hours: nothing before 7 AM"
    at(world, central(16, 7, 0))
    assert asked(world) == [("question", [KYLE])]


def test_a_10pm_question_read_before_7am_is_never_emailed(world):
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.now = central(15, 22, 0)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 22, 1))
    card = world.card("kyle", "Jayhawk", tick=False)
    world.now = central(16, 6, 30)
    world.post("kyle", "read", {"card": card["id"]})
    at(world, central(16, 7, 0))
    at(world, central(16, 9, 0))
    assert world.alerts == []


def test_a_friday_night_question_waits_for_monday_7am(world):
    world.now = central(18, 15, 0)
    sent_job(world)
    launch(world)
    world.now = central(18, 21, 0)
    world.customer_message("p1", "Jayhawk")
    at(world, central(18, 21, 1))
    at(world, central(19, 9, 0))
    at(world, central(20, 12, 0))
    assert world.alerts == [], "the weekend is quiet all day"
    at(world, central(21, 7, 0))
    assert asked(world) == [("question", [KYLE])]


# ── recipients with no sign-in ───────────────────────────────────────────────
def test_a_recipient_with_no_sign_in_is_emailed_at_once_and_gets_no_card(world):
    world.roles(company_owner=[WILL, OUTSIDE])
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE, KYLENE, WILL])
    at(world, central(15, 10, 1))
    assert asked(world) == [("approved", [OUTSIDE])], "at once, not after 15 minutes"
    assert not [c for c in world.store.get("notification_cards", [])
                if c["person_email"] == OUTSIDE], "no bell card"
    [row] = rows(world, OUTSIDE)
    assert row["emailed_at"] and row["read_by"] == "system", "closed once the email went"
    at(world, central(15, 11, 0))
    assert len(world.alerts) == 1


def test_a_recipient_with_no_sign_in_the_portal_emailed_gets_nothing(world):
    world.roles(company_owner=[WILL, OUTSIDE])
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE, KYLENE, WILL, OUTSIDE])
    at(world, central(15, 10, 1))
    at(world, central(15, 11, 0))
    assert world.alerts == [] and rows(world, OUTSIDE) == []


def test_a_recipient_with_no_sign_in_waits_out_quiet_hours(world):
    world.roles(company_owner=[WILL, OUTSIDE])
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.now = central(15, 23, 0)
    world.approved("p1", "Jayhawk", emailed=[KYLE, KYLENE, WILL])
    at(world, central(15, 23, 1))
    assert world.alerts == []
    at(world, central(16, 7, 0))
    assert asked(world) == [("approved", [OUTSIDE])]


def test_only_fixture_users_are_emailed_when_the_server_is_limited(world, monkeypatch):
    monkeypatch.setenv("BELL_WORKER_ONLY", ",".join([KYLE, KYLENE, WILL]))
    world.roles(company_owner=[WILL, OUTSIDE])
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE, KYLENE, WILL])
    at(world, central(15, 10, 1))
    at(world, central(15, 11, 0))
    assert world.alerts == [], "an outside address is never a fixture user"


def test_a_paused_account_on_a_role_list_is_never_emailed(world):
    """A paused or removed account HAS a sign-in, just not an active one: it is left out, as the
    bell leaves it out, never treated as a person with no sign-in."""
    world.roles(company_owner=[WILL, GONE])
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE, KYLENE, WILL])
    at(world, central(15, 10, 1))
    at(world, central(15, 11, 0))
    assert world.alerts == [] and rows(world, GONE) == []


def test_an_urgent_item_only_for_people_with_no_sign_in_is_still_emailed(world):
    world.roles(billing=[OUTSIDE], company_owner=[OUTSIDE], estimating_head=[])
    world.now = central(15, 10, 0)
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=GONE)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[])
    at(world, central(15, 10, 1))
    assert asked(world) == [("approved", [OUTSIDE])]


def test_the_portal_is_told_who_has_no_sign_in(world):
    world.roles(company_owner=[WILL, OUTSIDE])
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE, KYLENE])
    at(world, central(15, 10, 1))
    at(world, central(15, 10, 20))
    assert asked(world) == [("approved", [OUTSIDE]), ("approved", [WILL])]
    assert world.alerts[0]["no_sign_in"] == [OUTSIDE]
    assert world.alerts[1]["no_sign_in"] == [], "Will has a bell to open"


def test_more_than_20_people_go_in_groups_of_20(world):
    many = ["owner%02d@partner.example" % i for i in range(23)]
    world.roles(company_owner=many)
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE, KYLENE])
    at(world, central(15, 10, 1))
    sizes = [len(a["to"]) for a in world.alerts]
    assert sizes == [20, 3]
    assert sorted(e for a in world.alerts for e in a["to"]) == many


def test_an_address_the_portal_refuses_is_dropped_and_the_rest_still_go(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE])
    at(world, central(15, 10, 1))
    world.alert_invalid.add(WILL)
    at(world, central(15, 10, 20))
    assert asked(world) == [("approved", sorted([KYLENE, WILL]))]
    at(world, central(15, 10, 40))
    at(world, central(15, 12, 0))
    assert len(world.alerts) == 1, "a refused address is not asked about again"
    [row] = [r for r in rows(world, WILL) if r["level"] == "urgent"]
    assert row["email_due_at"] is None and row.get("emailed_at") is None


def test_an_alert_the_portal_refuses_outright_is_not_retried_for_12_hours(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE])
    at(world, central(15, 10, 1))
    world.alert_status = 400
    at(world, central(15, 10, 20))
    at(world, central(15, 10, 40))
    at(world, central(15, 12, 0))
    assert len(world.alerts) == 1, "a 400 is the request, not the weather"


def test_an_old_moment_caught_up_late_is_not_emailed(world):
    """The worker off for a day: the outbox catch-up records yesterday's question now. Its card
    shows, but its email is too late to be any use and is dropped."""
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk", at=central(14, 10, 0))
    at(world, central(15, 10, 0))
    at(world, central(15, 10, 20))
    assert world.alerts == []
    assert world.card("kyle", "Jayhawk", tick=False), "the card still shows"


def test_a_friday_night_question_is_not_too_old_on_monday_morning(world):
    world.now = central(18, 15, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk", at=central(18, 21, 0))
    world.now = central(18, 21, 0)
    at(world, central(18, 21, 1))
    at(world, central(21, 7, 0))
    assert asked(world) == [("question", [KYLE])]


def test_a_server_that_needs_a_fixture_list_sends_nothing_without_one(world, monkeypatch):
    monkeypatch.setenv("BELL_URGENT_EMAIL_NEEDS_ONLY", "on")
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    at(world, central(15, 10, 20))
    assert world.alerts == [], "switched on without BELL_WORKER_ONLY: nobody is emailed"
    monkeypatch.setenv("BELL_WORKER_ONLY", KYLE)
    at(world, central(15, 10, 40))
    assert asked(world) == [("question", [KYLE])]


def test_retention_closes_a_no_sign_in_ledger_row_that_was_never_sent(world, monkeypatch):
    """With the email switched off, the ledger row of a person with no sign-in is never sent, and
    no card of theirs leads retention to it. Once it is too late to send, retention closes it."""
    monkeypatch.setenv("BELL_URGENT_EMAIL_ENABLED", "off")
    world.roles(company_owner=[WILL, OUTSIDE])
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE, KYLENE, WILL])
    at(world, central(15, 10, 1))
    [row] = rows(world, OUTSIDE)
    assert row.get("read_at") is None
    active = [KYLE, WILL, KYLENE, ADMIN]
    notification_store.retention(active, now=central(17, 9, 0))
    assert rows(world, OUTSIDE)[0].get("read_at") is None, \
        "not yet: a weekend of quiet hours could still be ahead of it"
    notification_store.retention(active, now=central(18, 11, 0))
    assert rows(world, OUTSIDE)[0]["read_by"] == "system"


# ── launch, switches, failures ───────────────────────────────────────────────
def test_what_exists_at_launch_is_never_emailed(world):
    world.now = central(15, 10, 0)
    world.project("p1", "Jayhawk", deadline="2026-12-10")      # overdue already
    launch(world)
    at(world, central(15, 11, 0))
    assert world.alerts == []


def test_an_overdue_bid_date_after_launch_is_emailed_on_the_bell_alert_step(world):
    world.now = central(15, 10, 0)
    world.project("p1", "Jayhawk", deadline="2026-12-15")
    launch(world)
    at(world, central(16, 0, 1))          # overdue from midnight, in quiet hours
    at(world, central(16, 6, 59))
    assert world.alerts == []
    at(world, central(16, 7, 0))
    assert asked(world) == [("bell_alert", [KYLE])]


def test_switched_off_nothing_is_emailed(world, monkeypatch):
    monkeypatch.setenv("BELL_URGENT_EMAIL_ENABLED", "off")
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    at(world, central(15, 11, 0))
    assert world.alerts == []


def test_the_worker_off_emails_nothing(world, monkeypatch):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    monkeypatch.setenv("BELL_WORKER_ENABLED", "off")
    at(world, central(15, 11, 0))
    assert world.alerts == []


def test_a_portal_that_cannot_send_is_asked_again_later_and_emails_once(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    world.down_paths.add("/api/admin/staff-alert")
    at(world, central(15, 10, 20))
    at(world, central(15, 10, 21))
    assert world.alerts == []
    world.down_paths.clear()
    at(world, central(15, 10, 25))
    assert world.alerts == [], "tried again after a pause, not every minute"
    at(world, central(15, 10, 36))
    assert asked(world) == [("question", [KYLE])]
    at(world, central(15, 10, 50))
    assert len(world.alerts) == 1


def test_a_portal_that_reaches_some_people_asks_again_for_the_rest(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.approved("p1", "Jayhawk", emailed=[KYLE])
    at(world, central(15, 10, 1))
    world.alert_fail.add(WILL)
    at(world, central(15, 10, 20))
    assert asked(world) == [("approved", sorted([KYLENE, WILL]))]
    world.alert_fail.clear()
    at(world, central(15, 10, 40))
    assert asked(world)[-1] == ("approved", [WILL])
    at(world, central(15, 11, 30))
    assert len(world.alerts) == 2


def test_an_email_long_past_its_time_is_dropped_not_sent(world, monkeypatch):
    """The worker off for a day (or the switch turned on late) never sends yesterday's emails."""
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    monkeypatch.setenv("BELL_URGENT_EMAIL_ENABLED", "off")
    at(world, central(15, 10, 20))
    monkeypatch.setenv("BELL_URGENT_EMAIL_ENABLED", "on")
    at(world, central(16, 10, 0))
    assert world.alerts == []
    [row] = [r for r in rows(world, KYLE) if r["level"] == "urgent"]
    assert row["email_due_at"] is None and row.get("emailed_at") is None
    assert row.get("read_at") is None, "the card itself is still pinned"


def test_a_test_project_says_so(world):
    world.now = central(15, 10, 0)
    world.project("p1", "Jayhawk", is_test=True)
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    at(world, central(15, 10, 20))
    assert world.alerts[0]["is_test"] is True


def test_the_store_lists_due_rows_only_once_their_time_has_come(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    at(world, central(15, 10, 1))
    assert notification_store.due_emails(central(15, 10, 10)) == []
    due = notification_store.due_emails(central(15, 10, 17))
    assert [r["person_email"] for r in due] == [KYLE]
    assert due[0]["event"]["type"] == "customer_question"
    assert notification_store.due_emails(central(15, 10, 17) + timedelta(days=1)) != []


def test_staging_keeps_the_urgent_email_off_unless_switched_on():
    import pathlib
    compose = (pathlib.Path(__file__).resolve().parents[2] / "docker-compose.staging.yml").read_text()
    assert "BELL_URGENT_EMAIL_ENABLED=${BELL_URGENT_EMAIL_ENABLED:-off}" in compose
    assert "- BELL_URGENT_EMAIL_NEEDS_ONLY=on\n" in compose.replace("\r\n", "\n"), \
        "staging refuses to send unless BELL_WORKER_ONLY names the fixture users"
    import bell_email
    assert bell_email.ALERT_STEP == "bell_alert"


@pytest.mark.parametrize("when,quiet", [
    (central(15, 19, 59), False), (central(15, 20, 0), True), (central(16, 6, 59), True),
    (central(16, 7, 0), False), (central(19, 12, 0), True), (central(21, 7, 0), False)])
def test_quiet_hours_are_8pm_to_7am_and_the_weekend(when, quiet):
    assert project_facts.in_quiet_hours(when) is quiet
    assert project_facts.after_quiet_hours(when) == (
        when if not quiet else project_facts.after_quiet_hours(when))
    if quiet:
        assert project_facts.after_quiet_hours(when).hour == 7
        assert project_facts.after_quiet_hours(when).weekday() < 5
