"""Draft email waits until the email is confirmed (#1068, spec #1064 decision 7 and settled question 8), in a
real Chromium against the live app on the fixture seed.

The Gmail routes are answered in the browser (test_bd_e2e_gmail.py's Gmail stand-in), so Draft email is
on and Google is never reached; the contact, its Unconfirmed email and Confirmed / Wrong, remove are the
real server's. The Nightly search (#1069) is not built yet, so each test writes what it leaves behind by
SQL (test_bd_e2e_unconfirmed.py's filled): an automatic run, a 'filled' Found detail, and the same value
in the contact's Email.

While the email is unconfirmed, the header's Draft email and each call's Draft follow-up email stay on,
read "Confirm the email first" and open the confirm box, never the draft sheet; arriving from a link that
opens the draft (the Contacts page's, or the way back from Connect Gmail) opens the confirm box too. The
envelope is hidden and the email is text (settled question 8). After Confirmed, Draft email works as before,
with no page reload.

  21 Dana Whitlow (Avery's), dana.whitlow@prairieridge.example.com, call 101 with a summary. Made up.
"""
import os
import re

import pytest

from _bd_browser import DESKTOP, Page, reseed, run_sql, toasts
from test_bd_e2e_gmail import (AVERY, CALL, CONNECTED, DANA, EMAIL, LIST, LIST_OPEN, NOT_YET, Gmail,  # noqa: F401
                               env, expect)
from test_bd_e2e_unconfirmed import filled

PHONE_375 = {"width": 375, "height": 812}
DANA_EMAIL = EMAIL["to"]
CONFIRM_FIRST = "Confirm the email first"
NO_EMAIL_WHY = "Add an email address for Dana in Details first."
SHOTS = os.environ.get("BD_E2E_SHOTS")   # a folder to keep screenshots of the looks in (for a PR), else none


@pytest.fixture
def open_as(env):
    """open_as(path, gmail, viewport, wait) -> (Page, page), with Dana's email an Unconfirmed email."""
    base, url, b = env
    reseed(url)
    filled(url, DANA, "email", DANA_EMAIL, DANA_EMAIL)
    opened = []

    def _open(path, gmail, viewport=DESKTOP, wait="#cd-title"):
        p = Page(b, base, viewport, email=AVERY)
        opened.append(p)
        p.page.route(re.compile(r"/api/bd/(gmail(/.*)?|(interactions|contacts)/\d+/gmail-(draft(/preview)?|compose))(\?.*)?$"),
                     gmail.answer)
        p.ctx.route(re.compile(r"^https://mail\.google\.com/"),
                    lambda r: r.fulfill(status=200, content_type="text/html", body="<title>Gmail</title>"))
        pg = p.open_signed_in(path)
        if wait:
            pg.locator(wait).wait_for(timeout=15000)
        return p, pg
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == [], p.bd_errors()
        p.close()


def contact_page(extra=""):
    return "/bd/contact.html?id=%d%s" % (DANA, extra)


def header_draft(pg):
    return pg.locator('.cd-head [data-act="gmail-draft"][data-entry="contact"]')


def call_draft(pg):
    return pg.locator('[data-act="gmail-draft"][data-entry="%d"]' % CALL)


def box(pg):
    return pg.get_by_role("dialog", name="Email not confirmed")


def sheet(pg):
    return pg.locator("#cd-gd-sheet")


def asked_claude(g):
    return [p for _m, p, _b in g.asked if p.endswith("/gmail-draft/preview")]


def no_draft_opened(pg, g, expect):
    expect(sheet(pg)).to_have_count(0)
    expect(pg.get_by_role("alertdialog")).to_have_count(0)         # never "Connect your Gmail once" either
    assert asked_claude(g) == [] and g.posts("/gmail-draft") == [] and g.posts("/gmail/connect") == []


def shot(pg, name):
    if SHOTS:
        pg.screenshot(path="%s/%s.png" % (SHOTS, name))


