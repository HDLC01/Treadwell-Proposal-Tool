"""Project Analytics: Over budget and Behind on the bell (#978, spec #967, decisions 3, 4 and 5).

Seam 1, through the real feed with a fake portal and a fake clock in Central (bell_world). The 7:30
AM Daily refresh is driven as it runs (pva_refresh_worker.run_once), with plan_vs_actual's answer
faked as the rows it would list; the Foreman directory is kept through its real admin routes.

  * After a scheduled 7:30 AM Daily refresh that read Raken fresh, one Urgent alert goes to the
    Company owner, the Estimating head and the job's Foreman each time the job's flags change: a
    flag added, or a cleared flag back again. Unchanged the next morning: nothing. One flag
    clearing while the other stays: nothing. The card shows How far off.
  * Back on track (Hanz, 2026-12-28): a job whose every flag has cleared is one Info item to the
    same people, once each time, held on a weekend, never emailed.
  * A "Refresh now" pressed before 7:30 counts as that day's check (Hanz, 2026-12-28).
  * A run that kept Raken numbers from an earlier read fires nothing, and neither does "Refresh
    now". A Budget not read, or a job not linked, is not a cleared flag.
  * Weekend runs wait until Monday 7 AM, and only the newest weekend read is told.
  * The Foreman directory is admin-only. A name matches ignoring case and spaces, and its other
    spellings; a name that matches nothing is a Normal item for the admin, once.
  * An email-only Foreman is emailed at once and has no bell row; a Foreman with a sign-in gets the
    card.
  * Launch is quiet: the first run records what is already flagged as seen, with no email.
  * All team shows these only to people who may open Project Analytics.
  * Staging: the switch off fires nothing, the fixture list is needed, and the manual trigger made
    for testing works only on a server limited to fixture users.

PUBLIC REPO: every job, Foreman and person below is made up.
"""
import pathlib
from datetime import datetime, timedelta

import pytest

import main
import nav_access
import notification_store
import plan_vs_actual
import project_facts
import pva_alerts
import pva_refresh_worker
from bell_world import ADMIN, KYLE, KYLENE, RJ, WILL, client  # noqa: F401
from bell_world import world as _world  # noqa: F401

CT = project_facts.biz_tz()
JUAN = "juan.foreman@example.test"          # a Foreman with no Treadwell sign-in
ROOT = pathlib.Path(__file__).resolve().parents[2]


def central(day, hour, minute=0):
    """December 2026, Central. Dec 14 is a Monday, Dec 19 and 20 the weekend."""
    return datetime(2026, 12, day, hour, minute, tzinfo=CT)


# ── the rows Plan vs Actual lists ─────────────────────────────────────────────
def row(key="job:4101", name="Jayhawk Hangar", number="4101", foreman="Juan Ortiz", *,
        behind=None, over=None, budget="shown", linked=True):
    """One listed job as raken_actuals leaves it. `behind` and `over` are its How far off; a flag
    is on when its How far off is given."""
    statuses = []
    if behind:
        statuses.append("behind")
    if over:
        statuses.append("over_budget")
    if linked and not statuses and budget != "not_read":
        statuses.append("on_plan")
    raken = ({"state": "linked", "budget": budget,
              "how_far_off": {"behind": behind, "over_budget": over}}
             if linked else {"state": "not_linked", "reason": "no_raken_project"})
    return {"key": key, "job_number": number, "name": name, "foreman": foreman,
            "statuses": statuses if linked else ["not_linked"], "raken": raken}


OVER = {"budgeted_hours": 400.0, "projected_total_hours": 448.0, "percent": 12.0, "hours": 48.0}
BEHIND = {"days_missed": 2, "days_booked": 22, "percent": 9.09, "hours": 48.0, "by_crew": [],
          "days_no_crew": 0}


def body(rows, when, *, stale=False, state="connected", calendar_ok=True, through=None):
    """What the Daily refresh answers: plan_vs_actual's response, as much of it as the alert reads.
    `when` is when Raken was read (the block's "as of"); `through`, the last day its numbers hold."""
    return {"ok": True, "connected": calendar_ok, "stale": False, "error": None,
            "today": project_facts.biz_today(when).isoformat(),
            "raken": {"state": state, "stale": stale, "message": None, "through": through,
                      "as_of": project_facts.biz_now(when).replace(microsecond=0).isoformat()},
            "projects": rows}


