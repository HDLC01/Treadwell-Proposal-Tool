"""Record a Call's transcript (#885), seam 2: the contact page in a real Chromium with a FAKE microphone
(_bd_browser.FAKE_MICROPHONE) and a STAND-IN for Whisper (_bd_browser.WHISPER_STAND_IN, served in place
of bd-whisper.js, driven by the test), against the live app on the fixture seed. No speech model is
downloaded and nothing leaves the test's own server.

  * after Stop the audio is uploaded first; then the transcript is made in the browser: the first time
    on a computer the page explains the one-time speech model download and shows its progress, then
    "Making the transcript… 40%";
  * the transcript is saved on the call, and the after-a-call box opens with the outcome the recording
    says already picked: one click (Save) confirms it, another tile changes it, and the person's pick
    is what the call keeps;
  * a transcript that failed, or a tab closed before it was made, leaves "Transcript not made yet ·
    Make transcript" on the call; Make transcript runs Whisper again from the saved audio;
  * a recording with no speech is a No answer, and its audio is kept (Play still plays it);
  * the box on a recording with a transcript asks for no note (Claude writes the summary from the
    transcript, and only while the call has no words of its own);
  * whatever the person types on the page while the transcript is made stays, and focus stays where it
    was (the call's line changes in place); the progress bar announces each phase once, not each tick;
  * a recording no longer on the server says its transcript can't be made, not "not made yet";
  * the page decodes each format bd-record.js uploads for Whisper, from the recording in hand and from
    the saved copy alike: WebM/Opus (Chrome, Edge) and MP4/AAC (Safari; Chromium is made to record AAC
    in MP4 the way Safari does).

The seed (backend/bd/ops/fixture_seed.py), its server day pinned to Wed 2026-11-04: Avery Quill
(salesperson, 1), Casey Moret (assistant). 21 Dana Whitlow, Prairie Ridge Builders LLC (Avery's).
Everything is made up; no real microphone, no real Whisper, no real audio.
"""
from __future__ import annotations

import json
import time

import pytest

from _bd_browser import (DESKTOP, FAKE_MICROPHONE, PHONE, Page, browser, focus_is_on_the_page, live_app_db,
                         require_playwright, reseed, run_sql, sideways, stand_in_whisper)

AVERY = "avery.quill@example.com"
CASEY = "casey.moret@example.com"
DANA = 21
CONTACT = "/bd/contact.html?id=%d" % DANA
T0 = "2026-11-04T06:00:00-06:00"
BAR = "#bd-recbar"
TXBAR = "#bd-txbar"
SHEET = "#call-sheet"
NOTE = ("First time on this computer: BD downloads the speech model once (about 100 MB). "
        "After that, transcripts start right away.")
AUTO = "The summary and the next step are written from the transcript."
GONE = "No transcript. The recording is no longer on the server."

TALK = [{"start": 3.0, "end": 3.8, "text": "Hello?"},
        {"start": 5.0, "end": 9.0, "text": "Hi Dana, it's Avery at Treadwell. Do you have a minute?"},
        {"start": 9.3, "end": 12.1, "text": "Sure, what's up?"}]
TALK_TEXT = "Hello?\nHi Dana, it's Avery at Treadwell. Do you have a minute? Sure, what's up?"
VOICEMAIL = [{"start": 4.0, "end": 10.5,
              "text": "Hi, you've reached Dana Whitlow. Please leave a message after the tone."},
             {"start": 12.0, "end": 20.0, "text": "Hi Dana, it's Avery at Treadwell. Call me at 816-555-0101."}]

COUNT_AUDIO = """(() => {
  const R = window.MediaRecorder; if (!R) return;
  window.__recBytes = 0;
  const add = R.prototype.addEventListener;
  R.prototype.addEventListener = function (type, fn, opts) {
    if (type === 'dataavailable') add.call(this, type, e => { window.__recBytes += (e.data && e.data.size) || 0; });
    return add.call(this, type, fn, opts);
  };
})();"""


