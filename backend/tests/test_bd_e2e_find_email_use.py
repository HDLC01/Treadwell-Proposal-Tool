"""Find email's Use this email / Use this phone and Not them (#999) on the contact page, in a real Chromium
against the live app on the fixture seed (tests/test_bd_e2e_find_email.py's set-up: Find email on, the
routes not stubbed, each search's outcome written by SQL the way the worker writes it).

Gmail is answered in the browser as connected where a test checks the header's Draft email, so the only
thing that keeps it off is a missing email address.

The fixture seed, Wed 2026-11-04 (bd/ops/fixture_seed.py):
  23 Marisa Cole (Avery's), Cottonwood & Sons Paving: her email taken off
  27 Lena Ortiz (Avery's), Bluestem Logistics: her phone taken off
  21 Dana Whitlow (Avery's): dana.whitlow@prairieridge.example.com
  Avery Quill (salesperson), Devon Hale (manager). Everything is made up.
"""
import re

import pytest

from _bd_browser import DESKTOP, PHONE, Page, run_sql, reseed
from test_bd_e2e_find_email import (AVERY, DEVON, LENA, MARISA, MARISAS, TEAM_PAGE, env, expect,  # noqa: F401
                                    finished_search)

FOUND = "marisa.cole@cottonwoodpaving.example.com"
CONNECTED = {"available": True, "connected": True, "email": AVERY, "connected_at": "2026-11-04T09:00:00-06:00",
             "message": None}


@pytest.fixture
def open_page(env):
    base, url, b = env
    reseed(url)
    run_sql(url, "update contacts set email = null where id = %s", (MARISA,))
    run_sql(url, "update contacts set phone = null where id = %s", (LENA,))
    opened = []
    expected = []           # BD answers of 400 and up a test means to get: (status, path)

    def _open(cid, email, viewport=DESKTOP):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        # Gmail connected, so Draft email is off only for want of an address.
        p.page.route(re.compile(r"/api/bd/gmail(\?.*)?$"),
                     lambda r: r.fulfill(status=200, json={"ok": True, "gmail": CONNECTED}))
        pg = p.open_signed_in("/bd/contact.html?id=%d" % cid)
        pg.locator("#cd-title").wait_for(timeout=15000)
        return pg
    _open.expected = expected
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == expected, p.bd_errors()
        p.close()


def db_value(url, sql, params):
    [row] = run_sql(url, sql, params)
    return list(row.values())[0] if isinstance(row, dict) else row[0]


def test_each_result_offers_use_for_an_email_or_phone_and_not_them_for_all(open_page, expect):
    open_, url = open_page
    finished_search(url, MARISA, details=MARISAS)
    pg = open_(MARISA, AVERY)
    items = pg.locator("#cd-find .cd-find-item")
    expect(items).to_have_count(3)
    expect(items.nth(0).locator("button")).to_have_text(["Use this email", "Not them"])
    expect(items.nth(1).locator("button")).to_have_text(["Not them"])           # a profile link
    expect(items.nth(2).locator("button")).to_have_text(["Use this email", "Not them"])


def test_use_this_email_fills_details_turns_draft_email_on_and_writes_the_history_line(open_page, expect):
    open_, url = open_page
    finished_search(url, MARISA, details=MARISAS)
    pg = open_(MARISA, AVERY)
    draft = pg.locator(".cd-head .cd-draft")
    expect(draft).to_be_disabled()
    expect(pg.locator("#cd-gd-why-contact")).to_have_text(
        "Add an email address for Marisa in Details first, or press Find email.")

    pg.locator("#cd-find .cd-find-item").nth(0).get_by_role("button", name="Use this email").click()

    expect(pg.locator('#cd-details [data-act="mail-detail"]')).to_have_text(FOUND)
    expect(draft).to_be_enabled()
    expect(pg.locator("#cd-gd-why-contact")).to_have_count(0)
    used = pg.locator("#cd-find .cd-find-item").nth(0)
    expect(used.locator(".cd-find-used")).to_have_text("Used")
    expect(used.locator("button")).to_have_count(0)

    line = pg.locator("#cd-history .cd-tl-item.is-event").filter(has_text="Email found on the web")
    expect(line).to_have_count(1)
    expect(line.locator(".cd-tl-note")).to_have_text(FOUND + ", used by Avery Quill.")
    src = line.locator("a.cd-tl-src")
    expect(src).to_have_attribute("href", TEAM_PAGE)
    expect(src).to_have_attribute("target", "_blank")
    expect(src).to_have_text("From cottonwoodpaving.example.com")
    assert db_value(url, "select email from contacts where id = %s", (MARISA,)) == FOUND


