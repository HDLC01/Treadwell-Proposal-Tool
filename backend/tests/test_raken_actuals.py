"""Plan vs Actual, the Raken side (#782): Actual workdays, Actual crew size, Actual hours, Behind,
Not linked, and the Raken-only section.

Exercised THROUGH THE HTTP API (GET /api/project-analytics and POST /api/project-analytics/refresh)
with a fake Google calendar (test_plan_vs_actual's) and a fake Raken behind an httpx.MockTransport,
answering in the shapes Raken's API docs give: a {"page": {..."nextOffset": "10"}, "collection":
[...]} envelope (nextOffset a STRING, as in the docs' example), projects carrying "number", time
cards carrying "date", "totalHours", "worker": {"uuid"} and "project": {"uuid"}. The claims that
cost something when they are wrong:

  * A Raken project links when its Project Number, trimmed, equals the Job number EXACTLY; two with
    the same number make the job Not linked, naming both; a Not linked job has no other status.
  * Time cards only, approved and unapproved, read page by page in pieces of at most 31 days up to
    YESTERDAY, never filtered by project. A job with a Punch is left out altogether (Hanz,
    2026-12-04).
  * Actual workdays = Budgeted workdays with any hours; Actual crew size = distinct workers on
    each of those days, added up, divided by the days; Behind = Actual workdays < Budgeted
    workdays.
  * GET never calls Raken; "Refresh now" does, keeps its result on the data volume (a restart keeps
    it), and a second refresh while one runs waits for it instead of reading Raken again.
  * Raken not connected, expired, not turned on or unreachable: the calendar side still shows, every
    row says which, and the page has one plain message. Never a 500.

"Today" is Wednesday 2026-11-18 (Central), so "so far" runs through Tuesday 2026-11-17. PUBLIC REPO:
every job, person, project, number and id below is made up.
"""
import datetime as dt
import json
import re
import threading
import time
import urllib.parse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import main
import plan_vs_actual
import project_calendar as pc
import raken
import raken_actuals
import supabase_client
from _log_text import without_timestamps
from test_plan_vs_actual import CAL_ID, TODAY, FakeDrafts, FakeGoogle, mob

URL = "/api/project-analytics"
REFRESH = "/api/project-analytics/refresh"
KEY = Fernet.generate_key().decode()
CLIENT_ID = "made-up-raken-client"
CLIENT_SECRET = "made-up-raken-secret-value"
SEED_REFRESH = "made-up-refresh-seed"


# ── the fake Raken ────────────────────────────────────────────────────────────
class FakeRaken:
    """Raken's token endpoint, GET /projects and GET /timeCards, in the documented shapes."""

    def __init__(self):
        self.lock = threading.Lock()
        self.n = 0
        self.valid_refresh = {SEED_REFRESH}
        self.valid_access = set()
        self.projects = []
        self.cards = []
        self.page_size = 100
        self.project_calls = 0
        self.card_calls = []            # (fromDate, toDate, offset) of every /timeCards call
        self.card_params = []           # the full query of every /timeCards call
        # Changed-only reads (#929): cards deleted in Raken (delete()), which only a
        # deletedFrom/deletedTo query returns; the (kind, offset) of every changed or deleted query;
        # and a kind of query ("changed" or "deleted") to answer 500 instead.
        self.deleted = []
        self.changed_calls = []
        self.fail_kind = None
        self.refuse = None              # a JSON body: answer every data call 403 with it
        self.down = False               # every data call fails to connect
        self.card_delay = 0.0
        self.gate = None                # a threading.Event every /timeCards call waits on
        self.entered = threading.Event()  # set once a /timeCards call has arrived
        self.project_params = []        # the "statuses" asked for on every /projects call
        self.projects_next = None       # a nextOffset to send on every /projects page instead
        self.in_flight = 0
        self.max_in_flight = 0
        # GET /budgets (#1165): each project's cost-code entries. A project not in `budgets` has
        # no Raken budget. `extra_budgets` are sent whatever was asked.
        self.budgets = {}
        self.extra_budgets = []
        self.budget_calls = []          # the projectUuids of every /budgets call
        self.budget_params = []         # the full query of every /budgets call
        self.budget_fail = None         # a status every /budgets call answers instead
        self.budgeted = {}              # Job number -> hours, for a project not in `budgets`
        # GET /projects/{uuid}: every project in `projects` plus these, which the /projects
        # listing leaves out (as Raken's does for some ACTIVE projects, 2026-12-04).
        self.unlisted = []
        self.get_calls = []             # the uuid of every GET /projects/{uuid}
        self.get_fail = {}              # project uuid -> the status its GET answers instead
        self.get_body = {}              # project uuid -> the 200 body its GET answers instead

    def handle(self, request):
        with self.lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            return self._handle(request)
        finally:
            with self.lock:
                self.in_flight -= 1

    def _page(self, items, url):
        offset = int(url.params.get("offset", "0"))
        limit = min(int(url.params.get("limit", "10")), self.page_size)
        chunk = items[offset:offset + limit]
        nxt = offset + limit if offset + limit < len(items) else None
        body = {"page": {"offset": offset, "limit": limit, "totalElements": len(items),
                         "previous": None, "next": None if nxt is None else "made-up-next",
                         "nextOffset": None if nxt is None else str(nxt)},
                "collection": chunk}
        # json.dumps writes a float NaN or Infinity as JSON's NaN / Infinity literals, as a
        # malformed answer could (httpx's own json= refuses them); resp.json() reads them back.
        return httpx.Response(200, content=json.dumps(body).encode(),
                              headers={"content-type": "application/json"})

    def _handle(self, request):
        url = request.url
        if url.host == "app.rakenapp.com" and url.path == "/oauth/token":
            form = dict(urllib.parse.parse_qsl(request.content.decode()))
            sent = form.get("refresh_token")
            with self.lock:
                # A new sign-in (sign_in_again) hands over a code; any code is taken.
                new_sign_in = form.get("grant_type") == "authorization_code" and form.get("code")
                if not new_sign_in and (form.get("grant_type") != "refresh_token"
                                        or sent not in self.valid_refresh):
                    return httpx.Response(400, json={"error": "invalid_grant"})
                self.valid_refresh.discard(sent)
                self.n += 1
                access, refresh = "made-up-access-%d" % self.n, "made-up-refresh-%d" % self.n
                self.valid_access.add(access)
                self.valid_refresh.add(refresh)
            return httpx.Response(200, json={"access_token": access, "refresh_token": refresh,
                                             "token_type": "bearer", "expires_in": 36000})
        if url.host != "developer.rakenapp.com":
            return httpx.Response(404)
        if self.down:
            raise httpx.ConnectError("made-up connection failure")
        auth = request.headers.get("authorization", "")
        if auth[7:] not in self.valid_access:
            return httpx.Response(401, json={"message": "Unauthorized"})
        if self.refuse is not None:
            return httpx.Response(403, json=self.refuse)
        if url.path == "/api/projects":
            self.project_calls += 1
            self.project_params.append(url.params.get_list("statuses"))
            resp = self._page(self.projects, url)
            if self.projects_next is not None:
                body = resp.json()
                body["page"]["nextOffset"] = self.projects_next
                resp = httpx.Response(200, json=body)
            return resp
        if url.path == "/api/timeCards":
            q = dict(url.params)
            self.card_params.append(q)
            hits = time_card_hits(self.cards, self.deleted, q)
            if hits is None:
                return httpx.Response(400, json={"message": "made-up range refusal"})
            kind = card_query_kind(q)
            if kind == self.fail_kind:
                return httpx.Response(500, json={"message": "made-up failure"})
            if kind == "dates":
                self.card_calls.append((q["fromDate"], q["toDate"], int(q.get("offset", "0"))))
            else:
                self.changed_calls.append((kind, int(q.get("offset", "0"))))
            self.entered.set()
            if self.gate is not None:
                self.gate.wait(10)
            if self.card_delay:
                time.sleep(self.card_delay)
            if q.get("projectUuid"):
                hits = [c for c in hits if c["project"]["uuid"] == q["projectUuid"]]
            return self._page(hits, url)
        if url.path == "/api/budgets":
            asked = url.params.get_list("projectUuids")
            self.budget_calls.append(asked)
            self.budget_params.append(url.params.multi_items())
            if self.budget_fail is not None:
                return httpx.Response(self.budget_fail, json={"message": "made-up budgets failure"})
            entries = [e for u in asked for e in (self.budgets.get(u) or self._by_number(u))]
            return self._page(entries + self.extra_budgets, url)
        parts = url.path.split("/")
        if len(parts) == 4 and parts[:3] == ["", "api", "projects"]:
            uuid = parts[3]
            self.get_calls.append(uuid)
            if uuid in self.get_fail:
                return httpx.Response(self.get_fail[uuid], json={"message": "made-up failure"})
            if uuid in self.get_body:
                return httpx.Response(200, json=self.get_body[uuid])
            for p in self.projects + self.unlisted:
                if p["uuid"] == uuid:
                    return httpx.Response(200, json=p)
            return httpx.Response(404, json={"message": "made-up: no such project"})
        return httpx.Response(404, json={"message": "not in the fake"})

    def _by_number(self, uuid):
        number = next((str(p.get("number") or "").strip()
                       for p in self.projects + self.unlisted if p["uuid"] == uuid), "")
        hours = self.budgeted.get(number)
        return [] if hours is None else [{"projectUuid": uuid, "budgetedHours": hours}]

    def windows(self):
        """The distinct (fromDate, toDate) pieces asked for, in order."""
        out = []
        for a, b, _o in self.card_calls:
            if (a, b) not in out:
                out.append((a, b))
        return out

    def edit(self, c, **changes):
        """Change a card in Raken: from now on it reads as updated a minute before the next read."""
        c.update(changes)
        c.pop("updatedAt", None)

    def delete(self, c):
        """Delete a card in Raken: only a deletedFrom/deletedTo query returns it from now on."""
        self.cards.remove(c)
        c["deletedAt"] = None
        self.deleted.append(c)


