"""Record a Call (#884), seam 2: the contact page in a real Chromium with a FAKE microphone
(_bd_browser.FAKE_MICROPHONE: Chromium's made-up tone, the permission answered yes), against the live
app on the fixture seed.

  * Record a Call is on the contact page for a salesperson and a BD admin, never for an assistant or a
    manager;
  * pressing it records: a red bar at the top says "Recording Dana Whitlow · 00:00 · Stop Recording",
    and its timer counts (the page's clock is driven by the test, never the wall clock);
  * leaving the page while recording asks "Stop and save this recording?": Keep recording stays, Stop
    and save saves it and then goes; closing the tab asks too (the browser's own question);
  * Stop Recording uploads the audio first and the call is filed on the contact as a Recorded call with
    its length (3 min 12 s), no transcript yet; it is in History with Play, and Play plays the saved
    audio, for the salesperson and for someone else who can see the history;
  * a failed upload keeps the recording on the page with "Upload failed · Try again · Download", and
    Try again saves that same recording once;
  * a recording the server refuses (an nginx 413, say) or one over the 24 MB cap (never sent) can't be
    tried again: the bar offers Download (the browser's own file, named for the contact and the Central
    day) and Discard;
  * the bar sits under the tool's top bar and pushes the page down, so the bell and the menu stay in
    reach while recording;
  * Play fetches the address the server gives for the recording;
  * desktop and phone width, with no sideways scroll.

The seed (backend/bd/ops/fixture_seed.py), its server day pinned to Wed 2026-11-04: Avery Quill
(salesperson, 1), Casey Moret (assistant), Devon Hale (manager), Emery Stoll (admin). 21 Dana Whitlow,
Prairie Ridge Builders LLC (Avery's). Everything is made up; no real microphone, no real audio.
"""
from __future__ import annotations

import json
import time
import urllib.request

import pytest

from _bd_browser import (DESKTOP, FAKE_MICROPHONE, PHONE, Page, browser, live_app_db, require_playwright, reseed,
                         run_sql, sideways, stand_in_whisper)

AVERY = "avery.quill@example.com"
CASEY = "casey.moret@example.com"
DEVON = "devon.hale@example.com"
EMERY = "emery.stoll@example.com"
DANA = 21
CONTACT = "/bd/contact.html?id=%d" % DANA
# The page's clock: the seed's Wednesday, early, so the CRM's clock is never behind it.
T0 = "2026-11-04T06:00:00-06:00"
BAR = "#bd-recbar"
# Where the bar sits: the tool's top bar is 52px, then the page starts after the body's own 8px margin.
# Scrolled, it sticks right under the top bar.
AT_REST, STUCK = 52 + 8, 52
LEAVE = "Stop and save this recording?"


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser(FAKE_MICROPHONE) as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(email, viewport=DESKTOP, path=CONTACT):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        p.ctx.grant_permissions(["microphone"], origin=base)
        p.page.add_init_script(COUNT_AUDIO)
        # Whisper's stand-in, holding (#885): the transcript never arrives in these tests, so a filed call
        # stays a Recorded call, and no test downloads a speech model.
        stand_in_whisper(p.page)
        p.page.clock.install(time=T0)          # time flows; the test jumps it ahead with run_for
        pg = p.open_signed_in(path)
        pg.locator("#cd-title").wait_for(timeout=15000)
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


def recorded_calls(url):
    return run_sql(url, "select i.id, i.contact_id, i.user_id, i.kind, i.outcome, i.duration_s, i.transcript,"
                        " i.external_id, r.format, r.size_bytes from bd.interactions i"
                        " join bd.call_recordings r on r.interaction_id = i.id order by i.id")


def wait_for(fn, want, seconds=10.0):
    end = time.monotonic() + seconds
    got = fn()
    while got != want and time.monotonic() < end:
        time.sleep(0.1)
        got = fn()
    return got


