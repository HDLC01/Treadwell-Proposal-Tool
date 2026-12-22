"""Failures and System alerts (#977, spec #967, decisions 6, 9, 10, 11, 19 and 22).

Seam 1, through the real feed with a fake portal, a fake clock in Central (bell_world) and a fake
system alert sender (the tool's own email path, system_email) that records what it was asked to send.

  * The portal's outbox failure rows reach the right people at the right level: a delivery that
    failed, bounced or was marked spam (Urgent, the sender and the Project's estimator, the sender
    even though it was their own action), a staff reply's email that failed (Urgent, its sender), a
    deposit invoice that failed (Urgent, Billing and the estimator), a signed contract not built or
    saved (Urgent, the admin and the estimator), ACH refused (Urgent, the admin and Billing), and
    Normal items for the admin: a Customer's email lost, team emails failed, follow-up emails that
    keep failing. A row about no one Proposal lands on a System card nobody else sees.
  * ACH refused and a contract not built are emailed at once at night (decision 9), and a failed
    send is tried again 15 minutes later, not at 7 AM.
  * A System alert goes to the System alerts list only, as an Urgent card, and is emailed at once,
    even at 2 AM and with the portal down, through the tool's own path; once per outage, with an
    Info line when the source recovers.
  * The sources: the Claude sign-in (both places that run the CLI), the Raken sign-in, the Google
    calendar sign-in (each raised with that module's own lock released), a BasisBoard cut-off,
    BasisBoard or the portal down for 30 minutes, the portal's follow-up worker stopped, a scheduled
    backup run with no success stamp (weekdays at 12 PM and 4 PM, so never on a weekend).
  * A store read that fails is asked again, never taken as "no outage"; one source's slow write
    never holds up another source.
  * Normal items for the admin: the morning Raken refresh failed, a new account's first sign-in.
    Info: a role or access change, a Notification role list change among them.
  * Staging: BELL_SYSTEM_EMAIL_ENABLED off sends nothing, and BELL_WORKER_ONLY limits it.
"""
import pathlib
from datetime import datetime, timedelta

import httpx
import pytest

import basisboard_client as bb
import drafts
import main
import notification_store
import profiles
import project_calendar as pc
import project_facts
import pva_refresh_worker
import raken
import supabase_client
import system_alerts
import system_email
from bell_world import ADMIN, KYLE, KYLENE, RJ, TOKENS, WILL, client, launch  # noqa: F401
from bell_world import world as _world  # noqa: F401

CT = project_facts.biz_tz()
ICONS = (pathlib.Path(__file__).resolve().parents[2] / "frontend" / "js" / "icons.js").read_text(
    encoding="utf-8")


def central(day, hour, minute=0):
    """December 2026, Central. Dec 15 is a Tuesday."""
    return datetime(2026, 12, day, hour, minute, tzinfo=CT)


@pytest.fixture
def world(_world, monkeypatch, tmp_path):
    for name in ("BELL_URGENT_EMAIL_ENABLED", "BELL_URGENT_EMAIL_NEEDS_ONLY",
                 "BELL_SYSTEM_EMAIL_ENABLED", "BELL_BACKUP_SLOTS", "BELL_BACKUP_GRACE_HOURS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SYSTEM_ALERT_RESEND_KEY", "re_test_system")
    monkeypatch.setenv("SYSTEM_ALERT_FROM", "Treadwell alerts <alerts@example.test>")
    monkeypatch.setenv("BELL_BACKUP_STAMP", str(tmp_path / "backup_last_ok"))
    _world.stamp = tmp_path / "backup_last_ok"
    _world.system_mail = []
    _world.system_mail_status = 200

    def post(payload):
        _world.system_mail.append(dict(payload))
        return _world.system_mail_status
    monkeypatch.setattr(system_email, "_post", post)
    _world.roles(billing=[KYLENE], company_owner=[WILL], estimating_head=[KYLE],
                 system_alerts=[ADMIN])
    system_alerts.reset_for_tests()
    yield _world
    system_alerts.reset_for_tests()


def sent_job(world, pid="p1", name="Jayhawk", **row):
    world.project(pid, name)
    world.sent(pid, name, estimator_email=KYLE, **row)


def at(world, when):
    world.now = when
    return world.tick()


def mine(world, who):
    return world.bell(who, tick=False)["cards"]


def card_of(world, who, part):
    hits = [c for c in mine(world, who) if part in (c["title"] + " " + c["body"])]
    assert len(hits) == 1, [(c["title"], c["body"]) for c in mine(world, who)]
    return hits[0]


def levels(world, who):
    return sorted((c["title"], c["level"]) for c in mine(world, who))


def to(world):
    return [m["to"][0] for m in world.system_mail]


# ── the portal's failure rows ────────────────────────────────────────────────
def test_a_failed_delivery_rings_its_sender_and_the_estimator_and_never_says_sent(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "delivery_failed", actor_kind="staff", actor_email=RJ,
                     project="Jayhawk", revision_no=1, reached=0, failed=2, by=RJ)
    at(world, central(15, 10, 1))
    rj = card_of(world, "rj", "Jayhawk")
    assert rj["icon"] == "warning"
    assert rj["level"] == "urgent" and rj["pinned"], "RJ's own failure still reaches RJ"
    assert rj["body"] == "The proposal reached nobody · by RJ"
    assert card_of(world, "kyle", "Jayhawk")["level"] == "urgent"
    assert all("sent" not in c["body"].lower() for c in mine(world, "kyle"))
    assert mine(world, "will") == [] and mine(world, "kylene") == []


