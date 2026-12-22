"""The return week where RJ looks for a company, in a real Chromium against the live app (#1108, spec #1106;
GLOSSARY.md "Return week", "Contacts page", "Done tab").

Every test starts from the FIXTURE SEED (backend/bd/ops/fixture_seed.py), put back before each test, on a server
whose business day is pinned to the seed's Wednesday, 2026-11-04 (week of Nov 2). Worked by hand from the seed:

  23 Marisa Cole, Cottonwood & Sons Paving (12), Avery's: no row this week. 2 weeks from this week is the week
     of Nov 16; 1 month is Fri Dec 4, the week of Nov 30; a picked Wed Jan 13, 2027 is the week of Jan 11.
  27 Lena Ortiz, Bluestem Logistics (16), Avery's; Sam (28) there is Blair's. Bluestem's row on Contacts names
     Avery as its owner.
  14 Cedar Creek Concrete: Priya's row 303 on Avery's list is done, so it is on the Done tab.

  Avery Quill (salesperson), Blair Fenn (salesperson), Casey Moret (assistant), Devon Hale (manager), Emery
  Stoll (admin). A return week a test needs ready is put in bd.return_weeks by SQL (the test's own arrangement).

What it proves, for the ticket: the contact page's Custom cadence button with no row, its "Back on This Week the
week of <date>" line with Change and Clear for the owner and a BD admin and the line alone for the manager and
the assistant; the Contacts list's flag (naming another salesperson's list) and its row menu's Change and Clear;
the Done tab's comes-back line; desktop 1280 and phone 375 (BD_SHOTS_DIR: screenshots for the PR).
"""
import os
import pathlib

import pytest

from _bd_browser import (DESKTOP, Page, api, browser, live_app_db, menu_acts, require_playwright, reseed, run_sql,
                         sideways, toasts)

AVERY = "avery.quill@example.com"         # salesperson
BLAIR = "blair.fenn@example.com"          # salesperson, another list
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin

PHONE_375 = {"width": 375, "height": 812}
PRAIRIE, COTTONWOOD, CEDAR, BLUESTEM = 10, 12, 14, 16
DANA, MARISA, LENA = 21, 23, 27
SHOTS = os.environ.get("BD_SHOTS_DIR")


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


def contact_page(page_as, cid, email, viewport=DESKTOP):
    return page_as("/bd/contact.html?id=%d" % cid, email, viewport, wait="#cd-title")


def contacts_page(page_as, email, query="", viewport=DESKTOP):
    return page_as("/bd/contacts.html" + query, email, viewport, wait="#ct-list .ct-acct")


def return_week(env, company_id, owner_id, week, contact_id):
    run_sql(env[1], "insert into return_weeks (company_id, owner_id, week_start, contact_id, set_by)"
                    " values (%s, %s, %s, %s, %s)", (company_id, owner_id, week, contact_id, owner_id))


def acct(pg, cid, tab="bd"):
    return pg.locator('#ct-list .ct-acct[data-tab="%s"][data-acct="%d"]' % (tab, cid))


def picker(pg):
    return pg.locator(".cc-dialog.is-open")


def shot(pg, name, full=True):
    if SHOTS:
        for x in pg.locator("#bd-toasts .toast-x").all():
            x.click()
        pg.evaluate("() => Promise.all(document.getAnimations().map(a => a.finished.catch(() => null)))")
        pg.wait_for_timeout(300)
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(pathlib.Path(SHOTS) / name), full_page=full)


