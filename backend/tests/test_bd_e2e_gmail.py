"""Draft a follow-up email in the sender's Gmail (Gmail follow-up drafts), the pages in a real Chromium
against the live app on the fixture seed.

The live app here has no BD_GMAIL_* settings, so its Gmail routes answer "not set up on this server yet"
and nothing ever reaches Google. Two kinds of test, then:

  * THE REAL SERVER, for what it decides with the feature off: GET /api/bd/gmail says so and the call's
    button is off with those words; a contact with no email has it off with the reason; BD Admin's People
    table shows a connection written straight into gmail_connections (made-up, no real token).
  * THE PAGES' OWN FLOW, with the eight Gmail routes answered inside the test's browser context
    (Playwright's page.route; the server is never asked): Connect once through Google and back (from a call's button and from the
    header's Draft email), Claude's
    words in the sheet, Save to Gmail drafts, Saved with Open in Gmail, a refused save keeping the words
    while the person connects again, Claude failing, and Disconnect Gmail in the account menu. The
    history's "Email drafted" line is the real server's: the stand-in for the save writes the event the
    real save writes (bd/gmail_drafts.save), and the page reads it back.

Google itself is never reached: every request to another host is aborted by tests/_bd_browser.py's Page,
which is how the test sees the browser leave for Google's consent page.

  21 Dana Whitlow (Avery's), dana.whitlow@prairieridge.example.com. Call 101, Tue, Oct 20, 7 min,
     "Talked through the spring floor schedule." (Avery's), and voicemail 102.
  25 Priya Nandan (Avery's), priya@cedarcreek.example.com: the other contact, for kept header words.
"""
import json
import re

import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app_db, require_playwright, reseed, run_sql, toasts

AVERY = "avery.quill@example.com"         # salesperson
EMERY = "emery.stoll@example.com"         # admin
DANA = 21
CALL = 101

GOOGLE = "https://accounts.google.com/o/oauth2/v2/auth?client_id=example.apps.googleusercontent.com&state=made-up"
GMAIL_URL = "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=made-up"
ENDED = "Your Gmail connection ended. Connect Gmail again."
CONNECTED = {"available": True, "connected": True, "email": AVERY, "connected_at": "2026-11-04T09:00:00-06:00",
             "message": None}
NOT_YET = {"available": True, "connected": False, "email": None, "connected_at": None,
           "message": "Connect your Gmail first, so the CRM can save drafts there."}
EMAIL = {"interaction_id": CALL, "contact_id": DANA, "to": "dana.whitlow@prairieridge.example.com",
         "subject": "Spring floor schedule",
         "body": "Hi Dana,\n\nThanks for talking through the spring floor schedule with me. "
                 "I'll send the epoxy sample board this week."}


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


class Gmail:
    """The eight Gmail routes, answered in the browser context: what each answers, and what was asked."""

    def __init__(self, url, status):
        self.url = url
        self.status = dict(status)
        self.preview = {"status": 200, "body": {"ok": True, "email": EMAIL}}
        self.save = None                    # None: saved; else {"status", "body"} to answer
        self.compose = None                 # the envelope's blank draft: None opens it; else {"status", "body"}
        self.hold = False                   # True: the save waits in `held` until the test answers it
        self.held = []
        self.asked = []                     # [(method, path, body)]

    def answer(self, route):
        req = route.request
        path = re.sub(r"^https?://[^/]+", "", req.url).split("?")[0]
        body = json.loads(req.post_data) if req.post_data else None
        self.asked.append((req.method, path, body))
        if path == "/api/bd/gmail" and req.method == "GET":
            return self._json(route, 200, {"ok": True, "gmail": self.status})
        if path == "/api/bd/gmail/connect":
            return self._json(route, 200, {"ok": True, "url": GOOGLE})
        if path == "/api/bd/gmail/disconnect":
            self.status = dict(NOT_YET, email=self.status.get("email"))
            return self._json(route, 200, {"ok": True, "gmail": self.status})
        if path.endswith("/gmail-compose"):
            if self.compose:
                return self._json(route, self.compose["status"], self.compose["body"])
            return self._json(route, 200, {"ok": True, "draft": {
                "id": "r-blank", "contact_id": DANA, "from": AVERY, "to": EMAIL["to"],
                "gmail_url": "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=blankmadeup"}})
        if path.endswith("/gmail-draft/preview"):
            return self._json(route, self.preview["status"], self.preview["body"])
        if path.endswith("/gmail-draft"):
            if self.hold:
                self.held.append(route)
                return None
            if self.save:
                return self._json(route, self.save["status"], self.save["body"])
            # What the real save writes after Gmail took the draft: the quiet history line.
            run_sql(self.url, "insert into events (kind, actor_id, contact_id, data) values"
                              " ('email_drafted', 1, %s, %s::jsonb)",
                    (DANA, json.dumps({"interaction_id": CALL, "gmail_draft_id": "r-made-up"})))
            return self._json(route, 200, {"ok": True, "draft": {
                "id": "r-made-up", "interaction_id": CALL, "contact_id": DANA, "from": AVERY,
                "to": EMAIL["to"], "subject": body["subject"], "gmail_url": GMAIL_URL},
                "event": {"action": "email_drafted", "at": "2026-11-04T09:30:00-06:00",
                          "by": {"id": 1, "name": "Avery Quill"}}})
        return route.continue_()

    @staticmethod
    def _json(route, status, body):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    def posts(self, suffix):
        return [b for m, p, b in self.asked if m == "POST" and p.endswith(suffix)]


