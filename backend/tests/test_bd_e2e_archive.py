"""Archive a company, the Archived tab and Restore in a real Chromium, against the live app (#1017).

GLOSSARY.md "Archived account": an account (a company) put to sleep. Every person there leaves every
list, the company leaves the BD and Maintenance tabs and sits on a third tab, Archived, until its owner
or a BD admin restores it. Every test starts from the FIXTURE SEED (backend/bd/ops/fixture_seed.py), put
back before each test, on a server whose business day is pinned to the seed's Wednesday, 2026-11-04.
The expected values are worked by hand from the seed:

  10 Prairie Ridge Builders LLC   Dana Whitlow 21 (Avery's), her open follow-up 302 on Avery's list this
                                  week; so Avery owns the account (one person: "1 person.")
  16 Bluestem Logistics           Lena 27 (Avery's), Sam 28 (Blair's), Ines 29 (Devon's): Avery owns it
                                  (the tie breaks by name); three people: "3 people."
  This Week, Avery: "1 of 3 done" (Priya's Cedar Creek done; Hal's maintenance row and Dana's open).

What it proves, for the ticket: the confirm names the company and its people count and asks "Why?"
(optional); the contact page's notice (who, when, why) and its gates (the Log menu holds only "Add a
note"; no Record a Call, no Draft email, no Done); Restore from the contact page; the Archived tab (its
row, its opened panel, the tab Restore puts it back on), its keyboard arrows round all three tabs and
?tab=archived; Restore from the tab, only for the owner and a BD admin; a search finds a person at an
archived company on the Archived tab; This Week marks the row "Archived" with no Undo and the "N of 10
done" stays as it was; desktop 1280 and phone 375.
"""
import re

import pytest

from _bd_browser import DESKTOP, Page, api, browser, live_app_db, require_playwright, reseed, sideways, toasts

AVERY = "avery.quill@example.com"         # salesperson, owns accounts 10 and 16
BLAIR = "blair.fenn@example.com"          # salesperson, owns neither
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin

PHONE_375 = {"width": 375, "height": 812}

DANA = 21
PRAIRIE, BLUESTEM = 10, 16
PRAIRIE_NAME, BLUESTEM_NAME = "Prairie Ridge Builders LLC", "Bluestem Logistics"
DANA_TASK = 302


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, viewport=DESKTOP, wait=None):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        pg = p.open_signed_in(path)
        if wait:
            pg.locator(wait).first.wait_for(timeout=15000)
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


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────
def archive_by_api(pg, company_id, archived=True, reason=None):
    """POST the archive route through the page's own BDApi (signed in as the page is)."""
    body = {"archived": archived}
    if reason:
        body["reason"] = reason
    return pg.evaluate("async ([id, b]) => { try { return await BDApi.post(BDApi.path('contacts', 'accounts', id,"
                       " 'archive'), b); } catch (e) { return {status: e.status, message: e.message}; } }",
                       [company_id, body])


def contacts_page(page_as, email, query="", viewport=DESKTOP):
    return page_as("/bd/contacts.html" + query, email, viewport, wait="#ct-list .ct-acct, #ct-list .empty")


def acct(pg, cid):
    return pg.locator('#ct-list .ct-acct[data-acct="%d"]' % cid)


def open_row(pg, cid):
    row = acct(pg, cid)
    row.locator(".ct-acct-toggle").click()
    return row


def selected_tab(pg):
    return pg.locator('[role="tab"][aria-selected="true"]').get_attribute("data-tab")


# ── the contact page ─────────────────────────────────────────────────────────────────────────────
def test_the_confirm_names_the_company_and_its_people_and_asks_why(page_as, expect):
    _, pg = page_as("/bd/contact.html?id=27", AVERY, wait="#cd-title")       # Lena, at Bluestem (3 people)
    pg.locator('[data-act="archive"]').click()
    dlg = pg.locator(".dialog")
    expect(dlg).to_contain_text("Archive " + BLUESTEM_NAME + "?")
    expect(dlg).to_contain_text("3 people. They leave every list until you restore the company.")
    expect(dlg).to_contain_text("Why? (optional)")
    expect(dlg.locator("input")).to_be_focused()
    dlg.locator('[data-act="no"]').click()
    expect(pg.locator(".dialog")).to_have_count(0)
    assert not api(pg, "/api/bd/contacts/27")["account"]["archived_at"], "Cancel archives nothing"