def test_use_this_phone_fills_the_phone(open_page, expect):
    open_, url = open_page
    finished_search(url, LENA, details=[("phone", "+19135550142", None, False, "A guess from the front desk.")])
    pg = open_(LENA, AVERY)
    pg.get_by_role("button", name="Use this phone").click()
    expect(pg.locator("#cd-details .cd-tel")).to_have_text("913-555-0142")
    line = pg.locator("#cd-history .cd-tl-item.is-event").filter(has_text="Phone found on the web")
    expect(line.locator(".cd-tl-note").first).to_have_text("913-555-0142, used by Avery Quill.")
    expect(line).to_contain_text("A guess, not found on a page.")
    expect(line.locator("a")).to_have_count(0)


def test_use_asks_before_replacing_an_email_typed_in_meanwhile(open_page, expect):
    open_, url = open_page
    finished_search(url, MARISA, details=MARISAS)
    pg = open_(MARISA, AVERY)
    # Someone typed an address into Details after this page loaded.
    run_sql(url, "update contacts set email = 'marisa@typed.example.com' where id = %s", (MARISA,))
    use = pg.locator("#cd-find .cd-find-item").nth(0).get_by_role("button", name="Use this email")

    use.click()
    ask = pg.get_by_role("alertdialog")
    expect(ask.locator(".dialog-title")).to_have_text("Replace Marisa's email?")
    expect(ask.locator(".dialog-text")).to_have_text(
        "Details already has marisa@typed.example.com. Use " + FOUND + " instead?")
    ask.get_by_role("button", name="Keep it").click()
    expect(ask).to_have_count(0)
    assert db_value(url, "select email from contacts where id = %s", (MARISA,)) == "marisa@typed.example.com"

    pg.locator("#cd-find .cd-find-item").nth(0).get_by_role("button", name="Use this email").click()
    pg.get_by_role("alertdialog").get_by_role("button", name="Replace").click()
    expect(pg.locator('#cd-details [data-act="mail-detail"]')).to_have_text(FOUND)
    # The two refusals that asked; the third press, with Replace, went through.
    did = db_value(url, "select id from found_details where contact_id = %s and value = %s", (MARISA, FOUND))
    open_.expected.extend([(409, "/api/bd/contacts/%d/found-details/%d/use" % (MARISA, did))] * 2)
    assert db_value(url, "select email from contacts where id = %s", (MARISA,)) == FOUND


def test_not_them_hides_the_result_for_good(open_page, expect):
    open_, url = open_page
    finished_search(url, MARISA, details=MARISAS)
    pg = open_(MARISA, AVERY)
    right_person = pg.locator("#cd-confirm").get_attribute("aria-checked")
    pg.locator("#cd-find .cd-find-item").nth(0).get_by_role("button", name="Not them").click()
    items = pg.locator("#cd-find .cd-find-item")
    expect(items).to_have_count(2)
    expect(pg.locator("#cd-find")).not_to_contain_text(FOUND)
    expect(pg.locator(".cd-dupe")).to_have_count(0)
    pg.reload()
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(2)
    # Not them is about one found detail: "Still the right person?" is as it was, and nothing was logged.
    expect(pg.locator("#cd-confirm")).to_have_attribute("aria-checked", right_person)
    assert db_value(url, "select count(*) from events where contact_id = %s and kind = 'unconfirmed'", (MARISA,)) == 0


