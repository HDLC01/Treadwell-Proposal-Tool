"""Tries RJ did not log by hand (#993, BD auto email 5/7), in a real Chromium against the live app on the fixture seed
(Avery Quill's week, business day Wed 2026-11-04; release day pinned to Tue 2026-11-03).

The Call recorder is a curl-shaped client here, with a recorder key, as the Windows recorder sends its calls; the
Call click is the page's own. Gmail drafts are on (GMAIL_ON, a made-up client), and only the two No-answer routes,
GET /api/bd/gmail and Connect Gmail are answered inside the browser (test_bd_e2e_no_answer_unsaved.py's
Browserside). Google and Claude are never reached. What is proven:

  * a call the recorder files while This Week stays open shows nothing until the tab is shown again; then the row
    says "Email to write", stays open, and the never-shown pop-up opens by itself, once;
  * with the recorder on, a Call click opens no after-a-call box, and the page reads the week again on a short
    timer while the call waits: the badge comes with no tab switch, and the timer stops once the call is filed;
    a hidden tab stops the timer, and the wait gives up after its 30 minutes;
  * a read again never redraws the rows while an action (Done) still waits on the server, so its button keeps
    its busy state and a second press sends nothing;
  * on the contact page, a Record a Call recording nobody has confirmed says "Not confirmed yet. How did it go?"
    to the person who recorded it (not to an assistant); No answer confirms it, the line goes, the No-answer email
    is due and its pop-up opens.

Screenshots (desktop 1280, phone 375) go to BD_SHOTS_DIR when it is set.
"""
import datetime as dt
import re
from zoneinfo import ZoneInfo

import pytest

from _bd_browser import DESKTOP, GMAIL_ON, Page, browser, live_app_db, require_playwright, reseed, run_sql
from bd import recorder
from test_bd_e2e_no_answer_unsaved import NA, Browserside, connect_gmail, draft, na_line, settle, shot

AVERY = "avery.quill@example.com"         # salesperson, Dana's owner
CASEY = "casey.moret@example.com"         # assistant
DANA_ROW, DANA_C = 302, 21
KEY = "twrec_" + "E2eTestKeyForAveryOnly0123456789abcdefABCD"
PHONE375 = {"width": 375, "height": 812}
UPLOAD = "/api/bd/recorder/calls"
CONTACT = "/bd/contact.html?id=%d" % DANA_C


@pytest.fixture(scope="module")
def env():
    with live_app_db(extra_env=GMAIL_ON) as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


@pytest.fixture
def page_as(env):
    """page_as(email, path, viewport, clock) -> (Page, page, Browserside), release day pinned, Avery connected."""
    base, url, b = env
    reseed(url)
    run_sql(url, "insert into settings (key, value) values ('no_answer_tries_from', to_jsonb('2026-11-03'::text))")
    connect_gmail(url)
    opened = []

    def _open(email, path="/bd/", viewport=DESKTOP, clock=False):
        side = Browserside(base, url)
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        if clock:                        # time still flows; the test jumps it ahead (run_for)
            p.page.clock.install()
        p.page.route(NA, side.answer)
        pg = p.open_signed_in(path)
        settle(pg, path)
        return p, pg, side
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


def recorder_on(base, url):
    """Avery's recorder key, heard once, so his Call button knows the recorder is on."""
    run_sql(url, "insert into bd.recorder_keys (user_id, label, key_hash, hint) values (1, 'Test PC', %s, %s)",
            (recorder.hash_key(KEY), recorder.key_hint(KEY)))
    _http(base, "GET", "/api/bd/recorder/intent")


def _http(base, method, path, body=None):
    import json
    import urllib.request
    req = urllib.request.Request(base + path, method=method, headers={"Authorization": "Bearer " + KEY},
                                 data=json.dumps(body).encode() if body is not None else None)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def started_at(seconds_ago=120):
    """A moment on the app's business day (the fixture's Nov 4, at the real Central time of day), before now."""
    now = dt.datetime.now(ZoneInfo("America/Chicago")) - dt.timedelta(seconds=seconds_ago)
    return now.replace(year=2026, month=11, day=4, microsecond=0)


