"""The Done tab on the Contacts page in a real Chromium, against the live app (#1020, GLOSSARY.md "Done tab").

Every test starts from the FIXTURE SEED (backend/bd/ops/fixture_seed.py), put back before each test, on a server
whose business day is pinned to the seed's Wednesday, 2026-11-04 (week of Nov 2). Worked by hand from the seed:

  14 Cedar Creek Concrete      Priya's row 303 on Avery's list, done Tue Nov 3 by nobody recorded; Priya was
                               never reached live, so nobody there has a due date: "Due, waiting for a spot on
                               the 10".
  17 Kaw Valley Cold Storage   Hal's maintenance row 301, open; marked Done here by Avery. Nora has nothing
                               logged (due now), so it comes back the week after this one: "Back the week of
                               Nov 9".

What it proves, for the ticket: the tab, its keyboard arrows and ?tab=done; a line's words, newest Done first;
Undo on this week's line only (an earlier week's line, and someone else's list, have none), and Undo puts the row
back on This Week and the company leaves the tab; no date controls; a search never opens the Done tab; desktop
1280 and phone 375 (BD_SHOTS_DIR: screenshots for the PR).
"""
import os
import pathlib
import re

import pytest

from _bd_browser import DESKTOP, TABLET, Page, api, browser, live_app_db, require_playwright, reseed, run_sql, sideways, toasts

AVERY = "avery.quill@example.com"         # salesperson: Kaw Valley and Cedar Creek are on her list
BLAIR = "blair.fenn@example.com"          # salesperson: neither is on her list
EMERY = "emery.stoll@example.com"         # admin

PHONE_375 = {"width": 375, "height": 812}
CEDAR, KAW, OSAGE = 14, 17, 18
HAL_TASK = 301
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


def contacts_page(page_as, email, query="", viewport=DESKTOP):
    return page_as("/bd/contacts.html" + query, email, viewport, wait="#ct-list .ct-acct, #ct-list .empty")


def done_by_api(pg, task_id):
    return pg.evaluate("async (id) => (await BDApi.post(BDApi.path('tasks', id, 'done'))).ok", task_id)


def lines(pg):
    return pg.locator('#ct-list .ct-acct[data-tab="done"]')


def line(pg, cid):
    return pg.locator('#ct-list .ct-acct[data-tab="done"][data-acct="%d"]' % cid)


def selected_tab(pg):
    return pg.locator('[role="tab"][aria-selected="true"]').get_attribute("data-tab")


def shot(pg, name):
    if SHOTS:
        for x in pg.locator("#bd-toasts .toast-x").all():
            x.click()
        pg.evaluate("() => Promise.all(document.getAnimations().map(a => a.finished.catch(() => null)))")
        pg.wait_for_timeout(300)
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(pathlib.Path(SHOTS) / name), full_page=True)


# ── the tab and its lines ────────────────────────────────────────────────────────────────────────
def test_the_done_tab_lists_each_company_with_its_words_newest_first(page_as, expect):
    _, pg = contacts_page(page_as, AVERY)
    assert done_by_api(pg, HAL_TASK) is True
    _, pg = contacts_page(page_as, AVERY, "?tab=done")
    assert selected_tab(pg) == "done"
    expect(pg.locator("#ct-tab-done")).to_have_text(re.compile(r"^Done\s*2$"))
    expect(lines(pg)).to_have_count(2)
    assert [lines(pg).nth(i).get_attribute("data-acct") for i in range(2)] == [str(KAW), str(CEDAR)]
    kaw, cedar = line(pg, KAW), line(pg, CEDAR)
    expect(kaw.locator(".ct-done-pill")).to_have_text("Done Nov 4, 2026 by Avery Quill")
    expect(kaw.locator(".ct-back")).to_have_text("Back the week of Nov 9")
    expect(cedar.locator(".ct-done-pill")).to_have_text("Done Nov 3, 2026")
    expect(cedar.locator(".ct-back")).to_have_text("Due, waiting for a spot on the 10")
    # Nothing to edit: no date box, no "..." menu, no sort box on this tab.
    expect(pg.locator('#ct-list input[type="date"], #ct-list [data-more]')).to_have_count(0)
    expect(pg.locator(".ct-sort")).to_be_hidden()
    # A line opens to its people, like the other tabs.
    kaw.locator(".ct-acct-toggle").click()
    expect(kaw.locator(".ct-person")).to_have_count(2)
    expect(pg.locator('#ct-list input[type="date"]')).to_have_count(0)
    # A Done line is read, not worked: no "Add someone here" under its people (Avery may add contacts).
    expect(kaw.locator(".ct-people-foot")).to_have_count(1)
    expect(kaw.get_by_role("link", name="Add someone here")).to_have_count(0)
    shot(pg, "done-tab-desktop-1280.png")


