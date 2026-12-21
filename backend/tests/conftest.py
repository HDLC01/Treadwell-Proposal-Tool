"""Shared test setup. Makes the backend importable, and bypasses the Supabase
auth gate for tests that aren't about auth (so /api/* calls don't 401)."""
import inspect
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import pytest
import supabase_client

import _memo

# The BD CRM's own test setup (tests/_bd_conftest.py): its markers, its hypothesis profiles and,
# from the database stage of #805 on, its Postgres fixtures. Kept in its own module so the BD
# fixtures never mix with the proposal tool's.
pytest_plugins = ["_bd_conftest"]

# One REAL fill_estimate per distinct input, per process (see tests/_memo.py for what that does and
# does not mean). Installed at import so the /api/generate route and every direct caller share it.
_memo.install_fill_memo()

# Capture the REAL verifier BEFORE any test patches it (test_auth uses this to
# exercise the genuine logic, while everything else runs with the bypass below).
_REAL_VERIFY_TOKEN = supabase_client.verify_token
# The gate's verify step (email, subject id and name; #806). Same idea: the real one is kept for the
# tests that send real tokens through the gate (tests/test_bd_token_tampering.py).
_REAL_VERIFY_IDENTITY = supabase_client.verify_identity


# ── Never let the suite write to the production data store ────────────────────
#
# `backend/.env` sets SUPABASE_URL to the live cloud project, and `data_url()` falls back to
# it when SUPABASE_DATA_URL is unset. `main` loads that .env on import — so simply running
# pytest locally pointed every draft/event write at PRODUCTION. Measured on 2026-08-05: a
# single afternoon of local runs left 637 fake `generated`/`created`/`marked_test` rows in the
# prod events table, which is what the History page reads. Fixtures create and delete real
# `drafts` rows there too.
#
# Nothing announced this. The tests passed either way, which is exactly why it went unnoticed.
#
# CI is unaffected (no credentials, so `get_client()` raises and store-backed tests are the
# ones that fail loudly). This guard makes the local behaviour match that: fail fast with an
# explanation instead of quietly polluting a live audit log.
#
# To run store-backed tests deliberately, point them somewhere safe:
#   SUPABASE_DATA_URL=<staging PostgREST>   (staging keeps its data on the VPS)
# or acknowledge the risk for one run:
#   TW_ALLOW_PROD_DATA_WRITES=1
_PROD_DATA_HOSTS = ("hyjowrzgrrxrbfbaxkyu.supabase.co",)


def _resolved_data_host() -> str:
    """The host the DATA store WILL resolve to once the app is imported.

    The check has to load `backend/.env` itself. `main` is what normally loads it, and `main`
    is imported during collection — long after pytest_configure. The first version of this
    guard read `data_url()` straight away, got an empty string, decided everything was fine,
    and let the run write to production anyway. It reported nothing and looked like it worked.
    """
    try:
        from dotenv import load_dotenv
        load_dotenv(pathlib.Path(__file__).resolve().parent.parent / ".env", override=True)
    except ImportError:
        pass
    try:
        url = supabase_client.data_url() or ""
    except Exception:                       # noqa: BLE001 — unconfigured is the safe case
        return ""
    return url.split("//", 1)[-1].split("/", 1)[0].lower()


# Every module that talks to the store binds the factory by name at import time
# (`from supabase_client import get_client`), so each binding has to be closed off separately —
# patching only `supabase_client.get_client` would leave drafts.py holding the original.
_CLIENT_HOLDERS = ("supabase_client", "drafts", "calendar_events", "leads", "profiles",
                   "notification_store")


@pytest.fixture(autouse=True)
def _no_prod_data_writes(monkeypatch):
    """Make the REAL data client unreachable when it points at production.

    Deliberately not a session-level refusal: most of the suite never touches the store, and
    the store-backed tests are supposed to run against the in-memory fake (they monkeypatch
    `get_client` themselves, which takes precedence over this). What this stops is the case
    that actually happened — a test reaching the live client by default and writing to prod.

    A test that genuinely needs a real store can set TW_ALLOW_PROD_DATA_WRITES=1.
    """
    if os.environ.get("TW_ALLOW_PROD_DATA_WRITES") == "1":
        return
    if _resolved_data_host() not in _PROD_DATA_HOSTS:
        return

    def _refuse():
        raise RuntimeError(
            "This test reached the REAL data client, which resolves to the PRODUCTION Supabase "
            "project. Writing there creates and deletes real `drafts` rows and leaves fake "
            "`events` on the History page.\n"
            "Use the `fake_supabase` fixture (see test_archive.py) and monkeypatch "
            "<module>.get_client, or set TW_ALLOW_PROD_DATA_WRITES=1 if you really mean it.")

    for name in _CLIENT_HOLDERS:
        mod = sys.modules.get(name)
        if mod is not None and hasattr(mod, "get_client"):
            monkeypatch.setattr(mod, "get_client", _refuse)


