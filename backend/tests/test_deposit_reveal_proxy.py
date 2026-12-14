"""POST /api/portal/deposit/{deposit_id}/reveal -- the drawer's Show button for a bank number
(bank_crypto.py, portal repo, 2026-09-29). The drawer's own /api/portal/proposal/{id} no longer
carries routing_number/account_number at all; this is the one route that can still get them, one
deposit at a time.

Three things this file has to prove, none of them satisfied by reading the source:
  * the proxy forwards the SIGNED-IN caller's own email as staff_email -- never one the client
    supplies, or a member could claim someone else's reveal in the portal's audit log.
  * the response is never cached (Cache-Control: no-store) -- it carries the plaintext numbers.
  * the nav gate never refuses this route: /portal.html is LOCKED, and since 2026-10-27 (Hanz chose
    "hides the tab only" for every tab) no TABS entry claims an API route at all.

And since #981 (the 2026-12-14 privacy check: any signed-in account could see a customer's full
bank numbers, and the only record of who looked was a log line every deploy throws away):
  * only the admin and a person given "See full bank numbers" on the Special permissions card may
    reveal; everyone else gets a 403 in plain words and the portal is never asked.
  * every attempt, allowed or refused, writes ONE row to the tool's events table (the History feed,
    in the database, so it survives a deploy): who, when, which deposit, allowed or refused. Never a
    digit of the numbers, in that row or in the logs.
  * a look that cannot be recorded does not happen: the numbers stay hidden.
"""
import logging

import pytest
from fastapi.testclient import TestClient

import drafts
import main
import nav_access
import special_permissions as sp

client = TestClient(main.app)

# The real writer, kept before the autouse `events` fixture below swaps it for a recorder.
_REAL_LOG_EVENT = drafts.log_event


def _wire(monkeypatch, role="admin", email="tester@wetreadwell.com"):
    """Stub the caller's profile (role) and capture what main._portal was handed, mirroring
    test_followup_proxies.py's _wire -- this file's proxy is the same shape as those."""
    cap = {}
    monkeypatch.setattr(main.profiles, "get_by_email", lambda e: {"email": e, "role": role})

    def fake_portal(path, method="GET", body=None):
        cap.update(path=path, method=method, body=body)
        return {"ok": True, "routing_number": "021000021", "account_number": "000123456789",
                "account_type": "checking"}

    monkeypatch.setattr(main, "_portal", fake_portal)
    return cap


def test_reveal_forwards_the_signed_in_users_own_email_never_a_client_supplied_one(monkeypatch):
    cap = _wire(monkeypatch)
    r = client.post("/api/portal/deposit/dep-1/reveal",
                    json={"staff_email": "somebody-else@wetreadwell.com"})
    assert r.status_code == 200, r.text
    assert cap["path"] == "/api/admin/deposit/dep-1/reveal"
    assert cap["method"] == "POST"
    assert cap["body"] == {"staff_email": "tester@wetreadwell.com"}, (
        "a client-supplied staff_email must never reach the portal: %r" % cap["body"])


def test_reveal_response_is_never_cached(monkeypatch):
    _wire(monkeypatch)
    r = client.post("/api/portal/deposit/dep-1/reveal", json={})
    assert r.status_code == 200
    assert r.headers.get("cache-control") == "no-store", (
        "this response carries the plaintext bank numbers and must never be cached: %r"
        % r.headers.get("cache-control"))


def test_reveal_returns_what_the_portal_sent(monkeypatch):
    _wire(monkeypatch)
    body = client.post("/api/portal/deposit/dep-1/reveal", json={}).json()
    assert body["routing_number"] == "021000021"
    assert body["account_number"] == "000123456789"
    assert body["account_type"] == "checking"


def test_an_unsafe_deposit_id_is_refused(monkeypatch):
    cap = _wire(monkeypatch)
    r = client.post("/api/portal/deposit/..%2Fevil/reveal", json={})
    assert r.status_code != 200
    assert cap == {}, "an unsafe id must never reach _portal: %r" % cap


