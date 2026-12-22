"""Calls to check on This Week (#1099, spec #1095; GLOSSARY.md "Calls to check"), in a real Chromium against the live
app on the fixture seed:

  * the week's person's Recorded calls that wait for their check are listed at the top, above Next up: the contact,
    the company, the call's day and the first line of its Call summary, with Accept and Open;
  * Accept from a line takes it off in one click, with no confirm; the list hides once nothing is left; "N of 10
    done" and the rows never move;
  * Open shows the full check box in place: Edit on the summary, the suggested step and the transcript, and Redo
    summary once the transcript was fixed; the new summary shows by itself when Claude has written it;
  * a BD admin on Avery's week may Accept; a BD manager sees the lines without buttons;
  * a call the Call recorder files while the person is elsewhere shows when the tab is shown again;
  * desktop 1280 and phone 375: every control at least 44 px, nothing runs sideways; screenshots when TW_SHOTS
    names a folder (looked at by hand).

The calls are filed by the Call recorder's upload (a curl-shaped client with a recorder key) and summarised by the
summary worker's one step in this process with Claude faked at the runner boundary (test_bd_e2e_recorder's
helpers). The seed (backend/bd/ops/fixture_seed.py), its day pinned to Wed 2026-11-04: Avery Quill (salesperson,
1) with "1 of 3 done"; Devon Hale (manager), Emery Stoll (admin). 23 Marisa Cole (Cottonwood & Sons Paving,
816.555.0103, no next step), 27 Lena Ortiz (Bluestem Logistics, 913-555-0107). Everything is made up.
"""
from __future__ import annotations

import os
import pathlib

import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, reseed, toasts
from test_bd_e2e_recorder import add_key, expect, http, record_call, summarize  # noqa: F401

AVERY = "avery.quill@example.com"
DEVON = "devon.hale@example.com"
EMERY = "emery.stoll@example.com"
MARISA, LENA = 23, 27
PHONE_375 = {"width": 375, "height": 812}
MARISA_SAYS = "Marisa wants the sealer spec sheet.\nCall her after the 15th."
LENA_SAYS = "Lena asked for a quote on the dock floor.\nShe is out until Monday."
MARISA_REPLY = {"summary": MARISA_SAYS, "outcome": "answered",
                "next_step": {"action": "Call Marisa about the sealer", "date": "2026-11-16"}}
LENA_REPLY = {"summary": LENA_SAYS, "outcome": "answered",
              "next_step": {"action": "Send Lena the dock floor quote", "date": "2026-11-09"}}


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, viewport=DESKTOP):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        pg = p.open_signed_in(path)
        pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
        pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)
        return pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


def waiting(env, monkeypatch, who=(MARISA, LENA)):
    """Recorded calls on Marisa and Lena, summarised, waiting for Avery's check. Returns their ids."""
    base, url, _b = env
    add_key(url)
    out = []
    for cid in who:
        phone, words, reply = ({MARISA: ("816.555.0103", "Send me the sealer spec sheet.", MARISA_REPLY),
                                LENA: ("913-555-0107", "Quote the dock floor, please.", LENA_REPLY)})[cid]
        out.append(record_call(env[0], cid, phone, "E2E-WKCHK-%d" % cid, words))
        done = summarize(url, reply, monkeypatch)
        assert done["result"] == "summarized" and done["step"] == "held", done
    return out


def checks(pg):
    return pg.locator("#wk-checks")


def line(pg, iid):
    return pg.locator('#wk-checks [data-check-call="%d"]' % iid)


def shoot(pg, name, at=None):
    folder = os.environ.get("TW_SHOTS")
    if folder:
        pathlib.Path(folder).mkdir(parents=True, exist_ok=True)
        if at is not None:
            at.evaluate("e => e.scrollIntoView({block: 'center'})")
        pg.screenshot(path=str(pathlib.Path(folder) / name))