# ── how Raken answers GET /timeCards (#929), shared with test_raken_mcp's fake ──
_RAKEN_TIME = "%Y-%m-%dT%H:%M:%SZ"
_RAKEN_TIME_SHAPE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def _raken_time(s):
    if not isinstance(s, str) or not _RAKEN_TIME_SHAPE.fullmatch(s):
        return None
    return dt.datetime.strptime(s, _RAKEN_TIME).replace(tzinfo=dt.timezone.utc)


def card_query_kind(q):
    """Which pair a time-card query is read by, in Raken's order: deletedFrom/deletedTo over
    everything, then fromDate/toDate over changedSince/changedUntil."""
    if "deletedFrom" in q or "deletedTo" in q:
        return "deleted"
    if "fromDate" in q or "toDate" in q:
        return "dates"
    return "changed"


def _stamp_changes(cards, deleted):
    """A card a test added or changed (FakeRaken.edit) has no updatedAt yet, and one it deleted no
    deletedAt: each was changed a minute before this read, by raken_actuals' clock."""
    at = (raken_actuals.now_utc() - dt.timedelta(minutes=1)).strftime(_RAKEN_TIME)
    for c in cards:
        if not c.get("updatedAt"):
            c["updatedAt"] = at
    for c in deleted:
        if not c.get("deletedAt"):
            c["deletedAt"] = c["updatedAt"] = at