# ── the real nav-access gate, not a source-text grep ──────────────────────────
@pytest.fixture(autouse=True)
def _isolate_policy(tmp_path, monkeypatch):
    monkeypatch.setattr(nav_access, "_FILE", tmp_path / "nav_access.json")
    monkeypatch.setattr(nav_access, "_DATA_DIR", tmp_path)
    monkeypatch.setattr(sp, "_FILE", tmp_path / "special_permissions.json")
    monkeypatch.setattr(sp, "_DATA_DIR", tmp_path)
    main._profile_cache_clear()
    yield
    main._profile_cache_clear()


@pytest.fixture(autouse=True)
def events(monkeypatch):
    """The rows the route hands to the events table, as drafts.log_event receives them. `fail`
    makes a STRICT write raise, the way a real insert does when the database is down."""
    rows = []
    state = {"fail": False}

    def fake_log_event(project_id, actor_email, action, detail=None, strict=False):
        if strict and state["fail"]:
            raise RuntimeError("events insert failed")
        rows.append({"project_id": project_id, "actor_email": actor_email, "action": action,
                     "detail": detail, "strict": strict})

    monkeypatch.setattr(main.drafts, "log_event", fake_log_event)
    return {"rows": rows, "state": state}


def _as(monkeypatch, role, email="staffer@wetreadwell.com"):
    monkeypatch.setattr(main, "_user_email", lambda request: email)
    monkeypatch.setattr(main.profiles, "get_by_email",
                        lambda e: {"id": "u1", "email": email, "role": role, "status": "active"})
    main._profile_cache_clear()
    return TestClient(main.app)


def test_portal_html_cannot_actually_be_denied_so_the_nav_gate_never_decides_this_route(
        monkeypatch):
    """/portal.html is in nav_access.LOCKED — it is HOME_PAGE in auth.js, and sanitize() drops it
    from a deny map on save() (see test_nav_access.py::test_portal_html_can_never_actually_be_
    denied). So calling save({"user": ["/portal.html"]}) here would silently persist NOTHING, and a
    test that then asserted a 403 would be asserting something save() can never produce. The nav
    gate never decides this route; since #981 the "See full bank numbers" permission does. A member
    holding it gets through whatever the tab policy says."""
    nav_access.save({"user": ["/portal.html"]}, "k@x.com")
    sp.save({"staffer@wetreadwell.com": [sp.BANK_NUMBERS]}, "boss@wetreadwell.com")
    c = _as(monkeypatch, "user")
    monkeypatch.setattr(main, "_portal", lambda path, method="GET", body=None: {"ok": True})
    r = c.post("/api/portal/deposit/dep-1/reveal", json={})
    assert r.status_code == 200, r.text


def test_the_gate_does_not_refuse_the_route_even_if_the_board_were_denied(monkeypatch):
    """/portal.html claimed /api/portal/deposit/ until 2026-10-27, when Hanz chose "hides the tab
    only" for every tab and every TABS "api" tuple went empty. Bypasses save()'s LOCKED filter by
    monkeypatching nav_access.get() directly: even a policy denying the board refuses nothing at the
    nav gate. The route stays behind sign-in and, since #981, behind "See full bank numbers"."""
    monkeypatch.setattr(nav_access, "get", lambda: {"deny": {"user": ["/portal.html"]}})
    sp.save({"staffer@wetreadwell.com": [sp.BANK_NUMBERS]}, "boss@wetreadwell.com")
    c = _as(monkeypatch, "user")
    _wire(monkeypatch, role="user", email="staffer@wetreadwell.com")   # stub portal, no network
    main._profile_cache_clear()
    r = c.post("/api/portal/deposit/dep-1/reveal", json={})
    assert r.status_code == 200, r.text
    assert not r.json().get("nav_denied"), r.text


