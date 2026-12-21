"""Raken through its MCP (#876): Connect Raken signs in to Raken's MCP, and Project Analytics reads
Raken's projects and time cards through it, with no AI in the loop.

Everything runs against a FAKE Raken MCP server behind an httpx.MockTransport (FakeMcp below): its
OAuth metadata, dynamic client registration, the token endpoint with PKCE and rotating refresh
tokens, and the MCP endpoint speaking JSON-RPC (initialize, notifications/initialized, tools/call),
answering as plain JSON or as an SSE stream. Tests never touch real Raken. The claims that cost
something when they are wrong:

  * THE SIGN-IN is MCP OAuth with PKCE (S256) and a dynamically registered client; the refresh token
    is stored encrypted, the rotated one saved before its access token is used, and a refused one
    means an admin must Connect Raken again.
  * ONLY READ TOOLS. list_projects, get_project, list_time_cards, list_work_logs and get_user_info;
    any other name (a write tool) is refused before anything is sent.
  * WHO RAKEN IS SIGNED IN AS. get_user_info once per sign-in, its name (or email) kept with the
    sign-in; a failed ask never blocks the sign-in or a refresh.
  * ONE CALL AT A TIME with a pause; a rate-limit or daily-allowance answer stops the refresh at
    once (never retried), the last good numbers stay, and the page says so.
  * TIME CARDS in pieces of at most 31 days, every page read; a partial read is never kept.
  * PUBLIC API FIRST when it answers, the MCP otherwise; the page says which was used.
  * NOTHING READ FROM RAKEN, and no token, reaches the log.

"Today" is Wednesday 2026-11-18 (Central), as in test_raken_actuals. PUBLIC REPO: every job,
person, project, number, id, code and token below is made up.
"""
import base64
import datetime as dt
import hashlib
import json
import threading
import urllib.parse

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import main
import project_calendar as pc
import raken
import raken_actuals
import raken_mcp
import supabase_client
from _log_text import without_timestamps
from test_plan_vs_actual import CAL_ID, TODAY, FakeDrafts, FakeGoogle, mob
from test_raken_actuals import FakeRaken, card, project, time_card_hits

KEY = Fernet.generate_key().decode()
REDIRECT = "https://tool.example.test/api/raken/callback"
ADMIN = "tester@wetreadwell.com"
MCP = "https://mcp.rakenapp.com/mcp"
URL = "/api/project-analytics"
REFRESH = "/api/project-analytics/refresh"


