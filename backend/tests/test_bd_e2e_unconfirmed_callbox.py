"""An Unconfirmed phone or email in the after-a-call box (Part of #1064; Hanz, 2026-12-21: "anywhere where
phone and email are present"), in a real Chromium against the live app on the fixture seed.

#1066 to #1068 marked a value the Nightly search filled in (the caution colour and the warning sign) on the
contact page, the Contacts page and This Week's 10. The after-a-call box still showed the phone plainly: in
its header ("913-555-0101 · 2:14 PM"), and in a follow-up draft's To line. Both now carry the same marking.

The box is a modal sheet, so the sign there shows its words (on hover, keyboard focus and tap) and opens no
confirm box: confirming happens on the contact page, the Contacts page or This Week, as before. The phone
still calls and can still be texted; nothing else changes.

The follow-up routes (draft-followup) are not built yet (Phase 5) and answer 503, so the To line test
answers that one request in the browser with the draft the server will send.
"""
import json

import pytest

from _bd_browser import DESKTOP
from test_bd_e2e_unconfirmed_lists import (  # noqa: F401  (fixtures: env, expect, page_as)
    AVERY, DANA, DANA_EMAIL, DANA_PAGE, DANA_PHONE, DANA_TASK, PAGE_WORDS, PHONE_375, WIDTH_IDS, WIDTHS,
    CAUTION_GROUND, CAUTION_TEXT, big_enough, box, colours, env, expect, mark, open_row, page_as, person_line,
    tip, week)

TIP_ONLY_NAME = "Dana Whitlow's phone: found by search, not confirmed."


def call_box(page_as, viewport=DESKTOP):
    """Avery opens Dana's line on This Week and presses her Call: the after-a-call box opens."""
    pg = week(page_as, AVERY, viewport)
    open_row(pg, DANA_TASK)
    person_line(pg, DANA_TASK, DANA).locator('[data-act="call"]').click()
    sheet = pg.locator("#call-sheet")
    sheet.locator(".call-tiles").wait_for(timeout=15000)
    return pg, sheet


def assert_tip_only_sign(expect, value, name=TIP_ONLY_NAME):
    """The value in the caution style with its warning sign: a real button named for the person and the state,
    which opens nothing (the box is a modal sheet), so it says no "Open to ..." and has no pop-up."""
    expect(value).to_be_visible()
    assert colours(value) == [CAUTION_TEXT, CAUTION_GROUND]
    sign = value.locator("button.unc-sign")
    expect(sign).to_have_accessible_name(name)
    expect(sign).not_to_have_attribute("aria-haspopup", "dialog")
    expect(sign.locator("svg")).to_have_count(1)
    return sign


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_the_call_boxs_header_marks_an_unconfirmed_phone(page_as, expect, viewport):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg, sheet = call_box(page_as, viewport)
    value = sheet.locator(".call-meta .unc-val")
    expect(value).to_contain_text(DANA_PHONE)
    sign = assert_tip_only_sign(expect, value)
    big_enough(sign, viewport)
    # Its words show on keyboard focus (and on hover, and on a tap: BD.tips), over the sheet.
    sign.focus()
    pg.keyboard.press("Shift+Tab")
    pg.keyboard.press("Tab")
    expect(tip(pg)).to_have_text(PAGE_WORDS)
    # Pressing it opens no confirm box under the sheet, and the box stays open.
    sign.click()
    expect(box(pg)).to_have_count(0)
    expect(sheet).to_be_visible()
    expect(sheet.locator('[data-outcome="answered"]')).to_be_visible()


def test_the_call_boxs_header_shows_a_normal_phone_plainly(page_as, expect):
    pg, sheet = call_box(page_as)
    expect(sheet.locator(".call-meta")).to_contain_text(DANA_PHONE)
    expect(sheet.locator(".unc-val")).to_have_count(0)