def file_no_answer(base, url, intent_id, call_id="PC7-0001"):
    """The recorder's upload of a call nobody answered (no speech from them), on Avery's Call click."""
    start = started_at()
    if intent_id is None:
        intent_id = run_sql(url, "select max(id) as id from bd.call_intents where user_id = 1")[0]["id"]
    _http(base, "POST", UPLOAD, {"recorder_call_id": call_id, "intent_id": intent_id,
                                 "started_at": start.isoformat(), "ended_at": (start + dt.timedelta(seconds=40)).isoformat(),
                                 "segments": [], "speech_seconds": {"me": 0, "them": 0}})


def click_call_intent(pg):
    """A Call click's intent, as BD.recorder.called sends it, without dialling."""
    return pg.evaluate("c => BDApi.post(BDApi.path('contacts', c, 'call-intents'), {phone: '913-555-0101'})"
                       ".then(r => r.call_intent.id)", DANA_C)


def week_reads(pg, reads):
    pg.on("request", lambda req: reads.append(req.url) if re.search(r"/api/bd/week(\?|$)", req.url) else None)


# ── This Week: the badge after the tab is shown again ────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE375], ids=["desktop", "phone"])
def test_a_call_the_recorder_files_shows_its_badge_once_the_tab_is_shown_again(env, page_as, expect, viewport):
    base, url, _b = env
    run_sql(url, "insert into bd.recorder_keys (user_id, label, key_hash, hint) values (1, 'Test PC', %s, %s)",
            (recorder.hash_key(KEY), recorder.key_hint(KEY)))
    p, pg, side = page_as(AVERY, viewport=viewport)
    expect(na_line(pg)).to_have_count(0)
    file_no_answer(base, url, click_call_intent(pg))
    pg.wait_for_timeout(500)
    expect(na_line(pg)).to_have_count(0)                      # nothing read yet: the tab never left
    expect(draft(pg)).to_have_count(0)
    pg.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")   # back from the phone app
    # Never shown: the pop-up opens by itself, once; closed, the row keeps its badge and stays open.
    s = draft(pg)
    expect(s).to_be_visible()
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    line = na_line(pg)
    expect(line).to_contain_text("Email to write")
    expect(line.get_by_role("button", name="Write the email to Dana Whitlow")).to_be_visible()
    expect(pg.locator('[data-task="%d"][data-status="open"]' % DANA_ROW)).to_have_count(1)
    shot(pg, "week-recorder-badge-%s.png" % ("phone" if viewport is PHONE375 else "desktop"))
    # Shown again: read again, nothing opens a second time.
    pg.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")
    pg.wait_for_timeout(700)
    expect(draft(pg)).to_have_count(0)
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1


def test_with_the_recorder_on_the_week_is_read_again_on_a_timer_until_the_call_is_filed(env, page_as, expect):
    base, url, _b = env
    recorder_on(base, url)
    p, pg, side = page_as(AVERY, clock=True)
    pg.wait_for_function("() => window.BD && BD.recorder.state() === 'on'", timeout=15000)
    reads = []
    week_reads(pg, reads)
    pg.locator("#wk-t-%d" % DANA_ROW).click()                 # the company line has no Call: open the row
    pg.locator('[data-task="%d"] [data-person] [data-act="call"]' % DANA_ROW).first.click()
    expect(pg.locator("#bd-toasts")).to_contain_text("Recording this call.")
    expect(pg.locator("#call-sheet")).to_have_count(0)        # the recorder files it: no after-a-call box
    pg.clock.run_for(15000)                                   # still waiting: read again, nothing yet
    expect(na_line(pg)).to_have_count(0)
    pg.wait_for_timeout(500)
    assert len(reads) >= 1, "the timer read the week"
    file_no_answer(base, url, None)
    pg.clock.run_for(15000)                                   # the next read: the call is filed
    expect(na_line(pg)).to_contain_text("Email to write", timeout=10000)
    expect(draft(pg)).to_be_visible()                          # never shown: it opens by itself
    pg.keyboard.press("Escape")
    expect(draft(pg)).to_have_count(0)
    # Filed: the wait is over, so no more reads come on the timer.
    pg.wait_for_timeout(500)
    before = len(reads)
    pg.clock.run_for(60000)
    pg.wait_for_timeout(500)
    assert len(reads) == before, reads[before:]


