"""A small world for the bell's feed tests (#969, #970, spec #967, seam 1).

Driven through the feed API as a signed-in person, the way the bell on every page drives it. The
sources are faked where the bell reads them: the Projects (the drafts table and the drafts list),
the portal's staff-event outbox, its slim status read of sent Proposals, its follow-up tasks and
the Notification Sending roster (all through a fake portal call), Basisboard's snapshots (the
store), and the role lists (the store's own table). The bell reads the portal away from the feed request (#970 review): here that read runs at
once and is never kept, so each poll sees the portal as the test has just left it. The store is the in-memory
data-store fake with identity ids, and the clock is set in Central.

Staff act through the real routes (assign, status, trash, test flag), so what they do reaches the
bell the way it does in the app: drafts.log_event, the moment it happens.

Since #972 the feed reads only the store: the notification worker reads the sources on its own
clock. `world.bell()` therefore runs one worker tick at the world's time first (the Project scan
included), the way the spec's seam drives it; `tick=False` reads the feed alone. The board's list
(drafts.list_drafts) keeps its 300 most recently updated, the Project scan reads every Project
(drafts.list_all_drafts), and `world.list_reads` counts both.
"""
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import basisboard_client
import bell
import drafts
import main
import nav_access
import notification_store
import notification_worker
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
        self.outbox = []                   # the portal's staff-event outbox (#974), oldest first
        self.followup_tasks = []           # the portal's follow-up tasks
        self.pruned = []                   # what the portal was asked to prune (the cursor)
        self.portal_rows = []              # the portal's rows of sent Proposals (its status read)
        self.recipients = []               # the Notification Sending roster's rows
        self.overrides = []                # its per-project adds and mutes
        self.portal_down = False           # the portal answers nothing while this is set
        self.alerts = []                   # what the bell asked the portal to email (#976)
        self.alert_fail = set()            # addresses the portal's alert email fails to reach
        self.alert_invalid = set()         # addresses the portal refuses as not an address
        self.alert_status = 0              # the portal refuses the whole alert with this status
        self.down_paths = set()            # ...or only these paths (no query string)
        self.store = {"profiles": [
            {"id": "u%d" % i, "email": e, "role": role, "status": s}
            for i, (e, role, s) in enumerate([
                (KYLE, "admin", "active"), (WILL, "admin", "active"), (RJ, "user", "active"),
                (KYLENE, "user", "active"), (ADMIN, "super_admin", "active"),
                (GONE, "user", "paused")])]}
        self.db = FakeClient(self.store, identity=("notification_events", "notifications"))
        self._msg = 100
        self._bb_items = []                # Basisboard items the next worker read finds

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
                "closed_lost_reason": (d.get("closed_lost") or {}).get("reason"),
                "won_at": (d.get("won") or {}).get("at"),
                "handed_off_at": (d.get("handed_off") or {}).get("at"),
                "on_hold_reason": (d.get("on_hold") or {}).get("reason"),
                "on_hold_until": (d.get("on_hold") or {}).get("until"),
                "notify_picks": d.get("notify_picks"),
                "updated_at": r.get("updated_at"), "created_at": r.get("created_at")})
        return out

    def sent(self, pid, name, **row):
        """The Proposal has been sent: the portal's status read has a row for it."""
        self.portal_rows.append(dict({"proposal_id": pid, "project_name": name, "sent": True},
                                     **row))

    # ── the portal's staff-event outbox (#974) ──
    def outbox_row(self, pid, event_type, *, actor_kind="customer", actor_email=None, at=None,
                   project=None, emailed=(), **detail):
        """One row the portal wrote: what happened, who did it and when."""
        self._msg += 1
        self.outbox.append({
            "id": self._msg, "event_type": event_type, "proposal_id": pid,
            "occurred_at": (at or self.now).isoformat(), "actor_kind": actor_kind,
            "actor_email": actor_email, "detail": detail, "emailed": list(emailed),
            "project_name": project, "scope_label": None})
        return self._msg

    # ── the Customer ──
    def customer_message(self, pid, name, body="When can you start?", at=None, msg_type=""):
        if msg_type == "deposit_submitted":
            return self.outbox_row(pid, "deposit_details", actor_email="dana@customer.example",
                                   at=at, project=name, method="check")
        return self.outbox_row(pid, "customer_message", actor_email="dana@customer.example",
                               at=at, project=name, source="chat", author="dana@customer.example",
                               preview=body)

    def approved(self, pid, name, **detail):
        return self.outbox_row(pid, "proposal_approved", actor_email="dana@customer.example",
                               project=name, **dict({"name": "Dana Reed", "total": 12000}, **detail))

    def opened(self, pid, name, revision_no=1):
        return self.outbox_row(pid, "proposal_opened", actor_email="dana@customer.example",
                               project=name, revision_no=revision_no)

    def basisboard_moved(self, ref, name):
        """Basisboard moved an opportunity: the worker's next read diffs it against the saved
        snapshot (notifications.collect_items), read here as already done."""
        self._bb_items.append({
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

    # ── the server's own clock ──
    def tick(self, scan=True):
        """One notification worker tick (#972) at the world's time. `scan` runs the Project scan
        (bid dates, holds ending) now, whatever its own few-minute clock says."""
        return notification_worker.tick(now=self.now, scan=scan)

    # ── a signed-in person ──
    def bell(self, who, tick=True, **params):
        """What the bell on a page sees. The feed reads only the store (#972), so by default the
        worker ticks first, at the world's time, and the person then sees what it recorded."""
        if tick:
            self.tick()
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
        base, _, query = path.partition("?")
        if world.portal_down or base in world.down_paths:
            raise RuntimeError("the portal is down")
        args = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        if base == "/api/admin/staff-events":
            after, limit = int(args.get("after") or 0), int(args.get("limit") or 500)
            rows = [dict(r) for r in world.outbox if r["id"] > after][:limit]
            return {"ok": True, "events": rows,
                    "max_id": max([r["id"] for r in world.outbox] or [0])}
        if base == "/api/admin/staff-alert":
            world.alerts.append(dict(body or {}))
            if world.alert_status:
                raise HTTPException(world.alert_status, "bad_recipients")
            to = list((body or {}).get("to") or [])
            bad = [e for e in to if e in world.alert_invalid]
            good = [e for e in to if e not in world.alert_invalid]
            return {"ok": True, "emailed": [e for e in good if e not in world.alert_fail],
                    "failed": [e for e in good if e in world.alert_fail], "invalid": bad}
        if base == "/api/admin/staff-events/prune":
            world.pruned.append((body or {}).get("through"))
            return {"ok": True, "deleted": 0}
        if path == "/api/admin/proposal-status":
            return {"ok": True, "proposals": list(world.portal_rows)}
        if path == "/api/admin/followup-tasks":
            return {"ok": True, "tasks": list(world.followup_tasks)}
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
    real_read = notifications.collect_items

    def basisboard_read(**kw):
        items, saves = real_read(**kw)
        found, w._bb_items[:] = list(w._bb_items), []
        return found + list(items), saves
    monkeypatch.setattr(notifications, "collect_items", basisboard_read)
    # The board's list keeps its 300 most recently updated; the Project scan reads every Project.
    w.list_reads = {"board": 0, "all": 0}

    def board_list(limit=300, *a, **k):
        w.list_reads["board"] += 1
        return w.summaries()[:limit]

    def all_projects(*a, **k):
        w.list_reads["all"] += 1
        return w.summaries()
    monkeypatch.setattr(drafts, "list_drafts", board_list)
    monkeypatch.setattr(drafts, "list_all_drafts", all_projects)
    monkeypatch.setattr(basisboard_client, "is_configured", lambda: False)
    monkeypatch.delenv("PORTAL_ADMIN_URL", raising=False)
    monkeypatch.delenv("SERVICE_TOKEN", raising=False)
    monkeypatch.delenv("BELL_WORKER_ENABLED", raising=False)
    monkeypatch.delenv("BELL_WORKER_ONLY", raising=False)
    monkeypatch.delenv("BELL_URGENT_EMAIL_ENABLED", raising=False)
    monkeypatch.delenv("BELL_URGENT_EMAIL_NEEDS_ONLY", raising=False)
    monkeypatch.setattr(main.leads_worker, "ensure_started", lambda **k: None)
    monkeypatch.setattr(supabase_client, "verify_token",
                        lambda authorization: TOKENS[(authorization or "").split()[-1]])
    monkeypatch.setattr(nav_access, "get", lambda: {"version": 1, "deny": {}})
    monkeypatch.setitem(bell._HOOKS, "portal", _fake_portal(w))
    monkeypatch.setitem(bell._HOOKS, "portal_rows", lambda: list(w.portal_rows))
    monkeypatch.setitem(bell._HOOKS, "portal_ready", lambda: True)
    monkeypatch.setattr(bell, "_spawn", lambda read: read())
    monkeypatch.setattr(bell, "_TTL_S", 0)
    main._PROFILE_CACHE.clear()
    bell.reset_for_tests()
    notification_worker.reset_for_tests()
    yield w
    bell.reset_for_tests()
    notification_worker.reset_for_tests()
    main._PROFILE_CACHE.clear()


def launch(world):
    """The first time anybody opens the bell after the deploy."""
    world.bell("kyle")