@pytest.mark.parametrize("kind,line", [
    ("email_bounced", "Email bounced · dana@customer.example · mailbox full"),
    ("email_complained", "Customer marked our email as spam · dana@customer.example"),
])
def test_a_bounce_and_a_spam_complaint_ring_the_projects_estimator(world, kind, line):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", kind, actor_kind="system", project="Jayhawk",
                     to="dana@customer.example",
                     **({"reason": "mailbox full"} if kind == "email_bounced" else {}))
    at(world, central(15, 10, 1))
    card = card_of(world, "kyle", "Jayhawk")
    assert card["level"] == "urgent" and card["body"] == line
    assert mine(world, "admin") == []


def test_a_bounce_also_rings_whoever_sent_that_proposal(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "email_bounced", actor_kind="system", project="Jayhawk",
                     to="dana@customer.example", reason="mailbox full", sender=RJ)
    at(world, central(15, 10, 1))
    for who in ("kyle", "rj"):
        card = card_of(world, who, "Jayhawk")
        assert card["level"] == "urgent"
        assert card["body"] == "Email bounced · dana@customer.example · mailbox full", \
            "the line never reads as if the sender bounced"
    assert mine(world, "will") == []


def test_a_staff_reply_email_failure_rings_only_its_sender(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "reply_email_failed", actor_kind="staff", actor_email=RJ,
                     project="Jayhawk", failed=1, by=RJ)
    at(world, central(15, 10, 1))
    card = card_of(world, "rj", "Jayhawk")
    assert card["level"] == "urgent"
    assert card["body"] == "Your reply was saved, but its email did not reach 1 contact"
    assert mine(world, "kyle") == []


def test_a_deposit_invoice_failure_rings_billing_and_the_estimator(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "deposit_invoice_failed", actor_kind="system", project="Jayhawk")
    at(world, central(15, 10, 1))
    for who in ("kylene", "kyle"):
        card = card_of(world, who, "Jayhawk")
        assert card["level"] == "urgent"
        assert card["body"] == "The deposit invoice failed to issue on approval"
    assert mine(world, "will") == [] and mine(world, "admin") == []


@pytest.mark.parametrize("step,line", [("not_built", "Signed contract not built"),
                                       ("not_saved", "Signed contract not saved")])
def test_a_signed_contract_not_built_or_saved_rings_the_admin_and_the_estimator(world, step, line):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "contract_failed", actor_kind="system", project="Jayhawk", step=step)
    at(world, central(15, 10, 1))
    for who in ("admin", "kyle"):
        assert card_of(world, who, "Jayhawk")["body"] == line
        assert card_of(world, who, "Jayhawk")["level"] == "urgent"
    assert mine(world, "kylene") == []


def test_ach_refused_rings_the_admin_and_billing(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "ach_refused", actor_email="dana@customer.example", project="Jayhawk")
    at(world, central(15, 10, 1))
    for who in ("admin", "kylene"):
        card = card_of(world, who, "Jayhawk")
        assert card["level"] == "urgent" and "ACH" in card["body"]
    assert mine(world, "kyle") == []


def test_ach_refused_at_night_is_emailed_at_once_not_held_until_7am(world):
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.now = central(15, 22, 0)
    world.outbox_row("p1", "ach_refused", actor_email="dana@customer.example", project="Jayhawk")
    at(world, central(15, 22, 1))
    assert [(a["step"], sorted(a["to"])) for a in world.alerts] == [
        ("bell_alert", sorted([ADMIN, KYLENE]))], "decision 9: ACH refused goes at once at night"
    at(world, central(15, 22, 16))
    assert len(world.alerts) == 1, "once"


def test_ach_refused_in_the_day_waits_15_minutes_unread_like_any_urgent_email(world):
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "ach_refused", actor_email="dana@customer.example", project="Jayhawk")
    at(world, central(15, 10, 1))
    assert world.alerts == []
    at(world, central(15, 10, 17))
    assert [sorted(a["to"]) for a in world.alerts] == [sorted([ADMIN, KYLENE])]


def test_a_night_email_the_portal_fails_is_tried_again_15_minutes_later_not_at_7am(world):
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.now = central(15, 22, 0)
    world.outbox_row("p1", "ach_refused", actor_email="dana@customer.example", project="Jayhawk")
    world.alert_status = 503
    at(world, central(15, 22, 1))
    assert len(world.alerts) == 1
    world.alert_status = 0
    at(world, central(15, 22, 10))
    assert len(world.alerts) == 1, "not every tick"
    at(world, central(15, 22, 17))
    assert len(world.alerts) == 2 and sorted(world.alerts[1]["to"]) == sorted([ADMIN, KYLENE])


