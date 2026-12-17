"""Mine and All team, and tool events recorded when they happen (#970, spec #967, seam 1).

Each event goes to the people it concerns (the routing tables of #967): the Project's estimator,
the role lists (Billing, Company owner, Estimating head, ...), and the Notification Sending roster's
step opt-ins and per-project adds and mutes. Mine is a person's own cards; All team is the news on
every page they may open, and it never changes their badge. What staff do in the tool is recorded
the moment they do it, with the real time and who did it, and nobody gets a row for their own
action (decision 19).

Driven through the feed API and the tool's real routes (tests/bell_world.py).
"""
from datetime import timedelta

import pytest

import nav_access
from bell_world import GONE, KYLE, KYLENE, RJ, WILL, client, launch, world  # noqa: F401


def mine(w, who):
    return [c["title"] for c in w.bell(who)["cards"]]


def team(w, who):
    return [c["title"] for c in w.team(who)["cards"]]


# ── a Customer's question is the Project's estimator's ───────────────────────
def test_a_customer_question_reaches_the_projects_estimator_and_nobody_else(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")

    card = world.card("kyle", "Jayhawk")
    assert card["level"] == "urgent" and card["unread"] is True
    assert world.badge("kyle") == 1
    assert mine(world, "will") == [] and mine(world, "rj") == []
    assert world.badge("rj") == 0


def test_rj_finds_it_on_all_team_and_his_badge_stays_at_nought(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.bell("kyle")

    feed = world.team("rj")

    assert [c["title"] for c in feed["cards"]] == ["Dana · Jayhawk"]
    assert feed["cards"][0]["unread"] is False and feed["cards"][0]["mine"] is False
    assert feed["badge"] == 0 and world.badge("rj") == 0


def test_all_team_never_touches_your_own_badge(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")

    feed = world.team("kyle")

    assert feed["badge"] == 1
    assert [c["unread"] for c in feed["cards"]] == [True], "his own card keeps his own read state"
    assert world.badge("kyle") == 1


def test_a_sent_projects_estimator_is_read_off_the_portal_row(world):
    """Kyle created it, and the board has since assigned the sent Proposal to RJ."""
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", assigned_estimator=RJ, estimator_email=RJ)
    launch(world)
    world.customer_message("p1", "Jayhawk")

    assert mine(world, "rj") == ["Dana · Jayhawk"]
    assert mine(world, "kyle") == []


def test_an_unsent_projects_estimator_is_its_assignment_before_its_creator(world):
    world.project("p1", "Jayhawk", assigned_estimator=RJ)
    launch(world)
    world.customer_message("p1", "Jayhawk")

    assert mine(world, "rj") == ["Dana · Jayhawk"]
    assert mine(world, "kyle") == []


def test_a_paused_account_is_never_given_a_row(world):
    world.project("p1", "Jayhawk", owner_email=GONE)
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.bell("kyle")

    assert GONE not in {r["person_email"] for r in world.store.get("notifications", [])}


# ── the role lists ───────────────────────────────────────────────────────────
def test_an_approval_reaches_the_estimator_billing_and_the_company_owner(world):
    world.roles(billing=[KYLENE], company_owner=[WILL])
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)
    world.approved("p1", "Jayhawk")

    for who in ("kyle", "kylene", "will"):
        card = world.card(who, "Jayhawk")
        assert card["level"] == "urgent" and card["body"] == "Approved the proposal", who
    assert mine(world, "rj") == []


def test_deposit_details_reach_billing_and_the_estimator(world):
    world.roles(billing=[KYLENE])
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk", body="ACH details sent", msg_type="deposit_submitted")

    assert mine(world, "kylene") == ["Dana · Jayhawk"]
    assert mine(world, "kyle") == ["Dana · Jayhawk"]
    assert mine(world, "will") == []


def test_basisboard_news_is_the_estimating_heads(world):
    world.roles(estimating_head=[KYLE])
    launch(world)
    world.basisboard_moved("bb1", "Riverside Clinic")

    card = world.card("kyle", "Riverside Clinic")
    assert card["level"] == "info" and world.badge("kyle") == 0
    assert mine(world, "will") == []


def test_only_an_admin_changes_a_role_list(world):
    r = client.put("/api/bell/roles", json={"role": "billing", "emails": [RJ]},
                   headers={"Authorization": "Bearer rj"})
    assert r.status_code == 403

    world.roles(billing=[KYLENE, KYLENE.upper()])

    lists = {x["role"]: x for x in world.act("rj", "GET", "/api/bell/roles")["roles"]}
    assert lists["billing"]["emails"] == [KYLENE] and lists["billing"]["label"] == "Billing"
    assert set(lists) == {"billing", "company_owner", "estimating_head", "bd", "system_alerts"}

def test_a_member_given_notification_sending_may_change_a_role_list(world, monkeypatch):
    """The role lists live on the Notification Sending page, so the Special permission that opens
    that page to a member lets them edit the lists too."""
    import special_permissions
    monkeypatch.setattr(special_permissions, "has",
                        lambda email, key: email == RJ and key == special_permissions.NOTIFICATIONS)

    world.act("rj", "PUT", "/api/bell/roles", {"role": "billing", "emails": [KYLENE]})

    lists = {x["role"]: x for x in world.act("kyle", "GET", "/api/bell/roles")["roles"]}
    assert lists["billing"]["emails"] == [KYLENE]
    r = client.put("/api/bell/roles", json={"role": "billing", "emails": [RJ]},
                   headers={"Authorization": "Bearer kylene"})
    assert r.status_code == 403



def test_two_people_changing_one_role_list_at_once_keep_both_changes(world):
    """Two admins in two tabs: each tab sends its own change, never its copy of the whole list,
    so the second save does not drop the first one's person."""
    world.act("admin", "PUT", "/api/bell/roles", {"role": "billing", "add": [KYLENE]})
    world.act("will", "PUT", "/api/bell/roles", {"role": "billing", "add": [RJ, KYLENE]})
    assert world.act("admin", "GET", "/api/bell/roles")["roles"][0]["emails"] == [KYLENE, RJ]

    out = world.act("will", "PUT", "/api/bell/roles", {"role": "billing", "remove": [RJ]})
    assert out["emails"] == [KYLENE]


def test_a_role_list_change_takes_only_email_addresses_too(world):
    r = client.put("/api/bell/roles", json={"role": "billing", "add": ["not an email"]},
                   headers={"Authorization": "Bearer admin"})
    assert r.status_code == 400


def test_a_role_list_save_that_fails_halfway_never_empties_the_list(world, monkeypatch):
    """Delete-then-insert left Billing empty when the insert failed, and approvals reached no
    Billing person. Now the new people go in first and only the ones taken off come out."""
    import notification_store
    world.roles(billing=[KYLENE, RJ])

    def broken(*a, **k):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(notification_store, "_insert", broken)
    r = client.put("/api/bell/roles", json={"role": "billing", "emails": [KYLENE, WILL]},
                   headers={"Authorization": "Bearer admin"})

    assert r.json()["ok"] is False
    assert notification_store.roles()["billing"] == [KYLENE, RJ]


def test_a_role_list_takes_only_email_addresses(world):
    r = client.put("/api/bell/roles", json={"role": "billing", "emails": ["not an address"]},
                   headers={"Authorization": "Bearer admin"})
    assert r.status_code == 400
    r = client.put("/api/bell/roles", json={"role": "owner", "emails": [KYLENE]},
                   headers={"Authorization": "Bearer admin"})
    assert r.status_code == 400


# ── the Notification Sending roster (decision 7) ─────────────────────────────
def test_a_step_opt_in_adds_that_person_to_the_steps_bell_events(world):
    world.recipients.append({"id": 1, "email": RJ, "kind": "viewed", "enabled": True})
    world.recipients.append({"id": 2, "email": WILL, "kind": "general", "enabled": True})
    world.project("p1", "Jayhawk")
    launch(world)
    world.opened("p1", "Jayhawk")

    assert world.card("rj", "Jayhawk")["level"] == "normal"
    assert mine(world, "will") == [], "the team floor is the email list, not a bell rule"


def test_a_person_added_to_one_project_hears_its_steps(world):
    world.overrides.append({"proposal_id": "p1", "email": WILL, "mode": "add"})
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.customer_message("p2", "Sysco")

    assert mine(world, "will") == ["Dana · Jayhawk"]


def test_a_mute_silences_normal_and_info_but_never_urgent(world):
    world.overrides.append({"proposal_id": "p1", "email": KYLE, "mode": "mute"})
    world.project("p1", "Jayhawk")
    launch(world)
    world.opened("p1", "Jayhawk")
    world.bell("kyle")
    assert mine(world, "kyle") == [], "a muted Normal item reached him"

    world.now += timedelta(minutes=1)
    world.customer_message("p1", "Jayhawk")

    assert world.card("kyle", "Jayhawk")["level"] == "urgent"


# ── All team follows page access ─────────────────────────────────────────────
def _deny(monkeypatch, role, *hrefs):
    monkeypatch.setattr(nav_access, "get", lambda: {"version": 1, "deny": {role: list(hrefs)}})


def test_all_team_leaves_out_a_page_your_role_may_not_open(world, monkeypatch):
    world.roles(estimating_head=[KYLE])
    world.project("p1", "Jayhawk")
    launch(world)
    world.basisboard_moved("bb1", "Riverside Clinic")
    world.customer_message("p1", "Jayhawk")
    world.bell("kyle")
    _deny(monkeypatch, "user", "/crm.html")

    assert team(world, "rj") == ["Dana · Jayhawk"], "RJ's role may not open the Basisboard page"
    assert sorted(team(world, "will")) == ["Dana · Jayhawk", "Riverside Clinic"]


def test_a_gc_project_is_judged_by_the_gc_board(world, monkeypatch):
    world.project("p1", "Jayhawk")
    world.project("p2", "Loading Dock", audience="GC")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.customer_message("p2", "Loading Dock")
    world.bell("kyle")
    _deny(monkeypatch, "user", "/gc-projects.html")

    assert team(world, "rj") == ["Dana · Jayhawk"]
    assert sorted(team(world, "will")) == ["Dana · Jayhawk", "Dana · Loading Dock"]


def test_a_special_permission_opens_the_page_on_all_team_too(world, monkeypatch):
    import special_permissions
    world.roles(estimating_head=[KYLE])
    launch(world)
    world.basisboard_moved("bb1", "Riverside Clinic")
    world.bell("kyle")
    _deny(monkeypatch, "user", "/crm.html")
    monkeypatch.setattr(special_permissions, "grants_for", lambda email: ["/crm.html"])

    assert team(world, "rj") == ["Riverside Clinic"]


# ── what staff do, recorded the moment they do it ────────────────────────────
def test_assigning_a_project_tells_the_new_estimator_with_the_real_time(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.now += timedelta(hours=1)                    # 11:00 AM Central

    world.act("will", "POST", "/api/draft/p1/assign", {"estimator_email": RJ})

    card = world.card("rj", "Jayhawk")
    assert card["body"] == "Assigned to you by Will"
    assert card["level"] == "normal" and card["time_label"] == "11:00 AM"
    assert world.badge("rj") == 1
    assert mine(world, "will") == [], "Will did it: it is not news to him"


def test_assigning_yourself_makes_no_row(world):
    world.project("p1", "Jayhawk")
    launch(world)

    world.act("rj", "POST", "/api/draft/p1/assign", {"estimator_email": RJ})

    assert mine(world, "rj") == []


def test_trashing_tells_the_estimator_and_the_creator_not_the_one_who_trashed_it(world):
    world.project("p1", "Jayhawk", assigned_estimator=RJ)
    launch(world)

    world.act("will", "DELETE", "/api/draft/p1")

    for who in ("rj", "kyle"):
        card = world.card(who, "Jayhawk")
        assert card["body"] == "Moved to the Trash · by Will" and card["level"] == "normal", who
    assert mine(world, "will") == []


def test_won_by_hand_handed_off_and_on_hold_tell_the_company_owner(world):
    world.roles(company_owner=[WILL])
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    world.project("p3", "Nearman Creek")
    launch(world)

    world.act("kyle", "POST", "/api/draft/p1/status", {"status": "won"})
    world.act("kyle", "POST", "/api/draft/p2/status", {"status": "handed_off"})
    world.act("kyle", "POST", "/api/draft/p3/status",
              {"status": "on_hold", "reason": "on_hold", "note": "Owner paused it"})

    bodies = {c["title"]: c["body"] for c in world.bell("will")["cards"]}
    assert bodies["Jayhawk"] == "Marked Won · by Kyle"
    assert bodies["Sysco"] == "Handed off · by Kyle"
    assert bodies["Nearman Creek"].startswith("Put On hold")
    assert world.badge("will") == 3
    assert mine(world, "kyle") == []


def test_the_company_owner_gets_no_row_for_his_own_hand_off(world):
    world.roles(company_owner=[WILL])
    world.project("p1", "Jayhawk")
    launch(world)

    world.act("will", "POST", "/api/draft/p1/status", {"status": "handed_off"})

    assert mine(world, "will") == []


def test_closing_lost_and_reopening_are_info_for_the_estimator(world):
    world.project("p1", "Jayhawk")
    launch(world)

    world.act("will", "POST", "/api/draft/p1/status",
              {"status": "closed_lost", "reason": "not_low_bid", "note": "GC went low"})
    lost = world.card("kyle", "Jayhawk")
    assert lost["body"] == "Closed Lost before it was sent · not low bid · by Will"
    assert lost["level"] == "info" and world.badge("kyle") == 0

    world.now += timedelta(minutes=1)
    world.act("will", "POST", "/api/draft/p1/status", {"status": "active"})
    assert world.card("kyle", "Jayhawk")["body"] == "Reopened by staff · by Will"


def test_bringing_back_and_the_test_flag_are_info_for_the_estimator(world):
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)

    world.act("will", "POST", "/api/draft/p1/status", {"status": "bring_back"})
    world.act("will", "POST", "/api/draft/p2/test", {"is_test": True})

    bodies = {c["title"]: c["body"] for c in world.bell("kyle")["cards"]}
    assert bodies == {"Jayhawk": "Brought back by staff · by Will",
                      "Sysco": "Filed as a Test Project · by Will"}
    assert world.badge("kyle") == 0


def test_taking_the_test_flag_off_is_info_for_the_estimator_too(world):
    world.project("p1", "Jayhawk", is_test=True)
    launch(world)
    world.now += timedelta(minutes=5)

    world.act("will", "POST", "/api/draft/p1/test", {"is_test": False})

    card = world.card("kyle", "Jayhawk")
    assert card["body"] == "Filed back with the real bids · by Will"
    assert card["level"] == "info" and card["unread"] is True
    assert world.badge("kyle") == 0 and mine(world, "will") == []


def test_filing_to_dropbox_is_recorded_once_with_who_did_it(world):
    world.project("p1", "Jayhawk")
    launch(world)

    world.filed_to_dropbox("p1", "Jayhawk", by=RJ)
    for _ in range(3):
        world.bell("kyle")

    card = world.card("kyle", "Jayhawk")
    assert card["body"] == "Filed to Dropbox · Commercial · by RJ" and card["more"] == 0


def test_the_events_log_is_no_longer_read_back_into_the_bell(world):
    """A row in the events log that no action raised (an old one, from before the deploy) is not
    news: the bell takes what staff do from the moment they do it, not from the last 100 rows."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.store.setdefault("events", []).append({
        "id": 9, "project_id": "p1", "actor_email": RJ, "action": "to_dropbox",
        "created_at": world.now.isoformat(), "detail": {"project_name": "Jayhawk"}})
    world.store["events"].append({
        "id": 10, "project_id": "p1", "actor_email": RJ, "action": "closed_lost",
        "created_at": world.now.isoformat(), "detail": {"project_name": "Jayhawk"}})

    assert mine(world, "kyle") == [] and team(world, "kyle") == []


def test_a_poll_never_reads_the_events_log(world, monkeypatch):
    """The old feed read the last 100 events-log rows twice a poll; the bell takes staff actions
    as they happen, so it never asks for them."""
    import drafts
    world.project("p1", "Jayhawk")
    launch(world)
    asked = []
    monkeypatch.setattr(drafts, "list_events", lambda *a, **k: asked.append(1) or [])

    world.bell("kyle")
    world.team("kyle")

    assert asked == []


def test_all_team_tells_an_assignment_as_it_happened(world):
    """"Assigned to you" is RJ's line. On anybody else's All team it says who it went to, even
    on a card that is also Kyle's own."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")               # Kyle's own card on Jayhawk
    world.bell("kyle")
    world.now += timedelta(minutes=1)

    world.act("will", "POST", "/api/draft/p1/assign", {"estimator_email": RJ})

    assert world.card("rj", "Jayhawk")["body"] == "Assigned to you by Will"
    assert world.card("rj", "Jayhawk", view="team")["body"] == "Assigned to you by Will"
    assert world.card("kyle", "Jayhawk", view="team")["body"] == "Assigned to RJ by Will"
    assert world.card("will", "Jayhawk", view="team")["body"] == "Assigned to RJ by Will"


def _new_project(world, pid="new1", **data):
    """Kyle starts a Project on the intake: its first autosave makes the row."""
    world.act("kyle", "PUT", "/api/draft/" + pid,
              {"data": dict({"project_name": "Bluestem"}, **data)})


def _no_bid_date_lines(world):
    return [e for e in world.store.get("notification_events", []) if e["type"] == "no_bid_date"]


def test_no_bid_date_set_waits_while_the_intake_is_still_being_filled_in(world):
    """The intake autosaves seconds after the first keystroke, before the bid date is typed. A line
    raised then would sit on the bell saying something false."""
    launch(world)
    _new_project(world)
    world.bell("kyle")

    world.now += timedelta(seconds=10)
    _new_project(world, deadline="2027-02-01")
    world.now += timedelta(hours=2)

    assert mine(world, "kyle") == []


def test_no_bid_date_set_comes_once_when_the_project_still_has_none_half_an_hour_on(world):
    launch(world)
    _new_project(world)                                 # 10:00 AM Central
    world.now += timedelta(minutes=20)
    assert mine(world, "kyle") == []

    world.now += timedelta(minutes=15)
    card = world.card("kyle", "Bluestem")
    assert card["body"] == "No bid date set" and card["level"] == "info"
    assert card["time_label"] == "10:30 AM"
    world.post("kyle", "read", {"card": card["id"]})

    for _ in range(3):
        world.now += timedelta(minutes=1)
        _new_project(world, notes="typing")
        world.bell("kyle")

    after = world.card("kyle", "Bluestem")
    assert after["unread"] is False and after["more"] == 0
    assert len(_no_bid_date_lines(world)) == 1


def test_the_proposals_made_from_one_estimate_raise_it_once(world):
    """Create Multiple Proposals: each other proposal is a new row made from the estimate, sharing
    its Project (and its bid date). One Project, one line."""
    import drafts
    launch(world)
    _new_project(world)
    drafts.save_draft("new2", {"project_name": "Bluestem", "proposal_of": "new1"},
                      owner_email=KYLE)
    world.now += timedelta(minutes=31)

    card = world.card("kyle", "Bluestem")
    assert card["more"] == 0
    assert len(_no_bid_date_lines(world)) == 1


def test_a_new_scope_does_not_raise_no_bid_date_set_a_second_time(world):
    """The Project became a scope group after its line was raised: it is the same Project."""
    launch(world)
    _new_project(world)
    world.now += timedelta(minutes=31)
    world.bell("kyle")

    world.set("new1", scope_group={"id": "g1", "label": "Floor A"})
    world.project("new2", "Bluestem", deadline=None, scope_group={"id": "g1", "label": "Floor B"})
    world.now += timedelta(minutes=31)
    world.bell("kyle")

    assert len(_no_bid_date_lines(world)) == 1


def test_a_sent_project_with_no_bid_date_raises_no_such_line(world):
    """The bid date rules leave sent Projects out: the bid is in, the date has done its job."""
    launch(world)
    world.now += timedelta(minutes=1)
    world.project("p1", "Jayhawk", deadline=None)
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    world.now += timedelta(hours=1)

    world.bell("kyle")

    assert _no_bid_date_lines(world) == []


def test_a_project_created_with_a_bid_date_raises_no_such_line(world):
    launch(world)

    _new_project(world, deadline="2027-02-01")
    world.now += timedelta(hours=1)

    assert mine(world, "kyle") == []


def test_trashing_one_scope_folds_into_the_projects_card(world):
    """A trashed scope has left the drafts list, but it was part of this Project a moment ago:
    the line belongs on the Project's card, not on a card of its own."""
    world.project("p1", "Jayhawk", scope_group={"id": "g1", "label": "Floor A"})
    world.project("p2", "Jayhawk", scope_group={"id": "g1", "label": "Floor B"})
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.bell("kyle")
    world.now += timedelta(minutes=1)

    world.act("will", "DELETE", "/api/draft/p2")

    cards = world.bell("kyle")["cards"]
    assert len(cards) == 1, [c["title"] for c in cards]
    assert cards[0]["body"] == "Moved to the Trash · by Will"


def test_purging_a_project_closes_its_cards(world):
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.act("will", "DELETE", "/api/draft/p1")
    world.act("will", "DELETE", "/api/draft/p2")
    assert world.badge("kyle") == 2

    world.act("will", "DELETE", "/api/draft/p1?permanent=true")

    assert mine(world, "kyle") == ["Sysco"]
    assert world.badge("kyle") == 1


def test_a_bell_that_is_not_set_up_never_fails_the_action(world, monkeypatch):
    import notification_store

    def missing():
        raise notification_store.NotSetUp()
    monkeypatch.setattr(notification_store, "record", lambda *a, **k: missing())
    world.project("p1", "Jayhawk")

    out = world.act("will", "POST", "/api/draft/p1/assign", {"estimator_email": RJ})

    assert out["ok"] is True and out["assigned_estimator"] == RJ


@pytest.mark.parametrize("view", ["mine", "team", "anything"])
def test_the_view_is_named_in_the_answer(world, view):
    assert world.bell("kyle", view=view)["view"] == ("team" if view == "team" else "mine")


def test_assigning_a_sent_project_from_the_board_tells_the_new_estimator(world, monkeypatch):
    """A sent Project's assignment goes to the portal's row and writes nothing to our events log,
    so the route itself tells the bell."""
    import main
    sent = []
    monkeypatch.setattr(main, "_portal", lambda path, method="GET", body=None:
                        sent.append((path, body)) or {"ok": True})
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    launch(world)

    world.act("will", "POST", "/api/portal/proposal/p1/assign", {"estimator_email": RJ})

    assert sent and sent[0][0] == "/api/admin/proposal/p1/assign"
    assert world.card("rj", "Jayhawk")["body"] == "Assigned to you by Will"
    assert mine(world, "will") == []


# ── facts the bell has to go and find (#970 review) ──────────────────────────
def _outside_the_list(world, monkeypatch, *pids):
    """The drafts list holds the 300 most recently updated Projects; these are older."""
    import drafts
    monkeypatch.setattr(drafts, "list_drafts", lambda *a, **k: [
        s for s in world.summaries() if s["id"] not in pids])


def test_a_question_on_an_old_sent_proposal_reaches_its_estimator_before_anyone_opens_the_board(
        world, monkeypatch):
    """After a deploy nobody has opened Direct Projects, so the board's copy of the portal rows is
    empty, and the Proposal is older than the drafts list's 300. Kyle created it; the board has
    since given it to RJ. Production's wiring: the board's copy is not known yet."""
    _production_hooks(world, monkeypatch)
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", assigned_estimator=RJ, estimator_email=RJ)
    _outside_the_list(world, monkeypatch, "p1")
    launch(world)

    world.customer_message("p1", "Jayhawk")

    assert mine(world, "rj") == ["Dana · Jayhawk"]
    assert mine(world, "kyle") == []


def _production_hooks(world, monkeypatch):
    """The bell wired the way main wires it: the board's own copy of the portal rows (None until
    the board has read them) and main's pipeline read, here answered by the fake portal."""
    import bell
    import main
    from bell_world import _fake_portal
    monkeypatch.setattr(main, "_portal", _fake_portal(world))
    monkeypatch.setitem(main._PIPELINE_CACHE, "rows", None)
    monkeypatch.setitem(main._PIPELINE_CACHE, "fetched_at", None)
    monkeypatch.setitem(bell._HOOKS, "portal_rows", main._bell_board_rows)
    monkeypatch.setitem(bell._HOOKS, "pipeline", main._bell_sent_rows)


_ROSTER_PATHS = ("/api/admin/notify-recipients", "/api/admin/notify-overrides")


def _restart(monkeypatch):
    """A deploy: the bell's reads and the board's copy are gone, and the portal does not answer the
    worker yet (#972: the worker reads it on its own thread, each tick). Answers the gate _answer
    opens: the paths the portal answers so far."""
    import bell
    import main
    import notification_worker
    bell.reset_for_tests()
    notification_worker.reset_for_tests()
    main._PIPELINE_CACHE.update(rows=None, fetched_at=None)
    gate = {"open": set()}
    answers = main._portal

    def portal(path, method="GET", body=None):
        if path not in gate["open"]:
            raise RuntimeError("the portal has not answered yet")
        return answers(path, method, body)
    monkeypatch.setattr(main, "_portal", portal)
    return gate


def _answer(gate, roster):
    """From now on the portal answers the roster reads (roster=True), or every read too."""
    gate["open"].update(_ROSTER_PATHS)
    if not roster:
        gate["open"].add("/api/admin/pipeline")


def test_main_lends_the_bell_its_own_board_copy_and_pipeline_read():
    import bell
    import main
    assert bell._HOOKS["portal_rows"] is main._bell_board_rows
    assert bell._HOOKS["pipeline"] is main._bell_sent_rows


def test_after_a_restart_the_roster_alone_never_routes_a_sent_projects_news(world, monkeypatch):
    """Production's wiring. Just after a deploy nobody has opened the board, so its copy of the
    portal rows is NOT KNOWN, never "nothing is sent". The roster's two small calls answer first;
    until the sent Proposals are read too, a question on a sent Project the board gave to RJ
    waits. Recorded then, it would go to Kyle, who created it, for good."""
    _production_hooks(world, monkeypatch)
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", assigned_estimator=RJ, estimator_email=RJ)
    launch(world)
    pending = _restart(monkeypatch)
    world.customer_message("p1", "Jayhawk")
    world.bell("kyle")

    _answer(pending, roster=True)
    assert world.badge("kyle") == 0 and world.badge("rj") == 0

    _answer(pending, roster=False)
    assert mine(world, "rj") == ["Dana · Jayhawk"]
    assert mine(world, "kyle") == []
    import main
    assert main._PIPELINE_CACHE["rows"], "the bell's read went through the board's, refreshing it"


def test_after_a_restart_a_sent_project_with_no_bid_date_gets_no_false_line(world, monkeypatch):
    _production_hooks(world, monkeypatch)
    launch(world)
    world.now += timedelta(minutes=1)
    world.project("p1", "Jayhawk", deadline=None)
    world.sent("p1", "Jayhawk", estimator_email=KYLE)
    world.now += timedelta(hours=1)
    pending = _restart(monkeypatch)
    world.bell("kyle")

    _answer(pending, roster=True)
    world.bell("kyle")
    assert _no_bid_date_lines(world) == []

    _answer(pending, roster=False)
    world.bell("kyle")
    assert _no_bid_date_lines(world) == []


def test_the_bells_minute_read_of_the_pipeline_shares_the_boards(monkeypatch):
    """One pipeline read path: the bell takes the board's copy while it is under a minute old,
    and otherwise reads through the board's own read, which refreshes the board's copy too. A
    portal that does not answer raises, so the bell keeps its last good answer."""
    import time

    import bell
    import main
    calls = []

    def portal(path, method="GET", body=None):
        calls.append(path)
        return {"ok": True, "proposals": [{"proposal_id": "p1"}]}

    monkeypatch.setattr(main, "_portal", portal)
    monkeypatch.setattr(bell, "_TTL_S", 60)
    monkeypatch.setitem(main._PIPELINE_CACHE, "rows", [{"proposal_id": "p0"}])
    monkeypatch.setitem(main._PIPELINE_CACHE, "fetched_at", time.time() - 10)

    assert main._bell_sent_rows() == [{"proposal_id": "p0"}] and calls == []

    main._PIPELINE_CACHE["fetched_at"] = time.time() - 90
    assert main._bell_sent_rows() == [{"proposal_id": "p1"}]
    assert calls == ["/api/admin/pipeline"]
    assert main._PIPELINE_CACHE["rows"] == [{"proposal_id": "p1"}]

    def down(path, method="GET", body=None):
        raise RuntimeError("the portal is down")

    monkeypatch.setattr(main, "_portal", down)
    main._PIPELINE_CACHE["fetched_at"] = time.time() - 90
    with pytest.raises(Exception):
        main._bell_sent_rows()
    assert main._PIPELINE_CACHE["rows"] == [{"proposal_id": "p1"}]

    main._PIPELINE_CACHE.update(rows=None, fetched_at=None)
    assert main._bell_board_rows() is None


def test_a_question_waits_for_the_portal_instead_of_being_recorded_with_nobody_to_tell(
        world, monkeypatch):
    """Just after a restart the portal has not answered yet: who the Project is with, and who is
    opted in to questions, are not known. The question waits for the next poll; it is not recorded
    once, with nobody on it, for good."""
    import bell
    world.recipients.append({"id": 1, "email": WILL, "kind": "question", "enabled": True})
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", assigned_estimator=RJ, estimator_email=RJ)
    launch(world)
    bell.reset_for_tests()                                  # the restart
    monkeypatch.setitem(bell._HOOKS, "portal_rows", lambda: None)   # nobody has opened the board
    world.portal_down = True                                # the portal has not answered yet
    world.customer_message("p1", "Jayhawk")

    assert world.badge("rj") == 0 and world.badge("kyle") == 0

    world.portal_down = False
    assert mine(world, "rj") == ["Dana · Jayhawk"]
    assert mine(world, "will") == ["Dana · Jayhawk"]


def test_a_roster_the_portal_cannot_give_this_minute_is_the_last_one_it_gave(world):
    world.recipients.append({"id": 1, "email": RJ, "kind": "question", "enabled": True})
    world.project("p1", "Jayhawk")
    launch(world)
    world.portal_down = True

    world.customer_message("p1", "Jayhawk")

    assert mine(world, "kyle") == ["Dana · Jayhawk"]
    assert mine(world, "rj") == ["Dana · Jayhawk"]


def test_a_gc_project_outside_the_drafts_list_is_still_judged_by_the_gc_board(world, monkeypatch):
    world.project("p1", "Jayhawk")
    world.project("p2", "Loading Dock", audience="GC")
    _outside_the_list(world, monkeypatch, "p2")
    launch(world)
    world.customer_message("p2", "Loading Dock")
    world.bell("kyle")
    _deny(monkeypatch, "user", "/gc-projects.html")

    assert team(world, "rj") == []
    assert team(world, "will") == ["Dana · Loading Dock"]
    assert mine(world, "kyle") == ["Dana · Loading Dock"]


# ── All team: BD news and system alerts (#970 criteria) ──────────────────────
def _news(world, kind, key, title, page=None):
    """News the bell holds that belongs to no Project: what BD and the system-alert sources will
    record (#974 on). Nobody is given a row, so it shows only on All team."""
    import notification_store
    data = {"title": title, "body": "Something happened"}
    if page:
        data["page"] = page
    notification_store.record([{
        "type": kind, "level": "normal", "subject_kind": kind, "subject_key": key,
        "source": "test", "source_key": "%s:%s" % (kind, key), "data": data, "to": []}],
        now=world.now)


def test_bd_news_shows_on_all_team_only_to_people_with_a_bd_role(world, monkeypatch):
    """Page access is not enough for BD: Will may open every page, but only RJ sells."""
    import bell
    monkeypatch.setattr(bell, "has_bd_role", lambda email: email == RJ)
    launch(world)
    _news(world, "bd_contact", "c1", "Acme Builders")

    assert team(world, "rj") == ["Acme Builders"]
    assert team(world, "will") == []
    assert world.badge("rj") == 0


def test_system_alerts_show_on_all_team_only_to_the_system_alerts_list(world):
    """Will is an admin and may open every page; system alerts are still the list's alone."""
    world.roles(system_alerts=["admin@example.test"])
    launch(world)
    _news(world, "system", "backup", "Backup did not run")

    assert team(world, "admin") == ["Backup did not run"]
    assert team(world, "will") == [] and team(world, "kyle") == []


def test_older_news_without_a_page_is_judged_by_what_it_is_about(world, monkeypatch):
    """Events recorded before #970 carry no page. A Basisboard move is still the Basisboard
    page's, and a new Lead the Leads page's."""
    launch(world)
    _news(world, "basisboard", "bb1", "Riverside Clinic")
    _news(world, "lead", "l1", "Acme Lead")
    _deny(monkeypatch, "user", "/crm.html", "/leads.html")

    assert team(world, "rj") == []
    assert sorted(team(world, "will")) == ["Acme Lead", "Riverside Clinic"]


@pytest.mark.parametrize("role", ["billing", "company_owner", "estimating_head", "bd",
                                  "system_alerts"])
def test_each_role_list_names_its_people_for_an_event_routed_to_it(role, monkeypatch):
    """Routing reads every role list the same way: the people on the list get the event, at its
    level, and an empty list reaches nobody (never everyone)."""
    import notification_routing as routing
    monkeypatch.setitem(routing.RULES, "made_up", routing.Rule(routing.URGENT, (role,)))
    other = "bd" if role == "billing" else "billing"           # a list the rule does not name
    facts = routing.Facts(roles={role: ["Kylene@Example.test ", "will@example.test"],
                                 other: ["nobody@example.test"]})

    assert routing.route("made_up", facts) == [("kylene@example.test", "urgent"),
                                               ("will@example.test", "urgent")]
    assert routing.route("made_up", routing.Facts()) == []


# ── Basisboard is read no more often than before (basisboard-429-outage) ─────
def test_the_bell_adds_no_basisboard_calls_however_many_tabs_and_views_poll(world, monkeypatch):
    """Basisboard caps us at 10,000 calls a day, and our own polling once burned it and took prod
    down. Every view of the new bell, the old feed a stale tab still polls, and the tool actions
    recorded on the spot all share the old feed's once-a-minute read of the pipeline and the lead
    inbox: an hour of five people polling every 20 seconds, both views, reads each at most once a
    minute, the same as one tab on the old feed alone."""
    import basisboard_client
    import notifications
    calls = {"pipeline": 0, "inbox": 0}

    def pipeline():
        calls["pipeline"] += 1
        return {"ok": True, "projects": []}

    def inbox(status="unlinked"):
        calls["inbox"] += 1
        return {"ok": True, "messages": []}

    monkeypatch.setattr(basisboard_client, "is_configured", lambda: True)
    monkeypatch.setattr(basisboard_client, "get_pipeline", pipeline)
    monkeypatch.setattr(basisboard_client, "get_inbox", inbox)
    world.project("p1", "Jayhawk")
    launch(world)

    start = world.now
    for tick in range(180):                                     # one hour, every 20 seconds
        world.now = start + timedelta(seconds=20 * tick)
        for who in ("kyle", "will", "rj", "kylene", "admin"):
            world.bell(who)
            world.team(who)
        r = client.get("/api/notifications", headers={"Authorization": "Bearer kyle"})
        assert r.status_code == 200
        if tick % 30 == 0:
            world.act("will", "POST", "/api/draft/p1/assign",
                      {"estimator_email": RJ if tick % 60 else KYLE})

    windows = -(-3600 // notifications._PIPELINE_TTL_S)         # one read per 55-second window
    assert 0 < calls["pipeline"] <= windows + 1, calls
    assert 0 < calls["inbox"] <= -(-3600 // notifications._LEADS_TTL_S) + 1, calls
