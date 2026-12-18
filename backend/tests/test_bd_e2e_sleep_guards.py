"""Sleep-mode guards where a person meets them (#1019, spec #1009; GLOSSARY.md "Archived account"), in a real
Chromium against the live app on the fixture seed.

Nothing can quietly wake or grow an Archived account. The pages offer nothing that would be refused ("Add
someone" is gone from the Others card; Draft email, the envelope and Details' email link are gone), and a
page drawn before the archive shows the server's "Restore <Company> first." where the person pressed:

  * Add contact opened with the company preset (?company=, the old Add someone link): the save is refused
    under the Company field and nobody is added. The real server answers.
  * Draft email on a contact page drawn before the archive: the sheet closes (keeping any typed words),
    the refusal is a toast, and the page reads the contact again, with focus on the archived notice. The
    envelope: no Gmail window, the words in a toast, the page catches up. The Gmail routes are answered in
    the browser (this live app has no Gmail set up), with the refusal the real server gives
    (tests/test_bd_gmail_api.py proves it).
  * The Contacts list's Archived tab: a person's email is text, never a Gmail link.

  10 Prairie Ridge Builders LLC   Dana Whitlow 21 (Avery's, alone there), dana.whitlow@prairieridge.example.com.
Everything is made up.
"""
import os
import re

import pytest

from _bd_browser import DESKTOP, Page, api, reseed, run_sql, sideways, toasts
from test_bd_e2e_gmail import AVERY, CONNECTED, DANA, Gmail, env, expect  # noqa: F401

PHONE_375 = {"width": 375, "height": 812}
PRAIRIE = 10
RESTORE = "Restore Prairie Ridge Builders LLC first."
REFUSAL = {"ok": False, "code": "conflict", "message": RESTORE, "fields": {"company": RESTORE}}
SHOTS = os.environ.get("BD_E2E_SHOTS")   # a folder to keep screenshots of the looks in (for a PR), else none


@pytest.fixture
def open_as(env):
    """open_as(path, gmail=None, viewport, wait) -> (Page, page), as Avery. With `gmail` its routes are
    answered in the browser; Gmail's own pages are a stand-in, so nothing reaches Google."""
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, gmail=None, viewport=DESKTOP, wait="#cd-title"):
        p = Page(b, base, viewport, email=AVERY)
        opened.append(p)
        if gmail is not None:
            p.page.route(re.compile(r"/api/bd/(gmail(/.*)?|(interactions|contacts)/\d+/gmail-(draft(/preview)?|compose))(\?.*)?$"),
                         gmail.answer)
        p.ctx.route(re.compile(r"^https://mail\.google\.com/"),
                    lambda r: r.fulfill(status=200, content_type="text/html", body="<title>Gmail</title>"))
        pg = p.open_signed_in(path)
        if wait:
            pg.locator(wait).first.wait_for(timeout=15000)
        return p, pg
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == [], p.bd_errors()
        p.close()


def archive(pg, archived=True):
    """Prairie Ridge, through the real archive route, as the page's signed-in Avery (its owner)."""
    got = pg.evaluate("async (b) => (await BDApi.post(BDApi.path('contacts', 'accounts', %d, 'archive'), b)).ok"
                      % PRAIRIE, {"archived": archived})
    assert got is True


def shot(pg, name):
    if SHOTS:
        pg.screenshot(path="%s/%s.png" % (SHOTS, name), full_page=True)


def header_draft(pg):
    return pg.locator('.cd-head [data-act="gmail-draft"][data-entry="contact"]')


# ── Add someone, and Add contact with the company preset ─────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["desktop", "phone"])
def test_add_someone_is_gone_and_the_preset_add_page_is_refused_under_company(open_as, expect, viewport):
    open_, url = open_as
    p, pg = open_("/bd/contact.html?id=%d" % DANA, viewport=viewport)
    expect(pg.locator("#cd-others .cd-add-someone")).to_have_count(1)         # alone there, awake
    href = pg.locator("#cd-others .cd-add-someone").get_attribute("href")
    archive(pg)
    pg.reload()
    pg.locator("#cd-archived").wait_for(timeout=15000)
    expect(pg.locator("#cd-others .cd-add-someone")).to_have_count(0)
    # The old link (a bookmark, or a page drawn before the archive): the server is what refuses.
    before = run_sql(url, "select count(*) as n from contacts")[0]["n"]
    p2, add = open_(href, viewport=viewport, wait="#add-name")
    expect(add.locator("#add-company")).to_have_value("Prairie Ridge Builders LLC")
    add.fill("#add-name", "Morgan Example")
    add.locator("#add-submit").click()
    err = add.locator("#add-company-err")
    expect(err).to_have_text(RESTORE)
    expect(add.locator("#add-company")).to_have_attribute("aria-invalid", "true")
    # Only the refusal: no green check on the company, no "Dana already works at..." question to answer.
    expect(add.locator("#add-company-check")).to_be_hidden()
    expect(add.locator("#add-dupe")).to_be_hidden()
    expect(toasts(add)).to_have_count(0)                                    # never "Morgan Example added."
    assert run_sql(url, "select count(*) as n from contacts")[0]["n"] == before, "nobody is added"
    assert sideways(add) <= 1
    shot(add, "add-preset-refused-%s" % ("phone" if viewport is PHONE_375 else "desktop"))
    assert p2.http == [(409, "/api/bd/contacts")], p2.http
    p2.http.clear()                                                       # the one refusal this test expects
    # Restored, the same page adds them.
    archive(add, archived=False)
    add.locator("#add-submit").click()
    expect(toasts(add)).to_contain_text("Morgan Example added.")