# ── the fake Raken MCP server ─────────────────────────────────────────────────
class FakeMcp:
    """Raken's MCP server as its published metadata describes it, in miniature."""

    def __init__(self):
        self.lock = threading.Lock()
        self.n = 0
        self.clients = {}               # client_id -> registration body
        self.challenges = {}            # code -> (client_id, code_challenge, redirect_uri)
        self.valid_refresh = set()
        self.valid_access = set()
        self.refresh_sent = []
        self.token_forms = []
        self.sessions = set()
        self.requests = []              # (method, path) of every request, in order
        self.rpc = []                   # the JSON-RPC method of every POST /mcp
        self.tool_calls = []            # (tool name, arguments) of every tools/call
        self.projects = []
        self.cards = []
        self.deleted = []               # cards deleted in Raken: only deletedFrom/deletedTo has them
        self.page_size = 100
        self.sse = False                # answer tools/call as an SSE stream
        self.http_429 = 0               # answer this many tools/call with HTTP 429
        self.http_429_text = "Too Many Requests"
        self.tool_error = None          # answer every tools/call isError with this text
        self.access_expires_in = 3600
        self.on_tool = None             # a hook run on each tools/call (sees the token used)
        self.in_flight = 0
        self.max_in_flight = 0
        self.stateless = False          # hand back no session id (sessions are optional in MCP)
        self.drop_next = False          # send pages without nextOffset, totalElements kept
        self.mcp_headers = []           # (method, Mcp-Session-Id, MCP-Protocol-Version) per POST
        # get_user_info's answer, shaped as Raken's MCP answers it (a flat object as text).
        self.user = {"sub": "made-up-user-uuid", "email": "pat.example@example.test",
                     "firstName": "Pat", "lastName": "Example", "role": "ROLE_ACCOUNT_ADMIN",
                     "companyUuid": "made-up-company-uuid"}
        self.user_fails = None          # "error" | "429" | "garbage": get_user_info fails that way
        # get_project answers every project in `projects` plus these, which list_projects leaves
        # out (as Raken's does for some ACTIVE projects, 2026-12-04).
        self.unlisted = []
        self.get_fail = {}              # project uuid -> "error" | "429": get_project fails
        self.get_body = {}              # project uuid -> the data get_project answers instead

    # The browser's half: the admin presses Allow on Raken's page, Raken mints a code.
    def approve(self, start_url):
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(start_url).query))
        with self.lock:
            self.n += 1
            code = "made-up-mcp-code-%d" % self.n
            self.challenges[code] = (q.get("client_id"), q.get("code_challenge"),
                                     q.get("redirect_uri"))
        return code

    def _issue(self):
        with self.lock:
            self.n += 1
            access, refresh = "made-up-mcp-access-%d" % self.n, "made-up-mcp-refresh-%d" % self.n
            self.valid_access.add(access)
            self.valid_refresh.add(refresh)
        return httpx.Response(200, json={"access_token": access, "refresh_token": refresh,
                                         "token_type": "Bearer",
                                         "expires_in": self.access_expires_in})

    def handle(self, request):
        with self.lock:
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
            self.requests.append((request.method, request.url.path))
        try:
            return self._handle(request)
        finally:
            with self.lock:
                self.in_flight -= 1

    def _handle(self, request):
        url = request.url
        if url.host != "mcp.rakenapp.com":
            return httpx.Response(404)
        path = url.path
        if path == "/.well-known/oauth-protected-resource":
            return httpx.Response(200, json={"resource": MCP,
                                             "authorization_servers": ["https://mcp.rakenapp.com"]})
        if path == "/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={
                "issuer": "https://mcp.rakenapp.com",
                "authorization_endpoint": "https://mcp.rakenapp.com/authorize",
                "token_endpoint": "https://mcp.rakenapp.com/token",
                "registration_endpoint": "https://mcp.rakenapp.com/register",
                "code_challenge_methods_supported": ["S256"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "token_endpoint_auth_methods_supported": ["none", "client_secret_post"]})
        if path == "/register" and request.method == "POST":
            body = json.loads(request.content)
            with self.lock:
                self.n += 1
                cid = "made-up-mcp-client-%d" % self.n
                self.clients[cid] = body
            return httpx.Response(201, json={"client_id": cid,
                                             "redirect_uris": body.get("redirect_uris"),
                                             "token_endpoint_auth_method": "none"})
        if path == "/token" and request.method == "POST":
            return self._token(dict(urllib.parse.parse_qsl(request.content.decode())))
        if path == "/mcp" and request.method == "POST":
            return self._mcp(request)
        return httpx.Response(404, json={"error": "not in the fake"})

    def _token(self, form):
        self.token_forms.append(form)
        if form.get("client_id") not in self.clients:
            return httpx.Response(401, json={"error": "invalid_client"})
        if form.get("grant_type") == "authorization_code":
            got = self.challenges.pop(form.get("code"), None)
            if got is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            cid, challenge, redirect = got
            verifier = form.get("code_verifier") or ""
            made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()) \
                .rstrip(b"=").decode()
            if cid != form["client_id"] or made != challenge or redirect != form.get("redirect_uri"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            return self._issue()
        if form.get("grant_type") == "refresh_token":
            sent = form.get("refresh_token")
            self.refresh_sent.append(sent)
            with self.lock:
                if sent not in self.valid_refresh:
                    return httpx.Response(400, json={"error": "invalid_grant",
                                                     "error_description": "echo " + str(sent)})
                self.valid_refresh.discard(sent)          # rotation: the old one is dead
            return self._issue()
        return httpx.Response(400, json={"error": "unsupported_grant_type"})

    def _answer(self, msg_id, result=None, error=None):
        body = {"jsonrpc": "2.0", "id": msg_id}
        if error is not None:
            body["error"] = error
        else:
            body["result"] = result
        if self.sse:
            text = ("event: message\ndata: " + json.dumps(body) + "\n\n")
            return httpx.Response(200, content=text.encode(),
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=body)

    def _mcp(self, request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or auth[7:] not in self.valid_access:
            return httpx.Response(401, json={"error": "invalid_token"},
                                  headers={"www-authenticate": 'Bearer resource_metadata='
                                           '"https://mcp.rakenapp.com/.well-known/oauth-protected-resource"'})
        msg = json.loads(request.content)
        method = msg.get("method")
        self.rpc.append(method)
        self.mcp_headers.append((method, request.headers.get("mcp-session-id"),
                                 request.headers.get("mcp-protocol-version")))
        if method == "initialize":
            with self.lock:
                self.n += 1
                sid = "made-up-session-%d" % self.n
                self.sessions.add(sid)
            resp = self._answer(msg["id"], {"protocolVersion": msg["params"]["protocolVersion"],
                                            "capabilities": {"tools": {}},
                                            "serverInfo": {"name": "fake-raken", "version": "0"}})
            if not self.stateless:
                resp.headers["mcp-session-id"] = sid
            return resp
        if not self.stateless and request.headers.get("mcp-session-id") not in self.sessions:
            return httpx.Response(404, json={"error": "unknown session"})
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method != "tools/call":
            return self._answer(msg["id"], error={"code": -32601, "message": "no such method"})
        name, args = msg["params"]["name"], msg["params"].get("arguments") or {}
        self.tool_calls.append((name, dict(args)))
        if self.on_tool:
            self.on_tool(request)
        if self.http_429:
            self.http_429 -= 1
            return httpx.Response(429, text=self.http_429_text)
        if self.tool_error is not None:
            return self._answer(msg["id"], {"isError": True,
                                            "content": [{"type": "text", "text": self.tool_error}]})
        if name == "get_user_info":
            if self.user_fails == "429":
                return httpx.Response(429, text="Too Many Requests")
            if self.user_fails == "error":
                return self._answer(msg["id"], {"isError": True, "content": [
                    {"type": "text", "text": "made-up profile failure"}]})
            if self.user_fails == "garbage":
                return self._answer(msg["id"], {"content": [{"type": "text", "text": "not json"}]})
            return self._answer(msg["id"], {"content": [{"type": "text",
                                                         "text": json.dumps(self.user)}],
                                            "isError": False})
        if name == "get_project":
            uuid = args.get("projectUuid")
            if self.get_fail.get(uuid) == "429":
                return httpx.Response(429, text="Too Many Requests")
            if uuid in self.get_body:
                return self._answer(msg["id"], {"content": [
                    {"type": "text", "text": json.dumps(self.get_body[uuid])}], "isError": False})
            hit = [p for p in self.projects + self.unlisted if p["uuid"] == uuid]
            if not hit or self.get_fail.get(uuid) == "error":
                return self._answer(msg["id"], {"isError": True, "content": [
                    {"type": "text", "text": "made-up: project not found"}]})
            return self._answer(msg["id"], {"content": [{"type": "text",
                                                         "text": json.dumps(hit[0])}],
                                            "isError": False})
        if name == "list_projects":
            return self._answer(msg["id"], self._page(self.projects, args))
        if name == "list_time_cards":
            hits = time_card_hits(self.cards, self.deleted, args)
            if hits is None:
                return self._answer(msg["id"], {"isError": True, "content": [
                    {"type": "text", "text": "made-up range refusal"}]})
            return self._answer(msg["id"], self._page(hits, args))
        return self._answer(msg["id"], {"isError": True,
                                        "content": [{"type": "text", "text": "made-up: done"}]})

    def _page(self, items, args):
        offset = int(args.get("offset") or 0)
        limit = min(int(args.get("limit") or 20), self.page_size)
        chunk = items[offset:offset + limit]
        nxt = offset + limit if offset + limit < len(items) and not self.drop_next else None
        env = {"page": {"offset": offset, "limit": limit, "totalElements": len(items),
                        "next": None if nxt is None else "made-up-next",
                        "nextOffset": None if nxt is None else str(nxt)},
               "collection": chunk}
        # The envelope as text content, as Raken's MCP sends it.
        return {"content": [{"type": "text", "text": json.dumps(env)}], "isError": False}

    def card_windows(self):
        out = []
        for name, args in self.tool_calls:
            if name != "list_time_cards" or "fromDate" not in args:
                continue
            if (args["fromDate"], args["toDate"]) not in out:
                out.append((args["fromDate"], args["toDate"]))
        return out


# ── fixtures ──────────────────────────────────────────────────────────────────
ROLE = {"role": "admin"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    pc.cache_clear()
    ROLE["role"] = "admin"
    monkeypatch.setattr(main.profiles, "get_by_email",
                        lambda e: {"id": "u1", "email": e, "role": ROLE["role"], "status": "active"})
    monkeypatch.setattr(supabase_client, "verify_token", lambda a: ADMIN)
    main._profile_cache_clear()
    yield
    pc.cache_clear()


@pytest.fixture
def mcp(monkeypatch, tmp_path):
    """A fake Raken MCP server, the server set up for it, and an empty data folder. The Public API
    is NOT set up (no client id or secret), so only the MCP can be used."""
    f = FakeMcp()
    for name in ("RAKEN_CLIENT_ID", "RAKEN_CLIENT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RAKEN_REDIRECT_URI", REDIRECT)
    monkeypatch.setenv("RAKEN_TOKEN_KEY", KEY)
    monkeypatch.setenv("RAKEN_STATUS_TTL_S", "0")
    monkeypatch.setattr(raken, "TOKEN_FILE", tmp_path / "raken_signin.json")
    monkeypatch.setattr(raken_mcp, "TOKEN_FILE", tmp_path / "raken_mcp_signin.json")
    monkeypatch.setattr(raken_actuals, "STORE_FILE", tmp_path / "raken_actuals.json")
    monkeypatch.setattr(raken_mcp, "TRANSPORT", httpx.MockTransport(f.handle))
    f.slept = []
    monkeypatch.setattr(raken_mcp, "sleep", lambda s: f.slept.append(s))
    monkeypatch.setattr(raken, "sleep", lambda s: None)
    monkeypatch.setattr(raken_actuals, "now_utc",
                        lambda: dt.datetime(2026, 11, 18, 15, 5, tzinfo=dt.timezone.utc))
    raken.reset_for_tests()
    raken_mcp.reset_for_tests()
    raken_actuals.reset_for_tests()
    yield f
    raken.reset_for_tests()
    raken_mcp.reset_for_tests()
    raken_actuals.reset_for_tests()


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
def client():
    return TestClient(main.app, raise_server_exceptions=False)


def start(client):
    r = client.get("/api/raken/connect", params={"via": "mcp"})
    assert r.status_code == 200, r.text
    return r.json()["url"]


def connect(client, mcp):
    """The whole MCP sign-in, as the browser does it: start, the admin presses Allow on Raken's
    page, Raken sends the browser to the callback, the page hands the code and state over."""
    url = start(client)
    code = mcp.approve(url)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    back = client.get("/api/raken/callback", params={"code": code, "state": state},
                      headers={"authorization": ""}, follow_redirects=False)
    assert back.status_code == 303, back.text
    lq = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(back.headers["location"]).query))
    return client.post("/api/raken/callback", json={"code": lq["raken_code"],
                                                    "state": lq["raken_state"]})


def stored_refresh_token():
    blob = json.loads(raken_mcp.TOKEN_FILE.read_text(encoding="utf-8"))
    enc = blob.get("refresh_token")
    return Fernet(KEY.encode()).decrypt(enc.encode()).decode() if enc else None


def status(client):
    r = client.get("/api/raken/status")
    assert r.status_code == 200, r.text
    return r.json()


# ── sign-in ───────────────────────────────────────────────────────────────────
def test_connect_raken_sends_the_admin_to_the_mcp_allow_page_with_pkce(client, mcp):
    url = urllib.parse.urlsplit(start(client))
    q = dict(urllib.parse.parse_qsl(url.query))
    assert (url.scheme, url.netloc, url.path) == ("https", "mcp.rakenapp.com", "/authorize")
    assert q["response_type"] == "code"
    assert q["client_id"] in mcp.clients, "a client registered with Raken's MCP"
    assert mcp.clients[q["client_id"]]["redirect_uris"] == [REDIRECT]
    assert q["redirect_uri"] == REDIRECT
    assert q["code_challenge_method"] == "S256"
    assert len(q["code_challenge"]) == 43, "a SHA-256 challenge, never the verifier itself"
    assert q["resource"] == MCP
    assert "code_verifier" not in url.query


def test_the_sign_in_round_trip_stores_the_refresh_token_encrypted_and_says_who(client, mcp):
    assert status(client)["mcp"]["state"] == "not_connected"
    r = connect(client, mcp)
    assert r.status_code == 200, r.text
    assert "made-up-mcp-refresh" not in raken_mcp.TOKEN_FILE.read_text(encoding="utf-8")
    assert stored_refresh_token() in mcp.valid_refresh
    rpc = list(mcp.rpc)
    m = status(client)["mcp"]
    assert m["state"] == "connected"
    assert m["connected_by"] == ADMIN
    at = dt.datetime.fromisoformat(m["connected_at"])
    assert at.utcoffset() in (dt.timedelta(hours=-6), dt.timedelta(hours=-5)), "in Central"
    # The status line never calls Raken: the daily allowance is the company's.
    assert mcp.rpc == rpc


def other_calls(mcp):
    """Every tools/call but the one get_user_info the sign-in makes."""
    return [(n, a) for n, a in mcp.tool_calls if n != "get_user_info"]


# ── who Raken is signed in as (spec #875, user story 3) ───────────────────────
def test_the_connect_raken_line_names_the_raken_account(client, google, mcp):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    connect(client, mcp)
    m = status(client)["mcp"]
    assert m["signed_in_as"] == "Pat Example"
    assert [n for n, _a in mcp.tool_calls] == ["get_user_info"], "asked once, after the sign-in"
    # Never the user's or the company's uuid, on the line or in the stored sign-in.
    blob = raken_mcp.TOKEN_FILE.read_text(encoding="utf-8")
    for uuid in ("made-up-user-uuid", "made-up-company-uuid"):
        assert uuid not in json.dumps(status(client)) and uuid not in blob
    # Kept with the sign-in: a refresh, a GET and a restart never ask again.
    refresh(client)
    later_refresh(client, 30)
    client.get(URL)
    raken_mcp.reset_for_tests()
    assert status(client)["mcp"]["signed_in_as"] == "Pat Example"
    assert [n for n, _a in mcp.tool_calls].count("get_user_info") == 1


@pytest.mark.parametrize("user, shown", [
    ({"email": "pat.example@example.test", "firstName": "", "lastName": None,
      "sub": "made-up-user-uuid", "companyUuid": "made-up-company-uuid"}, "pat.example@example.test"),
    ({"email": "pat.example@example.test", "firstName": "Pat", "sub": "made-up-user-uuid"}, "Pat"),
    ({"sub": "made-up-user-uuid", "companyUuid": "made-up-company-uuid"}, None),
])
def test_without_a_name_the_line_shows_the_email_and_never_a_uuid(client, mcp, user, shown):
    mcp.user = user
    connect(client, mcp)
    assert status(client)["mcp"]["signed_in_as"] == shown


@pytest.mark.parametrize("how", ["error", "429", "garbage"])
def test_a_failed_get_user_info_never_blocks_the_sign_in_or_the_refresh(
        client, google, mcp, how):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    mcp.user_fails = how
    r = connect(client, mcp)
    assert r.status_code == 200, r.text
    m = status(client)["mcp"]
    assert m["state"] == "connected" and m["signed_in_as"] is None
    body = refresh(client)
    assert body["raken"]["state"] == "connected" and body["raken"]["source"] == "mcp"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8
    assert [n for n, _a in mcp.tool_calls].count("get_user_info") == 1, "never asked again"


def test_signing_in_again_replaces_the_name_and_a_failed_ask_leaves_none(client, mcp):
    connect(client, mcp)
    assert status(client)["mcp"]["signed_in_as"] == "Pat Example"
    mcp.user = dict(mcp.user, firstName="Sam", lastName="Sample")
    connect(client, mcp)
    assert status(client)["mcp"]["signed_in_as"] == "Sam Sample"
    mcp.user_fails = "error"
    connect(client, mcp)
    assert status(client)["mcp"]["signed_in_as"] is None, "never the last account's name"


def test_get_user_info_is_the_only_tool_added_to_the_read_only_list():
    assert raken_mcp.READ_TOOLS == frozenset({"list_projects", "get_project", "list_time_cards",
                                              "list_work_logs", "get_user_info"})


def test_a_state_from_another_admin_or_tampered_is_refused_and_nothing_is_exchanged(
        client, mcp, monkeypatch):
    url = start(client)
    code = mcp.approve(url)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["state"]
    r = client.post("/api/raken/callback", json={"code": code, "state": state + "x"})
    assert r.status_code == 400
    monkeypatch.setattr(supabase_client, "verify_token", lambda a: "other-admin@wetreadwell.com")
    r = client.post("/api/raken/callback", json={"code": code, "state": state})
    assert r.status_code == 400
    assert mcp.token_forms == []
    assert not stored_refresh_token_exists()


def stored_refresh_token_exists():
    if not raken_mcp.TOKEN_FILE.exists():
        return False
    return bool(json.loads(raken_mcp.TOKEN_FILE.read_text(encoding="utf-8")).get("refresh_token"))


def test_a_member_cannot_connect_raken(client, mcp):
    ROLE["role"] = "user"
    assert client.get("/api/raken/connect", params={"via": "mcp"}).status_code == 403
    assert mcp.requests == []


# ── renewal ───────────────────────────────────────────────────────────────────
def test_every_renewal_saves_the_rotated_refresh_token_before_its_access_token_is_used(client, mcp):
    mcp.access_expires_in = 0            # every call needs a renewal
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    seen = []
    mcp.on_tool = lambda req: seen.append((req.headers["authorization"][7:], stored_refresh_token()))
    connect(client, mcp)
    for _ in range(3):
        raken_mcp.call_tool("list_projects", {"limit": 10})
    assert len(mcp.refresh_sent) == 4, "the sign-in's get_user_info, then three calls"
    assert len(set(mcp.refresh_sent)) == 4, "each renewal sent the newest refresh token once"
    for token, stored in seen:
        assert token.replace("access", "refresh") == stored
    assert all(f.get("resource") == MCP for f in mcp.token_forms)


def test_a_refused_refresh_token_means_an_admin_must_connect_again(client, mcp):
    mcp.access_expires_in = 0
    connect(client, mcp)
    mcp.valid_refresh.clear()            # revoked, or rotated elsewhere
    with pytest.raises(raken.SignInExpired):
        raken_mcp.call_tool("list_projects", {})
    m = status(client)["mcp"]
    assert m["state"] == "expired"
    assert m["message"] == "The sign-in to Raken's MCP has expired. An admin must sign in to it again."
    asked = len(mcp.token_forms)
    raken_mcp.reset_for_tests()          # a restart: still expired, and Raken is not asked again
    with pytest.raises(raken.SignInExpired):
        raken_mcp.call_tool("list_projects", {})
    assert len(mcp.token_forms) == asked
    assert connect(client, mcp).status_code == 200
    assert status(client)["mcp"]["state"] == "connected"


# ── the client ────────────────────────────────────────────────────────────────
def test_a_write_tool_is_refused_before_anything_is_sent(client, mcp):
    connect(client, mcp)
    sent = list(mcp.requests)
    for name in ("create_project", "update_project", "update_project_assignments",
                 "create_worker_employee", "update_employee", "list_projects ", ""):
        with pytest.raises(raken_mcp.ToolRefused):
            raken_mcp.call_tool(name, {})
    with pytest.raises(raken_mcp.ToolRefused):
        raken_mcp.list_all("create_project", {})
    assert mcp.requests == sent, "nothing was sent for a refused tool"
    assert other_calls(mcp) == []


def test_a_read_tool_opens_a_session_and_reads_json_or_an_sse_stream(client, mcp):
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    connect(client, mcp)
    got = raken_mcp.call_tool("list_projects", {"limit": 10})
    assert got["collection"][0]["number"] == "26.501"
    assert mcp.rpc[:3] == ["initialize", "notifications/initialized", "tools/call"]
    mcp.sse = True
    got = raken_mcp.call_tool("list_projects", {"limit": 10})
    assert got["collection"][0]["uuid"] == "r-1"
    assert mcp.rpc.count("initialize") == 1, "the session is kept"


def test_an_unknown_session_starts_a_new_one_once(client, mcp):
    connect(client, mcp)
    raken_mcp.call_tool("list_projects", {})
    mcp.sessions.clear()                 # Raken forgot the session
    raken_mcp.call_tool("list_projects", {})
    assert mcp.rpc.count("initialize") == 2


def test_calls_run_one_at_a_time_with_a_pause(client, mcp):
    mcp.projects = [project("r-%d" % i, "26.%03d" % i, "Example %d" % i) for i in range(5)]
    connect(client, mcp)
    threads = [threading.Thread(target=raken_mcp.call_tool, args=("list_projects", {}))
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert mcp.max_in_flight == 1
    assert mcp.slept and all(0 < s <= raken_mcp.CALL_PAUSE_S for s in mcp.slept)


@pytest.mark.parametrize("how", ["http", "tool"])
def test_a_rate_limit_answer_stops_at_once_and_is_never_retried(client, mcp, how):
    connect(client, mcp)
    if how == "http":
        mcp.http_429 = 5
    else:
        mcp.tool_error = "429 Too Many Requests: made-up rate limit hit"
    with pytest.raises(raken.RakenError) as e:
        raken_mcp.call_tool("list_projects", {})
    assert e.value.status == 429 and e.value.message == raken.RATE_LIMITED_MESSAGE
    assert len(other_calls(mcp)) == 1, "never retried"


@pytest.mark.parametrize("how", ["http", "tool"])
def test_a_used_up_daily_allowance_says_try_again_tomorrow(client, mcp, how):
    connect(client, mcp)
    text = "Made-up: your daily allowance of tool calls is used up; it resets at 00:00 UTC"
    if how == "http":
        mcp.http_429, mcp.http_429_text = 1, text
    else:
        mcp.tool_error = text
    with pytest.raises(raken.RakenError) as e:
        raken_mcp.call_tool("list_projects", {})
    assert e.value.message == raken.QUOTA_MESSAGE
    assert len(other_calls(mcp)) == 1


# ── the day's call count and budget (#928) ────────────────────────────────────
BUDGET_LINE = "Raken calls for today are used up. Project Analytics reads Raken again tomorrow."


def test_every_tool_call_adds_to_the_days_raken_count(client, mcp, monkeypatch):
    monkeypatch.setattr(raken, "utc_today", lambda: "2026-12-09")
    connect(client, mcp)                                # its get_user_info is one tools/call
    raken_mcp.call_tool("list_projects", {})
    raken_mcp.call_tool("list_projects", {})
    s = status(client)
    assert (s["calls_today"], s["call_budget"]) == (3, 3000), "initialize and tokens do not count"
    raken_mcp.reset_for_tests()
    raken.reset_for_tests()                             # a restart keeps the day's count
    assert status(client)["calls_today"] == 3


def test_at_the_budget_no_tool_call_is_sent(client, mcp, monkeypatch):
    monkeypatch.setattr(raken, "utc_today", lambda: "2026-12-09")
    monkeypatch.setenv("RAKEN_DAILY_CALL_BUDGET", "2")
    connect(client, mcp)
    raken_mcp.call_tool("list_projects", {})
    sent = list(mcp.requests)
    with pytest.raises(raken.RakenError) as e:
        raken_mcp.call_tool("list_projects", {})
    assert e.value.message == BUDGET_LINE and e.value.status == 429
    assert mcp.requests == sent, "nothing was sent past the budget"


@pytest.mark.parametrize("how", ["http", "tool"])
def test_a_used_up_daily_allowance_spends_the_whole_day(client, mcp, monkeypatch, how):
    monkeypatch.setattr(raken, "utc_today", lambda: "2026-12-09")
    connect(client, mcp)
    text = "Made-up: your daily allowance of tool calls is used up; it resets at 00:00 UTC"
    if how == "http":
        mcp.http_429, mcp.http_429_text = 1, text
    else:
        mcp.tool_error = text
    with pytest.raises(raken.RakenError):
        raken_mcp.call_tool("list_projects", {})
    assert status(client)["calls_today"] == 3000
    mcp.tool_error = None
    with pytest.raises(raken.RakenError) as e:
        raken_mcp.call_tool("list_projects", {})
    assert e.value.message == BUDGET_LINE
    assert len(other_calls(mcp)) == 1


# ── Project Analytics reads Raken through the MCP ─────────────────────────────
# A five-day job running this week: Mon Nov 16 to Fri Nov 20, three people. Booked so far: Mon, Tue.
JOB = mob("j", "26.501, Example Clinic (3) (Pat)", "2026-11-16", "2026-11-20", "11")
LONG = mob("k", "26.520, Example Warehouse (2)", "2026-09-01", "2026-11-20")


def by_key(body):
    return {p["key"]: p for p in body["projects"]}


def refresh(client):
    r = client.post(REFRESH)
    assert r.status_code == 200, r.text
    return r.json()


def test_the_refresh_fills_days_crew_and_actual_hours_through_the_mcp(client, google, mcp):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic"),
                    project("r-2", "26.777", "Example Other")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-16", "w-2", 8),
                 card("r-1", "2026-11-17", "w-1", 8), card("r-1", "2026-11-17", "w-2", 8),
                 card("r-1", "2026-11-17", "w-3", 6.5, approved=False),
                 card("r-1", "2026-11-18", "w-1", 8)]          # today: never counted
    connect(client, mcp)
    body = refresh(client)
    r = by_key(body)["job:26.501"]["raken"]
    assert r["state"] == "linked"
    assert (r["days_booked"], r["days_clocked"]) == (2, 2)
    assert r["avg_on_site"] == 2.5, "2 people Monday, 3 Tuesday"
    assert r["actual_hours"] == 38.5
    assert body["raken"]["state"] == "connected"
    assert body["raken"]["source"] == "mcp"
    assert body["raken"]["as_of"] == "2026-11-18T09:05:00-06:00"
    # Only read tools were called, projects of both statuses; never a write tool.
    assert {n for n, _a in mcp.tool_calls} == {"get_user_info", "list_projects", "list_time_cards"}
    assert [n for n, _a in mcp.tool_calls].count("get_user_info") == 1, "the sign-in's, only"
    assert all(a.get("statuses") == ["ACTIVE", "INACTIVE"]
               for n, a in mcp.tool_calls if n == "list_projects")
    # A GET afterwards never calls Raken.
    calls = len(mcp.tool_calls)
    assert by_key(client.get(URL).json())["job:26.501"]["raken"]["actual_hours"] == 38.5
    assert len(mcp.tool_calls) == calls
    # The Connect Raken line says when Raken was last read, and through which.
    assert status(client)["last_read"] == {"as_of": "2026-11-18T09:05:00-06:00", "source": "mcp"}


def test_time_cards_are_read_in_pieces_of_at_most_31_days_and_every_page(client, google, mcp):
    google.events = [LONG]
    mcp.page_size = 3
    mcp.projects = [project("r-%d" % i, "26.%03d" % (600 + i), "Example %d" % i)
                    for i in range(7)] + [project("r-1", "26.520", "Example Warehouse")]
    mcp.cards = [card("r-1", "2026-09-01", "w-1", 8), card("r-1", "2026-10-01", "w-1", 8),
                 card("r-1", "2026-10-02", "w-1", 8)] + \
                [card("r-1", "2026-11-17", "w-%d" % i, 1) for i in range(5)]
    connect(client, mcp)
    r = by_key(refresh(client))["job:26.520"]["raken"]
    wins = mcp.card_windows()
    assert len(wins) >= 3
    assert wins[0][0] <= "2026-09-01" and wins[-1][1] == "2026-11-17"
    for (_a1, b1), (a2, _b2) in zip(wins, wins[1:]):
        assert dt.date.fromisoformat(a2) == dt.date.fromisoformat(b1) + dt.timedelta(days=1)
    for a, b in wins:
        assert (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days <= 30
    assert all("projectUuid" not in a for n, a in mcp.tool_calls if n == "list_time_cards")
    assert len([1 for n, a in mcp.tool_calls
                if n == "list_time_cards" and a["toDate"] == "2026-11-17"]) == 2, \
        "five cards on the last piece, pages of three: both pages read"
    assert r["actual_hours"] == 29 and r["days_clocked"] == 4
    assert mcp.max_in_flight == 1


def later_refresh(client, minutes):
    """A refresh `minutes` past the first one (Wednesday 09:05 Central), past the cooldown."""
    at = dt.datetime(2026, 11, 18, 15, 5, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)
    mp = pytest.MonkeyPatch()
    try:
        mp.setattr(raken_actuals, "now_utc", lambda: at)
        return refresh(client)
    finally:
        mp.undo()


def test_a_rate_limit_mid_read_keeps_the_last_good_numbers_and_says_so(client, google, mcp):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    connect(client, mcp)
    refresh(client)
    mcp.cards.append(card("r-1", "2026-11-17", "w-1", 8))
    before = len(mcp.tool_calls)

    def refuse_the_first_time_card_page(_req):
        if len(mcp.tool_calls) == before + 2:
            mcp.http_429 = 1
    mcp.on_tool = refuse_the_first_time_card_page
    body = later_refresh(client, 30)
    assert len(mcp.tool_calls) == before + 2, "stopped at the 429, never retried"
    r = by_key(body)["job:26.501"]["raken"]
    assert r["actual_hours"] == 8, "the last good read, never part of a new one"
    assert body["raken"]["stale"] is True
    assert body["raken"]["message"] == raken.RATE_LIMITED_MESSAGE


def test_a_later_refresh_asks_the_mcp_for_changed_and_deleted_cards_with_the_same_arguments(
        client, google, mcp):
    """#929: after a full read, the MCP's list_time_cards is asked what the Public API would be:
    changedSince/changedUntil, then deletedFrom/deletedTo, no fromDate/toDate."""
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    gone = card("r-1", "2026-11-17", "w-2", 8)
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8), gone]
    connect(client, mcp)
    assert by_key(refresh(client))["job:26.501"]["raken"]["actual_hours"] == 16
    mcp.cards.remove(gone)
    gone["deletedAt"] = None
    mcp.deleted.append(gone)
    mcp.cards.append(card("r-1", "2026-11-17", "w-1", 6))
    n = len(mcp.tool_calls)
    body = later_refresh(client, 60)
    asked = [{k: v for k, v in a.items() if k not in ("limit", "offset")}
             for name, a in mcp.tool_calls[n:] if name == "list_time_cards"]
    window = ("2026-11-18T05:50:00Z", "2026-11-18T16:05:00Z")
    assert asked == [dict(zip(("changedSince", "changedUntil"), window)),
                     dict(zip(("deletedFrom", "deletedTo"), window))]
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 14
    assert body["raken"]["source"] == "mcp"