def test_a_contract_not_built_at_night_is_not_held_but_a_deposit_invoice_failure_is(world):
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.now = central(15, 22, 0)
    world.outbox_row("p1", "contract_failed", actor_kind="system", project="Jayhawk",
                     step="not_built")
    world.outbox_row("p1", "deposit_invoice_failed", actor_kind="system", project="Jayhawk")
    at(world, central(15, 22, 1))
    at(world, central(15, 22, 20))
    assert sorted(sorted(a["to"]) for a in world.alerts) == [sorted([ADMIN, KYLE])], \
        "the contract went at once; the invoice failure waits for 7 AM"
    at(world, central(16, 7, 0))
    assert sorted(x for a in world.alerts[1:] for x in a["to"]) == sorted([KYLE, KYLENE])


@pytest.mark.parametrize("kind,detail,line", [
    ("inbound_lost", {"from": "dana@customer.example", "stage": "file"},
     "A customer email could not be filed · from dana@customer.example"),
    ("team_email_failed", {"step": "approved", "missed": 2},
     "A team email did not reach 2 of the team · approved"),
    ("followup_email_failing", {"tries": 3}, "Follow-up emails keep failing (3 tries in a row)"),
])
def test_lost_email_team_email_and_followup_failures_are_normal_for_the_admin_alone(
        world, kind, detail, line):
    world.now = central(15, 10, 0)
    launch(world)
    world.outbox_row("", kind, actor_kind="system", **detail)
    at(world, central(15, 10, 1))
    card = card_of(world, "admin", line)
    assert card["level"] == "normal" and not card["pinned"]
    assert world.bell("admin", tick=False)["badge"] == 1
    assert mine(world, "kyle") == []
    assert all(line not in c["body"] for c in world.team("will")["cards"]), \
        "a System card is only for the System alerts list, on All team too"
    at(world, central(15, 11, 0))
    assert world.alerts == [] and world.system_mail == [], "Normal items send no email"


def test_a_failure_row_on_a_project_is_on_that_projects_card(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "followup_email_failing", actor_kind="system", project="Jayhawk",
                     tries=4)
    at(world, central(15, 10, 1))
    assert card_of(world, "admin", "Jayhawk")["body"] == \
        "Follow-up emails keep failing (4 tries in a row)"


def test_the_portal_already_emailed_people_get_no_second_email_for_a_failure(world):
    world.now = central(15, 10, 0)
    sent_job(world)
    launch(world)
    world.outbox_row("p1", "delivery_failed", actor_kind="staff", actor_email=RJ,
                     project="Jayhawk", reached=0, failed=1, by=RJ, emailed=[KYLE])
    at(world, central(15, 10, 1))
    at(world, central(15, 10, 20))
    assert [sorted(a["to"]) for a in world.alerts] == [[RJ]]


# ── System alerts: the admin only, emailed at once through the tool's own path ─
def test_a_system_alert_at_2am_with_the_portal_down_emails_the_admin_at_once(world):
    world.now = central(15, 10, 0)
    launch(world)
    world.portal_down = True
    world.now = central(16, 2, 0)
    assert system_alerts.trouble("claude", world.now) is True
    at(world, central(16, 2, 1))
    assert to(world) == [ADMIN], "at once, in quiet hours, with the portal down"
    [mail] = world.system_mail
    assert mail["subject"] == "System alert: Claude sign-in expired"
    assert "Autofill" in mail["text"] and "<" not in mail["text"].split("\n")[0]
    assert "https://proposals.wetreadwell.com/admin.html" in mail["text"]
    assert world.alerts == [], "never through the portal"
    card = card_of(world, "admin", "Claude sign-in expired")
    assert card["level"] == "urgent" and card["pinned"]
    assert card["icon"] == "warning" and ICONS.count("\n    warning:") == 1, \
        "a card's icon is a js/icons.js name, or it draws nothing"
    for who in ("kyle", "will", "kylene", "rj"):
        assert mine(world, who) == []
        assert all("Claude" not in c["title"] for c in world.team(who)["cards"])
    at(world, central(16, 3, 0))
    subjects = [m["subject"] for m in world.system_mail]
    assert subjects.count("System alert: Claude sign-in expired") == 1, "emailed once"
    assert subjects == ["System alert: Claude sign-in expired",
                        "System alert: Can't reach the portal"], \
        "the portal down since 2:01 is its own alert after 30 minutes"


def test_one_alert_per_outage_and_an_info_line_when_it_recovers(world):
    world.now = central(15, 10, 0)
    launch(world)
    system_alerts.trouble("raken", world.now)
    system_alerts.trouble("raken", central(15, 10, 5))
    system_alerts.trouble("raken", central(15, 11, 0))
    assert len(mine(world, "admin")) == 1
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "system_alert"]) == 1
    assert system_alerts.ok("raken", central(15, 12, 0)) is True
    card = card_of(world, "admin", "Raken")
    assert card["level"] == "info" and card["body"].startswith("Down since 10:00 AM")
    assert card["title"] == "The Raken sign-in works again"
    assert world.bell("admin", tick=False)["urgent"] == 0, "the alert is read by the system"
    assert system_alerts.ok("raken", central(15, 12, 5)) is False, "nothing open any more"
    system_alerts.trouble("raken", central(16, 9, 0))
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "system_alert"]) == 2, "a later failure is a new outage"


def test_an_alert_survives_a_restart_without_being_raised_twice(world):
    world.now = central(15, 10, 0)
    launch(world)
    system_alerts.trouble("google", world.now)
    system_alerts.reset_for_tests()          # a restart
    system_alerts.trouble("google", central(15, 10, 30))
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "system_alert"]) == 1
    system_alerts.reset_for_tests()
    assert system_alerts.ok("google", central(15, 11, 0)) is True