# The browser records only this format, the way Safari offers only MP4 (with AAC in it): bd-record.js asks
# for "audio/mp4", and Chromium (which would put Opus in it) is made to put AAC in it, as Safari does.
# window.__recordsNatively is whether this Chromium itself can record that format: Chromium on Linux (CI's)
# has no AAC encoder, so there MediaRecorder.isTypeSupported("audio/mp4;codecs=mp4a.40.2") is false and
# the recording could never start (Chromium 156, checked 2026-12-15); on Windows it is true.
RECORD_ONLY = """(() => {
  const want = %s, R = window.MediaRecorder; if (!R) return;
  const base = want.split(";")[0];
  window.__recordsNatively = R.isTypeSupported(want);
  class Only extends R {
    constructor(stream, o) {
      if (o && o.mimeType === base && want !== base) o = Object.assign({}, o, { mimeType: want });
      super(stream, o);
    }
    static isTypeSupported(t) { return t === base || t === want; }
  }
  window.MediaRecorder = Only;
})();"""


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser(FAKE_MICROPHONE) as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(email, viewport=DESKTOP, cached=True, mode="hold", records=None):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        p.ctx.grant_permissions(["microphone"], origin=base)
        if records:
            p.page.add_init_script(RECORD_ONLY % json.dumps(records))
        p.page.add_init_script(COUNT_AUDIO)
        stand_in_whisper(p.page)
        p.page.clock.install(time=T0)
        pg = p.open_signed_in(CONTACT)
        pg.locator("#cd-title").wait_for(timeout=15000)
        pg.evaluate("([c, m]) => { window.__whisper.cached = c; window.__whisper.mode = m; }", [cached, mode])
        return p, pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def calls(url):
    return run_sql(url, "select i.id, i.kind, i.outcome, i.transcript, r.transcribed_at, r.heard_outcome,"
                        " r.outcome_picked_at, r.size_bytes, r.format from bd.interactions i"
                        " join bd.call_recordings r on r.interaction_id = i.id order by i.id")


def wait_for(fn, want, seconds=15.0):
    end = time.monotonic() + seconds
    got = fn()
    while got != want and time.monotonic() < end:
        time.sleep(0.1)
        got = fn()
    return got


def record_a_call(pg, expect):
    """Record a Call, wait for the fake microphone's first real audio, Stop: the upload goes first."""
    pg.locator('[data-act="record"]').click()
    expect(pg.locator(BAR)).to_be_visible()
    end = time.monotonic() + 20
    while not pg.evaluate("window.__recBytes || 0") and time.monotonic() < end:
        time.sleep(0.1)
    pg.clock.run_for(65_000)
    pg.locator(BAR + ' [data-rec-act="stop"]').click()
    expect(pg.locator(BAR)).to_be_hidden(timeout=15000)


def whisper_asked(pg, n=1):
    pg.wait_for_function("n => window.__whisper.calls >= n && (window.__whisper.pending || window.__whisper.mode !== 'hold')",
                         arg=n, timeout=20000)


def tx_text(pg):
    return " ".join(pg.locator(TXBAR + " [data-tx-text]").inner_text().split())


def entry(pg, iid):
    return pg.locator('[data-interaction="%d"]' % iid)