def time_card_hits(cards, deleted, q):
    """The cards GET /timeCards answers for the query `q`, before paging, or None when Raken
    refuses it: a pair given by half, out of order, more than 31 days apart, or a time not in its
    "yyyy-MM-ddThh:mm:ssZ" form. Dates are inclusive; changedUntil is exclusive, deletedTo
    inclusive. Only deletedFrom/deletedTo returns deleted cards."""
    _stamp_changes(cards, deleted)
    kind = card_query_kind(q)
    if kind == "dates":
        a, b = q.get("fromDate"), q.get("toDate")
        if not a or not b or a > b or \
                (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days > 31:
            return None
        return [c for c in cards if a <= c["date"] <= b]
    names = ("deletedFrom", "deletedTo") if kind == "deleted" else ("changedSince", "changedUntil")
    a, b = _raken_time(q.get(names[0])), _raken_time(q.get(names[1]))
    if a is None or b is None or a > b or b - a > dt.timedelta(days=31):
        return None
    if kind == "deleted":
        return [c for c in deleted if a <= _raken_time(c["deletedAt"]) <= b]
    return [c for c in cards if a <= _raken_time(c["updatedAt"]) < b]


def project(uuid, number, name):
    return {"uuid": uuid, "name": name, "number": number, "status": "ACTIVE"}


_CARD_N = [0]


def give_budget(fake, project_uuid, *hours):
    """Budget a made-up Raken project: one cost code for each figure in `hours`."""
    fake.budgets[project_uuid] = [
        {"projectUuid": project_uuid, "costCode": {"uuid": "made-up-code-%s-%d" % (project_uuid, i)},
         "budgetedHours": h, "budgetedMaterials": []} for i, h in enumerate(hours)]


def budgeted(*pairs):
    """{Job number: hours} for FakeRaken.budgeted, a number given twice added up."""
    out = {}
    for number, hours in pairs:
        out[number] = out.get(number, 0) + hours
    return out


def card(project_uuid, day, worker, hours, approved=True, **extra):
    _CARD_N[0] += 1
    c = {"uuid": "made-up-card-%d" % _CARD_N[0], "workLogUuid": None, "date": day,
         "totalHours": hours, "approved": approved, "worker": {"uuid": worker},
         "project": {"uuid": project_uuid}, "deletedAt": None,
         "timeEntries": [{"hours": hours, "payType": None}]}
    c.update(extra)
    return c


# ── fixtures ──────────────────────────────────────────────────────────────────
@pytest.fixture
def google(monkeypatch):
    src = FakeGoogle()
    db = FakeDrafts()
    monkeypatch.setattr(supabase_client, "get_client", lambda: db)
    monkeypatch.setenv("PROJECT_CALENDAR_ID", CAL_ID)
    monkeypatch.setenv("PROJECT_CALENDAR_TTL_S", "0")
    monkeypatch.setattr(pc, "_make_source", lambda: src)
    monkeypatch.setattr(pc, "today_central", lambda: TODAY)
    return src


@pytest.fixture
def fake(monkeypatch, tmp_path):
    """A Raken the tool is signed in to, and an empty data folder."""
    f = FakeRaken()
    monkeypatch.setenv("RAKEN_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("RAKEN_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setenv("RAKEN_REDIRECT_URI", "https://tool.example.test/api/raken/callback")
    monkeypatch.setenv("RAKEN_TOKEN_KEY", KEY)
    monkeypatch.setattr(raken, "TOKEN_FILE", tmp_path / "raken_signin.json")
    monkeypatch.setattr(raken_actuals, "STORE_FILE", tmp_path / "raken_actuals.json")
    monkeypatch.setattr(raken, "TRANSPORT", httpx.MockTransport(f.handle))
    monkeypatch.setattr(raken, "sleep", lambda s: None)
    monkeypatch.setattr(raken_actuals, "now_utc",
                        lambda: dt.datetime(2026, 11, 18, 15, 5, tzinfo=dt.timezone.utc))
    raken.reset_for_tests()
    raken_actuals.reset_for_tests()
    raken._write_file(SEED_REFRESH)
    yield f
    raken.reset_for_tests()
    raken_actuals.reset_for_tests()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    pc.cache_clear()
    monkeypatch.setattr(main.profiles, "get_by_email",
                        lambda e: {"id": "u1", "email": e, "role": "user", "status": "active"})
    main._profile_cache_clear()
    yield
    pc.cache_clear()


@pytest.fixture
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def get(client):
    r = client.get(URL)
    assert r.status_code == 200, r.text
    return r.json()


def refresh(client):
    r = client.post(REFRESH)
    assert r.status_code == 200, r.text
    return r.json()


def by_key(body):
    return {p["key"]: p for p in body["projects"]}


# A five-day job running this week: Mon Nov 16 to Fri Nov 20, three people. Booked so far: Mon, Tue.
JOB = mob("j", "26.501, Example Clinic (3) (Pat)", "2026-11-16", "2026-11-20", "11")


# ── linking ───────────────────────────────────────────────────────────────────
def test_a_job_links_to_the_raken_project_whose_number_trimmed_equals_its_job_number(
        client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", " 26.501 ", "Example Clinic"),
                     project("r-2", "26.5011", "Example Clinic Annex"),
                     project("r-3", "X26.501", "Example Other")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-16", "w-2", 8),
                  card("r-1", "2026-11-17", "w-1", 8), card("r-1", "2026-11-17", "w-2", 8),
                  card("r-1", "2026-11-17", "w-3", 6.5, approved=False),
                  card("r-2", "2026-11-17", "w-9", 8)]
    body = refresh(client)
    p = by_key(body)["job:26.501"]
    r = p["raken"]
    assert r["state"] == "linked"
    assert [x["uuid"] for x in r["projects"]] == ["r-1"]
    assert r["days_booked"] == 2 and r["days_clocked"] == 2
    assert r["avg_on_site"] == 2.5, "2 people Monday, 3 Tuesday"
    assert r["actual_hours"] == 38.5, "approved and unapproved cards both count"
    assert p["statuses"] == ["on_plan"], "linked, not Behind, no Raken budget (#783)"
    # The calendar side is untouched.
    assert p["workdays_so_far"] == 2 and p["planned_hours"] == 2 * 3 * 8


def test_get_never_calls_raken_and_serves_the_last_refresh(client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    before = get(client)
    assert fake.project_calls == 0 and fake.card_calls == []
    assert before["raken"]["state"] == "not_refreshed"
    assert before["raken"]["as_of"] is None
    assert by_key(before)["job:26.501"]["raken"]["state"] == "not_refreshed"
    refresh(client)
    calls = (fake.project_calls, len(fake.card_calls))
    after = get(client)
    assert (fake.project_calls, len(fake.card_calls)) == calls, "GET read Raken"
    assert after["raken"]["state"] == "connected"
    assert after["raken"]["as_of"] == "2026-11-18T09:05:00-06:00", "the as-of time is Central"
    assert after["raken"]["through"] == "2026-11-17"
    assert by_key(after)["job:26.501"]["raken"]["actual_hours"] == 8


def test_a_job_with_no_raken_project_or_no_job_number_is_not_linked_and_nothing_else(
        client, google, fake):
    google.events = [mob("a", "26.502, Example Depot (2)", "2026-11-16", "2026-11-20"),
                     mob("b", "Example Diner (4)", "2026-11-16", "2026-11-20")]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    body = refresh(client)
    rows = by_key(body)
    a, b = rows["job:26.502"], rows["name:examplediner"]
    assert a["raken"]["state"] == "not_linked" and a["raken"]["reason"] == "no_raken_project"
    assert b["raken"]["state"] == "not_linked" and b["raken"]["reason"] == "no_job_number"
    # Nobody clocked in on two booked days, yet a Not linked job is never also Behind.
    assert a["statuses"] == ["not_linked"] and b["statuses"] == ["not_linked"]
    assert "days_clocked" not in a["raken"]


def test_two_raken_projects_with_the_job_number_make_it_not_linked_naming_both(
        client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.501 ", "Example Clinic Copy")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["state"] == "not_linked" and p["raken"]["reason"] == "duplicate"
    assert sorted(d["name"] for d in p["raken"]["duplicates"]) == [
        "Example Clinic", "Example Clinic Copy"]
    assert p["statuses"] == ["not_linked"]


# ── Punches ───────────────────────────────────────────────────────────────────
def test_a_job_whose_punch_carries_another_job_number_is_left_out_and_neither_project_is_raken_only(
        client, google, fake):
    """The job ran Mon Nov 2 to Fri Nov 6; its Punch (Thu Nov 12) carries another Job number but
    joins it by name. A job with a Punch is left out of Plan vs Actual (Hanz, 2026-12-04), and both
    Raken projects carry Job numbers on the calendar, so neither is listed as Raken-only."""
    google.events = [mob("m", "26.125, Acme Clinic Psych (2) (Pat)", "2026-11-02", "2026-11-06"),
                     mob("p", "26.912, Acme Clinic Psych Punch (1) (Lee)", "2026-11-12",
                         "2026-11-12")]
    fake.projects = [project("r-1", "26.125", "Acme Clinic Psych"),
                     project("r-2", "26.912", "Acme Clinic Psych Punch")]
    fake.cards = [card("r-1", day, w, 8) for day in ("2026-11-02", "2026-11-03", "2026-11-04",
                                                       "2026-11-05", "2026-11-06")
                  for w in ("w-1", "w-2")] + [card("r-2", "2026-11-12", "w-3", 4)]
    body = refresh(client)
    assert body["projects"] == [] and body["punch_left_out"] == 1
    assert body["punch_alone_left_out"] == 0, "the Punch joined its job by name"
    assert body["raken_only"] == []


# ── the figures ───────────────────────────────────────────────────────────────
def test_average_on_site_counts_each_days_distinct_workers(client, google, fake):
    """Mon: w-1, w-2. Tue: w-2, w-3 (w-3 with two cards). Wed Nov 11: w-3, w-4, w-5. (2+2+3)/3."""
    google.events = [mob("j", "26.510, Example Hall (3)", "2026-11-09", "2026-11-11")]
    fake.projects = [project("r-1", "26.510", "Example Hall")]
    fake.cards = [card("r-1", "2026-11-09", "w-1", 8), card("r-1", "2026-11-09", "w-2", 8),
                  card("r-1", "2026-11-10", "w-2", 8), card("r-1", "2026-11-10", "w-3", 4),
                  card("r-1", "2026-11-10", "w-3", 4), card("r-1", "2026-11-11", "w-3", 8),
                  card("r-1", "2026-11-11", "w-4", 8), card("r-1", "2026-11-11", "w-5", 8)]
    r = by_key(refresh(client))["job:26.510"]["raken"]
    assert r["days_clocked"] == 3
    assert r["avg_on_site"] == 2.3
    assert r["actual_hours"] == 56


def test_a_missed_booked_day_makes_the_job_behind(client, google, fake):
    """Booked Mon and Tue; crews clocked in Monday and on Saturday (not a Workday) only."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-14", "w-1", 5)]
    p = by_key(refresh(client))["job:26.501"]
    r = p["raken"]
    assert r["days_booked"] == 2 and r["days_clocked"] == 1
    assert r["actual_hours"] == 13, "Saturday's hours are still Actual hours"
    assert r["avg_on_site"] == 1
    assert p["statuses"] == ["behind"]


def test_todays_cards_are_never_counted(client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8),
                  card("r-1", "2026-11-18", "w-1", 8)]
    refresh(client)
    assert max(b for _a, b, _o in fake.card_calls) == "2026-11-17", "read up to yesterday"


def test_a_deleted_card_is_not_counted(client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8),
                  card("r-1", "2026-11-17", "w-2", 8, deletedAt="2026-11-17T20:00:00Z")]
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["actual_hours"] == 16 and r["avg_on_site"] == 1


# ── reading: pieces, paging, no project filter ────────────────────────────────
def test_a_long_job_is_read_in_pieces_of_at_most_31_days_with_no_project_filter(
        client, google, fake):
    """The job started Tue Sep 1: time cards are read from Sep 1 to yesterday, in back-to-back
    pieces no longer than Raken allows, never filtered by project."""
    google.events = [mob("j", "26.520, Example Warehouse (2)", "2026-09-01", "2026-11-20")]
    fake.projects = [project("r-1", "26.520", "Example Warehouse")]
    fake.cards = [card("r-1", "2026-09-01", "w-1", 8), card("r-1", "2026-10-01", "w-1", 8),
                  card("r-1", "2026-10-02", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8)]
    r = by_key(refresh(client))["job:26.520"]["raken"]
    wins = fake.windows()
    assert len(wins) >= 3
    assert wins[0][0] <= "2026-09-01" and wins[-1][1] == "2026-11-17"
    for (a1, b1), (a2, _b2) in zip(wins, wins[1:]):
        assert dt.date.fromisoformat(a2) == dt.date.fromisoformat(b1) + dt.timedelta(days=1)
    for a, b in wins:
        assert (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days <= 30
    assert all("projectUuid" not in q and "projectUuids" not in q for q in fake.card_params)
    assert r["actual_hours"] == 32 and r["days_clocked"] == 4


def test_the_read_goes_back_at_most_365_days(client, google, fake):
    google.events = [mob("j", "26.521, Example Campus (2)", "2025-06-01", "2026-11-20")]
    fake.projects = [project("r-1", "26.521", "Example Campus")]
    refresh(client)
    assert fake.windows()[0][0] == "2025-11-18"


def test_every_page_is_read(client, google, fake):
    """Pages of three, with nextOffset a string as in Raken's docs."""
    google.events = [JOB]
    fake.page_size = 3
    fake.projects = [project("r-%d" % i, "26.%03d" % (600 + i), "Example %d" % i)
                     for i in range(7)] + [project("r-1x", "26.501", "Example Clinic")]
    fake.cards = [card("r-1x", day, "w-%d" % i, 1) for day in ("2026-11-16", "2026-11-17")
                  for i in range(5)]
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["state"] == "linked"
    assert r["actual_hours"] == 10 and r["avg_on_site"] == 5
    assert len(fake.card_calls) >= 4


def test_raken_is_called_one_at_a_time(client, google, fake):
    google.events = [mob("j", "26.520, Example Warehouse (2)", "2026-09-01", "2026-11-20")]
    fake.projects = [project("r-1", "26.520", "Example Warehouse")]
    refresh(client)
    assert fake.max_in_flight == 1


# ── Raken-only ────────────────────────────────────────────────────────────────
def test_raken_projects_with_recent_hours_and_no_calendar_job_get_their_own_section(
        client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.700", "Example Unscheduled"),
                     project("r-3", "26.701", "Example Quiet"),
                     project("r-4", "", "Example No Number")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8),
                  card("r-2", "2026-11-05", "w-2", 8), card("r-2", "2026-11-10", "w-2", 6),
                  card("r-3", "2026-10-20", "w-3", 8),          # 29 days ago: not recent
                  card("r-4", "2026-11-17", "w-4", 3)]
    body = refresh(client)
    only = {x["uuid"]: x for x in body["raken_only"]}
    assert sorted(only) == ["r-2", "r-4"]
    assert only["r-2"]["name"] == "Example Unscheduled" and only["r-2"]["number"] == "26.700"
    assert only["r-2"]["actual_hours"] == 14
    assert only["r-4"]["number"] is None and only["r-4"]["actual_hours"] == 3
    assert body["raken"]["read_from"] <= "2026-11-04"


def test_a_raken_project_for_a_calendar_job_outside_the_list_is_not_raken_only(
        client, google, fake):
    """Raken-only means no job ON THE CALENDAR has the number, not merely none in the list: a job
    that ended weeks ago with a straggling time card is still a calendar job."""
    google.events = [JOB, mob("o", "26.530, Example Old Job (2)", "2026-09-28", "2026-10-02")]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-5", "26.530", "Example Old Job"),
                     project("r-6", "26.701", "Example Unscheduled")]
    fake.cards = [card("r-5", "2026-11-16", "w-5", 3), card("r-6", "2026-11-16", "w-6", 2)]
    body = refresh(client)
    assert [p["key"] for p in body["projects"]] == ["job:26.501"]
    assert [x["uuid"] for x in body["raken_only"]] == ["r-6"]


# ── when Raken cannot be read ─────────────────────────────────────────────────
def _calendar_side_still_shows(body):
    assert [p["key"] for p in body["projects"]] == ["job:26.501"]
    assert body["projects"][0]["planned_hours"] == 48


def test_not_connected_says_so_and_never_calls_raken(client, google, fake):
    raken.TOKEN_FILE.unlink()
    google.events = [JOB]
    for body in (refresh(client), get(client)):
        _calendar_side_still_shows(body)
        assert body["raken"]["state"] == "not_connected"
        assert body["raken"]["message"] == "Raken is not connected."
        assert body["projects"][0]["raken"]["state"] == "not_connected"
        assert body["projects"][0]["statuses"] == []
    assert fake.project_calls == 0 and fake.card_calls == []


def test_not_set_up_on_the_server_says_so(client, google, fake, monkeypatch):
    monkeypatch.delenv("RAKEN_TOKEN_KEY")
    google.events = [JOB]
    body = refresh(client)
    assert body["raken"]["state"] == "not_connected"
    assert body["raken"]["message"] == "Raken is not set up on this server yet."
    assert fake.project_calls == 0


def test_an_expired_sign_in_says_an_admin_must_connect_again(client, google, fake):
    fake.valid_refresh.clear()
    google.events = [JOB]
    body = refresh(client)
    _calendar_side_still_shows(body)
    assert body["raken"]["state"] == "expired"
    assert body["raken"]["message"] == raken.EXPIRED_MESSAGE
    assert body["projects"][0]["raken"]["state"] == "expired"


def test_an_account_without_the_public_api_says_raken_has_to_turn_it_on(
        client, google, fake, caplog):
    caplog.set_level("DEBUG")
    fake.refuse = {"message": "made-up refusal text 7731", "code": "API_KEY_NOT_FOUND"}
    google.events = [JOB]
    body = refresh(client)
    _calendar_side_still_shows(body)
    assert body["raken"]["state"] == "not_provisioned"
    assert body["raken"]["message"] == raken.NOT_PROVISIONED_MESSAGE
    assert body["projects"][0]["raken"]["state"] == "not_provisioned"
    assert "made-up refusal text 7731" not in caplog.text
    assert get(client)["raken"]["state"] == "not_provisioned"


def test_raken_unreachable_with_nothing_saved_says_so(client, google, fake):
    fake.down = True
    google.events = [JOB]
    body = refresh(client)
    _calendar_side_still_shows(body)
    assert body["raken"]["state"] == "unreachable"
    assert body["raken"]["message"] == "Raken could not be reached."
    assert body["projects"][0]["raken"]["state"] == "unreachable"


def test_raken_unreachable_after_a_good_refresh_keeps_the_last_numbers_as_stale(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8)]
    refresh(client)
    fake.down = True
    monkeypatch.setattr(raken_actuals, "now_utc",
                        lambda: dt.datetime(2026, 11, 18, 18, 0, tzinfo=dt.timezone.utc))
    body = refresh(client)
    assert body["raken"]["state"] == "connected" and body["raken"]["stale"] is True
    assert body["raken"]["message"] == "Raken could not be reached."
    assert body["raken"]["as_of"] == "2026-11-18T09:05:00-06:00", "the last good read's time"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 16


def test_a_good_refresh_clears_the_stale_message(client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.down = True
    refresh(client)
    fake.down = False
    later(monkeypatch, raken_actuals.REFRESH_COOLDOWN_S // 60 + 1)   # past the failure's cooldown
    body = refresh(client)
    assert body["raken"]["state"] == "connected" and body["raken"]["stale"] is False
    assert body["raken"]["message"] is None


def test_a_calendar_failure_still_reads_raken_for_the_raken_only_section(client, google, fake):
    google.fail = True
    fake.projects = [project("r-2", "26.700", "Example Unscheduled")]
    fake.cards = [card("r-2", "2026-11-16", "w-2", 8)]
    body = refresh(client)
    assert body["projects"] == [] and body["error"] == "Google Calendar could not be reached."
    assert [x["uuid"] for x in body["raken_only"]] == ["r-2"]


# ── the kept result ───────────────────────────────────────────────────────────
def test_the_last_refresh_survives_a_restart(client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    refresh(client)
    assert raken_actuals.STORE_FILE.exists()
    raken.reset_for_tests()
    raken_actuals.reset_for_tests()              # a restart: nothing in memory, only the file
    calls = (fake.project_calls, len(fake.card_calls))
    body = get(client)
    assert (fake.project_calls, len(fake.card_calls)) == calls
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8
    assert body["raken"]["as_of"] == "2026-11-18T09:05:00-06:00"


def test_a_result_from_an_earlier_day_never_counts_days_it_did_not_read_as_missed(
        client, google, fake, monkeypatch):
    """Read on Wednesday (through Tuesday), shown on Thursday: Wednesday was booked but not read,
    so it is not a missed day."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8)]
    refresh(client)
    monkeypatch.setattr(pc, "today_central", lambda: TODAY + dt.timedelta(days=1))
    pc.cache_clear()
    p = by_key(get(client))["job:26.501"]
    assert p["workdays_so_far"] == 3, "the calendar side counts through Wednesday"
    assert p["raken"]["days_booked"] == 2 and p["raken"]["days_clocked"] == 2
    assert p["statuses"] == ["on_plan"]


def test_a_store_that_cannot_be_written_still_answers_and_never_500s(
        client, google, fake, monkeypatch):
    def full(*_a, **_k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(raken_actuals, "write_json", full)
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    r = client.post(REFRESH)
    assert r.status_code == 200, r.text
    assert by_key(r.json())["job:26.501"]["raken"]["actual_hours"] == 8
    assert "No space left" not in r.text


def later(monkeypatch, minutes):
    """Move the clock `minutes` past the first refresh (Wednesday 09:05 Central)."""
    at = dt.datetime(2026, 11, 18, 15, 5, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)
    monkeypatch.setattr(raken_actuals, "now_utc", lambda: at)


def test_a_refresh_while_one_is_running_answers_at_once_and_raken_is_read_once(
        client, google, fake):
    """A second press never holds a server thread for the whole Raken read: it answers straight
    away, saying a refresh is running, and the page polls until it is done."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    fake.gate = threading.Event()
    out = []
    first = threading.Thread(target=lambda: out.append(client.post(REFRESH)))
    first.start()
    try:
        assert fake.entered.wait(5), "the first refresh never reached Raken"
        started = time.monotonic()
        second = refresh(client)
        during = get(client)
        assert time.monotonic() - started < 5, "the second press waited for the first"
    finally:
        fake.gate.set()
        first.join(15)
    assert second["raken"]["refreshing"] is True and during["raken"]["refreshing"] is True
    assert [r.status_code for r in out] == [200]
    done = out[0].json()
    assert done["raken"]["refreshing"] is False
    assert by_key(done)["job:26.501"]["raken"]["actual_hours"] == 8
    after = get(client)
    assert after["raken"]["refreshing"] is False
    assert by_key(after)["job:26.501"]["raken"]["actual_hours"] == 8
    assert fake.project_calls == 1, "Raken was read once"
    assert fake.max_in_flight == 1


def test_a_second_refresh_soon_after_a_good_one_reads_raken_not_again(
        client, google, fake, monkeypatch):
    """Raken's daily allowance is the whole company's: presses inside the cooldown answer from the
    last read."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    refresh(client)
    calls = (fake.project_calls, len(fake.card_calls))
    fake.cards.append(card("r-1", "2026-11-17", "w-1", 8))
    cooldown = raken_actuals.REFRESH_COOLDOWN_S // 60
    later(monkeypatch, cooldown - 1)
    for _ in range(3):
        assert by_key(refresh(client))["job:26.501"]["raken"]["actual_hours"] == 8
    assert (fake.project_calls, len(fake.card_calls)) == calls, "Raken read inside the cooldown"
    later(monkeypatch, cooldown + 1)
    assert by_key(refresh(client))["job:26.501"]["raken"]["actual_hours"] == 16
    assert fake.project_calls == calls[0] + 1


def test_a_refresh_soon_after_a_failed_one_is_held_for_the_cooldown_too(
        client, google, fake, monkeypatch):
    """A failed read spends Raken's shared allowance as a good one does (#928): presses inside the
    cooldown after it answer from what is kept, and Raken is read again after it."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    refresh(client)
    later(monkeypatch, 60)
    fake.down = True
    assert refresh(client)["raken"]["stale"] is True
    fake.down = False
    calls = (fake.project_calls, len(fake.card_calls))
    cooldown = raken_actuals.REFRESH_COOLDOWN_S // 60
    later(monkeypatch, 60 + cooldown - 1)
    body = refresh(client)
    assert (fake.project_calls, len(fake.card_calls)) == calls, "Raken read inside the cooldown"
    assert body["raken"]["stale"] is True
    assert body["raken"]["message"] == "Raken could not be reached."
    later(monkeypatch, 60 + cooldown + 1)
    body = refresh(client)
    assert fake.project_calls == calls[0] + 1
    assert body["raken"]["stale"] is False and body["raken"]["message"] is None


def test_a_press_right_after_a_new_sign_in_reads_raken_though_the_last_one_expired(
        client, google, fake, monkeypatch):
    """An expired sign-in holds nothing once an admin connects again: while it was expired no
    press could read Raken anyway, and the press after Connect Raken is the one that matters."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    fake.valid_refresh.clear()
    assert refresh(client)["raken"]["state"] == "expired"
    assert fake.project_calls == 0
    fake.valid_refresh.add(SEED_REFRESH)                # an admin connects again at once
    raken._write_file(SEED_REFRESH)
    later(monkeypatch, 2)
    body = refresh(client)
    assert fake.project_calls == 1, "the press after the new sign-in was held"
    assert body["raken"]["state"] == "connected"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8


def test_a_used_up_call_budget_stops_the_refresh_and_the_page_says_so(
        client, google, fake, monkeypatch):
    monkeypatch.setattr(raken, "utc_today", lambda: "2026-11-18")
    monkeypatch.setenv("RAKEN_DAILY_CALL_BUDGET", "1")
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    body = refresh(client)
    assert fake.project_calls == 1 and fake.card_calls == [], "nothing sent past the budget"
    assert body["raken"]["state"] == "unreachable"
    assert body["raken"]["message"] == ("Raken calls for today are used up. "
                                        "Project Analytics reads Raken again tomorrow.")
    assert by_key(body)["job:26.501"]["raken"]["state"] == "unreachable"


def test_a_refresh_while_the_calendar_cannot_be_read_never_shrinks_the_last_read(
        client, google, fake, monkeypatch):
    """With no calendar rows to say how far back to read, the refresh reads at least as far back
    as the last good read did, so no job's Actual hours drop when the calendar comes back."""
    google.events = [mob("j", "26.520, Example Warehouse (2)", "2026-09-01", "2026-11-20")]
    fake.projects = [project("r-1", "26.520", "Example Warehouse")]
    fake.cards = [card("r-1", "2026-09-01", "w-1", 8), card("r-1", "2026-10-01", "w-1", 8),
                  card("r-1", "2026-11-17", "w-1", 8)]
    before = by_key(refresh(client))["job:26.520"]["raken"]
    assert before["actual_hours"] == 24
    pc.cache_clear()
    google.fail = True
    later(monkeypatch, 60)
    failing = refresh(client)
    assert failing["projects"] == [] and failing["error"]
    assert failing["raken"]["read_from"] == "2026-09-01"
    google.fail = False
    pc.cache_clear()
    after = by_key(get(client))["job:26.520"]["raken"]
    assert after["actual_hours"] == 24 and after["days_booked"] == before["days_booked"]


def test_a_fault_before_the_raken_read_still_answers_and_frees_the_next_refresh(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    real = raken_actuals.span

    def broken(*_a, **_k):
        raise RuntimeError("made-up fault")
    monkeypatch.setattr(raken_actuals, "span", broken)
    r = client.post(REFRESH)
    assert r.status_code == 200, r.text
    _calendar_side_still_shows(r.json())
    assert r.json()["raken"]["state"] == "not_refreshed"
    monkeypatch.setattr(raken_actuals, "span", real)
    assert by_key(refresh(client))["job:26.501"]["raken"]["actual_hours"] == 8


def test_when_the_raken_side_cannot_be_set_the_block_keeps_its_shape_and_says_so(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    good = refresh(client)

    def broken(*_a, **_k):
        raise RuntimeError("made-up fault")
    monkeypatch.setattr(raken_actuals, "_row", broken)
    body = get(client)
    _calendar_side_still_shows(body)
    assert set(body["raken"]) == set(good["raken"]), "the same block, whatever went wrong"
    assert body["raken"]["state"] == "unreachable"
    assert body["raken"]["message"] == raken_actuals.NOT_SHOWN_MESSAGE
    assert body["raken"]["message"] != plan_vs_actual.ERR_BUILD, "not a calendar error"
    assert body["projects"][0]["raken"] == {"state": "unreachable"}
    assert body["projects"][0]["statuses"] == [] and body["raken_only"] == []


def test_a_load_that_races_a_save_never_puts_the_older_copy_back(fake, monkeypatch):
    raken_actuals._save({"result": {"as_of": "older"}, "failure": None})
    raken_actuals.reset_for_tests()
    real = raken_actuals.STORE_FILE
    monkeypatch.setattr(raken_actuals, "write_json", lambda *_a, **_k: None)

    class Racing:
        def read_text(self, encoding=None):
            text = real.read_text(encoding=encoding)
            raken_actuals._save({"result": {"as_of": "newer"}, "failure": None})
            return text
    monkeypatch.setattr(raken_actuals, "STORE_FILE", Racing())
    raken_actuals.load()
    assert raken_actuals.load()["result"]["as_of"] == "newer"


# ── access and secrecy ────────────────────────────────────────────────────────
def test_every_signed_in_role_sees_the_numbers_and_can_refresh(client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    for role in ("user", "estimator", "admin"):
        monkeypatch.setattr(main.profiles, "get_by_email",
                            lambda e, role=role: {"id": "u", "email": e, "role": role,
                                                  "status": "active"})
        main._profile_cache_clear()
        assert by_key(refresh(client))["job:26.501"]["raken"]["actual_hours"] == 8
        assert by_key(get(client))["job:26.501"]["raken"]["actual_hours"] == 8


def test_signed_out_the_refresh_is_refused(client, google, fake, monkeypatch, real_verify_token):
    monkeypatch.setattr(supabase_client, "verify_token", real_verify_token)
    r = client.post(REFRESH, headers={"authorization": ""})
    assert r.status_code == 401
    assert fake.project_calls == 0


def test_nothing_read_from_raken_reaches_the_log(client, google, fake, caplog):
    caplog.set_level("DEBUG")
    google.events = [JOB]
    fake.projects = [project("r-made-up-uuid-1", "26.501", "Example Clinic Secretname"),
                     project("r-made-up-uuid-2", "26.501", "Example Clinic Othername"),
                     project("r-made-up-uuid-3", "26.777", "Example Hidden Name")]
    fake.cards = [card("r-made-up-uuid-3", "2026-11-16", "w-made-up-worker", 8)]
    refresh(client)
    text = without_timestamps(caplog.text)   # a clock reading like ":26.777..." is no leak
    for leak in ("Secretname", "Othername", "Hidden Name", "26.777", "r-made-up-uuid",
                 "w-made-up-worker", "made-up-access", "made-up-refresh"):
        assert leak not in text, leak


def test_a_refresh_that_would_need_too_many_calls_stops_plainly(client, google, fake, monkeypatch):
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 2)
    google.events = [mob("j", "26.520, Example Warehouse (2)", "2026-09-01", "2026-11-20")]
    fake.projects = [project("r-1", "26.520", "Example Warehouse")]
    body = refresh(client)
    assert body["raken"]["state"] == "unreachable"
    assert body["raken"]["message"] == raken_actuals.TOO_MANY_MESSAGE
    assert fake.project_calls + len(fake.card_calls) <= 2


def test_the_call_cap_counts_the_project_calls_and_is_never_passed(
        client, google, fake, monkeypatch):
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 3)
    google.events = [JOB]
    fake.page_size = 1
    fake.projects = [project("r-%d" % i, "26.%03d" % (600 + i), "Example %d" % i) for i in range(6)]
    body = refresh(client)
    assert body["raken"]["state"] == "unreachable"
    assert body["raken"]["message"] == raken_actuals.TOO_MANY_MESSAGE
    assert fake.project_calls + len(fake.card_calls) == 3


def test_a_listing_longer_than_the_page_cap_fails_instead_of_keeping_part_of_it(
        client, google, fake, monkeypatch):
    """A time-card read cut short would undercount Actual hours and show jobs Behind that are not."""
    monkeypatch.setattr(raken, "_PAGE_CAP", 2)
    google.events = [JOB]
    fake.page_size = 1
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-16", "w-2", 8),
                  card("r-1", "2026-11-17", "w-1", 8)]
    body = refresh(client)
    assert body["raken"]["state"] == "unreachable"
    assert body["raken"]["message"] == raken_actuals.TOO_MANY_MESSAGE
    assert "actual_hours" not in by_key(body)["job:26.501"]["raken"]


def test_a_next_offset_raken_could_not_mean_ends_the_paging(client, google, fake):
    """A non-ASCII digit passes str.isdigit() but not int(): it ends the paging, as any other
    unreadable nextOffset does, and never fails the read."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    fake.projects_next = "\u00b2"
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["state"] == "linked" and r["actual_hours"] == 8
    assert fake.project_calls == 1


def test_inactive_raken_projects_are_asked_for_too(client, google, fake):
    """A job finished last week may have its Raken project set Inactive already; it must still
    link."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    refresh(client)
    assert fake.project_params
    assert all(sorted(s) == ["ACTIVE", "INACTIVE"] for s in fake.project_params)


# ── projects the /projects listing leaves out (2026-12-04) ────────────────────
# Raken's /projects listing leaves out some ACTIVE projects that GET /projects/{uuid} answers and
# whose time cards are read. Each such uuid is asked for by itself, one call at a time, inside the
# read's call budget; what it names is kept with the read, so the next read does not ask again.
U1 = "0a0a0a0a-1111-4111-8111-000000000001"
U2 = "0a0a0a0a-1111-4111-8111-000000000002"
U3 = "0a0a0a0a-1111-4111-8111-000000000003"
U4 = "0a0a0a0a-1111-4111-8111-000000000004"


def test_a_time_card_on_a_project_the_listing_leaves_out_links_by_its_number(
        client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    fake.unlisted = [project(U1, "26.501", "Example Clinic")]
    fake.cards = [card(U1, "2026-11-16", "w-1", 8), card(U1, "2026-11-17", "w-2", 6)]
    body = refresh(client)
    r = by_key(body)["job:26.501"]["raken"]
    assert r["state"] == "linked", "named by GET /projects/{uuid}, it links like any other"
    assert [x["uuid"] for x in r["projects"]] == [U1]
    assert r["actual_hours"] == 14 and r["days_clocked"] == 2
    assert body["raken_only"] == [], "no longer listed as In Raken, not on the calendar"
    assert fake.get_calls == [U1]
    assert fake.max_in_flight == 1


def test_a_named_project_with_no_calendar_job_shows_its_name_and_number(client, google, fake):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.unlisted = [project(U2, "G26.777", "Example Gym")]
    fake.cards = [card(U2, "2026-11-16", "w-1", 5)]
    only = refresh(client)["raken_only"]
    assert [(x["uuid"], x["name"], x["number"], x["actual_hours"]) for x in only] == [
        (U2, "Example Gym", "G26.777", 5)]


def test_a_project_raken_cannot_answer_for_stays_unnamed_and_the_rest_are_still_asked(
        client, google, fake, caplog):
    caplog.set_level("DEBUG")
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.unlisted = [project(U3, "26.703", "Example Hidden Shop"),
                     project(U4, "26.704", "Example Kiosk")]
    fake.get_fail = {U3: 500}
    fake.cards = [card(U1, "2026-11-16", "w-1", 2),       # not found at all: 404
                  card(U3, "2026-11-16", "w-1", 3),       # an error
                  card(U4, "2026-11-16", "w-1", 4),
                  card("made-up/../timeCards", "2026-11-16", "w-1", 1)]   # never put in a path
    body = refresh(client)
    assert body["raken"]["state"] == "connected" and body["raken"]["stale"] is False
    assert body["raken"]["message"] is None, "a project that cannot be named never fails the read"
    only = {x["uuid"]: x for x in body["raken_only"]}
    assert (only[U1]["name"], only[U1]["number"]) == (None, None)
    assert (only[U3]["name"], only[U3]["number"]) == (None, None)
    assert (only[U4]["name"], only[U4]["number"]) == ("Example Kiosk", "26.704")
    assert fake.get_calls == [U1, U3, U4], "one each, in order, the odd id never asked"
    # The tool's own lines (httpx logs each request address itself, as for every httpx call).
    ours = " | ".join(r.getMessage() for r in caplog.records if r.name.startswith("treadwell"))
    assert "3 projects the listing left out: 3 asked for, 2 unnamed" in ours
    assert U3 not in ours and "Hidden Shop" not in ours and "26.703" not in ours


def test_a_rate_limited_lookup_stops_the_lookups_and_keeps_the_read(client, google, fake):
    """Raken's rule: stop on a 429. The time cards already read are kept; the rest stay unnamed."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.unlisted = [project(U1, "26.701", "Example One"), project(U2, "26.702", "Example Two")]
    fake.get_fail = {U1: 429}
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8),
                  card(U1, "2026-11-16", "w-1", 1), card(U2, "2026-11-16", "w-1", 2)]
    body = refresh(client)
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8
    assert body["raken"]["stale"] is False
    assert fake.get_calls == [U1] * (1 + len(raken.BACKOFF_S)), "raken.get's own retries, then stop"
    assert {x["uuid"]: x["name"] for x in body["raken_only"]} == {U1: None, U2: None}


def test_lookups_count_against_the_call_cap_and_never_pass_it(client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.unlisted = [project(U1, "26.701", "Example One"), project(U2, "26.702", "Example Two")]
    fake.cards = [card(U1, "2026-11-16", "w-1", 1), card(U2, "2026-11-16", "w-1", 2)]
    # One /projects page and one /timeCards piece of one page: room for one lookup.
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 3)
    body = refresh(client)
    assert fake.project_calls + len(fake.card_calls) == 2
    assert fake.get_calls == [U1], "the cap counts the lookups"
    assert body["raken"]["stale"] is False, "a used-up budget leaves names out, not the read"
    assert {x["uuid"]: x["name"] for x in body["raken_only"]} == {U1: "Example One", U2: None}


def test_a_named_project_is_not_asked_for_again_but_a_new_one_is(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    fake.unlisted = [project(U1, "26.501", "Example Clinic"), project(U2, "26.702", "Example Two")]
    fake.cards = [card(U1, "2026-11-16", "w-1", 8)]
    refresh(client)
    assert fake.get_calls == [U1]
    raken_actuals.reset_for_tests()                   # a restart: the names are on the volume
    fake.cards.append(card(U2, "2026-11-17", "w-2", 3))
    later(monkeypatch, 24 * 60)
    body = refresh(client)
    assert fake.get_calls == [U1, U2], "only the new uuid is asked for"
    assert by_key(body)["job:26.501"]["raken"]["state"] == "linked"
    assert {x["uuid"]: x["name"] for x in body["raken_only"]} == {U2: "Example Two"}


# ── what is kept, and for how long (review of the fix, 2026-12-05) ────────────
def _clinic(uuid=U1, number="26.501"):
    return project(uuid, number, "Example Clinic")


def _linked(body):
    return by_key(body)["job:26.501"]["raken"]["state"] == "linked"


@pytest.mark.parametrize("answer, kept", [
    (lambda p: {"data": p}, True),
    (lambda p: {"project": p}, True),
    (lambda p: {"result": p}, True),
    (lambda p: {}, False),
    (lambda p: {"result": {}}, False),
    (lambda p: dict(p, uuid=U2), False),
    (lambda p: {k: v for k, v in p.items() if k != "uuid"}, False),
    (lambda p: dict(p, number="  "), False),
    (lambda p: dict(p, number=None), False),
], ids=["data", "project", "result", "empty", "empty-result", "other-uuid", "no-uuid",
        "blank-number", "no-number"])
def test_only_an_answer_naming_the_project_asked_for_with_a_number_is_kept(
        answer, kept, client, google, fake, monkeypatch):
    """An answer Raken gave that is not the project asked for, or has no number, could never link:
    it is not kept as named, so the next read asks again instead of keeping it for good."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    fake.get_body = {U1: answer(_clinic())}
    fake.cards = [card(U1, "2026-11-16", "w-1", 8)]
    body = refresh(client)
    assert _linked(body) is kept
    if not kept:
        assert {x["uuid"]: x["number"] for x in body["raken_only"]} == {U1: None}
    later(monkeypatch, 24 * 60)
    refresh(client)
    assert fake.get_calls == ([U1] if kept else [U1, U1])


def test_a_kept_name_is_asked_for_again_after_a_week_so_a_corrected_number_links(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    fake.unlisted = [_clinic(number="26.51")]           # a wrong number, corrected in Raken later
    fake.cards = [card(U1, "2026-11-16", "w-1", 8)]
    refresh(client)
    fake.unlisted[0]["number"] = "26.501"
    later(monkeypatch, 6 * 24 * 60)
    body = refresh(client)
    assert fake.get_calls == [U1], "under a week old: the kept name is used"
    assert not _linked(body)
    later(monkeypatch, 7 * 24 * 60)
    body = refresh(client)
    assert fake.get_calls == [U1, U1], "a week old: asked again"
    assert _linked(body)


def test_a_week_old_name_raken_cannot_answer_for_is_kept_until_it_does(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    fake.unlisted = [_clinic()]
    fake.cards = [card(U1, "2026-11-16", "w-1", 8)]
    refresh(client)
    fake.get_fail = {U1: 500}
    later(monkeypatch, 7 * 24 * 60)
    assert _linked(refresh(client)), "an error is no answer: the last name stands"
    later(monkeypatch, 8 * 24 * 60)
    assert _linked(refresh(client))
    assert fake.get_calls == [U1, U1, U1], "still a week old, so asked each read until it answers"


def test_a_week_old_name_raken_now_answers_without_a_number_is_dropped(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    fake.unlisted = [_clinic()]
    fake.cards = [card(U1, "2026-11-16", "w-1", 8)]
    refresh(client)
    fake.get_body = {U1: _clinic(number=None)}
    later(monkeypatch, 7 * 24 * 60)
    body = refresh(client)
    assert not _linked(body), "Raken's answer replaces the kept name"
    assert {x["uuid"]: x["number"] for x in body["raken_only"]} == {U1: None}


def test_a_used_up_budget_still_keeps_the_names_already_kept(client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    fake.unlisted = [project(U1, "26.701", "Example One"), _clinic(U2)]
    fake.cards = [card(U2, "2026-11-16", "w-1", 8)]
    refresh(client)
    assert fake.get_calls == [U2]
    cap = raken_actuals.CALL_CAP
    fake.cards.append(card(U1, "2026-11-16", "w-2", 3))   # sorts before U2
    # The projects, then the changed and the deleted time cards (#929): no room to ask.
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 3)
    later(monkeypatch, 24 * 60)
    body = refresh(client)
    assert fake.get_calls == [U2]
    assert _linked(body) and by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8
    assert {x["uuid"]: x["name"] for x in body["raken_only"]} == {U1: None}
    later(monkeypatch, 7 * 24 * 60)                       # U2's name is a week old: due again
    # A week since the last full read, this read is full (#929): the projects and one date piece.
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 2)
    body = refresh(client)
    assert fake.get_calls == [U2], "still no room to ask"
    assert _linked(body), "a week-old name stands while there is no room to ask for it"
    monkeypatch.setattr(raken_actuals, "CALL_CAP", cap)
    later(monkeypatch, 8 * 24 * 60)
    body = refresh(client)
    assert fake.get_calls == [U2, U1, U2], "both asked once there is room, in uuid order"
    assert _linked(body)


@pytest.mark.parametrize("refusal", [raken.SignInExpired, raken.NotProvisioned,
                                     lambda: ValueError("made-up")],
                         ids=["sign-in-expired", "not-turned-on", "not-a-raken-error"])
def test_a_lookup_refused_outright_stops_the_asking_and_keeps_the_read(
        refusal, client, google, fake, monkeypatch, caplog):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8),
                  card(U1, "2026-11-16", "w-1", 1), card(U2, "2026-11-16", "w-1", 2)]
    asked = []

    def refuse(source, uuid):
        asked.append(uuid)
        raise refusal()

    monkeypatch.setattr(raken_actuals, "_get_project", refuse)
    body = refresh(client)
    assert asked == [U1], "the first refusal stops the asking"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8
    assert body["raken"]["stale"] is False and body["raken"]["message"] is None
    assert {x["uuid"]: x["name"] for x in body["raken_only"]} == {U1: None, U2: None}


# ── changed-only refresh (#929) ───────────────────────────────────────────────
# The first refresh (Wednesday 09:05 Central, 15:05 UTC) is a full read through yesterday. Its
# checkpoint is the start of today in Central (06:00 UTC), so the next read also asks for the cards
# for today entered before the full read; each changed read starts ten minutes before it.
FIRST_SINCE = "2026-11-18T05:50:00Z"


def queries(fake, start=0):
    """The time-card queries from the `start`th on, without their paging."""
    return [{k: v for k, v in q.items() if k not in ("limit", "offset")}
            for q in fake.card_params[start:]]


def changed_read(since, until):
    return [{"changedSince": since, "changedUntil": until},
            {"deletedFrom": since, "deletedTo": until}]


def clinic_with(fake, *cards):
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.777", "Example Other")]
    fake.cards = list(cards)


def hours_of(body, key="job:26.501"):
    return by_key(body)[key]["raken"]["actual_hours"]


def test_after_a_full_read_a_refresh_asks_only_for_cards_changed_or_deleted_since(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8))
    refresh(client)
    assert queries(fake) and all("fromDate" in q for q in queries(fake)), "first, a full read"
    n = len(fake.card_params)
    later(monkeypatch, 60)
    refresh(client)
    assert queries(fake, n) == changed_read(FIRST_SINCE, "2026-11-18T16:05:00Z")
    n = len(fake.card_params)
    later(monkeypatch, 120)
    body = refresh(client)
    assert queries(fake, n) == changed_read("2026-11-18T15:55:00Z", "2026-11-18T17:05:00Z")
    assert hours_of(body) == 8, "a card nobody changed is kept from the earlier read"


def test_the_kept_read_holds_each_card_and_a_utc_checkpoint_at_version_2(client, google, fake):
    google.events = [JOB]
    c = card("r-1", "2026-11-16", "w-1", 8)
    clinic_with(fake, c)
    refresh(client)
    kept = json.loads(raken_actuals.STORE_FILE.read_text(encoding="utf-8"))
    assert kept["version"] == 2
    assert kept["result"]["cards"] == {c["uuid"]: ["r-1", "2026-11-16", "w-1", 8]}
    assert kept["result"]["changed_through"] == "2026-11-18T06:00:00Z"
    assert kept["result"]["days"] == {"r-1": {"2026-11-16": {"h": 8, "w": ["w-1"]}}}


def test_an_edited_card_replaces_its_old_project_date_and_hours(client, google, fake, monkeypatch):
    google.events = [JOB]
    moved = card("r-1", "2026-11-16", "w-1", 8)
    clinic_with(fake, moved, card("r-1", "2026-11-17", "w-2", 8))
    assert hours_of(refresh(client)) == 16
    fake.edit(moved, project={"uuid": "r-2"}, date="2026-11-17", totalHours=5,
              timeEntries=[{"hours": 5}])
    n = len(fake.card_params)
    later(monkeypatch, 60)
    body = refresh(client)
    assert all("fromDate" not in q for q in queries(fake, n)), "a changed read"
    r = by_key(body)["job:26.501"]["raken"]
    assert r["actual_hours"] == 8 and r["days_clocked"] == 1
    assert [(x["uuid"], x["actual_hours"]) for x in body["raken_only"]] == [("r-2", 5)]


def test_a_card_the_deleted_pass_returns_drops_out(client, google, fake, monkeypatch):
    google.events = [JOB]
    gone = card("r-1", "2026-11-17", "w-2", 8)
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8), gone)
    assert hours_of(refresh(client)) == 16
    fake.delete(gone)
    later(monkeypatch, 60)
    body = refresh(client)
    assert hours_of(body) == 8
    assert gone["uuid"] not in raken_actuals.load()["result"]["cards"]


def test_a_changed_card_carrying_deleted_at_drops_out(client, google, fake, monkeypatch):
    """Should Raken's changed query return a deleted card too (not known yet), it goes."""
    google.events = [JOB]
    gone = card("r-1", "2026-11-17", "w-2", 8)
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8), gone)
    refresh(client)
    fake.edit(gone, deletedAt="2026-11-18T15:30:00Z")
    later(monkeypatch, 60)
    body = refresh(client)
    assert hours_of(body) == 8 and by_key(body)["job:26.501"]["raken"]["avg_on_site"] == 1


