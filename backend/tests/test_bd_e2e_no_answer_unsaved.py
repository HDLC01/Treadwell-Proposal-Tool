"""An unsaved No-answer email keeps the company on the list until it is written (#991, BD auto email 3/7), in a
real Chromium against the live app on the fixture seed (Avery Quill's week, business day Wed 2026-11-04;
release day pinned to Tue 2026-11-03, after the seed's voicemail 102 to Dana).

The live app runs with Gmail drafts on (GMAIL_ON, a made-up client) and the server works out each email's
`blocked` itself: Avery's Gmail connection, Dana's address and whether it is confirmed are arranged by SQL.
The miss is logged through the page's own BDApi (POST .../interactions), as the call box would. Only the
two No-answer routes, GET /api/bd/gmail and Connect Gmail are answered inside the browser (page.route):
the preview with fixed words and the shown mark the real preview keeps, Connect going "to Google" and
straight back with ?gmail=connected (storing the connection the real callback would). Google is never
reached. What is proven:

  * closed without saving, the row says "Email to write" with Write the email; pressed, the pop-up opens
    again on the words as they were left, with no second preview; a reload never opens it by itself again;
  * an email never shown opens by itself once, on load; closed, a reload does not open it again;
  * with no address for Dana, the row offers Add an email (no pop-up); it opens Dana's contact page with
    Details open and the focus on Edit details, and no search starts (nobody searches by hand since #1103);
  * with Avery's Gmail not connected, the row offers Connect Gmail; back from Google connected, the pop-up
    opens again on its words and the row reads Write the email;
  * the pop-up's own Connect Gmail (after a refused save) comes back the same way; with a dialled call
    waiting, the call box opens first and the pop-up once it closes;
  * an Unconfirmed email offers Confirm the email first; confirmed, the row reads Write the email;
  * a bad address with a phone on file lands on Edit details the same way;
  * two emails closed unsaved each keep their own words in the tab;
  * with two emails never shown, only the first in list order opens by itself (an open row before a Done one);
  * Done with the email still unsaved keeps "Email to write" on the Done row, on Dana's contact page and on
    the Contacts Done tab's line;
  * anyone but the owner reads "Email to write (Avery's)" and gets no button and no pop-up.

Screenshots (desktop 1280, phone 375) go to BD_SHOTS_DIR when it is set.
"""
import json
import os
import pathlib
import re

import pytest

from _bd_browser import (DESKTOP, GMAIL_ON, PHONE, Page, browser, live_app_db, require_playwright, reseed, run_sql,
                         toasts)

AVERY = "avery.quill@example.com"         # salesperson, Dana's owner
EMERY = "emery.stoll@example.com"         # admin
DANA, DANA_C, PRAIRIE = 302, 21, 10
PRIYA_C, CEDAR = 25, 14                   # Priya Nandan at Cedar Creek: Avery's, her row 303 Done in the seed
COMPANY_OF = {DANA_C: PRAIRIE, PRIYA_C: CEDAR}
DANA_EMAIL = "dana.whitlow@prairieridge.example.com"
WORDS = {"subject": "Sorry I missed you", "body": "Hi Dana,\n\nI tried to reach you today. Happy to talk when it suits you."}
SHOTS = os.environ.get("BD_SHOTS_DIR")
NA = re.compile(r"/api/bd/(gmail(/connect)?|no-answer-emails(/preview)?)(\?.*)?$")


@pytest.fixture(scope="module")
def env():
    with live_app_db(extra_env=GMAIL_ON) as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def connect_gmail(url, user_id=1, email=AVERY):
    """The person's live Gmail connection, as the callback stores it (the token is made up: never used)."""
    run_sql(url, "insert into gmail_connections (user_id, email, gmail_address, refresh_token_enc)"
                 " values (%s, %s, %s, 'not-a-token')", (user_id, email, email))


def connected(url, email=AVERY):
    return bool(run_sql(url, "select 1 from gmail_connections where email = %s and disconnected_at is null", (email,)))


