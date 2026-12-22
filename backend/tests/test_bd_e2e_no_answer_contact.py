"""The No-answer email from the contact page, and the "I sent it" email that is the round's email (#992, BD auto
email 4/7), in a real Chromium against the live app on the fixture seed (business day Wed 2026-11-04; release day
pinned to Tue 2026-11-03, after the seed's voicemail 102 to Dana, so the miss logged here reaches the count).

What is proven here, on the real server's counting:

  * on Dana's contact page, a try that reaches the count, logged from the Log menu or the Call button, hides the
    call box's "Send a follow-up?" card and the page's own missed-call card, and the pop-up opens by itself,
    already written, once the call box has closed; closed unsaved, the header keeps "Email to write" with Write
    the email, which opens it again;
  * an admin logging the same miss on Avery's contact gets no pop-up and no old follow-up card, the missed-call
    card is hidden for them too, and the header says whose it is with no button;
  * an assistant sees whose email it is and has no button;
  * an "I sent it" email that reaches the count opens no pop-up, on This Week and on the contact page, and the
    row stays open with no "Email to write";
  * the shots for the issue: the contact page header with the email due, desktop 1280 and phone 375.

The routes are test_bd_e2e_no_answer_email.py's: the live app runs with Gmail drafts on (GMAIL_ON) and Avery
connected by SQL; the two No-answer routes and GET /api/bd/gmail are answered inside the browser. Google is never
reached. The rules themselves are test_bd_no_answer_kinds.py's, at the HTTP seam.
"""
import os
import re

import pytest

from _bd_browser import DESKTOP, PHONE, Page, api, reseed, run_sql
from test_bd_e2e_no_answer_email import (AVERY, DANA, DANA_C, EMERY, PRAIRIE, WORDS, NoAnswer, call_sheet,  # noqa: F401
                                         connect_gmail, draft, env, expect)

CASEY = "casey.moret@example.com"         # assistant
PHONE_375 = dict(PHONE, width=375)
SHOTS = os.environ.get("BD_SHOTS_DIR")    # set by hand to keep the screenshots for the PR


@pytest.fixture
def open_as(env):
    """open_as(email, path, viewport) -> (page, NoAnswer), release day pinned, Avery's Gmail connected."""
    base, url, b = env
    reseed(url)
    run_sql(url, "insert into settings (key, value) values ('no_answer_tries_from', to_jsonb('2026-11-03'::text))")
    connect_gmail(url)
    opened = []

    def _open(email, path, viewport=DESKTOP):
        na = NoAnswer(url)
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        p.page.route(re.compile(r"/api/bd/(gmail|no-answer-emails(/preview)?)(\?.*)?$"), na.answer)
        pg = p.open_signed_in(path)
        if path.startswith("/bd/contact.html"):
            pg.wait_for_selector("#cd-title", timeout=15000)
        else:
            pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
            pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)
        return pg, na
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


CONTACT = "/bd/contact.html?id=%d" % DANA_C


def missed_card(pg):
    return pg.locator("#cd-fu-slot")


def log_menu(pg, act):
    pg.locator('[data-act="log-menu"]:visible').first.click()
    pg.locator('.menu [data-act="%s"]' % act).click()
    expect_sheet = call_sheet(pg)
    expect_sheet.wait_for(state="visible")
    return expect_sheet


def log_miss(pg, expect, how):
    """Log "No answer" on Dana from the Log menu or the Call button; the call box stays on its saved state."""
    sheet = log_menu(pg, "log-call") if how == "log" else None
    if how == "call":
        pg.locator('#cd-next [data-act="call"]').click()
        sheet = call_sheet(pg)
    sheet.locator('[data-outcome="no_answer"]').click()
    expect(sheet.locator("[data-saved]")).to_contain_text("Saved as No answer.")
    return sheet


@pytest.mark.parametrize("viewport, how", [(DESKTOP, "call"), (DESKTOP, "log"), (PHONE_375, "log")],
                         ids=["desktop-call", "desktop-log", "phone-log"])
