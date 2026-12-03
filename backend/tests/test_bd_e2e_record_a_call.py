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
  * a failed upload keeps the recording on the page with "Upload failed · Try again", and Try again
    saves that same recording once;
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
                         run_sql, sideways)

AVERY = "avery.quill@example.com"
CASEY = "casey.moret@example.com"
DEVON = "devon.hale@example.com"
EMERY = "emery.stoll@example.com"
DANA = 21
CONTACT = "/bd/contact.html?id=%d" % DANA
# The page's clock: the seed's Wednesday, early, so the CRM's clock is never behind it.
T0 = "2026-11-04T06:00:00-06:00"
BAR = "#bd-recbar"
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
    assert box["y"] == 0 and box["width"] <= viewport["width"], "a bar along the top of the window"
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
    assert bar_text(pg) == "Recording of Dana Whitlow not saved · Upload failed · Try again"
    assert recorded_calls(url) == []
    retry.click()
    expect(pg.locator(BAR)).to_be_hidden(timeout=15000)
    calls = recorded_calls(url)
    assert len(calls) == 1 and calls[0]["duration_s"] == 65
    assert len(sent) == 2 and sent[0] == sent[1], "the same recording, under the same id, sent again"
    expect(pg.locator('[data-interaction="%d"] [data-act="play"]' % calls[0]["id"])).to_be_visible()
