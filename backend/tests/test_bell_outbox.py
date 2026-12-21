"""A Customer's steps come from the portal's staff-event outbox (#974, spec #967).

The portal writes one row for each moment staff need to hear about, where it happens, with its
actor and real time (the portal's staff_events.py). The worker pulls the rows after its cursor
(bell_outbox.pull) and records each as a routed event. Nothing is diffed any more: the old bell
compared the portal's rows with a snapshot, which said "Approved" again when staff reopened a Lost
job that had once been approved, and announced the oldest Proposals again every minute past its
800-row cap. Both are pinned here, through the real feed, with a fake portal.
"""
import json
import pathlib
from datetime import timedelta

import pytest

import bell
import bell_outbox
import bell_timers
import drafts
import main
import notification_routing as routing
import notification_store
import notification_worker
import notifications
from bell_world import KYLE, KYLENE, RJ, WILL, World, client, launch  # noqa: F401
from bell_world import world as _world  # noqa: F401


@pytest.fixture
def world(_world):
    _world.roles(billing=[KYLENE], company_owner=[WILL])
    return _world


def events(world, type_=None):
    return [e for e in world.store.get("notification_events", [])
            if type_ is None or e["type"] == type_]


def people(world, ev):
    return sorted(r["person_email"] for r in world.store["notifications"]
                  if r["event_id"] == ev["id"])


def staff_row(world, pid, event_type, by=RJ, **detail):
    return world.outbox_row(pid, event_type, actor_kind="staff", actor_email=by,
                            project="Jayhawk", **detail)


# ── the demo: no "Approved" on a reopen, no duplicates on a replay ──────────
def test_reopening_a_lost_but_approved_proposal_gives_no_approved(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE, proposal_status="approved")
    launch(world)
    world.approved("p1", "Jayhawk")
    world.tick()
    # The old bell's trigger: the status read goes Lost, then back to Approved on the reopen.
    world.portal_rows[0]["proposal_status"] = "closed_lost"
    staff_row(world, "p1", "proposal_lost", reason="price")
    world.tick()
    world.portal_rows[0]["proposal_status"] = "approved"
    staff_row(world, "p1", "proposal_reopened")
    world.tick()

    assert len(events(world, "proposal_approved")) == 1, "the reopen said Approved again"
    reopened = events(world, "proposal_reopened")
    assert len(reopened) == 1 and reopened[0]["level"] == routing.INFO
    assert reopened[0]["actor_kind"] == "staff" and reopened[0]["actor_email"] == RJ
    assert reopened[0]["data"]["body"] == "Reopened by staff · by RJ"
    assert events(world, "proposal_lost")[0]["data"]["body"] == \
        "Closed Lost by staff · price · by RJ"
    assert people(world, reopened[0]) == [KYLE], "the estimator hears staff reopened it"


def test_replaying_an_outbox_page_with_more_than_800_proposals_makes_no_duplicates(world):
    for i in range(820):
        world.project("p%d" % i, "Job %d" % i)
        world.sent("p%d" % i, "Job %d" % i, estimator_email=KYLE)
    launch(world)
    for i in range(820):
        world.opened("p%d" % i, "Job %d" % i)
    world.tick()
    assert len(events(world, "proposal_viewed")) == 820

    # The cursor goes back to the floor: every row is read again, page after page.
    notification_store.save_source(
        bell_outbox.SOURCE, read_cursor=json.dumps({"after": 100, "floor": 100}))
    for _ in range(3):
        world.now += timedelta(minutes=1)
        world.tick()

    keys = [e["source_key"] for e in events(world)]
    assert len(keys) == len(set(keys))
    assert len(events(world, "proposal_viewed")) == 820
    assert world.bell("kyle")["badge"] == 820


