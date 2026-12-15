"""The sent-proposal people provider (#1023, spec #1022): the proposal tool hands BD the people on its
sent proposals.

Potential BD Contacts lists everyone the tool sent a proposal to. Only the proposal tool can read the
drafts and the portal's sent proposals, so main.py registers a provider with BD at startup
(bd/sent_proposals.py), the way it hands BD the call-summary runner. BD calls it inside the request:
no HTTP, no service token. These tests start the real app through the TestClient (its startup hooks
register the provider) and drive it from the outside, through the callable BD holds, over a fake
portal pipeline and a drafts store that answers PostgREST's named JSON paths:

  * which proposals come back and which are left out (scope email pending, trashed, not found, Test),
    with scope groups judged by the drafts as the board judges them;
  * an unreadable "since" lists nobody, and one with no offset is Central time;
  * a draft outside the board's 300 most recent is still found and still Test-checked;
  * the sent date (the latest send), the pipeline, the Bid, the scope;
  * Won / Lost / Waiting, a port of crm-core.js isWon / isLost, run against the JavaScript itself;
  * whose name and phone a row carries;
  * live, stale and offline, and what reaches the log;
  * nothing is written, no service token is involved, and the startup hook hands BD the callable.

Every email, phone and name here is a fixture.
"""
import copy
import json
import logging
import pathlib
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

import conftest
import drafts
import main
import sent_proposal_people
from bd import sent_proposals

ROOT = pathlib.Path(__file__).resolve().parents[2]
CORE = ROOT / "frontend" / "js" / "crm-core.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

NOW = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)


def _ago(days: int) -> str:
    return (NOW - timedelta(days=days)).isoformat()


# ── a drafts store that answers named JSON paths, as PostgREST does ──────────────────────────────
def _text(v):
    """PostgREST's ->>: the value as text (a JSON true reads "true")."""
    if v is None or isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(v)


def _project(row, cols):
    out = {}
    for part in [c.strip() for c in cols.split(",") if c.strip()]:
        alias, path = part.split(":", 1) if ":" in part else (part, part)
        if path == "data" or path == "*":
            raise AssertionError("the provider read a whole draft blob: %r" % part)
        bits = re.split(r"(->>|->)", path)
        value = row.get(bits[0])
        for i in range(1, len(bits), 2):
            op, key = bits[i], bits[i + 1]
            value = value.get(key) if isinstance(value, dict) else None
            if op == "->>":
                value = _text(value)
        out[alias] = value
    return out


class _ProjTable(conftest.FakeTable):
    _cols = None

    def select(self, cols="*", *a, **k):
        self._cols = cols
        return super().select(cols, *a, **k)

    def execute(self):
        res = super().execute()
        if self._op == "select" and self._cols:
            res.data = [_project(r, self._cols) for r in (res.data or [])]
        return res


class _ProjClient(conftest.FakeClient):
    def __init__(self, store=None):
        super().__init__(store)
        self.reads = 0

    def table(self, name):
        self.reads += 1
        return _ProjTable(self.store, name, self.captures)


def _draft(did, name="Project", *, contact_email="pat@acme-owner.com", contact_name="Pat Owner",
           contact_phone="913-555-0101", audience=None, deleted=False, updated=None, **data):
    blob = {"project_name": name + " " + did, "contact_email": contact_email,
            "contact_name": contact_name, "contact_phone": contact_phone,
            "proposal_lump_sum": "12500"}
    if audience is not None:
        blob["audience"] = audience
    blob.update(data)
    return {"id": did, "data": blob, "owner_email": "kyle@wetreadwell.com",
            "created_at": _ago(200), "updated_at": updated or _ago(1),
            "deleted_at": _ago(2) if deleted else None}


def _row(pid, **kw):
    """A portal pipeline row, shaped as /api/admin/pipeline serves one."""
    r = {"proposal_id": pid, "project_name": "Portal name " + pid, "proposal_status": "sent",
         "sent_at": _ago(10), "customer_email": "pat@acme-owner.com", "customer_name": "Pat O.",
         "recipients": ["pat@acme-owner.com"], "deposit_status": "pending",
         "deposit_required": True, "approved_total": None, "approved_at": None,
         "scope_send_pending": False, "token": "tok-" + pid}
    r.update(kw)
    return r