@pytest.fixture(autouse=True)
def _bypass_auth(monkeypatch):
    """Authenticate every request as a fixed @wetreadwell.com user so the API
    gate doesn't 401 in tests that aren't exercising auth."""
    monkeypatch.setattr(supabase_client, "verify_token",
                        lambda authorization: "tester@wetreadwell.com")
    # The gate calls verify_identity. It follows whatever verify_token is AT CALL TIME, so a test
    # that puts the real verify_token back (or signs in as somebody else through it) still decides
    # what the gate sees, exactly as before the gate kept the whole identity.
    monkeypatch.setattr(supabase_client, "verify_identity",
                        lambda authorization: {"email": supabase_client.verify_token(authorization),
                                               "sub": None, "name": None})


@pytest.fixture(autouse=True)
def _no_real_dropbox_for_project_analytics(monkeypatch):
    """Project Analytics reads Dropbox in a background thread (backend/pva_dropbox.py, #879). No
    test may ever reach the real one (staging's To Dropbox files into Kyle's real folders), so it is
    "not set up" unless a test installs a fake (tests/test_pva_dropbox.py), and what one test read
    is forgotten before the next."""
    import pva_dropbox
    monkeypatch.setattr(pva_dropbox, "configured", lambda: False)
    monkeypatch.setattr(pva_dropbox, "make_client", lambda: None)
    pva_dropbox.reset_for_tests()
    yield
    pva_dropbox.reset_for_tests()


@pytest.fixture(autouse=True)
def _clear_drafts_cache():
    """drafts.py keeps a module-level TTLCache for the project lists. Clear it
    around every test so a cached list built from one test's fake store can't
    leak into another's."""
    import drafts
    drafts._cache_clear()
    yield
    drafts._cache_clear()


@pytest.fixture(autouse=True)
def _clear_profile_cache():
    """main.py keeps a module-level TTLCache of the caller's profile row — the ONE role reader, which
    the nav gate now consults on EVERY /api/* request rather than only on admin routes. Clear it
    around every test for the same reason the drafts list cache is cleared: otherwise the role a
    previous test monkeypatched into profiles.get_by_email decides this test's requests, and the
    failure looks like a broken permission gate rather than a stale cache."""
    import main
    main._profile_cache_clear()
    yield
    main._profile_cache_clear()


@pytest.fixture(autouse=True)
def _clear_render_cache():
    """main.py memoises every document render under its payload's hash (_RENDER_CACHE), so a
    Download and a Send of one payload hand out the same bytes. Across tests that is a leak: two
    tests rendering the same small fixture payload would share one render, and the second would
    read the first one's stubs — a writer it monkeypatched, a PDF renderer it replaced — as its
    own. Cleared around every test, like the drafts and profile caches above."""
    import main
    main._RENDER_CACHE.clear()
    yield
    main._RENDER_CACHE.clear()


@pytest.fixture(autouse=True)
def _clear_service_rate_window():
    """main.py throttles the three service-token routes per peer (_SERVICE_HITS), and every
    TestClient request comes from the same peer. Cleared around every test so one file's calls
    to /api/admin/proposal-pdf can't spend the next file's allowance."""
    import main
    main._SERVICE_HITS.clear()
    yield
    main._SERVICE_HITS.clear()


@pytest.fixture(autouse=True)
def _clear_portal_capabilities():
    """main.py remembers the portal's /api/admin/capabilities answer for a minute (_CAPS_CACHE).
    Cleared around every test, like the caches above, so one test's portal (old or new) is never
    the next test's."""
    import main
    main._CAPS_CACHE.update(caps=None, at=0.0)
    yield
    main._CAPS_CACHE.update(caps=None, at=0.0)


@pytest.fixture
def real_verify_token():
    """The genuine verify_token (un-bypassed) for the auth tests."""
    return _REAL_VERIFY_TOKEN


@pytest.fixture
def real_verify_identity():
    """The genuine verify_identity, the gate's verify step (un-bypassed)."""
    return _REAL_VERIFY_IDENTITY


