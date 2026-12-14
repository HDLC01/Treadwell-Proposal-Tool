"""One Gmail connection per person (#956, spec #955), at the HTTP seam: the real app, Google faked.

The connection is the person's, found by their sign-in email, and shared by the BD CRM and the Gmail
button on a Project's Follow-up tab (Direct Projects, GC Projects):

    GET  /api/gmail              my connection, for the board
    POST /api/gmail/connect      -> Google, then BD's /api/bd/gmail/callback -> back to the board
    POST /api/gmail/disconnect

The board's routes take the tool's sign-in only: no BD role, no BD login, the BD switch on or off.
BD's own routes keep BD's role rules. Google is an httpx.MockTransport behind bd/gmail.py, as in
test_bd_gmail_api.py, whose fake and fixtures this file reuses.

The first block needs no database and runs anywhere. The rest needs BD's Postgres
(BD_TEST_DATABASE_URL): skipped locally without it, run by every CI shard. Everything is made up
(example.com addresses); the fixture seed's people are 1 Avery Quill (salesperson), 3 Casey Moret
(assistant), 7 Gale Ward (a turned-off salesperson).
"""
from __future__ import annotations

import base64
import json

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import main
import pipelines
from _bd_conftest import bd_token_headers
from bd import config as bd_config
from bd import db as bd_dbmod
from bd import gmail_drafts as gd
from test_bd_gmail_api import (CALLBACK, CODE, DANA_CALL, HEADERS, REFRESH, REPLY, FakeGoogle, claude,  # noqa: F401
                               come_back, google, ok, on, refused, save_url)

AVERY, CASEY = 1, 3
AVERY_EMAIL = "avery.quill@example.com"
CASEY_EMAIL = "casey.moret@example.com"
RILEY = "riley.park@example.com"           # signs in to the tool, has no BD login
STATUS, CONNECT, DISCONNECT = "/api/gmail", "/api/gmail/connect", "/api/gmail/disconnect"
BOARD = "/portal.html?open=prop-7c1e&sec=followup"
GC_BOARD = "/gc-projects.html?open=prop-9a40&sec=followup"


def board_with(result, page=BOARD):
    return page + "&gmail=" + result


# ── no database needed ───────────────────────────────────────────────────────────────────────────
@pytest.fixture
def tool_client():
    return TestClient(main.app, raise_server_exceptions=False)


@pytest.fixture
def no_bd_database(monkeypatch):
    attempts = []

    def refuse():
        attempts.append(1)
        raise AssertionError("a BD database connection was asked for")

    monkeypatch.setattr(bd_dbmod, "get_pool", refuse)
    return attempts


@pytest.fixture
def gmail_set_up(monkeypatch):
    monkeypatch.setattr(bd_config, "BD_GMAIL_CLIENT_ID", "cid.apps.example.com")
    monkeypatch.setattr(bd_config, "BD_GMAIL_CLIENT_SECRET", "client-secret-value")
    monkeypatch.setattr(bd_config, "BD_GMAIL_TOKEN_KEY", Fernet.generate_key().decode())


def test_the_board_pages_are_the_tools_own_two_boards():
    assert set(gd.BOARD_PAGES) == set(pipelines.BOARD_PAGE.values())


@pytest.mark.parametrize("value,want", [
    (BOARD, BOARD),
    (GC_BOARD, GC_BOARD),
    ("/portal.html?sec=followup&open=prop-7c1e", BOARD),                  # rebuilt in one order
    ("/portal.html?open=prop-7c1e&sec=followup&gmail=connected", BOARD),  # nothing else is kept
    ("/portal.html?open=prop-7c1e&sec=followup#chat", BOARD),
    ("/bd/contact.html?id=21", "/bd/contact.html?id=21"),                 # a BD page, as before
])
def test_connect_may_come_back_to_a_bd_page_or_a_projects_follow_up_tab(value, want):
    assert gd.clean_return_to(value) == want


@pytest.mark.parametrize("value", [
    "/portal.html",                                          # no open Project
    "/portal.html?open=prop-7c1e",                           # not the Follow-up tab
    "/portal.html?open=prop-7c1e&sec=chat",
    "/portal.html?open=a&open=b&sec=followup",
    "/portal.html?open=%3Cscript%3E&sec=followup",
    "/projects.html?open=prop-7c1e&sec=followup",            # not a board
    "/followups.html?open=prop-7c1e&sec=followup",
    "https://evil.example.com/portal.html?open=prop-7c1e&sec=followup",
    "//evil.example.com/portal.html?open=prop-7c1e&sec=followup",
], ids=["bare", "no_tab", "other_tab", "two", "markup", "projects", "followups", "absolute", "scheme_relative"])
def test_any_other_page_is_refused(value):
    assert gd.clean_return_to(value) is None