class Browserside:
    """The No-answer routes, the Gmail status and Connect, answered in the browser: what was asked."""

    def __init__(self, base, url):
        self.base, self.url = base, url
        self.asked = []                     # [(path, body)]
        self.hold_status = False            # True: GET /api/bd/gmail waits in `held` until release_status()
        self.held = []

    def release_status(self):
        """Answer every Gmail status held since hold_status was set, and stop holding."""
        self.hold_status = False
        held, self.held = self.held, []
        for route in held:
            self.answer(route)

    def answer(self, route):
        req = route.request
        path = re.sub(r"^https?://[^/]+", "", req.url).split("?")[0]
        if path == "/api/bd/gmail" and self.hold_status:
            self.held.append(route)
            return None
        body = json.loads(req.post_data) if req.post_data else None
        self.asked.append((path, body))
        if path == "/api/bd/gmail":
            on = connected(self.url)
            return self._json(route, 200, {"ok": True, "gmail": {
                "available": True, "connected": on, "email": AVERY if on else None,
                "connected_at": "2026-11-04T09:00:00-06:00" if on else None, "message": None}})
        if path == "/api/bd/gmail/connect":
            return self._json(route, 200, {"ok": True, "url": "https://accounts.google.com/o/oauth2/v2/auth?e2e=1"})
        if path == "/api/bd/no-answer-emails/preview":
            cid = body["contact_id"]
            iid = self.try_id(cid)
            run_sql(self.url, "insert into no_answer_emails (company_id, contact_id, owner_id, try_interaction_id,"
                              " week_start, shown_at) values (%s, %s, 1, %s, '2026-11-02', bd_now()) on conflict"
                              " (company_id, try_interaction_id) do update set shown_at ="
                              " coalesce(no_answer_emails.shown_at, excluded.shown_at)", (COMPANY_OF[cid], cid, iid))
            return self._json(route, 200, {"ok": True, "email": dict(WORDS, id=iid, contact_id=cid, to=DANA_EMAIL)})
        if path == "/api/bd/no-answer-emails":
            if not connected(self.url):            # what the real save answers (gmail_drafts.CONNECT_FIRST)
                msg = "Connect your Gmail first, so the CRM can save drafts there."
                return self._json(route, 409, {"ok": False, "error": msg, "code": "CONFLICT", "fields": {"gmail": msg}})
            return self._json(route, 409, {"ok": False, "error": "Not saved in this test.", "code": "NOT_SAVED"})
        return route.continue_()

    def google(self, route, back):
        """Google's consent page, allowed at once: the connection stored, back to the page asked for."""
        connect_gmail(self.url)
        sep = "&" if "?" in back else "?"
        route.fulfill(status=302, headers={"Location": self.base + back + sep + "gmail=connected"})

    def try_id(self, cid=DANA_C):
        return run_sql(self.url, "select max(id) as id from interactions where contact_id = %s", (cid,))[0]["id"]

    @staticmethod
    def _json(route, status, body):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    def paths(self, path):
        return [b for p, b in self.asked if p == path]


@pytest.fixture
def page_as(env):
    """page_as(email, path, viewport) -> (Page, page, Browserside), release day pinned, Avery connected."""
    base, url, b = env
    reseed(url)
    run_sql(url, "insert into settings (key, value) values ('no_answer_tries_from', to_jsonb('2026-11-03'::text))")
    connect_gmail(url)
    opened = []

    def _open(email, path="/bd/", viewport=DESKTOP):
        side = Browserside(base, url)
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        p.page.route(NA, side.answer)
        pg = p.open_signed_in(path)
        settle(pg, path)
        return p, pg, side
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


def settle(pg, path):
    if "contact.html" in path:
        pg.wait_for_selector("#cd-title", timeout=15000)
    elif "contacts.html" in path:
        pg.locator("#ct-list .ct-acct, #ct-list .empty").first.wait_for(timeout=15000)
    else:
        pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
        pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)


def reload(pg, path="/bd/"):
    pg.reload()
    settle(pg, path)


def miss_dana(pg, cid=DANA_C):
    """The call nobody answered that reaches the count, logged as the call box logs it."""
    pg.evaluate("c => BDApi.post(BDApi.path('contacts', c, 'interactions'), {kind: 'call', outcome: 'no_answer'})",
                cid)