def time_card_args(mcp, start):
    return [{k: v for k, v in a.items() if k not in ("limit", "offset")}
            for name, a in mcp.tool_calls[start:] if name == "list_time_cards"]


def test_after_connecting_the_mcp_again_the_next_read_is_full(client, google, mcp):
    """#929: the kept cards came from the last MCP sign-in, which may have been another Raken
    account; the read after a new one starts again with every date."""
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    connect(client, mcp)
    refresh(client)
    n = len(mcp.tool_calls)
    later_refresh(client, 60)
    assert time_card_args(mcp, n) and all("fromDate" not in a for a in time_card_args(mcp, n))
    assert raken_mcp.signin_id(), "the MCP sign-in's id, read from its file"
    connect(client, mcp)
    n = len(mcp.tool_calls)
    body = later_refresh(client, 120)
    asked = time_card_args(mcp, n)
    assert asked and all("fromDate" in a for a in asked), "a full read"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8


def test_a_used_up_daily_allowance_stops_the_refresh_and_says_try_tomorrow(client, google, mcp):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    connect(client, mcp)
    mcp.tool_error = "Made-up: daily allowance used up, resets at 00:00 UTC"
    body = refresh(client)
    assert len(other_calls(mcp)) == 1
    assert body["raken"]["message"] == raken.QUOTA_MESSAGE
    assert by_key(body)["job:26.501"]["raken"]["state"] == "unreachable"