def test_a_system_alert_retries_when_the_tools_mail_fails_and_never_holds_for_quiet_hours(world):
    world.now = central(15, 10, 0)
    launch(world)
    world.system_mail_status = 500
    world.now = central(15, 23, 0)
    system_alerts.trouble("backup", world.now, since=central(15, 8, 0), due=central(15, 16, 0))
    at(world, central(15, 23, 1))
    assert len(world.system_mail) == 1
    world.system_mail_status = 200
    at(world, central(15, 23, 10))
    assert len(world.system_mail) == 1, "tried again 15 minutes later, not every tick"
    at(world, central(15, 23, 17))
    assert len(world.system_mail) == 2 and to(world) == [ADMIN, ADMIN]
    at(world, central(15, 23, 40))
    assert len(world.system_mail) == 2


def test_the_system_email_switch_off_sends_nothing(world, monkeypatch):
    monkeypatch.setenv("BELL_SYSTEM_EMAIL_ENABLED", "off")
    world.now = central(15, 10, 0)
    launch(world)
    system_alerts.trouble("claude", world.now)
    at(world, central(15, 10, 1))
    at(world, central(15, 11, 0))
    assert world.system_mail == []
    assert card_of(world, "admin", "Claude")["level"] == "urgent", "the card still rings"


def test_staging_needs_the_fixture_list_and_emails_only_those_people(world, monkeypatch):
    monkeypatch.setenv("BELL_URGENT_EMAIL_NEEDS_ONLY", "on")
    world.now = central(15, 10, 0)
    launch(world)
    system_alerts.trouble("claude", world.now)
    at(world, central(15, 10, 1))
    assert world.system_mail == [], "no fixture list: nobody is emailed"
    monkeypatch.setenv("BELL_WORKER_ONLY", KYLE)
    system_alerts.reset_for_tests()
    at(world, central(15, 10, 2))
    assert world.system_mail == [], "the admin is not a fixture user"


