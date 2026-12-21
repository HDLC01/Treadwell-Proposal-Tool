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
  * ACH refused and a contract not built are emailed even at night (decision 9).
  * A System alert goes to the System alerts list only, as an Urgent card, and is emailed at once,
    even at 2 AM and with the portal down, through the tool's own path; once per outage, with an
    Info line when the source recovers.
  * The sources: the Claude sign-in, the Raken sign-in, the Google calendar sign-in, a BasisBoard
    cut-off, the portal down for 30 minutes, the portal's follow-up worker stopped, the backup with
    no success stamp for 14 hours.
  * Normal items for the admin: the morning Raken refresh failed, a new account's first sign-in.
    Info: a role or access change.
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
                 "BELL_SYSTEM_EMAIL_ENABLED", "BELL_BACKUP_STALE_HOURS"):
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


def test_ach_refused_at_night_is_emailed_15_minutes_later_not_held_until_7am(world):
    world.now = central(15, 9, 0)
    sent_job(world)
    launch(world)
    world.now = central(15, 22, 0)
    world.outbox_row("p1", "ach_refused", actor_email="dana@customer.example", project="Jayhawk")
    at(world, central(15, 22, 1))
    at(world, central(15, 22, 16))
    assert [(a["step"], sorted(a["to"])) for a in world.alerts] == [
        ("bell_alert", sorted([ADMIN, KYLENE]))], "decision 9: ACH refused goes at once"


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
    system_alerts.trouble("backup", world.now, since=central(15, 8, 0), hours=14)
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


def test_raken_refusing_its_sign_in_at_renewal_raises_the_raken_alert(world, monkeypatch):
    world.now = central(15, 10, 0)
    launch(world)
    monkeypatch.setattr(raken, "_stored_refresh_token", lambda: (raken.STATE_CONNECTED, "r1"))
    monkeypatch.setattr(raken, "_write_file", lambda *a, **k: None)

    def refused(form):
        raise raken.SignInExpired()
    monkeypatch.setattr(raken, "_token_request", refused)
    with pytest.raises(raken.SignInExpired):
        raken._renew()
    assert card_of(world, "admin", "Raken")["level"] == "urgent"
    monkeypatch.setattr(raken, "_token_request",
                        lambda form: {"access_token": "a1", "expires_in": 3600})
    assert raken._renew() == "a1"
    assert card_of(world, "admin", "Raken")["title"] == "The Raken sign-in works again"


def test_google_refusing_the_calendar_sign_in_raises_the_google_alert(world):
    world.now = central(15, 10, 0)
    launch(world)
    answer = {"code": 400, "body": {"error": "invalid_grant"}}

    def google(request):
        return httpx.Response(answer["code"], json=answer["body"])
    src = pc.OAuthUserSource("client-id", "client-secret", "refresh", transport=None)
    with httpx.Client(transport=httpx.MockTransport(google)) as http:
        with pytest.raises(pc.CalendarError):
            src._mint(http)
        assert card_of(world, "admin", "Google")["level"] == "urgent"
        answer.update(code=200, body={"access_token": "t", "expires_in": 3600})
        assert src._mint(http) == "t"
    assert card_of(world, "admin", "Google")["title"] == \
        "The Google calendar sign-in works again"


class _BBResp:
    def __init__(self, code):
        self.status_code, self.headers, self.request = code, {}, None

    def json(self):
        return {"data": []}

    def raise_for_status(self):
        return None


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


def test_no_backup_stamp_for_14_hours_is_an_alert(world):
    world.now = central(15, 10, 0)
    launch(world)
    at(world, central(15, 10, 1))
    assert mine(world, "admin") == [], "no stamp file at all is not set up, not an alert"
    world.stamp.write_text(central(14, 21, 0).isoformat() + "\n", encoding="utf-8")
    at(world, central(15, 10, 59))
    assert mine(world, "admin") == [], "13 hours 59 minutes"
    at(world, central(15, 11, 1))
    card = card_of(world, "admin", "Backup")
    assert card["level"] == "urgent" and "Dec 14, 9:00 PM (14 hours or more)" in card["body"]
    assert to(world) == [ADMIN]
    world.stamp.write_text(central(15, 12, 0).isoformat(), encoding="utf-8")
    at(world, central(15, 12, 1))
    assert card_of(world, "admin", "backup")["title"] == "A backup has finished again"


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
                if e["type"] == "access_changed"]) == 2
    assert card_of(world, "admin", "Access changed")["body"].startswith("Role changed"), \
        "the admin's own change is not news to the admin"