@pytest.fixture
def world(_world, monkeypatch):
    for name in ("BELL_PVA_ALERTS_ENABLED", "BELL_PVA_ALERTS_NEEDS_ONLY", "BELL_URGENT_EMAIL_ENABLED",
                 "BELL_URGENT_EMAIL_NEEDS_ONLY"):
        monkeypatch.delenv(name, raising=False)
    _world.roles(billing=[KYLENE], company_owner=[WILL], estimating_head=[KYLE],
                 system_alerts=[ADMIN])
    _world.pva_state = {}
    monkeypatch.setattr(pva_refresh_worker, "load_state", lambda: dict(_world.pva_state))
    monkeypatch.setattr(pva_refresh_worker, "save_state",
                        lambda st: _world.pva_state.update(st))
    _world.daily = None
    monkeypatch.setattr(plan_vs_actual, "refresh_for_daily_run",
                        lambda full_read=False: _world.daily)
    monkeypatch.setattr(plan_vs_actual, "refresh", lambda: _world.daily)
    monkeypatch.setattr(plan_vs_actual, "fetch", lambda: _world.daily)
    yield _world


def directory(world, name="Juan Ortiz", email=JUAN, has_sign_in=False, other_spellings=()):
    return world.act("admin", "PUT", "/api/bell/foremen",
                     {"name": name, "email": email, "has_sign_in": has_sign_in,
                      "other_spellings": list(other_spellings)})


def daily(world, when, rows, **kw):
    """The 7:30 AM Daily refresh at `when`, listing `rows`, then the notification worker's tick."""
    world.now = when
    world.daily = body(rows, when, **kw)
    pva_refresh_worker.run_once(when)
    world.tick()


def launched(world, rows=None):
    """Monday's run, with every job on plan: the first run, which only records a baseline."""
    daily(world, central(14, 7, 30), rows if rows is not None else [row()])


def mine(world, who):
    return world.bell(who, tick=False)["cards"]


def alerts_of(world, who):
    return [c for c in mine(world, who) if c["kind"] == "over_budget_behind"]


def events(world, kind="over_budget_behind"):
    return [e for e in world.store.get("notification_events", []) if e["type"] == kind]


def emailed(world):
    return [p for a in world.alerts for p in a.get("to") or []]


# ── the alert ────────────────────────────────────────────────────────────────
def test_over_budget_after_the_daily_refresh_rings_will_kyle_and_the_foreman_once(world):
    directory(world)
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    for who in ("will", "kyle"):
        cards = alerts_of(world, who)
        assert len(cards) == 1, who
        c = cards[0]
        assert (c["level"], c["pinned"], c["unseen"]) == ("urgent", True, True)
        assert "Jayhawk Hangar" in c["title"] and "Over budget" in c["title"]
    assert [e["subject_kind"] for e in events(world)] == ["pva_job"]
    # The Foreman has no sign-in: emailed at once, with no row on anybody's bell.
    assert emailed(world) == [JUAN]
    people = {r["person_email"] for r in world.store["notifications"]
              if r["event_id"] == events(world)[0]["id"]}
    assert people == {WILL, KYLE, JUAN}
    assert not any(c["person_email"] == JUAN for c in world.store.get("notification_cards", []))
    assert alerts_of(world, "kylene") == [] and alerts_of(world, "rj") == []


def test_the_card_shows_how_far_off_and_opens_the_jobs_row(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER, behind=BEHIND)])
    c = alerts_of(world, "will")[0]
    assert c["title"] == "Behind and Over budget: 4101 Jayhawk Hangar"
    assert "Behind: 9% behind · 48 h" in c["body"]
    assert "Over budget: 12% over · 48 h" in c["body"]
    assert "Foreman: Juan Ortiz" in c["body"]
    assert c["link"] == "/project-calendar.html?q=4101"
    assert c["time_label"] == "7:30 AM"
    words = c["title"] + " " + c["body"]
    assert "\u2014" not in words and "Deadline" not in words, "GLOSSARY: Deadline ends a Duration"