def audio_bytes(base, interaction_id, email=CASEY):
    req = urllib.request.Request(base + "/api/bd/interactions/%d/recording" % interaction_id,
                                 headers={"Authorization": "Bearer test:" + email})
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.status, r.headers.get("Content-Type"), r.read()


def bar_text(pg):
    return " ".join(pg.locator(BAR).inner_text().split())


# Counts the audio the browser's recorder has handed the page. The fake microphone's audio comes on the
# real clock, while run_for only moves the page's clock: a test that presses Stop moments after Start
# would send an empty recording (which the server rightly refuses), so it waits for real audio first.
COUNT_AUDIO = """(() => {
  const R = window.MediaRecorder; if (!R) return;
  window.__recBytes = 0;
  const add = R.prototype.addEventListener;
  R.prototype.addEventListener = function (type, fn, opts) {
    if (type === 'dataavailable') add.call(this, type, e => { window.__recBytes += (e.data && e.data.size) || 0; });
    return add.call(this, type, fn, opts);
  };
})();"""


def wait_for_audio(pg, seconds=20.0):
    """Wait, on the real clock, until the recorder has handed over some audio. Only for a test that does
    not check the recording's length: the page's clock keeps running meanwhile."""
    end = time.monotonic() + seconds
    while not pg.evaluate("window.__recBytes || 0") and time.monotonic() < end:
        time.sleep(0.1)
    assert pg.evaluate("window.__recBytes || 0") > 0, "the fake microphone gave no audio"


def start(pg, expect):
    pg.locator('[data-act="record"]').click()
    expect(pg.locator(BAR)).to_be_visible()
    expect(pg.locator(BAR + " [data-rec-time]")).to_have_text("00:00")


# ── who sees it ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email,shown", [(AVERY, True), (EMERY, True), (CASEY, False), (DEVON, False)])
def test_record_a_call_is_for_salespeople_and_bd_admins_only(page_as, expect, email, shown):
    _p, pg = page_as(email)
    btn = pg.locator('[data-act="record"]')
    if shown:
        expect(btn).to_be_visible()
        expect(btn).to_have_text("Record a Call")
        expect(btn).to_have_attribute("aria-label", "Record a Call with Dana Whitlow")
    else:
        assert btn.count() == 0


# ── record, stop, upload first, the call filed with Play ─────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_record_then_stop_saves_the_audio_and_files_the_call_with_play(env, page_as, expect, viewport):
    base, url, _b = env
    _p, pg = page_as(AVERY, viewport)
    start(pg, expect)
    assert bar_text(pg) == "Recording Dana Whitlow · 00:00 · Stop Recording"
    pg.clock.run_for(192_000)                                  # 3 min 12 s, on the page's own clock
    expect(pg.locator(BAR + " [data-rec-time]")).to_have_text("03:12")
    assert bar_text(pg) == "Recording Dana Whitlow · 03:12 · Stop Recording"
    box = pg.locator(BAR).bounding_box()
    assert box["y"] == AT_REST and box["width"] <= viewport["width"], "a bar along the top, under the tool's top bar"
    assert sideways(pg) <= 1
    assert recorded_calls(url) == [], "nothing is sent while recording"
    pg.locator(BAR + ' [data-rec-act="stop"]').click()
    expect(pg.locator(BAR)).to_be_hidden(timeout=15000)
    calls = wait_for(lambda: len(recorded_calls(url)), 1)
    assert calls == 1
    call = recorded_calls(url)[0]
    assert (call["contact_id"], call["user_id"], call["kind"], call["outcome"], call["duration_s"],
            call["transcript"], call["format"]) == (DANA, 1, "call", "no_answer", 192, None, "webm")
    assert call["external_id"].startswith("1:") and call["size_bytes"] > 0
    status, kind, audio = audio_bytes(base, call["id"])
    assert (status, kind, len(audio)) == (200, "audio/webm", call["size_bytes"])
    assert audio[:4] == b"\x1a\x45\xdf\xa3", "the browser's own WebM, saved as it came"
    # In History: a Recorded call of 3 min, with Play.
    entry = pg.locator('[data-interaction="%d"]' % call["id"])
    expect(entry).to_be_visible(timeout=15000)
    expect(entry.locator(".cd-tl-word")).to_have_text("Recorded call")
    expect(entry.locator(".cd-tl-when")).to_contain_text("3 min")
    play = entry.locator('[data-act="play"]')
    expect(play).to_have_text("Play")
    play.click()
    player = entry.locator(".cd-tl-audio audio")
    expect(player).to_be_visible()
    pg.wait_for_function("a => a.src.startsWith('blob:') && a.readyState >= 1 && !a.error", arg=player.element_handle(),
                         timeout=15000)
    expect(play).to_have_attribute("aria-expanded", "true")
    assert sideways(pg) <= 1