def test_archive_from_the_contact_page_shows_the_notice_and_its_gates_then_restore(page_as, expect):
    _, pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    expect(pg.locator('[data-act="done"]')).to_have_count(1)        # her row is open on Avery's list
    had_draft = pg.locator('[data-act="gmail-draft"]').count()
    assert had_draft, "Draft email is there before the archive"
    # Before: Avery may mark Dana primary, and the Others card (she is alone there) offers Add someone.
    expect(pg.locator('.cd-head [data-act="primary-person"]')).to_have_count(1)
    expect(pg.locator("#cd-others .cd-add-someone")).to_have_count(1)
    pg.locator('[data-act="archive"]').click()
    dlg = pg.locator(".dialog")
    expect(dlg).to_contain_text("Archive " + PRAIRIE_NAME + "?")
    expect(dlg).to_contain_text("1 person. They leave every list until you restore the company.")
    dlg.locator("input").fill("Closed for winter")
    dlg.locator('[data-act="yes"]').click()
    notice = pg.locator("#cd-archived")
    expect(notice).to_have_text(re.compile(
        re.escape(PRAIRIE_NAME + " is archived, by Avery Quill on Nov 4, 2026. Why: Closed for winter.")))
    expect(toasts(pg)).to_contain_text("Archived. " + PRAIRIE_NAME + " is off every list.")
    acc = api(pg, "/api/bd/contacts/%d" % DANA)["account"]
    assert acc["archived_at"] and acc["archive_reason"] == "Closed for winter"
    # The gates: no Done, no Draft email, no Record a Call, no primary star button (the Archived tab has
    # none either), no Add someone into the sleeping company; the Log menu holds only "Add a note".
    for hook in ('[data-act="done"]', '[data-act="gmail-draft"]', '[data-act="record"]', '[data-act="archive"]',
                 '[data-act="primary-person"]', ".cd-add-someone"):
        expect(pg.locator(hook)).to_have_count(0)
    pg.locator('.cd-head [data-act="log-menu"]').click()
    expect(pg.locator(".menu .menu-item")).to_have_count(1)
    expect(pg.locator(".menu .menu-item")).to_have_text(re.compile("Add a note"))
    pg.keyboard.press("Escape")
    # Restore from the notice: the notice goes, the row is back on this week's list.
    notice.locator('[data-act="restore"]').click()
    expect(pg.locator("#cd-archived")).to_have_count(0)
    expect(pg.locator('[data-act="done"]')).to_have_count(1)
    expect(pg.locator('.cd-head [data-act="primary-person"]')).to_have_count(1)
    expect(pg.locator("#cd-others .cd-add-someone")).to_have_count(1)
    assert not api(pg, "/api/bd/contacts/%d" % DANA)["account"]["archived_at"]


def test_others_at_an_archived_account_still_names_everyone_there(page_as, expect):
    """The archive is the whole company's, so Lena's colleagues sleep with her: the card names them."""
    _, pg = page_as("/bd/contact.html?id=27", AVERY, wait="#cd-title")       # Lena, at Bluestem (3 people)
    assert archive_by_api(pg, BLUESTEM)["ok"] is True
    _, pg = page_as("/bd/contact.html?id=27", AVERY, wait="#cd-archived")
    others = pg.locator("#cd-others")
    expect(others.locator(".cd-other")).to_have_count(2)
    expect(others).to_contain_text("Sam")
    expect(others).not_to_contain_text("No one else here yet.")


def test_the_contact_page_has_no_restore_for_someone_who_does_not_own_the_account(page_as, expect):
    p, pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    assert archive_by_api(pg, PRAIRIE, reason="Closed for winter")["ok"] is True
    for email in (BLAIR, DEVON):
        _, other = page_as("/bd/contact.html?id=%d" % DANA, email, wait="#cd-archived")
        expect(other.locator("#cd-archived")).to_contain_text(PRAIRIE_NAME + " is archived")
        expect(other.locator('[data-act="restore"]')).to_have_count(0)
        expect(other.locator('[data-act="archive"]')).to_have_count(0)


# ── the Archived tab ─────────────────────────────────────────────────────────────────────────────
# The controls an Archived account's row must not have. Each one is on the same row on the BD tab first,
# so a hook that matches nothing fails there instead of passing below.
ASLEEP = ('.ct-p-phone a', '.ct-p-draft', '[data-act="primary-person"]', '.ct-people-foot a[href*="add.html"]',
          "[data-more]")