# ── strict test doubles ───────────────────────────────────────────────────────
def assert_callable_accepts(fn, args=(), kwargs=None):
    """Fail unless the REAL `fn` would have accepted this call.

    A double written as `lambda **kw: {...}` accepts anything, so it keeps passing
    after the real callee grows a parameter — and keeps passing when the caller
    misspells one or drops it. `dropbox_client.upload_project_files` has no
    **kwargs, so a keyword the real function doesn't declare is a TypeError in
    production (a caught one: /api/to-dropbox turns it into "Upload failed —
    please try again" for every filing) while the stubbed test stays green.

    Call this from inside a stub, before it records anything, so the stub can only
    accept calls the real function could serve.
    """
    try:
        inspect.signature(fn).bind(*args, **(kwargs or {}))
    except TypeError as exc:
        raise AssertionError(
            f"{getattr(fn, '__name__', fn)} would REJECT this call: {exc}. "
            "The stub only accepted it because it takes **kwargs.") from exc


# ── In-memory Supabase fake ───────────────────────────────────────────
# A tiny stand-in for the supabase-py client so the profiles/admin logic can be
# unit-tested without a network round-trip (local can't reach Supabase anyway).
# Supports the exact chains profiles.py uses: table().select()/insert()/update()/
# delete() with .eq()/.in_()/.lt()/.gt()/.order()/.limit()/.or_()/.execute(), and upsert(rows,
# on_conflict="a,b") as PostgREST's merge-duplicates does it (pva_snapshots.py). An insert takes one
# row or a list of them; a table named in FakeClient(identity=...) numbers each inserted row's `id`
# 1, 2, 3... as a Postgres identity column does (the notification store, #969, reads its row ids
# back from the insert). Records every .or_() filter string in `.captures` so the
# injection-sanitization test can assert what actually reached PostgREST.
class FakeResult:
    def __init__(self, data=None, count=None):
        self.data = data
        self.count = count


class FakeTable:
    def __init__(self, store, name, captures):
        self.store, self.name, self.captures = store, name, captures
        self._op = self._payload = None
        self._filters = []
        self._negate_next = False
        self.identity = False          # FakeClient sets it for the tables it numbers

    def select(self, *a, **k):
        self._op = "select"; return self

    def insert(self, row):
        self._op, self._payload = "insert", row; return self

    def update(self, patch):
        self._op, self._payload = "update", patch; return self

    def delete(self):
        self._op = "delete"; return self

    def upsert(self, rows, on_conflict="id", **k):
        self._op, self._payload = "upsert", rows
        self._conflict = [c.strip() for c in str(on_conflict or "id").split(",") if c.strip()]
        return self

    def eq(self, k, v):
        self._filters.append((k, v)); return self

    def in_(self, k, vals):
        self._filters.append((k, list(vals))); return self

    def lt(self, k, v):
        self._filters.append((k, "__lt__", v)); return self

    def gt(self, k, v):
        self._filters.append((k, "__gt__", v)); return self

    @property
    def not_(self):
        self._negate_next = True; return self

    def is_(self, k, v):
        # PostgREST IS NULL filter (v == "null"). Records (k, sentinel, negate).
        self._filters.append((k, "__isnull__", self._negate_next))
        self._negate_next = False
        return self

    def order(self, *a, **k):
        return self

    def limit(self, n):
        return self

    def range(self, start, end):
        # PostgREST's rows start..end (inclusive), applied to a select in the store's order.
        self._range = (int(start), int(end)); return self

    def or_(self, expr):
        self.captures.append(expr); return self

    def _match(self, rows):
        sel = list(rows)
        for f in self._filters:
            if len(f) == 3 and f[1] == "__isnull__":
                k, _, neg = f
                sel = [r for r in sel if (r.get(k) is not None) == bool(neg)]
            elif len(f) == 3 and f[1] in ("__lt__", "__gt__"):
                k, op, v = f
                sel = [r for r in sel if r.get(k) is not None
                       and (r.get(k) < v if op == "__lt__" else r.get(k) > v)]
            else:
                k, v = f
                if isinstance(v, list):
                    sel = [r for r in sel if r.get(k) in v]
                else:
                    sel = [r for r in sel if r.get(k) == v]
        return sel

    def execute(self):
        rows = self.store.setdefault(self.name, [])
        if self._op == "insert":
            batch = self._payload if isinstance(self._payload, list) else [self._payload]
            made = []
            for row in batch:
                row = dict(row)
                if self.identity:
                    row["id"] = max([r.get("id") or 0 for r in rows] + [0]) + 1
                rows.append(row)
                made.append(dict(row))
            return FakeResult(data=made)
        if self._op == "upsert":
            # A row whose conflict columns match an existing one updates it in place (the columns
            # sent replace theirs); any other row is inserted.
            batch = self._payload if isinstance(self._payload, list) else [self._payload]
            for new in batch:
                key = tuple(new.get(c) for c in self._conflict)
                same = [r for r in rows if tuple(r.get(c) for c in self._conflict) == key]
                if same:
                    same[0].update(dict(new))
                else:
                    rows.append(dict(new))
            return FakeResult(data=[dict(r) for r in batch])
        if self._op == "update":
            for r in self._match(rows):
                r.update(self._payload)
            return FakeResult(data=self._match(rows))
        if self._op == "delete":
            matched = self._match(rows)
            self.store[self.name] = [r for r in rows if r not in matched]
            return FakeResult(data=matched)  # supabase-py returns the deleted rows
        sel = self._match(rows)
        rng = getattr(self, "_range", None)
        if rng is not None:
            sel = sel[rng[0]:rng[1] + 1]
        return FakeResult(data=sel, count=len(sel))