def test_a_version_1_kept_read_causes_one_full_read_then_changed_reads(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8))
    raken_actuals.STORE_FILE.write_text(json.dumps({"version": 1, "result": {
        "as_of": "2026-11-17T09:05:00-06:00", "read_from": "2026-11-03", "through": "2026-11-16",
        "projects": [project("r-1", "26.501", "Example Clinic")], "resolved": [],
        "days": {"r-1": {"2026-11-16": {"h": 8, "w": ["w-1"]}}}, "source": "public_api"},
        "failure": None}), encoding="utf-8")
    raken_actuals.reset_for_tests()
    assert hours_of(get(client)) == 8, "a version 1 read still shows"
    assert hours_of(refresh(client)) == 16
    assert queries(fake) and all("fromDate" in q for q in queries(fake)), "one full read"
    n = len(fake.card_params)
    later(monkeypatch, 60)
    assert hours_of(refresh(client)) == 16
    assert queries(fake, n) == changed_read(FIRST_SINCE, "2026-11-18T16:05:00Z")


@pytest.mark.parametrize("days, full", [(30, False), (32, True)])
def test_a_checkpoint_more_than_31_days_old_means_a_full_read(
        days, full, client, google, fake, monkeypatch):
    """Raken refuses a changed window over 31 days, so one is never sent: the read is full."""
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8))
    refresh(client)
    n = len(fake.card_params)
    later(monkeypatch, days * 24 * 60)
    # Only the checkpoint's age decides here, not the weekly full read (a full one just now).
    store = raken_actuals.load()
    store["result"]["full_at"] = raken_actuals._raken_time(raken_actuals.now_utc())
    raken_actuals._save(store)
    assert hours_of(refresh(client)) == 8
    asked = queries(fake, n)
    assert asked and all(("fromDate" in q) is full for q in asked)


