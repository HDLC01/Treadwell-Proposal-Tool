"""The Call recorder's pages (#846) in a real Chromium, against the live app on the fixture seed:

  * a Call click on This Week and on the contact page records a call intent for the signed-in person
    and that contact, and the tel: link still dials (the page stays);
  * the Call button warns "Recorder is off: this call won't be recorded" while the person's recorder
    has not been seen, and stops warning once its poll has been heard; a person with no recorder key
    is never warned;
  * a recorded call (sent by a curl-shaped client with a recorder key, as the Windows recorder will)
    shows in the contact's History, its words under the Transcript toggle;
  * its call summary (#848, the worker run in this process with Claude faked) shows on top of the call,
    over the Transcript toggle, in the check box while the call waits for its check (#1096); on Accept the
    next step is set on a contact with none ahead, and under a person's own step ahead the AI's shows as a
    suggestion (tests/test_bd_e2e_call_check.py covers the check box itself);
  * the BD Admin page: the super admin makes a key and sees it once, and turns it off; a plain admin
    sees the list only.

The seed (backend/bd/ops/fixture_seed.py), its day pinned to Wed 2026-11-04: Avery Quill (salesperson,
1), Emery Stoll (admin), Frankie Oduya (super admin). 21 Dana Whitlow (913-555-0101, task 302 on
Avery's week), 23 Marisa Cole (816.555.0103). Everything is made up.
"""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.request

import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, require_playwright, reseed, run_sql
from bd import recorder

AVERY = "avery.quill@example.com"
EMERY = "emery.stoll@example.com"
FRANKIE = "frankie.oduya@example.com"
DANA, MARISA = 21, 23
DANA_TASK = 302
KEY = "twrec_" + "E2eTestKeyForAveryOnly0123456789abcdefABCD"
OFF = "Recorder is off: this call won't be recorded"


def call_times(seconds):
    """started_at and ended_at for a recorded call of `seconds` that the server never calls "in the future".

    The e2e server's now is the fixture day (BD_TODAY, Wed 2026-11-04) at the REAL Central time of day
    (bd/bizdate.py), so a call pinned at 00:05 was refused for the first minutes after midnight Central, which
    is 06:00 UTC, when CI runs. The call starts at the fixture day's first second and ends within the clock lead
    the server lets a recorder have (bd/routers/recorder.py CLOCK_AHEAD), so it is accepted at any hour, its
    day is still Today, and every call made this way has the same times, as before."""
    import datetime as dt

    from bd.ops.fixture_seed import FIXTURE_TODAY
    from bd.routers.recorder import CLOCK_AHEAD
    assert seconds <= CLOCK_AHEAD.total_seconds(), "a call this long would end in the future just after midnight"
    start = dt.datetime.fromisoformat(FIXTURE_TODAY + "T00:00:00-06:00")
    return {"started_at": start.isoformat(), "ended_at": (start + dt.timedelta(seconds=seconds)).isoformat()}


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, wait=None, clock=False):
        p = Page(b, base, DESKTOP, email=email)
        opened.append(p)
        if clock:                       # time still flows; the test may jump it ahead (run_for)
            p.page.clock.install()
        pg = p.open_signed_in(path)
        if wait:
            pg.locator(wait).first.wait_for(timeout=15000)
        return pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def http(base, method, path, body=None, headers=None):
    req = urllib.request.Request(base + path, method=method, headers=dict(headers or {}),
                                 data=json.dumps(body).encode() if body is not None else None)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def add_key(url, user_id=1):
    run_sql(url, "insert into bd.recorder_keys (user_id, label, key_hash, hint) values (%s, 'Test PC', %s, %s)",
            (user_id, recorder.hash_key(KEY), recorder.key_hint(KEY)))


def intents(url):
    return [tuple(r.values()) if isinstance(r, dict) else tuple(r)
            for r in run_sql(url, "select user_id, contact_id, phone from bd.call_intents order by id")]


def wait_for(fn, want, seconds=8.0):
    end = time.monotonic() + seconds
    got = fn()
    while got != want and time.monotonic() < end:
        time.sleep(0.1)
        got = fn()
    return got


def wait_week(pg):
    pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
    pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)