def test_undo_on_this_weeks_line_puts_the_row_back_on_this_week(page_as, expect):
    _, pg = contacts_page(page_as, AVERY)
    assert done_by_api(pg, HAL_TASK) is True
    _, pg = contacts_page(page_as, AVERY, "?tab=done")
    btn = line(pg, KAW).get_by_role("button", name="Undo Done for Kaw Valley Cold Storage")
    expect(btn).to_have_count(1)
    btn.click()
    expect(toasts(pg)).to_contain_text("Undone. Kaw Valley Cold Storage is back on This Week.")
    expect(line(pg, KAW)).to_have_count(0)
    expect(pg.locator("#ct-tab-done")).to_have_text(re.compile(r"^Done\s*1$"))
    expect(pg.locator("#ct-tab-done")).to_be_focused()
    week = api(pg, "/api/bd/week")["week"]
    assert next(r for r in week["rows"] if r["company"]["id"] == KAW)["status"] == "open"


@pytest.mark.parametrize("status", ["carried", "snoozed"])
def test_undo_says_next_weeks_list_when_reopen_did_not_open_the_line_here(page_as, expect, status):
    """On the weekend after the Friday batch, reopen carries the row to next week's list (#1012, decided 9). The
    line's own task answers "carried", or "snoozed" when its person no longer qualifies while the rest of the row
    carries. Either way the row is not back on This Week, and the toast says where it went. (The answer is stood
    in for here; test_bd_done_tab.py walks the real weekend through the API.)"""
    _, pg = contacts_page(page_as, AVERY)
    assert done_by_api(pg, HAL_TASK) is True
    _, pg = contacts_page(page_as, AVERY, "?tab=done")
    body = ('{"ok": true, "task": {"id": %d, "status": "%s", "done_at": null, "snoozed_until": null,'
            ' "done_by_name": null}}' % (HAL_TASK, status))
    pg.route("**/api/bd/tasks/%d/reopen" % HAL_TASK,
             lambda r: r.fulfill(status=200, content_type="application/json", body=body))
    line(pg, KAW).get_by_role("button", name="Undo Done for Kaw Valley Cold Storage").click()
    expect(toasts(pg)).to_contain_text("Undone. Kaw Valley Cold Storage is on next week's list.")
    expect(toasts(pg)).not_to_contain_text("back on This Week")


def test_undo_on_a_line_already_undone_elsewhere_says_why_and_the_line_goes(page_as, expect):
    """RJ undoes Kaw in another tab; this tab still lists it. Its Undo is refused (409, "That task is already
    open."), and the tab catches up: the stale line goes instead of staying with a working Undo."""
    p, pg = contacts_page(page_as, AVERY)
    assert done_by_api(pg, HAL_TASK) is True
    p, pg = contacts_page(page_as, AVERY, "?tab=done")
    expect(line(pg, KAW)).to_have_count(1)
    assert pg.evaluate("async (id) => (await BDApi.post(BDApi.path('tasks', id, 'reopen'))).ok", HAL_TASK) is True
    line(pg, KAW).get_by_role("button", name="Undo Done for Kaw Valley Cold Storage").click()
    expect(toasts(pg)).to_contain_text("That task is already open.")
    expect(line(pg, KAW)).to_have_count(0)
    expect(pg.locator("#ct-tab-done")).to_have_text(re.compile(r"^Done\s*1$"))
    assert p.bd_errors() == [(409, "/api/bd/tasks/%d/reopen" % HAL_TASK)]


def test_undo_is_only_on_this_weeks_line_on_your_own_list(page_as, env, expect):
    """Osage Plains Brewing's row was Done on an earlier week's list (Oct 26): no Undo there, for Avery or an
    admin. Blair sees Avery's lines without Undo; an admin gets it on this week's."""
    _, url, _ = env
    _, pg = contacts_page(page_as, AVERY)
    old = run_sql(url, "insert into bd.task_batches (owner_id, week_start, kind) values (1, '2026-10-26', 'friday')"
                       " returning id")[0]["id"]
    run_sql(url, "insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score, status, done_at, done_by)"
                 " values (%s, 32, 'new', 'Test', '{}', 10, 'done', '2026-10-28T15:00:00Z', 1)", (old,))
    for email, cedar_undo in ((AVERY, 1), (EMERY, 1), (BLAIR, 0)):
        _, pg = contacts_page(page_as, email, "?tab=done")
        expect(lines(pg)).to_have_count(2)
        expect(line(pg, OSAGE).locator(".ct-done-pill")).to_have_text("Done Oct 28, 2026 by Avery Quill")
        expect(line(pg, OSAGE).locator('[data-act="done-undo"]')).to_have_count(0)
        expect(line(pg, OSAGE).locator(".ct-done-gap")).to_have_count(1)
        expect(line(pg, CEDAR).locator('[data-act="done-undo"]')).to_have_count(cedar_undo)


