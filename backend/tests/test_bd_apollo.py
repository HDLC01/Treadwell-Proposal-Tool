"""bd/apollo.py (#1145, spec #1144): the one way the tool calls Apollo.

Everything goes through the module's public functions with a fake Apollo behind an
httpx.MockTransport. The claims that cost something when they are wrong:

  * ONLY THE THREE ALLOWED CALLS are ever sent. Apollo spends credits and cannot cap a key.
  * ONLY the person's name, the company's name and the email pattern's domain are sent.
  * NOTHING SECRET OR PERSONAL reaches the log: no key, no name, no reply.

PUBLIC REPO: every key, id, person, company and number below is made up.
"""
from __future__ import annotations

import pathlib

import httpx
import pytest

from bd import apollo, config

REPO = pathlib.Path(__file__).resolve().parents[2]
KEY = "made-up-apollo-key-771"
SETTINGS = ("BD_APOLLO_ENABLED", "BD_APOLLO_API_KEY", "BD_APOLLO_WEEKLY_CREDITS",
            "BD_APOLLO_MONTHLY_CREDITS", "BD_APOLLO_TEAM_FLOOR")


# ── the settings are listed where the server is set up ───────────────────────────────────────────
def _text(name):
    return (REPO / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def test_the_prod_compose_file_lists_every_apollo_setting_and_leaves_it_off():
    text = _text("docker-compose.yml")
    assert "- BD_APOLLO_ENABLED=${BD_APOLLO_ENABLED:-off}\n" in text
    for name in SETTINGS[1:]:
        assert "- %s=${%s:-}\n" % (name, name) in text, name


def test_staging_compose_lists_them_with_apollo_off_unless_set_and_no_key():
    text = _text("docker-compose.staging.yml")
    assert "- BD_APOLLO_ENABLED=${BD_APOLLO_ENABLED:-off}\n" in text
    assert "- BD_APOLLO_API_KEY=\n" in text      # forced empty, over anything in .env.staging
    for name in SETTINGS[2:]:
        assert "- %s=${%s:-}\n" % (name, name) in text, name


# ── the fake Apollo ──────────────────────────────────────────────────────────────────────────────
class FakeApollo:
    """Answers each request with the next queued reply, then {} with a 200."""

    def __init__(self):
        self.seen = []        # every request that reached "Apollo"
        self.replies = []     # (status, json) or an exception to raise

    def handle(self, request):
        self.seen.append(request)
        reply = self.replies.pop(0) if self.replies else (200, {})
        if isinstance(reply, Exception):
            raise reply
        return httpx.Response(reply[0], json=reply[1])


@pytest.fixture
def fake(monkeypatch):
    f = FakeApollo()
    f.slept = []
    monkeypatch.setattr(config, "BD_APOLLO_API_KEY", KEY)
    monkeypatch.setattr(config, "BD_APOLLO_STAND_IN", "")
    monkeypatch.setattr(apollo, "TRANSPORT", httpx.MockTransport(f.handle))
    monkeypatch.setattr(apollo, "sleep", f.slept.append)
    monkeypatch.setattr(apollo, "monotonic", lambda: 1000.0)     # a clock that stands still
    apollo.reset_for_tests()
    yield f
    apollo.reset_for_tests()


DANA = {"name": "Dr. Dana Q. Quill Jr. (Dee)", "company_name": "Example Builders", "title": "Estimator",
        "city": "Sampleton", "email": "dana@example.test", "phone": "+15555550100"}
PATTERNS = [{"domain": "examplebuilders.test", "shape": "first.last", "count": 2},
            {"domain": "other.test", "shape": None, "count": 1}]


# ── only the allowed calls ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("method, path", [
    ("POST", "/mixed_people/search"), ("POST", "/organizations/enrich"), ("GET", "/people/match"),
    ("DELETE", "/people/match"), ("GET", "/usage_stats/credit_usage_stats"), ("POST", "/usage_stats/api_usage_stats"),
    ("GET", "/webhook_result/12/../../contacts"), ("GET", "/webhook_result/12?x=1"), ("GET", "/webhook_result/"),
    ("POST", "/webhook_result/12"), ("GET", None), ("POST", "/people/bulk_match"),
])
def test_a_call_that_is_not_on_the_allow_list_sends_nothing(fake, method, path):
    with pytest.raises(apollo.NotAllowed):
        apollo.request(method, path)
    assert fake.seen == []