# ── the Call click ───────────────────────────────────────────────────────────────────────────────
def test_a_call_click_on_this_week_records_a_call_intent_and_still_dials(env, page_as, expect):
    _base, url, _b = env
    pg = page_as("/bd/", AVERY)
    wait_week(pg)
    pg.locator("#wk-t-%d" % DANA_TASK).click()                      # the company line has no Call: open it
    link = pg.locator('[data-task="%d"] [data-person] [data-act="call"]' % DANA_TASK).first
    assert link.get_attribute("href") == "tel:+19135550101"
    before = pg.url
    link.click()
    assert pg.url == before, "a tel: link keeps the page"
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]
    expect(pg.locator("#call-sheet")).to_be_visible()               # the after-a-call sheet as before
    assert pg.locator("[data-rec-off]:visible").count() == 0, "no recorder key: nothing to warn about"


def test_a_call_click_on_the_contact_page_records_a_call_intent(env, page_as):
    _base, url, _b = env
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    link = pg.locator('#cd-next [data-act="call"]')
    before = pg.url
    link.click()
    assert pg.url == before
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]


def test_the_contacts_lists_call_icon_and_number_record_a_call_intent_and_still_dial(env, page_as, expect):
    """Hanz (2026-12-02) calls from the Contacts list's phone icon too: it must arm the recorder."""
    _base, url, _b = env
    pg = page_as("/bd/contacts.html?company=10", AVERY, wait='.ct-acct.is-open[data-acct="10"]')
    row = pg.locator('.ct-person[data-contact="%d"]' % DANA)
    icon = row.locator(".ct-p-call a.btn-call")
    assert icon.get_attribute("href") == "tel:+19135550101"
    before = pg.url
    icon.click()
    assert pg.url == before, "a tel: link keeps the page"
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]
    run_sql(url, "delete from call_intents")
    row.locator(".ct-p-phone a").click()                            # the number itself is a Call too
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]


def test_with_the_recorder_on_the_contacts_list_says_the_call_is_recorded(env, page_as, expect):
    base, url, _b = env
    add_key(url)
    http(base, "GET", "/api/bd/recorder/intent", headers={"Authorization": "Bearer " + KEY})   # heard: on
    pg = page_as("/bd/contacts.html?company=10", AVERY, wait='.ct-acct.is-open[data-acct="10"]')
    pg.locator('.ct-person[data-contact="%d"] .ct-p-call a.btn-call' % DANA).click()
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]
    expect(pg.locator(".toast").last).to_contain_text("Recording this call. It shows up on the contact when you hang up.")


def test_with_the_recorder_on_a_call_click_on_this_week_opens_no_sheet(env, page_as, expect):
    """Hanz (2026-12-01): click Call, talk, hang up; the recorder files the call. No sheet to fill."""
    base, url, _b = env
    add_key(url)
    http(base, "GET", "/api/bd/recorder/intent", headers={"Authorization": "Bearer " + KEY})   # heard: on
    pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator(".wk-rec-off")).to_be_hidden()
    pg.locator("#wk-t-%d" % DANA_TASK).click()
    pg.locator('[data-task="%d"] [data-person] [data-act="call"]' % DANA_TASK).first.click()
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]
    expect(pg.locator(".toast").last).to_contain_text("Recording this call. It shows up here when you hang up.")
    expect(pg.locator("#call-sheet")).to_be_hidden()


def test_with_the_recorder_on_a_call_click_on_the_contact_page_opens_no_sheet(env, page_as, expect):
    base, url, _b = env
    add_key(url)
    http(base, "GET", "/api/bd/recorder/intent", headers={"Authorization": "Bearer " + KEY})
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    expect(pg.locator("#cd-next [data-rec-off]")).to_be_hidden()
    pg.locator('#cd-next [data-act="call"]').click()
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]
    expect(pg.locator(".toast").last).to_contain_text("Recording this call. It shows up here when you hang up.")
    expect(pg.locator("#call-sheet")).to_be_hidden()


# ── the warning ──────────────────────────────────────────────────────────────────────────────────
def test_the_call_button_warns_while_the_recorder_is_off_and_the_call_still_dials(env, page_as, expect):
    base, url, _b = env
    add_key(url)                                                    # a recorder that was never heard
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    note = pg.locator("#cd-next [data-rec-off]")
    expect(note).to_be_visible()
    expect(note).to_have_text(OFF)
    link = pg.locator('#cd-next [data-act="call"]')
    assert link.get_attribute("href") == "tel:+19135550101", "the call still dials"
    link.click()
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]
    expect(pg.locator("#call-sheet")).to_be_visible()          # recorder off: log it by hand, as before
    # The recorder polls (its heartbeat): the warning goes once the page reads the state again.
    status, body = http(base, "GET", "/api/bd/recorder/intent", headers={"Authorization": "Bearer " + KEY})
    assert status == 200 and body["call_intent"]["contact_id"] == DANA
    pg.keyboard.press("Escape")
    pg.reload()
    pg.locator("#cd-title").wait_for(timeout=15000)
    expect(pg.locator('#cd-next [data-act="call"]')).to_be_visible()
    expect(pg.locator("#cd-next [data-rec-off]")).to_be_hidden()