def to_google_and_back(pg, press):
    """Press the Connect button and wait for This Week to load again from Google's redirect (?gmail=connected),
    so nothing is read off the page before the trip (the page drops the address's words once loaded)."""
    with pg.expect_navigation(url=re.compile(r"gmail=connected"), timeout=15000):
        press()
    settle(pg, "/bd/")


def draft(pg):
    return pg.locator("#cd-gd-sheet")


def na_line(pg):
    return pg.locator('[data-task="%d"] .wk-na' % DANA)


def shot(pg, name):
    if SHOTS:
        for x in pg.locator("#bd-toasts .toast-x").all():
            x.click()
        vp = pg.viewport_size or {"width": 1280, "height": 800}
        wide = vp["width"] >= 768
        if wide:
            # The tool's side menu is fixed beside the page: a full-page capture draws it over the page at
            # the wrong place, so a computer's shot is the window as it is, scrolled to the email line.
            pg.evaluate("() => { const n = document.querySelector('.wk-na, #cd-na, .ct-na');"
                        " if (n) n.scrollIntoView({block: 'center'}); }")
        pg.evaluate("() => Promise.all(document.getAnimations().map(a => a.finished.catch(() => null)))")
        pg.wait_for_timeout(300)
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(pathlib.Path(SHOTS) / name), full_page=not wide)


def tall_enough(loc):
    h = loc.bounding_box()["height"]
    assert h >= 44, "%spx tall on a phone" % h


