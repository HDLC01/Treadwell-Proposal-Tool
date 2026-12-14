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
def test_the_scopes_of_one_project_share_one_key():
    lab1 = {"id": "p-lab1", "scope_group_id": "grp1", "scope_label": "Lab 1"}
    lab2 = {"id": "p-lab2", "scope_group_id": "grp1", "scope_label": "Lab 2"}
    room = {"id": "p-room", "scope_group_id": "grp1", "scope_label": "Breakroom"}
    keys = {pf.project_key_of(s) for s in (lab1, lab2, room)}
    assert len(keys) == 1


def test_a_proposal_made_from_another_shares_its_parents_key():
    parent = {"id": "p-parent"}
    child = {"id": "p-child", "proposal_of": "p-parent"}
    assert pf.project_key_of(child) == pf.project_key_of(parent)


def test_two_ordinary_projects_have_different_keys():
    assert pf.project_key_of({"id": "a"}) != pf.project_key_of({"id": "b"})


def test_the_scope_group_wins_over_the_parent():
    """A child made inside a scope group belongs to that group's one Project."""
    child = {"id": "p-child", "proposal_of": "p-parent", "scope_group_id": "grp1"}
    other_scope = {"id": "p-other", "scope_group_id": "grp1"}
    assert pf.project_key_of(child) == pf.project_key_of(other_scope)


def test_a_group_id_never_collides_with_a_proposal_id():
    """A scope group whose id happens to equal some Proposal's id is still a different Project."""
    assert pf.project_key_of({"id": "x1", "scope_group_id": "same"}) != pf.project_key_of({"id": "same"})


def test_a_saved_project_and_its_list_summary_give_the_same_key():
    """Routing reads both shapes: the drafts list (scope_group_id) and a Project's saved data
    (scope_group: {id, label}). Same Project, same key."""
    summary = {"id": "p1", "scope_group_id": "grp9"}
    saved = {"scope_group": {"id": "grp9", "label": "Lab 1"}}
    assert pf.project_key("p1", saved.get("scope_group")) == pf.project_key_of(summary)
    assert pf.project_key("p1") == pf.project_key_of({"id": "p1"})


def test_a_blank_or_malformed_group_is_no_group():
    assert pf.project_key_of({"id": "p1", "scope_group_id": ""}) == pf.project_key_of({"id": "p1"})
    assert pf.project_key("p1", {"label": "no id"}) == pf.project_key("p1")
    assert pf.project_key("p1", None, "p1") == pf.project_key("p1")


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