def test_the_worker_switched_off_sends_no_system_email(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    monkeypatch.setenv("BELL_WORKER_ENABLED", "off")
    system_alerts.trouble("claude", world.now)
    at(world, central(15, 10, 1))
    assert world.system_mail == []


@pytest.mark.parametrize("how", ["portal email off", "portal not configured"])
def test_a_system_alert_is_emailed_without_the_portal_email(world, monkeypatch, how):
    world.now = central(15, 10, 0)
    launch(world)
    if how == "portal email off":
        monkeypatch.setenv("BELL_URGENT_EMAIL_ENABLED", "off")
    else:
        monkeypatch.setattr(main.bell, "_portal_configured", lambda: False)
    system_alerts.trouble("claude", world.now)
    at(world, central(15, 10, 1))
    assert to(world) == [ADMIN], "the tool's own path needs neither"


def test_a_missing_key_is_logged_once(world, monkeypatch, caplog):
    monkeypatch.delenv("SYSTEM_ALERT_RESEND_KEY")
    monkeypatch.setitem(system_email._TOLD, "unset", False)
    with caplog.at_level("WARNING", logger="treadwell.system_email"):
        assert system_email.send(ADMIN, "Backup failed") is False
        assert system_email.send(ADMIN, "Backup failed") is False
    told = [r.getMessage() for r in caplog.records if "SYSTEM_ALERT_RESEND_KEY" in r.getMessage()]
    assert len(told) == 1 and ADMIN not in told[0]


def test_no_system_alert_key_means_the_row_waits(world, monkeypatch):
    monkeypatch.delenv("SYSTEM_ALERT_RESEND_KEY")
    world.now = central(15, 10, 0)
    launch(world)
    system_alerts.trouble("claude", world.now)
    at(world, central(15, 10, 1))
    assert world.system_mail == []
    monkeypatch.setenv("SYSTEM_ALERT_RESEND_KEY", "re_test_system")
    at(world, central(15, 10, 20))
    assert to(world) == [ADMIN]


# ── the sources ──────────────────────────────────────────────────────────────
class _Proc:
    def __init__(self, rc, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def test_the_claude_cli_refusing_its_sign_in_raises_the_claude_alert(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    monkeypatch.setattr(main.subprocess if hasattr(main, "subprocess") else __import__(
        "subprocess"), "run", lambda *a, **k: _Proc(1, "", "Invalid API key · Please run /login"))
    with pytest.raises(RuntimeError):
        main._autofill_via_cli("notes")
    assert card_of(world, "admin", "Claude")["level"] == "urgent"
    monkeypatch.setattr(__import__("subprocess"), "run",
                        lambda *a, **k: _Proc(0, '{"ok": true}', ""))
    assert main._autofill_via_cli("notes") == {"ok": True}
    assert card_of(world, "admin", "Claude")["title"] == "The Claude sign-in works again"


def test_an_ordinary_claude_failure_is_not_a_sign_in_alert(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    monkeypatch.setattr(__import__("subprocess"), "run",
                        lambda *a, **k: _Proc(1, "", "Overloaded, try again"))
    with pytest.raises(RuntimeError):
        main._autofill_via_cli("notes")
    assert mine(world, "admin") == []


def _locks_held_when_alerting(monkeypatch, lock):
    """Whether `lock` was held each time a System alert was raised or ended."""
    held = []
    real_trouble, real_ok = system_alerts.trouble, system_alerts.ok

    def trouble(*a, **k):
        held.append(lock.locked())
        return real_trouble(*a, **k)

    def ok(*a, **k):
        held.append(lock.locked())
        return real_ok(*a, **k)
    monkeypatch.setattr(system_alerts, "trouble", trouble)
    monkeypatch.setattr(system_alerts, "ok", ok)
    return held


def test_raken_refusing_its_sign_in_at_renewal_raises_the_raken_alert(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    monkeypatch.setattr(raken, "_require_configured", lambda: None)
    monkeypatch.setitem(raken._ACCESS, "token", None)
    monkeypatch.setitem(raken._ACCESS, "until", 0)
    monkeypatch.setattr(raken, "_stored_refresh_token", lambda: (raken.STATE_CONNECTED, "r1"))
    monkeypatch.setattr(raken, "_write_file", lambda *a, **k: None)
    held = _locks_held_when_alerting(monkeypatch, raken._RENEW_LOCK)

    def refused(form):
        raise raken.SignInExpired()
    monkeypatch.setattr(raken, "_token_request", refused)
    with pytest.raises(raken.SignInExpired):
        raken.access_token()
    assert card_of(world, "admin", "Raken")["level"] == "urgent"
    monkeypatch.setattr(raken, "_token_request",
                        lambda form: {"access_token": "a1", "expires_in": 3600})
    assert raken.access_token() == "a1"
    assert card_of(world, "admin", "Raken")["title"] == "The Raken sign-in works again"
    assert held == [False, False], "raised and ended with the renewal lock released"
    assert raken.access_token() == "a1" and len(held) == 2, "a token in memory asks nothing"


def test_google_refusing_the_calendar_sign_in_raises_the_google_alert(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    answer = {"code": 400, "body": {"error": "invalid_grant"}}

    def google(request):
        return httpx.Response(answer["code"], json=answer["body"])
    src = pc.OAuthUserSource("client-id", "client-secret", "refresh", transport=None)
    held = _locks_held_when_alerting(monkeypatch, src._mint_lock)
    with httpx.Client(transport=httpx.MockTransport(google)) as http:
        with pytest.raises(pc.CalendarError):
            src._access_token(http)
        assert card_of(world, "admin", "Google")["level"] == "urgent"
        answer.update(code=200, body={"access_token": "t", "expires_in": 3600})
        src._backoff_until = 0
        assert src._access_token(http) == "t"
    assert card_of(world, "admin", "Google")["title"] == \
        "The Google calendar sign-in works again"
    assert held == [False, False], "raised and ended with the mint lock released"


def test_google_unreachable_is_not_a_sign_in_alert(world):
    world.now = central(15, 10, 0)
    launch(world)
    src = pc.OAuthUserSource("client-id", "client-secret", "refresh", transport=None)
    with httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(503, json={}))) as http:
        with pytest.raises(pc.CalendarError):
            src._access_token(http)
    assert mine(world, "admin") == []


def test_bd_find_email_refused_by_the_claude_sign_in_raises_the_claude_alert(world, monkeypatch):
    import claude_web_runner
    world.now = central(15, 10, 0)
    launch(world)
    monkeypatch.setattr(claude_web_runner.subprocess, "run",
                        lambda *a, **k: _Proc(1, "", "OAuth token has expired"))
    with pytest.raises(RuntimeError):
        claude_web_runner.run_web_only("x", "y", model="m", timeout=5, env={})
    assert card_of(world, "admin", "Claude")["level"] == "urgent"
    monkeypatch.setattr(claude_web_runner.subprocess, "run",
                        lambda *a, **k: _Proc(0, '{"ok": true}', ""))
    assert claude_web_runner.run_web_only("x", "y", model="m", timeout=5, env={}) == {"ok": True}
    assert card_of(world, "admin", "Claude")["title"] == "The Claude sign-in works again"


class _BBResp:
    def __init__(self, code):
        self.status_code, self.headers, self.request = code, {}, None

    def json(self):
        return {"data": []}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("refused %s" % self.status_code, request=None,
                                        response=None)


class _BBClient:
    def __init__(self):
        self.code = 429

    def get(self, url, params=None):
        return _BBResp(self.code)


def test_basisboard_refusing_us_for_ten_minutes_is_one_cut_off_alert(world, monkeypatch):
    monkeypatch.setenv("BASISBOARD_API_KEY", "test-key")
    monkeypatch.setattr(bb._PACER, "wait", lambda: None)
    bb._BREAKER.ok()
    world.now = central(15, 10, 0)
    launch(world)
    c = _BBClient()
    with pytest.raises(bb.BasisboardUnavailable):
        bb._get(c, "/stages")
    assert mine(world, "admin") == [], "one burst of 429s is not a cut-off"
    world.now = central(15, 10, 16)
    bb._BREAKER.ok()
    with pytest.raises(bb.BasisboardUnavailable):
        bb._get(c, "/stages")
    assert card_of(world, "admin", "BasisBoard")["level"] == "urgent"
    world.now = central(15, 10, 31)
    bb._BREAKER.ok()
    with pytest.raises(bb.BasisboardUnavailable):
        bb._get(c, "/stages")
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "system_alert"]) == 1
    c.code = 200
    bb._BREAKER.ok()
    bb._get(c, "/stages")
    assert card_of(world, "admin", "BasisBoard")["title"] == "BasisBoard answers again"
    bb._BREAKER.ok()


def test_a_burst_that_clears_by_itself_raises_nothing(world, monkeypatch):
    monkeypatch.setenv("BASISBOARD_API_KEY", "test-key")
    monkeypatch.setattr(bb._PACER, "wait", lambda: None)
    bb._BREAKER.ok()
    world.now = central(15, 10, 0)
    launch(world)
    c = _BBClient()
    with pytest.raises(bb.BasisboardUnavailable):
        bb._get(c, "/stages")
    c.code = 200
    bb._BREAKER.ok()
    world.now = central(15, 10, 5)
    bb._get(c, "/stages")
    c.code = 429
    world.now = central(15, 10, 20)
    bb._BREAKER.ok()
    with pytest.raises(bb.BasisboardUnavailable):
        bb._get(c, "/stages")
    assert mine(world, "admin") == []
    bb._BREAKER.ok()


def _bb_world(world, monkeypatch):
    monkeypatch.setenv("BASISBOARD_API_KEY", "test-key")
    monkeypatch.setattr(bb._PACER, "wait", lambda: None)
    monkeypatch.setattr(bb, "_BACKOFF_BASE", 0)
    bb._BREAKER.ok()
    launch(world)
    return _BBClient()


def _bb_read(world, c, when):
    world.now = when
    bb._BREAKER.ok()
    try:
        bb._get(c, "/stages")
    except (bb.BasisboardUnavailable, httpx.HTTPError):
        pass


@pytest.mark.parametrize("code", [503, 401])
def test_basisboard_not_answering_for_30_minutes_is_one_alert(world, monkeypatch, code):
    world.now = central(15, 10, 0)
    c = _bb_world(world, monkeypatch)
    c.code = code
    _bb_read(world, c, central(15, 10, 0))
    _bb_read(world, c, central(15, 10, 20))
    assert mine(world, "admin") == [], "under 30 minutes (decision 10)"
    _bb_read(world, c, central(15, 10, 31))
    card = card_of(world, "admin", "Can't reach BasisBoard")
    assert card["level"] == "urgent" and "since 10:00 AM" in card["body"]
    _bb_read(world, c, central(15, 11, 0))
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "system_alert"]) == 1, "one alert per outage"
    c.code = 200
    _bb_read(world, c, central(15, 11, 5))
    assert card_of(world, "admin", "BasisBoard")["title"] == "BasisBoard answers again"
    bb._BREAKER.ok()