@pytest.mark.parametrize("method, path", [
    ("POST", "/people/match"), ("GET", "/webhook_result/-9045486258674686251"),
    ("POST", "/usage_stats/credit_usage_stats"),
])
def test_the_three_allowed_calls_go_to_apollo_with_the_key_in_a_header(fake, method, path):
    apollo.request(method, path)
    (sent,) = fake.seen
    assert (sent.method, sent.url.host, sent.url.path) == (method, "api.apollo.io", "/api/v1" + path)
    assert sent.headers["x-api-key"] == KEY and KEY not in str(sent.url)


def test_with_no_key_nothing_is_sent(fake, monkeypatch):
    monkeypatch.setattr(config, "BD_APOLLO_API_KEY", "")
    with pytest.raises(apollo.ApolloError):
        apollo.credit_usage()
    assert fake.seen == []


# ── one at a time, a pause, a bounded 429, a timeout ─────────────────────────────────────────────
def test_two_calls_are_paused_between(fake):
    apollo.credit_usage()
    apollo.credit_usage()
    assert fake.slept == [apollo.CALL_PAUSE_S]


def test_calls_run_one_at_a_time(fake, monkeypatch):
    held = []
    monkeypatch.setattr(apollo, "TRANSPORT", httpx.MockTransport(
        lambda r: held.append(apollo._CALL_LOCK.locked()) or httpx.Response(200, json={})))
    apollo.credit_usage()
    assert held == [True]


def test_a_429_is_retried_twice_with_a_back_off(fake):
    fake.replies = [(429, {}), (429, {}), (200, {"ok": 1})]
    assert apollo.request("POST", "/people/match") == {"ok": 1}
    assert len(fake.seen) == 3
    assert [s for s in fake.slept if s in apollo.BACKOFF_S] == list(apollo.BACKOFF_S)


def test_a_429_that_persists_stops_after_two_retries(fake):
    fake.replies = [(429, {})] * 9
    with pytest.raises(apollo.ApolloError) as e:
        apollo.request("POST", "/people/match")
    assert e.value.status == 429 and len(fake.seen) == 3


def test_a_slow_apollo_times_out_and_is_not_asked_again(fake):
    fake.replies = [httpx.ReadTimeout("slow")]
    with pytest.raises(apollo.ApolloError) as e:
        apollo.request("POST", "/people/match")
    assert e.value.status is None and len(fake.seen) == 1
    limits = fake.seen[0].extensions["timeout"]
    assert limits["connect"] == 5.0 and limits["read"] == 20.0


@pytest.mark.parametrize("status", [402, 403, 422, 500])
def test_any_other_refusal_carries_its_status_for_the_caller_to_read(fake, status):
    fake.replies = [(status, {"error": "made-up"})]
    with pytest.raises(apollo.ApolloError) as e:
        apollo.request("POST", "/people/match")
    assert e.value.status == status and len(fake.seen) == 1


# ── what is sent ─────────────────────────────────────────────────────────────────────────────────
def test_only_the_name_the_company_and_the_pattern_domain_are_sent(fake):
    apollo.match(apollo.match_request(DANA, PATTERNS))
    (sent,) = fake.seen
    assert dict(sent.url.params) == {"first_name": "Dana", "last_name": "Quill", "organization_name":
                                     "Example Builders", "domain": "examplebuilders.test",
                                     "reveal_personal_emails": "false"}
    assert sent.content == b""


def test_with_no_company_email_pattern_no_domain_is_sent():
    assert apollo.match_request(DANA) == {"first_name": "Dana", "last_name": "Quill",
                                          "organization_name": "Example Builders", "reveal_personal_emails": False}


