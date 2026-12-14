"""The sent-proposal people provider (#1023, spec #1022): the proposal tool hands BD the people on its
sent proposals.

Potential BD Contacts lists everyone the tool sent a proposal to. Only the proposal tool can read the
drafts and the portal's sent proposals, so main.py registers a provider with BD at startup
(bd/sent_proposals.py), the way it hands BD the call-summary runner. BD calls it inside the request:
no HTTP, no service token. These tests drive it from the outside, through the callable BD holds, over
a fake portal pipeline and a drafts store that answers PostgREST's named JSON paths:

  * which proposals come back and which are left out (scope email pending, trashed, not found, Test);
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
import sent_people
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


@pytest.fixture
def world(monkeypatch):
    """A fake portal pipeline and drafts store, the provider registered the way startup does."""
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
    main._register_sent_proposal_people()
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


def test_scope_email_pending_trashed_missing_and_test_projects_are_left_out(world):
    world["store"]["drafts"] += [
        _draft("keep"),
        _draft("pending"),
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


def test_a_scope_carries_its_name(world):
    world["store"]["drafts"].append(
        _draft("s1", scope_group={"id": "grp-1", "label": "Breakroom"}))
    world["rows"].append(_row("s1"))
    assert _call()["rows"][0]["scope_name"] == "Breakroom"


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
        assert sent_people.outcome(row) == EXPECTED_OUTCOME[name], name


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
        assert got == sent_people.outcome(row), "the two languages disagree about %r" % name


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
def test_the_startup_hook_hands_bd_a_callable(monkeypatch):
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    assert main._register_sent_proposal_people in main.app.router.on_startup
    main._register_sent_proposal_people()
    try:
        got = sent_proposals.provider()
        assert callable(got)
        assert got is main._sent_proposal_people
    finally:
        sent_proposals.set_provider(None)


def test_no_service_token_is_added_or_checked():
    for path in (ROOT / "backend" / "sent_people.py", ROOT / "backend" / "bd" / "sent_proposals.py"):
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
    world["portal_down"] = HTTPException(502, "Could not reach the customer portal.")
    assert _call()["freshness"] == "offline"
    offline = _log_text(caplog)
    assert "HTTPException" in offline and "offline" in offline
    caplog.clear()
    world["portal_down"] = None
    assert _call()["freshness"] == "live"
    world["portal_down"] = HTTPException(502, "Could not reach the customer portal.")
    assert _call()["freshness"] == "stale"
    stale = _log_text(caplog)
    assert "HTTPException" in stale and "stale" in stale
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