def test_an_expired_mcp_sign_in_says_an_admin_must_connect_again(client, google, mcp):
    google.events = [JOB]
    mcp.access_expires_in = 0
    connect(client, mcp)
    mcp.valid_refresh.clear()
    refresh(client)
    body = client.get(URL).json()
    assert body["raken"]["state"] == "expired"
    assert body["raken"]["message"] == raken_mcp.EXPIRED_MESSAGE


@pytest.mark.parametrize("raken_number, linked", [
    ("G26.108", True), ("g26.108", True), (" G26.108 ", True), ("26.108", False), ("", False)])
def test_g_prefixed_numbers_link_and_blank_ones_never_do(client, google, mcp, raken_number, linked):
    google.events = [mob("g", "G26.108, Example Gym (2)", "2026-11-16", "2026-11-20", "10")]
    mcp.projects = [project("r-1", raken_number, "Example Gym"),
                    project("r-2", "", "Example Blank"), project("r-3", None, "Example None")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-2", "2026-11-16", "w-2", 8)]
    connect(client, mcp)
    body = refresh(client)
    r = by_key(body)["job:G26.108"]["raken"]
    if linked:
        assert r["state"] == "linked" and r["actual_hours"] == 8
    else:
        assert r["state"] == "not_linked" and r["reason"] == "no_raken_project"


def test_nothing_read_from_raken_reaches_the_log(client, google, mcp, caplog):
    caplog.set_level("DEBUG")
    google.events = [JOB]
    mcp.projects = [project("r-made-up-uuid-1", "26.501", "Example Clinic Secretname"),
                    project("r-made-up-uuid-3", "26.777", "Example Hidden Name")]
    mcp.cards = [card("r-made-up-uuid-3", "2026-11-16", "w-made-up-worker", 8)]
    mcp.user = dict(mcp.user, firstName="Secretfirst", email="secret.mail@example.test")
    connect(client, mcp)
    assert status(client)["mcp"]["signed_in_as"] == "Secretfirst Example"
    refresh(client)
    mcp.tool_error = "made-up tool error text Leakyword"
    with pytest.raises(raken.RakenError):
        raken_mcp.call_tool("list_projects", {})
    # The test client logs its own request addresses (logger "httpx2"); the app's lines are these.
    # The audit line's clock reading is out too: ":26.777..." in it is no leak.
    text = without_timestamps("\n".join(r.getMessage() for r in caplog.records if r.name != "httpx2"))
    assert "raken mcp: connected" in text
    for leak in ("Secretname", "Hidden Name", "26.777", "r-made-up-uuid", "w-made-up-worker",
                 "made-up-mcp-access", "made-up-mcp-refresh", "made-up-mcp-code", "Leakyword",
                 "made-up-session", "Secretfirst", "secret.mail", "made-up-user-uuid",
                 "made-up-company-uuid"):
        assert leak not in text, leak


# ── Public API first, the MCP otherwise ───────────────────────────────────────
@pytest.fixture
def public(monkeypatch, mcp):
    """Raken's Public API set up and signed in too (test_raken_actuals' fake)."""
    from test_raken_actuals import CLIENT_ID, CLIENT_SECRET, SEED_REFRESH
    f = FakeRaken()
    f.data_calls = []                   # every Public API data call, refused ones included
    f.answer_status = None              # answer every data call with this bare HTTP status

    def handle(request):
        if request.url.host == "developer.rakenapp.com":
            f.data_calls.append(request.url.path)
            if f.answer_status is not None:
                return httpx.Response(f.answer_status, json={"message": "made-up failure"})
        return f.handle(request)
    monkeypatch.setenv("RAKEN_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("RAKEN_CLIENT_SECRET", CLIENT_SECRET)
    monkeypatch.setattr(raken, "TRANSPORT", httpx.MockTransport(handle))
    raken._write_file(SEED_REFRESH)
    return f


def test_the_public_api_is_used_when_it_answers_and_the_mcp_is_not_asked(
        client, google, mcp, public):
    google.events = [JOB]
    public.projects = [project("r-1", "26.501", "Example Clinic")]
    public.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    connect(client, mcp)
    body = refresh(client)
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8
    assert body["raken"]["source"] == "public_api"
    assert other_calls(mcp) == []


def test_the_mcp_is_used_when_the_public_api_is_not_turned_on(client, google, mcp, public):
    google.events = [JOB]
    public.refuse = {"code": "API_KEY_NOT_FOUND", "message": "made-up not provisioned"}
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8)]
    connect(client, mcp)
    body = refresh(client)
    p = by_key(body)["job:26.501"]
    assert p["raken"]["state"] == "linked" and p["raken"]["actual_hours"] == 16
    assert body["raken"]["source"] == "mcp"
    assert public.data_calls == ["/api/projects"], "the Public API was asked once, first"
    # #881: Budgeted hours come from Treadwell's estimates whichever way Raken is read; this job
    # has no estimate, so its budget is none, which never withholds On plan.
    assert p["raken"]["budget"] == "none"
    assert p["statuses"] == ["on_plan"], "a job with no estimate is never kept off On plan"