def test_unchanged_the_next_morning_gives_nothing(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    world.post("will", "read", {"card": alerts_of(world, "will")[0]["id"]})
    daily(world, central(16, 7, 30), [row(over=dict(OVER, hours=80.0, percent=20.0))])
    assert len(events(world)) == 1, "How far off growing is not a change (decision 4)"
    assert alerts_of(world, "will")[0]["unread"] is False


def test_adding_behind_is_a_new_alert(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    daily(world, central(16, 7, 30), [row(over=OVER, behind=BEHIND)])
    assert len(events(world)) == 2
    c = alerts_of(world, "kyle")[0]
    assert c["title"].startswith("Behind and Over budget")
    assert c["more"] == 1, "both on the job's one card"


def test_a_flag_clearing_is_quiet_and_a_cleared_flag_back_again_rings(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    daily(world, central(16, 7, 30), [row()])
    assert len(events(world)) == 1, "back on plan is no Urgent alert (an Info item: back on track)"
    daily(world, central(17, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 2, "Over budget back again"


def test_a_run_that_kept_raken_numbers_from_an_earlier_read_fires_nothing(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)], stale=True)
    daily(world, central(15, 7, 30), [row(over=OVER)], stale=True, through="2026-12-12")
    daily(world, central(15, 7, 30), [row(over=OVER)], state="unreachable", stale=True)
    assert events(world) == []
    # Nor is the job's state moved: the next fresh read still tells it.
    daily(world, central(16, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 1


def test_numbers_read_on_an_earlier_day_fire_nothing(world):
    launched(world)
    world.now = central(15, 7, 30)
    world.daily = body([row(over=OVER)], central(14, 16, 0))     # as of yesterday afternoon
    pva_refresh_worker.run_once(world.now)
    assert events(world) == []


def test_a_calendar_not_read_fresh_fires_nothing(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)], calendar_ok=False)
    assert events(world) == []


def test_refresh_now_never_fires_alerts(world):
    launched(world)
    world.now = central(15, 9, 0)
    world.daily = body([row(over=OVER)], world.now)
    r = client.post("/api/project-analytics/refresh", headers={"Authorization": "Bearer kyle"})
    assert r.status_code == 200
    world.tick()
    assert events(world) == []


def test_a_budget_not_read_is_not_a_cleared_over_budget(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    daily(world, central(16, 7, 30), [row(budget="not_read")])
    daily(world, central(17, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 1


def test_a_job_with_no_budget_is_known_not_over_budget(world):
    """A Budget read with no estimate found ("none") is not Over budget, unlike a Budget not read:
    Over budget coming back once the estimate is found again is news."""
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    daily(world, central(16, 7, 30), [row(budget="none")])
    daily(world, central(17, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 2


def test_a_job_left_off_one_read_keeps_its_flags(world):
    """A job missing from one morning's list (a Punch bar added, say) and back with the same flags
    is not a change (decision 4)."""
    other = row("job:4102", "Nearman Creek", "4102", "Ana Ruiz")
    launched(world, [row(), other])
    daily(world, central(15, 7, 30), [row(over=OVER), other])
    daily(world, central(16, 7, 30), [other])
    daily(world, central(17, 7, 30), [row(over=OVER), other])
    assert len(events(world)) == 1


def test_a_job_gone_more_than_a_month_is_forgotten(world):
    other = row("job:4102", "Nearman Creek", "4102", "Ana Ruiz")
    launched(world, [row(), other])
    daily(world, central(15, 7, 30), [row(over=OVER), other])
    daily(world, datetime(2027, 1, 20, 7, 30, tzinfo=CT), [other])        # a Wednesday
    daily(world, datetime(2027, 1, 21, 7, 30, tzinfo=CT), [row(over=OVER), other])
    assert len(events(world)) == 2


def test_a_save_that_fails_after_the_alert_is_recorded_does_not_ring_twice(world, monkeypatch):
    """The alert is recorded, then saving the jobs' flags fails: the next morning's same change is
    the same alert, not a second one to Will, Kyle and the Foreman."""
    directory(world)
    launched(world)
    real = notification_store.save_source
    failed = []

    def flaky(name, *a, **kw):
        if name == pva_alerts.STATE and not failed:
            failed.append(name)
            raise RuntimeError("the database went away")
        return real(name, *a, **kw)
    monkeypatch.setattr(notification_store, "save_source", flaky)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    assert failed and len(events(world)) == 1
    daily(world, central(16, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 1, "the same change again, after a save that failed"
    assert emailed(world) == [JUAN]
    daily(world, central(17, 7, 30), [row()])
    daily(world, central(18, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 2, "a real return, once the save worked, is still news"


def test_a_job_not_linked_keeps_its_flags(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(behind=BEHIND)])
    daily(world, central(16, 7, 30), [row(linked=False)])
    daily(world, central(17, 7, 30), [row(behind=BEHIND)])
    assert len(events(world)) == 1


def test_each_job_is_its_own_card(world):
    launched(world, [row(), row("job:4102", "Nearman Creek", "4102", "Ana Ruiz")])
    daily(world, central(15, 7, 30), [row(over=OVER),
                                      row("job:4102", "Nearman Creek", "4102", "Ana Ruiz",
                                          behind=BEHIND)])
    assert sorted(c["title"] for c in alerts_of(world, "will")) == [
        "Behind: 4102 Nearman Creek", "Over budget: 4101 Jayhawk Hangar"]



# ── back on track (Hanz, 2026-12-28) ─────────────────────────────────────────
def back_of(world, who):
    return [c for c in mine(world, who) if c["kind"] == "back_on_track"]


def test_back_on_track_is_an_info_item_to_the_same_people_once(world):
    """Hanz, 2026-12-28: a job that was Over budget or Behind and has neither now says so on the
    bell, as an Info item, to the people the alert went to. Once per time it gets back on track."""
    directory(world)
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    world.post("will", "read", {"card": alerts_of(world, "will")[0]["id"]})
    daily(world, central(16, 7, 30), [row()])
    assert len(events(world, "back_on_track")) == 1
    c = back_of(world, "will")[0]
    assert (c["level"], c["pinned"]) == ("info", False)
    assert c["title"] == "Back on track: 4101 Jayhawk Hangar"
    assert "No longer Over budget." in c["body"] and "Foreman: Juan Ortiz" in c["body"]
    assert c["link"] == "/project-calendar.html?q=4101"
    assert "\u2014" not in c["title"] + c["body"]
    assert len(back_of(world, "kyle")) == 1 and back_of(world, "kylene") == []
    # Info is never emailed: the email-only Foreman got the alert's email, not a second one.
    assert emailed(world) == [JUAN]
    people = {r["person_email"] for r in world.store["notifications"]
              if r["event_id"] == events(world, "back_on_track")[0]["id"]}
    assert people == {WILL, KYLE}
    daily(world, central(17, 7, 30), [row()])
    assert len(events(world, "back_on_track")) == 1, "still on track the next morning: nothing"
    daily(world, central(18, 7, 30), [row(behind=BEHIND)])
    daily(world, central(21, 7, 30), [row()])
    assert len(events(world, "back_on_track")) == 2, "a new time off track, a new back on track"


def test_back_on_track_names_the_flags_it_had(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER, behind=BEHIND)])
    daily(world, central(16, 7, 30), [row()])
    assert back_of(world, "will")[0]["body"].startswith("No longer Behind and Over budget.")


def test_one_flag_clearing_while_the_other_stays_is_not_back_on_track(world):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER, behind=BEHIND)])
    daily(world, central(16, 7, 30), [row(over=OVER)])
    assert events(world, "back_on_track") == []


def test_what_is_not_known_is_not_back_on_track(world):
    """A Budget not read, or a job not linked, keeps its flags: it has not got back on track."""
    def nearman(**kw):
        return row("job:4102", "Nearman Creek", "4102", "Ana Ruiz", **kw)
    launched(world, [row(), nearman()])
    daily(world, central(15, 7, 30), [row(over=OVER), nearman(behind=BEHIND)])
    daily(world, central(16, 7, 30), [row(budget="not_read"), nearman(linked=False)])
    daily(world, central(17, 7, 30), [nearman(linked=False)])    # 4101 left off this read
    assert events(world, "back_on_track") == []


def test_a_foreman_with_a_sign_in_gets_back_on_track(world):
    directory(world, name="Ryan James", email=RJ, has_sign_in=True)
    launched(world, [row(foreman="Ryan James")])
    daily(world, central(15, 7, 30), [row(foreman="Ryan James", over=OVER)])
    daily(world, central(16, 7, 30), [row(foreman="Ryan James")])
    assert len(back_of(world, "rj")) == 1


def test_back_on_track_on_the_weekend_waits_until_monday(world):
    launched(world)
    daily(world, central(18, 7, 30), [row(over=OVER)])              # Friday
    daily(world, central(19, 7, 30), [row()])                       # Saturday: back on plan
    assert events(world, "back_on_track") == []
    world.now = central(21, 7, 0)
    pva_refresh_worker._tick(world.now)
    world.tick()
    assert len(events(world, "back_on_track")) == 1
    assert back_of(world, "will")[0]["time_label"] == "Dec 19"


def test_back_on_track_is_off_with_the_switch(world, monkeypatch):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    monkeypatch.setenv("BELL_PVA_ALERTS_ENABLED", "off")
    daily(world, central(16, 7, 30), [row()])
    assert events(world, "back_on_track") == []


# ── a Refresh now before 7:30 (Hanz, 2026-12-28) ─────────────────────────────
def test_a_refresh_now_before_730_counts_as_that_days_check(world):
    """Hanz, 2026-12-28: a "Refresh now" pressed before 7:30 counts as that day's check. Pressed
    at 7:25, the 7:30 run takes its read (raken_actuals.fresh, inside the 10-minute cooldown) and
    the alerts use it; the press itself rings nothing, and the day is not checked twice."""
    directory(world)
    launched(world)
    world.now = central(15, 7, 25)
    world.daily = body([row(over=OVER)], world.now)               # read at 7:25 this morning
    r = client.post("/api/project-analytics/refresh", headers={"Authorization": "Bearer kyle"})
    assert r.status_code == 200
    assert events(world) == [], "the press rings nothing"
    world.now = central(15, 7, 30)
    pva_refresh_worker._tick(world.now)                           # the run takes the 7:25 read
    world.tick()
    assert len(events(world)) == 1 and emailed(world) == [JUAN]
    world.now = central(15, 7, 35)
    pva_refresh_worker._tick(world.now)
    world.tick()
    assert len(events(world)) == 1 and emailed(world) == [JUAN], "not checked twice"

def test_a_good_refresh_now_before_730_counts_when_the_730_read_fails(world):
    """Hanz, 2026-12-28: pressed at 6 AM, outside the cooldown, the 7:30 run reads Raken again. When
    that read fails, the block says stale, but the read it kept is this morning's press, through
    yesterday: that press is the day's check, so the alerts use it, once."""
    directory(world)
    launched(world)
    world.now = central(15, 7, 30)
    world.daily = body([row(over=OVER)], central(15, 6, 0), stale=True, through="2026-12-14")
    pva_refresh_worker.run_once(world.now)
    world.tick()
    assert len(events(world)) == 1 and emailed(world) == [JUAN]
    daily(world, central(16, 7, 30), [row(over=OVER)], through="2026-12-15")
    assert len(events(world)) == 1 and emailed(world) == [JUAN], "the day was checked once"


# ── the weekend (decision 5) ─────────────────────────────────────────────────
def test_weekend_alerts_wait_until_monday_7am(world):
    directory(world)
    launched(world)
    daily(world, central(19, 7, 30), [row(over=OVER)])              # Saturday
    assert events(world) == [] and emailed(world) == []
    world.now = central(21, 6, 59)
    pva_refresh_worker._tick(world.now)
    assert events(world) == []
    world.now = central(21, 7, 0)
    pva_refresh_worker._tick(world.now)
    world.tick()
    c = alerts_of(world, "will")[0]
    assert c["level"] == "urgent" and c["unseen"]
    assert c["time_label"] == "Dec 19", "the card shows when the read really was"
    assert emailed(world) == [JUAN], "the Foreman's email goes at 7 AM Monday"
    # Monday's own run, unchanged, is not a second alert.
    daily(world, central(21, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 1


def test_only_the_newest_weekend_read_is_told(world):
    launched(world)
    daily(world, central(19, 7, 30), [row(over=OVER)])              # Saturday: Over budget
    daily(world, central(20, 7, 30), [row()])                       # Sunday: back on plan
    world.now = central(21, 7, 0)
    pva_refresh_worker._tick(world.now)
    assert events(world) == []


def test_mondays_run_tells_a_weekend_change_the_7am_release_missed(world):
    """The container was down at 7 AM: Monday's own run tells the weekend's change first."""
    launched(world)
    daily(world, central(19, 7, 30), [row(over=OVER)])
    daily(world, central(21, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 1
    assert alerts_of(world, "will")[0]["time_label"] == "Dec 19", "told as Saturday's read"


def test_a_first_run_on_a_saturday_is_still_the_quiet_launch(world):
    """Launch (spec story 86) wins over the weekend: what is already flagged is recorded as seen,
    not held and told on Monday."""
    directory(world)
    daily(world, central(19, 7, 30), [row(over=OVER)])               # the first run ever
    world.now = central(21, 7, 0)
    pva_refresh_worker._tick(world.now)
    world.tick()
    daily(world, central(21, 7, 30), [row(over=OVER)])
    assert emailed(world) == []
    assert [c["unseen"] for c in alerts_of(world, "will")] == [False]
    assert world.bell("will", tick=False)["badge"] == 0


# ── the Foreman directory ────────────────────────────────────────────────────
def test_the_foreman_directory_is_admin_only(world):
    for who in ("rj", "kylene"):
        for method, path, payload in (("GET", "/api/bell/foremen", None),
                                      ("PUT", "/api/bell/foremen", {"name": "Juan Ortiz",
                                                                    "email": JUAN}),
                                      ("DELETE", "/api/bell/foremen?name=Juan%20Ortiz", None)):
            r = client.request(method, path, json=payload, headers={"Authorization": "Bearer " + who})
            assert r.status_code == 403, (who, method)


def test_an_admin_keeps_the_directory(world):
    saved = directory(world, other_spellings=["Juan O.", " juan  o. "])
    assert saved["ok"] and saved["foreman"]["name"] == "Juan Ortiz"
    listed = world.act("admin", "GET", "/api/bell/foremen")["foremen"]
    assert listed == [{"name": "Juan Ortiz", "email": JUAN, "has_sign_in": False,
                       "other_spellings": ["Juan O."]}], "other spellings kept once each"
    directory(world, email="juan.o@example.test", has_sign_in=True)
    listed = world.act("admin", "GET", "/api/bell/foremen")["foremen"]
    assert [(f["email"], f["has_sign_in"]) for f in listed] == [("juan.o@example.test", True)]
    world.act("admin", "DELETE", "/api/bell/foremen?name=Juan%20Ortiz")
    assert world.act("admin", "GET", "/api/bell/foremen")["foremen"] == []


@pytest.mark.parametrize("payload", [
    {"name": "", "email": JUAN},
    {"name": "Juan Ortiz", "email": "not an address"},
    {"name": "x" * 81, "email": JUAN},
    {"name": "Juan Ortiz", "email": JUAN, "other_spellings": ["x"] * 11},
])
def test_the_directory_refuses_what_it_cannot_use(world, payload):
    r = client.put("/api/bell/foremen", json=payload, headers={"Authorization": "Bearer admin"})
    assert r.status_code == 400


@pytest.mark.parametrize("written", ["JUAN ORTIZ", "  juan   ortiz ", "JuanOrtiz", "J. Ortiz"])
def test_a_bar_foreman_matches_ignoring_case_and_spaces_and_other_spellings(world, written):
    directory(world, other_spellings=["J. Ortiz"])
    launched(world, [row(foreman=written)])
    daily(world, central(15, 7, 30), [row(foreman=written, over=OVER)])
    assert emailed(world) == [JUAN]
    assert events(world, "foreman_unknown") == []


def test_a_foreman_name_that_matches_nothing_is_a_normal_item_for_the_admin_once(world):
    launched(world, [row(foreman="Mateo Vega")])
    daily(world, central(15, 7, 30), [row(foreman="Mateo Vega", over=OVER)])
    daily(world, central(16, 7, 30), [row(foreman="mateo  vega", over=OVER, behind=BEHIND)])
    found = events(world, "foreman_unknown")
    assert len(found) == 1, "once per name"
    card = [c for c in mine(world, "admin") if c["kind"] == "foreman_unknown"][0]
    assert card["level"] == "normal"
    assert "Mateo Vega" in card["body"] and card["link"] == "/notifications.html"
    assert [c for c in mine(world, "kyle") if c["kind"] == "foreman_unknown"] == []
    # Will and Kyle are still told; nobody is emailed for a Foreman nobody can find.
    assert len(alerts_of(world, "will")) == 1 and emailed(world) == []


def test_a_foreman_name_already_raised_is_not_raised_again(world, monkeypatch):
    import system_alerts
    launched(world, [row(foreman="Mateo Vega")])
    assert len(events(world, "foreman_unknown")) == 1
    real, calls = system_alerts.note, []

    def counted(*a, **kw):
        calls.append(a[2])
        return real(*a, **kw)
    monkeypatch.setattr(system_alerts, "note", counted)
    daily(world, central(15, 7, 30), [row(foreman="Mateo Vega"), row("job:4102", foreman="Ana Ruiz")])
    assert calls == ["foreman_unknown:anaruiz"], "only the new name is looked at"


def test_change_can_fix_a_misspelt_name(world):
    """Change sends the name it started from, so fixing the spelling replaces that Foreman."""
    directory(world, name="Jaun Ortiz")
    out = world.act("admin", "PUT", "/api/bell/foremen",
                    {"name": "Juan Ortiz", "email": JUAN, "replaces": "Jaun Ortiz"})
    assert out["ok"]
    listed = world.act("admin", "GET", "/api/bell/foremen")["foremen"]
    assert [f["name"] for f in listed] == ["Juan Ortiz"]


def test_a_spelling_another_foreman_already_has_is_refused(world):
    directory(world, other_spellings=["J. Ortiz"])
    for payload in ({"name": "Jose Ortiz", "email": "jose@example.test",
                     "other_spellings": ["j.  ortiz"]},
                    {"name": "J. Ortiz", "email": "jose@example.test"},
                    {"name": "Jose Ortiz", "email": "jose@example.test",
                     "other_spellings": ["JUAN ORTIZ"]}):
        r = client.put("/api/bell/foremen", json=payload, headers={"Authorization": "Bearer admin"})
        assert r.status_code == 400, payload
        assert "Juan Ortiz" in r.json()["detail"]
    assert directory(world, other_spellings=["J. Ortiz"])["ok"], "a Foreman keeps their own"
    assert [f["name"] for f in world.act("admin", "GET", "/api/bell/foremen")["foremen"]] == [
        "Juan Ortiz"]


def test_a_foreman_with_a_sign_in_gets_the_card(world):
    directory(world, name="Ryan James", email=RJ, has_sign_in=True)
    launched(world, [row(foreman="Ryan James")])
    daily(world, central(15, 7, 30), [row(foreman="Ryan James", over=OVER)])
    assert len(alerts_of(world, "rj")) == 1
    assert emailed(world) == [], "the Urgent email waits its 15 minutes, as for anyone signed in"


def test_the_directory_saying_email_only_is_believed_even_for_an_account(world):
    """Decision 3: Foremen are email-only. One the admin marks so is emailed at once, with no card,
    whatever accounts exist."""
    directory(world, name="Ryan James", email=RJ, has_sign_in=False)
    launched(world, [row(foreman="Ryan James")])
    daily(world, central(15, 7, 30), [row(foreman="Ryan James", over=OVER)])
    assert alerts_of(world, "rj") == []
    assert emailed(world) == [RJ]


def test_a_job_with_no_foreman_rings_will_and_kyle(world):
    launched(world, [row(foreman=None)])
    daily(world, central(15, 7, 30), [row(foreman=None, over=OVER)])
    assert len(alerts_of(world, "will")) == 1 and len(alerts_of(world, "kyle")) == 1
    assert events(world, "foreman_unknown") == []


# ── launch, All team, staging ────────────────────────────────────────────────
def test_the_first_run_records_what_is_already_flagged_as_seen_with_no_email(world):
    directory(world)
    daily(world, central(14, 7, 30), [row(over=OVER)])
    c = alerts_of(world, "will")[0]
    assert c["unseen"] is False and world.bell("will", tick=False)["badge"] == 0
    assert world.bell("will", tick=False)["popups"] == []
    world.now = central(14, 9, 0)
    world.tick()
    assert emailed(world) == []
    daily(world, central(15, 7, 30), [row(over=OVER)])
    assert len(events(world)) == 1, "and not told again"


def test_all_team_shows_it_only_to_people_who_may_open_project_analytics(world, monkeypatch):
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    team = [c["kind"] for c in world.bell("rj", tick=False, view="team")["cards"]]
    assert "over_budget_behind" in team
    monkeypatch.setattr(nav_access, "get",
                        lambda: {"version": 1, "deny": {"user": ["/project-calendar.html"]}})
    main._PROFILE_CACHE.clear()
    team = [c["kind"] for c in world.bell("rj", tick=False, view="team")["cards"]]
    assert "over_budget_behind" not in team


def test_the_switch_off_fires_nothing(world, monkeypatch):
    monkeypatch.setenv("BELL_PVA_ALERTS_ENABLED", "off")
    launched(world)
    daily(world, central(15, 7, 30), [row(over=OVER)])
    assert events(world) == []


def test_staging_needs_the_fixture_list_and_rings_only_those_people(world, monkeypatch):
    directory(world)
    launched(world)
    monkeypatch.setenv("BELL_PVA_ALERTS_NEEDS_ONLY", "on")
    daily(world, central(15, 7, 30), [row(over=OVER)])
    assert events(world) == [], "no fixture list: nothing"
    monkeypatch.setenv("BELL_WORKER_ONLY", KYLE)
    daily(world, central(16, 7, 30), [row(over=OVER)])
    assert len(alerts_of(world, "kyle")) == 1
    assert alerts_of(world, "will") == [] and emailed(world) == [], "the Foreman is not a fixture"
    assert not any(r["person_email"] == JUAN for r in world.store.get("notifications", [])), \
        "no row holding a Foreman's email who is not a fixture"


def test_the_manual_trigger_is_admin_only_and_needs_a_fixture_only_server(world, monkeypatch):
    world.now = central(15, 10, 0)
    world.daily = body([row(over=OVER)], world.now)
    r = client.post("/api/bell/pva-alerts/run", headers={"Authorization": "Bearer rj"})
    assert r.status_code == 403
    r = client.post("/api/bell/pva-alerts/run", headers={"Authorization": "Bearer admin"})
    assert r.status_code == 409, "prod has no fixture list: the trigger refuses"
    assert "BELL_WORKER_ONLY" in r.json()["detail"]
    assert events(world) == []


def test_the_manual_trigger_rings_the_fixture_users_from_the_kept_read(world, monkeypatch):
    directory(world)
    monkeypatch.setenv("BELL_WORKER_ONLY", ",".join([KYLE, JUAN]))
    world.now = central(15, 10, 0)                 # not 7:30, and the read is not today's
    world.daily = body([row(over=OVER)], central(14, 16, 0), stale=True)
    out = world.act("admin", "POST", "/api/bell/pva-alerts/run")
    assert out["ok"] and out["alerts"] == 1
    world.tick()
    assert len(alerts_of(world, "kyle")) == 1 and alerts_of(world, "will") == []
    assert emailed(world) == [JUAN]
    out = world.act("admin", "POST", "/api/bell/pva-alerts/run")
    assert out["alerts"] == 0, "unchanged: nothing, as the morning run would"
    world.daily = body([row(over=OVER, behind=BEHIND)], world.now)
    assert world.act("admin", "POST", "/api/bell/pva-alerts/run")["alerts"] == 1


def test_the_manual_trigger_off_with_the_switch(world, monkeypatch):
    monkeypatch.setenv("BELL_WORKER_ONLY", KYLE)
    monkeypatch.setenv("BELL_PVA_ALERTS_ENABLED", "off")
    world.daily = body([row(over=OVER)], world.now)
    r = client.post("/api/bell/pva-alerts/run", headers={"Authorization": "Bearer admin"})
    assert r.status_code == 409


def test_a_missing_bell_table_is_not_a_failed_daily_run(world, monkeypatch):
    def missing(*a, **k):
        raise notification_store.NotSetUp()
    monkeypatch.setattr(notification_store, "source", missing)
    world.now = central(15, 7, 30)
    world.daily = body([row(over=OVER)], world.now)
    assert pva_refresh_worker.run_once(world.now) is world.daily


def test_staging_keeps_the_alerts_off_unless_switched_on():
    compose = (ROOT / "docker-compose.staging.yml").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert "- BELL_PVA_ALERTS_ENABLED=${BELL_PVA_ALERTS_ENABLED:-off}\n" in compose
    assert "- BELL_PVA_ALERTS_NEEDS_ONLY=on\n" in compose, \
        "not a ${...} value: staging's .env cannot lift it"