def test_a_basisboard_failure_last_evening_is_not_carried_into_the_morning(world, monkeypatch):
    world.now = central(15, 10, 0)
    c = _bb_world(world, monkeypatch)
    _bb_read(world, c, central(15, 16, 55))              # one 429 at the end of the day
    _bb_read(world, c, central(16, 8, 0))                # the first read the next morning
    assert mine(world, "admin") == [], "a new outage: not 10 minutes old yet"
    _bb_read(world, c, central(16, 8, 11))
    assert card_of(world, "admin", "BasisBoard cut us off")["level"] == "urgent"
    c.code = 503
    _bb_read(world, c, central(16, 17, 0))
    _bb_read(world, c, central(17, 8, 0))
    _bb_read(world, c, central(17, 8, 20))
    assert all("Can't reach" not in x["title"] for x in mine(world, "admin")), \
        "20 minutes of this morning, not since last evening"
    bb._BREAKER.ok()


def test_the_portal_down_30_minutes_is_one_alert_then_an_info_line_when_it_answers(world):
    world.now = central(15, 10, 0)
    launch(world)
    world.portal_down = True
    at(world, central(15, 10, 1))
    at(world, central(15, 10, 20))
    assert mine(world, "admin") == []
    assert world.bell("admin", tick=False)["sources"], "the down line shows after 15 minutes"
    at(world, central(15, 10, 31))
    card = card_of(world, "admin", "Can't reach the portal")
    assert card["level"] == "urgent" and "since 10:01 AM" in card["body"]
    assert to(world) == [ADMIN], "emailed through the tool, the portal being down"
    at(world, central(15, 11, 30))
    assert len(world.system_mail) == 1, "one alert per outage"
    world.portal_down = False
    at(world, central(15, 11, 31))
    assert card_of(world, "admin", "portal")["title"] == "The portal answers again"
    assert mine(world, "kyle") == []