def test_calls_to_check_sit_above_next_up_accept_takes_a_line_off_and_the_list_hides_when_empty(
        env, page_as, expect, monkeypatch):
    marisa, lena = waiting(env, monkeypatch)
    pg = page_as("/bd/", AVERY)
    dialogs = []
    pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    sec = checks(pg)
    expect(sec).to_be_visible()
    expect(sec.locator("#wk-checks-h")).to_have_text("Calls to check")
    expect(sec.locator(".count")).to_contain_text("2")
    above = pg.evaluate("() => !!(document.querySelector('#wk-checks').compareDocumentPosition("
                        "document.querySelector('#wk-next')) & Node.DOCUMENT_POSITION_FOLLOWING)")
    assert above, "Calls to check sit above Next up"
    top, nxt = sec.bounding_box(), pg.locator("#wk-next").bounding_box()
    assert top["y"] + top["height"] <= nxt["y"], "drawn above Next up too (the tray's row moves down)"
    tray = pg.locator("#wk-tray")
    if tray.is_visible():
        assert top["y"] + top["height"] <= tray.bounding_box()["y"], "and above the tray beside it"
    assert sec.locator("[data-check-call]").evaluate_all("els => els.map(e => +e.dataset.checkCall)") == [marisa, lena]
    first = line(pg, marisa)
    expect(first.locator(".wk-chk-who a")).to_have_text("Marisa Cole")
    expect(first.locator(".wk-chk-co")).to_have_text("Cottonwood & Sons Paving")
    expect(first.locator(".wk-chk-day")).to_have_text("Today")
    expect(first.locator("[data-chk-line]")).to_have_text("Marisa wants the sealer spec sheet.")
    done_words = pg.locator("#summary").inner_text()
    assert "1 of 3" in done_words
    accept = first.get_by_role("button", name="Accept today's call with Marisa Cole")
    assert accept.bounding_box()["height"] >= 44
    shoot(pg, "week-checks-desktop.png", sec)
    accept.click()
    expect(line(pg, marisa)).to_have_count(0)
    expect(toasts(pg)).to_contain_text("Call checked. Its next step is on the contact.")
    expect(sec.locator(".count")).to_contain_text("1")
    assert dialogs == [], "Accept asks nothing"
    line(pg, lena).get_by_role("button", name="Accept today's call with Lena Ortiz").click()
    expect(sec).to_be_hidden()
    expect(sec.locator("[data-check-call]")).to_have_count(0)
    assert pg.locator("#summary").inner_text() == done_words, "the list never moves N of 10 done or the pace"
    expect(pg.locator("[data-task]")).not_to_have_count(0)


def test_open_shows_the_check_box_in_place_with_edit_and_redo_summary(env, page_as, expect, monkeypatch):
    base, url, _b = env
    [marisa] = waiting(env, monkeypatch, who=(MARISA,))
    pg = page_as("/bd/", AVERY)
    ln = line(pg, marisa)
    opener = ln.get_by_role("button", name="Open the call with Marisa Cole")
    expect(opener).to_have_attribute("aria-expanded", "false")
    # A closed line names no box it controls: the box only exists while it is open.
    expect(opener).not_to_have_attribute("aria-controls", "wk-chk-b-%d" % marisa)
    opener.click()
    box = ln.locator("[data-check]")
    expect(box).to_be_visible()
    closer = ln.get_by_role("button", name="Close the call with Marisa Cole")
    expect(closer).to_have_attribute("aria-expanded", "true")
    expect(closer).to_have_attribute("aria-controls", "wk-chk-b-%d" % marisa)
    expect(pg.locator("#wk-chk-b-%d" % marisa)).to_have_count(1)
    expect(box.locator(".cd-check-wait")).to_have_text("Waiting for you to check")
    expect(box.locator("[data-chk-summary]")).to_have_text(MARISA_SAYS)
    expect(box.locator("[data-chk-step]")).to_have_text("Call Marisa about the sealer, Mon, Nov 16")
    text = box.inner_text().lower()
    assert text.index("call summary") < text.index("suggested next step") < text.index("transcript")
    expect(box.locator(".cd-tl-transcript")).to_be_hidden()
    box.get_by_role("button", name="Transcript", exact=True).click()
    expect(box.locator(".cd-tl-transcript")).to_contain_text("sealer spec sheet")
    # Fix a misheard word in the summary: the line follows.
    box.get_by_role("button", name="Edit the call summary").click()
    box.locator("textarea").fill("Marisa wants the Jayhawk sealer spec sheet.\nCall her after the 15th.")
    box.get_by_role("button", name="Save").click()
    expect(toasts(pg)).to_contain_text("Call summary saved.")
    expect(ln.locator("[data-chk-line]")).to_have_text("Marisa wants the Jayhawk sealer spec sheet.")
    expect(box.locator("[data-chk-edited]")).to_contain_text("Edited by Avery Quill today")
    # The step, changed before Accept.
    box.get_by_role("button", name="Edit the suggested next step").click()
    box.locator('[data-field="recaction"]').fill("Call Marisa about the Jayhawk sealer")
    box.locator('[data-act="rec-save"]').click()
    expect(box.locator("[data-chk-step]")).to_have_text("Call Marisa about the Jayhawk sealer, Mon, Nov 16")
    # Fix the transcript, then Redo summary: Claude writes a new summary, and it shows by itself.
    box.get_by_role("button", name="Edit the transcript").click()
    box.locator("textarea").fill("Hi, it's Avery at Treadwell.\nSend me the Jayhawk sealer spec sheet.")
    box.get_by_role("button", name="Save").click()
    expect(toasts(pg)).to_contain_text("Transcript saved.")
    shoot(pg, "week-checks-box-desktop.png", box)
    box.get_by_role("button", name="Redo summary").click()
    expect(box.locator("[data-chk-summary]")).to_have_text("Claude is writing a new summary.")
    expect(box.get_by_role("button", name="Accept")).to_have_count(0)
    new = {"summary": "Marisa wants the Jayhawk sealer spec sheet.", "outcome": "answered",
           "next_step": {"action": "Send Marisa the Jayhawk spec sheet", "date": "2026-11-10"}}
    assert summarize(url, new, monkeypatch)["step"] == "held"
    expect(box.locator("[data-chk-summary]")).to_have_text(new["summary"], timeout=20000)
    expect(box.locator("[data-chk-step]")).to_have_text("Send Marisa the Jayhawk spec sheet, Tue, Nov 10")
    box.get_by_role("button", name="Accept").click()
    expect(checks(pg)).to_be_hidden()
    expect(toasts(pg)).to_contain_text("Call checked.")


