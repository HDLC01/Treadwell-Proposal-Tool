"""One place that answers three questions about a Project (#968, the prefactor for the bell, #967):

  * WHOSE IS IT? The Project's estimator: the assigned estimator, else whoever created the Project,
    else whoever published its Proposal. An unsent Project only has its own saved copy of the
    assignment; a sent one is read off the portal's row.
  * WHICH PROJECT? The Project key: the scope group when there is one, else the parent Proposal a
    child Proposal was made from, else the Proposal itself. Everything on one Project shares a key,
    so the bell can fold it into one card.
  * WHAT TIME IS IT? Central. A Saturday-night approval is a Saturday, not a Sunday in UTC.

The rules are the board's own, moved and not changed: the card's name tests below read the board's
payload through the browser's own estimatorOf, and the Python answer has to agree with it card for
card. The expected names are typed out rather than derived, so the two cannot merely agree with
each other.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

import main
import notifications as bell
import project_facts as pf

client = TestClient(main.app)

ROOT = pathlib.Path(__file__).resolve().parents[2]
CRM_CORE = ROOT / "frontend" / "js" / "crm-core.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

KYLE = "kyle@wetreadwell.com"
RJ = "rj@wetreadwell.com"
HANZ = "hanz@wetreadwell.com"
LIZ = "liz@wetreadwell.com"


# ── whose is it ─────────────────────────────────────────────────────────────
def test_the_assigned_estimator_comes_first():
    assert pf.project_estimator(assigned=RJ, creator=KYLE, publisher=HANZ) == RJ


def test_with_nobody_assigned_it_is_whoever_created_it():
    assert pf.project_estimator(assigned=None, creator=KYLE, publisher=HANZ) == KYLE
    assert pf.project_estimator(assigned="", creator=KYLE, publisher=HANZ) == KYLE
    assert pf.project_estimator(assigned="   ", creator=KYLE, publisher=HANZ) == KYLE


def test_with_no_creator_either_it_is_whoever_published_it():
    assert pf.project_estimator(assigned=None, creator=None, publisher=HANZ) == HANZ
    assert pf.project_estimator(assigned="", creator=" ", publisher=HANZ) == HANZ


def test_a_project_nobody_can_be_named_for_has_no_estimator():
    assert pf.project_estimator() == ""
    assert pf.project_estimator(assigned=None, creator="", publisher="  ") == ""


def test_an_unsent_project_reads_its_own_saved_copy():
    """No portal row yet, so the Project's own data is all there is."""
    assert pf.estimator_of({"id": "u1", "assigned_estimator": RJ, "owner_email": KYLE}) == RJ
    assert pf.estimator_of({"id": "u1", "assigned_estimator": None, "owner_email": KYLE}) == KYLE
    assert pf.estimator_of({"id": "u1"}) == ""


def test_a_sent_project_reads_the_portal_row_not_its_own_copy():
    """Once published, the portal's row is where an assignment made from the board lands. Our own
    copy can be behind it, so it does not decide."""
    draft = {"id": "s1", "assigned_estimator": KYLE, "owner_email": KYLE}
    row = {"proposal_id": "s1", "assigned_estimator": RJ, "estimator_email": RJ}
    assert pf.estimator_of(draft, row) == RJ


def test_a_sent_project_with_nobody_assigned_takes_the_portals_fallback():
    """The portal's estimator_email is its own coalesce of assignment, creator and publisher; with
    nobody assigned and no creator on record, that is the publisher."""
    row = {"proposal_id": "s2", "assigned_estimator": None, "estimator_email": HANZ}
    assert pf.estimator_of({"id": "s2", "owner_email": None}, row) == HANZ
    assert pf.estimator_of(None, row) == HANZ


# ── the board says the same name on every card ──────────────────────────────
def _draft(did, **kw):
    s = {"id": did, "project_name": "Project " + did, "has_files": True, "archived": False,
         "is_test": None, "owner_email": KYLE, "assigned_estimator": None,
         "contact_email": "c@example.com", "total": 1000, "work_type": "epoxy",
         "updated_at": "2026-12-10T16:00:00+00:00", "sent_revision": 0}
    s.update(kw)
    return s


def _row(pid, **kw):
    r = {"proposal_id": pid, "project_name": "Project " + pid, "proposal_status": "sent",
         "sent_at": "2026-12-09T16:00:00+00:00", "customer_email": pid + "@example.com",
         "assigned_estimator": None, "estimator_email": None}
    r.update(kw)
    return r