def test_a_server_with_no_bd_database_says_not_set_up_and_touches_nothing(tool_client, gmail_set_up,
                                                                           no_bd_database, monkeypatch):
    monkeypatch.setattr(bd_dbmod, "is_configured", lambda: False)
    got = ok(tool_client.get(STATUS))["gmail"]
    assert (got["available"], got["connected"], got["message"]) == (False, False, gd.OFF)
    assert refused(tool_client.post(CONNECT, json={"return_to": BOARD}, headers=HEADERS), 409, gd.OFF)
    assert ok(tool_client.post(DISCONNECT))["gmail"]["available"] is False
    assert no_bd_database == []


def test_a_server_with_no_gmail_settings_says_not_set_up(tool_client, no_bd_database, monkeypatch):
    monkeypatch.setattr(bd_config, "BD_GMAIL_CLIENT_ID", "")
    monkeypatch.setattr(bd_dbmod, "is_configured", lambda: True)
    assert ok(tool_client.get(STATUS))["gmail"]["message"] == gd.OFF
    assert no_bd_database == []


def test_the_boards_routes_need_the_tools_sign_in(tool_client, monkeypatch, real_verify_identity):
    import supabase_client

    monkeypatch.setattr(supabase_client, "verify_identity", real_verify_identity)
    for method, path in (("GET", STATUS), ("POST", CONNECT), ("POST", DISCONNECT)):
        r = tool_client.request(method, path, json={} if method == "POST" else None)
        assert r.status_code == 401 and r.json()["ok"] is False, (method, path, r.text)


@pytest.mark.parametrize("page", ["/bd/contact.html?id=21", "/projects.html?open=1&sec=followup", None])
def test_connect_from_the_board_comes_back_only_to_a_board(tool_client, gmail_set_up, no_bd_database, page):
    r = tool_client.post(CONNECT, json={"return_to": page}, headers=HEADERS)
    assert refused(r, 400, "Some fields need fixing.")["fields"] == {"return_to": gd.BAD_RETURN}


def test_googles_return_answers_with_the_bd_switch_off(tool_client, monkeypatch, no_bd_database):
    """Only the callback: every other BD route is still 503 "not turned on" with the switch off."""
    monkeypatch.setattr(bd_config, "BD_ENABLED", False)
    r = tool_client.get(CALLBACK, params={"state": "x", "code": "c"}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, "/bd/?gmail=off")
    r = tool_client.get("/api/bd/gmail", headers=bd_token_headers(AVERY_EMAIL))
    assert r.status_code == 503 and r.json()["message"] == "The BD CRM is not turned on."
    assert no_bd_database == []


def test_with_gmail_settings_gone_the_return_still_lands_on_the_board_it_left(tool_client, monkeypatch,
                                                                               no_bd_database):
    """"off" goes to the page the state names (only an allowed page), so the board can say it."""
    body = base64.urlsafe_b64encode(json.dumps({"r": BOARD}).encode()).decode().rstrip("=")
    r = tool_client.get(CALLBACK, params={"state": body + ".unsigned"}, follow_redirects=False)
    assert r.headers["location"] == board_with("off")
    body = base64.urlsafe_b64encode(json.dumps({"r": "https://evil.example.com/"}).encode()).decode().rstrip("=")
    r = tool_client.get(CALLBACK, params={"state": body + ".unsigned"}, follow_redirects=False)
    assert r.headers["location"] == "/bd/?gmail=off"