def test_a_bd_admin_may_accept_on_averys_week_and_a_manager_sees_the_lines_without_buttons(
        env, page_as, expect, monkeypatch):
    marisa, lena = waiting(env, monkeypatch)
    mgr = page_as("/bd/?owner=1", DEVON)
    sec = checks(mgr)
    expect(sec.locator("[data-check-call]")).to_have_count(2)
    expect(sec.locator(".wk-chk-sub")).to_have_text("Waiting for Avery Quill to check.")
    expect(sec.locator("button")).to_have_count(0)
    expect(line(mgr, marisa).locator("[data-chk-line]")).to_have_text("Marisa wants the sealer spec sheet.")
    adm = page_as("/bd/?owner=1", EMERY)
    line(adm, marisa).get_by_role("button", name="Open the call with Marisa Cole").click()
    expect(line(adm, marisa).locator(".cd-check-wait")).to_have_text("Waiting for Avery Quill to check")
    line(adm, lena).get_by_role("button", name="Accept today's call with Lena Ortiz").click()
    expect(line(adm, lena)).to_have_count(0)
    expect(line(adm, marisa)).to_have_count(1)


def test_a_call_the_recorder_files_while_away_shows_once_the_tab_is_shown_again(env, page_as, expect, monkeypatch):
    pg = page_as("/bd/", AVERY)
    expect(checks(pg)).to_be_hidden()
    [marisa] = waiting(env, monkeypatch, who=(MARISA,))
    pg.wait_for_timeout(500)
    expect(checks(pg)).to_be_hidden()                        # nothing read yet: the tab never left
    pg.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")   # back from the phone app
    expect(line(pg, marisa)).to_be_visible()
    expect(line(pg, marisa).locator("[data-chk-line]")).to_have_text("Marisa wants the sealer spec sheet.")


def test_a_call_whose_summary_is_still_coming_has_no_one_click_accept_and_its_line_follows_by_itself(
        env, page_as, expect, monkeypatch):
    # Filed by the recorder, not summarised yet: Accept from the line would let Claude's step land unchecked once the
    # summary comes (Q1/Q2), so the line has only Open; the box still has Accept, in case Claude never answers.
    base, url, _b = env
    add_key(url)
    marisa = record_call(base, MARISA, "816.555.0103", "E2E-WKCHK-COMING", "Send me the sealer spec sheet.")
    pg = page_as("/bd/", AVERY)
    ln = line(pg, marisa)
    expect(ln.locator("[data-chk-line]")).to_have_text("Claude is writing the summary.")
    expect(ln.locator('[data-act="chk-accept"]')).to_have_count(0)
    shoot(pg, "week-checks-coming-desktop.png", checks(pg))
    ln.get_by_role("button", name="Open the call with Marisa Cole").click()
    expect(ln.locator("[data-check]").get_by_role("button", name="Accept today's call with Marisa Cole")).to_have_count(1)
    ln.get_by_role("button", name="Close the call with Marisa Cole").click()
    # Claude's summary lands: the line shows it, and its one-click Accept, without a reload.
    assert summarize(url, MARISA_REPLY, monkeypatch)["step"] == "held"
    expect(ln.locator("[data-chk-line]")).to_have_text("Marisa wants the sealer spec sheet.", timeout=20000)
    expect(ln.get_by_role("button", name="Accept today's call with Marisa Cole")).to_have_count(1)