@pytest.fixture
def open_as(env):
    """open_as(path, email, gmail=None, viewport) -> (Page, page). With `gmail` (a Gmail), its routes are
    answered in the browser; without, the real server answers them."""
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, gmail=None, viewport=DESKTOP, wait="#cd-title"):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        if gmail is not None:
            p.page.route(re.compile(r"/api/bd/(gmail(/.*)?|(interactions|contacts)/\d+/gmail-(draft(/preview)?|compose))(\?.*)?$"),
                         gmail.answer)
        # Gmail itself, for a tab an Email link opens: a stand-in page, so nothing reaches Google.
        p.ctx.route(re.compile(r"^https://mail\.google\.com/"),
                    lambda r: r.fulfill(status=200, content_type="text/html", body="<title>Gmail</title>"))
        pg = p.open_signed_in(path)
        if wait:
            pg.locator(wait).wait_for(timeout=15000)
        return p, pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


def draft_button(pg, cid=CALL):
    return pg.locator('[data-act="gmail-draft"][data-entry="%d"]' % cid)


def sheet(pg):
    return pg.locator("#cd-gd-sheet")


# ── the real server, feature off ────────────────────────────────────────────────────────────────────
def test_with_gmail_not_set_up_the_calls_button_is_off_with_the_servers_words(open_as, expect):
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY)
    btn = draft_button(pg)
    expect(btn).to_be_visible()
    expect(btn).to_be_disabled()
    expect(pg.locator("#cd-gd-why-%d" % CALL)).to_have_text("Gmail drafts are not set up on this server yet.")
    assert draft_button(pg, 102).count() == 0, "a voicemail has no follow-up email"
    assert p.bd_errors() == []


def test_a_contact_with_no_email_has_the_button_off_with_the_reason(env, open_as, expect):
    _base, url, _b = env
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=Gmail(url, CONNECTED), wait=None)
    run_sql(url, "update contacts set email = null where id = %s", (DANA,))
    pg.reload()
    pg.locator("#cd-title").wait_for()
    expect(draft_button(pg)).to_be_disabled()
    expect(pg.locator("#cd-gd-why-%d" % CALL)).to_have_text("Add an email address for Dana in Details first.")


def test_bd_admin_people_shows_whose_gmail_is_connected(env, open_as, expect):
    _base, url, _b = env
    p, pg = open_as("/bd/admin.html", EMERY, wait=None)
    run_sql(url, "insert into gmail_connections (user_id, gmail_address, refresh_token_enc, scopes)"
                 " values (1, 'avery.quill@example.com', 'made-up-not-a-token', 'made-up')")
    pg.reload()
    rows = pg.locator("#ad-users .ad-user")
    rows.first.wait_for()
    expect(pg.locator("#ad-users thead")).to_contain_text("Gmail")
    avery = pg.locator('#ad-users .ad-user[data-id="1"] .ad-c-gmail')
    expect(avery).to_contain_text("avery.quill@example.com")
    expect(avery).to_contain_text("Since")
    expect(pg.locator('#ad-users .ad-user[data-id="2"] .ad-c-gmail')).to_have_text("Gmail: Not connected")
    assert "made-up-not-a-token" not in pg.content(), "never a token"


# ── the pages' own flow ─────────────────────────────────────────────────────────────────────────────
def test_with_no_gmail_connected_it_asks_once_and_goes_to_google_then_back_to_this_call(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, NOT_YET)
    p, pg = open_as("/bd/contact.html?id=%d&from=week" % DANA, AVERY, gmail=g)
    draft_button(pg).click()
    dlg = pg.get_by_role("alertdialog", name="Connect your Gmail once")
    expect(dlg).to_be_visible()
    expect(dlg).to_contain_text("never sends an email")
    assert g.posts("/gmail-draft/preview") == [], "no Claude before Gmail is connected"
    dlg.get_by_role("button", name="Not now").click()
    expect(dlg).to_have_count(0)
    expect(draft_button(pg)).to_be_focused()

    draft_button(pg).click()
    pg.get_by_role("alertdialog", name="Connect your Gmail once").get_by_role("button", name="Connect Gmail").click()
    deadline = 50
    while not any(u.startswith("https://accounts.google.com/") for u in p.blocked) and deadline:
        pg.wait_for_timeout(100)
        deadline -= 1
    assert g.posts("/gmail/connect") == [{"return_to": "/bd/contact.html?id=21&from=week&draft=101"}]
    assert any(u.startswith(GOOGLE.split("?")[0]) for u in p.blocked), p.blocked