class FakeClient:
    def __init__(self, store=None, identity=()):
        self.store = store if store is not None else {}
        self.captures = []
        self.identity = set(identity)

    def table(self, name):
        t = FakeTable(self.store, name, self.captures)
        t.identity = name in self.identity
        return t


@pytest.fixture
def fake_supabase():
    """Factory → a FakeClient seeded with the given {table: [rows]} store."""
    def _make(store=None):
        return FakeClient(store)
    return _make


@pytest.fixture(autouse=True)
def _pva_snapshots_in_memory(monkeypatch):
    """Every good "Refresh now" writes Plan vs Actual snapshot rows (pva_snapshots.py, #784), and
    dozens of tests press it. Point those writes at an in-memory FakeClient by default, so none can
    reach a real data store whatever backend/.env says; a test that reads the rows sets its own."""
    import pva_snapshots
    pva_snapshots.reset_for_tests()
    monkeypatch.setattr(pva_snapshots, "get_client", lambda: FakeClient())


@pytest.fixture(autouse=True)
def _pva_budget_forgets_between_tests():
    """pva_budget.py keeps a good read of the estimates for a minute (#877) and the confirmed links
    in memory: forget both around every test, so one test's fake drafts never answer another's."""
    import pva_budget
    pva_budget.reset_for_tests()
    yield
    pva_budget.reset_for_tests()


# ── module-global state that could leak between tests ─────────────────────────
@pytest.fixture(autouse=True)
def _reset_basisboard_breaker():
    """Close the BasisBoard circuit breaker around every test.

    READ THIS BEFORE TRUSTING IT: this is a GUARD, not a fix for a reproduced bug, and the
    difference matters because a previous version of this docstring claimed the latter.

    WHAT IS PROVEN. The breaker is a module-level global that nothing reset between test FILES.
    `_Breaker.fail()` opens it for BASISBOARD_BREAKER_COOLDOWN_S, default 120 seconds, which is
    longer than a whole suite run. With it open, `get_pipeline()` returns
    {"ok": False, "configured": True, "skipped": True}, so
    test_basisboard.py::test_pipeline_shapes_filters_and_sorts fails on its first line
    (`assert r["ok"] is True and r["configured"] is True`) and pytest renders the failing
    subexpression as `assert (False is True)`. That is character-for-character the message this
    suite's intermittent failure produces, and it reads as though `configured` were False when it
    is `ok` that is - a review cycle was spent chasing the wrong field because of it.

    WHAT IS NOT PROVEN, and this is the honest part. I could not find a file that actually leaves
    the breaker open. Every file that touches it was run on its own with the breaker's state
    printed at session end - test_basisboard.py, _resilience, _snapshot, _analytics,
    test_pull_window, test_notifications, test_leads, test_calendar_events, and the two _core_js
    files - and all ten finished with open=False fails=0. The two files that deliberately open it
    also reset it. Removing this fixture and re-running the ordering I suspected
    (resilience -> basisboard) still passed. So the leak path that produces the real flake is
    UNIDENTIFIED, and this fixture may well not be what fixes it.

    WHY IT STAYS ANYWAY. It costs one attribute reset per test, it makes an entire class of
    cross-file leak impossible rather than unlikely, and the failure it guards against is one whose
    error message actively misleads. If the flake recurs WITH this in place, that is useful
    information: look somewhere other than the breaker, and do not let this docstring send you back
    here.

    Autouse and in conftest rather than per-file, because a per-file reset is what already existed
    in the two files that open it, and per-file is exactly the scope that cannot protect a
    neighbour. A test that WANTS an open breaker still opens it in its own body, after this runs.
    Reset on the way out as well as in, so a mid-test failure cannot leak either.
    """
    import basisboard_client as _bb
    _bb._BREAKER.ok()
    try:
        yield
    finally:
        _bb._BREAKER.ok()