# ── the two buttons ──────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("status", [CONNECTED, NOT_YET], ids=["connected", "not_connected"])
def test_the_header_draft_reads_confirm_the_email_first_and_opens_the_confirm_box(open_as, expect, status):
    open_, url = open_as
    g = Gmail(url, status)
    _p, pg = open_(contact_page(), g)
    btn = header_draft(pg)
    expect(btn).to_have_text(CONFIRM_FIRST)
    expect(btn).to_be_enabled()
    expect(btn).to_have_accessible_name(re.compile("^" + CONFIRM_FIRST))
    expect(btn).to_have_attribute("aria-haspopup", "dialog")
    expect(pg.locator("#cd-gd-why-contact")).to_have_count(0)        # on, so no reason beside it
    shot(pg, "contact-desktop-header")
    btn.click()
    dlg = box(pg)
    expect(dlg).to_be_visible()
    expect(dlg).to_contain_text(DANA_EMAIL)
    expect(dlg.get_by_role("button", name="Confirmed")).to_be_focused()
    expect(btn).to_have_attribute("aria-expanded", "true")
    shot(pg, "contact-desktop-confirm-box")
    no_draft_opened(pg, g, expect)
    pg.keyboard.press("Escape")
    expect(dlg).to_have_count(0)
    expect(btn).to_be_focused()


def test_a_calls_draft_follow_up_email_reads_confirm_the_email_first_and_opens_the_confirm_box(open_as, expect):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    _p, pg = open_(contact_page(), g)
    btn = call_draft(pg)
    expect(btn).to_have_text(CONFIRM_FIRST)
    expect(btn).to_be_enabled()
    expect(btn).to_have_accessible_name(re.compile("^" + CONFIRM_FIRST))
    expect(pg.locator("#cd-gd-why-%d" % CALL)).to_have_count(0)
    btn.scroll_into_view_if_needed()
    shot(pg, "contact-desktop-call-button")
    btn.click()
    expect(box(pg)).to_be_visible()
    no_draft_opened(pg, g, expect)
    pg.keyboard.press("Escape")
    expect(btn).to_be_focused()


def test_confirmed_from_the_box_turns_draft_email_on_without_a_reload(open_as, expect):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    _p, pg = open_(contact_page(), g)
    pg.evaluate("() => { window.__notReloaded = true; }")
    header_draft(pg).click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(box(pg)).to_have_count(0)
    expect(toasts(pg)).to_contain_text("Email confirmed.")
    btn = header_draft(pg)
    expect(btn).to_have_text("Draft email")
    expect(btn).to_be_focused()
    expect(call_draft(pg)).to_have_text("Draft follow-up email")
    assert pg.evaluate("() => window.__notReloaded === true"), "the same page, never reloaded"
    btn.click()
    s = sheet(pg)
    expect(s).to_be_visible()
    expect(s.get_by_label("Subject")).to_have_value("Spring floor schedule")
    assert asked_claude(g) == ["/api/bd/contacts/%d/gmail-draft/preview" % DANA]
    [row] = run_sql(url, "select status from found_details where contact_id = %s", (DANA,))
    assert (row["status"] if isinstance(row, dict) else row[0]) == "used"


def test_wrong_remove_from_the_box_leaves_no_email_and_draft_email_off(open_as, expect):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    _p, pg = open_(contact_page(), g)
    call_draft(pg).click()
    box(pg).get_by_role("button", name="Wrong, remove").click()
    expect(toasts(pg)).to_contain_text("Email removed.")
    expect(header_draft(pg)).to_be_disabled()
    expect(pg.locator("#cd-gd-why-contact")).to_contain_text(NO_EMAIL_WHY[:-1])    # "..., or press Find email."
    expect(call_draft(pg)).to_be_disabled()
    expect(pg.locator("#cd-gd-why-%d" % CALL)).to_have_text(NO_EMAIL_WHY)
    expect(pg.locator("#cd-hist-h")).to_be_focused()                 # the button it came from is off now
    no_draft_opened(pg, g, expect)


def test_on_a_phone_the_button_is_44px_and_the_box_is_a_sheet_at_the_bottom(open_as, expect):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    _p, pg = open_(contact_page(), g, viewport=PHONE_375)
    btn = header_draft(pg)
    expect(btn).to_have_text(CONFIRM_FIRST)
    assert btn.bounding_box()["height"] >= 44
    shot(pg, "contact-phone-header")
    btn.click()
    dlg = box(pg)
    expect(dlg).to_be_visible()
    rect = dlg.bounding_box()
    assert abs(rect["y"] + rect["height"] - PHONE_375["height"]) <= 2 and rect["width"] >= PHONE_375["width"] - 2
    shot(pg, "contact-phone-confirm-box")
    no_draft_opened(pg, g, expect)