def test_this_week_warns_under_the_header_while_the_recorder_is_off(env, page_as, expect):
    base, url, _b = env
    add_key(url)
    pg = page_as("/bd/", AVERY)
    wait_week(pg)
    note = pg.locator(".wk-rec-off")
    expect(note).to_be_visible()
    expect(note).to_have_text(OFF)
    http(base, "GET", "/api/bd/recorder/intent", headers={"Authorization": "Bearer " + KEY})
    pg.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")   # back to the tab: read again
    expect(note).to_be_hidden()


def test_the_warning_goes_up_while_the_page_stays_open_when_the_recorder_stops(env, page_as, expect):
    """No reload, no focus, no tab switch: the page reads the state again on its own (#846 review)."""
    base, url, _b = env
    add_key(url)
    poll = lambda: http(base, "GET", "/api/bd/recorder/intent", headers={"Authorization": "Bearer " + KEY})
    poll()                                                          # heard: on (the app's own clock)
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title", clock=True)
    note = pg.locator("#cd-next [data-rec-off]")
    expect(pg.locator('#cd-next [data-act="call"]')).to_be_visible()
    expect(note).to_be_hidden()
    pg.wait_for_function("() => window.BD.recorder.state() === 'on'", timeout=15000)   # read once, timer set
    run_sql(url, "update bd.recorder_keys set last_seen_at = last_seen_at - interval '60 seconds'")
    pg.clock.run_for(21000)
    expect(note).to_be_visible()
    expect(note).to_have_text(OFF)
    # And it comes back down by itself once the recorder is heard again.
    poll()
    pg.clock.run_for(21000)
    expect(note).to_be_hidden()


def test_an_unmatched_recorded_call_shows_who_recorded_it_and_how_it_went(env, page_as, expect):
    base, url, _b = env
    add_key(url)
    upload = {
        "recorder_call_id": "E2E-0002", "intent_id": None,
        **call_times(72),
        "segments": [
            {"speaker": "them", "start": 2.0, "end": 9.0, "text": "You've reached Dana. Leave a message after the tone."},
            {"speaker": "me", "start": 10.0, "end": 70.0, "text": "Hi Dana, Avery at Treadwell, about the sample board."},
        ],
        "speech_seconds": {"me": 60.0, "them": 7.0},
    }
    status, filed = http(base, "POST", "/api/bd/recorder/calls", upload, headers={"Authorization": "Bearer " + KEY})
    assert status == 200 and filed["result"] == "unmatched" and filed["outcome"] == "voicemail", filed
    pg = page_as("/bd/admin.html", EMERY, wait="#ad-s-users tr.ad-user")
    row = pg.locator('#ad-unmatched [data-id="%d"]' % filed["unmatched_call_id"])
    expect(row).to_contain_text("Recorded by Avery Quill · Voicemail")
    expect(row).to_contain_text("Them: You've reached Dana.")
    row.locator("[data-attach]").click()
    expect(pg.locator("#ad-attach-outcome")).to_have_value("voicemail")   # 72 s, but nobody talked