# ── first use, progress, the box with the outcome picked ─────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_first_use_explains_the_download_then_shows_progress_and_the_box_opens_on_what_it_heard(
        env, page_as, expect, viewport):
    _base, url, _b = env
    _p, pg = page_as(AVERY, viewport, cached=False)
    record_a_call(pg, expect)
    whisper_asked(pg)
    # The audio was saved first: the call is filed before a word of the transcript exists.
    filed = wait_for(lambda: len(calls(url)), 1)
    assert filed == 1 and calls(url)[0]["transcribed_at"] is None
    assert pg.evaluate("window.__whisper.samples[0]") > 0, "the recording itself, decoded, went to Whisper"
    bar = pg.locator(TXBAR)
    expect(bar).to_be_visible()
    expect(bar.locator("[data-tx-note]")).to_have_text(NOTE)
    pg.evaluate("window.__whisper.progress('download', 35)")
    expect(bar.locator("[data-tx-text]")).to_have_text("Dana Whitlow · Downloading the speech model… 35%")
    expect(bar.locator("progress")).to_have_attribute("value", "35")
    pg.evaluate("window.__whisper.progress('transcribe', 40)")
    expect(bar.locator("[data-tx-text]")).to_have_text("Dana Whitlow · Making the transcript… 40%")
    expect(bar.locator("progress")).to_have_attribute("value", "40")
    assert sideways(pg) <= 1
    pg.evaluate("t => window.__whisper.finish(t)", TALK)
    # The box opens with Talked picked, as the recording says.
    sheet = pg.locator(SHEET)
    expect(sheet).to_be_visible(timeout=15000)
    expect(bar).to_be_hidden()
    expect(sheet.locator('[data-outcome="answered"]')).to_have_attribute("aria-pressed", "true")
    for other in ("voicemail", "no_answer"):
        expect(sheet.locator('[data-outcome="%s"]' % other)).to_have_attribute("aria-pressed", "false")
    expect(sheet.locator("[data-heard]")).to_have_text("Picked from the recording. Change it if it's wrong.")
    # No note to type: Claude writes the summary from the transcript, and only while the call has none.
    expect(sheet.locator("[data-auto-summary]")).to_have_text(AUTO)
    assert sheet.locator('[data-field="note"]').count() == 0 and sheet.locator('[data-act="suggest-ai"]').count() == 0
    assert sheet.locator('[data-act="add-note"]').count() == 0
    call = calls(url)[0]
    assert (call["kind"], call["outcome"], call["heard_outcome"], call["transcript"]) == (
        "call", "answered", "answered", TALK_TEXT)
    # One click confirms it.
    sheet.locator('[data-act="rec-confirm"]').click()
    expect(sheet).to_be_hidden()
    assert calls(url)[0]["outcome"] == "answered" and calls(url)[0]["outcome_picked_at"] is None
    # In History: a call, a live talk, its transcript marked Recorded on speaker, with Play.
    e = entry(pg, call["id"])
    expect(e.locator(".cd-tl-word")).to_have_text("Call")
    expect(e.locator(".pill-ok")).to_have_text("Live talk")
    expect(e.locator('[data-act="play"]')).to_be_visible()
    e.locator('[data-act="transcript"]').click()
    tx = e.locator(".cd-tl-transcript")
    expect(tx.locator(".cd-tl-tx-mark")).to_have_text("Recorded on speaker")
    expect(tx.locator(".cd-tl-tx-text")).to_have_text(TALK_TEXT)
    assert sideways(pg) <= 1


def test_the_note_is_only_for_the_first_time(page_as, expect):
    _p, pg = page_as(AVERY, cached=True)
    record_a_call(pg, expect)
    whisper_asked(pg)
    bar = pg.locator(TXBAR)
    expect(bar).to_be_visible()
    pg.evaluate("window.__whisper.progress('transcribe', 10)")
    expect(bar.locator("[data-tx-text]")).to_have_text("Dana Whitlow · Making the transcript… 10%")
    expect(bar.locator("[data-tx-note]")).to_be_hidden()