def test_without_the_mcp_the_public_api_refusal_still_says_raken_must_turn_it_on(
        client, google, mcp, public):
    google.events = [JOB]
    public.refuse = {"code": "API_KEY_NOT_FOUND"}
    body = refresh(client)
    assert body["raken"]["state"] == "not_provisioned"
    assert mcp.requests == []


@pytest.mark.parametrize("how", ["down", 500, 503])
def test_the_mcp_is_used_when_the_public_api_cannot_be_reached(client, google, mcp, public, how):
    """Public API first when it answers, the MCP otherwise: a Public API that is down or answers
    5xx is not an answer."""
    google.events = [JOB]
    if how == "down":
        public.down = True
    else:
        public.answer_status = how
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    connect(client, mcp)
    body = refresh(client)
    assert body["raken"]["source"] == "mcp"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8


def test_a_read_through_the_other_source_starts_again_with_a_full_read(
        client, google, mcp, public):
    """#929: the MCP is its own sign-in, perhaps another Raken account, so the cards the Public API
    read are never topped up through the MCP with a changed read, nor the other way round."""
    google.events = [JOB]
    public.projects = [project("r-1", "26.501", "Example Clinic")]
    public.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    mcp.projects = list(public.projects)
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8)]
    connect(client, mcp)
    assert refresh(client)["raken"]["source"] == "public_api"
    public.down = True                                  # the Public API cannot be reached
    n = len(mcp.tool_calls)
    body = later_refresh(client, 60)
    assert body["raken"]["source"] == "mcp"
    asked = time_card_args(mcp, n)
    assert asked and all("fromDate" in a for a in asked), "a full read through the MCP"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 16
    public.down = False                                 # and back to the Public API
    n = len(public.card_params)
    body = later_refresh(client, 120)
    assert body["raken"]["source"] == "public_api"
    asked = public.card_params[n:]
    assert asked and all("fromDate" in q for q in asked), "a full read through the Public API"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8