def test_the_archived_tab_lists_the_account_and_restore_puts_it_back(page_as, expect):
    _, pg = contacts_page(page_as, AVERY)
    expect(pg.locator("#ct-tab-archived")).to_have_text(re.compile(r"^Archived\s*0$"))
    awake = open_row(pg, BLUESTEM)
    for hook in ASLEEP:
        assert awake.locator(hook).count() >= 1, hook + " is on the row before the archive"
    assert archive_by_api(pg, BLUESTEM, reason="Moved out of state")["ok"] is True
    _, pg = contacts_page(page_as, AVERY, "?tab=archived")
    assert selected_tab(pg) == "archived"
    expect(pg.locator("#ct-tab-archived")).to_have_text(re.compile(r"^Archived\s*1$"))
    expect(pg.locator("#ct-tab-bd")).to_have_text(re.compile(r"^BD accounts\s*7$"))
    expect(pg.locator("#ct-list .ct-acct")).to_have_count(1)
    row = acct(pg, BLUESTEM)
    expect(row.locator(".ct-archived-pill")).to_have_text("Archived Nov 4, 2026 by Avery Quill")
    row = open_row(pg, BLUESTEM)
    panel = row.locator(".ct-archived")
    expect(panel).to_contain_text(BLUESTEM_NAME + " is archived, by Avery Quill on Nov 4, 2026. Why: Moved out of state.")
    expect(panel).to_contain_text("It goes back to the BD tab when restored.")
    expect(row.locator(".ct-person")).to_have_count(3)
    # Asleep: no Call, no Draft email, no primary star button, no Add someone here, no "..." menu.
    for hook in ASLEEP:
        expect(row.locator(hook)).to_have_count(0)
    panel.get_by_role("button", name="Restore " + BLUESTEM_NAME).click()
    expect(toasts(pg)).to_contain_text("Restored. " + BLUESTEM_NAME + " is back on the BD tab.")
    expect(pg.locator("#ct-list .empty")).to_contain_text("No archived accounts.")
    expect(pg.locator("#ct-tab-bd")).to_have_text(re.compile(r"^BD accounts\s*8$"))
    expect(pg.locator("#ct-tab-archived")).to_be_focused()
    assert api(pg, "/api/bd/contacts/accounts?category=bd&limit=50")["total"] == 8


def test_the_archived_tab_says_the_maintenance_tab_for_a_maintenance_account(page_as, expect):
    _, pg = contacts_page(page_as, AVERY)
    assert archive_by_api(pg, 17)["ok"] is True                    # Kaw Valley Cold Storage, Avery's
    _, pg = contacts_page(page_as, AVERY, "?tab=archived")
    panel = open_row(pg, 17).locator(".ct-archived")
    expect(panel).to_contain_text("Kaw Valley Cold Storage is archived, by Avery Quill on Nov 4, 2026.")
    expect(panel).to_contain_text("It goes back to the Maintenance tab when restored.")
    expect(pg.locator("#ct-tab-maintenance")).to_have_text(re.compile(r"^Maintenance\s*0$"))


@pytest.mark.parametrize("email, may", [(AVERY, True), (EMERY, True), (BLAIR, False), (DEVON, False)],
                         ids=["owner", "admin", "other-salesperson", "manager"])
def test_restore_on_the_tab_is_for_the_owner_and_a_bd_admin(page_as, expect, email, may):
    _, pg = contacts_page(page_as, AVERY)
    assert archive_by_api(pg, BLUESTEM)["ok"] is True
    _, pg = contacts_page(page_as, email, "?tab=archived")
    row = open_row(pg, BLUESTEM)
    expect(row.locator(".ct-archived")).to_be_visible()
    expect(row.locator('[data-act="restore"]')).to_have_count(1 if may else 0)


def test_the_tab_arrows_go_round_all_four_tabs(page_as, expect):
    """Four tabs since the Done tab (#1020, tests/test_bd_e2e_done_tab.py): End is Done, Archived is left of it."""
    _, pg = contacts_page(page_as, AVERY)
    pg.locator("#ct-tab-bd").focus()
    walk = []
    for key in ("ArrowRight", "ArrowRight", "ArrowRight", "ArrowRight", "Home", "End", "ArrowLeft"):
        pg.keyboard.press(key)
        walk.append(selected_tab(pg))
        assert pg.evaluate("() => document.activeElement.getAttribute('data-tab')") == walk[-1]
    assert walk == ["maintenance", "archived", "done", "bd", "bd", "done", "archived"]
    assert "tab=archived" in pg.url, "the address follows the tab"
    expect(pg.locator("#ct-list .empty")).to_contain_text("No archived accounts.")
    expect(pg.locator("#ct-tab-archived")).to_have_attribute("tabindex", "0")
    expect(pg.locator("#ct-tab-bd")).to_have_attribute("tabindex", "-1")