# ── a recorded call on the contact page ──────────────────────────────────────────────────────────
def test_a_recorded_call_shows_in_history_with_its_transcript(env, page_as, expect):
    base, url, _b = env
    add_key(url)
    status, body = http(base, "POST", "/api/bd/contacts/%d/call-intents" % MARISA, {"phone": "816.555.0103"},
                        headers={"Authorization": "Bearer test:" + AVERY})
    assert status == 200, body
    upload = {
        "recorder_call_id": "E2E-0001", "intent_id": body["call_intent"]["id"],
        **call_times(155),
        "segments": [
            {"speaker": "me", "start": 0.4, "end": 3.0, "text": "Hi Marisa, it's Avery at Treadwell."},
            {"speaker": "them", "start": 3.2, "end": 12.0, "text": "Hi Avery. Send me the sealer spec sheet."},
            {"speaker": "me", "start": 12.5, "end": 15.0, "text": "Will do today."},
        ],
        "speech_seconds": {"me": 5.1, "them": 8.8},
    }
    status, filed = http(base, "POST", "/api/bd/recorder/calls", upload, headers={"Authorization": "Bearer " + KEY})
    assert status == 200 and filed["result"] == "interaction_created" and filed["outcome"] == "answered", filed
    pg = page_as("/bd/contact.html?id=%d" % MARISA, AVERY, wait="#cd-title")
    item = pg.locator('[data-interaction="%d"]' % filed["interaction_id"])
    expect(item).to_be_visible()
    expect(item.locator(".cd-tl-word")).to_have_text("Call")
    expect(item).to_contain_text("Live talk")
    expect(item).to_contain_text("3 min")
    toggle = item.locator('[data-act="transcript"]')
    box = item.locator(".cd-tl-transcript")
    expect(box).to_be_hidden()
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(box).to_be_visible()
    assert box.inner_text() == ("Avery: Hi Marisa, it's Avery at Treadwell.\n"
                                "Marisa: Hi Avery. Send me the sealer spec sheet.\n"
                                "Avery: Will do today.")


# ── the call summary (#848) on the contact page ──────────────────────────────────────────────────
def record_call(base, contact, phone, call_id, them):
    status, body = http(base, "POST", "/api/bd/contacts/%d/call-intents" % contact, {"phone": phone},
                        headers={"Authorization": "Bearer test:" + AVERY})
    assert status == 200, body
    upload = {
        "recorder_call_id": call_id, "intent_id": body["call_intent"]["id"],
        **call_times(155),
        "segments": [
            {"speaker": "me", "start": 0.4, "end": 3.0, "text": "Hi, it's Avery at Treadwell."},
            {"speaker": "them", "start": 3.2, "end": 12.0, "text": them},
        ],
        "speech_seconds": {"me": 2.6, "them": 8.8},
    }
    status, filed = http(base, "POST", "/api/bd/recorder/calls", upload, headers={"Authorization": "Bearer " + KEY})
    assert status == 200 and filed["result"] == "interaction_created", filed
    return filed["interaction_id"]


def summarize(url, reply, monkeypatch):
    """The summary worker's one step, in this process, on the live app's database, with Claude faked at
    the runner boundary (main.py hands the worker the CLI; here a function answers its JSON)."""
    import _bd_db
    from bd import call_summary
    from bd import db as dbmod
    from bd.ops import fixture_seed

    monkeypatch.setenv("BD_TODAY", fixture_seed.FIXTURE_TODAY)
    previous = dbmod.configure(_bd_db.app_login_url(url))
    try:
        return call_summary.run_one(lambda user_input, system_prompt, model: reply, "sonnet")
    finally:
        dbmod.configure(previous)


def test_a_recorded_calls_summary_shows_above_its_transcript_and_its_step_is_set(env, page_as, expect, monkeypatch):
    base, url, _b = env
    add_key(url)
    iid = record_call(base, MARISA, "816.555.0103", "E2E-SUM-1", "Send me the sealer spec sheet. Call me after the 15th.")
    done = summarize(url, {"summary": "Marisa wants the sealer spec sheet.\nCall her after the 15th.",
                           "outcome": "answered",
                           "next_step": {"action": "Call Marisa about the sealer", "date": "2026-11-16"}}, monkeypatch)
    assert done["result"] == "summarized" and done["step"] == "held", done
    pg = page_as("/bd/contact.html?id=%d" % MARISA, AVERY, wait="#cd-title")
    item = pg.locator('[data-interaction="%d"]' % iid)
    expect(item.locator(".cd-tl-text")).to_have_text("Marisa wants the sealer spec sheet.\nCall her after the 15th.")
    text = item.inner_text()
    assert text.index("Marisa wants the sealer spec sheet.") < text.index("Transcript"), "the summary sits on top"
    expect(item.locator(".cd-tl-transcript")).to_be_hidden()
    item.get_by_role("button", name="Accept").click()               # the step waits for the check (#1096)
    expect(item.locator("[data-check]")).to_have_count(0)
    nxt = pg.locator("#cd-next")
    expect(nxt.locator(".cd-step-title")).to_have_text("Call Marisa about the sealer")
    expect(nxt).to_contain_text("Mon, Nov 16")