def _quiet_startup(monkeypatch):
    """Every startup hook's real work replaced by a no-op, so starting the app through the TestClient
    runs the hooks (the registration among them) and starts no thread (as test_bd_weekly_worker)."""
    from bd import call_summary_worker, find_email_worker, weekly_worker

    def nothing(*a, **kw):
        return None
    for owner, name in ((main.proposal_fonts, "report_once"), (main.drafts, "init_db"),
                        (main.digest_worker, "set_hooks"), (main.digest_worker, "ensure_started"),
                        (main.pva_refresh_worker, "ensure_started"), (main.pva_claude, "install"),
                        (main.basisboard_client, "ensure_refresher_started"),
                        (main, "_warm_all_sheets"), (weekly_worker, "ensure_started"),
                        (call_summary_worker, "set_runner"), (call_summary_worker, "ensure_started"),
                        (find_email_worker, "set_runner"), (find_email_worker, "ensure_started")):
        monkeypatch.setattr(owner, name, nothing)


@pytest.fixture
def world(monkeypatch):
    """A fake portal pipeline and drafts store, the provider registered by starting the real app
    through the TestClient."""
    state = {"rows": [], "store": {"drafts": []}, "portal_calls": [], "portal_down": None}

    def fake_portal(path, method="GET", body=None):
        state["portal_calls"].append((method, path))
        if state["portal_down"] is not None:
            raise state["portal_down"]
        return {"ok": True, "proposals": state["rows"]}

    client = _ProjClient(state["store"])
    state["client"] = client
    monkeypatch.setattr(main, "_portal", fake_portal)
    monkeypatch.setattr(drafts, "get_client", lambda: client)
    monkeypatch.setitem(main._PIPELINE_CACHE, "rows", None)
    monkeypatch.setitem(main._PIPELINE_CACHE, "fetched_at", None)
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    _quiet_startup(monkeypatch)
    from fastapi.testclient import TestClient
    with TestClient(main.app):
        yield state
    sent_proposals.set_provider(None)


def _call(**kw):
    kw.setdefault("since", NOW - timedelta(days=90))
    return sent_proposals.people(**kw)


def _pairs(out):
    return [(r["project_id"], r["email"]) for r in out["rows"]]


# ── who comes back ───────────────────────────────────────────────────────────────────────────────
def test_a_sent_direct_and_a_sent_gc_proposal_come_back_one_row_per_recipient(world):
    world["store"]["drafts"] += [_draft("d1", audience="Direct"),
                                 _draft("g1", audience=" GC ", contact_email="est@bigbuild.com",
                                        contact_name="Erin Estimator", contact_phone="816-555-0199")]
    world["rows"] += [
        _row("g1", customer_email="est@bigbuild.com", customer_name="Erin",
             recipients=["est@bigbuild.com", "pm@bigbuild.com", "bids@bigbuild.com"]),
        _row("d1"),
    ]
    out = _call()
    assert out["freshness"] == "live"
    assert _pairs(out) == [("g1", "est@bigbuild.com"), ("g1", "pm@bigbuild.com"),
                           ("g1", "bids@bigbuild.com"), ("d1", "pat@acme-owner.com")]
    assert [r["pipeline"] for r in out["rows"]] == ["gc", "gc", "gc", "direct"]
    d1 = out["rows"][-1]
    assert d1["project_name"] == "Project d1"
    assert d1["bid"] == 12500
    assert d1["outcome"] == "Waiting"
    assert d1["scope_name"] is None


def test_a_draft_with_no_audience_is_direct(world):
    world["store"]["drafts"].append(_draft("d1"))
    world["rows"].append(_row("d1"))
    assert [r["pipeline"] for r in _call()["rows"]] == ["direct"]


def _scope(gid, label):
    return {"scope_group": {"id": gid, "label": label}}