def test_a_span_whose_first_day_moved_earlier_reads_only_the_missing_earlier_dates(
        client, google, fake, monkeypatch):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.520", "Example Warehouse")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-2", "2026-09-02", "w-3", 8),
                  card("r-2", "2026-11-17", "w-3", 8)]
    first = refresh(client)
    assert first["raken"]["read_from"] == "2026-11-04", "two weeks back"
    google.events = [JOB, mob("k", "26.520, Example Warehouse (2)", "2026-09-01", "2026-11-20")]
    pc.cache_clear()
    n = len(fake.card_params)
    later(monkeypatch, 60)
    body = refresh(client)
    asked = queries(fake, n)
    dated = [(q["fromDate"], q["toDate"]) for q in asked if "fromDate" in q]
    assert dated[0][0] == "2026-09-01" and dated[-1][1] == "2026-11-03", "only the earlier dates"
    assert [q for q in asked if "fromDate" not in q] == \
        changed_read(FIRST_SINCE, "2026-11-18T16:05:00Z")
    assert body["raken"]["read_from"] == "2026-09-01"
    assert hours_of(body, "job:26.520") == 16 and hours_of(body) == 8


@pytest.mark.parametrize("failing", ["changed", "deleted"])
def test_a_failure_in_either_pass_leaves_the_checkpoint_and_the_kept_cards(
        failing, client, google, fake, monkeypatch):
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8))
    refresh(client)
    kept = raken_actuals.load()["result"]
    fake.cards.append(card("r-1", "2026-11-17", "w-1", 8))
    fake.fail_kind = failing
    later(monkeypatch, 60)
    body = refresh(client)
    assert body["raken"]["stale"] is True and hours_of(body) == 8
    assert raken_actuals.load()["result"] == kept
    fake.fail_kind = None
    n = len(fake.card_params)
    later(monkeypatch, 120)
    body = refresh(client)
    assert queries(fake, n) == changed_read(FIRST_SINCE, "2026-11-18T17:05:00Z"), \
        "the next read starts from the checkpoint the failure left"
    assert hours_of(body) == 16


