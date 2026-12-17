"""A small world for the bell's feed tests (#969, #970, spec #967, seam 1).

Driven through the feed API as a signed-in person, the way the bell on every page drives it. The
sources are faked where the bell reads them: the Projects (the drafts table and the drafts list),
the portal's message cache and the old bell's state, the Notification Sending roster and the
portal's rows of sent Proposals (through a fake portal call), and the role lists (the store's own
table). The bell reads the portal away from the feed request (#970 review): here that read runs at
once and is never kept, so each poll sees the portal as the test has just left it. The store is the in-memory
data-store fake with identity ids, and the clock is set in Central.

Staff act through the real routes (assign, status, trash, test flag), so what they do reaches the
bell the way it does in the app: drafts.log_event, the moment it happens.
"""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

import basisboard_client
import bell
import drafts
import main
import nav_access
import notification_store
import notifications
import profiles
import project_facts
import supabase_client
from conftest import FakeClient

client = TestClient(main.app)

KYLE, WILL, RJ, KYLENE, ADMIN = ("kyle@example.test", "will@example.test", "rj@example.test",
                                 "kylene@example.test", "admin@example.test")
GONE = "paused@example.test"
TOKENS = {"kyle": KYLE, "will": WILL, "rj": RJ, "kylene": KYLENE, "admin": ADMIN, "gone": GONE}

# 10:00 AM Central on Tuesday 15 December 2026.
NOON_ISH = datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc)


class World:
    def __init__(self):
        self.now = NOON_ISH
        self.state = {}                    # the old bell's JSON state (its source caches)
        self.portal_rows = []              # the board's cached portal rows (sent Proposals)
        self.recipients = []               # the Notification Sending roster's rows
        self.overrides = []                # its per-project adds and mutes
        self.portal_down = False           # the portal answers nothing while this is set
        self.store = {"profiles": [
            {"id": "u%d" % i, "email": e, "role": role, "status": s}
            for i, (e, role, s) in enumerate([
                (KYLE, "admin", "active"), (WILL, "admin", "active"), (RJ, "user", "active"),
                (KYLENE, "user", "active"), (ADMIN, "super_admin", "active"),
                (GONE, "user", "paused")])]}
        self.db = FakeClient(self.store, identity=("notification_events", "notifications"))
        self._msg = 100

    # ── the Projects ──
    def project(self, pid, name, **kw):
        """A Project of Kyle's (he created it) unless `owner_email` says otherwise."""
        owner = kw.pop("owner_email", KYLE)
        data = dict({"project_name": name, "archived": False, "deadline": "2027-03-01"}, **kw)
        self.store.setdefault("drafts", []).append({
            "id": pid, "data": data, "owner_email": owner, "created_at": self.now.isoformat(),
            "updated_at": self.now.isoformat(), "deleted_at": None})

    def set(self, pid, **kw):
        row = next(r for r in self.store["drafts"] if r["id"] == pid)
        row["data"] = dict(row["data"], **kw)

    def summaries(self):
        out = []
        for r in self.store.get("drafts", []):
            if r.get("deleted_at"):
                continue
            d = r["data"]
            out.append({
                "id": r["id"], "project_name": d.get("project_name"),
                "deadline": d.get("deadline"), "archived": bool(d.get("archived")),
                "audience": d.get("audience"), "is_test": d.get("is_test"),
                "owner_email": r.get("owner_email"),
                "assigned_estimator": d.get("assigned_estimator"),
                "scope_group_id": d.get("scope_group_id")
                or (d.get("scope_group") or {}).get("id"),
                "proposal_of": d.get("proposal_of"),
                "updated_at": r.get("updated_at"), "created_at": r.get("created_at")})
        return out

    def sent(self, pid, name, **row):
        """The Proposal has been sent: the portal has a row for it."""
        self.portal_rows.append(dict({"proposal_id": pid, "project_name": name}, **row))

    # ── the Customer ──
    def customer_message(self, pid, name, body="When can you start?", at=None, msg_type=""):
        self._msg += 1
        self.state.setdefault("portal_messages", []).insert(0, {
            "id": self._msg, "proposal_id": pid, "project_name": name, "customer_name": "Dana",
            "body": body, "created_at": (at or self.now).isoformat(), "msg_type": msg_type})
        return self._msg

    def approved(self, pid, name):
        """The CRM diff saw the Customer approve (today's builder, until the outbox, #974)."""
        self.state.setdefault("crm_events", []).append({
            "id": "crm:proposal_status:approved:%s:%s" % (pid, self.now.isoformat()),
            "kind": "crm_step", "icon": "check-circle", "proposal_id": pid,
            "ts": self.now.isoformat(), "link": "/portal.html?open=" + pid, "title": name,
            "body": "Approved the proposal"})

    def opened(self, pid, name):
        self.state.setdefault("crm_events", []).append({
            "id": "crm:proposal_status:viewed:%s:%s" % (pid, self.now.isoformat()),
            "kind": "crm_step", "icon": "eye", "proposal_id": pid, "ts": self.now.isoformat(),
            "link": "/portal.html?open=" + pid, "title": name, "body": "Opened the proposal"})

    def basisboard_moved(self, ref, name):
        self.state.setdefault("pipeline_events", []).append({
            "id": "pl:stage:%s:%s" % (ref, self.now.isoformat()), "kind": "pipeline_stage",
            "icon": "arrow-right", "ref": ref, "ts": self.now.isoformat(), "link": "/crm.html",
            "title": name, "body": "Moved to Bidding"})

    # ── staff, through the tool ──
    def filed_to_dropbox(self, pid, name, by=RJ):
        drafts.log_event(pid, by, "to_dropbox", {"project_name": name, "label": "Commercial"})

    def act(self, who, method, path, body=None):
        r = client.request(method, path, json=body,
                           headers={"Authorization": "Bearer " + who})
        assert r.status_code == 200, r.text
        return r.json()

    def roles(self, **lists):
        for role, emails in lists.items():
            self.act("admin", "PUT", "/api/bell/roles", {"role": role, "emails": emails})

    # ── a signed-in person ──
    def bell(self, who, **params):
        r = client.get("/api/bell", params=params, headers={"Authorization": "Bearer " + who})
        assert r.status_code == 200, r.text
        return r.json()

    def team(self, who):
        return self.bell(who, view="team")

    def post(self, who, action, body):
        r = client.post("/api/bell/" + action, json=body,
                        headers={"Authorization": "Bearer " + who})
        assert r.status_code == 200, r.text
        return r.json()

    def open_panel(self, who):
        """What the bell does when the panel opens: read, then seen up to the newest row shown."""
        feed = self.bell(who)
        newest = max([c["row_id"] for c in feed["cards"]] or [0])
        return feed, self.post(who, "seen", {"up_to": newest})

    def badge(self, who):
        return self.bell(who)["badge"]

    def titles(self, who, **params):
        return [c["title"] for c in self.bell(who, **params)["cards"]]

    def card(self, who, title_part, **params):
        cards = self.bell(who, **params)["cards"]
        hits = [c for c in cards if title_part in c["title"]]
        assert len(hits) == 1, [c["title"] for c in cards]
        return hits[0]