def test_a_search_finds_a_person_at_an_archived_company_on_the_archived_tab(page_as, expect):
    _, pg = contacts_page(page_as, AVERY)
    assert archive_by_api(pg, PRAIRIE)["ok"] is True
    _, pg = contacts_page(page_as, AVERY)
    pg.fill("#ct-q", "913-555-0101")                               # Dana's phone
    expect(pg.locator("#ct-tab-archived")).to_have_attribute("aria-selected", "true")
    expect(pg.locator(".ct-person.is-match")).to_have_attribute("data-contact", str(DANA))
    expect(pg.locator("#ct-count")).to_contain_text("Dana Whitlow at " + PRAIRIE_NAME + ".")


# ── This Week ────────────────────────────────────────────────────────────────────────────────────
HAL_TASK = 301                             # Hal Brecken's maintenance row, open on Avery's list


def wait_week(pg):
    pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
    pg.wait_for_function("() => !document.querySelector('#main .skeleton, #wk-tray .skeleton')", timeout=15000)


def test_this_week_marks_the_row_archived_with_no_undo_and_the_count_stays(page_as, expect):
    _, pg = page_as("/bd/", AVERY, wait="#summary .wk-progress-in")
    wait_week(pg)
    before = api(pg, "/api/bd/week")["week"]
    tray_dana = pg.locator('#wk-tray .wk-tray-item[data-contact="%d"]' % DANA)
    expect(tray_dana).to_have_count(1)                             # her next step waits to be confirmed
    # Custom cadence on Dana's line (#1107): in this page view her row gets its Undo...
    pg.locator('[data-task="%d"] .wk-co-head [data-act="snooze"]' % DANA_TASK).click()
    pg.locator('.cc-dialog.is-open [data-cc="1_week"]').click()   # the closing picker stays in the page 220 ms
    row = pg.locator('#wk-done [data-task="%d"]' % DANA_TASK)
    expect(row.locator('[data-act="reopen"]')).to_have_count(1)
    # ...then, behind the page's back, the row is put back and her company archived, which takes it off
    # again, this time by the archive. Custom cadence on Hal's line makes the page fetch the week again.
    assert pg.evaluate("async (id) => (await BDApi.post(BDApi.path('tasks', id, 'reopen'))).ok", DANA_TASK) is True
    assert archive_by_api(pg, PRAIRIE)["ok"] is True
    pg.locator('[data-task="%d"] [data-act="snooze"]' % HAL_TASK).first.click()     # Hal is Next up now
    pg.locator('.cc-dialog.is-open [data-cc="1_week"]').click()   # the closing picker stays in the page 220 ms
    expect(pg.locator('#wk-done [data-task="%d"]' % HAL_TASK)).to_contain_text("Back the week of Nov 9")
    wait_week(pg)
    expect(row).to_have_attribute("data-status", "snoozed")
    expect(row.locator(".wk-outcome")).to_have_text("Archived")
    expect(row.locator('[data-act="reopen"]')).to_have_count(0)    # even in the view that had its Undo
    expect(tray_dana).to_have_count(0)                             # her next step leaves the tray too
    after = api(pg, "/api/bd/week")["week"]
    assert (after["done_count"], after["total"]) == (before["done_count"], before["total"])
    expect(pg.locator("#summary")).to_contain_text("1 of 3 done")


# ── phone width ──────────────────────────────────────────────────────────────────────────────────
def test_on_a_phone_the_archived_tab_fits_and_restore_is_full_size(page_as, expect):
    _, pg = contacts_page(page_as, AVERY)
    assert archive_by_api(pg, BLUESTEM, reason="Moved out of state")["ok"] is True
    _, pg = contacts_page(page_as, AVERY, "?tab=archived", PHONE_375)
    row = open_row(pg, BLUESTEM)
    btn = row.locator('[data-act="restore"]')
    expect(btn).to_be_visible()
    assert btn.bounding_box()["height"] >= 43.5, btn.bounding_box()
    tab = pg.locator("#ct-tab-archived").bounding_box()
    assert tab["height"] >= 43.5 and tab["x"] + tab["width"] <= PHONE_375["width"] + 0.5, tab
    assert sideways(pg) <= 1