# ── the contact page ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["1280", "375"])
def test_custom_cadence_on_a_contact_with_no_row_sets_the_return_week(page_as, expect, viewport):
    """Marisa has no row this week. The header's Custom cadence opens the same picker; 2 weeks says "Back on
    This Week the week of Nov 16." with Change and Clear, and the button goes while it is set."""
    _, pg = contact_page(page_as, MARISA, AVERY, viewport)
    btn = pg.locator('.cd-head [data-act="snooze"]')
    expect(btn).to_be_visible()
    expect(btn).to_have_attribute("aria-label", "Custom cadence for Cottonwood & Sons Paving")
    b = btn.bounding_box()
    assert b["height"] >= 44 - 0.5 and b["x"] + b["width"] <= viewport["width"] + 0.5, b
    expect(pg.locator("#cd-rw")).to_have_count(0)
    shot(pg, "contact-button-%d.png" % viewport["width"])
    btn.click()
    dlg = picker(pg)
    expect(dlg.locator(".dialog-title")).to_have_text("Custom cadence for Cottonwood & Sons Paving")
    expect(dlg.locator(".dialog-text")).to_have_text(
        "When should Cottonwood & Sons Paving come back on This Week? It does not count as done.")
    shot(pg, "contact-picker-%d.png" % viewport["width"], full=False)
    dlg.locator('[data-cc="2_weeks"]').click()
    said = "Cottonwood & Sons Paving comes back on This Week the week of Nov 16."
    expect(toasts(pg)).to_contain_text(said)
    line = pg.locator("#cd-rw")
    expect(line.locator(".cd-off-text")).to_have_text("Back on This Week the week of Nov 16.")
    expect(line.get_by_role("button", name="Change when Cottonwood & Sons Paving comes back")).to_be_focused()
    expect(line.get_by_role("button", name="Clear when Cottonwood & Sons Paving comes back")).to_have_count(1)
    for b in line.locator("button").all():
        assert b.bounding_box()["height"] >= 44 - 0.5
    expect(pg.locator('.cd-head [data-act="snooze"]')).to_have_count(0)
    got = api(pg, "/api/bd/contacts/%d" % MARISA)
    assert (got["return_week"]["week_start"], got["open_task"]) == ("2026-11-16", None)
    assert sideways(pg) <= 1
    shot(pg, "contact-line-%d.png" % viewport["width"])


def test_change_and_clear_on_the_contact_page(env, page_as, expect):
    return_week(env, COTTONWOOD, 1, "2026-11-16", MARISA)
    _, pg = contact_page(page_as, MARISA, AVERY)
    line = pg.locator("#cd-rw")
    expect(line.locator(".cd-off-text")).to_have_text("Back on This Week the week of Nov 16.")
    line.get_by_role("button", name="Change when Cottonwood & Sons Paving comes back").click()
    dlg = picker(pg)
    dlg.locator('input[type="date"]').fill("2027-01-13")
    dlg.get_by_role("button", name="Use this date for Cottonwood & Sons Paving").click()
    expect(toasts(pg)).to_contain_text("Cottonwood & Sons Paving comes back on This Week the week of Jan 11, 2027.")
    expect(line.locator(".cd-off-text")).to_have_text("Back on This Week the week of Jan 11, 2027.")
    assert api(pg, "/api/bd/contacts/%d" % MARISA)["return_week"]["week_start"] == "2027-01-11"
    line.get_by_role("button", name="Clear when Cottonwood & Sons Paving comes back").click()
    expect(toasts(pg)).to_contain_text("Cottonwood & Sons Paving has no return week now. It comes up on This Week as usual.")
    expect(pg.locator("#cd-rw")).to_have_count(0)
    expect(pg.locator('.cd-head [data-act="snooze"]')).to_be_focused()
    assert api(pg, "/api/bd/contacts/%d" % MARISA)["return_week"] is None
    # The history says who set, changed and cleared it.
    events = [i["event"]["action"] for i in api(pg, "/api/bd/contacts/%d/interactions" % MARISA)["items"]
              if i["type"] == "event" and i["event"]["action"].startswith("return_week_")]
    assert events == ["return_week_cleared", "return_week_changed"]
    expect(pg.locator("#cd-history")).to_contain_text("Custom cadence cleared")


@pytest.mark.parametrize("who, buttons", [(AVERY, True), (EMERY, True), (DEVON, False), (CASEY, False),
                                          (BLAIR, False)],
                         ids=["owner", "admin", "manager", "assistant", "another-salesperson"])