def test_another_tile_changes_the_outcome_and_the_persons_pick_is_kept(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    record_a_call(pg, expect)
    whisper_asked(pg)
    pg.evaluate("t => window.__whisper.finish(t)", TALK)
    sheet = pg.locator(SHEET)
    expect(sheet.locator('[data-outcome="answered"]')).to_have_attribute("aria-pressed", "true", timeout=15000)
    sheet.locator('[data-outcome="no_answer"]').click()
    expect(sheet.locator("[data-saved]")).to_contain_text("Saved as No answer.")
    call = wait_for(lambda: calls(url)[0]["outcome"], "no_answer")
    assert call == "no_answer"
    row = calls(url)[0]
    assert row["heard_outcome"] == "answered" and row["outcome_picked_at"] is not None
    sheet.locator('[data-act="close"]').click()
    expect(sheet).to_be_hidden()
    expect(entry(pg, row["id"]).locator(".cd-tl-word")).to_have_text("No answer")


def test_a_voicemail_opens_the_box_on_voicemail(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY, mode="auto")
    pg.evaluate("t => { window.__whisper.segments = t; }", VOICEMAIL)
    record_a_call(pg, expect)
    sheet = pg.locator(SHEET)
    expect(sheet.locator('[data-outcome="voicemail"]')).to_have_attribute("aria-pressed", "true", timeout=20000)
    assert (calls(url)[0]["kind"], calls(url)[0]["outcome"]) == ("voicemail", "voicemail")


# ── a failure, a closed tab: Make transcript from the saved audio ─────────────────────────────────
def test_a_failed_transcript_offers_make_transcript_which_runs_again_from_the_saved_audio(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    record_a_call(pg, expect)
    whisper_asked(pg)
    pg.evaluate("window.__whisper.fail()")
    expect(pg.locator("#bd-toasts")).to_contain_text(
        "The transcript wasn't made. The recording is saved: press Make transcript on the call to try again.")
    expect(pg.locator(TXBAR)).to_be_hidden()
    iid = calls(url)[0]["id"]
    state = entry(pg, iid).locator("[data-tx-state]")
    expect(state).to_have_text("Transcript not made yet · Make transcript")
    expect(entry(pg, iid).locator(".cd-tl-word")).to_have_text("Recorded call")
    assert calls(url)[0]["transcribed_at"] is None
    # Make transcript: the audio comes back from the server and goes to Whisper again.
    pg.evaluate("t => { window.__whisper.mode = 'auto'; window.__whisper.segments = t; }", VOICEMAIL)
    state.locator('[data-act="make-transcript"]').click()
    sheet = pg.locator(SHEET)
    expect(sheet.locator('[data-outcome="voicemail"]')).to_have_attribute("aria-pressed", "true", timeout=20000)
    assert pg.evaluate("window.__whisper.calls") == 2
    assert pg.evaluate("window.__whisper.samples[1]") > 0, "the saved audio, fetched and decoded"
    row = calls(url)[0]
    assert (row["outcome"], row["heard_outcome"]) == ("voicemail", "voicemail") and row["transcribed_at"] is not None
    sheet.locator('[data-act="close"]').click()
    expect(entry(pg, iid).locator("[data-tx-state]")).to_have_count(0)


def test_a_tab_closed_before_the_transcript_leaves_make_transcript_for_the_caller_only(env, page_as, expect):
    _base, url, _b = env
    p, pg = page_as(AVERY)
    record_a_call(pg, expect)
    whisper_asked(pg)
    iid = calls(url)[0]["id"]
    p.close()                                     # the tab is closed while Whisper works
    _p2, pg2 = page_as(AVERY)
    state = entry(pg2, iid).locator("[data-tx-state]")
    expect(state).to_have_text("Transcript not made yet · Make transcript")
    _p3, pg3 = page_as(CASEY)                     # someone else who sees the history: no button
    expect(entry(pg3, iid).locator("[data-tx-state]")).to_have_text("Transcript not made yet.")
    assert entry(pg3, iid).locator('[data-act="make-transcript"]').count() == 0
    pg2.evaluate("t => { window.__whisper.mode = 'auto'; window.__whisper.segments = t; }", TALK)
    state.locator('[data-act="make-transcript"]').click()
    expect(pg2.locator(SHEET + ' [data-outcome="answered"]')).to_have_attribute("aria-pressed", "true", timeout=20000)
    assert calls(url)[0]["outcome"] == "answered"


# ── no speech: No answer, and the audio is kept ──────────────────────────────────────────────────
def test_a_recording_with_no_speech_is_no_answer_and_its_audio_is_kept(env, page_as, expect):
    base, url, _b = env
    _p, pg = page_as(AVERY, mode="auto")
    pg.evaluate("window.__whisper.segments = [{start: 0, end: 30, text: '[BLANK_AUDIO]'}]")
    record_a_call(pg, expect)
    sheet = pg.locator(SHEET)
    expect(sheet.locator('[data-outcome="no_answer"]')).to_have_attribute("aria-pressed", "true", timeout=20000)
    row = calls(url)[0]
    assert (row["outcome"], row["transcript"], row["heard_outcome"]) == ("no_answer", None, "no_answer")
    assert row["transcribed_at"] is not None
    # No transcript, so nothing is written from one: the note is there as on any call.
    assert sheet.locator("[data-auto-summary]").count() == 0
    expect(sheet.locator('[data-act="add-note"]')).to_be_visible()
    sheet.locator('[data-act="close"]').click()
    expect(sheet).to_be_hidden()
    pg.wait_for_load_state("networkidle")          # closing re-reads the contact: let History settle
    e = entry(pg, row["id"])
    expect(e.locator(".cd-tl-word")).to_have_text("No answer")
    expect(e.locator("[data-tx-none]")).to_have_text("No speech in the recording.")
    assert e.locator("[data-tx-state]").count() == 0 and e.locator('[data-act="transcript"]').count() == 0
    e.locator('[data-act="play"]').click()
    player = e.locator(".cd-tl-audio audio")
    expect(player).to_be_visible()
    pg.wait_for_function("a => a.src.startsWith('blob:') && a.readyState >= 1 && !a.error", arg=player.element_handle(),
                         timeout=15000)


# ── each format the page uploads is decoded for Whisper ───────────────────────────────────────────
@pytest.mark.parametrize("records,fmt", [("audio/webm;codecs=opus", "webm"), ("audio/mp4;codecs=mp4a.40.2", "mp4")],
                         ids=["webm-opus", "mp4-aac"])
def test_each_format_the_page_uploads_is_decoded_for_whisper_in_hand_and_from_the_saved_copy(
        env, page_as, expect, records, fmt):
    _base, url, _b = env
    _p, pg = page_as(AVERY, records=records)
    natively = pg.evaluate("window.__recordsNatively")
    if fmt == "webm":
        assert natively is True, "every Chromium records WebM with Opus"
    elif not natively:
        pytest.skip("this Chromium cannot record %s (MediaRecorder.isTypeSupported is false: Chromium on Linux "
                    "has no AAC encoder), so Safari's format is checked only where it can be recorded" % records)
    assert pg.evaluate("MediaRecorder.isTypeSupported('audio/webm;codecs=opus')") is (fmt == "webm")
    record_a_call(pg, expect)
    whisper_asked(pg)
    row = wait_for(lambda: [(r["format"], r["transcribed_at"]) for r in calls(url)], [(fmt, None)])
    assert row == [(fmt, None)], "uploaded as recorded"
    in_hand = pg.evaluate("window.__whisper.samples[0]")
    assert in_hand > 0, "the recording in hand, decoded to 16 kHz mono"
    pg.evaluate("window.__whisper.fail()")
    iid = calls(url)[0]["id"]
    state = entry(pg, iid).locator("[data-tx-state]")
    expect(state).to_have_text("Transcript not made yet · Make transcript")
    pg.evaluate("t => { window.__whisper.mode = 'auto'; window.__whisper.segments = t; }", TALK)
    state.locator('[data-act="make-transcript"]').click()
    expect(pg.locator(SHEET + ' [data-outcome="answered"]')).to_have_attribute("aria-pressed", "true", timeout=20000)
    assert pg.evaluate("window.__whisper.samples[1]") == in_hand, "the saved copy decodes to the same audio"
    assert calls(url)[0]["transcript"] == TALK_TEXT


# ── typing, focus and the bar while the transcript is made ────────────────────────────────────────
def test_what_is_typed_while_the_transcript_is_made_stays(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    record_a_call(pg, expect)
    whisper_asked(pg)
    # While Whisper works, a note about the call is started in History.
    pg.locator("#cd-note").click()
    pg.locator("#cd-note-text").fill("Wants a sample board.")
    pg.evaluate("t => window.__whisper.finish(t)", TALK)
    sheet = pg.locator(SHEET)
    expect(sheet.locator('[data-outcome="answered"]')).to_have_attribute("aria-pressed", "true", timeout=15000)
    iid = calls(url)[0]["id"]
    # The call's own line is up to date underneath, and the note is still being typed.
    expect(entry(pg, iid).locator(".cd-tl-word")).to_have_text("Call")
    assert pg.locator("#cd-note-text").input_value() == "Wants a sample board."
    sheet.locator('[data-act="rec-confirm"]').click()
    expect(sheet).to_be_hidden()
    pg.wait_for_load_state("networkidle")
    assert pg.locator("#cd-note-text").input_value() == "Wants a sample board."
    expect(entry(pg, iid).locator(".pill-ok")).to_have_text("Live talk")
    # Saving it is the usual save, and the page catches up.
    pg.locator('[data-act="note-save"]').click()
    expect(pg.locator("#bd-toasts")).to_contain_text("Note saved.")
    assert run_sql(url, "select count(*) as n from bd.interactions where kind = 'note' and summary = %s",
                   ("Wants a sample board.",))[0]["n"] == 1


def test_focus_stays_put_while_the_transcript_is_made(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    record_a_call(pg, expect)
    whisper_asked(pg)
    # After the upload focus went to History's heading; the transcript starting left it there.
    assert pg.evaluate("document.activeElement && document.activeElement.id") == "cd-hist-h"
    pg.evaluate("window.__whisper.fail()")
    iid = calls(url)[0]["id"]
    state = entry(pg, iid).locator("[data-tx-state]")
    expect(state).to_have_text("Transcript not made yet · Make transcript")
    assert pg.evaluate("document.activeElement && document.activeElement.id") == "cd-hist-h"
    # Make transcript from the keyboard: focus moves to what the line says now, then back to the button.
    pg.evaluate("window.__whisper.mode = 'hold'")
    state.locator('[data-act="make-transcript"]').focus()
    pg.keyboard.press("Enter")
    whisper_asked(pg, 2)
    expect(state).to_have_text("Making the transcript…")
    assert focus_is_on_the_page(pg)
    assert pg.evaluate("!!document.activeElement.closest('[data-tx-state]')")
    pg.evaluate("window.__whisper.fail()")
    expect(state).to_have_text("Transcript not made yet · Make transcript")
    assert pg.evaluate("document.activeElement.getAttribute('data-act')") == "make-transcript"


def test_the_bar_announces_each_phase_once_not_each_tick(page_as, expect):
    _p, pg = page_as(AVERY, cached=False)
    record_a_call(pg, expect)
    whisper_asked(pg)
    bar = pg.locator(TXBAR)
    expect(bar).to_be_visible()
    assert bar.get_attribute("aria-live") is None and bar.get_attribute("role") is None, "the bar is not one live region"
    live = bar.locator('[role="status"]')
    pg.evaluate("window.__whisper.progress('download', 35)")
    expect(live).to_have_text("Dana Whitlow · Downloading the speech model…")
    pg.evaluate("""() => { window.__said = 0; const el = document.querySelector('#bd-txbar [role="status"]');
      new MutationObserver(m => { window.__said += m.length; }).observe(el, {childList: true, characterData: true,
                                                                          subtree: true}); }""")
    for pct in (36, 37, 37, 38):
        pg.evaluate("p => window.__whisper.progress('download', p)", pct)
    expect(bar.locator("[data-tx-text]")).to_have_text("Dana Whitlow · Downloading the speech model… 38%")
    assert pg.evaluate("window.__said") == 0, "a tick changes the number, never what is announced"
    assert bar.locator("[data-tx-note]").evaluate("n => !n.closest('[role=status]')"), "the note is said once"
    pg.evaluate("window.__whisper.progress('transcribe', 5)")
    expect(live).to_have_text("Dana Whitlow · Making the transcript…")
    assert pg.evaluate("window.__said") > 0


# ── a recording no longer on the server ───────────────────────────────────────────────────────────
def test_a_recording_removed_before_its_transcript_says_so(env, page_as, expect):
    _base, url, _b = env
    p, pg = page_as(AVERY)
    record_a_call(pg, expect)
    whisper_asked(pg)
    iid = calls(url)[0]["id"]
    # The file is lost on the server (Play answers 404) while the row still says it is there.
    pg.route("**/api/bd/interactions/%d/recording*" % iid, lambda r: r.fulfill(
        status=404, content_type="application/json", body=json.dumps({"detail": "This recording is no longer on the server."})))
    pg.evaluate("window.__whisper.fail()")
    state = entry(pg, iid).locator("[data-tx-state]")
    state.locator('[data-act="make-transcript"]').click()
    expect(pg.locator("#bd-toasts")).to_contain_text("The recording is no longer on the server, so its transcript can't be made.")
    expect(state).to_have_text(GONE)
    assert pg.evaluate("window.__whisper.calls") == 1, "nothing to hand Whisper"
    # The 90-day cleanup removed the server copy: the call says so, with no button.
    run_sql(url, "update bd.call_recordings set audio_deleted_at = now() where interaction_id = %s", (iid,))
    p.close()
    _p2, pg2 = page_as(AVERY)
    expect(entry(pg2, iid).locator("[data-tx-state]")).to_have_text(GONE)
    assert entry(pg2, iid).locator('[data-act="make-transcript"]').count() == 0