# ── the cursor ──────────────────────────────────────────────────────────────
def test_the_first_read_starts_at_the_outbox_highest_id(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    world.approved("p1", "Jayhawk")
    top = world.outbox[-1]["id"]

    launch(world)
    world.tick()

    saved = json.loads(notification_store.source(bell_outbox.SOURCE)["read_cursor"])
    assert saved == {"after": top, "floor": top}
    assert events(world, "proposal_approved") == [], "what came before the bell is not news"


def test_a_row_that_commits_late_below_the_cursor_is_still_read_once(world):
    """Two portal requests can commit their rows out of id order. A row that lands just below the
    cursor after a read is caught by the overlap, and its source key keeps it to once."""
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.opened("p1", "Jayhawk")
    world.opened("p1", "Jayhawk", revision_no=2)
    late = world.outbox.pop(0)                  # its request had not committed yet
    world.tick()
    world.outbox.insert(0, late)
    world.tick()
    world.tick()

    assert sorted(e["data"]["body"] for e in events(world, "proposal_viewed")) == \
        ["Opened revision 2", "Opened the proposal"]


def test_a_type_the_tool_does_not_know_passes_the_cursor_and_reaches_nobody(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.outbox_row("p1", "something_new", project="Jayhawk")
    world.tick()

    assert events(world) == [], "a row type the tool does not know reaches nobody"
    saved = json.loads(notification_store.source(bell_outbox.SOURCE)["read_cursor"])
    assert saved["after"] == world.outbox[-1]["id"]


def test_the_outbox_waits_while_the_sent_rows_are_not_known(world, monkeypatch):
    """Routing needs a sent Project's estimator off the portal's status read: until it answers, the
    cursor waits rather than record the event with nobody to tell."""
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", assigned_estimator=RJ, estimator_email=RJ)
    launch(world)
    world.down_paths.add(bell.STATUS_PATH)
    monkeypatch.setitem(bell._HOOKS, "portal_rows", lambda: None)   # nobody opened the board
    bell.reset_for_tests()
    world.customer_message("p1", "Jayhawk")
    world.tick()
    assert events(world, "customer_question") == []

    world.down_paths.clear()
    world.tick()
    assert people(world, events(world, "customer_question")[0]) == [RJ]


# ── each kind of row: its level, its people and its words ───────────────────
def test_an_approval_reaches_the_estimator_billing_and_the_company_owner(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.approved("p1", "Jayhawk", batch_id="b1", batch_count=2)
    world.tick()

    ev = events(world, "proposal_approved")[0]
    assert ev["level"] == routing.URGENT and ev["actor_kind"] == "customer"
    assert people(world, ev) == sorted([KYLE, KYLENE, WILL])
    assert ev["data"]["body"] == "Approved the proposal · $12,000 · one of 2 approved together"


def test_back_on_is_urgent_and_delayed_or_not_moving_is_normal_with_the_reason(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.outbox_row("p1", "customer_delayed", project="Jayhawk", months=3, until="2027-03-15")
    world.outbox_row("p1", "customer_not_moving", project="Jayhawk", reason="went_with_another")
    world.outbox_row("p1", "customer_back_on", project="Jayhawk")
    world.tick()

    delayed, = events(world, "customer_delayed")
    moving, = events(world, "customer_not_moving")
    back, = events(world, "customer_back_on")
    assert (delayed["level"], moving["level"], back["level"]) == \
        (routing.NORMAL, routing.NORMAL, routing.URGENT)
    assert delayed["data"]["body"].startswith("Customer says it is delayed · about 3 months")
    assert moving["data"]["body"] == "Customer is not moving forward · went with another"
    assert people(world, back) == [KYLE]


def test_a_proposal_deleted_in_the_portal_tells_its_estimator_and_its_creator(world):
    world.project("p1", "Jayhawk")                      # Kyle created it
    world.sent("p1", "Jayhawk", assigned_estimator=RJ, estimator_email=RJ)
    launch(world)
    staff_row(world, "p1", "proposal_deleted", by=WILL)
    world.tick()

    ev, = events(world, "proposal_deleted")
    assert ev["level"] == routing.NORMAL and people(world, ev) == sorted([KYLE, RJ])
    assert ev["data"]["body"] == "Proposal deleted in the portal · by Will"


def test_a_deposit_invoice_is_info_for_billing_and_says_how_it_went(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.outbox_row("p1", "deposit_invoice_issued", actor_kind="system", project="Jayhawk",
                     invoice_no="INV-1001", amount=5000, how="automatic")
    staff_row(world, "p1", "deposit_invoice_issued", by=WILL, invoice_no="INV-1001",
              amount=5000, how="resend")
    world.tick()

    auto, resent = sorted(events(world, "deposit_invoice"), key=lambda e: e["id"])
    assert auto["level"] == routing.INFO and people(world, auto) == [KYLENE]
    assert auto["data"]["body"] == "Deposit invoice INV-1001 issued automatically"
    assert resent["data"]["body"] == "Deposit invoice INV-1001 issued again · by Will"


def test_deposit_received_names_who_marked_it(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    staff_row(world, "p1", "deposit_received", by=KYLENE)
    world.tick()

    ev, = events(world, "deposit_received")
    assert ev["data"]["body"] == "Deposit received · by Kylene"
    assert KYLENE not in people(world, ev) and KYLE in people(world, ev)


def test_a_customer_message_names_who_wrote_it_and_keeps_who_was_emailed(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.outbox_row("p1", "customer_message", project="Jayhawk", actor_email="pm@gc.example",
                     emailed=[KYLE], source="email", author="pm@gc.example",
                     preview="Can you   start Monday?")
    world.tick()

    ev, = events(world, "customer_question")
    assert ev["data"]["title"] == "PM · Jayhawk"
    assert ev["data"]["body"] == "Can you start Monday?"
    assert ev["data"]["emailed"] == [KYLE], "the staff email path (#976) reads this"
    assert ev["source"] == bell_outbox.SOURCE and ev["source_key"].startswith("outbox:")


# ── the bid date check reads the slim status endpoint ───────────────────────
def test_a_scope_waiting_for_its_combined_send_still_gets_its_bid_date_check(world):
    """The slim status read names a scope awaiting its group's combined email as not sent, so it
    is still checked like an unsent bid; a sent one is not."""
    world.project("p1", "Jayhawk", deadline="2026-12-01")
    world.project("p2", "Sysco", deadline="2026-12-01")
    world.sent("p1", "Jayhawk", sent=False, scope_group="g1")
    world.sent("p2", "Sysco", estimator_email=KYLE)
    launch(world)
    world.tick(scan=True)

    overdue = {e["proposal_id"] for e in events(world, "bid_date_overdue")}
    assert overdue == {"p1"}


# ── retention and the portal's clean-up ─────────────────────────────────────
def test_retention_runs_once_a_central_day_and_prunes_the_portal_through_the_cursor(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    assert world.pruned == [0], "the launch tick's retention: nothing read yet"
    world.opened("p1", "Jayhawk")
    world.tick()
    world.tick()
    assert world.pruned == [0], "once a Central day"

    world.now += timedelta(days=1)
    world.tick()
    cursor = json.loads(notification_store.source(bell_outbox.SOURCE)["read_cursor"])["after"]
    assert world.pruned == [0, cursor] and cursor == world.outbox[-1]["id"]


def test_retention_deletes_old_read_news_and_closes_a_departed_persons_unread(world):
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    world.sent("p2", "Sysco", assigned_estimator=RJ, estimator_email=RJ)
    launch(world)
    world.opened("p1", "Jayhawk")
    world.opened("p2", "Sysco")
    world.tick()
    kyle_card = world.card("kyle", "Jayhawk")
    world.post("kyle", "read", {"card": kyle_card["id"]})

    later = world.now + timedelta(days=91)
    done = notification_store.retention([KYLE, WILL, KYLENE], now=later)    # RJ has left

    assert done["closed"] == 1, "the departed estimator's unread row is closed"
    assert done["events"] == 2 and done["rows"] >= 1
    assert events(world, "proposal_viewed") == []
    assert world.store["notifications"] == []


def test_retention_keeps_unread_news_for_active_people(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.opened("p1", "Jayhawk")
    world.tick()

    done = notification_store.retention([KYLE], now=world.now + timedelta(days=200))
    assert done["events"] == 0 and len(events(world, "proposal_viewed")) == 1
    assert world.badge("kyle") == 1


def test_retention_keeps_the_project_scans_events_so_an_old_overdue_bid_is_not_news_again(world):
    world.project("p1", "Jayhawk", deadline="2026-12-01")
    launch(world)
    world.tick(scan=True)
    world.open_panel("kyle")
    card = world.card("kyle", "Jayhawk")
    world.post("kyle", "read", {"card": card["id"]})

    notification_store.retention([KYLE], now=world.now + timedelta(days=100),
                                 keep_sources=(bell.SCAN_SOURCE,))
    world.now += timedelta(days=100)
    world.tick(scan=True)

    assert len(events(world, "bid_date_overdue")) == 1
    assert world.badge("kyle") == 0


def test_the_worker_keeps_the_scan_events_and_passes_the_active_staff(world, monkeypatch):
    seen = []
    monkeypatch.setattr(notification_store, "retention",
                        lambda active, now=None, days=90, keep_sources=(), keep_keys=():
                        seen.append((sorted(active), tuple(keep_sources), tuple(keep_keys))) or {})
    launch(world)
    # The timers' events are kept by key once a scan has said which facts still hold (#975):
    # launch day's scan found none.
    assert seen and seen[0][1] == (bell.SCAN_SOURCE,)
    assert seen[0][2] == (), "the follow-up tasks are not read any more (#975)"
    assert KYLE in seen[0][0] and "paused@example.test" not in seen[0][0]


def test_before_any_scan_the_worker_keeps_every_timer_event(world, monkeypatch):
    """No scan in this process yet (the app just restarted): nothing says which of the timers'
    facts still hold, so retention keeps them all rather than raise one again as news."""
    seen = []
    monkeypatch.setattr(notification_store, "retention",
                        lambda active, now=None, days=90, keep_sources=(), keep_keys=():
                        seen.append((tuple(keep_sources), tuple(keep_keys))) or {})
    world.tick(scan=False)
    assert seen == [((bell.SCAN_SOURCE, bell_timers.SOURCE), ())]


def test_retention_with_no_staff_list_closes_nobody(world):
    """An empty list is a failed read, never "nobody is active"."""
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.opened("p1", "Jayhawk")
    world.tick()

    assert notification_store.retention([], now=world.now)["closed"] == 0
    assert world.badge("kyle") == 1


# ── the old routes and the tool's proxies ───────────────────────────────────
def test_marking_a_deposit_received_tells_the_portal_who_did_it(monkeypatch):
    seen = []
    monkeypatch.setattr(main, "_portal", lambda path, method="GET", body=None:
                        seen.append((path, method, body)) or {"ok": True})
    monkeypatch.setattr(main, "_user_email", lambda request: KYLENE)
    monkeypatch.setattr(main.supabase_client, "verify_token", lambda authorization: KYLENE)
    monkeypatch.setattr(main.nav_access, "get", lambda: {"version": 1, "deny": {}})
    r = client.post("/api/portal/proposal/p1/deposit-received",
                    headers={"Authorization": "Bearer kylene"})
    assert r.status_code == 200, r.text
    assert seen == [("/api/admin/proposal/p1/deposit-received", "POST", {"by": KYLENE})]


# ── kept from the old CRM-step tests ────────────────────────────────────────
def test_the_bell_renderer_is_generic_so_a_step_needs_no_frontend_change():
    """auth.js's card renderer reads icon/title/body/time/link/level off every card and knows
    nothing about `kind` (#969: the bell draws cards, one per Project). That is why #974 is
    backend-only, and it stops being true the moment somebody special-cases a kind in there."""
    js = (pathlib.Path(__file__).resolve().parents[2] / "frontend" / "auth.js") \
        .read_text(encoding="utf-8")
    body = js[js.index("function cardHtml(c)"):js.index("function readCard(")]
    for field in ("c.icon", "c.title", "c.body", "c.time_label", "c.link", "c.level"):
        assert field in body, "the card renderer no longer reads %s" % field
    assert "kind" not in body


def test_every_outbox_type_has_a_rule_and_words():
    for event_type, rule in bell_outbox.RULES.items():
        assert rule in routing.RULES, event_type
        assert bell_outbox.words(rule, {"detail": {}}) or rule == "customer_question", rule
    assert routing.level_of("proposal_approved") == routing.URGENT
    for step in ("proposal_viewed", "proposal_sent", "revision_sent", "proposal_lost",
                 "proposal_reopened", "deposit_invoice", "contacts_received", "deposit_received",
                 "customer_delayed", "customer_not_moving", "proposal_deleted"):
        assert routing.level_of(step) != routing.URGENT, "%s would now pop up" % step


def test_the_worker_no_longer_reads_the_old_bells_state(world):
    import notifications
    assert not hasattr(notifications, "STATE_PATH") and not hasattr(notifications, "_load_state")
    assert "pipeline" not in bell._HOOKS
    assert notification_worker.retention_due(world.now)


# ── review fixes (#974) ─────────────────────────────────────────────────────
def test_a_row_with_a_number_the_tool_cannot_read_still_reaches_people(world):
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.outbox_row("p1", "customer_delayed", project="Jayhawk", months="a few")
    world.approved("p1", "Jayhawk", batch_count="two")
    world.opened("p1", "Jayhawk", revision_no="2nd")
    world.tick()

    assert events(world, "customer_delayed")[0]["data"]["body"] == "Customer says it is delayed"
    assert events(world, "proposal_approved")[0]["data"]["body"] == \
        "Approved the proposal · $12,000"
    assert events(world, "proposal_viewed")[0]["data"]["body"] == "Opened the proposal"


def test_one_row_the_tool_cannot_turn_into_an_event_is_passed_over_not_a_stuck_outbox(
        world, monkeypatch):
    """One bad row must not stop every Customer step after it: it is passed over (logged by its
    id and the exception type), the rest are recorded, and the cursor moves on."""
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    bad = world.outbox_row("p1", "customer_back_on", project="Jayhawk")
    world.opened("p1", "Jayhawk")
    real = bell_outbox.words

    def words(rule, row):
        if row.get("id") == bad:
            raise ValueError("a detail a later portal writes differently")
        return real(rule, row)
    monkeypatch.setattr(bell_outbox, "words", words)
    world.tick()
    world.tick()

    assert events(world, "customer_back_on") == []
    assert len(events(world, "proposal_viewed")) == 1
    saved = json.loads(notification_store.source(bell_outbox.SOURCE)["read_cursor"])
    assert saved["after"] == world.outbox[-1]["id"]
    assert notification_worker._health(notification_worker.PORTAL).get("first_failure_at") \
        is None, "one bad row is not the portal being down"


def test_a_project_deleted_from_the_tool_is_told_once_not_twice(world):
    """The tool's delete hides the portal row (which writes "proposal_deleted") and then trashes
    the draft (which logs "trashed"): one action, one line on the card."""
    world.project("p1", "Jayhawk")                      # Kyle created it
    world.sent("p1", "Jayhawk", assigned_estimator=RJ, estimator_email=RJ)
    launch(world)
    staff_row(world, "p1", "proposal_deleted", by=WILL)
    drafts.trash_draft("p1", WILL)
    world.tick()

    assert events(world, "proposal_deleted") == []
    trashed, = events(world, "trashed")
    assert people(world, trashed) == sorted([KYLE, RJ])
    assert world.badge("rj") == 1


def test_retention_never_leaves_an_unread_card_blank(world):
    """A card whose newest event was read and is 90 days old, while an older line on it is still
    unread: the card points at its newest surviving event, not at nothing."""
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.customer_message("p1", "Jayhawk", body="When can you start?")
    world.tick()
    world.now += timedelta(minutes=5)
    world.opened("p1", "Jayhawk")
    world.tick()
    viewed, = events(world, "proposal_viewed")
    world.post("kyle", "read", {"event_id": viewed["id"]})

    world.now += timedelta(days=91)
    notification_store.retention([KYLE, WILL, KYLENE, RJ], now=world.now,
                                 keep_sources=(bell.SCAN_SOURCE,))

    assert events(world, "proposal_viewed") == []
    card = world.card("kyle", "Jayhawk", tick=False)
    assert card["unread"] and card["pinned"]
    assert card["body"] == "When can you start?"


def test_the_first_run_waits_for_the_portal_without_spending_a_basisboard_read(
        world, monkeypatch):
    calls = []
    monkeypatch.setattr(notifications, "collect_items",
                        lambda **kw: calls.append(kw) or ([], []))
    assert bell.record_todays_items(basisboard=True, rost=None, rows=None) == 0
    assert calls == [], "a read the first run throws away spends the shared daily quota"