def test_the_line_has_change_and_clear_only_for_the_owner_or_a_bd_admin(env, page_as, expect, who, buttons):
    return_week(env, BLUESTEM, 1, "2027-01-11", LENA)
    _, pg = contact_page(page_as, LENA, who)
    line = pg.locator("#cd-rw")
    expect(line.locator(".cd-off-text")).to_have_text("Back on This Week the week of Jan 11, 2027.")
    expect(line.locator('[data-act="rw-change"]')).to_have_count(1 if buttons else 0)
    expect(line.locator('[data-act="rw-clear"]')).to_have_count(1 if buttons else 0)
    expect(pg.locator('[data-act="snooze"]')).to_have_count(0)


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["1280", "375"])
def test_a_taken_off_row_says_the_return_week_once_with_undo_change_and_clear(page_as, expect, viewport):
    """Dana's open row: Custom cadence takes it off, and the one Taken off line says the return week, with
    Undo (that week), Change and Clear."""
    _, pg = contact_page(page_as, DANA, AVERY, viewport)
    pg.locator('.cd-head [data-act="snooze"]').click()
    picker(pg).locator('[data-cc="1_month"]').click()
    off = pg.locator(".cd-off").first
    expect(off.locator(".cd-off-text")).to_have_text("Taken off this week. Back on This Week the week of Nov 30.")
    expect(pg.locator("#cd-rw")).to_have_count(0)
    assert [b.get_attribute("data-act") for b in off.locator("button").all()] == ["snooze-undo", "rw-change", "rw-clear"]
    for b in off.locator("button").all():
        assert b.bounding_box()["height"] >= 44 - 0.5
    assert sideways(pg) <= 1
    shot(pg, "contact-taken-off-%d.png" % viewport["width"])
    off.locator('[data-act="rw-clear"]').click()
    expect(pg.locator(".cd-off").first.locator(".cd-off-text")).to_have_text("Taken off this week.")
    task = api(pg, "/api/bd/contacts/21")["open_task"]
    assert (task["status"], task["snoozed_until"]) == ("snoozed", None), "Clear reopens nothing"
    pg.locator('[data-act="snooze-undo"]').click()
    expect(pg.locator(".cd-head")).to_contain_text("On this week's list")


def test_change_on_the_contact_page_with_an_open_row_says_it_comes_off(env, page_as, expect):
    """Prairie Ridge's return week is Jan 11, 2027, yet Dana's row is open this week (a next step set after the
    date brought it back). Change says the row comes off now, and the toast says it came off."""
    return_week(env, PRAIRIE, 1, "2027-01-11", DANA)
    _, pg = contact_page(page_as, DANA, AVERY)
    pg.locator("#cd-rw").get_by_role("button", name="Change when Prairie Ridge Builders LLC comes back").click()
    dlg = picker(pg)
    expect(dlg.locator(".dialog-text")).to_have_text("When should Prairie Ridge Builders LLC come back on This Week?"
                                                     " It comes off this week's list now. It does not count as done.")
    dlg.locator('[data-cc="1_month"]').click()
    expect(toasts(pg)).to_contain_text("Prairie Ridge Builders LLC is off this week's list. It comes back on This Week"
                                       " the week of Nov 30.")
    expect(pg.locator(".cd-off").first.locator(".cd-off-text")).to_have_text(
        "Taken off this week. Back on This Week the week of Nov 30.")