# ── #981: only the admin and "See full bank numbers" may look, and every look is kept ──────────
DIGITS = ("021000021", "000123456789", "123456789")
KYLENE = "kylene@wetreadwell.com"


def _portal_spy(monkeypatch):
    """The portal, answering with real-looking numbers, and every call it was asked."""
    calls = []

    def fake_portal(path, method="GET", body=None):
        calls.append(path)
        return {"ok": True, "routing_number": "021000021", "account_number": "000123456789",
                "account_type": "checking"}

    monkeypatch.setattr(main, "_portal", fake_portal)
    return calls


def test_a_staff_account_without_the_permission_is_refused_in_plain_words(monkeypatch):
    calls = _portal_spy(monkeypatch)
    c = _as(monkeypatch, "user", "kyle@wetreadwell.com")
    r = c.post("/api/portal/deposit/dep-1/reveal", json={})
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == "Only billing and the admin can see full bank numbers.", r.text
    assert calls == [], "a refused reveal still asked the portal for the numbers: %r" % calls
    assert not any(d in r.text for d in DIGITS)


def test_a_grant_of_some_other_tab_does_not_open_the_bank_numbers(monkeypatch):
    calls = _portal_spy(monkeypatch)
    sp.save({KYLENE: [k for k in sp.KEYS if k != sp.BANK_NUMBERS]}, "boss@wetreadwell.com")
    r = _as(monkeypatch, "user", KYLENE).post("/api/portal/deposit/dep-1/reveal", json={})
    assert r.status_code == 403, r.text
    assert calls == []


def test_a_person_given_see_full_bank_numbers_can_reveal(monkeypatch):
    calls = _portal_spy(monkeypatch)
    sp.save({KYLENE: [sp.BANK_NUMBERS]}, "boss@wetreadwell.com")
    r = _as(monkeypatch, "user", KYLENE).post("/api/portal/deposit/dep-1/reveal", json={})
    assert r.status_code == 200, r.text
    assert r.json()["account_number"] == "000123456789"
    assert calls == ["/api/admin/deposit/dep-1/reveal"]


@pytest.mark.parametrize("role", ["admin", "super_admin"])
def test_the_admin_can_reveal_with_no_grant_at_all(monkeypatch, role):
    calls = _portal_spy(monkeypatch)
    r = _as(monkeypatch, role, "boss@wetreadwell.com").post(
        "/api/portal/deposit/dep-1/reveal", json={})
    assert r.status_code == 200, r.text
    assert r.json()["routing_number"] == "021000021"
    assert calls == ["/api/admin/deposit/dep-1/reveal"]


def test_an_allowed_reveal_writes_one_lasting_audit_row(monkeypatch, events):
    _portal_spy(monkeypatch)
    sp.save({KYLENE: [sp.BANK_NUMBERS]}, "boss@wetreadwell.com")
    r = _as(monkeypatch, "user", KYLENE).post("/api/portal/deposit/dep-7/reveal", json={})
    assert r.status_code == 200, r.text
    assert events["rows"] == [{
        "project_id": None, "actor_email": KYLENE, "action": "bank_numbers_revealed",
        "detail": {"deposit_id": "dep-7", "allowed": True}, "strict": True}]


def test_a_refused_reveal_writes_one_lasting_audit_row_too(monkeypatch, events):
    _portal_spy(monkeypatch)
    r = _as(monkeypatch, "user", "kyle@wetreadwell.com").post(
        "/api/portal/deposit/dep-7/reveal", json={})
    assert r.status_code == 403
    assert events["rows"] == [{
        "project_id": None, "actor_email": "kyle@wetreadwell.com",
        "action": "bank_numbers_refused",
        "detail": {"deposit_id": "dep-7", "allowed": False}, "strict": False}]