def test_a_rate_limited_public_api_never_falls_back_to_the_mcp(client, google, mcp, public):
    """Raken's rate limit is the whole company's: a 429 stops the refresh, whichever way."""
    google.events = [JOB]
    public.answer_status = 429
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    connect(client, mcp)
    body = refresh(client)
    assert body["raken"]["message"] == raken.RATE_LIMITED_MESSAGE
    assert other_calls(mcp) == []


def test_an_expired_mcp_sign_in_is_shown_when_the_public_api_is_not_turned_on(
        client, google, mcp, public):
    """Staging's setup: the Public API is signed in but Raken has not turned it on, so the MCP is
    what is read. When the MCP sign-in expires, everyone's page says so, not "connected"."""
    google.events = [JOB]
    public.refuse = {"code": "API_KEY_NOT_FOUND", "message": "made-up not provisioned"}
    mcp.access_expires_in = 0
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    connect(client, mcp)
    assert refresh(client)["raken"]["source"] == "mcp"
    mcp.valid_refresh.clear()            # the MCP sign-in is refused at its next renewal
    later_refresh(client, 30)
    body = client.get(URL).json()
    assert body["raken"]["state"] == "expired"
    assert body["raken"]["message"] == raken_mcp.EXPIRED_MESSAGE
    assert connect(client, mcp).status_code == 200
    assert client.get(URL).json()["raken"]["state"] == "connected"