def test_the_portals_follow_up_worker_stopped_is_an_alert(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    beat = {"enabled": True, "heartbeat_at": central(15, 9, 50).isoformat(), "tick_seconds": 900}
    fake = main.bell._HOOKS["portal"]

    def portal(path, method="GET", body=None):
        found = fake(path, method, body)
        if path == "/api/admin/proposal-status":
            found = dict(found, followup_worker=dict(beat))
        return found
    monkeypatch.setitem(main.bell._HOOKS, "portal", portal)
    at(world, central(15, 10, 30))
    assert mine(world, "admin") == [], "40 minutes is under 3 of its 15-minute ticks"
    at(world, central(15, 10, 46))
    card = card_of(world, "admin", "follow-up worker")
    assert card["level"] == "urgent" and "It last ran 9:50 AM" in card["body"]
    beat["heartbeat_at"] = central(15, 10, 50).isoformat()
    at(world, central(15, 10, 51))
    assert card_of(world, "admin", "follow-up worker")["title"] == \
        "The portal's follow-up worker is running again"


def test_a_follow_up_worker_switched_off_is_not_an_alert(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    fake = main.bell._HOOKS["portal"]

    def portal(path, method="GET", body=None):
        found = fake(path, method, body)
        if path == "/api/admin/proposal-status":
            found = dict(found, followup_worker={"enabled": False,
                                                 "heartbeat_at": central(14, 9, 0).isoformat()})
        return found
    monkeypatch.setitem(main.bell._HOOKS, "portal", portal)
    at(world, central(15, 12, 0))
    assert mine(world, "admin") == []


def test_a_scheduled_backup_with_no_stamp_two_hours_on_is_an_alert(world):
    world.now = central(15, 10, 0)
    launch(world)
    at(world, central(15, 10, 1))
    assert mine(world, "admin") == [], "no stamp file at all is not set up, not an alert"
    world.stamp.write_text(central(14, 16, 10).isoformat() + "\n", encoding="utf-8")
    at(world, central(15, 13, 59))
    assert mine(world, "admin") == [], "yesterday's 4 PM run; today's noon run has 2 hours"
    at(world, central(15, 14, 1))
    card = card_of(world, "admin", "Backup")
    assert card["level"] == "urgent"
    assert card["body"] == ("No backup has finished since Dec 14, 4:10 PM. The 12:00 PM backup "
                            "did not finish.")
    assert to(world) == [ADMIN]
    world.stamp.write_text("2026-12-15T18:20:00\n", encoding="utf-8")   # UTC, the server's clock
    at(world, central(15, 14, 5))
    assert card_of(world, "admin", "backup")["title"] == "A backup has finished again"


def test_no_backup_alert_over_a_weekend(world):
    world.now = central(18, 10, 0)
    launch(world)
    world.stamp.write_text(central(18, 16, 10).isoformat(), encoding="utf-8")   # Friday 4 PM run
    for when in (central(19, 10, 0), central(20, 23, 0), central(21, 6, 0), central(21, 13, 59)):
        at(world, when)
    assert mine(world, "admin") == [], "no runs on Saturday or Sunday"
    at(world, central(21, 14, 1))
    assert card_of(world, "admin", "Backup")["level"] == "urgent", "Monday's noon run is missing"


def test_the_backup_slots_are_a_setting(world, monkeypatch):
    monkeypatch.setenv("BELL_BACKUP_SLOTS", "3:00")
    monkeypatch.setenv("BELL_BACKUP_GRACE_HOURS", "1")
    assert system_alerts.backup_due(central(15, 3, 59)) == central(14, 3, 0)
    assert system_alerts.backup_due(central(15, 4, 1)) == central(15, 3, 0)
    assert system_alerts.backup_due(central(21, 2, 0)) == central(18, 3, 0), "Friday's, on Monday"


# ── the admin's other items ──────────────────────────────────────────────────
def test_the_morning_raken_refresh_failing_is_a_normal_item_for_the_admin(world, monkeypatch):
    import plan_vs_actual
    world.now = central(15, 7, 31)
    launch(world)
    monkeypatch.setattr(pva_refresh_worker, "save_state", lambda st: None)
    monkeypatch.setattr(pva_refresh_worker, "load_state", lambda: {})
    monkeypatch.setattr(plan_vs_actual, "refresh_for_daily_run", lambda full_read=False: {
        "projects": [], "raken": {"state": "unreachable", "stale": True}})
    pva_refresh_worker.run_once(world.now)
    card = card_of(world, "admin", "Morning Raken refresh failed")
    assert card["level"] == "normal" and card["link"] == "/project-calendar.html"
    pva_refresh_worker.run_once(world.now)
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "raken_refresh_failed"]) == 1, "once a day"


def test_a_morning_refresh_that_read_raken_or_has_no_raken_tells_nobody(world, monkeypatch):
    import plan_vs_actual
    world.now = central(15, 7, 31)
    launch(world)
    monkeypatch.setattr(pva_refresh_worker, "save_state", lambda st: None)
    monkeypatch.setattr(pva_refresh_worker, "load_state", lambda: {})
    for state in ({"state": "connected", "stale": False}, {"state": "not_connected", "stale": True}):
        monkeypatch.setattr(plan_vs_actual, "refresh_for_daily_run",
                            lambda full_read=False, state=state: {"projects": [], "raken": state})
        pva_refresh_worker.run_once(world.now)
    assert mine(world, "admin") == []


def test_a_morning_refresh_that_raises_still_tells_the_admin(world, monkeypatch):
    import plan_vs_actual
    world.now = central(15, 7, 31)
    launch(world)
    monkeypatch.setattr(pva_refresh_worker, "save_state", lambda st: None)
    monkeypatch.setattr(pva_refresh_worker, "load_state", lambda: {})

    def boom(full_read=False):
        raise RuntimeError("calendar down")
    monkeypatch.setattr(plan_vs_actual, "refresh_for_daily_run", boom)
    with pytest.raises(RuntimeError):
        pva_refresh_worker.run_once(world.now)
    assert card_of(world, "admin", "Morning Raken refresh failed")["level"] == "normal"