# ── the Contacts list ────────────────────────────────────────────────────────────────────────────
def test_a_change_from_the_contacts_list_that_takes_a_row_off_says_so(env, page_as, expect):
    """Same company: the Contacts list's Change takes Dana's open row off, and the toast says so."""
    return_week(env, PRAIRIE, 1, "2027-01-11", DANA)
    _, pg = contacts_page(page_as, AVERY)
    acct(pg, PRAIRIE).locator("[data-more]").click()
    pg.locator('.menu [data-act="rw-change:1"]').click()
    picker(pg).locator('[data-cc="1_month"]').click()
    expect(toasts(pg)).to_contain_text("Prairie Ridge Builders LLC is off this week's list. It comes back on This Week"
                                       " the week of Nov 30.")
    assert run_sql(env[1], "select status, custom_cadence from tasks where id = 302") == [
        {"status": "snoozed", "custom_cadence": True}]

@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["1280", "375"])
def test_the_contacts_list_flags_the_return_weeks_and_its_menu_changes_and_clears_ones_own(env, page_as, expect,
                                                                                         viewport):
    return_week(env, BLUESTEM, 1, "2027-01-11", LENA)
    return_week(env, BLUESTEM, 2, "2026-11-16", 28)
    _, pg = contacts_page(page_as, AVERY, viewport=viewport)
    flags = acct(pg, BLUESTEM).locator(".ct-flags .ct-rw")
    expect(flags).to_have_count(2)
    expect(flags.nth(0)).to_have_text("Back on This Week the week of Nov 16 (Blair Fenn)")
    expect(flags.nth(1)).to_have_text("Back on This Week the week of Jan 11, 2027")
    assert sideways(pg) <= 1
    shot(pg, "contacts-flag-%d.png" % viewport["width"])
    acct(pg, BLUESTEM).locator("[data-more]").click()
    acts = menu_acts(pg)
    assert acts[:2] == ["rw-change:1", "rw-clear:1"] and "rw-change:2" not in acts, acts
    shot(pg, "contacts-menu-%d.png" % viewport["width"], full=False)
    pg.locator('.menu [data-act="rw-change:1"]').click()
    picker(pg).locator('[data-cc="1_month"]').click()
    expect(toasts(pg)).to_contain_text("Bluestem Logistics comes back on This Week the week of Nov 30.")
    expect(flags.nth(1)).to_have_text("Back on This Week the week of Nov 30")
    expect(acct(pg, BLUESTEM).locator(".ct-acct-toggle")).to_be_focused()
    acct(pg, BLUESTEM).locator("[data-more]").click()
    pg.locator('.menu [data-act="rw-clear:1"]').click()
    expect(toasts(pg)).to_contain_text("Bluestem Logistics has no return week now. It comes up on This Week as usual.")
    expect(flags).to_have_count(1)
    expect(flags.nth(0)).to_have_text("Back on This Week the week of Nov 16 (Blair Fenn)")
    assert run_sql(env[1], "select owner_id from return_weeks order by owner_id") == [{"owner_id": 2}]


@pytest.mark.parametrize("who, acts", [(EMERY, ["rw-change:2", "rw-clear:2", "rw-change:1", "rw-clear:1"]),
                                       (DEVON, []), (BLAIR, ["rw-change:2", "rw-clear:2"])],
                         ids=["admin", "manager", "another-salesperson"])
def test_only_that_salesperson_or_a_bd_admin_gets_change_and_clear(env, page_as, who, acts):
    return_week(env, BLUESTEM, 1, "2027-01-11", LENA)
    return_week(env, BLUESTEM, 2, "2026-11-16", 28)
    _, pg = contacts_page(page_as, who)
    acct(pg, BLUESTEM).locator("[data-more]").click()
    assert [a for a in menu_acts(pg) if a.startswith("rw-")] == acts


# ── the Done tab ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["1280", "375"])
def test_the_done_tab_line_says_the_return_week(env, page_as, expect, viewport):
    return_week(env, CEDAR, 1, "2027-01-11", 25)
    _, pg = contacts_page(page_as, AVERY, "?tab=done", viewport=viewport)
    line = acct(pg, CEDAR, "done")
    expect(line.locator(".ct-back")).to_have_text("Back on This Week the week of Jan 11, 2027")
    assert sideways(pg) <= 1
    shot(pg, "done-tab-%d.png" % viewport["width"])