def test_a_persons_step_ahead_stays_with_the_ai_step_shown_under_it_as_a_suggestion(env, page_as, expect, monkeypatch):
    base, url, _b = env
    add_key(url)
    record_call(base, DANA, "913-555-0101", "E2E-SUM-2", "Send the sample board and call me next Thursday.")
    done = summarize(url, {"summary": "Dana wants the sample board.", "outcome": "answered",
                           "next_step": {"action": "Call Dana about the sample board", "date": "2026-11-12"}},
                     monkeypatch)
    assert done["step"] == "held", done
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    pg.locator("[data-check]").get_by_role("button", name="Accept").click()     # the check first (#1096)
    expect(pg.locator("[data-check]")).to_have_count(0)
    nxt = pg.locator("#cd-next")
    own = nxt.locator("[data-own-step]")
    expect(own).to_be_visible()
    expect(own.locator(".cd-step-title")).to_have_text("Send the epoxy sample board")
    sug = nxt.locator("[data-rec]")
    expect(sug).to_be_visible()
    expect(sug).to_contain_text("AI suggestion")
    expect(sug).to_contain_text("Call Dana about the sample board")
    expect(sug.get_by_role("button", name="Dismiss")).to_be_visible()
    box = own.bounding_box(), sug.bounding_box()
    assert box[0]["y"] < box[1]["y"], "the person's step on top, the suggestion under it"
    expect(own.locator('[data-act="step-change"]')).to_be_visible()
    # Dismiss sets it aside: no older suggestion comes back, and her step stays.
    sug.get_by_role("button", name="Dismiss").click()
    expect(nxt.locator("[data-rec]")).to_have_count(0)
    expect(nxt.locator(".cd-step-title")).to_have_text("Send the epoxy sample board")


# ── the BD Admin page ────────────────────────────────────────────────────────────────────────────
def test_the_super_admin_makes_a_key_sees_it_once_and_turns_it_off(env, page_as, expect):
    _base, url, _b = env
    pg = page_as("/bd/admin.html", FRANKIE, wait="#ad-s-users tr.ad-user")
    sec = pg.locator("#ad-s-recorders")
    expect(sec).to_be_visible()
    expect(sec).to_contain_text("No recorder keys yet.")
    form = sec.locator("#ad-add-key")
    form.locator("#ad-key-user").select_option(label="Avery Quill")
    form.locator("#ad-key-label").fill("Avery's test PC")
    form.get_by_role("button", name="Make key").click()
    shown = sec.locator("#ad-rec-key")
    expect(shown).to_be_visible()
    key = shown.inner_text().strip()
    assert key.startswith("twrec_") and len(key) >= 40
    rows = run_sql(url, "select user_id, label, key_hash from bd.recorder_keys")
    row = rows[0] if isinstance(rows[0], dict) else dict(zip(("user_id", "label", "key_hash"), rows[0]))
    assert (row["user_id"], row["label"], row["key_hash"]) == (1, "Avery's test PC", hashlib.sha256(key.encode()).hexdigest())
    expect(sec.locator(".ad-rec")).to_contain_text("Avery Quill")
    # Shown once: gone after a reload, the key's row stays.
    pg.reload()
    pg.locator("#ad-s-recorders .ad-rec").wait_for(timeout=15000)
    assert pg.locator("#ad-rec-key").count() == 0 and key not in pg.content()
    expect(pg.locator("#ad-s-recorders .ad-rec")).to_contain_text("Not set up yet")
    pg.locator('#ad-s-recorders [data-key-off]').click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg).to_contain_text("Turn off the key for Avery's test PC?")
    dlg.get_by_role("button", name="Turn off the key").click()
    expect(pg.locator("#ad-s-recorders .ad-rec")).to_contain_text("Turned off")
    assert pg.locator("#ad-s-recorders [data-key-off]").count() == 0


def test_a_plain_admin_sees_the_keys_but_cannot_make_one(env, page_as, expect):
    _base, url, _b = env
    add_key(url)
    pg = page_as("/bd/admin.html", EMERY, wait="#ad-s-users tr.ad-user")
    sec = pg.locator("#ad-s-recorders")
    expect(sec.locator(".ad-rec")).to_contain_text("Test PC")
    expect(sec).to_contain_text("Only the super admin makes or turns off a recorder key.")
    assert sec.locator("#ad-add-key").count() == 0 and sec.locator("[data-key-off]").count() == 0