def test_a_look_that_cannot_be_recorded_does_not_happen(monkeypatch, events):
    """The row is written BEFORE the portal is asked, and strictly: if the events table will not
    take it, the numbers stay hidden rather than being shown with no record of who saw them."""
    calls = _portal_spy(monkeypatch)
    events["state"]["fail"] = True
    r = _as(monkeypatch, "admin", "boss@wetreadwell.com").post(
        "/api/portal/deposit/dep-7/reveal", json={})
    assert r.status_code == 503, r.text
    assert "stay hidden" in r.json()["detail"]
    assert calls == [], "the numbers were fetched with no audit row written"
    assert not any(d in r.text for d in DIGITS)


@pytest.mark.parametrize("status", [404, 502, 503])
def test_an_allowed_look_the_portal_never_answered_is_kept_as_a_failed_one(monkeypatch, events,
                                                                         status):
    """The allowed row goes in before the portal is asked, so when the portal then fails (an
    unknown deposit 404, unreachable 502, not configured 503) the person saw nothing. History must
    say so: a second row, bank_numbers_failed, after the allowed one. The drawer still gets the
    portal's own failure, unchanged."""
    def portal_fails(path, method="GET", body=None):
        raise main.HTTPException(status, "Portal error.")

    monkeypatch.setattr(main, "_portal", portal_fails)
    sp.save({KYLENE: [sp.BANK_NUMBERS]}, "boss@wetreadwell.com")
    r = _as(monkeypatch, "user", KYLENE).post("/api/portal/deposit/dep-7/reveal", json={})
    assert r.status_code == status, r.text
    assert [row["action"] for row in events["rows"]] == ["bank_numbers_revealed",
                                                         "bank_numbers_failed"]
    failed = events["rows"][1]
    assert failed["actor_email"] == KYLENE
    assert failed["detail"]["deposit_id"] == "dep-7"
    assert failed["strict"] is False, "a failed look is already safe; its row is best-effort"


def test_no_bank_digits_reach_the_audit_row_or_the_logs(monkeypatch, events, caplog):
    _portal_spy(monkeypatch)
    caplog.set_level(logging.DEBUG)
    sp.save({KYLENE: [sp.BANK_NUMBERS]}, "boss@wetreadwell.com")
    assert _as(monkeypatch, "user", KYLENE).post(
        "/api/portal/deposit/dep-7/reveal", json={}).status_code == 200
    assert _as(monkeypatch, "user", "kyle@wetreadwell.com").post(
        "/api/portal/deposit/dep-7/reveal", json={}).status_code == 403
    text = repr(events["rows"]) + caplog.text
    assert not any(d in text for d in DIGITS), text


# ── the row goes to the events table, which is in the database and outlives a deploy ──────────
class _Events:
    def __init__(self, fail):
        self.fail, self.inserted = fail, []

    def table(self, name):
        assert name == "events"
        return self

    def insert(self, row):
        self.inserted.append(row)
        return self

    def execute(self):
        if self.fail:
            raise RuntimeError("postgrest down")
        return self


def test_log_event_writes_the_events_table_and_a_strict_write_raises_when_it_cannot(monkeypatch):
    ok = _Events(fail=False)
    monkeypatch.setattr(drafts, "get_client", lambda: ok)
    _REAL_LOG_EVENT(None, KYLENE, "bank_numbers_revealed", {"deposit_id": "dep-7"}, strict=True)
    assert ok.inserted[0]["action"] == "bank_numbers_revealed"
    assert ok.inserted[0]["actor_email"] == KYLENE
    assert ok.inserted[0]["created_at"]

    down = _Events(fail=True)
    monkeypatch.setattr(drafts, "get_client", lambda: down)
    _REAL_LOG_EVENT(None, KYLENE, "bank_numbers_refused", {})            # best-effort: swallowed
    with pytest.raises(Exception):
        _REAL_LOG_EVENT(None, KYLENE, "bank_numbers_revealed", {}, strict=True)