PORTAL_ROWS = [
    _row("s-assigned", assigned_estimator=RJ, estimator_email=RJ),
    # Our copy says Kyle; the portal (where the board's assignment lands) says Liz.
    _row("s-moved", assigned_estimator=LIZ, estimator_email=LIZ),
    _row("s-unassigned", estimator_email=KYLE),            # the portal fell back to the creator
    _row("s-published", estimator_email=HANZ),             # …and, with no creator, the publisher
]
DRAFTS = [
    _draft("s-assigned"),
    _draft("s-moved", assigned_estimator=KYLE),
    _draft("s-unassigned"),
    _draft("s-published", owner_email=None),
    _draft("u-assigned", assigned_estimator=RJ),
    _draft("u-unassigned"),
    _draft("u-nobody", owner_email=None),
]
# The name each card must show. Typed out, not derived.
EXPECT = {
    "s-assigned": RJ, "s-moved": LIZ, "s-unassigned": KYLE, "s-published": HANZ,
    "u-assigned": RJ, "u-unassigned": KYLE, "u-nobody": "",
}


def _board(monkeypatch, rows, summaries):
    rows = [dict(r) for r in rows]
    summaries = [dict(s) for s in summaries]
    monkeypatch.setattr(main, "_portal", lambda p, m="GET", b=None: {"ok": True, "proposals": rows})
    monkeypatch.setattr(main.drafts, "list_drafts", lambda *a, **k: summaries)
    r = client.get("/api/portal/pipeline")
    assert r.status_code == 200, r.text
    return {p["proposal_id"]: p for p in r.json()["proposals"]}