def test_back_from_google_the_email_opens_by_itself_and_saves_to_gmail_drafts(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d&draft=%d&gmail=connected" % (DANA, CALL), AVERY, gmail=g)
    expect(toasts(pg)).to_contain_text("Gmail connected.")
    s = sheet(pg)
    expect(s).to_be_visible()
    expect(s.get_by_role("heading", name="Follow-up email to Dana")).to_be_visible()
    expect(s).to_contain_text("dana.whitlow@prairieridge.example.com")
    expect(s).to_contain_text(AVERY)
    subject, body = s.get_by_label("Subject"), s.get_by_label("Email", exact=True)
    expect(subject).to_have_value("Spring floor schedule")
    expect(body).to_have_value(EMAIL["body"])
    search = pg.evaluate("() => location.search")
    assert search.startswith("?id=21") and "gmail=" not in search and "draft=" not in search,         "the address forgets gmail= and draft=: %s" % search
    assert len(g.posts("/gmail-draft/preview")) == 1

    subject.fill("Spring floor schedule and the sample board")
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("heading", name="Saved to your Gmail drafts")).to_be_visible()
    link = s.get_by_role("link", name="Open in Gmail")
    expect(link).to_have_attribute("href", GMAIL_URL)
    expect(link).to_have_attribute("target", "_blank")
    expect(link).to_be_focused()
    assert g.posts("/gmail-draft") == [{"subject": "Spring floor schedule and the sample board", "body": EMAIL["body"]}]

    # The history reads the real server again: the quiet line, never a live talk.
    hist = pg.locator("#cd-history .cd-tl-item").first
    expect(hist).to_contain_text("Email drafted")
    expect(hist).to_contain_text("Avery Quill drafted a follow-up email in Gmail.")
    expect(hist.locator(".pill")).to_have_count(0)
    expect(pg.locator("#cd-year .cd-big")).to_have_text("1 of 4")

    s.get_by_role("button", name="Close").last.click()
    expect(s).to_have_count(0)
    expect(draft_button(pg)).to_be_focused()