# ── Close leaves Write the email; the words come back ────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_closed_unsaved_the_row_says_email_to_write_and_write_the_email_brings_the_words_back(page_as, expect, viewport):
    p, pg, side = page_as(AVERY, viewport=viewport)
    miss_dana(pg)
    reload(pg)
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])        # opened by itself: never shown
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nSorry I missed you. Call me back?")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    line = na_line(pg)
    expect(line).to_contain_text("Email to write")
    write = line.get_by_role("button", name="Write the email to Dana Whitlow")
    expect(write).to_be_visible()
    expect(pg.locator('[data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    if viewport is PHONE:
        tall_enough(write)
    shot(pg, "week-email-to-write-%s.png" % ("phone" if viewport is PHONE else "desktop"))
    write.click()
    expect(s.get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nSorry I missed you. Call me back?")
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1, side.asked
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    expect(write).to_be_focused()
    # Shown once: a reload keeps the line and never opens the pop-up by itself again.
    reload(pg)
    expect(na_line(pg)).to_contain_text("Email to write")
    pg.wait_for_timeout(600)
    expect(draft(pg)).to_have_count(0)
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1


def test_an_email_never_shown_opens_by_itself_once_on_load(page_as, expect):
    p, pg, side = page_as(AVERY)
    pg.wait_for_timeout(400)
    expect(draft(pg)).to_have_count(0)                     # nothing due yet
    miss_dana(pg)
    reload(pg)
    s = draft(pg)
    expect(s.get_by_role("heading", name="No-answer email to Dana")).to_be_visible()
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    assert side.paths("/api/bd/no-answer-emails/preview") == [{"contact_id": DANA_C}]
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    reload(pg)
    pg.wait_for_timeout(600)
    expect(draft(pg)).to_have_count(0)
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1


# ── the email cannot be saved yet: the button says what to do ─────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_with_no_address_add_an_email_opens_the_contact_page_with_edit_details_ready(page_as, expect, viewport):
    p, pg, side = page_as(AVERY, viewport=viewport)
    run_sql(side.url, "update contacts set email = null where id = %s", (DANA_C,))
    miss_dana(pg)
    reload(pg)
    add = na_line(pg).get_by_role("link", name="Add an email for Dana Whitlow")
    expect(add).to_be_visible()
    expect(na_line(pg).get_by_role("button", name=re.compile("Write the email"))).to_have_count(0)
    pg.wait_for_timeout(400)
    expect(draft(pg)).to_have_count(0)                     # it never opens by itself without an address
    assert side.paths("/api/bd/no-answer-emails/preview") == []
    if viewport is PHONE:
        tall_enough(add)
    shot(pg, "week-add-an-email-%s.png" % ("phone" if viewport is PHONE else "desktop"))
    finds = []
    pg.on("request", lambda r: finds.append(r.method) if "/find-email" in r.url and r.method == "POST" else None)
    add.click()
    pg.wait_for_selector("#cd-title", timeout=15000)
    expect(pg.locator('#cd-details [data-act="edit"]')).to_be_focused()
    expect(pg.locator('[data-act="find-email"]')).to_have_count(0)   # #1103: no Find button to press
    expect(pg.locator("#cd-details-fold")).to_have_attribute("open", "")
    expect(pg.locator("#cd-na")).to_contain_text("Email to write")
    assert "add=email" not in pg.url, pg.url
    pg.wait_for_timeout(600)
    assert finds == [], "a search started by itself"
    shot(pg, "contact-add-an-email-%s.png" % ("phone" if viewport is PHONE else "desktop"))


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_not_connected_connect_gmail_comes_back_with_the_pop_up_open_again(page_as, expect, viewport):
    p, pg, side = page_as(AVERY, viewport=viewport)
    run_sql(side.url, "delete from gmail_connections")
    miss_dana(pg)
    reload(pg)
    s = draft(pg)
    # It still opens by itself: the words can be written before Gmail is connected.
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nWords kept across Google.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    connect = na_line(pg).get_by_role("button", name="Connect Gmail to save the email to Dana Whitlow")
    expect(connect).to_be_visible()
    if viewport is PHONE:
        tall_enough(connect)
    shot(pg, "week-connect-gmail-%s.png" % ("phone" if viewport is PHONE else "desktop"))
    iid = side.try_id()
    back = []

    def google(route):
        back.append(side.paths("/api/bd/gmail/connect")[-1]["return_to"])
        side.google(route, back[-1])
    pg.route(re.compile(r"^https://accounts\.google\.com/"), google)
    # The Gmail status the pop-up waits on is held until "Gmail connected." shows, so the pop-up always opens
    # AFTER the toast: opening it must not wipe the confirmation (it did, whenever the page loaded quickly).
    side.hold_status = True
    to_google_and_back(pg, connect.click)
    assert back == ["/bd/?noanswer=%d" % iid], back
    expect(toasts(pg)).to_contain_text("Gmail connected.")
    side.release_status()
    expect(s.get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nWords kept across Google.")
    pg.wait_for_timeout(500)                                   # a cleared toast is gone (or leaving) by now
    live = pg.locator("#bd-toasts .toast:not(.toast-out)")
    if viewport is PHONE:
        expect(live).to_have_count(0)    # every sheet clears the toasts on a phone (BD.sheet), so none covers Save
    else:
        expect(live).to_contain_text("Gmail connected.")
    assert "noanswer" not in pg.url and "gmail=" not in pg.url, pg.url
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1
    pg.keyboard.press("Escape")
    expect(na_line(pg).get_by_role("button", name="Write the email to Dana Whitlow")).to_be_visible()


def test_the_pop_ups_own_connect_gmail_after_a_refused_save_comes_back_with_it_open(page_as, expect):
    """Not connected: the pop-up opens by itself, Avery writes and presses Save, the save is refused with Connect
    Gmail inside the pop-up; pressed, Google sends her back to This Week with the pop-up open on her words."""
    p, pg, side = page_as(AVERY)
    run_sql(side.url, "delete from gmail_connections")
    miss_dana(pg)
    reload(pg)
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nWritten before Gmail was connected.")
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("alert")).to_contain_text("Connect your Gmail first")
    connect = s.get_by_role("button", name="Connect Gmail")
    expect(connect).to_be_focused()
    iid = side.try_id()
    back = []

    def google(route):
        back.append(side.paths("/api/bd/gmail/connect")[-1]["return_to"])
        side.google(route, back[-1])
    pg.route(re.compile(r"^https://accounts\.google\.com/"), google)
    to_google_and_back(pg, connect.click)
    assert back == ["/bd/?noanswer=%d" % iid], back
    expect(draft(pg).get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nWritten before Gmail was connected.")
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1, "Claude is not asked again"


def test_back_from_google_with_a_dialled_call_the_pop_up_opens_once_the_call_box_closes(page_as, expect):
    """Avery dialled Dana (the call box waits, not yet saved) and then pressed Connect Gmail: back from Google the
    call box opens again first, the pop-up never over it; once she closes the call box, the pop-up opens on her
    words."""
    p, pg, side = page_as(AVERY)
    run_sql(side.url, "delete from gmail_connections")
    miss_dana(pg)
    reload(pg)
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nKept behind the call box.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    pg.route(re.compile(r"^https://accounts\.google\.com/"),
             lambda route: side.google(route, side.paths("/api/bd/gmail/connect")[-1]["return_to"]))
    pg.evaluate("t => sessionStorage.setItem('bd_call_started', JSON.stringify({contact_id: %d, task_id: t,"
                " at: Date.now()}))" % DANA_C, DANA)
    to_google_and_back(pg, na_line(pg).get_by_role("button", name=re.compile("^Connect Gmail")).click)
    call = pg.locator("#call-sheet")
    expect(call).to_be_visible()
    pg.wait_for_timeout(600)
    expect(draft(pg)).to_have_count(0)                     # never over the call box
    pg.keyboard.press("Escape")
    expect(call).to_be_hidden()
    expect(draft(pg).get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nKept behind the call box.")
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1


def test_an_unconfirmed_email_asks_to_confirm_first_then_reads_write_the_email(page_as, expect):
    p, pg, side = page_as(AVERY)
    rid = run_sql(side.url, "insert into find_runs (contact_id, started_by, automatic, state, started_at, finished_at)"
                            " values (%s, null, true, 'done', bd_now(), bd_now()) returning id", (DANA_C,))[0]["id"]
    run_sql(side.url, "insert into found_details (contact_id, run_id, kind, value, found, reason, status)"
                      " values (%s, %s, 'email', %s, false, 'Built from the pattern.', 'filled')", (DANA_C, rid, DANA_EMAIL))
    miss_dana(pg)
    reload(pg)
    pg.wait_for_timeout(400)
    expect(draft(pg)).to_have_count(0)                     # never opens by itself on an unconfirmed address
    confirm = na_line(pg).get_by_role("button", name="Confirm Dana Whitlow's email first")
    expect(confirm).to_be_visible()
    shot(pg, "week-confirm-first-desktop.png")
    confirm.click()
    pg.get_by_role("dialog", name=re.compile("not confirmed")).get_by_role("button", name="Confirmed").click()
    expect(na_line(pg).get_by_role("button", name="Write the email to Dana Whitlow")).to_be_visible()
    assert side.paths("/api/bd/no-answer-emails/preview") == []


def test_a_bad_address_with_a_phone_on_file_lands_on_edit_details(page_as, expect):
    """A mistyped address with a phone on file: Add an email focuses Edit details, where the address is fixed, and
    starts no search (the Nightly search is the only search since #1103)."""
    p, pg, side = page_as(AVERY)
    run_sql(side.url, "update contacts set email = 'dana at prairieridge' where id = %s", (DANA_C,))
    miss_dana(pg)
    reload(pg)
    add = na_line(pg).get_by_role("link", name="Add an email for Dana Whitlow")
    finds = []
    pg.on("request", lambda r: finds.append(r.method) if "/find-email" in r.url and r.method == "POST" else None)
    add.click()
    pg.wait_for_selector("#cd-title", timeout=15000)
    expect(pg.locator('#cd-details [data-act="edit"]')).to_be_focused()
    expect(pg.locator("#cd-details-fold")).to_have_attribute("open", "")
    pg.wait_for_timeout(400)
    assert finds == [], "a search started by itself"


# ── Several emails at once ────────────────────────────────────────────────────────────────────────────
def test_two_emails_closed_unsaved_each_keep_their_own_words(page_as, expect):
    """Prairie Ridge's email is closed with Avery's words; another email (any other pop-up) is then closed with
    its own. Write the email on Prairie Ridge still opens on hers, with no second preview: the tab keeps each
    email's words apart, not only the last one closed."""
    p, pg, side = page_as(AVERY)
    miss_dana(pg)
    reload(pg)
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nMy words for Prairie Ridge.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    pg.evaluate("""() => window.BDDraft.open({
      key: 'noanswer:999999', title: 'No-answer email to Sam', from: '', to: {name: 'Sam', email: 'sam@example.com'},
      source: null, preview: () => Promise.resolve({ok: true, email: {subject: 'Other', body: 'Other words.'}}),
      save: () => Promise.reject(new Error('not in this test')), connectTo: '/bd/',
      returnFocus: () => document.querySelector('#wk-greeting'), refocus: () => {} })""")
    expect(s.get_by_label("Subject")).to_have_value("Other")
    s.get_by_label("Email", exact=True).fill("Words for the other company.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    na_line(pg).get_by_role("button", name="Write the email to Dana Whitlow").click()
    expect(s.get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nMy words for Prairie Ridge.")
    assert len(side.paths("/api/bd/no-answer-emails/preview")) == 1, side.asked
    left = pg.evaluate("() => JSON.parse(sessionStorage.getItem('bd_gmail_draft'))")
    assert [(k["id"], k["body"]) for k in left] == [("noanswer:999999", "Words for the other company.")], left


def test_with_two_emails_never_shown_only_the_first_in_list_order_opens(page_as, expect):
    """Priya (Cedar Creek, whose row is Done this week) and Dana (Prairie Ridge, open) both missed: the open row
    comes first in the list, so Dana's opens by itself and Priya's does not. The next load opens Priya's, the
    one still never shown."""
    p, pg, side = page_as(AVERY)
    miss_dana(pg, PRIYA_C)
    miss_dana(pg)
    reload(pg)
    s = draft(pg)
    expect(s.get_by_role("heading", name="No-answer email to Dana")).to_be_visible()
    pg.wait_for_timeout(400)
    assert side.paths("/api/bd/no-answer-emails/preview") == [{"contact_id": DANA_C}], side.asked
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    reload(pg)
    expect(draft(pg).get_by_role("heading", name="No-answer email to Priya")).to_be_visible()
    assert side.paths("/api/bd/no-answer-emails/preview") == [{"contact_id": DANA_C}, {"contact_id": PRIYA_C}]


# ── Done never takes the email away ───────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_done_with_the_email_unsaved_keeps_email_to_write_everywhere(page_as, expect, viewport):
    tag = "phone" if viewport is PHONE else "desktop"
    p, pg, side = page_as(AVERY, viewport=viewport)
    miss_dana(pg)
    reload(pg)
    expect(draft(pg).get_by_label("Subject")).to_have_value(WORDS["subject"])
    pg.keyboard.press("Escape")
    expect(draft(pg)).to_have_count(0)
    pg.locator('[data-task="%d"] [data-act="done"]' % DANA).first.click()
    done = pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)
    expect(done).to_have_count(1)
    folded = pg.locator('#wk-done .wk-done-toggle[aria-expanded="false"]')   # a phone folds Done this week away
    if folded.count():
        folded.click()
    expect(done.locator(".wk-na")).to_contain_text("Email to write")
    expect(done.get_by_role("button", name="Write the email to Dana Whitlow")).to_be_visible()
    shot(pg, "week-done-email-to-write-%s.png" % tag)
    pg.goto(p.base + "/bd/contact.html?id=%d" % DANA_C)
    settle(pg, "contact.html")
    expect(pg.locator("#cd-na")).to_contain_text("Email to write")
    shot(pg, "contact-email-to-write-%s.png" % tag)
    pg.goto(p.base + "/bd/contacts.html?tab=done")
    settle(pg, "contacts.html")
    line = pg.locator('#ct-list .ct-acct[data-tab="done"][data-acct="%d"]' % PRAIRIE)
    expect(line.locator(".ct-na")).to_have_text("Email to write")
    shot(pg, "contacts-done-tab-email-to-write-%s.png" % tag)


def test_anyone_but_the_owner_reads_whose_it_is_and_gets_no_button(page_as, expect):
    p, pg, side = page_as(AVERY)
    miss_dana(pg)
    q, eg, eside = page_as(EMERY, "/bd/?owner=1")
    line = na_line(eg)
    expect(line).to_contain_text("Email to write (Avery's)")
    expect(line.locator("button, a")).to_have_count(0)
    eg.wait_for_timeout(600)
    expect(draft(eg)).to_have_count(0)
    assert eside.paths("/api/bd/no-answer-emails/preview") == []
    shot(eg, "week-email-to-write-admin-desktop.png")