def test_log_a_call_on_the_contact_page_marks_an_unconfirmed_phone(page_as, expect):
    open_, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = open_("/bd/contact.html?id=%d" % DANA, AVERY)
    pg.locator("#cd-title").wait_for(timeout=15000)
    pg.locator('[data-act="log-menu"]:visible').click()
    pg.get_by_role("menuitem", name="Log a call").click()
    value = pg.locator("#call-sheet .call-meta .unc-val")
    expect(value).to_contain_text(DANA_PHONE)
    assert_tip_only_sign(expect, value)


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_a_follow_up_drafts_to_line_marks_an_unconfirmed_phone_and_email(page_as, expect, viewport):
    """Voicemail: "Send a follow-up?" Email | Text. Text is still on for an Unconfirmed phone, and the
    draft's To line carries the marking; Email's To line too, for an Unconfirmed email."""
    _open, url = page_as
    mark(url, DANA, "phone", "email", source=DANA_PAGE, found=True)
    pg, sheet = call_box(page_as, viewport)
    drafts = {"sms": {"id": 1, "to": "+19135550101", "subject": None, "body": "Sorry I missed you.", "source": "rule"},
              "email": {"id": 2, "to": DANA_EMAIL, "subject": "Following up", "body": "Sorry I missed you.",
                        "source": "rule"}}

    def answer(route):
        ch = json.loads(route.request.post_data or "{}").get("channel")
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"draft": drafts[ch]}))
    pg.route("**/api/bd/interactions/*/draft-followup", answer)
    sheet.locator('[data-outcome="voicemail"]').click()
    fu = sheet.locator("[data-fu]")
    expect(fu).to_be_visible()
    text = fu.locator('[data-act="fu-pick"][data-ch="sms"]')
    expect(text).to_be_enabled()
    text.click()
    to = fu.locator(".call-draft-to-v .unc-val")
    expect(to).to_contain_text(DANA_PHONE)
    big_enough(assert_tip_only_sign(expect, to), viewport)
    fu.locator('[data-act="fu-pick"][data-ch="email"]').click()
    to = fu.locator(".call-draft-to-v .unc-val")
    expect(to).to_contain_text(DANA_EMAIL)
    assert_tip_only_sign(expect, to, "Dana Whitlow's email: found by search, not confirmed.")


PRIYA = 25                                # Avery's, with a missed call (interaction 104) on the fixture seed
PRIYA_PHONE = "785-555-0105"


def sms_draft(pg, to):
    """The follow-up draft route (not built yet, 503) answered in the browser with a Text draft to `to`."""
    body = json.dumps({"draft": {"id": 1, "to": to, "subject": None, "body": "Sorry I missed you.", "source": "rule"}})
    pg.route("**/api/bd/interactions/*/draft-followup",
             lambda route: route.fulfill(status=200, content_type="application/json", body=body))


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_the_contact_pages_follow_up_marks_an_unconfirmed_phone_and_its_sign_opens_nothing(page_as, expect, viewport):
    """The same follow-up, drawn in the contact page (a missed call's "Send a follow-up?" under the step):
    its To line is marked, and its sign acts as it says, words only, the same as in the box and on This
    Week. The page's own handler leaves it alone, so no confirm box opens from a sign with no pop-up."""
    open_, url = page_as
    mark(url, PRIYA, "phone", source="https://cedarcreek.example.com/team", found=True)
    pg = open_("/bd/contact.html?id=%d" % PRIYA, AVERY, viewport)
    pg.locator("#cd-title").wait_for(timeout=15000)
    sms_draft(pg, "+17855550105")
    fu = pg.locator("#cd-fu-slot")
    expect(fu).to_contain_text("Send a follow-up?")
    fu.locator('[data-act="fu-pick"][data-ch="sms"]').click()
    to = fu.locator(".call-draft-to-v .unc-val")
    expect(to).to_contain_text(PRIYA_PHONE)
    sign = assert_tip_only_sign(expect, to, "Priya Nandan's phone: found by search, not confirmed.")
    big_enough(sign, viewport)
    sign.click()
    expect(tip(pg)).to_contain_text("Found by search, not confirmed.")
    expect(box(pg)).to_have_count(0)
    expect(sign).not_to_have_attribute("aria-expanded", "true")
    expect(fu.locator(".call-draft-to-v")).to_be_visible()


def test_a_phone_the_box_fetches_itself_brings_its_mark(page_as, expect):
    """An opener that hands the box a contact with no phone: the box reads the contact once when it opens
    and fills the phone in, and an Unconfirmed one comes with its mark (the header after the save)."""
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = week(page_as, AVERY)
    pg.evaluate("() => window.BDCall.open({contact: {id: %d, name: 'Dana Whitlow'}, canSend: true})" % DANA)
    sheet = pg.locator("#call-sheet")
    sheet.locator('[data-outcome="voicemail"]').click()
    sheet.locator("[data-fu]").wait_for(timeout=15000)
    value = sheet.locator(".call-meta .unc-val")
    expect(value).to_contain_text(DANA_PHONE)
    assert_tip_only_sign(expect, value)