def start_waiting(pg, expect):
    """Avery's Call click on Dana with the recorder on: no after-a-call box, the wait for the recorder starts."""
    pg.wait_for_function("() => window.BD && BD.recorder.state() === 'on'", timeout=15000)
    pg.locator("#wk-t-%d" % DANA_ROW).click()
    pg.locator('[data-task="%d"] [data-person] [data-act="call"]' % DANA_ROW).first.click()
    expect(pg.locator("#bd-toasts")).to_contain_text("Recording this call.")
    expect(pg.locator("#call-sheet")).to_have_count(0)


def set_hidden(pg, hidden):
    """The tab hidden (the phone app in front) or shown again, as the browser reports it."""
    pg.evaluate("h => { Object.defineProperty(document, 'visibilityState', {configurable: true,"
                " get: () => h ? 'hidden' : 'visible'}); document.dispatchEvent(new Event('visibilitychange')); }",
                hidden)


def test_a_hidden_tab_stops_the_waits_timer_it_slows_after_5_minutes_and_gives_up_after_30(env, page_as, expect):
    base, url, _b = env
    recorder_on(base, url)
    p, pg, side = page_as(AVERY, clock=True)
    start_waiting(pg, expect)
    reads = []
    week_reads(pg, reads)
    set_hidden(pg, True)                                      # the phone app in front: no reads at all
    pg.clock.fast_forward(120000)                             # (fast_forward: each due timer fires once at most)
    pg.wait_for_timeout(500)
    assert reads == [], "a hidden tab reads nothing"
    set_hidden(pg, False)                                     # back: one read, and the timer again
    pg.wait_for_timeout(500)
    assert len(reads) == 1, reads
    pg.clock.run_for(15000)
    pg.wait_for_timeout(500)
    assert len(reads) == 2, reads
    pg.clock.fast_forward(4 * 60 * 1000)                      # past 5 minutes of waiting: once a minute now
    pg.wait_for_timeout(500)
    assert len(reads) == 3, reads
    pg.clock.run_for(15000)
    pg.wait_for_timeout(500)
    assert len(reads) == 3, "no longer every 15 seconds"
    pg.clock.run_for(45000)
    pg.wait_for_timeout(500)
    assert len(reads) == 4, reads
    pg.clock.fast_forward(31 * 60 * 1000)                     # nothing filed: the wait gives up at 30 minutes
    pg.wait_for_timeout(500)
    before = len(reads)
    pg.clock.fast_forward(5 * 60 * 1000)
    pg.wait_for_timeout(500)
    assert len(reads) == before, reads[before:]


def test_a_read_again_waits_while_done_waits_on_the_server(env, page_as, expect):
    p, pg, side = page_as(AVERY)
    held = []
    pg.route("**/api/bd/tasks/%d/done" % DANA_ROW, lambda route: held.append(route))
    btn = pg.locator('[data-task="%d"] .wk-co-head [data-act="done"]' % DANA_ROW)
    btn.click()
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(100)
    assert len(held) == 1, "Done is waiting on the server"
    expect(btn).to_have_class(re.compile(r"\bis-busy\b"))
    reads = []
    week_reads(pg, reads)
    pg.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")   # back on the tab meanwhile
    pg.wait_for_timeout(700)
    assert reads == [], "no read again while Done waits: the row is not redrawn under it"
    expect(btn).to_have_class(re.compile(r"\bis-busy\b"))
    btn.click(force=True)                                     # a second press while busy sends nothing
    pg.wait_for_timeout(300)
    assert len(held) == 1
    held[0].continue_()
    expect(pg.locator('[data-task="%d"][data-status="done"]' % DANA_ROW)).to_have_count(1)