@pytest.mark.parametrize("press", ["Not them", "Use this phone"])
def test_a_look_sent_before_a_press_never_undoes_it(open_page, expect, press):
    # Lena: an earlier search left phone P shown, and Search again is still running, so the page keeps
    # looking. One look goes out, Avery presses, and only then does that look's (older) answer arrive.
    open_, url = open_page
    phone = "+19135550142"
    finished_search(url, LENA, finished="2026-11-03 15:00:00+00",
                    details=[("phone", phone, None, False, "A guess from the front desk.")])
    run_sql(url, "insert into find_runs (contact_id, started_by, state, started_at)"
                 " values (%s, 1, 'running', bd_now())", (LENA,))
    pg = open_(LENA, AVERY)
    item = pg.locator("#cd-find .cd-find-item")
    expect(item.get_by_role("button", name=press)).to_be_visible()

    held = []

    def hold_first_look(route):
        if route.request.method != "GET" or held:
            route.fallback()
            return
        # Read now, before the press, and answer later. The search finished meanwhile, so it says open: false.
        body = route.fetch().json()
        body["find_email"]["open"] = False
        held.append((route, body))
    pg.route("**/api/bd/contacts/%d/find-email" % LENA, hold_first_look)
    for _ in range(100):
        if held:
            break
        pg.wait_for_timeout(100)
    assert held, "the page never looked at the open search"

    item.get_by_role("button", name=press).click()
    if press == "Not them":
        expect(item).to_have_count(0)
    else:
        expect(item.locator(".cd-find-used")).to_have_text("Used")

    route, body = held[0]
    route.fulfill(status=200, json=body)
    pg.wait_for_timeout(1000)
    if press == "Not them":
        expect(item).to_have_count(0)
        # The box goes with its last result while a search it did not start runs (#1042): the header's
        # line says it is searching. The hidden phone is nowhere in Details either way.
        expect(pg.locator("#cd-details")).not_to_contain_text("913-555-0142")
    else:
        expect(item.locator(".cd-find-used")).to_have_text("Used")
        expect(item.locator("button")).to_have_count(0)


def test_the_buttons_are_hidden_for_a_bd_manager(open_page, expect):
    open_, url = open_page
    finished_search(url, MARISA, details=MARISAS)
    pg = open_(MARISA, DEVON)
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(3)
    expect(pg.locator("#cd-find button")).to_have_count(0)


def test_a_found_email_matching_another_contact_shows_the_duplicate_flag(open_page, expect):
    open_, url = open_page
    finished_search(url, MARISA, details=[("email", "dana.whitlow@prairieridge.example.com", TEAM_PAGE, True,
                                           "On the team page.")])
    pg = open_(MARISA, AVERY)
    expect(pg.locator(".cd-dupe")).to_have_count(0)
    pg.get_by_role("button", name="Use this email").click()
    expect(pg.locator(".cd-dupe .cd-notice-text")).to_have_text("Possible duplicate of Dana Whitlow (Same email).")


def test_new_results_arriving_keep_the_focus_on_the_same_results_button(open_page, expect):
    # A keyboard user rests on the second email's Use this email while Search again still runs. When the
    # next look brings a new result the box is drawn again, and the focus stays on that same button, not
    # the first Use this email in the box.
    open_, url = open_page
    finished_search(url, MARISA, finished="2026-11-03 15:00:00+00", details=MARISAS)
    [row] = run_sql(url, "insert into find_runs (contact_id, started_by, state, started_at)"
                         " values (%s, 1, 'running', bd_now()) returning id", (MARISA,))
    rid = row["id"] if isinstance(row, dict) else row[0]
    pg = open_(MARISA, AVERY)
    did = db_value(url, "select id from found_details where contact_id = %s and value = %s",
                   (MARISA, "mcole@cottonwoodpaving.example.com"))
    use = pg.locator('#cd-find .cd-find-item[data-detail="%d"] [data-act="find-use"]' % did)
    use.focus()
    expect(use).to_be_focused()

    run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason)"
                 " values (%s, %s, 'email', 'marisa@cottonwood.example.com', null, false, 'Another guess.')",
            (MARISA, rid))
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(4, timeout=10000)
    expect(use).to_be_focused()


def test_on_a_phone_use_keeps_details_open_and_lands_on_the_new_email(open_page, expect):
    # On a phone Details is folded until opened. Pressing Use this email inside it must not fold it shut
    # again: the person sees the email it saved, with the focus on it.
    open_, url = open_page
    finished_search(url, MARISA, details=MARISAS)
    pg = open_(MARISA, AVERY, PHONE)
    fold = pg.locator("#cd-details-fold")
    expect(fold).not_to_have_attribute("open", "")
    pg.locator("#cd-details-fold summary").click()
    pg.locator("#cd-find .cd-find-item").nth(0).get_by_role("button", name="Use this email").click()
    mail = pg.locator('#cd-details [data-act="mail-detail"]')
    expect(mail).to_have_text(FOUND)
    expect(fold).to_have_attribute("open", "")
    expect(mail).to_be_visible()
    expect(mail).to_be_focused()