def test_a_new_accounts_first_sign_in_is_a_normal_item_for_the_admin(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    main._SIGN_INS_NOTED.clear()
    made = {"uid-new": None, "uid-old": "2026-01-02T15:00:00+00:00"}

    def ensure(user_id, email, name):
        row = {"id": user_id, "email": email, "role": "user", "status": "active"}
        if made[user_id] is not None:
            row["created_at"] = made[user_id]
        return row
    monkeypatch.setattr(profiles, "ensure_profile", ensure)
    for uid, mail in (("uid-new", "new.hire@example.test"), ("uid-old", "old.hand@example.test")):
        monkeypatch.setattr(supabase_client, "verify_token", lambda auth, mail=mail: mail)
        monkeypatch.setattr(supabase_client, "verify_token_claims",
                            lambda auth, uid=uid, mail=mail: {"sub": uid, "email": mail})
        for _ in range(2):
            assert client.get("/api/me", headers={"Authorization": "Bearer x"}).status_code \
                == 200
    monkeypatch.setattr(supabase_client, "verify_token",
                        lambda auth: TOKENS[(auth or "").split()[-1]])
    card = card_of(world, "admin", "New account signed in")
    assert card["level"] == "normal"
    assert card["body"] == "New Hire signed in for the first time (new.hire@example.test)."
    assert len(mine(world, "admin")) == 1, "once, and never for an account made long ago"
    main._SIGN_INS_NOTED.clear()


def test_a_role_or_access_change_is_an_info_item_for_the_admin_not_for_whoever_made_it(world):
    world.now = central(15, 10, 0)
    launch(world)
    world.act("kyle", "PATCH", "/api/admin/users/u3/role", {"role": "user"})
    card = card_of(world, "admin", "Access changed")
    assert card["level"] == "info"
    assert card["body"] == "Role changed for Kylene to user · by Kyle"
    assert world.bell("admin", tick=False)["badge"] == 0, "Info is never counted"
    assert mine(world, "kyle") == [] and mine(world, "kylene") == []
    drafts.log_event(None, ADMIN, "nav_access_changed", {"deny": {}})
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "access_changed"]) == 1, "an item nobody gets is not recorded"
    assert card_of(world, "admin", "Access changed")["body"].startswith("Role changed"), \
        "the admin's own change is not news to the admin"


def test_a_change_to_who_gets_system_alerts_is_an_info_item_for_the_admin(world):
    world.now = central(15, 10, 0)
    launch(world)
    world.act("kyle", "PUT", "/api/bell/roles", {"role": "system_alerts", "add": [KYLE]})
    card = card_of(world, "admin", "Access changed")
    assert card["level"] == "info"
    assert card["body"] == "Notification role list changed: System alerts · by Kyle"
    assert all("role list" not in c["body"] for c in mine(world, "kyle")), \
        "never for whoever made it"


# ── the state behind the alerts ──────────────────────────────────────────────
def test_a_failed_state_read_after_a_restart_is_asked_again_never_taken_as_no_outage(
        world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    system_alerts.trouble("claude", world.now)
    monkeypatch.setattr(system_alerts, "UNREAD_RETRY_S", 0)
    real = notification_store.source
    fails = {"left": 0}

    def flaky(name):
        if fails["left"]:
            fails["left"] -= 1
            raise RuntimeError("timed out")
        return real(name)
    monkeypatch.setattr(notification_store, "source", flaky)
    system_alerts.reset_for_tests()                       # a restart
    fails["left"] = 1
    assert system_alerts.trouble("claude", central(15, 10, 30)) is False
    assert system_alerts.trouble("claude", central(15, 10, 31)) is False
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "system_alert"]) == 1, "no second alert for the same outage"
    system_alerts.reset_for_tests()                       # another restart
    fails["left"] = 1
    assert system_alerts.ok("claude", central(15, 11, 0)) is False, "nothing decided unread"
    assert system_alerts.ok("claude", central(15, 11, 1)) is True, "asked again"
    assert card_of(world, "admin", "Claude")["title"] == "The Claude sign-in works again"
    assert world.bell("admin", tick=False)["urgent"] == 0


def test_one_sources_slow_write_never_holds_up_another_source(world, monkeypatch):
    import threading
    world.now = central(15, 10, 0)
    launch(world)
    gate, inside = threading.Event(), threading.Event()
    real = notification_store.record

    def slow(events, *a, **k):
        events = list(events)
        if events and events[0].get("subject_key") == "raken":
            inside.set()
            gate.wait(10)
        return real(events, *a, **k)
    monkeypatch.setattr(notification_store, "record", slow)
    first = threading.Thread(target=system_alerts.trouble, args=("raken", world.now))
    first.start()
    try:
        assert inside.wait(5)
        done = threading.Event()
        other = threading.Thread(target=lambda: (system_alerts.trouble("google", world.now),
                                                 system_alerts.ok("basisboard", world.now),
                                                 done.set()))
        other.start()
        assert done.wait(5), "Google and BasisBoard waited on Raken's write"
    finally:
        gate.set()
        first.join(10)
    assert len([e for e in world.store["notification_events"]
                if e["type"] == "system_alert"]) == 2