def test_scope_email_pending_trashed_missing_and_test_projects_are_left_out(world):
    world["store"]["drafts"] += [
        _draft("keep"),
        _draft("pending", **_scope("grp-p", "Breakroom")),
        _draft("pending-sibling", **_scope("grp-p", "Lab 1")),
        _draft("trashed", deleted=True),
        _draft("flagged", is_test=True),                        # the flag says Test
        _draft("named", name="Test garage"),                    # the name rule, nobody said
        _draft("named-zz", name="zz scratch"),
        _draft("real-named", name="Test garage", is_test=False),  # the flag says real: it wins
        _draft("demolition", name="Demolition Center"),         # "demo" inside a word is real
    ]
    world["rows"] += [_row("keep"), _row("pending", scope_send_pending=True), _row("trashed"),
                      _row("missing"), _row("flagged"), _row("named"), _row("named-zz"),
                      _row("real-named"), _row("demolition")]
    assert [r["project_id"] for r in _call()["rows"]] == ["keep", "real-named", "demolition"]


def test_scope_email_pending_follows_the_drafts_group_as_the_board_does(world):
    """The board (main._stamp_scopes) lets the DRAFTS decide who is in a group: a scope taken out of
    its group keeps a stale scope_group and scope_send_pending on its portal row, and is an ordinary
    sent proposal again. So is a scope that is no LIVE member of its group (drafts.live_scope_members:
    an archived scope, or a Test scope beside real ones). The provider asks the same question."""
    world["store"]["drafts"] += [
        _draft("waiting", **_scope("grp-a", "Breakroom")),
        _draft("waiting-sibling", **_scope("grp-a", "Lab 1")),
        _draft("lone", **_scope("grp-b", "Solo")),                  # the group's one live member
        _draft("taken-out"),                                         # the draft is in no group now
        _draft("archived-scope", archived=True, **_scope("grp-c", "Old")),
        _draft("archived-sibling", **_scope("grp-c", "New")),
        _draft("test-scope", is_test=True, **_scope("grp-d", "Test one")),
        _draft("real-sibling", **_scope("grp-d", "Real one")),
    ]
    world["rows"] += [_row(pid, scope_send_pending=True, scope_group="grp-stale")
                      for pid in ("waiting", "lone", "taken-out", "archived-scope")]
    assert [r["project_id"] for r in _call()["rows"]] == ["taken-out", "archived-scope"]


def test_a_draft_outside_the_boards_300_most_recent_is_still_found_and_test_checked(world, monkeypatch):
    newest = [_draft("n%03d" % i, updated=_ago(1)) for i in range(300)]
    old_real = _draft("old-real", updated=_ago(80))
    old_test = _draft("old-test", is_test=True, updated=_ago(80))
    world["store"]["drafts"] += newest + [old_real, old_test]
    world["rows"] += [_row("old-real", sent_at=_ago(80)), _row("old-test", sent_at=_ago(80))]
    asked = []
    monkeypatch.setattr(drafts, "list_drafts",
                        lambda *a, **k: asked.append(1) or [{"id": d["id"]} for d in newest])
    out = _call()
    assert [r["project_id"] for r in out["rows"]] == ["old-real"]
    assert not asked, "the provider must look drafts up by id, not through the board's capped list"


def test_with_the_drafts_unreadable_it_answers_offline_with_no_rows(world, monkeypatch):
    world["rows"].append(_row("d1"))

    def broken():
        raise RuntimeError("PostgREST is down")
    monkeypatch.setattr(drafts, "get_client", broken)
    assert _call() == {"rows": [], "freshness": "offline"}
    # The provider's own answer, not BD's catch-all: it does not raise.
    assert main._sent_proposal_people(since=NOW - timedelta(days=90)) == {
        "rows": [], "freshness": "offline"}


# ── the sent date ────────────────────────────────────────────────────────────────────────────────
def test_the_sent_date_is_the_pipelines_sent_at_the_latest_send(world):
    """First sent 120 days ago, resent 10 days ago: the pipeline's sent_at is the resend, which is
    what dates the row and what the "sent since" cut reads (decided 3)."""
    world["store"]["drafts"] += [_draft("resent"), _draft("old")]
    world["rows"] += [_row("resent", sent_at=_ago(10), created_at=_ago(120)),
                      _row("old", sent_at=_ago(120), created_at=_ago(120))]
    out = _call()
    assert [(r["project_id"], r["sent_at"]) for r in out["rows"]] == [("resent", _ago(10))]