# ── Draft email and the envelope on a page drawn before the archive ──────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["desktop", "phone"])
def test_a_stale_pages_draft_email_says_restore_first_and_the_page_catches_up(open_as, expect, viewport):
    """Claude is never asked to write To a sleeping company: the sheet closes, the refusal is a toast, and the
    page reads the contact again, with focus on the archived notice and no way left to email Dana."""
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    g.preview = {"status": 409, "body": REFUSAL}
    p, pg = open_("/bd/contact.html?id=%d" % DANA, g, viewport=viewport)
    expect(header_draft(pg)).to_have_text("Draft email")
    archive(pg)
    header_draft(pg).click()
    expect(toasts(pg)).to_contain_text(RESTORE)
    expect(pg.locator("#cd-gd-sheet")).to_have_count(0)
    notice = pg.locator("#cd-archived")
    expect(notice).to_contain_text("Prairie Ridge Builders LLC is archived")          # read again
    expect(notice).to_be_focused()
    shot(pg, "draft-email-refused-%s" % ("phone" if viewport is PHONE_375 else "desktop"))
    expect(header_draft(pg)).to_have_count(0)
    expect(pg.locator('[data-act="gmail-draft"]')).to_have_count(0)                    # no call's either
    expect(pg.locator('.cd-head [data-act="mail-out"]')).to_have_count(0)
    expect(pg.locator('#cd-details [data-act="mail-detail"]')).to_have_count(0)
    assert g.posts("/gmail-draft") == [], "nothing saved"
    assert p.http == [(409, "/api/bd/contacts/%d/gmail-draft/preview" % DANA)], p.http
    p.http.clear()


def test_a_save_refused_for_the_archive_keeps_the_words_for_after_the_restore(open_as, expect):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    g.save = {"status": 409, "body": REFUSAL}
    p, pg = open_("/bd/contact.html?id=%d" % DANA, g)
    header_draft(pg).click()
    s = pg.locator("#cd-gd-sheet")
    expect(s.get_by_label("Subject")).to_have_value("Spring floor schedule")
    archive(pg)
    s.get_by_label("Email").fill("My own words for Dana.")
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(toasts(pg)).to_contain_text(RESTORE)
    expect(s).to_have_count(0)
    expect(pg.locator("#cd-archived")).to_be_focused()
    # Restored from the notice: Draft email is back and opens on the words typed, without Claude.
    pg.locator('#cd-archived [data-act="restore"]').click()
    expect(pg.locator("#cd-archived")).to_have_count(0)
    header_draft(pg).click()
    expect(pg.locator("#cd-gd-sheet").get_by_label("Email")).to_have_value("My own words for Dana.")
    assert len([1 for _m, pth, _b in g.asked if pth.endswith("/gmail-draft/preview")]) == 1
    assert p.http == [(409, "/api/bd/contacts/%d/gmail-draft" % DANA)], p.http
    p.http.clear()


def test_a_stale_pages_envelope_opens_no_gmail_window_and_says_restore_first(open_as, expect):
    open_, url = open_as
    g = Gmail(url, CONNECTED)
    g.compose = {"status": 409, "body": REFUSAL}
    p, pg = open_("/bd/contact.html?id=%d" % DANA, g)
    env_btn = pg.locator('.cd-head [data-act="mail-out"]')
    expect(env_btn).to_have_count(1)
    archive(pg)
    reached = []
    p.ctx.on("request", lambda r: reached.append(r.url) if r.url.startswith("https://mail.google.com/") else None)
    with p.ctx.expect_page() as info:
        env_btn.click()
    tab = info.value
    for _ in range(150):
        if tab.is_closed():
            break
        pg.wait_for_timeout(100)
    assert tab.is_closed() and reached == [], "no Gmail window opens To someone at a sleeping company"
    expect(toasts(pg)).to_contain_text(RESTORE)
    expect(pg.locator("#cd-archived")).to_be_visible()
    expect(env_btn).to_have_count(0)
    expect(pg.locator("#cd-ask-slot")).not_to_contain_text("Did you send something?")
    assert api(pg, "/api/bd/contacts/%d" % DANA)["account"]["archived_at"]
    assert p.http == [(409, "/api/bd/contacts/%d/gmail-compose" % DANA)], p.http
    p.http.clear()


# ── The Contacts list's Archived tab ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize("gmail", [None, CONNECTED], ids=["no-gmail", "gmail-connected"])
def test_the_archived_tabs_email_is_text_and_opens_no_gmail_window(open_as, expect, gmail):
    """On the Archived tab a person's email is words, as on their page: without Gmail connected the link
    would open Gmail's compose window To them with no server check, and with it the click is only refused."""
    open_, url = open_as
    g = Gmail(url, gmail) if gmail else None
    p, pg = open_("/bd/contacts.html?tab=archived", g, wait="#ct-list .ct-acct, #ct-list .empty")
    archive(pg)
    pg.reload()
    row = pg.locator('#ct-list .ct-acct[data-acct="%d"]' % PRAIRIE)
    row.locator(".ct-acct-toggle").click()
    dana = row.locator('.ct-person[data-contact="%d"]' % DANA)
    expect(dana.locator(".ct-p-email")).to_contain_text("dana.whitlow@prairieridge.example.com")
    expect(dana.locator(".ct-p-email a")).to_have_count(0)
    expect(pg.locator("#ct-list a.ct-p-mail")).to_have_count(0)
    if g:
        assert g.posts("/gmail-compose") == []
    else:
        shot(pg, "archived-tab-email-text-desktop")
        pg.set_viewport_size(PHONE_375)
        expect(dana.locator(".ct-p-name")).to_be_visible()
        assert sideways(pg) <= 1
        shot(pg, "archived-tab-email-text-phone")