def test_a_mobile_is_asked_for_only_on_a_phone_lookup():
    assert "reveal_phone_number" not in apollo.match_request(DANA, PATTERNS)
    asked = apollo.match_request(DANA, PATTERNS, phone=True)
    assert asked["reveal_phone_number"] is True and asked["poll_only"] is True and "webhook_url" not in asked
    assert asked["reveal_personal_emails"] is False


@pytest.mark.parametrize("name, first, last", [
    ("Ana Maria de la Cruz", "Ana", "Maria de la Cruz"), ("Cher", "Cher", None), ("Sam O'Neil, PE", "Sam", "O'Neil"),
    ("Dana Quill, P.E.", "Dana", "Quill"), ("Dana Quill, LEED AP", "Dana", "Quill"),
    ("Dana Quill PE, LEED AP BD+C", "Dana", "Quill"), ("Dana Quill, Ph.D.", "Dana", "Quill"),
    ("Md Rahman", "Md", "Rahman"), ("Md. Rahman, M.D.", "Md.", "Rahman"), ("Ap Example", "Ap", "Example"),
    ("Dana \u201cDee\u201d Quill", "Dana", "Quill"), ("Dana \u2018Dee\u2019 Quill", "Dana", "Quill"),
    ("Dana 'Dee' Quill", "Dana", "Quill"), ("Sam O\u2019Neil", "Sam", "O\u2019Neil"), ("Mrs. Dana Quill III", "Dana", "Quill"),
])
def test_the_name_is_split_as_the_person_writes_it(name, first, last):
    out = apollo.match_request({"name": name, "company_name": "Example Builders"})
    assert (out.get("first_name"), out.get("last_name")) == (first, last)


# ── the reply shape ──────────────────────────────────────────────────────────────────────────────
MATCHED = {
    "request_id": 1039995589705121900, "request_id_str": "1039995589705121903",
    "phone_enrichment": {"status": "pending", "request_id": 5},
    "person": {"id": "made-up-person-1", "match_confidence": "high", "email": "Dana.Quill@Example.test",
               "email_status": "verified",
               "organization": {"name": "Acme Example", "primary_domain": "acme.test"},
               "contact": {"phone_numbers": [
                   {"raw_number": "+1 555-555-0164", "sanitized_number": "+15555550164", "type": "mobile",
                    "dnc_status": None}]}},
}


def test_a_match_is_read_into_one_plain_shape(fake):
    fake.replies = [(200, MATCHED)]
    assert apollo.match({"first_name": "Dana"}) == {
        "person_id": "made-up-person-1", "record_url": "https://app.apollo.io/#/people/made-up-person-1",
        "confidence": "high", "email": "dana.quill@example.test", "email_status": "verified",
        "phones": [{"number": "+15555550164", "type": "mobile", "do_not_call": False, "confidence": ""}],
        "employer_name": "Acme Example", "employer_domain": "acme.test",
        "request_id": "1039995589705121903"}


@pytest.mark.parametrize("body", [{}, {"person": None}, [], None])
def test_a_reply_that_matched_nobody_is_empty(body):
    got = apollo.read_match(body)
    assert got["person_id"] == got["record_url"] == got["email"] == got["request_id"] == ""
    assert got["phones"] == []


def test_the_current_job_names_the_employer_when_no_organization_is_given():
    got = apollo.read_match({"person": {"id": "p", "employment_history": [
        {"organization_name": "Old Example", "current": False},
        {"organization_name": "New Example", "current": True}]}})
    assert got["employer_name"] == "New Example"


def test_a_polled_phone_answer_is_read_the_same_way(fake):
    fake.replies = [(200, {"webhook_status": "skipped", "webhook_result": {"people": [{"phone_numbers": [
        {"sanitized_number": "+15555550165", "type_cd": "work_hq", "dnc_status_cd": "found",
         "confidence_cd": "High"}, {"raw_number": ""}]}]}})]
    assert apollo.phone_answer("-42") == {"pending": False, "phones": [
        {"number": "+15555550165", "type": "work_hq", "do_not_call": True, "confidence": "high"}]}