def test_a_refused_save_offers_connect_and_keeps_the_words_for_the_way_back(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    g.save = {"status": 409, "body": {"ok": False, "error": "conflict", "message": ENDED, "fields": {"gmail": ENDED}}}
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    draft_button(pg).click()
    s = sheet(pg)
    body = s.get_by_label("Email", exact=True)
    expect(body).to_have_value(EMAIL["body"])
    body.fill("Hi Dana,\n\nMy own words.")
    g.status = dict(NOT_YET, message=ENDED, email=AVERY)
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("alert")).to_contain_text(ENDED)
    connect = s.get_by_role("button", name="Connect Gmail")
    expect(connect).to_be_focused()
    kept = pg.evaluate("() => JSON.parse(sessionStorage.getItem('bd_gmail_draft'))")
    assert kept == [{"id": CALL, "subject": "Spring floor schedule", "body": "Hi Dana,\n\nMy own words."}]

    # Back from Google, connected again: the kept words, and Claude is not asked a second time.
    g.status = dict(CONNECTED)
    g.save = None
    pg.goto(p.base + "/bd/contact.html?id=%d&draft=%d&gmail=connected" % (DANA, CALL))
    s = sheet(pg)
    expect(s.get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nMy own words.")
    expect(s.get_by_label("Email", exact=True)).to_be_focused()
    assert len(g.posts("/gmail-draft/preview")) == 1
    assert pg.evaluate("() => sessionStorage.getItem('bd_gmail_draft')") is None


def test_a_stray_tap_outside_the_sheet_keeps_the_edited_email(env, open_as, expect):
    """Escape or a tap on the scrim closes the sheet; the words typed are kept for this tab, and the
    next Draft follow-up email opens on them without asking Claude again."""
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    draft_button(pg).click()
    s = sheet(pg)
    body = s.get_by_label("Email", exact=True)
    expect(body).to_have_value(EMAIL["body"])
    body.fill("Hi Dana,\n\nReworded by hand.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    draft_button(pg).click()
    s = sheet(pg)
    expect(s.get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nReworded by hand.")
    expect(s.get_by_label("Subject")).to_have_value("Spring floor schedule")
    assert len(g.posts("/gmail-draft/preview")) == 1, "Claude is not asked a second time"


BOX = """() => {
  const s = document.getElementById('cd-gd-sheet'), r = s.getBoundingClientRect();
  const b = s.querySelector('.sheet-body');
  return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height,
          vw: innerWidth, vh: innerHeight, scrolls: b.scrollHeight > b.clientHeight,
          scrim: !!document.querySelector('.scrim.is-open'), inert: document.querySelector('main').closest('[inert]') !== null};
}"""
CENTRED = """() => {
  const r = document.getElementById('cd-gd-sheet').getBoundingClientRect();
  return Math.abs(r.left + r.right - innerWidth) < 2 && Math.abs(r.top + r.bottom - innerHeight) < 2;
}"""


def test_on_a_computer_the_email_is_a_centred_pop_up_over_a_dimmed_page(env, open_as, expect):
    """Hanz, 2026-12-09: a pop-up, not a sidebar. Centred, no wider than 640px, the page dimmed and
    out of reach behind it, and a long email scrolls inside the box, which stays within 85% of the
    window's height."""
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    g.preview = {"status": 200, "body": {"ok": True, "email": dict(EMAIL, body="\n\n".join(["A line."] * 80))}}
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    draft_button(pg).click()
    s = sheet(pg)
    expect(s.get_by_label("Subject")).to_have_value("Spring floor schedule")
    pg.wait_for_function(CENTRED, timeout=5000)
    box = pg.evaluate(BOX)
    assert box["width"] <= 640 and box["width"] < box["vw"] - 100, box
    assert box["left"] > 0 and box["top"] > 0 and box["bottom"] < box["vh"], box
    assert box["height"] <= 0.85 * box["vh"] + 1, box
    assert box["scrolls"], "the long email scrolls inside the box"
    assert box["scrim"] and box["inert"], box
    expect(s.get_by_role("button", name="Save to Gmail drafts")).to_be_visible()


def test_the_email_is_still_a_bottom_sheet_on_a_phone(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g, viewport=PHONE)
    draft_button(pg).click()
    s = sheet(pg)
    expect(s.get_by_label("Subject")).to_have_value("Spring floor schedule")
    pg.wait_for_function("() => { const r = document.getElementById('cd-gd-sheet').getBoundingClientRect();"
                         " return Math.abs(r.bottom - innerHeight) < 2; }", timeout=5000)
    box = pg.evaluate(BOX)
    assert box["left"] == 0 and abs(box["right"] - box["vw"]) < 1, box


def test_escape_or_a_tap_on_the_backdrop_closes_the_pop_up_and_keeps_the_edited_words(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    draft_button(pg).click()
    s = sheet(pg)
    body = s.get_by_label("Email", exact=True)
    expect(body).to_have_value(EMAIL["body"])
    pg.wait_for_function(CENTRED, timeout=5000)
    body.fill("Hi Dana,\n\nWritten in the pop-up.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    expect(draft_button(pg)).to_be_focused()

    draft_button(pg).click()
    s = sheet(pg)
    body = s.get_by_label("Email", exact=True)
    expect(body).to_have_value("Hi Dana,\n\nWritten in the pop-up.")
    expect(body).to_be_focused()
    pg.wait_for_function(CENTRED, timeout=5000)
    body.fill("Hi Dana,\n\nChanged again.")
    pg.mouse.click(20, 400)                 # the dimmed page left of the box
    expect(s).to_have_count(0)
    expect(draft_button(pg)).to_be_focused()
    draft_button(pg).click()
    expect(sheet(pg).get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nChanged again.")
    assert len(g.posts("/gmail-draft/preview")) == 1, "Claude is not asked a second time"


def test_closing_while_saving_then_the_save_failing_says_so_and_keeps_the_words(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    draft_button(pg).click()
    s = sheet(pg)
    expect(s.get_by_label("Email", exact=True)).to_have_value(EMAIL["body"])
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nMy words, mid save.")
    g.hold = True
    s.get_by_role("button", name="Save to Gmail drafts").click()
    deadline = 50
    while not g.held and deadline:
        pg.wait_for_timeout(100)
        deadline -= 1
    assert g.held, "the save reached the server"
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    Gmail._json(g.held.pop(), 503, {"ok": False, "error": "unavailable", "message": "Gmail isn't answering. Try again in a minute."})
    expect(toasts(pg)).to_contain_text("Gmail isn't answering. Try again in a minute. Your email is kept: press Draft follow-up email again.")
    kept = pg.evaluate("() => JSON.parse(sessionStorage.getItem('bd_gmail_draft'))")
    assert kept == [{"id": CALL, "subject": "Spring floor schedule", "body": "Hi Dana,\n\nMy words, mid save."}]
    g.hold = False
    draft_button(pg).click()
    expect(sheet(pg).get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nMy words, mid save.")
    assert len(g.posts("/gmail-draft/preview")) == 1


def test_when_claude_fails_the_boxes_are_there_to_write_it_yourself_or_ask_again(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    g.preview = {"status": 503, "body": {"ok": False, "error": "unavailable",
                                         "message": "Claude couldn't write the email just now. Try again in a minute, or write it yourself."}}
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    draft_button(pg).click()
    s = sheet(pg)
    expect(s.get_by_role("alert")).to_contain_text("Claude couldn't write the email just now.")
    expect(s.get_by_label("Subject")).to_have_value("")
    again = s.get_by_role("button", name="Ask Claude again")
    expect(again).to_be_focused()

    # Save with nothing written says what is missing, and asks Gmail nothing.
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.locator("#cd-gd-subject-err")).to_have_text("Write a subject.")
    assert g.posts("/gmail-draft") == []

    g.preview = {"status": 200, "body": {"ok": True, "email": EMAIL}}
    again.click()
    expect(s.get_by_label("Subject")).to_have_value("Spring floor schedule")
    expect(s.get_by_role("alert")).to_be_hidden()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_disconnect_gmail_is_in_the_account_menu_while_connected(env, open_as, expect, viewport):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g, viewport=viewport)
    acct = pg.locator("#bd-gmail-btn")
    expect(acct).to_be_visible()
    expect(acct).to_have_attribute("aria-label", "Gmail, connected as " + AVERY)
    # Green, as the project drawer's Follow-up tab (Hanz, 2026-12-15); its words from 768 up, the envelope below.
    assert acct.evaluate("el => getComputedStyle(el).color") == "rgb(15, 123, 52)"
    if viewport == DESKTOP:
        expect(acct).to_have_text("Gmail Connected")
    acct.click()
    item = pg.get_by_role("menuitem", name=re.compile("Disconnect Gmail"))
    expect(item).to_contain_text(AVERY)
    item.click()
    dlg = pg.get_by_role("alertdialog", name="Disconnect Gmail?")
    expect(dlg).to_contain_text("Drafts already saved stay in Gmail.")
    dlg.get_by_role("button", name="Disconnect").click()
    expect(toasts(pg)).to_contain_text("Gmail disconnected.")
    expect(acct).to_be_hidden()
    assert g.posts("/gmail/disconnect") == [{}]
    # The page heard it: the call's button now asks to connect first.
    draft_button(pg).click()
    expect(pg.get_by_role("alertdialog", name="Connect your Gmail once")).to_be_visible()


def test_no_gmail_button_in_the_top_bar_when_not_connected(env, open_as, expect):
    _base, url, _b = env
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=Gmail(url, NOT_YET))
    expect(draft_button(pg)).to_be_enabled()
    expect(pg.locator("#bd-gmail-btn")).to_be_hidden()


# ── Draft email in the header ───────────────────────────────────────────────────────────────────────
def header_draft(pg):
    return pg.locator('.cd-head [data-act="gmail-draft"][data-entry="contact"]')


def test_with_gmail_not_set_up_the_header_draft_is_off_with_the_servers_words(open_as, expect):
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY)
    btn = header_draft(pg)
    expect(btn).to_be_visible()
    expect(btn).to_have_text("Draft email")
    expect(btn).to_be_disabled()
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Gmail drafts are not set up on this server yet.")


def test_the_header_draft_connects_once_then_comes_back_to_the_email(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, NOT_YET)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    header_draft(pg).click()
    dlg = pg.get_by_role("alertdialog", name="Connect your Gmail once")
    expect(dlg).to_be_visible()
    dlg.get_by_role("button", name="Connect Gmail").click()
    deadline = 50
    while not any(u.startswith("https://accounts.google.com/") for u in p.blocked) and deadline:
        pg.wait_for_timeout(100)
        deadline -= 1
    assert g.posts("/gmail/connect") == [{"return_to": "/bd/contact.html?id=21&draft=contact"}]
    assert g.posts("/gmail-draft/preview") == [], "no Claude before Gmail is connected"


def test_back_from_google_the_header_email_opens_by_itself_and_saves_to_gmail_drafts(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d&draft=contact&gmail=connected" % DANA, AVERY, gmail=g)
    s = sheet(pg)
    expect(s).to_be_visible()
    expect(s.get_by_role("heading", name="Email to Dana")).to_be_visible()
    expect(s.get_by_label("Subject")).to_have_value("Spring floor schedule")
    expect(s.locator("#cd-gd-src")).to_contain_text("From the call")
    expect(s.locator("#cd-gd-src")).to_contain_text("Tue, Oct 20")
    search = pg.evaluate("() => location.search")
    assert "draft=" not in search and "gmail=" not in search, search
    assert [p_ for m, p_, _b in g.asked if p_.endswith("/gmail-draft/preview")] == \
        ["/api/bd/contacts/%d/gmail-draft/preview" % DANA]

    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("heading", name="Saved to your Gmail drafts")).to_be_visible()
    expect(s.get_by_role("link", name="Open in Gmail")).to_have_attribute("href", GMAIL_URL)
    assert [(p_, b) for m, p_, b in g.asked if m == "POST" and p_.endswith("/gmail-draft")] == [
        ("/api/bd/contacts/%d/gmail-draft" % DANA,
         {"subject": "Spring floor schedule", "body": EMAIL["body"], "interaction_id": CALL})]
    expect(pg.locator("#cd-history .cd-tl-item").first).to_contain_text("Email drafted")
    s.get_by_role("button", name="Close").last.click()
    expect(s).to_have_count(0)
    expect(header_draft(pg)).to_be_focused()


def test_a_check_in_from_the_header_says_there_was_no_call_and_saves_with_none(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    g.preview = {"status": 200, "body": {"ok": True, "email": dict(EMAIL, interaction_id=None, subject="Checking in",
                                                                   body="Hi Dana,\n\nI wanted to check in.")}}
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    header_draft(pg).click()
    s = sheet(pg)
    expect(s.get_by_label("Subject")).to_have_value("Checking in")
    expect(s.locator("#cd-gd-src")).to_contain_text("No call with a summary yet, so Claude wrote a short check-in.")
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("heading", name="Saved to your Gmail drafts")).to_be_visible()
    assert g.posts("/contacts/%d/gmail-draft" % DANA) == [
        {"subject": "Checking in", "body": "Hi Dana,\n\nI wanted to check in.", "interaction_id": None}]

PRIYA = 25


def test_the_header_draft_is_claudes_sparkles_not_the_envelope_beside_it(open_as, expect):
    """Draft email (Claude writes a Gmail draft) and the icon-only Email link (the person's own mail app)
    sit side by side: they must not share the envelope."""
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY)
    draft_d = header_draft(pg).locator("svg path").first.get_attribute("d")
    mail_d = pg.locator('.cd-head [data-act="mail-out"] svg path').first.get_attribute("d")
    assert draft_d.startswith("M12 3l1.9 5.1"), draft_d
    assert draft_d != mail_d


def test_words_kept_on_one_contacts_header_draft_never_open_on_another_contact(env, open_as, expect):
    """The header's draft has the same id on every contact page, so the kept words carry the contact:
    Dana's kept email is left alone on Priya's page (Claude writes Priya's), and comes back on Dana's."""
    base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    header_draft(pg).click()
    s = sheet(pg)
    expect(s.get_by_label("Email", exact=True)).to_have_value(EMAIL["body"])
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nKept on Dana's page.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    kept = pg.evaluate("() => JSON.parse(sessionStorage.getItem('bd_gmail_draft'))")
    assert kept == [{"id": "contact", "contact": str(DANA), "call": CALL, "subject": "Spring floor schedule",
                     "body": "Hi Dana,\n\nKept on Dana's page."}], kept

    pg.goto(base + "/bd/contact.html?id=%d" % PRIYA)
    pg.locator("#cd-title").wait_for(timeout=15000)
    header_draft(pg).click()
    s = sheet(pg)
    expect(s.get_by_label("Email", exact=True)).to_have_value(EMAIL["body"])
    assert "Kept on Dana" not in s.get_by_label("Email", exact=True).input_value()
    assert g.posts("/contacts/%d/gmail-draft/preview" % PRIYA) == [{}], "Claude writes Priya's own email"
    left = pg.evaluate("() => JSON.parse(sessionStorage.getItem('bd_gmail_draft'))")
    assert left == kept, "Dana's kept words are left alone"
    s.get_by_role("button", name="Close").first.click()
    expect(s).to_have_count(0)

    pg.goto(base + "/bd/contact.html?id=%d" % DANA)
    pg.locator("#cd-title").wait_for(timeout=15000)
    pg.evaluate("(k) => sessionStorage.setItem('bd_gmail_draft', JSON.stringify(k))", kept)
    header_draft(pg).click()
    s = sheet(pg)
    expect(s.get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nKept on Dana's page.")
    assert len(g.posts("/contacts/%d/gmail-draft/preview" % DANA)) == 1, "Dana's kept words, no new Claude call"


# ── Draft email on the Contacts list ────────────────────────────────────────────────────────────────
DANAS_CO = 10
LIST = "/bd/contacts.html?company=%d" % DANAS_CO
LIST_OPEN = '.ct-acct.is-open[data-acct="%d"]' % DANAS_CO


def list_draft(pg, cid=DANA):
    return pg.locator('.ct-person[data-contact="%d"] .ct-p-email .ct-p-draft' % cid)


def test_the_contacts_list_has_draft_email_beside_the_email_and_it_opens_the_email(env, open_as, expect):
    """Hanz (2026-12-08): "there should be an option to just draft an email here". The list's sparkles
    open the person's page with the header's email already written, ready to save."""
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as(LIST, AVERY, gmail=g, wait=LIST_OPEN)
    btn = list_draft(pg)
    expect(btn).to_be_visible()
    expect(btn).to_have_attribute("aria-label", "Draft email to Dana Whitlow")
    assert btn.locator("svg path").first.get_attribute("d").startswith("M12 3l1.9 5.1"), "Claude's sparkles"
    expect(pg.locator('.ct-person[data-contact="%d"] .ct-p-mail' % DANA)).to_have_attribute(
        "href", re.compile(r"^https://mail\.google\.com/mail/\?view=cm&fs=1&to=dana\.whitlow%40prairieridge\.example\.com"))
    btn.click()
    s = sheet(pg)
    expect(s).to_be_visible()
    expect(s.get_by_role("heading", name="Email to Dana")).to_be_visible()
    expect(s.get_by_label("Subject")).to_have_value("Spring floor schedule")
    search = pg.evaluate("() => location.search")
    assert "id=%d" % DANA in search and "draft=" not in search, search
    assert [p_ for m, p_, _b in g.asked if p_.endswith("/gmail-draft/preview")] ==         ["/api/bd/contacts/%d/gmail-draft/preview" % DANA]


def test_from_the_list_with_no_gmail_connected_it_asks_once_and_comes_back_to_the_email(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, NOT_YET)
    p, pg = open_as(LIST, AVERY, gmail=g, wait=LIST_OPEN)
    list_draft(pg).click()
    dlg = pg.get_by_role("alertdialog", name="Connect your Gmail once")
    expect(dlg).to_be_visible()
    dlg.get_by_role("button", name="Connect Gmail").click()
    deadline = 50
    while not any(u.startswith("https://accounts.google.com/") for u in p.blocked) and deadline:
        pg.wait_for_timeout(100)
        deadline -= 1
    assert g.posts("/gmail/connect") == [{"return_to": "/bd/contact.html?id=21&draft=contact"}]
    assert g.posts("/gmail-draft/preview") == [], "no Claude before Gmail is connected"


def test_from_the_list_with_gmail_not_set_up_the_page_opens_nothing_and_says_why(open_as, expect):
    p, pg = open_as(LIST, AVERY, wait=LIST_OPEN)
    list_draft(pg).click()
    pg.locator("#cd-title").wait_for(timeout=15000)
    expect(header_draft(pg)).to_be_disabled()
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Gmail drafts are not set up on this server yet.")
    expect(sheet(pg)).to_have_count(0)
    expect(pg.get_by_role("alertdialog")).to_have_count(0)


def test_the_list_has_no_draft_email_for_someone_with_no_email(env, open_as, expect):
    _base, url, _b = env
    run_sql(url, "update contacts set email = null where id = %s", (DANA,))
    p, pg = open_as(LIST, AVERY, gmail=Gmail(url, CONNECTED), wait=LIST_OPEN)
    expect(pg.locator('.ct-person[data-contact="%d"] .ct-p-email' % DANA)).to_contain_text("No email")
    expect(list_draft(pg)).to_have_count(0)


# ── The envelope: a blank draft in the person's own Gmail (Hanz, 2026-12-09) ─────────────────────────
# "Why is it not in my gmail its only the draft": the envelope's link is Gmail's full-page new-email
# window. With Gmail connected, a click saves a blank draft To the contact (POST .../gmail-compose) and
# the new tab opens it in the person's normal Gmail; the link stays as it was for a middle click, no
# script, a blocked pop-up, Gmail not connected, or the route failing. Gmail itself is a stand-in page
# (open_as routes every mail.google.com address in the browser context), so nothing reaches Google.
FULL_PAGE = re.compile(r"^https://mail\.google\.com/mail/\?view=cm&fs=1&to=dana\.whitlow%40prairieridge\.example\.com")
BLANK_DRAFT = "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=blankmadeup"
ENDED_STATUS = dict(NOT_YET, email=AVERY, message=ENDED)


def envelope(pg):
    return pg.locator('.cd-head [data-act="mail-out"]')


def details_email(pg):
    return pg.locator('#cd-details [data-act="mail-detail"]')


def gmail_tab(p, click):
    """Click, and the tab it opened once that tab has gone to a Gmail address."""
    with p.ctx.expect_page() as info:
        click()
    tab = info.value
    tab.wait_for_url(lambda u: u.startswith("https://mail.google.com/"), timeout=15000)
    return tab


def test_with_gmail_connected_the_envelope_opens_a_blank_draft_in_the_persons_own_gmail(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    expect(envelope(pg)).to_have_attribute("href", FULL_PAGE)      # still the link, for a middle click
    tab = gmail_tab(p, lambda: envelope(pg).click())
    assert tab.url == BLANK_DRAFT
    assert g.posts("/gmail-compose") == [{}] and g.asked[-1][1] == "/api/bd/contacts/%d/gmail-compose" % DANA
    expect(pg.locator(".cd-ask")).to_contain_text("Did you send something?")
    assert g.posts("/gmail-draft") == [], "no Claude, and the blank draft is no history line"


def test_with_gmail_connected_the_details_email_opens_the_blank_draft_too(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    expect(details_email(pg)).to_have_attribute("href", FULL_PAGE)
    tab = gmail_tab(p, lambda: details_email(pg).click())
    assert tab.url == BLANK_DRAFT and g.posts("/gmail-compose") == [{}]


def test_with_gmail_not_connected_the_envelope_opens_the_full_page_window_as_before(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, NOT_YET)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    tab = gmail_tab(p, lambda: envelope(pg).click())
    assert FULL_PAGE.match(tab.url), tab.url
    assert g.posts("/gmail-compose") == []
    expect(pg.locator(".cd-ask")).to_contain_text("Did you send something?")


def test_with_gmail_not_set_up_the_envelope_opens_the_full_page_window(open_as, expect):
    """The real server, feature off: never asked for a draft."""
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY)
    tab = gmail_tab(p, lambda: envelope(pg).click())
    assert FULL_PAGE.match(tab.url), tab.url
    assert not [u for s, u in p.http if u.endswith("/gmail-compose")]


def test_when_gmail_is_down_the_new_tab_goes_to_the_full_page_window(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    g.compose = {"status": 503, "body": {"ok": False, "error": "unavailable", "message": "Gmail isn't answering. Try again in a minute."}}
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    tab = gmail_tab(p, lambda: envelope(pg).click())
    assert FULL_PAGE.match(tab.url), tab.url
    assert g.posts("/gmail-compose") == [{}]
    expect(pg.locator(".cd-ask")).to_contain_text("Did you send something?")


def test_when_the_connection_ended_the_tab_goes_to_the_full_page_window_and_the_page_learns_it(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    expect(pg.locator("#bd-gmail-btn")).to_be_visible()
    g.compose = {"status": 409, "body": {"ok": False, "error": "conflict", "message": ENDED, "fields": {"gmail": ENDED}}}
    g.status = ENDED_STATUS                     # what GET /api/bd/gmail now says
    reads = len([1 for m, pth, _b in g.asked if m == "GET" and pth == "/api/bd/gmail"])
    tab = gmail_tab(p, lambda: envelope(pg).click())
    assert FULL_PAGE.match(tab.url), tab.url
    expect(pg.locator("#bd-gmail-btn")).to_be_hidden()         # the status was read again
    assert len([1 for m, pth, _b in g.asked if m == "GET" and pth == "/api/bd/gmail"]) == reads + 1
    # Known not connected now: the next click is the plain link, no route.
    tab.close()
    tab2 = gmail_tab(p, lambda: envelope(pg).click())
    assert FULL_PAGE.match(tab2.url) and len(g.posts("/gmail-compose")) == 1


def test_a_blocked_pop_up_lets_the_link_open_as_before(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as("/bd/contact.html?id=%d" % DANA, AVERY, gmail=g)
    pg.evaluate("() => { window.open = function () { return null; }; }")
    tab = gmail_tab(p, lambda: envelope(pg).click())
    assert FULL_PAGE.match(tab.url), tab.url
    assert g.posts("/gmail-compose") == []


def test_on_the_contacts_list_the_email_opens_a_blank_draft_when_gmail_is_connected(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, CONNECTED)
    p, pg = open_as(LIST, AVERY, gmail=g, wait=LIST_OPEN)
    mail = pg.locator('.ct-person[data-contact="%d"] a.ct-p-mail' % DANA)
    expect(mail).to_have_attribute("href", FULL_PAGE)
    tab = gmail_tab(p, lambda: mail.click())
    assert tab.url == BLANK_DRAFT
    assert [pth for m, pth, _b in g.asked if pth.endswith("/gmail-compose")] == ["/api/bd/contacts/%d/gmail-compose" % DANA]
    assert "/bd/contacts.html" in pg.url, "the list stays where it was"


def test_on_the_contacts_list_the_email_is_the_full_page_window_when_not_connected(env, open_as, expect):
    _base, url, _b = env
    g = Gmail(url, NOT_YET)
    p, pg = open_as(LIST, AVERY, gmail=g, wait=LIST_OPEN)
    tab = gmail_tab(p, lambda: pg.locator('.ct-person[data-contact="%d"] a.ct-p-mail' % DANA).click())
    assert FULL_PAGE.match(tab.url), tab.url
    assert g.posts("/gmail-compose") == []