@pytest.mark.parametrize("page", [BOARD, GC_BOARD, "/bd/contact.html?id=21"])
def test_a_connect_that_ran_out_of_time_lands_back_on_the_page_it_left(tool_client, gmail_set_up, no_bd_database,
                                                                       monkeypatch, page):
    """Google's consent screen left open past the 10 minutes: the page Connect started from says it
    took too long, with the Project still open on its Follow-up tab."""
    started = 1_800_000_000
    state = gd.sign_state("nonce-1", RILEY, page, started + gd.STATE_TTL_S)
    monkeypatch.setattr(gd, "_now", lambda: started + gd.STATE_TTL_S + 1)
    r = tool_client.get(CALLBACK, params={"code": "c", "state": state}, follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (303, gd.with_result(page, "expired"))
    assert no_bd_database == [], "a state that ran out keeps and changes nothing"


def test_a_state_this_server_did_not_sign_says_expired_on_the_bd_crm_only(tool_client, gmail_set_up,
                                                                          no_bd_database, monkeypatch):
    """A made-up or altered state never picks the page: only one this server signed does."""
    started = 1_800_000_000
    good = gd.sign_state("nonce-1", RILEY, BOARD, started + gd.STATE_TTL_S)
    body = base64.urlsafe_b64encode(json.dumps({"n": "x", "m": RILEY, "r": GC_BOARD, "e": started + 60}).encode())
    forged = body.decode().rstrip("=") + "." + good.split(".")[1]
    monkeypatch.setattr(gd, "_now", lambda: started + gd.STATE_TTL_S + 1)
    for state in (forged, "x", ""):
        r = tool_client.get(CALLBACK, params={"code": "c", "state": state}, follow_redirects=False)
        assert r.headers["location"] == "/bd/?gmail=expired", state


# ── with BD's database ───────────────────────────────────────────────────────────────────────────
@pytest.fixture
def as_person(bd_client):
    """A client signed in to the TOOL as `email` (who may have no BD login at all)."""
    class Person:
        def __init__(self, email):
            self.headers = bd_token_headers(email)

        def get(self, path, **kw):
            return bd_client.get(path, headers=dict(self.headers, **kw.pop("headers", {})), **kw)

        def post(self, path, **kw):
            return bd_client.post(path, headers=dict(self.headers, **kw.pop("headers", {})), **kw)

    return Person


def board_connect(person, bd_client, page=BOARD, **callback):
    r = person.post(CONNECT, json={"return_to": page}, headers=HEADERS)
    q = dict(httpx.URL(ok(r)["url"]).params)
    r = come_back(bd_client, dict({"code": CODE, "state": q["state"]}, **callback))
    assert r.status_code == 303, r.text
    return q, r.headers["location"]


def row_of(bd_db, email):
    return bd_db.execute("select * from bd.gmail_connections where email = %s", (email,)).fetchone()


def test_a_bd_salesperson_who_connected_in_the_bd_crm_shows_connected_on_the_board(on, bd_as_user, bd_client,
                                                                                   as_person):
    avery = bd_as_user(AVERY)
    q = dict(httpx.URL(ok(avery.post("/api/bd/gmail/connect", json={"return_to": "/bd/"},
                                     headers=HEADERS))["url"]).params)
    assert come_back(bd_client, {"code": CODE, "state": q["state"]}).headers["location"] == "/bd/?gmail=connected"
    got = ok(as_person(AVERY_EMAIL).get(STATUS))["gmail"]
    assert (got["available"], got["connected"], got["email"], got["dropped"]) == (True, True, AVERY_EMAIL, False)


def test_a_person_with_no_bd_login_connects_from_a_board_and_the_bd_crm_sees_it(on, bd_client, bd_db, as_person):
    on["google"].email = RILEY
    riley = as_person(RILEY)
    got = ok(riley.get(STATUS))["gmail"]
    assert (got["connected"], got["message"]) == (False, gd.CONNECT_FIRST)
    q, landed = board_connect(riley, bd_client)
    assert q["login_hint"] == RILEY
    assert q["redirect_uri"] == "https://staging.proposals.example.com/api/bd/gmail/callback", "its address is kept"
    assert landed == board_with("connected")
    row = row_of(bd_db, RILEY)
    assert row["user_id"] is None and row["gmail_address"] == RILEY and REFRESH not in row["refresh_token_enc"]
    assert ok(riley.get(STATUS))["gmail"]["connected"] is True
    # The history line names the person by their sign-in email; they have no BD login.
    [ev] = bd_db.execute("select actor_id, data from bd.events where kind = 'gmail_connected'").fetchall()
    assert ev["actor_id"] is None and ev["data"]["email"] == RILEY
    # No BD login: BD's own routes still refuse them.
    assert riley.get("/api/bd/gmail").status_code == 403
    # Given a BD login later, the BD CRM finds the same connection by their email.
    bd_db.execute("insert into bd.users (email, name, role) values (%s, 'Riley Park', 'salesperson')", (RILEY,))
    got = ok(riley.get("/api/bd/gmail"))["gmail"]
    assert (got["connected"], got["email"]) == (True, RILEY)


def test_a_bd_assistant_who_connects_from_a_board_still_cannot_draft_in_the_bd_crm(on, bd_seeded, bd_client,
                                                                                  bd_as_user, bd_db, as_person):
    on["google"].email = CASEY_EMAIL
    casey = as_person(CASEY_EMAIL)
    _q, landed = board_connect(casey, bd_client, GC_BOARD)
    assert landed == board_with("connected", GC_BOARD)
    assert row_of(bd_db, CASEY_EMAIL)["user_id"] == CASEY, "their BD login is filled in too"
    assert ok(casey.get(STATUS))["gmail"]["connected"] is True
    for r in (bd_as_user(CASEY).post(save_url(DANA_CALL), json=REPLY), bd_as_user(CASEY).get("/api/bd/gmail")):
        assert refused(r, 403, "Your role can't do that.")


def test_connect_from_a_board_works_with_the_bd_switch_off(on, bd_client, bd_db, as_person, monkeypatch):
    monkeypatch.setattr(bd_config, "BD_ENABLED", False)
    on["google"].email = RILEY
    _q, landed = board_connect(as_person(RILEY), bd_client)
    assert landed == board_with("connected")
    assert ok(as_person(RILEY).get(STATUS))["gmail"]["connected"] is True
    got = ok(as_person(RILEY).post(DISCONNECT))["gmail"]
    assert got["connected"] is False and REFRESH in on["google"].revoked


def test_a_turned_off_bd_login_may_still_connect_from_a_board_but_not_from_a_bd_page(on, bd_seeded, bd_client,
                                                                                     bd_db, as_person):
    """Connect from a BD page keeps BD's checks; from a board, the tool's sign-in is the door."""
    gale = bd_db.execute("select email from bd.users where id = 7").fetchone()["email"]
    on["google"].email = gale
    _q, landed = board_connect(as_person(gale), bd_client)
    assert landed == board_with("connected")
    # From a BD page: BD's own Connect turns her away, and a Connect that names a BD page to come
    # back to (one started before her login was turned off) ends as not allowed, with nothing kept.
    r = as_person(gale).post("/api/bd/gmail/connect", json={"return_to": "/bd/"}, headers=HEADERS)
    assert r.status_code == 403 and "turned off" in r.json()["message"]
    ok(as_person(gale).post(DISCONNECT))
    url = gd.start_connect(gale, "/bd/contact.html?id=21", "https://staging.proposals.example.com" + CALLBACK)
    state = dict(httpx.URL(url).params)["state"]
    r = come_back(bd_client, {"code": CODE, "state": state})
    assert r.headers["location"] == "/bd/contact.html?id=21&gmail=not_allowed"
    assert row_of(bd_db, gale)["disconnected_at"] is not None, "the BD page did not connect her again"


def test_the_board_gets_every_result_googles_return_can_give(on, bd_client, bd_db, as_person):
    on["google"].email = RILEY
    riley = as_person(RILEY)
    assert board_connect(riley, bd_client, error="access_denied")[1] == board_with("denied")
    assert board_connect(riley, bd_client, error="server_error")[1] == board_with("failed")
    assert board_connect(riley, bd_client, code="4/someone-elses")[1] == board_with("failed")
    on["google"].scope = "openid email " + on["google"].scope.split()[2]
    assert board_connect(riley, bd_client)[1] == board_with("missing_permission")
    assert row_of(bd_db, RILEY) is None
    on["google"].scope = FakeGoogle().scope
    q, landed = board_connect(riley, bd_client)
    assert landed == board_with("connected")
    again = come_back(bd_client, {"code": CODE, "state": q["state"]})            # a used state
    assert again.headers["location"] == board_with("expired")


@pytest.mark.parametrize("trouble", [bd_dbmod.Busy, bd_dbmod.Unavailable])
def test_a_database_that_cannot_keep_the_connection_says_failed_on_the_board(on, bd_client, bd_db, as_person,
                                                                            monkeypatch, trouble):
    """Google said yes, then BD's database could not take the write: the board says it could not be
    connected, and the grant Google just issued is given back rather than left behind."""
    on["google"].email = RILEY
    exchange = gd.gmail.exchange_code
    real_connect = gd.db.connect
    after_google = []

    def exchanged(*a, **k):
        grant = exchange(*a, **k)
        after_google.append(1)
        return grant

    def connect(*a, **k):
        if after_google:
            raise trouble("made up for the test")
        return real_connect(*a, **k)

    monkeypatch.setattr(gd.gmail, "exchange_code", exchanged)
    monkeypatch.setattr(gd.db, "connect", connect)
    _q, landed = board_connect(as_person(RILEY), bd_client)
    assert landed == board_with("failed")
    monkeypatch.setattr(gd.db, "connect", real_connect)
    assert row_of(bd_db, RILEY) is None and REFRESH in on["google"].revoked


def test_wrong_account_is_still_refused_from_a_board(on, bd_client, bd_db, as_person):
    on["google"].email = "someone.else@example.com"
    _q, landed = board_connect(as_person(RILEY), bd_client)
    assert landed == board_with("wrong_account")
    assert row_of(bd_db, RILEY) is None and REFRESH in on["google"].revoked


def test_a_dropped_connection_reads_as_reconnect(on, bd_seeded, bd_as_user, bd_client, as_person):
    _q, landed = board_connect(as_person(AVERY_EMAIL), bd_client)
    assert landed == board_with("connected")
    on["google"].revoked.add(REFRESH)                       # Google dropped it
    refused(bd_as_user(AVERY).post(save_url(DANA_CALL), json=REPLY), 409, gd.ENDED)
    got = ok(as_person(AVERY_EMAIL).get(STATUS))["gmail"]
    assert (got["connected"], got["dropped"], got["message"]) == (False, True, gd.ENDED)


def test_disconnect_on_the_board_ends_it_in_the_bd_crm_too(on, bd_seeded, bd_as_user, bd_client, bd_db, as_person):
    board_connect(as_person(AVERY_EMAIL), bd_client)
    assert ok(bd_as_user(AVERY).get("/api/bd/gmail"))["gmail"]["connected"] is True
    got = ok(as_person(AVERY_EMAIL).post(DISCONNECT))["gmail"]
    assert (got["connected"], got["dropped"], got["message"]) == (False, False, gd.CONNECT_FIRST)
    assert ok(bd_as_user(AVERY).get("/api/bd/gmail"))["gmail"]["connected"] is False
    refused(bd_as_user(AVERY).post(save_url(DANA_CALL), json=REPLY), 409, gd.CONNECT_FIRST)
    [ev] = bd_db.execute("select actor_id, data from bd.events where kind = 'gmail_disconnected'").fetchall()
    assert ev["actor_id"] == AVERY and ev["data"]["email"] == AVERY_EMAIL


def test_disconnect_in_the_bd_crm_ends_it_on_the_board_too(on, bd_seeded, bd_as_user, bd_client, as_person):
    board_connect(as_person(AVERY_EMAIL), bd_client)
    ok(bd_as_user(AVERY).post("/api/bd/gmail/disconnect"))
    assert ok(as_person(AVERY_EMAIL).get(STATUS))["gmail"]["connected"] is False


def test_bd_admins_people_table_shows_a_connection_made_from_a_board(on, bd_seeded, bd_as_user, bd_client,
                                                                     as_person):
    board_connect(as_person(AVERY_EMAIL), bd_client)
    items = ok(bd_as_user(5).get("/api/bd/admin/users"))["items"]
    assert {u["id"]: u["gmail"] for u in items}[AVERY]["email"] == AVERY_EMAIL


def test_each_person_sees_and_ends_only_their_own(on, bd_seeded, bd_client, as_person):
    board_connect(as_person(AVERY_EMAIL), bd_client)
    assert ok(as_person(RILEY).get(STATUS))["gmail"]["connected"] is False
    ok(as_person(RILEY).post(DISCONNECT))
    assert ok(as_person(AVERY_EMAIL).get(STATUS))["gmail"]["connected"] is True


def test_a_database_behind_the_code_is_a_plain_503(on, bd_client, as_person, monkeypatch):
    from bd import ledger

    monkeypatch.setattr(ledger, "ledger_behind", lambda conn, *a, **k: True)
    r = as_person(RILEY).get(STATUS)
    assert r.status_code == 503 and r.json()["error"] == "unavailable"


def test_no_token_code_or_secret_reaches_a_log_or_an_answer_from_the_board(on, bd_client, as_person, caplog):
    import logging

    from test_bd_gmail_api import ACCESS

    caplog.set_level(logging.DEBUG)
    on["google"].email = RILEY
    riley = as_person(RILEY)
    _q, landed = board_connect(riley, bd_client)
    answers = [landed, riley.get(STATUS).text, riley.post(DISCONNECT).text]
    for s in (REFRESH, ACCESS, CODE, "client-secret-value", bd_config.BD_GMAIL_TOKEN_KEY):
        assert s not in caplog.text, s
        assert all(s not in a for a in answers), s