@pytest.mark.parametrize("reply, pending", [
    ((404, {"error_details": {"code": "WEBHOOK_RESULT.NOT_FOUND.RESULT_PENDING"}}), True),
    ((200, {"webhook_status": "in_progress", "webhook_result": None}), True),
    ((410, {"error_details": {"code": "WEBHOOK_RESULT.NOT_FOUND.REQUEST_ID_EXPIRED"}}), False),
])
def test_a_phone_still_on_its_way_or_gone_for_good(fake, reply, pending):
    fake.replies = [reply]
    assert apollo.phone_answer("42") == {"pending": pending, "phones": []}


@pytest.mark.parametrize("body", [{}, [], {"webhook_status": "made-up"}, {"webhook_result": None}])
def test_an_answer_that_does_not_say_it_is_finished_is_still_pending(fake, body):
    fake.replies = [(200, body)]
    assert apollo.phone_answer("42") == {"pending": True, "phones": []}


@pytest.mark.parametrize("status", ["success", "skipped", "failed"])
def test_a_finished_answer_with_no_phone_is_final(fake, status):
    fake.replies = [(200, {"webhook_status": status, "webhook_result": None})]
    assert apollo.phone_answer("42") == {"pending": False, "phones": []}


def test_a_poll_that_fails_any_other_way_raises(fake):
    fake.replies = [(500, {})]
    with pytest.raises(apollo.ApolloError):
        apollo.phone_answer("42")


def test_the_credit_usage_call_reads_the_team_balance(fake):
    fake.replies = [(200, {"credit_usage_stats": {"lead_credit": {"limit": 200, "consumed": 150, "left_over": 50}},
                           "current_credit_cycle": {"start_date": "2026-12-05", "end_date": "2027-01-05"}})]
    assert apollo.credit_usage() == {"limit": 200, "used": 150, "left": 50, "renews_on": "2027-01-05"}
    assert apollo.credit_usage() == {"limit": None, "used": None, "left": None, "renews_on": None}


# ── no secrets in the log ────────────────────────────────────────────────────────────────────────
def test_the_log_holds_no_key_no_name_and_no_reply(fake, caplog):
    caplog.set_level("DEBUG")
    fake.replies = [(200, MATCHED), (429, {}), (429, {}), (429, {}), (403, {"error": "SECRET-REPLY"}),
                    httpx.ConnectError("SECRET-REPLY " + KEY), (200, {})]
    params = apollo.match_request(DANA, PATTERNS, phone=True)
    apollo.match(params)
    errors = []
    for _ in range(3):
        with pytest.raises(apollo.ApolloError) as e:
            apollo.match(params)
        errors.append(str(e.value))
    apollo.phone_answer("1039995589705121903")
    with pytest.raises(apollo.NotAllowed):
        apollo.request("GET", "/people/Dana")
    everything = caplog.text + "\n".join(errors)
    for leak in (KEY, "Dana", "Quill", "Example", "example", "SECRET", "made-up-person", "1039995589705121903",
                 "555-555", "+1555"):
        assert leak not in everything, leak
    assert "answered 429" in caplog.text and "answered 403" in caplog.text


# ── the switches ─────────────────────────────────────────────────────────────────────────────────
ALL_ON = ("BD_APOLLO_ENABLED", "BD_FIND_EMAIL_ENABLED", "BD_NIGHTLY_SEARCH_ENABLED", "BD_ENABLED")


@pytest.mark.parametrize("off", [None, *ALL_ON, "BD_APOLLO_API_KEY"])
def test_apollo_is_on_only_with_every_switch_on_and_a_key(monkeypatch, off):
    for name in ALL_ON:
        monkeypatch.setattr(config, name, name != off)
    monkeypatch.setattr(config, "BD_APOLLO_API_KEY", "" if off == "BD_APOLLO_API_KEY" else KEY)
    assert apollo.enabled() is (off is None)