def test_a_miss_on_the_contact_page_opens_the_no_answer_email_once_the_call_box_closes(open_as, expect, viewport, how):
    _open, url = open_as
    pg, na = _open(AVERY, CONTACT, viewport)
    # Before: Monday's voicemail (before release day) still has its missed-call card.
    expect(missed_card(pg)).to_be_visible()
    expect(pg.locator("#cd-na")).to_have_count(0)
    sheet = log_miss(pg, expect, how)
    # One question, not two: the call box's own follow-up card is hidden while the email is due.
    expect(sheet.locator("[data-fu]")).to_have_count(0)
    expect(sheet.locator('[data-act="fu-pick"]')).to_have_count(0)
    pg.wait_for_timeout(400)
    expect(draft(pg)).to_have_count(0)
    assert na.paths("/api/bd/no-answer-emails/preview") == []
    sheet.locator('[data-act="close"]').click()
    expect(sheet).to_be_hidden()
    s = draft(pg)
    expect(s.get_by_role("heading", name="No-answer email to Dana")).to_be_visible()
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    expect(s.get_by_label("Email", exact=True)).to_have_value(WORDS["body"])
    assert na.paths("/api/bd/no-answer-emails/preview") == [{"contact_id": DANA_C}]
    # The page's missed-call card is hidden while the email is due.
    expect(missed_card(pg)).to_be_hidden()
    if SHOTS:
        pg.screenshot(path=os.path.join(SHOTS, "contact-popup-%s.png" % ("phone" if viewport is PHONE_375 else "desktop")))
    # Closed unsaved: the header keeps "Email to write" and Write the email opens it again on the same words.
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nSorry I missed you.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    head = pg.locator("#cd-na")
    expect(head).to_contain_text("Email to write")
    btn = head.get_by_role("button", name="Write the email to Dana Whitlow")
    expect(btn).to_be_visible()
    if viewport is PHONE_375:
        box = btn.bounding_box()
        assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= 375, box
    if SHOTS:
        pg.evaluate("() => document.fonts.ready.then(() => true)")
        pg.screenshot(path=os.path.join(SHOTS, "contact-email-to-write-%s.png" % (
            "phone" if viewport is PHONE_375 else "desktop")))
    pg.wait_for_timeout(300)
    expect(draft(pg)).to_have_count(0)
    btn.click()
    expect(draft(pg).get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nSorry I missed you.")
    assert len(na.paths("/api/bd/no-answer-emails/preview")) == 1, "the kept words open without asking Claude"


def test_save_from_the_contact_page_leaves_the_row_open_and_offers_mark_done(open_as, expect):
    _open, url = open_as
    pg, na = _open(AVERY, CONTACT)
    log_miss(pg, expect, "call").locator('[data-act="close"]').click()
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("heading", name="Saved to your Gmail drafts")).to_be_visible()
    row = [r for r in api(pg, "/api/bd/week")["week"]["rows"] if r["company"]["id"] == PRAIRIE][0]
    assert row["status"] == "open", row
    s.get_by_role("button", name="Mark Prairie Ridge Builders LLC Done").click()
    expect(s).to_have_count(0)
    row = [r for r in api(pg, "/api/bd/week")["week"]["rows"] if r["company"]["id"] == PRAIRIE][0]
    assert row["status"] == "done", row
    expect(pg.locator("#cd-na")).to_have_count(0)


def test_an_admin_logging_on_averys_contact_gets_no_pop_up_and_no_old_follow_up_card(open_as, expect):
    _open, url = open_as
    pg, na = _open(EMERY, CONTACT)
    expect(missed_card(pg)).to_be_visible()
    sheet = log_miss(pg, expect, "call")
    expect(sheet.locator("[data-fu]")).to_have_count(0)
    expect(sheet.locator('[data-act="fu-pick"]')).to_have_count(0)
    sheet.locator('[data-act="close"]').click()
    expect(sheet).to_be_hidden()
    pg.wait_for_timeout(600)
    expect(draft(pg)).to_have_count(0)
    assert na.paths("/api/bd/no-answer-emails/preview") == []
    expect(missed_card(pg)).to_be_hidden()
    head = pg.locator("#cd-na")
    expect(head).to_contain_text("Email to write (Avery's)")
    expect(head.locator(".cd-na-btn")).to_have_count(0)