def test_a_card_moved_before_the_span_is_dropped(client, google, fake, monkeypatch):
    google.events = [JOB]
    moved = card("r-1", "2026-11-16", "w-1", 8)
    clinic_with(fake, moved, card("r-1", "2026-11-17", "w-1", 8))
    refresh(client)
    fake.edit(moved, date="2026-10-01")
    later(monkeypatch, 60)
    assert hours_of(refresh(client)) == 8
    assert moved["uuid"] not in raken_actuals.load()["result"]["cards"]


def test_a_card_for_today_entered_before_the_full_read_counts_the_next_day(
        client, google, fake, monkeypatch):
    """Read through yesterday, a full read leaves today's cards out; a changed read keeps them for
    the day they come into the span, when nobody may change them again."""
    google.events = [JOB]
    today_card = card("r-1", "2026-11-18", "w-1", 8, updatedAt="2026-11-18T13:00:00Z")
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8),
                today_card)
    assert hours_of(refresh(client)) == 16, "today is never counted"
    later(monkeypatch, 60)
    assert hours_of(refresh(client)) == 16
    monkeypatch.setattr(pc, "today_central", lambda: TODAY + dt.timedelta(days=1))
    pc.cache_clear()
    n = len(fake.card_params)
    later(monkeypatch, 24 * 60)
    body = refresh(client)
    assert queries(fake, n) == changed_read("2026-11-18T15:55:00Z", "2026-11-19T15:05:00Z")
    assert hours_of(body) == 24