# ── arriving from a link that opens the draft ────────────────────────────────────────────────────
@pytest.mark.parametrize("extra,anchor", [
    ("&draft=contact", "header"),
    ("&draft=contact&gmail=connected", "header"),
    ("&draft=%d&gmail=connected" % CALL, "call"),
], ids=["contacts_list_link", "back_from_connect_header", "back_from_connect_call"])
def test_arriving_from_a_link_that_opens_the_draft_opens_the_confirm_box(open_as, expect, extra, anchor):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    _p, pg = open_(contact_page(extra), g)
    dlg = box(pg)
    expect(dlg).to_be_visible()
    expect(dlg.get_by_role("button", name="Confirmed")).to_be_focused()
    no_draft_opened(pg, g, expect)
    search = pg.evaluate("() => location.search")
    assert "draft=" not in search, "the address forgets draft=: %s" % search
    pg.keyboard.press("Escape")
    expect(header_draft(pg) if anchor == "header" else call_draft(pg)).to_be_focused()


def test_the_contacts_page_draft_link_opens_the_confirm_box_on_the_contact_page(open_as, expect):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    _p, pg = open_(LIST, g, wait=LIST_OPEN)
    row = pg.locator('.ct-person[data-contact="%d"]' % DANA)
    link = row.locator(".ct-p-email .ct-p-draft")
    expect(link).to_have_attribute("aria-label", "Confirm the email first: Draft email to Dana Whitlow")
    expect(link).to_have_attribute("title", CONFIRM_FIRST)
    expect(row.locator("a.ct-p-mail")).to_have_count(0)               # the email is text, not a Gmail link
    shot(pg, "contacts-desktop-row")
    link.click()
    pg.locator("#cd-title").wait_for(timeout=15000)
    expect(box(pg)).to_be_visible()
    no_draft_opened(pg, g, expect)


# ── the envelope, the Details email and the Contacts page email (settled question 8) ─────────────
def test_the_envelope_is_hidden_and_the_email_is_text_until_it_is_confirmed(open_as, expect):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    _p, pg = open_(contact_page(), g)
    expect(pg.locator('.cd-head [data-act="mail-out"]')).to_have_count(0)
    expect(pg.locator('#cd-details [data-act="mail-detail"]')).to_have_count(0)
    expect(pg.locator("#cd-details .unc-val")).to_contain_text(DANA_EMAIL)
    expect(pg.locator('.cd-head [data-act="sms-out"]')).to_have_count(1)    # the rest of the row is there
    header_draft(pg).click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(pg.locator('.cd-head [data-act="mail-out"]')).to_have_count(1)
    expect(pg.locator('#cd-details [data-act="mail-detail"]')).to_have_count(1)
    assert g.posts("/gmail-compose") == []


# ── a page that is out of date ───────────────────────────────────────────────────────────────────
def test_a_stale_page_shows_the_servers_refusal_and_reads_the_contact_again(open_as, expect):
    """The page was drawn before the Nightly search filled the email: Draft email still reads normal. The
    server refuses the preview with Confirm the email first; the sheet says so, and the header catches up."""
    open_, url = open_as
    run_sql(url, "update found_details set status = 'shown' where contact_id = %s", (DANA,))
    g = Gmail(url, CONNECTED)
    g.preview = {"status": 409, "body": {"ok": False, "code": "conflict", "message": "Confirm the email first.",
                                         "fields": {"to": "Confirm the email first."}}}
    p, pg = open_(contact_page(), g)
    expect(header_draft(pg)).to_have_text("Draft email")
    run_sql(url, "update found_details set status = 'filled' where contact_id = %s", (DANA,))
    header_draft(pg).click()
    s = sheet(pg)
    expect(s.locator("#cd-gd-err")).to_contain_text("Confirm the email first.")
    s.get_by_role("button", name="Close").first.click()
    expect(s).to_have_count(0)
    expect(header_draft(pg)).to_have_text(CONFIRM_FIRST)
    assert p.http == [(409, "/api/bd/contacts/%d/gmail-draft/preview" % DANA)], p.http
    p.http.clear()                                                     # the one refusal this test expects
