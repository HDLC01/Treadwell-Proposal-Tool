"""The recorder's HTTP client against a throwaway server on 127.0.0.1: the two recorder routes, the
key in the Authorization header only, the CRM's error words, offline as its own error."""
from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from treadwell_recorder import api

KEY = "twrec_FAKEfakeFAKEfake0123456789"


class Handler(BaseHTTPRequestHandler):
    answers: dict = {}
    seen: list = []

    def log_message(self, *a):
        pass

    def _reply(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        Handler.seen.append({"method": self.command, "path": self.path, "headers": dict(self.headers), "body": raw})
        status, data = Handler.answers.get((self.command, self.path), (404, {"ok": False, "message": "Not Found"}))
        out = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = _reply
    do_POST = _reply


@pytest.fixture
def server():
    Handler.answers = {}
    Handler.seen = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    yield "http://127.0.0.1:%d" % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_the_poll_sends_the_key_as_a_bearer_and_reads_the_answer(server):
    answer = {"ok": True, "user": {"id": 1, "name": "Avery Quill"}, "call_intent": None}
    Handler.answers[("GET", "/api/bd/recorder/intent")] = (200, answer)
    assert api.CrmClient(server + "/", KEY).poll_intent() == answer
    h = Handler.seen[0]["headers"]
    assert h["Authorization"] == "Bearer " + KEY
    assert h["User-Agent"].startswith("TreadwellCallRecorder/")


# ── the computer's name on every check-in (#852) ─────────────────────────────────────────────────
def test_every_check_in_names_this_computer(server, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AVERY-PC")
    Handler.answers[("GET", "/api/bd/recorder/intent")] = (200, {"ok": True, "call_intent": None})
    Handler.answers[("POST", "/api/bd/recorder/calls")] = (200, {"ok": True, "result": "unmatched"})
    client = api.CrmClient(server, KEY)
    client.poll_intent()
    client.upload_call({"recorder_call_id": "x"})
    assert [h["headers"].get("X-Recorder-Computer") for h in Handler.seen] == ["AVERY-PC", "AVERY-PC"]
    assert "AVERY-PC" not in repr(client)


@pytest.mark.parametrize("raw", [None, "", "   ", "\x01\x02"])
def test_without_a_usable_name_no_name_is_sent_and_the_check_in_still_goes(server, monkeypatch, raw):
    if raw is None:
        monkeypatch.delenv("COMPUTERNAME", raising=False)
    else:
        monkeypatch.setenv("COMPUTERNAME", raw)
    Handler.answers[("GET", "/api/bd/recorder/intent")] = (200, {"ok": True, "call_intent": None})
    assert api.CrmClient(server, KEY).poll_intent() == {"ok": True, "call_intent": None}
    assert "X-Recorder-Computer" not in Handler.seen[0]["headers"]


@pytest.mark.parametrize("raw,name", [
    ("AVERY-PC", "AVERY-PC"),
    ("  AVERY-PC  ", "AVERY-PC"),
    ("x" * 64, "x" * 64),                                # the CRM's longest
    ("x" * 65, None),                                    # too long: not sent, the CRM keeps the last good name
    ("PC\r\nX-Other: 1", None),                          # no line break can reach a header
    ("Caf\u00e9\tPC", None),                             # not plain printable ASCII: not sent, never mangled
    ("B\u00dcRO-PC", None),                              # not sent as "BRO-PC"
    ("\x01", None), ("", None), (None, None), (42, None),
])
def test_the_name_is_cleaned_before_it_is_sent(raw, name):
    assert api.computer_name(raw) == name


def test_the_upload_posts_json_in_utf8(server):
    Handler.answers[("POST", "/api/bd/recorder/calls")] = (200, {"ok": True, "result": "unmatched"})
    body = {"recorder_call_id": "x", "segments": [{"speaker": "them", "text": "Señor Ruiz, café"}]}
    assert api.CrmClient(server, KEY).upload_call(body)["result"] == "unmatched"
    sent = Handler.seen[0]
    assert sent["headers"]["Content-Type"] == "application/json; charset=utf-8"
    assert json.loads(sent["body"].decode("utf-8")) == body


def test_the_crms_error_words_come_back_on_the_error(server):
    Handler.answers[("GET", "/api/bd/recorder/intent")] = (
        401, {"ok": False, "error": "unauthenticated", "message": "That recorder key is not valid."})
    with pytest.raises(api.ApiError) as err:
        api.CrmClient(server, KEY).poll_intent()
    assert err.value.status == 401
    assert err.value.message == "That recorder key is not valid."
    assert KEY not in str(err.value)


def test_field_errors_are_kept_in_the_message(server):
    Handler.answers[("POST", "/api/bd/recorder/calls")] = (
        400, {"ok": False, "error": "bad_request", "message": "Some fields need fixing.",
              "fields": {"ended_at": "That time is in the future. Check the computer's clock."}})
    with pytest.raises(api.ApiError) as err:
        api.CrmClient(server, KEY).upload_call({})
    assert "ended_at: That time is in the future" in err.value.message
    assert err.value.fields == {"ended_at": "That time is in the future. Check the computer's clock."}
    assert err.value.clock_ahead
    assert not err.value.never_taken                    # the same call is taken once the clock is right


def test_a_bad_field_other_than_the_time_is_never_taken(server):
    Handler.answers[("POST", "/api/bd/recorder/calls")] = (
        400, {"ok": False, "error": "bad_request", "message": "Some fields need fixing.",
              "fields": {"segments": "Use at most 2000 segments."}})
    with pytest.raises(api.ApiError) as err:
        api.CrmClient(server, KEY).upload_call({})
    assert not err.value.clock_ahead
    assert err.value.never_taken


def test_an_answer_that_is_not_json_is_an_error_that_can_be_retried(server):
    Handler.answers[("GET", "/api/bd/recorder/intent")] = (200, b"<html>Wi-Fi sign-in</html>")
    with pytest.raises(api.ApiError) as err:
        api.CrmClient(server, KEY).poll_intent()
    assert err.value.status == 502


def test_nobody_listening_is_offline():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(api.Offline):
        api.CrmClient("http://127.0.0.1:%d" % port, KEY, timeout=2).poll_intent()


def test_the_client_never_shows_its_key():
    client = api.CrmClient("https://crm.example.com", KEY)
    assert KEY not in repr(client)
    assert KEY not in str(vars(client).get("base_url"))


@pytest.mark.parametrize("url,ok", [
    ("https://crm.example.com", "https://crm.example.com"),
    ("https://crm.example.com/", "https://crm.example.com"),
    ("  https://crm.example.com/bd/ ", "https://crm.example.com"),
    ("http://127.0.0.1:8888", "http://127.0.0.1:8888"),
    ("http://localhost:8888/", "http://localhost:8888"),
])
def test_the_address_is_tidied(url, ok):
    assert api.base_url(url) == ok


@pytest.mark.parametrize("url", ["", "crm.example.com", "http://crm.example.com", "ftp://crm.example.com"])
def test_an_address_that_would_send_the_key_in_the_clear_is_refused(url):
    with pytest.raises(ValueError):
        api.base_url(url)