def test_a_full_read_keeps_a_card_entered_ahead_for_the_day_it_comes_into_the_span(
        client, google, fake, monkeypatch):
    """A card dated after the span (a day still to come) that a changed read kept, the next full
    read does not read: it reads only through yesterday, and its checkpoint starts the next changed
    read at today's first moment, after the card was saved. So the full read carries it over."""
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8))
    refresh(client)                                     # Wednesday: a full read
    ahead = card("r-1", "2026-11-19", "w-1", 8, updatedAt="2026-11-18T15:30:00Z")
    fake.cards.append(ahead)                            # Thursday's card, entered on Wednesday
    later(monkeypatch, 60)
    assert hours_of(refresh(client)) == 16              # a changed read keeps it for Thursday
    for days, full in ((1, True), (2, False)):          # Thursday's full read, then Friday's
        monkeypatch.setattr(pc, "today_central", lambda d=days: TODAY + dt.timedelta(days=d))
        pc.cache_clear()
        n = len(fake.card_params)
        later(monkeypatch, days * 24 * 60)
        if full:
            body = plan_vs_actual.refresh_for_daily_run(full_read=True)
        else:
            body = refresh(client)
        asked = queries(fake, n)
        assert asked and all(("fromDate" in q) is full for q in asked)
        assert ahead["uuid"] in raken_actuals.load()["result"]["cards"]
    assert hours_of(body) == 24, "Thursday's card counts once Thursday is in the span"