def test_the_since_cut_takes_a_date_in_central_time(world):
    world["store"]["drafts"] += [_draft("in"), _draft("out")]
    # 2026-09-16 00:00 Central is 05:00 UTC
    world["rows"] += [_row("in", sent_at="2026-09-16T05:00:00+00:00"),
                      _row("out", sent_at="2026-09-16T04:59:00+00:00")]
    out = sent_proposals.people(since=date(2026, 9, 16))
    assert [r["project_id"] for r in out["rows"]] == ["in"]


def test_a_since_with_no_timezone_is_central_time(world):
    """BD's own rule (bd/bizdate.parse_ts): a moment with no offset is Central wall-clock time."""
    world["store"]["drafts"] += [_draft("in"), _draft("out")]
    world["rows"] += [_row("in", sent_at="2026-09-16T05:00:00+00:00"),
                      _row("out", sent_at="2026-09-16T04:59:00+00:00")]
    for since in (datetime(2026, 9, 16), "2026-09-16T00:00:00", "2026-09-16"):
        assert [r["project_id"] for r in sent_proposals.people(since=since)["rows"]] == ["in"], since


@pytest.mark.parametrize("since", ["last 90 days", "2026-13-45", 90, object()])
def test_an_unreadable_since_lists_nobody_rather_than_all_of_history(world, since, caplog):
    world["store"]["drafts"].append(_draft("ancient"))
    world["rows"].append(_row("ancient", sent_at="2020-01-01T12:00:00+00:00"))
    with pytest.raises(ValueError):
        main._sent_proposal_people(since=since)
    caplog.set_level(logging.DEBUG)
    assert sent_proposals.people(since=since)["rows"] == []
    assert "ValueError" in _log_text(caplog)


def test_one_project_id_ignores_the_date(world):
    world["store"]["drafts"] += [_draft("old"), _draft("new")]
    world["rows"] += [_row("old", sent_at=_ago(400)), _row("new")]
    out = sent_proposals.people(project_id="old")
    assert [r["project_id"] for r in out["rows"]] == ["old"]


# ── the Bid and the scope ────────────────────────────────────────────────────────────────────────
def test_the_bid_is_the_approved_total_else_the_drafts_bid(world):
    world["store"]["drafts"] += [_draft("a"), _draft("c"), _draft("none", proposal_lump_sum=None)]
    world["rows"] += [_row("a", approved_total=27653.0, proposal_status="approved",
                           approved_at=_ago(5)),
                      _row("c"), _row("none")]
    assert [r["bid"] for r in _call()["rows"]] == [27653.0, 12500, None]


def test_a_scope_carries_its_name_only_when_the_project_has_several_live_scopes(world):
    """The board names a scope only when its group has more than one live member (portal.js reads
    scope_count > 1): a lone scope, one whose sibling is archived, Test or trashed, is unnamed."""
    world["store"]["drafts"] += [
        _draft("s1", **_scope("grp-1", "Breakroom")), _draft("s2", **_scope("grp-1", "Lab 1")),
        _draft("lone", **_scope("grp-2", "Solo")),
        _draft("a1", **_scope("grp-3", "Kept")),
        _draft("a2", archived=True, **_scope("grp-3", "Archived")),
        _draft("t1", **_scope("grp-4", "Real")),
        _draft("t2", is_test=True, **_scope("grp-4", "Test sibling")),
        _draft("x1", **_scope("grp-5", "Survivor")),
        _draft("x2", deleted=True, **_scope("grp-5", "Trashed")),
    ]
    world["rows"] += [_row(pid) for pid in ("s1", "s2", "lone", "a1", "t1", "x1")]
    assert [(r["project_id"], r["scope_name"]) for r in _call()["rows"]] == [
        ("s1", "Breakroom"), ("s2", "Lab 1"), ("lone", None), ("a1", None), ("t1", None),
        ("x1", None)]