def test_someone_else_who_sees_the_history_plays_it(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    start(pg, expect)
    pg.clock.run_for(5_000)
    wait_for_audio(pg)
    pg.locator(BAR + ' [data-rec-act="stop"]').click()
    # The test's own Playwright calls carry the page's requests: wait on the page, then read the server.
    expect(pg.locator(BAR)).to_be_hidden(timeout=15000)
    assert len(recorded_calls(url)) == 1
    iid = recorded_calls(url)[0]["id"]
    _p2, other = page_as(CASEY)
    entry = other.locator('[data-interaction="%d"]' % iid)
    entry.locator('[data-act="play"]').click()
    player = entry.locator(".cd-tl-audio audio")
    other.wait_for_function("a => a.src.startsWith('blob:') && a.readyState >= 1 && !a.error",
                            arg=player.element_handle(), timeout=15000)
    assert other.locator('[data-act="record"]').count() == 0


# ── leaving while recording ──────────────────────────────────────────────────────────────────────
def test_leaving_the_page_while_recording_asks_stop_and_save(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    start(pg, expect)
    pg.clock.run_for(30_000)
    back = pg.locator("a.cd-back")
    back.click()
    dialog = pg.locator(".dialog")
    expect(dialog.locator(".dialog-title")).to_have_text(LEAVE)
    dialog.locator('[data-act="no"]').click()                  # Keep recording
    expect(dialog).to_have_count(0)
    assert "/bd/contact.html" in pg.url
    expect(pg.locator(BAR)).to_be_visible()
    expect(pg.locator(BAR + " [data-rec-time]")).to_have_text("00:30")
    assert recorded_calls(url) == []
    back.click()
    expect(dialog.locator('[data-act="yes"]')).to_have_text("Stop and save")
    with pg.expect_navigation(timeout=15000):
        dialog.locator('[data-act="yes"]').click()             # saved first, then it goes
    assert "/bd/contacts.html" in pg.url
    calls = recorded_calls(url)
    assert len(calls) == 1 and calls[0]["duration_s"] == 30


def test_closing_the_tab_while_recording_asks_too(page_as, expect):
    p, pg = page_as(AVERY)
    start(pg, expect)
    asked = []

    def answer(d):
        asked.append(d.type)
        d.dismiss()                                            # stay on the page
    pg.on("dialog", answer)
    pg.close(run_before_unload=True)
    deadline = time.monotonic() + 5
    while not asked and time.monotonic() < deadline:
        pg.wait_for_timeout(50)
    assert asked == ["beforeunload"]
    assert not pg.is_closed()
    expect(pg.locator(BAR)).to_be_visible()


# ── a failed upload is never lost ────────────────────────────────────────────────────────────────
def test_a_failed_upload_keeps_the_recording_and_try_again_saves_it_once(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    sent = []

    def fail_once(route):
        sent.append(route.request.url)
        if len(sent) == 1:
            route.fulfill(status=503, content_type="application/json",
                          body=json.dumps({"ok": False, "error": "unavailable",
                                           "message": "The BD CRM's database is not answering. Try again in a minute."}))
        else:
            route.continue_()
    pg.route(lambda u: "/api/bd/contacts/%d/recordings?" % DANA in u, fail_once)
    start(pg, expect)
    pg.clock.run_for(65_000)
    pg.locator(BAR + ' [data-rec-act="stop"]').click()
    retry = pg.locator(BAR + ' [data-rec-act="retry"]')
    expect(retry).to_be_visible(timeout=15000)
    assert bar_text(pg) == "Recording of Dana Whitlow not saved · Upload failed · Try again · Download"
    assert recorded_calls(url) == []
    retry.click()
    expect(pg.locator(BAR)).to_be_hidden(timeout=15000)
    calls = recorded_calls(url)
    assert len(calls) == 1 and calls[0]["duration_s"] == 65
    assert len(sent) == 2 and sent[0] == sent[1], "the same recording, under the same id, sent again"
    expect(pg.locator('[data-interaction="%d"] [data-act="play"]' % calls[0]["id"])).to_be_visible()


EBML = b"\x1a\x45\xdf\xa3"
# The page's clock is T0, so the recording's Central day is the seed's Wednesday.
DOWNLOAD_NAME = "Recorded call - Dana Whitlow - 2026-11-04.webm"
TOO_BIG = "That recording is too big to save. The limit is 24 MB, about 2 hours."


def download_and_discard(pg, expect, url):
    """The refused bar: Download saves the browser's own recording, the bar stays; Discard asks, then
    the recording is gone and Record a Call is back."""
    assert bar_text(pg) == "Recording of Dana Whitlow can't be saved · Download · Discard"
    assert pg.locator(BAR + ' [data-rec-act="retry"]').count() == 0, "trying again can never work"
    with pg.expect_download(timeout=15000) as got:
        pg.locator(BAR + ' [data-rec-act="download"]').click()
    dl = got.value
    assert dl.suggested_filename == DOWNLOAD_NAME
    with open(dl.path(), "rb") as f:
        data = f.read()
    assert data[:4] == EBML and len(data) > 4, "the browser's own WebM"
    expect(pg.locator(BAR)).to_be_visible()
    assert "/bd/contact.html" in pg.url
    pg.locator(BAR + ' [data-rec-act="discard"]').click()
    dialog = pg.locator(".dialog")
    expect(dialog.locator(".dialog-title")).to_have_text("Discard this recording?")
    expect(dialog.locator('[data-act="yes"]')).to_have_text("Discard")
    dialog.locator('[data-act="yes"]').click()
    expect(pg.locator(BAR)).to_be_hidden()
    expect(pg.locator('[data-act="record"]')).to_be_enabled()
    assert recorded_calls(url) == []


def test_a_recording_the_server_refuses_can_be_downloaded_then_discarded(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    sent = []

    def refuse(route):
        sent.append(route.request.url)
        # What nginx answers past its body limit: HTML, not the API's JSON.
        route.fulfill(status=413, content_type="text/html",
                      body="<html><head><title>413 Request Entity Too Large</title></head><body></body></html>")
    pg.route(lambda u: "/api/bd/contacts/%d/recordings?" % DANA in u, refuse)
    start(pg, expect)
    pg.clock.run_for(65_000)
    wait_for_audio(pg)
    pg.locator(BAR + ' [data-rec-act="stop"]').click()
    expect(pg.locator(BAR + ' [data-rec-act="download"]')).to_be_visible(timeout=15000)
    download_and_discard(pg, expect, url)
    assert len(sent) == 1


def test_a_recording_over_the_cap_is_never_sent_and_can_be_downloaded(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    sent = []
    pg.route(lambda u: "/api/bd/contacts/%d/recordings?" % DANA in u, lambda r: (sent.append(1), r.continue_()))
    start(pg, expect)
    pg.clock.run_for(5_000)
    wait_for_audio(pg)
    # The recording's Blob says it is one byte over 24 MB; its bytes are the fake microphone's own.
    pg.evaluate("""() => {
      const real = Object.getOwnPropertyDescriptor(Blob.prototype, "size").get;
      Object.defineProperty(Blob.prototype, "size", { configurable: true, get() {
        return String(this.type).indexOf("audio/") === 0 ? 24 * 1024 * 1024 + 1 : real.call(this); } });
    }""")
    pg.locator(BAR + ' [data-rec-act="stop"]').click()
    expect(pg.locator(BAR + ' [data-rec-act="download"]')).to_be_visible(timeout=15000)
    expect(pg.locator("#bd-toasts")).to_contain_text(TOO_BIG)
    assert sent == [], "a recording over the cap is never sent"
    download_and_discard(pg, expect, url)


# ── the bar and the tool's top bar ───────────────────────────────────────────────────────────────
REACHABLE = """sel => { const el = document.querySelector(sel); if (!el) return null;
  const b = el.getBoundingClientRect(); if (!b.width) return null;
  const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
  return !!hit && !!hit.closest(sel); }"""


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_the_bar_sits_under_the_tools_top_bar_and_pushes_the_page_down(page_as, expect, viewport):
    _p, pg = page_as(AVERY, viewport)
    title_y = pg.locator("#cd-title").bounding_box()["y"]
    start(pg, expect)
    top = pg.locator("#tw-topbar").bounding_box()
    bar = pg.locator(BAR).bounding_box()
    assert (top["y"], top["height"]) == (0, 52), "the tool's top bar does not move"
    assert bar["y"] == AT_REST, "the red bar starts where the page did, under the tool's top bar"
    assert pg.locator("#cd-title").bounding_box()["y"] == title_y + bar["height"], "the page moves down, uncovered"
    assert pg.evaluate(REACHABLE, "#tw-bell") is True, "the bell is in reach"
    if viewport is PHONE:
        assert pg.evaluate(REACHABLE, "#tw-burger") is True, "the menu is in reach"
    assert sideways(pg) <= 1
    pg.evaluate("document.getElementById('main').style.paddingBottom = '2000px'")   # room to scroll
    pg.evaluate("window.scrollTo(0, 400)")
    assert pg.evaluate("window.scrollY") == 400
    assert pg.locator(BAR).bounding_box()["y"] == STUCK, "scrolled, it stays at the top"
    assert pg.evaluate(REACHABLE, "#tw-bell") is True
    wait_for_audio(pg)
    pg.locator(BAR + ' [data-rec-act="stop"]').click()
    expect(pg.locator(BAR)).to_be_hidden(timeout=15000)


def test_play_fetches_the_address_the_server_gives(env, page_as, expect):
    _base, url, _b = env
    _p, pg = page_as(AVERY)
    start(pg, expect)
    pg.clock.run_for(5_000)
    wait_for_audio(pg)
    pg.locator(BAR + ' [data-rec-act="stop"]').click()
    expect(pg.locator(BAR)).to_be_hidden(timeout=15000)
    iid = recorded_calls(url)[0]["id"]
    served = "/api/bd/interactions/%d/recording" % iid
    probe = served + "?probe=1"

    def rewrite(route):
        resp = route.fetch()
        text = resp.text()
        route.fulfill(response=resp, body=text.replace('"%s"' % served, '"%s"' % probe))
    pg.route(lambda u: "/api/bd/" in u and "/recording" not in u, rewrite)
    asked = []
    pg.on("request", lambda req: "/recording" in req.url and asked.append(req.url.split("/api/bd/", 1)[1]))
    pg.reload()
    entry = pg.locator('[data-interaction="%d"]' % iid)
    entry.locator('[data-act="play"]').click()
    pg.wait_for_function("a => a.src.startsWith('blob:') && a.readyState >= 1 && !a.error",
                         arg=entry.locator(".cd-tl-audio audio").element_handle(), timeout=15000)
    assert asked == ["interactions/%d/recording?probe=1" % iid]