def on_day(monkeypatch, days):
    """The calendar's today, `days` after Wednesday 2026-11-18."""
    monkeypatch.setattr(pc, "today_central", lambda: TODAY + dt.timedelta(days=days))
    pc.cache_clear()


def test_an_edit_to_a_carried_card_before_the_full_read_is_read_by_the_next_changed_read(
        client, google, fake, monkeypatch):
    """A full read carries the cards entered ahead without reading them. Were its checkpoint
    today's first moment, an edit made to one between the read before and that moment would be in
    neither read, and the card would keep its old hours. So the next changed read starts where the
    read before the full one ended."""
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8))
    refresh(client)                                     # Wednesday 09:05: a full read
    ahead = card("r-1", "2026-11-19", "w-1", 8, updatedAt="2026-11-18T15:30:00Z")
    fake.cards.append(ahead)                            # Thursday's card, entered on Wednesday
    later(monkeypatch, 60)
    refresh(client)                                     # Wednesday 10:05: a changed read keeps it
    fake.edit(ahead, totalHours=4, timeEntries=[{"hours": 4}])
    ahead["updatedAt"] = "2026-11-18T20:00:00Z"         # Wednesday 2 PM: cut to 4 hours
    on_day(monkeypatch, 1)
    later(monkeypatch, 24 * 60)
    plan_vs_actual.refresh_for_daily_run(full_read=True)   # Thursday: a full read through Wed
    assert raken_actuals.load()["result"]["changed_through"] == "2026-11-18T16:05:00Z", \
        "the checkpoint the changed read before it left, not Thursday's first moment"
    on_day(monkeypatch, 2)
    n = len(fake.card_params)
    later(monkeypatch, 2 * 24 * 60)
    body = refresh(client)                              # Friday
    assert queries(fake, n) == changed_read("2026-11-18T15:55:00Z", "2026-11-20T15:05:00Z")
    assert hours_of(body) == 20, "Thursday's card counts its edited 4 hours, not the old 8"


def test_a_full_read_with_no_checkpoint_to_trust_drops_the_cards_ahead(
        client, google, fake, monkeypatch):
    """Past Raken's 31 days, nothing says which edits the cards entered ahead have missed, so a
    full read does not carry them: each comes back when a full read reaches its day."""
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8))
    refresh(client)
    ahead = card("r-1", "2026-11-19", "w-1", 8, updatedAt="2026-11-18T15:30:00Z")
    fake.cards.append(ahead)
    later(monkeypatch, 60)
    refresh(client)
    assert ahead["uuid"] in raken_actuals.load()["result"]["cards"]
    later(monkeypatch, 32 * 24 * 60)
    assert hours_of(refresh(client)) == 16
    kept = raken_actuals.load()["result"]
    assert ahead["uuid"] not in kept["cards"]
    assert kept["changed_through"] == "2026-11-18T06:00:00Z"


@pytest.mark.parametrize("days, full", [(6, False), (7, True)])
def test_a_week_after_the_last_full_read_any_read_is_full(
        days, full, client, google, fake, monkeypatch):
    """Sunday's 8 AM full read can be missed (a press already running, Raken failing, the server
    down). So once the last full read is a week old, the next read is full, a press's too."""
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8))
    refresh(client)
    assert raken_actuals.load()["result"]["full_at"] == "2026-11-18T15:05:00Z"
    later(monkeypatch, 60)
    refresh(client)
    assert raken_actuals.load()["result"]["full_at"] == "2026-11-18T15:05:00Z", \
        "a changed read keeps when the last full read was"
    n = len(fake.card_params)
    later(monkeypatch, days * 24 * 60)
    assert hours_of(refresh(client)) == 8
    asked = queries(fake, n)
    assert asked and all(("fromDate" in q) is full for q in asked)


ADMIN_EMAIL = "admin@example.test"


def sign_in_again():
    """An admin connects Raken again, as Disconnect Raken's warning tells them to (#927): perhaps
    as another Raken account."""
    raken.finish_sign_in("made-up-code", raken.make_state(ADMIN_EMAIL), ADMIN_EMAIL)


def test_after_a_new_sign_in_the_next_read_is_full_and_no_kept_name_is_reused(
        client, google, fake, monkeypatch):
    """The kept cards, checkpoint and names came from the last sign-in, which may have been another
    Raken account: a changed read on top of them would mix two accounts' time cards."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.999", "Example Elsewhere")]
    fake.unlisted = [project(U1, "26.501", "Example Clinic")]
    fake.cards = [card(U1, "2026-11-16", "w-1", 8)]
    refresh(client)
    n = len(fake.card_params)
    later(monkeypatch, 60)
    refresh(client)
    assert queries(fake, n) == changed_read(FIRST_SINCE, "2026-11-18T16:05:00Z")
    assert fake.get_calls == [U1], "named once, then kept"
    sign_in_again()
    n = len(fake.card_params)
    later(monkeypatch, 120)
    body = refresh(client)
    asked = queries(fake, n)
    assert asked and all("fromDate" in q for q in asked), "a full read"
    assert fake.get_calls == [U1, U1], "the last sign-in's name was not reused"
    assert hours_of(body) == 8
    n = len(fake.card_params)
    later(monkeypatch, 180)
    refresh(client)
    assert all("fromDate" not in q for q in queries(fake, n)), "then changed reads again"


def test_the_log_says_which_read_ran(client, google, fake, monkeypatch, caplog):
    caplog.set_level("INFO", logger="treadwell.raken_actuals")
    google.events = [JOB]
    clinic_with(fake, card("r-1", "2026-11-16", "w-1", 8))
    refresh(client)
    assert "full refresh" in caplog.text
    caplog.clear()
    later(monkeypatch, 60)
    refresh(client)
    assert "changed refresh" in caplog.text and "full refresh" not in caplog.text