def test_an_mcp_sign_in_that_expires_before_the_first_read_is_shown_too(
        client, google, mcp, public):
    google.events = [JOB]
    public.refuse = {"code": "API_KEY_NOT_FOUND"}
    mcp.access_expires_in = 0
    connect(client, mcp)
    mcp.valid_refresh.clear()
    refresh(client)
    body = client.get(URL).json()
    assert body["raken"]["state"] == "expired"
    assert body["raken"]["message"] == raken_mcp.EXPIRED_MESSAGE


def test_once_raken_turns_the_public_api_on_it_is_read_though_the_mcp_sign_in_expired(
        client, google, mcp, public):
    """"Nobody has to change anything" (#875): with the MCP sign-in expired, a refresh still asks
    the Public API, and once Raken turns it on the page reads it with no new Connect Raken. While
    it is still off, the page keeps saying the MCP sign-in expired, never that Raken must turn the
    Public API on."""
    google.events = [JOB]
    public.refuse = {"code": "API_KEY_NOT_FOUND"}
    mcp.access_expires_in = 0
    connect(client, mcp)
    mcp.valid_refresh.clear()
    refresh(client)
    body = later_refresh(client, 30)
    assert body["raken"]["state"] == "expired"
    assert body["raken"]["message"] == raken_mcp.EXPIRED_MESSAGE
    assert public.data_calls == ["/api/projects", "/api/projects"], "asked once per refresh"
    public.refuse = None                 # Raken turns the Public API on
    public.projects = [project("r-1", "26.501", "Example Clinic")]
    public.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    body = later_refresh(client, 60)
    assert body["raken"]["state"] == "connected" and body["raken"]["source"] == "public_api"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8


def test_an_expired_mcp_sign_in_holds_the_next_press_while_the_public_api_is_off(
        client, google, mcp, public):
    """With the MCP sign-in expired and the Public API last found off, a press still asks the
    Public API (#875), so the failure holds the next press for the cooldown (#928): each one would
    spend a call on the same "not turned on" answer."""
    google.events = [JOB]
    public.refuse = {"code": "API_KEY_NOT_FOUND"}
    mcp.access_expires_in = 0
    connect(client, mcp)
    mcp.valid_refresh.clear()
    refresh(client)
    assert public.data_calls == ["/api/projects"]
    cooldown = raken_actuals.REFRESH_COOLDOWN_S // 60
    body = later_refresh(client, cooldown - 1)
    assert public.data_calls == ["/api/projects"], "the Public API was asked inside the cooldown"
    assert body["raken"]["state"] == "expired"
    later_refresh(client, cooldown + 1)
    assert public.data_calls == ["/api/projects", "/api/projects"]


def test_while_the_public_api_answers_an_expired_mcp_sign_in_does_not_hide_the_numbers(
        client, google, mcp, public):
    google.events = [JOB]
    public.projects = [project("r-1", "26.501", "Example Clinic")]
    public.cards = [card("r-1", "2026-11-16", "w-1", 8)]
    mcp.access_expires_in = 0
    connect(client, mcp)
    mcp.valid_refresh.clear()
    with pytest.raises(raken.SignInExpired):
        raken_mcp.call_tool("list_projects", {})
    body = refresh(client)
    assert body["raken"]["state"] == "connected" and body["raken"]["source"] == "public_api"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8


def test_a_server_without_sessions_is_initialized_once_and_told_the_protocol_version(client, mcp):
    """Sessions are optional in MCP: a server that hands back no session id is initialized once,
    not before every call, and every request after initialize names the protocol version."""
    mcp.stateless = True
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    connect(client, mcp)
    for _ in range(3):
        raken_mcp.call_tool("list_projects", {})
    assert mcp.rpc == ["initialize", "notifications/initialized"] + ["tools/call"] * 4
    assert all(sid is None for _m, sid, _v in mcp.mcp_headers), "no session id is made up"
    assert [v for m, _s, v in mcp.mcp_headers if m != "initialize"] == \
        [raken_mcp.PROTOCOL_VERSION] * 5


def test_a_session_id_and_the_protocol_version_go_on_every_request_after_initialize(client, mcp):
    connect(client, mcp)
    raken_mcp.call_tool("list_projects", {})
    raken_mcp.call_tool("list_projects", {})
    after = [(s, v) for m, s, v in mcp.mcp_headers if m != "initialize"]
    assert len(after) == 4, "initialized, the sign-in's get_user_info, then two calls"
    assert all(s and s.startswith("made-up-session-") for s, _v in after)
    assert all(v == raken_mcp.PROTOCOL_VERSION for _s, v in after)