# ── the contact page: pick the outcome of a recording nobody confirmed ───────────────────────────────
def unconfirmed_recording(url):
    """A Record a Call recording of Avery's to Dana, filed as No answer, with no transcript and no pick yet."""
    iid = run_sql(url, "insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, duration_s,"
                       " provider, external_id, user_id) values (%s, 'call', 'out', 'no_answer',"
                       " '2026-11-04 08:00:00-06', 192, 'record-a-call', '1:e2e-pick', 1) returning id",
                  (DANA_C,))[0]["id"]
    run_sql(url, "insert into bd.call_recordings (interaction_id, file_name, format, size_bytes, duration_s)"
                 " values (%s, %s, 'webm', 4096, 192)", (iid, "%d.webm" % iid))
    run_sql(url, "insert into bd.call_checks (interaction_id) values (%s)", (iid,))
    return iid


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE375], ids=["desktop", "phone"])
def test_a_recording_nobody_confirmed_offers_how_did_it_go_and_no_answer_makes_the_email_due(env, page_as, expect,
                                                                                            viewport):
    _base, url, _b = env
    iid = unconfirmed_recording(url)
    p, pg, side = page_as(AVERY, CONTACT, viewport=viewport)
    entry = pg.locator('[data-interaction="%d"]' % iid)
    pick = entry.locator(".cd-tl-pick")
    expect(pick).to_contain_text("Not confirmed yet. How did it go?")
    expect(pg.locator("#cd-na")).to_have_count(0)             # not counted yet: no email to write
    group = pick.get_by_role("group", name="Not confirmed yet. How did it go?")
    expect(group.get_by_role("button")).to_have_text(["Talked", "Voicemail", "No answer"])
    if viewport is PHONE375:
        for b in group.get_by_role("button").all():
            box = b.bounding_box()
            assert box["height"] >= 44 and box["height"] < 60, "one line, at least 44px tall on a phone"
    pick.evaluate("n => n.scrollIntoView({block: 'center'})")
    shot(pg, "contact-pick-outcome-%s.png" % ("phone" if viewport is PHONE375 else "desktop"))
    group.get_by_role("button", name="No answer").click()
    s = draft(pg)
    expect(s).to_be_visible()                                  # the try it confirmed made the email due for Avery
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    expect(pg.locator('[data-interaction="%d"] .cd-tl-pick' % iid)).to_have_count(0)
    expect(pg.locator("#cd-na")).to_contain_text("Email to write")
    row = run_sql(url, "select outcome_picked_at from bd.call_recordings where interaction_id = %s", (iid,))[0]
    assert row["outcome_picked_at"] is not None


def test_talked_confirms_a_live_talk_and_nothing_is_due(env, page_as, expect):
    _base, url, _b = env
    iid = unconfirmed_recording(url)
    p, pg, side = page_as(AVERY, CONTACT)
    pg.locator('[data-interaction="%d"] .cd-tl-pick' % iid).get_by_role("button", name="Talked").click()
    expect(pg.locator("#bd-toasts")).to_contain_text("Saved: Talked.")
    expect(pg.locator('[data-interaction="%d"] .cd-tl-pick' % iid)).to_have_count(0)
    expect(pg.locator('[data-interaction="%d"] .cd-tl-word' % iid)).to_have_text("Call")
    expect(pg.locator("#cd-na")).to_have_count(0)
    expect(draft(pg)).to_have_count(0)


def test_an_assistant_sees_no_pick_on_a_recording(env, page_as, expect):
    _base, url, _b = env
    iid = unconfirmed_recording(url)
    p, pg, side = page_as(CASEY, CONTACT)
    expect(pg.locator('[data-interaction="%d"]' % iid)).to_be_visible()
    expect(pg.locator('[data-interaction="%d"] .cd-tl-pick' % iid)).to_have_count(0)