# ── keyboard, address, search ────────────────────────────────────────────────────────────────────
def test_the_tab_arrows_reach_the_done_tab_and_the_address_follows(page_as, expect):
    _, pg = contacts_page(page_as, AVERY)
    pg.locator("#ct-tab-bd").focus()
    walk = []
    for key in ("ArrowLeft", "ArrowRight", "End", "Home", "ArrowRight", "ArrowRight", "ArrowRight"):
        pg.keyboard.press(key)
        walk.append(selected_tab(pg))
        assert pg.evaluate("() => document.activeElement.getAttribute('data-tab')") == walk[-1]
    assert walk == ["done", "bd", "done", "bd", "maintenance", "archived", "done"]
    assert "tab=done" in pg.url
    expect(lines(pg)).to_have_count(1)
    expect(pg.locator("#ct-tab-done")).to_have_attribute("tabindex", "0")
    pg.reload()
    pg.locator("#ct-list .ct-acct").first.wait_for(timeout=15000)
    assert selected_tab(pg) == "done", "?tab=done opens the Done tab"


def test_a_search_never_opens_the_done_tab(page_as, expect):
    _, pg = contacts_page(page_as, AVERY, "?tab=done")
    pg.fill("#ct-q", "Priya")                                   # she is on a Done line, and on the BD tab
    expect(pg.locator("#ct-tab-bd")).to_have_attribute("aria-selected", "true")
    expect(pg.locator(".ct-person.is-match")).to_have_attribute("data-contact", "25")
    expect(pg.locator('#ct-list .ct-acct[data-tab="done"]')).to_have_count(0)
    assert "tab=done" not in pg.url


# ── phone width ──────────────────────────────────────────────────────────────────────────────────
def test_on_a_phone_the_four_tabs_fit_and_undo_is_full_size(page_as, expect):
    _, pg = contacts_page(page_as, AVERY)
    assert done_by_api(pg, HAL_TASK) is True
    _, pg = contacts_page(page_as, AVERY, "?tab=done", PHONE_375)
    btn = line(pg, KAW).locator('[data-act="done-undo"]')
    expect(btn).to_be_visible()
    assert btn.bounding_box()["height"] >= 43.5, btn.bounding_box()
    for t in ("bd", "maintenance", "archived", "done"):
        box = pg.locator("#ct-tab-" + t).bounding_box()
        assert box["height"] >= 43.5 and box["x"] >= -0.5 and box["x"] + box["width"] <= PHONE_375["width"] + 0.5, (t, box)
    expect(line(pg, KAW).locator(".ct-back")).to_be_visible()
    assert sideways(pg) <= 1
    shot(pg, "done-tab-phone-375.png")


# -- tablet width -----------------------------------------------------------------------------------
@pytest.mark.parametrize("width", [768, TABLET["width"], 1023])
def test_on_a_tablet_the_four_tabs_fit_in_their_bar(page_as, width):
    """Beside the side nav, an 820 screen leaves the list about 514px. Four tabs with their counts at full size
    need more than that, and Linux CI's wider font pushed the page sideways (#1020). The tabs' natural width fits
    the bar (CI's font is the real check: at 768 it needs 440px of 466), and nothing scrolls sideways."""
    _, pg = contacts_page(page_as, EMERY, "", {"width": width, "height": 1180})
    got = pg.evaluate("""() => { const t = document.getElementById('ct-tabs');
      const sw = t.scrollWidth, room = t.clientWidth;
      t.style.width = 'max-content'; const need = t.clientWidth; t.style.width = '';
      return {sw: sw, room: room, need: need}; }""")
    assert got["sw"] <= got["room"], got
    assert got["need"] <= got["room"], got
    assert sideways(pg) <= 1
    if width == TABLET["width"]:
        shot(pg, "done-tab-tablet-820.png")


# ── #995: a BD account held off after its round's email ─────────────────────────────────────────────
PRAIRIE, PRAIRIE_TASK = 10, 302


@pytest.mark.parametrize("viewport, name", [(DESKTOP, "desktop-1280"), (PHONE_375, "phone-375")])
def test_a_bd_account_held_off_after_its_email_reads_the_hold_offs_end(page_as, env, expect, viewport, name):
    """Avery's own "I sent it" email to Dana on Wed Nov 4 is Prairie Ridge's round's email (release day Nov 3), so the
    account is held off until Feb 3, 2027 (quarterly: 91 days). Marked Done, its line reads that date, the later of it
    and Dana's cadence date (Jan 19, 2027), and never "Due, waiting for a spot on the 10"."""
    _, url, _ = env
    run_sql(url, "insert into bd.settings (key, value) values ('no_answer_tries_from', to_jsonb('2026-11-03'::text))"
                 " on conflict (key) do update set value = excluded.value")
    _, pg = contacts_page(page_as, AVERY)
    assert pg.evaluate("async () => (await BDApi.post(BDApi.path('contacts', 21, 'interactions'),"
                       " {kind: 'email', direction: 'out'})).ok") is True
    assert done_by_api(pg, PRAIRIE_TASK) is True
    _, pg = contacts_page(page_as, AVERY, "?tab=done", viewport)
    expect(line(pg, PRAIRIE).locator(".ct-back")).to_have_text("Due again from Feb 3, 2027")
    expect(line(pg, PRAIRIE)).not_to_contain_text("waiting for a spot")
    shot(pg, "done-tab-held-off-%s.png" % name)