def test_an_assistant_sees_whose_email_it_is_and_has_no_button(open_as, expect):
    _open, url = open_as
    run_sql(url, "insert into interactions (contact_id, user_id, kind, direction, outcome, occurred_at)"
                 " values (%s, 1, 'call', 'out', 'no_answer', '2026-11-04 10:00:00-06')", (DANA_C,))
    pg, na = _open(CASEY, CONTACT)
    head = pg.locator("#cd-na")
    expect(head).to_contain_text("Email to write (Avery's)")
    expect(head.locator(".cd-na-btn")).to_have_count(0)
    pg.wait_for_timeout(400)
    expect(draft(pg)).to_have_count(0)


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["desktop", "phone"])
def test_an_i_sent_it_email_that_reaches_the_count_opens_nothing_on_this_week(open_as, expect, viewport):
    _open, url = open_as
    pg, na = _open(AVERY, "/bd/", viewport)
    nd = pg.locator('[data-task="%d"]' % DANA)
    if viewport is PHONE_375:
        nd.locator('[data-act="toggle"]').click()
    nd.locator('[data-act="more"]:visible').first.click()
    pg.locator('.menu [data-act="log-message"]').click()
    sheet = call_sheet(pg)
    expect(sheet.locator('[data-act="msg-dir"][data-dir="out"]')).to_have_attribute("aria-pressed", "true")
    sheet.locator('[data-outcome="email"]').click()
    expect(sheet.locator("[data-saved]")).to_contain_text("Saved as Email to Dana.")
    sheet.locator('[data-act="close"]').click()
    expect(sheet).to_be_hidden()
    pg.wait_for_timeout(600)
    expect(draft(pg)).to_have_count(0)
    assert na.paths("/api/bd/no-answer-emails/preview") == []
    expect(pg.locator('[data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")
    expect(pg.locator(".wk-na")).to_have_count(0)
    row = [r for r in api(pg, "/api/bd/week")["week"]["rows"] if r["company"]["id"] == PRAIRIE][0]
    assert (row["no_answer_email"]["state"], row["no_answer_email"]["kind"]) == ("saved", "own_email"), row


def test_an_i_sent_it_email_that_reaches_the_count_opens_nothing_on_the_contact_page(open_as, expect):
    _open, url = open_as
    pg, na = _open(AVERY, CONTACT)
    sheet = log_menu(pg, "log-message")
    sheet.locator('[data-outcome="email"]').click()
    expect(sheet.locator("[data-saved]")).to_contain_text("Saved as Email to Dana.")
    sheet.locator('[data-act="close"]').click()
    expect(sheet).to_be_hidden()
    pg.wait_for_timeout(600)
    expect(draft(pg)).to_have_count(0)
    assert na.paths("/api/bd/no-answer-emails/preview") == []
    expect(pg.locator("#cd-na")).to_have_count(0)


def test_a_due_email_never_shown_opens_by_itself_once_on_the_contact_page(open_as, expect):
    _open, url = open_as
    run_sql(url, "insert into interactions (contact_id, user_id, kind, direction, outcome, occurred_at)"
                 " values (%s, 1, 'call', 'out', 'no_answer', '2026-11-04 10:00:00-06')", (DANA_C,))
    pg, na = _open(AVERY, CONTACT)
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    pg.reload()
    pg.wait_for_selector("#cd-title", timeout=15000)
    expect(pg.locator("#cd-na")).to_contain_text("Email to write")
    pg.wait_for_timeout(600)
    expect(draft(pg)).to_have_count(0)                  # shown once: the reload does not open it again
    assert len(na.paths("/api/bd/no-answer-emails/preview")) == 1


def test_a_text_logged_from_the_text_link_opens_the_no_answer_email(open_as, expect):
    """The Text link, then "Did you send something?" Log it: a text we sent is the try that reaches the count, so
    the pop-up opens by itself, already written (a text is never the round's email)."""
    _open, url = open_as
    pg, na = _open(AVERY, CONTACT)
    pg.evaluate("() => document.querySelector('[data-act=\"sms-out\"]').addEventListener('click', e => e.preventDefault())")
    pg.locator('.cd-head [data-act="sms-out"]').click()
    pg.locator('.cd-ask [data-act="log-sent"]').click()
    s = draft(pg)
    expect(s.get_by_role("heading", name="No-answer email to Dana")).to_be_visible()
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    assert na.paths("/api/bd/no-answer-emails/preview") == [{"contact_id": DANA_C}]
    expect(missed_card(pg)).to_be_hidden()