def _js_estimator_of(cards):
    """The browser's own estimatorOf (crm-core.js) over each card, by proposal id."""
    script = (
        "const C = require(process.argv[1]);"
        "let s = ''; process.stdin.on('data', d => s += d);"
        "process.stdin.on('end', () => {"
        "  const cards = JSON.parse(s); const out = {};"
        "  for (const c of cards) out[c.proposal_id] = C.estimatorOf(c);"
        "  process.stdout.write(JSON.stringify(out));"
        "});")
    proc = subprocess.run(["node", "-e", script, str(CRM_CORE)], input=json.dumps(cards),
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@needs_node
def test_every_card_on_the_board_names_the_projects_estimator(monkeypatch):
    cards = _board(monkeypatch, PORTAL_ROWS, DRAFTS)
    shown = _js_estimator_of(list(cards.values()))
    assert {pid: shown[pid] for pid in EXPECT} == EXPECT


@needs_node
def test_the_server_names_the_same_estimator_the_card_shows(monkeypatch):
    """Routing will name a Project's estimator on the server. It must be the name on the card."""
    cards = _board(monkeypatch, PORTAL_ROWS, DRAFTS)
    shown = _js_estimator_of(list(cards.values()))
    rows = {r["proposal_id"]: r for r in PORTAL_ROWS}
    for d in DRAFTS:
        assert pf.estimator_of(d, rows.get(d["id"])) == shown[d["id"]] == EXPECT[d["id"]], d["id"]


def test_an_unsent_card_with_nobody_assigned_still_says_who_made_it(monkeypatch):
    """The same fact without node: an unassigned "Created but not sent" card carries its creator
    as the fallback name, and no assignment nobody made."""
    cards = _board(monkeypatch, [], [_draft("u1")])
    assert cards["u1"]["assigned_estimator"] is None
    assert cards["u1"]["estimator_email"] == KYLE


# ── which project ───────────────────────────────────────────────────────────
def _keys(summaries):
    """Each Proposal's Project key, worked out the way routing will: over the drafts list, with
    the live-member groups the board itself uses."""
    groups = pf.scope_groups(summaries)
    return {s["id"]: pf.project_key_of(s, groups) for s in summaries}


def test_the_scopes_of_one_project_share_one_key():
    keys = _keys([
        {"id": "p-lab1", "scope_group_id": "grp1", "scope_label": "Lab 1", "created_at": "1"},
        {"id": "p-lab2", "scope_group_id": "grp1", "scope_label": "Lab 2", "created_at": "2"},
        {"id": "p-room", "scope_group_id": "grp1", "scope_label": "Breakroom", "created_at": "3"}])
    assert len(set(keys.values())) == 1


def test_a_proposal_made_from_another_shares_its_parents_key():
    keys = _keys([{"id": "p-parent"}, {"id": "p-child", "proposal_of": "p-parent"}])
    assert keys["p-child"] == keys["p-parent"]


def test_two_ordinary_projects_have_different_keys():
    keys = _keys([{"id": "a"}, {"id": "b"}])
    assert keys["a"] != keys["b"]


def test_the_scope_group_wins_over_the_parent():
    """A child made inside a scope group belongs to that group's one Project."""
    keys = _keys([
        {"id": "p-child", "proposal_of": "p-parent", "scope_group_id": "grp1", "created_at": "1"},
        {"id": "p-other", "scope_group_id": "grp1", "created_at": "2"}])
    assert keys["p-child"] == keys["p-other"]


def test_a_group_id_never_collides_with_a_proposal_id():
    """A scope group whose id happens to equal some Proposal's id is still a different Project."""
    keys = _keys([{"id": "x1", "scope_group_id": "same"}, {"id": "same"}])
    assert keys["x1"] != keys["same"]


def test_a_saved_project_and_its_list_summary_give_the_same_key():
    """Routing reads both shapes: the drafts list (scope_group_id) and a Project's saved data
    (scope_group: {id, label}). Same Project, same key."""
    summary = {"id": "p1", "scope_group_id": "grp9"}
    groups = pf.scope_groups([summary])
    saved = {"id": "p1", "scope_group": {"id": "grp9", "label": "Lab 1"}}
    assert pf.project_key_of(saved, groups) == pf.project_key_of(summary, groups)
    assert pf.project_key("p1", saved["scope_group"]) == pf.project_key_of(summary, groups)
    assert pf.project_key("p1") == pf.project_key_of({"id": "p1"}, groups)


def test_a_blank_or_malformed_group_is_no_group():
    blank = {"id": "p1", "scope_group_id": ""}
    assert pf.project_key_of(blank, pf.scope_groups([blank])) == pf.project_key("p1")
    assert pf.project_key("p1", {"label": "no id"}) == pf.project_key("p1")
    assert pf.project_key("p1", None, "p1") == pf.project_key("p1")


def test_something_with_no_id_has_no_project_key():
    """A portal event that arrives without a proposal id belongs to no Project. It must not share
    one key with every other id-less event."""
    assert pf.project_key_of({}, {}) == ""
    assert pf.project_key_of({"proposal_id": "  "}, {}) == ""
    assert pf.project_key(None) == ""
    assert pf.project_key("") == ""


# An archived scope and a Test scope in a real Project are not members (drafts.live_scope_members),
# so the board draws them as ordinary proposals. Their news must not fold into the real Project.
GROUPED = [
    _draft("g-lab1", scope_group_id="grpA", scope_label="Lab 1", created_at="2026-12-01T00:00:00Z"),
    _draft("g-lab2", scope_group_id="grpA", scope_label="Lab 2", created_at="2026-12-02T00:00:00Z",
           archived=True),
    _draft("g-lab3", scope_group_id="grpA", scope_label="Lab 3", created_at="2026-12-03T00:00:00Z",
           is_test=True),
    _draft("g-room", scope_group_id="grpA", scope_label="Breakroom",
           created_at="2026-12-04T00:00:00Z"),
]
GROUPED_ROWS = [_row(d["id"], scope_group="grpA") for d in GROUPED]


def test_an_archived_or_test_scope_is_its_own_project_as_on_the_board(monkeypatch):
    cards = _board(monkeypatch, GROUPED_ROWS, GROUPED)
    # What the board shows: Lab 1 and Breakroom are the Project's two scopes; Lab 2 (archived) and
    # Lab 3 (Test, in a real Project) are ordinary proposals.
    assert cards["g-lab1"]["scope_group"] == cards["g-room"]["scope_group"] == "grpA"
    assert cards["g-lab1"]["scope_count"] == 2
    assert not cards["g-lab2"].get("scope_group")
    assert not cards["g-lab3"].get("scope_group")
    keys = _keys(GROUPED)
    assert keys["g-lab1"] == keys["g-room"]
    assert keys["g-lab2"] not in (keys["g-lab1"], keys["g-lab3"])
    assert keys["g-lab3"] != keys["g-lab1"]
    assert keys["g-lab2"] == pf.project_key("g-lab2")
    assert keys["g-lab3"] == pf.project_key("g-lab3")


def test_a_board_card_and_its_draft_give_the_same_key(monkeypatch):
    """Routing may hold the card or the draft for the same Proposal; either way it is one Project."""
    cards = _board(monkeypatch, GROUPED_ROWS, GROUPED)
    groups = pf.scope_groups(GROUPED)
    for d in GROUPED:
        assert pf.project_key_of(cards[d["id"]], groups) == pf.project_key_of(d, groups), d["id"]


def test_a_project_whose_scopes_are_all_test_is_still_one_project():
    keys = _keys([
        {"id": "t1", "scope_group_id": "grpT", "is_test": True, "created_at": "1"},
        {"id": "t2", "scope_group_id": "grpT", "is_test": True, "created_at": "2"}])
    assert keys["t1"] == keys["t2"] != pf.project_key("t1")


# ── what time is it ─────────────────────────────────────────────────────────
def test_late_evening_in_central_is_still_today_there():
    # 10:30 PM Tuesday Dec 15 in Central is already Wednesday in UTC.
    assert pf.biz_today(datetime(2026, 12, 16, 4, 30, tzinfo=timezone.utc)) == date(2026, 12, 15)
    # Summer time: 11:30 PM July 1 in Central.
    assert pf.biz_today(datetime(2026, 7, 2, 4, 30, tzinfo=timezone.utc)) == date(2026, 7, 1)


def test_a_stamp_reads_as_its_real_central_time():
    t = pf.to_central("2026-12-16T04:30:00Z")
    assert (t.year, t.month, t.day, t.hour, t.minute) == (2026, 12, 15, 22, 30)
    assert pf.to_central("2026-12-16T04:30:00+00:00") == t


def test_stamps_are_compared_as_times_not_text():
    """The portal writes "Z" and "+00:00"; a Central offset is the same instant written otherwise.
    As text, "2026-12-15T23:00:00-06:00" sorts before "2026-12-16T04:30:00Z"; as times it is later."""
    a = pf.to_central("2026-12-15T23:00:00-06:00")
    b = pf.to_central("2026-12-16T04:30:00Z")
    assert a > b


def test_a_plain_date_is_that_day_in_central():
    """A deadline or a pause-until date has no time. It is that calendar day in Central, never the
    evening before (UTC midnight read in Central)."""
    t = pf.to_central("2026-12-15")
    assert t.date() == date(2026, 12, 15)
    assert str(t.tzinfo) == "America/Chicago"
    assert pf.to_central("2026-07-01").date() == date(2026, 7, 1)


def test_an_unreadable_stamp_is_no_time():
    assert pf.to_central("") is None
    assert pf.to_central(None) is None
    assert pf.to_central("soon") is None


def test_now_is_in_central():
    assert str(pf.biz_now().tzinfo) == "America/Chicago"
    fixed = datetime(2026, 12, 16, 4, 30, tzinfo=timezone.utc)
    assert pf.biz_now(fixed).hour == 22


# ── the old bell keeps counting days in Central ─────────────────────────────
def test_the_bell_says_due_today_at_9_pm_central_on_the_due_day(monkeypatch):
    """At 9 PM Central on Dec 15 (3 AM Dec 16 in UTC) a Project due Dec 15 is due TODAY, and one due
    Dec 14 is one day overdue, not two. Reads the real clock seam, not a patched "today"."""
    monkeypatch.setattr(bell, "_now", lambda: datetime(2026, 12, 16, 3, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(bell, "_load_state", lambda: {})
    monkeypatch.setattr(bell, "_save_state", lambda s: None)
    monkeypatch.setattr(bell.basisboard_client, "is_configured", lambda: False)
    monkeypatch.delenv("PORTAL_ADMIN_URL", raising=False)
    monkeypatch.delenv("SERVICE_TOKEN", raising=False)
    monkeypatch.setattr(bell.drafts_mod, "list_drafts", lambda *a, **k: [
        {"id": "d1", "project_name": "Jayhawk", "deadline": "2026-12-15"},
        {"id": "d2", "project_name": "Sysco", "deadline": "2026-12-14"}])
    monkeypatch.setattr(bell.drafts_mod, "list_events", lambda limit=100: [])
    items = {i["title"]: i["body"] for i in bell.get_notifications()["notifications"]}
    assert items["Jayhawk"] == "Due today (Dec 15)"
    assert items["Sysco"] == "Overdue by 1 day (Dec 14)"