def test_the_groups_are_read_once_however_many_scopes(world):
    world["store"]["drafts"] += [_draft("s%d" % i, **_scope("grp-%d" % (i % 3), "S%d" % i))
                                 for i in range(9)]
    world["rows"] += [_row("s%d" % i) for i in range(9)]
    reads = world["client"].reads
    assert len(_call()["rows"]) == 9
    assert world["client"].reads - reads == 2        # the drafts by id, then every group at once


# ── Won / Lost / Waiting: a port of crm-core.js isWon / isLost ───────────────────────────────────
OUTCOME_FIXTURES = [
    # (name, row as the provider sees it: the portal row plus the draft's by-hand won_at)
    ("sent", {"proposal_status": "sent", "deposit_status": "pending", "deposit_required": True}),
    ("viewed", {"proposal_status": "viewed", "deposit_status": "pending", "deposit_required": True}),
    ("approved, deposit still owed", {"proposal_status": "approved", "approved_at": "2026-12-01",
                                      "deposit_status": "pending", "deposit_required": True}),
    ("approved, deposit invoiced", {"proposal_status": "approved", "approved_at": "2026-12-01",
                                    "deposit_status": "invoiced", "deposit_required": True,
                                    "deposit_requested_at": "2026-12-02"}),
    ("approved, deposit received", {"proposal_status": "approved", "approved_at": "2026-12-01",
                                    "deposit_status": "received", "deposit_required": True}),
    ("approved, no deposit wanted", {"proposal_status": "approved", "approved_at": "2026-12-01",
                                     "deposit_status": "pending", "deposit_required": False}),
    ("approved, no deposit wanted but invoiced", {
        "proposal_status": "approved", "approved_at": "2026-12-01", "deposit_status": "pending",
        "deposit_required": False, "deposit_requested_at": "2026-12-02"}),
    ("no deposit flag at all", {"proposal_status": "approved", "approved_at": "2026-12-01",
                                "deposit_status": "pending"}),
    ("moved past approval, stamp kept", {"proposal_status": "scheduled", "approved_at": "2026-12-01",
                                         "deposit_status": "received", "deposit_required": True}),
    ("no deposit wanted, never approved", {"proposal_status": "sent", "deposit_status": "pending",
                                           "deposit_required": False}),
    ("won by hand on a sent proposal", {"proposal_status": "sent", "deposit_status": "pending",
                                        "deposit_required": True, "won_at": "2026-12-03"}),
    ("closed lost", {"proposal_status": "closed_lost", "deposit_status": "pending",
                     "deposit_required": True}),
    ("closed lost after approval", {"proposal_status": "closed_lost", "approved_at": "2026-12-01",
                                    "deposit_status": "received", "deposit_required": True}),
    ("won by hand, then lost", {"proposal_status": "closed_lost", "won_at": "2026-12-03",
                                "deposit_status": "pending", "deposit_required": True}),
    ("empty won mark", {"proposal_status": "sent", "won_at": "", "deposit_status": "received",
                        "deposit_required": True}),
    ("no status at all", {}),
]
EXPECTED_OUTCOME = {
    "sent": "Waiting", "viewed": "Waiting", "approved, deposit still owed": "Waiting",
    "approved, deposit invoiced": "Waiting", "approved, deposit received": "Won",
    "approved, no deposit wanted": "Won", "approved, no deposit wanted but invoiced": "Waiting",
    "no deposit flag at all": "Waiting", "moved past approval, stamp kept": "Won",
    "no deposit wanted, never approved": "Waiting", "won by hand on a sent proposal": "Won",
    "closed lost": "Lost", "closed lost after approval": "Lost", "won by hand, then lost": "Lost",
    "empty won mark": "Waiting", "no status at all": "Waiting",
}


def test_the_python_outcome_reads_every_fixture_as_the_board_does():
    for name, row in OUTCOME_FIXTURES:
        assert sent_proposal_people.outcome(row) == EXPECTED_OUTCOME[name], name