def test_after_accept_from_the_keyboard_focus_stays_on_the_next_lines_accept(env, page_as, expect, monkeypatch):
    marisa, lena = waiting(env, monkeypatch)
    pg = page_as("/bd/", AVERY)
    accept = line(pg, marisa).get_by_role("button", name="Accept today's call with Marisa Cole")
    accept.focus()
    with pg.expect_response(lambda r: "/api/bd/week" in r.url and r.request.method == "GET"):
        pg.keyboard.press("Enter")
    expect(line(pg, marisa)).to_have_count(0)
    pg.wait_for_timeout(800)          # the week's redraw after the read
    assert pg.evaluate("() => document.activeElement && document.activeElement.getAttribute('aria-label')") == \
        "Accept today's call with Lena Ortiz"


def test_accept_on_a_line_takes_it_off_while_another_calls_box_is_being_edited(env, page_as, expect, monkeypatch):
    marisa, lena = waiting(env, monkeypatch)
    pg = page_as("/bd/", AVERY)
    sec = checks(pg)
    ln = line(pg, marisa)
    ln.get_by_role("button", name="Open the call with Marisa Cole").click()
    box = ln.locator("[data-check]")
    box.get_by_role("button", name="Edit the call summary").click()
    box.locator("textarea").fill("Marisa wants the Jayhawk sealer spec sheet.")
    line(pg, lena).get_by_role("button", name="Accept today's call with Lena Ortiz").click()
    expect(toasts(pg)).to_contain_text("Call checked.")
    expect(line(pg, lena)).to_have_count(0)
    expect(sec.locator(".count")).to_contain_text("1")
    # The edit in the open box is left as it was, words and all.
    expect(box.locator("textarea")).to_have_value("Marisa wants the Jayhawk sealer spec sheet.")
    box.get_by_role("button", name="Cancel").click()
    expect(box.locator("[data-chk-summary]")).to_have_text(MARISA_SAYS)
    expect(line(pg, lena)).to_have_count(0)


def test_the_wait_for_claudes_summary_stops_when_another_persons_week_is_picked(env, page_as, expect, monkeypatch):
    # Avery fixed her call's transcript and pressed Redo summary, so her week is read again every few seconds while
    # Claude writes. Emery picks Blair's week: that wait is Avery's, so it stops (a late read of it could drop the
    # pick's own answer).
    base, _url, _b = env
    [marisa] = waiting(env, monkeypatch, who=(MARISA,))
    avery = {"Authorization": "Bearer test:" + AVERY}
    status, body = http(base, "PATCH", "/api/bd/interactions/%d" % marisa,
                        {"transcript": "Hi, it's Avery at Treadwell.\nSend me the Jayhawk sealer spec sheet."}, headers=avery)
    assert status == 200, body
    status, body = http(base, "POST", "/api/bd/interactions/%d/redo-summary" % marisa, headers=avery)
    assert status == 200, body
    pg = page_as("/bd/?owner=1", EMERY)
    expect(line(pg, marisa).locator("[data-chk-line]")).to_have_text("Claude is writing a new summary.")
    reads = []
    pg.on("request", lambda r: reads.append(r.url) if "/api/bd/week?" in r.url and r.method == "GET" else None)
    with pg.expect_response(lambda r: "/api/bd/week?" in r.url and "owner=2" in r.url):
        pg.locator("#owner-pick").select_option("2")
    expect(checks(pg)).to_be_hidden()
    picked = len(reads)
    pg.wait_for_timeout(9500)         # past the 8-second read
    assert len(reads) == picked, "no read of the week after the pick: %r" % reads


def test_on_a_phone_every_control_is_full_size_and_nothing_runs_sideways(env, page_as, expect, monkeypatch):
    marisa, _lena = waiting(env, monkeypatch)
    pg = page_as("/bd/", AVERY, viewport=PHONE_375)
    ln = line(pg, marisa)
    expect(ln).to_be_visible()
    for name in ("Accept today's call with Marisa Cole", "Open the call with Marisa Cole"):
        assert ln.get_by_role("button", name=name).bounding_box()["height"] >= 44, name
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth"), "nothing runs sideways"
    shoot(pg, "week-checks-phone.png", checks(pg))
    ln.get_by_role("button", name="Open the call with Marisa Cole").click()
    box = ln.locator("[data-check]")
    expect(box).to_be_visible()
    for b in box.locator("button").all():
        if b.is_visible():
            assert b.bounding_box()["height"] >= 44, b.inner_text()
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    shoot(pg, "week-checks-box-phone.png", box)