def _fake_portal(world):
    def portal(path, method="GET", body=None):
        if world.portal_down:
            raise RuntimeError("the portal is down")
        if path == "/api/admin/pipeline":
            return {"ok": True, "proposals": list(world.portal_rows)}
        if path == "/api/admin/notify-recipients":
            return {"ok": True, "recipients": list(world.recipients)}
        if path == "/api/admin/notify-overrides":
            return {"ok": True, "overrides": list(world.overrides)}
        raise AssertionError("the bell asked the portal for " + path)
    return portal


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setattr(notification_store, "get_client", lambda: w.db)
    monkeypatch.setattr(profiles, "get_client", lambda: w.db)
    monkeypatch.setattr(drafts, "get_client", lambda: w.db)
    monkeypatch.setattr(project_facts, "now_utc", lambda: w.now)
    monkeypatch.setattr(drafts, "_now_iso", lambda: w.now.isoformat())
    monkeypatch.setattr(notifications, "_load_state", lambda: w.state)
    monkeypatch.setattr(notifications, "_save_state", lambda st: None)
    monkeypatch.setattr(drafts, "list_drafts", lambda *a, **k: w.summaries())
    monkeypatch.setattr(basisboard_client, "is_configured", lambda: False)
    monkeypatch.delenv("PORTAL_ADMIN_URL", raising=False)
    monkeypatch.delenv("SERVICE_TOKEN", raising=False)
    monkeypatch.setattr(main.leads_worker, "ensure_started", lambda **k: None)
    monkeypatch.setattr(supabase_client, "verify_token",
                        lambda authorization: TOKENS[(authorization or "").split()[-1]])
    monkeypatch.setattr(nav_access, "get", lambda: {"version": 1, "deny": {}})
    monkeypatch.setitem(bell._HOOKS, "portal", _fake_portal(w))
    monkeypatch.setitem(bell._HOOKS, "portal_rows", lambda: list(w.portal_rows))
    monkeypatch.setitem(bell._HOOKS, "pipeline", None)     # read through the fake portal above
    monkeypatch.setitem(bell._HOOKS, "portal_ready", lambda: True)
    monkeypatch.setattr(bell, "_spawn", lambda read: read())
    monkeypatch.setattr(bell, "_TTL_S", 0)
    main._PROFILE_CACHE.clear()
    bell.reset_for_tests()
    yield w
    bell.reset_for_tests()
    main._PROFILE_CACHE.clear()


def launch(world):
    """The first time anybody opens the bell after the deploy."""
    world.bell("kyle")