def test_pressing_connect_again_leaves_the_stored_sign_in_alone(client, mcp, monkeypatch):
    connect(client, mcp)
    before = raken_mcp.TOKEN_FILE.read_bytes()
    writes = []
    real = raken_mcp._write_file
    monkeypatch.setattr(raken_mcp, "_write_file", lambda d: (writes.append(1), real(d))[1])
    start(client)
    assert writes == [], "nothing changed, so nothing is written"
    assert raken_mcp.TOKEN_FILE.read_bytes() == before


def test_connect_never_writes_back_a_refresh_token_a_renewal_has_just_replaced(
        client, mcp, monkeypatch):
    """Connect Raken registers again when the redirect address changed. A renewal that rotates the
    refresh token meanwhile must not be undone, or the next renewal would be refused."""
    mcp.access_expires_in = 0
    connect(client, mcp)
    real = raken_mcp._register

    def register_while_a_renewal_runs(endpoints, redirect):
        raken_mcp.call_tool("list_projects", {})          # renews: the refresh token rotates
        return real(endpoints, redirect)
    monkeypatch.setattr(raken_mcp, "_register", register_while_a_renewal_runs)
    monkeypatch.setenv("RAKEN_REDIRECT_URI", "https://tool.example.test/api/raken/callback-2")
    start(client)
    assert stored_refresh_token() in mcp.valid_refresh
    blob = json.loads(raken_mcp.TOKEN_FILE.read_text(encoding="utf-8"))
    assert blob["client"]["redirect_uri"] == "https://tool.example.test/api/raken/callback-2"


def test_a_listing_that_stops_short_of_its_total_is_never_taken_as_whole(
        client, google, mcp, public):
    """A page without nextOffset ends the paging, but when the envelope's totalElements says more
    records exist, the listing is partial: never a complete read, through either way in."""
    mcp.page_size, mcp.drop_next = 2, True
    mcp.projects = [project("r-%d" % i, "26.%03d" % (700 + i), "Example %d" % i) for i in range(5)]
    connect(client, mcp)
    with pytest.raises(raken.RakenError):
        raken_mcp.list_all("list_projects", {}, whole=True)
    public.page_size, public.projects_next = 2, ""
    public.projects = list(mcp.projects)
    with pytest.raises(raken.RakenError):
        raken.list_all("/projects", {}, whole=True)
    # Nothing short is kept: the page shows no numbers from it.
    google.events = [JOB]
    public.refuse = {"code": "API_KEY_NOT_FOUND"}
    body = refresh(client)
    assert body["raken"]["state"] == "unreachable" and body["raken"]["as_of"] is None


def test_a_listing_that_reaches_its_total_is_whole(client, mcp):
    mcp.page_size = 2
    mcp.projects = [project("r-%d" % i, "26.%03d" % (700 + i), "Example %d" % i) for i in range(5)]
    connect(client, mcp)
    assert len(raken_mcp.list_all("list_projects", {}, whole=True)) == 5


@pytest.mark.parametrize("text, kind", [
    ("Made-up: your daily tool-call allowance is used up; it resets at 00:00 UTC", "quota"),
    ("Made-up: daily limit reached", "quota"),
    ("Made-up: 429 Too Many Requests", "rate"),
    ("Made-up: rate limit exceeded", "rate"),
    ("Made-up: limit must be between 1 and 100 for the daily report list", None),
    ("Made-up: fromDate is required", None),
])
def test_only_a_limit_answer_reads_as_a_limit(text, kind):
    assert raken_mcp._limit_kind(text) == kind


# ── projects list_projects leaves out (2026-12-04) ────────────────────────────
U1 = "0b0b0b0b-2222-4222-8222-000000000001"
U2 = "0b0b0b0b-2222-4222-8222-000000000002"
U3 = "0b0b0b0b-2222-4222-8222-000000000003"


def test_through_the_mcp_a_project_list_projects_leaves_out_is_named_by_get_project(
        client, google, mcp):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.999", "Example Elsewhere")]
    mcp.unlisted = [project(U1, "26.501", "Example Clinic"), project(U2, "G26.702", "Example Gym")]
    mcp.cards = [card(U1, "2026-11-16", "w-1", 8), card(U2, "2026-11-16", "w-2", 3),
                 card(U3, "2026-11-17", "w-3", 2)]                 # get_project cannot find it
    connect(client, mcp)
    body = refresh(client)
    r = by_key(body)["job:26.501"]["raken"]
    assert r["state"] == "linked" and r["actual_hours"] == 8
    assert {x["uuid"]: (x["name"], x["number"]) for x in body["raken_only"]} == {
        U2: ("Example Gym", "G26.702"), U3: (None, None)}
    asked = [a for n, a in mcp.tool_calls if n == "get_project"]
    assert asked == [{"projectUuid": U1}, {"projectUuid": U2}, {"projectUuid": U3}]
    assert mcp.max_in_flight == 1
    later_refresh(client, 24 * 60)
    assert [a for n, a in mcp.tool_calls if n == "get_project"] == asked + [{"projectUuid": U3}], \
        "named ones are kept with the read; only the one Raken could not name is asked again"


def test_through_the_mcp_a_rate_limited_lookup_is_never_retried_and_keeps_the_read(
        client, google, mcp):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    mcp.unlisted = [project(U1, "26.701", "Example One"), project(U2, "26.702", "Example Two")]
    mcp.get_fail = {U1: "429"}
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8),
                 card(U1, "2026-11-16", "w-1", 1), card(U2, "2026-11-16", "w-1", 2)]
    connect(client, mcp)
    body = refresh(client)
    assert [a for n, a in mcp.tool_calls if n == "get_project"] == [{"projectUuid": U1}]
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 8
    assert body["raken"]["stale"] is False
    assert {x["uuid"]: x["name"] for x in body["raken_only"]} == {U1: None, U2: None}


def test_through_the_mcp_a_wrapped_answer_names_the_project_and_an_empty_one_is_asked_again(
        client, google, mcp):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.999", "Example Elsewhere")]
    mcp.get_body = {U1: {"result": project(U1, "26.501", "Example Clinic")}, U2: {"result": {}}}
    mcp.cards = [card(U1, "2026-11-16", "w-1", 8), card(U2, "2026-11-16", "w-2", 3)]
    connect(client, mcp)
    body = refresh(client)
    assert by_key(body)["job:26.501"]["raken"]["state"] == "linked"
    assert {x["uuid"]: x["name"] for x in body["raken_only"]} == {U2: None}
    later_refresh(client, 24 * 60)
    assert [a["projectUuid"] for n, a in mcp.tool_calls if n == "get_project"] == [U1, U2, U2], \
        "the empty answer is not kept as named"


def test_no_message_from_an_mcp_sign_in_names_a_button():
    """"Connect Raken" signs in to the Public API wherever the server has one (2026-12-10), so a
    message the MCP's sign-in can raise never tells the admin to press it."""
    for m in (raken_mcp.EXPIRED_MESSAGE, raken_mcp.METADATA_MESSAGE, raken.BAD_STATE_MESSAGE,
              raken.CODE_REFUSED_MESSAGE, raken_mcp.McpSignInExpired().message):
        assert "Connect Raken" not in m, m
    assert raken_mcp.McpSignInExpired().message == raken_mcp.EXPIRED_MESSAGE