@needs_node
def test_the_python_outcome_agrees_with_crm_core_js_on_every_fixture():
    script = (
        "const C = require(%s);\n"
        "const rows = %s;\n"
        "console.log(JSON.stringify(rows.map((p) => C.isLost(p) ? 'Lost' : C.isWon(p) ? 'Won' "
        ": 'Waiting')));\n" % (json.dumps(str(CORE)), json.dumps([r for _, r in OUTCOME_FIXTURES])))
    proc = subprocess.run(["node", "-e", script], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    js = json.loads(proc.stdout.strip().splitlines()[-1])
    assert len(js) == len(OUTCOME_FIXTURES)
    for (name, row), got in zip(OUTCOME_FIXTURES, js):
        assert got == sent_proposal_people.outcome(row), "the two languages disagree about %r" % name


def test_the_provider_reads_the_by_hand_won_mark_off_the_draft(world):
    world["store"]["drafts"] += [_draft("won", won={"at": _ago(3), "by": "kyle@wetreadwell.com"}),
                                 _draft("owed"), _draft("lost")]
    world["rows"] += [_row("won"),
                      _row("owed", proposal_status="approved", approved_at=_ago(4)),
                      _row("lost", proposal_status="closed_lost")]
    assert [r["outcome"] for r in _call()["rows"]] == ["Won", "Waiting", "Lost"]


# ── names and phones ─────────────────────────────────────────────────────────────────────────────
def test_only_the_drafts_contact_has_a_phone_and_names_follow_the_spec_order(world):
    world["store"]["drafts"].append(_draft("p1", contact_email="Pat@Acme-Owner.com",
                                           contact_name="Pat Owner", contact_phone="913-555-0101"))
    world["rows"] += [
        _row("p1", customer_email="rita@acme-owner.com", customer_name="Rita Approver",
             recipients=["pat@acme-owner.com", "rita@acme-owner.com", "john.smith@acme-owner.com"]),
        # A second proposal is still one pipeline read: never a portal call per proposal.
    ]
    world["store"]["drafts"].append(_draft("p2", contact_email="", contact_name="", contact_phone=""))
    world["rows"].append(_row("p2", customer_email="sam@other.com", customer_name="",
                              recipients=["sam@other.com"]))
    out = _call()
    people = [(r["email"], r["name"], r["phone"]) for r in out["rows"]]
    assert people == [
        ("pat@acme-owner.com", "Pat Owner", "913-555-0101"),     # the draft's own contact
        ("rita@acme-owner.com", "Rita Approver", None),          # the portal's customer
        ("john.smith@acme-owner.com", None, None),               # nobody: never guessed off the address
        ("sam@other.com", None, None),
    ]
    assert world["portal_calls"] == [("GET", "/api/admin/pipeline")]


def test_every_row_carries_the_projects_company_box_and_says_which_is_the_drafts_own_contact(world):
    """The Company box (#1030) is the PROJECT's, so the provider passes it on every row of the proposal,
    trimmed, and None when blank or missing (an older project). It also says which row is the draft's own
    contact: BD decides who the box describes (that contact, and recipients at the same non-free domain).
    The fake store answers only named JSON paths and raises on a whole blob, so the box reaching a row at
    all proves it was read as `data->>contact_company`."""
    world["store"]["drafts"] += [
        _draft("p1", contact_email="Pat@Acme-Owner.com", contact_company="  Acme Owner Group  "),
        _draft("p2", contact_company="   "),                 # typed blank: nothing
        _draft("p3"),                                         # no box at all: an older project
    ]
    world["rows"] += [_row("p1", recipients=["pat@acme-owner.com", "pm@acme-owner.com", "gc@elsewhere.com"]),
                      _row("p2"), _row("p3")]
    rows = _call()["rows"]
    assert [(r["project_id"], r["email"], r["company"], r["is_contact"]) for r in rows] == [
        ("p1", "pat@acme-owner.com", "Acme Owner Group", True),
        ("p1", "pm@acme-owner.com", "Acme Owner Group", False),
        ("p1", "gc@elsewhere.com", "Acme Owner Group", False),
        ("p2", "pat@acme-owner.com", None, True),
        ("p3", "pat@acme-owner.com", None, True),
    ]


def test_every_row_carries_the_contacts_domain_even_when_the_contact_was_not_a_recipient(world):
    """The box describes the contact's colleagues whether or not the contact got the proposal (spec #1022),
    so the contact's email domain rides every row of the proposal, lower case; None when the draft has no
    usable contact email. Only the domain: never the contact's address on someone else's row."""
    world["store"]["drafts"] += [
        _draft("p1", contact_email=" Estimating@Acme-Owner.com ", contact_company="Acme Owner Group"),
        _draft("p2", contact_email="", contact_company="Acme Owner Group"),
        _draft("p3", contact_email="not an email", contact_company="Acme Owner Group"),
    ]
    world["rows"] += [_row("p1", recipients=["pm@acme-owner.com", "ap@acme-owner.com"]),
                      _row("p2", recipients=["pm@acme-owner.com"]),
                      _row("p3", recipients=["pm@acme-owner.com"])]
    rows = _call()["rows"]
    assert [(r["project_id"], r["email"], r["contact_domain"], r["is_contact"]) for r in rows] == [
        ("p1", "pm@acme-owner.com", "acme-owner.com", False),
        ("p1", "ap@acme-owner.com", "acme-owner.com", False),
        ("p2", "pm@acme-owner.com", None, False),
        ("p3", "pm@acme-owner.com", None, False),
    ]
    assert all("estimating@" not in str(v).lower() for r in rows for v in r.values())


def test_the_company_box_is_read_as_a_named_json_path(world, monkeypatch):
    """Never the whole blob: the select names `data->>contact_company`, as it names the contact's
    other fields."""
    seen = []
    real = _ProjTable.select

    def spy(self, cols="*", *a, **k):
        seen.append(cols)
        return real(self, cols, *a, **k)
    monkeypatch.setattr(_ProjTable, "select", spy)
    world["store"]["drafts"].append(_draft("p1", contact_company="Acme Owner Group"))
    world["rows"].append(_row("p1"))
    assert _call()["rows"][0]["company"] == "Acme Owner Group"
    assert any("contact_company:data->>contact_company" in c for c in seen), seen


def test_a_row_with_no_recipients_list_falls_back_to_the_customer_email(world):
    world["store"]["drafts"].append(_draft("p1"))
    row = _row("p1")
    del row["recipients"]
    world["rows"].append(row)
    assert _pairs(_call()) == [("p1", "pat@acme-owner.com")]


# ── live, stale, offline ─────────────────────────────────────────────────────────────────────────
def test_portal_offline_with_no_cache_gives_no_rows_and_offline(world):
    world["store"]["drafts"].append(_draft("d1"))
    world["portal_down"] = HTTPException(502, "Could not reach the customer portal.")
    assert _call() == {"rows": [], "freshness": "offline"}


def test_portal_offline_with_a_cache_gives_the_cached_rows_and_stale(world):
    world["store"]["drafts"].append(_draft("d1"))
    world["rows"].append(_row("d1"))
    assert _call()["freshness"] == "live"
    world["portal_down"] = HTTPException(502, "Could not reach the customer portal.")
    out = _call()
    assert out["freshness"] == "stale"
    assert _pairs(out) == [("d1", "pat@acme-owner.com")]


def test_with_nothing_registered_bd_gets_an_empty_offline_answer(monkeypatch):
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    assert sent_proposals.people(since=NOW) == {"rows": [], "freshness": "offline"}


def test_a_provider_that_raises_reaches_bd_as_offline(monkeypatch, caplog):
    def boom(**kw):
        raise ValueError("pat@acme-owner.com 913-555-0101")
    monkeypatch.setattr(sent_proposals, "_PROVIDER", boom)
    caplog.set_level(logging.DEBUG)
    assert sent_proposals.people(since=NOW) == {"rows": [], "freshness": "offline"}
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "ValueError" in text and "pat@" not in text and "555" not in text


# ── it writes nothing ────────────────────────────────────────────────────────────────────────────
def test_it_writes_nothing_to_the_drafts_or_the_portal(world):
    world["store"]["drafts"] += [_draft("d1"), _draft("g1", audience="GC",
                                                     won={"at": _ago(3)})]
    world["rows"] += [_row("d1"), _row("g1", recipients=["a@b.com", "c@d.com"])]
    drafts_before = copy.deepcopy(world["store"])
    rows_before = copy.deepcopy(world["rows"])
    _call()
    world["portal_down"] = HTTPException(502, "down")
    _call()                                     # stale: the cache's own row objects
    assert world["store"] == drafts_before
    assert world["rows"] == rows_before
    assert main._PIPELINE_CACHE["rows"] == rows_before
    assert {m for m, _ in world["portal_calls"]} == {"GET"}


# ── registration, and no service token ───────────────────────────────────────────────────────────
def test_starting_the_app_hands_bd_a_callable(monkeypatch):
    """The real startup, through the TestClient: a lifespan in place of the startup hooks, or the
    hook dropped, leaves BD with nothing and this fails."""
    from fastapi.testclient import TestClient
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    _quiet_startup(monkeypatch)
    try:
        with TestClient(main.app):
            got = sent_proposals.provider()
            assert callable(got)
            assert got is main._sent_proposal_people
    finally:
        sent_proposals.set_provider(None)


@pytest.mark.parametrize("rows", [5, "abc", None, [1, "x"]])
def test_a_provider_answering_nonsense_reaches_bd_as_offline(monkeypatch, rows):
    monkeypatch.setattr(sent_proposals, "_PROVIDER", lambda **kw: {"rows": rows, "freshness": "live"})
    out = sent_proposals.people(since=NOW)
    assert out == {"rows": [], "freshness": "offline"}


def test_an_unknown_freshness_word_reaches_bd_as_offline(monkeypatch):
    monkeypatch.setattr(sent_proposals, "_PROVIDER", lambda **kw: {"rows": [], "freshness": "fine"})
    assert sent_proposals.people(since=NOW) == {"rows": [], "freshness": "offline"}


def test_no_service_token_is_added_or_checked():
    for path in (ROOT / "backend" / "sent_proposal_people.py", ROOT / "backend" / "bd" / "sent_proposals.py"):
        src = path.read_text(encoding="utf-8").lower()
        assert "service_token" not in src and "service-token" not in src, path
    import inspect
    src = inspect.getsource(main._sent_proposal_people).lower()
    assert "service_token" not in src and "service-token" not in src


# ── the log ──────────────────────────────────────────────────────────────────────────────────────
FIXTURE_SECRETS = ("pat@acme-owner.com", "rita@acme-owner.com", "913-555-0101", "Pat Owner",
                   "Rita Approver", "acme-owner")


def _log_text(caplog):
    return "\n".join(r.getMessage() for r in caplog.records)


def test_an_offline_and_a_stale_call_log_the_type_and_the_word_and_no_contact_details(world, caplog):
    world["store"]["drafts"].append(_draft("p1"))
    world["rows"].append(_row("p1", customer_email="rita@acme-owner.com",
                              customer_name="Rita Approver",
                              recipients=["pat@acme-owner.com", "rita@acme-owner.com"]))
    caplog.set_level(logging.DEBUG)
    # The portal's error text can quote a row: it must not reach the log on a BD call.
    quoting = HTTPException(502, "Portal error: rita@acme-owner.com 913-555-0101 bounced")
    world["portal_down"] = quoting
    assert _call()["freshness"] == "offline"
    offline = _log_text(caplog)
    assert "HTTPException" in offline and "offline" in offline
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) == 1, offline
    caplog.clear()
    world["portal_down"] = None
    assert _call()["freshness"] == "live"
    world["portal_down"] = quoting
    assert _call()["freshness"] == "stale"
    stale = _log_text(caplog)
    assert "HTTPException" in stale and "stale" in stale
    assert len([r for r in caplog.records if r.levelno >= logging.WARNING]) == 1, stale
    assert "bounced" not in offline + stale
    for secret in FIXTURE_SECRETS:
        assert secret.lower() not in (offline + stale).lower(), secret


def test_a_drafts_failure_logs_its_type_and_no_contact_details(world, monkeypatch, caplog):
    world["rows"].append(_row("p1"))

    def broken():
        raise RuntimeError("row pat@acme-owner.com 913-555-0101 would not decode")
    monkeypatch.setattr(drafts, "get_client", broken)
    caplog.set_level(logging.DEBUG)
    assert _call()["freshness"] == "offline"
    text = _log_text(caplog)
    assert "RuntimeError" in text and "offline" in text
    for secret in FIXTURE_SECRETS:
        assert secret.lower() not in text.lower(), secret
