"""Likely duplicate BD accounts on BD's Admin page (/bd/admin.html#ad-s-dupes, "Duplicate companies") in a real
Chromium, against the live app (#811, moved to Admin by Hanz on 2026-12-02).

Until 2026-12-02 the pairs sat on Contacts under the Possible duplicates filter. That filter, To tidy's
Duplicates card and every duplicate badge left Contacts, and Hanz's call was "Move it to BD Admin": the
"Same company?" pairs, Merge, Not the same, Undo merge and Recently merged are now one section of Admin,
for whoever has can.merge_companies. Contacts shows none of it and never asks for the pairs; it shows a
merge on its next load, because the server hides a merged-away account from the account list.

Every test starts from the FIXTURE SEED (backend/bd/ops/fixture_seed.py), put back before each test, on
a server whose business day is pinned to the seed's Wednesday, 2026-11-04. The expected values are
worked by hand from the seed, never read back from the page's own rules:

  The two likely pairs (cleaned names equal), Cottonwood first (cleaned-name order), lower id first:
    12 Cottonwood & Sons Paving      Marisa 23 (Avery's), a meeting Mon, Jun 15
    13 Cottonwood Sons Paving Co.    Theo 24 (Blair's)
        both have email at cottonwoodpaving.example.com (the hint)
    10 Prairie Ridge Builders LLC    Dana 21 (Avery's): an answered call Tue, Oct 20 (calls 101, 102),
                                     her open follow-up 302 on Avery's list
    11 Prairie Ridge Builders, Inc.  D. Whitlow 33 (flagged a possible duplicate of Dana, #810) and
                                     Rory 22, both Blair's
        both have email at prairieridge.example.com (the hint)
  The near miss: 14 Cedar Creek Concrete and 15 Cedar Crest Concrete share a phone (785-555-0105) and an
  email domain, but their names differ, so they are never a pair (a hint is never a pair alone).
  Merge offers to keep the account with more people, the first on a tie: Cottonwood & Sons Paving, and
  Prairie Ridge Builders, Inc. The section's count is the pairs: 2.

What it proves: the assistant, the BD admin and the super admin (can.merge_companies: Q21, Q36) see the
seed's two likely pairs on Admin and not the near miss; Merge with the name the merger picked; the
survivor holds everyone, each with their own owner, and a moved person's calls and follow-up go with
them; Contacts, on its next load, lists the survivor with everyone and not the merged-away account,
which also leaves search and Add contact's type-ahead; Undo (from the toast, and from Recently merged
after a reload) puts every answer back exactly, and a refused Undo leaves focus on the merge's Undo in
Recently merged; Not the same asks first, then hides the pair after a reload; a salesperson and a
manager never see Admin and never ask the route; Contacts shows no pair, Merge or Recently merged for
anyone and never asks the route; phone width.

Runs in the browser job of ci.yml (tests/_bd_browser.py: the live app on a seeded BD test database,
sign-in faked only inside the test process).
"""
import re

import pytest

from _bd_browser import (DESKTOP, PHONE, Page, api, browser, focus_is_on_the_page, live_app_db, require_playwright,
                         reseed, run_sql, sideways, toasts)

AVERY = "avery.quill@example.com"         # salesperson
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
FRANKIE = "frankie.oduya@example.com"     # super admin

BD_NAMES = ["Bluestem Logistics", "Cedar Creek Concrete", "Cedar Crest Concrete", "Cottonwood & Sons Paving",
            "Cottonwood Sons Paving Co.", "Osage Plains Brewing", "Prairie Ridge Builders LLC",
            "Prairie Ridge Builders, Inc."]
PAIR_NOTES = [
    "Same company? “Cottonwood & Sons Paving” (1 person) and “Cottonwood Sons Paving Co.” (1 person). "
    "Both use the email domain cottonwoodpaving.example.com.",
    "Same company? “Prairie Ridge Builders LLC” (1 person) and “Prairie Ridge Builders, Inc.” (2 people). "
    "Both use the email domain prairieridge.example.com.",
]
DUPES_ROUTE = "/api/bd/contacts/accounts/duplicates"
SECTION = "/bd/admin.html#ad-s-dupes"


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, viewport=DESKTOP, wait="#ad-dupes .ad-pair"):
        p = Page(b, base, viewport, email=email)
        p.requests = []
        p.page.on("request", lambda r: r.url.startswith(base) and p.requests.append(r.method + " " + r.url[len(base):]))
        opened.append(p)
        pg = p.open_signed_in(path)
        if wait:
            pg.locator(wait).first.wait_for(timeout=15000)
        return p, pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == [], p.bd_errors()
        p.close()


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def pairs(pg):
    return pg.locator("#ad-dupes .ad-pair")


def notes(pg):
    return [" ".join(t.split()) for t in pg.locator("#ad-dupes .ad-pair-text").all_inner_texts()]


def dialog(pg):
    return pg.locator(".ad-merge-dlg")


def live_toast(pg):
    """The newest toast still on show (a toast that is leaving keeps its node for a moment)."""
    return pg.locator("#bd-toasts .toast:not(.toast-out)").last


def nav_names(pg):
    return [t.strip() for t in pg.locator("#ad-nav a").all_inner_texts()]


def snapshot(pg):
    """Every answer a merge touches and Undo must put back: both tabs, the pairs and recent merges, the
    company list the type-ahead reads, and the moved people's own records."""
    return {
        "accounts": api(pg, "/api/bd/contacts/accounts"),
        "maintenance": api(pg, "/api/bd/contacts/accounts?category=maintenance"),
        "duplicates": api(pg, DUPES_ROUTE),
        "companies": api(pg, "/api/bd/companies"),
        "people": [api(pg, "/api/bd/contacts/%d" % cid) for cid in (21, 22, 23, 24, 33)],
    }


def open_section(page_as, email, viewport=DESKTOP):
    return page_as(SECTION, email, viewport)


def merge(pg, expect, pair, keep_id=None):
    """Press the pair's Merge, pick the name of `keep_id` (the offer when None), and confirm."""
    pg.locator("#ad-merge-" + pair).click()
    expect(dialog(pg)).to_be_visible()
    if keep_id is not None:
        dialog(pg).locator('input[value="%d"]' % keep_id).check()
    dialog(pg).locator('[data-act="yes"]').click()


# ── Contacts, opened in the same browser tab after a merge on Admin ───────────────────────────────
def open_contacts(pg, query=""):
    pg.goto(pg.url.split("/bd/")[0] + "/bd/contacts.html" + query)
    pg.locator("#ct-list .ct-acct").first.wait_for(timeout=15000)


def acct(pg, cid):
    return pg.locator('#ct-list .ct-acct[data-acct="%d"]' % cid)


def names(pg):
    return [t.strip() for t in pg.locator("#ct-list .ct-acct-name").all_inner_texts()]


def cells(row):
    return [" ".join(row.locator(sel).inner_text().split()) for sel in (".ct-c-people", ".ct-owner", ".ct-c-last")]


def opened_people(row):
    return [t.strip() for t in row.locator(".ct-p-name").all_inner_texts()]


def type_ahead(pg, words):
    pg.locator("#add-company").fill(words)
    opts = pg.locator("#add-company-list .add-option")
    opts.last.wait_for()
    return opts


# ── who sees it ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email", [CASEY, EMERY, FRANKIE], ids=["assistant", "admin", "super-admin"])
def test_the_two_likely_pairs_show_on_admin_and_the_near_miss_does_not(page_as, expect, email):
    _, pg = open_section(page_as, email)
    expect(pg.locator("#ad-s-dupes")).to_be_visible()
    expect(pg.locator("#ad-h-dupes")).to_have_text("Duplicate companies")
    expect(pg.locator("#ad-dupes-count .count")).to_have_text("2")
    expect(pg.locator('#ad-nav a[data-sec="ad-s-dupes"]')).to_have_text("Duplicate companies")
    expect(pairs(pg)).to_have_count(2)
    assert notes(pg) == PAIR_NOTES
    expect(pg.locator("#ad-merge-12-13")).to_have_text("Merge into Cottonwood & Sons Paving")
    expect(pg.locator("#ad-merge-10-11")).to_have_text("Merge into Prairie Ridge Builders, Inc.")
    expect(pg.locator("#ad-keep-12-13")).to_contain_text("Not the same")
    expect(pg.locator("#ad-dupes")).not_to_contain_text("Cedar")
    # each name opens its account on Contacts, so the people can be looked at before a merge
    links = pg.locator("#ad-dupes .ad-pair-text a")
    expect(links).to_have_count(4)
    assert [links.nth(i).get_attribute("href") for i in range(4)] == [
        "/bd/contacts.html?company=12", "/bd/contacts.html?company=13",
        "/bd/contacts.html?company=10", "/bd/contacts.html?company=11"]


def test_the_assistant_sees_the_section_with_her_others(page_as, expect):
    _, pg = open_section(page_as, CASEY)
    assert nav_names(pg) == ["Phone", "Spreadsheet imports", "Duplicate companies"]


def test_an_admin_sees_the_section_last_in_the_nav(page_as, expect):
    _, pg = open_section(page_as, EMERY)
    assert nav_names(pg) == ["People", "Weekly call list", "Goals", "Dropdown choices", "Phone", "Call recorders",
                             "Spreadsheet imports", "Duplicate companies"]


@pytest.mark.parametrize("email", [AVERY, DEVON], ids=["salesperson", "manager"])
def test_a_salesperson_and_a_manager_see_no_pairs_and_never_ask_the_route(page_as, expect, email):
    """Admin is not part of their role (its page gate is admin_area), even from a link to the section."""
    p, pg = page_as(SECTION, email, wait="#ad-note .ad-note")
    expect(pg.locator("#ad-note")).to_contain_text("Admin isn't part of your BD role.")
    expect(pg.locator("#ad-s-dupes")).to_be_hidden()
    expect(pg.locator('[data-act="merge"], [data-act="keep"], [data-act="unmerge"]')).to_have_count(0)
    assert not [r for r in p.requests if DUPES_ROUTE in r or "/merge" in r], p.requests


@pytest.mark.parametrize("email", [AVERY, CASEY, EMERY], ids=["salesperson", "assistant", "admin"])
def test_contacts_shows_none_of_it_and_never_asks_the_route(page_as, expect, email):
    """Contacts stays clean (Hanz, 2026-12-02): no pairs, Merge, Keep separate or Recently merged, even
    from the old ?filter=dupes link, which shows every BD account."""
    p, pg = page_as("/bd/contacts.html?filter=dupes", email, wait="#ct-list .ct-acct")
    expect(pg.locator("#ct-list .ct-acct")).to_have_count(8)
    assert names(pg) == BD_NAMES
    expect(pg.locator("main")).not_to_contain_text("Same company?")
    expect(pg.locator("main")).not_to_contain_text("Recently merged")
    expect(pg.locator('#ct-chips [data-chip="dupes"]')).to_have_count(0)
    expect(pg.locator('[data-act="merge"], [data-act="keep"], [data-act="unmerge"]')).to_have_count(0)
    assert not [r for r in p.requests if DUPES_ROUTE in r], p.requests


# ── Merge ─────────────────────────────────────────────────────────────────────────────────────────
def test_merge_into_the_offered_name_moves_the_people_and_contacts_shows_it_next_load(page_as, expect):
    """Prairie Ridge: the offer keeps Prairie Ridge Builders, Inc. (2 people), so Dana moves there. She
    stays Avery's, with her calls 101 and 102 and her open follow-up 302. On Contacts' next load the
    account has 3 people, 2 of them Blair's: "Blair Fenn +1", last live talk Dana's call, Tue, Oct 20,
    and Prairie Ridge Builders LLC is gone from the list."""
    _, pg = open_section(page_as, EMERY)
    pg.locator("#ad-merge-10-11").click()
    expect(dialog(pg)).to_be_visible()
    expect(dialog(pg).locator('input[value="11"]')).to_be_checked()
    expect(dialog(pg).locator('input[value="11"]')).to_be_focused()
    expect(pg.locator("#ad-merge-line")).to_have_text("Move 1 person from Prairie Ridge Builders LLC into Prairie Ridge Builders, Inc.?")
    dialog(pg).locator('[data-act="yes"]').click()
    expect(live_toast(pg)).to_contain_text("Merged. Prairie Ridge Builders, Inc. now has 3 people.")
    expect(live_toast(pg).locator(".toast-act")).to_have_text("Undo")
    expect(pg.locator("#bd-live")).to_have_text("Merged. Prairie Ridge Builders, Inc. now has 3 people. Undo is available.")
    expect(pairs(pg)).to_have_count(1)
    expect(pg.locator("#ad-dupes-count .count")).to_have_text("1")
    expect(pg.locator("#ad-merged-h")).to_have_text("Recently merged")
    expect(pg.locator("#ad-dupes .ad-merged-what")).to_have_text(["Prairie Ridge Builders LLC into Prairie Ridge Builders, Inc."])
    expect(pg.locator("#ad-dupes .ad-merged-sub")).to_have_text([re.compile(r"^1 person moved · .+ by Emery Stoll$")])
    expect(pg.locator("#ad-dupes .ad-unmerge")).to_be_focused()
    dana = api(pg, "/api/bd/contacts/21")
    assert (dana["contact"]["company"]["id"], dana["contact"]["owner"]["id"], dana["open_task"]["id"]) == (11, 1, 302)
    history = api(pg, "/api/bd/contacts/21/interactions")["items"]
    assert sorted(i["interaction"]["id"] for i in history if i["type"] == "interaction") == [101, 102]
    open_contacts(pg, "?company=11")
    expect(acct(pg, 10)).to_have_count(0)
    expect(pg.locator("#ct-list .ct-acct")).to_have_count(7)
    assert names(pg) == [n for n in BD_NAMES if n != "Prairie Ridge Builders LLC"]
    expect(acct(pg, 11)).to_have_class(re.compile(r"\bis-open\b"))
    assert opened_people(acct(pg, 11)) == ["D. Whitlow", "Dana Whitlow", "Rory Sandell"]
    assert cells(acct(pg, 11)) == ["3 people", "Blair Fenn +1", "Oct 20, 2026"]


def test_merge_keeps_the_name_the_merger_picked(page_as, expect):
    """Cottonwood: the offer is Cottonwood & Sons Paving (a tie, the first); the merger picks the other
    name, so Cottonwood Sons Paving Co. stays and Marisa moves to it. Avery and Blair have one person
    each; Marisa's meeting Mon, Jun 15 is the live talk, so "Avery Quill +1"."""
    _, pg = open_section(page_as, CASEY)
    pg.locator("#ad-merge-12-13").click()
    expect(dialog(pg).locator('input[value="12"]')).to_be_checked()
    expect(pg.locator("#ad-merge-line")).to_have_text("Move 1 person from Cottonwood Sons Paving Co. into Cottonwood & Sons Paving?")
    dialog(pg).locator('input[value="13"]').check()
    expect(pg.locator("#ad-merge-line")).to_have_text("Move 1 person from Cottonwood & Sons Paving into Cottonwood Sons Paving Co.?")
    dialog(pg).locator('[data-act="yes"]').click()
    expect(live_toast(pg)).to_contain_text("Merged. Cottonwood Sons Paving Co. now has 2 people.")
    assert [a["name"] for a in api(pg, "/api/bd/contacts/accounts")["items"] if a["id"] in (12, 13)] == [
        "Cottonwood Sons Paving Co."]
    marisa = api(pg, "/api/bd/contacts/23")["contact"]
    assert (marisa["company"]["id"], marisa["owner"]["id"]) == (13, 1)
    open_contacts(pg, "?company=13")
    expect(acct(pg, 12)).to_have_count(0)
    assert opened_people(acct(pg, 13)) == ["Marisa Cole", "Theo Banks"]
    assert cells(acct(pg, 13)) == ["2 people", "Avery Quill +1", "Jun 15, 2026"]


def test_the_merged_away_account_leaves_search_and_the_type_ahead(page_as, expect):
    p, pg = page_as("/bd/add.html", EMERY, wait="#add-form")
    expect(type_ahead(pg, "cottonwood")).to_have_count(3)          # both accounts and "Add ... as a new company"
    p.close()
    _, pg = open_section(page_as, EMERY)
    merge(pg, expect, "12-13")
    expect(live_toast(pg)).to_contain_text("Merged. Cottonwood & Sons Paving now has 2 people.")
    # Contacts' search: the name finds the survivor alone, with both people (their emails hold
    # "cottonwood" too), and Theo is found at it
    open_contacts(pg)
    pg.fill("#ct-q", "cottonwood")
    expect(pg.locator("#ct-count")).to_contain_text("1 account and 2 people match.")
    assert names(pg) == ["Cottonwood & Sons Paving"]
    pg.fill("#ct-q", "theo")
    expect(pg.locator("#ct-count")).to_contain_text("Theo Banks at Cottonwood & Sons Paving.")
    expect(pg.locator(".ct-person.is-match")).to_have_count(1)
    expect(pg.locator(".ct-person.is-match")).to_have_attribute("data-contact", "24")
    # Add contact's type-ahead offers the survivor alone
    pg.goto(pg.url.split("/bd/")[0] + "/bd/add.html")
    pg.locator("#add-form").wait_for()
    opts = type_ahead(pg, "cottonwood")
    expect(opts).to_have_count(2)
    expect(opts.nth(0)).to_contain_text("Cottonwood & Sons Paving")
    expect(opts.nth(0)).to_contain_text("Olathe · 2 people")
    expect(opts.nth(1)).to_have_text("Add “cottonwood” as a new company")


# ── Undo ──────────────────────────────────────────────────────────────────────────────────────────
def test_undo_from_the_toast_puts_everything_back_exactly(page_as, expect):
    _, pg = open_section(page_as, CASEY)
    before = snapshot(pg)
    merge(pg, expect, "10-11", keep_id=10)
    expect(live_toast(pg)).to_contain_text("Merged. Prairie Ridge Builders LLC now has 3 people.")
    live_toast(pg).locator(".toast-act").click()
    expect(live_toast(pg)).to_contain_text(
        "Put back: Prairie Ridge Builders, Inc. and Prairie Ridge Builders LLC are two companies again.")
    expect(pairs(pg)).to_have_count(2)
    expect(pg.locator("#ad-dupes .ad-merged-row")).to_have_count(0)
    expect(pg.locator("#ad-merge-10-11")).to_be_focused()
    expect(pg.locator("#ad-dupes-count .count")).to_have_text("2")
    assert notes(pg) == PAIR_NOTES
    assert snapshot(pg) == before


def test_undo_from_recently_merged_after_a_reload(page_as, expect):
    """No time limit: the toast is long gone after a reload, and Recently merged still offers Undo. Its
    button is busy while the request runs."""
    _, pg = open_section(page_as, EMERY)
    before = snapshot(pg)
    merge(pg, expect, "12-13")
    expect(live_toast(pg)).to_contain_text("Merged. Cottonwood & Sons Paving now has 2 people.")
    pg.reload()
    pg.locator("#ad-dupes .ad-merged-row").wait_for(timeout=15000)
    expect(pg.locator("#bd-toasts .toast:not(.toast-out)")).to_have_count(0)
    expect(pairs(pg)).to_have_count(1)
    expect(pg.locator("#ad-dupes .ad-merged-what")).to_have_text(["Cottonwood Sons Paving Co. into Cottonwood & Sons Paving"])
    pg.evaluate("""() => { const b = document.querySelector('#ad-dupes .ad-unmerge'); window.__busy = [];
        new MutationObserver(() => window.__busy.push(b.disabled && b.getAttribute('aria-busy')))
          .observe(b, { attributes: true }); }""")
    pg.locator("#ad-dupes .ad-unmerge").click()
    expect(live_toast(pg)).to_contain_text(
        "Put back: Cottonwood Sons Paving Co. and Cottonwood & Sons Paving are two companies again.")
    expect(pairs(pg)).to_have_count(2)
    expect(pg.locator("#ad-merged-h")).to_have_count(0)
    assert snapshot(pg) == before
    assert "true" in pg.evaluate("() => window.__busy"), "Undo in Recently merged was never busy"
    open_contacts(pg)
    assert names(pg) == BD_NAMES, "Contacts lists both accounts again on its next load"


def test_a_refused_undo_from_the_toast_leaves_focus_on_the_merges_undo(page_as, expect):
    """Cottonwood merged with the offer kept (Theo moves to 12); Theo is then moved to Bluestem (16), so
    Undo can no longer put him back. The toast's Undo is refused (409) and nothing changes; focus
    lands on that merge's Undo in Recently merged, which is free to press again, never on the page."""
    p, pg = open_section(page_as, CASEY)
    merge(pg, expect, "12-13")
    expect(live_toast(pg)).to_contain_text("Merged. Cottonwood & Sons Paving now has 2 people.")
    moved = pg.evaluate("() => BDApi.patch('/api/bd/contacts/24', { company: { id: 16 } })"
                        ".then(r => r.contact.company.id)")
    assert moved == 16
    unmerge = pg.locator("#ad-dupes .ad-unmerge")
    expect(unmerge).to_have_count(1)
    merge_id = unmerge.get_attribute("data-id")
    live_toast(pg).locator(".toast-act").click()
    expect(live_toast(pg)).to_contain_text("Something changed since this merge, so it can't be undone.")
    expect(pg.locator("#ad-unmerge-" + merge_id)).to_be_focused()
    expect(pg.locator("#ad-unmerge-" + merge_id)).to_be_enabled()
    assert not pg.locator("#ad-unmerge-" + merge_id).get_attribute("aria-busy")
    assert focus_is_on_the_page(pg)
    assert [a["id"] for a in api(pg, "/api/bd/contacts/accounts")["items"] if a["id"] in (12, 13)] == [12]
    assert p.bd_errors() == [(409, "/api/bd/contacts/accounts/merges/%s/undo" % merge_id)]
    p.http.clear()                                                 # the one refusal this test asked for


def test_one_undo_closes_the_other(page_as, expect):
    """Undo from Recently merged takes the toast's Undo away, so the merge cannot be undone twice."""
    _, pg = open_section(page_as, CASEY)
    merge(pg, expect, "12-13")
    expect(live_toast(pg)).to_contain_text("Merged. Cottonwood & Sons Paving now has 2 people.")
    pg.locator("#ad-dupes .ad-unmerge").click()
    expect(live_toast(pg)).to_contain_text("are two companies again.")
    expect(pg.locator("#bd-toasts .toast:not(.toast-out) .toast-act")).to_have_count(0)


# ── Not the same ─────────────────────────────────────────────────────────────────────────────────
def test_keep_separate_asks_first_and_cancel_changes_nothing(page_as, expect):
    """Not the same cannot be undone on the page, so it asks; Cancel (or Escape) keeps both pairs and
    sends nothing, and focus goes back to the button."""
    p, pg = open_section(page_as, EMERY)
    pg.locator("#ad-keep-10-11").click()
    box = pg.locator(".dialog[role=alertdialog]")
    expect(box).to_be_visible()
    expect(box.locator(".dialog-title")).to_have_text("Not the same company?")
    expect(box.locator(".dialog-text")).to_have_text(
        "Prairie Ridge Builders LLC and Prairie Ridge Builders, Inc. won't be suggested as one company again.")
    expect(box.locator('[data-act="yes"]')).to_have_text("Not the same")
    box.locator('[data-act="no"]').click()
    expect(box).to_have_count(0, timeout=3000)
    expect(pg.locator("#ad-keep-10-11")).to_be_focused()
    pg.locator("#ad-keep-10-11").click()
    expect(box).to_be_visible()
    pg.keyboard.press("Escape")
    expect(box).to_have_count(0, timeout=3000)
    expect(pairs(pg)).to_have_count(2)
    assert not [r for r in p.requests if r.endswith("/duplicates/keep")], p.requests
    assert len(api(pg, DUPES_ROUTE)["items"]) == 2


def test_keep_separate_hides_the_pair_for_good(page_as, expect):
    """Prairie Ridge kept as two: one pair left, the count 1, after a reload too, and nothing merged."""
    _, pg = open_section(page_as, EMERY)
    pg.locator("#ad-keep-10-11").click()
    pg.locator(".dialog[role=alertdialog] [data-act='yes']").click()
    expect(live_toast(pg)).to_contain_text("Marked as different companies: Prairie Ridge Builders LLC and Prairie Ridge Builders, Inc.")
    expect(live_toast(pg).locator(".toast-act")).to_have_count(0)
    expect(pairs(pg)).to_have_count(1)
    expect(pg.locator("#ad-merge-12-13")).to_be_focused()
    expect(pg.locator("#ad-dupes-count .count")).to_have_text("1")
    pg.reload()
    pg.locator("#ad-dupes .ad-pair").first.wait_for(timeout=15000)
    expect(pairs(pg)).to_have_count(1)
    assert notes(pg) == PAIR_NOTES[:1]
    expect(pg.locator("#ad-dupes-count .count")).to_have_text("1")
    assert len(api(pg, "/api/bd/contacts/accounts")["items"]) == 8   # nothing merged: both accounts stay


def test_with_no_pairs_left_the_section_says_so(page_as, expect):
    """Both pairs kept as two: the section says no two accounts look like the same company, count 0."""
    _, pg = open_section(page_as, EMERY)
    for k in ("10-11", "12-13"):
        pg.locator("#ad-keep-" + k).click()
        # the open one: the first pair's dialog stays in the page for a moment after it closes
        pg.locator(".dialog[role=alertdialog].is-open [data-act='yes']").click()
        expect(live_toast(pg)).to_contain_text("Marked as different companies:")
    expect(pairs(pg)).to_have_count(0)
    expect(pg.locator("#ad-dupes .ad-pairs-none")).to_have_text("No duplicate companies found.")
    expect(pg.locator("#ad-dupes-count .count")).to_have_text("0")
    expect(pg.locator("#ad-h-dupes")).to_be_focused()


def test_a_name_with_markup_goes_in_as_text_in_the_note_merge_and_the_dialog(env, page_as, expect):
    """A company name is the server's words, never markup. Both Prairie Ridge accounts renamed with a tag
    still clean to one name, so they are still a pair; the tag shows as text in the note, on Merge, in the
    Merge dialog (each name and the line above Merge) and in Recently merged, and no <b> element is made."""
    run_sql(env[1], "update companies set name = %s where id = 10", ("Prairie Ridge <b>Builders</b> LLC",))
    run_sql(env[1], "update companies set name = %s where id = 11", ("Prairie Ridge <b>Builders</b>, Inc.",))
    _, pg = open_section(page_as, EMERY)
    assert notes(pg)[1] == ("Same company? \u201cPrairie Ridge <b>Builders</b> LLC\u201d (1 person) and "
                            "\u201cPrairie Ridge <b>Builders</b>, Inc.\u201d (2 people). "
                            "Both use the email domain prairieridge.example.com.")
    expect(pg.locator("#ad-merge-10-11")).to_have_text("Merge into Prairie Ridge <b>Builders</b>, Inc.")
    pg.locator("#ad-merge-10-11").click()
    expect(dialog(pg)).to_be_visible()
    expect(dialog(pg).locator(".ad-merge-opt-name")).to_have_text(
        ["Prairie Ridge <b>Builders</b> LLC", "Prairie Ridge <b>Builders</b>, Inc."])
    expect(pg.locator("#ad-merge-line")).to_have_text(
        "Move 1 person from Prairie Ridge <b>Builders</b> LLC into Prairie Ridge <b>Builders</b>, Inc.?")
    expect(pg.locator("#ad-dupes b, .ad-merge-dlg b")).to_have_count(0)
    dialog(pg).locator('[data-act="yes"]').click()
    expect(pg.locator("#ad-dupes .ad-merged-what")).to_have_text(
        ["Prairie Ridge <b>Builders</b> LLC into Prairie Ridge <b>Builders</b>, Inc."])
    expect(live_toast(pg)).to_contain_text("Merged. Prairie Ridge <b>Builders</b>, Inc. now has 3 people.")
    expect(pg.locator("#ad-dupes b, #bd-toasts b")).to_have_count(0)


# ── widths ────────────────────────────────────────────────────────────────────────────────────────
def test_on_a_phone_merge_is_a_bottom_sheet_and_nothing_scrolls_sideways(page_as, expect):
    _, pg = open_section(page_as, CASEY, PHONE)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1, "the pairs scroll sideways"
    for b in (pg.locator("#ad-merge-12-13"), pg.locator("#ad-keep-12-13")):
        box = b.bounding_box()
        assert box["height"] >= 44, box                            # a finger-sized target
    pg.locator("#ad-merge-12-13").click()
    expect(dialog(pg)).to_be_visible()
    pg.wait_for_timeout(300)                                       # the sheet's slide-in
    box = dialog(pg).bounding_box()
    assert abs(box["y"] + box["height"] - PHONE["height"]) <= 1 and box["width"] >= PHONE["width"] - 1, box
    pg.keyboard.press("Escape")
    expect(dialog(pg)).to_have_count(0, timeout=3000)
    expect(pg.locator("#ad-merge-12-13")).to_be_focused()
    expect(pairs(pg)).to_have_count(2)                             # Cancel changes nothing
    merge(pg, expect, "12-13", keep_id=13)
    expect(toasts(pg)).to_contain_text("Merged. Cottonwood Sons Paving Co. now has 2 people.")
    expect(pg.locator("#ad-dupes .ad-merged-row")).to_have_count(1)
    assert sideways(pg) <= 1, "Recently merged scrolls sideways"
    live_toast(pg).locator(".toast-act").click()
    expect(pairs(pg)).to_have_count(2)


SMALLEST_PHONE = {"width": 320, "height": 568}

# Each of a pair's buttons against its note's text column (.ad-pair-main), and each Recently merged
# row's parts against the list's box: how far each edge sits outside (above 0 is outside), and how far
# a label runs past its own button. Per element, so a failure names the culprit.
FITS = r"""() => {
  const out = [];
  const edge = (e, box) => { const r = e.getBoundingClientRect();
    return {what: e.id || e.className, text: e.innerText.trim(), outLeft: box.left - r.left,
            outRight: r.right - box.right, height: r.height, clipped: e.scrollWidth - e.clientWidth}; };
  for (const li of document.querySelectorAll('#ad-dupes .ad-pair')) {
    const col = li.querySelector('.ad-pair-main').getBoundingClientRect();
    for (const b of li.querySelectorAll('.ad-pair-acts .btn')) out.push(edge(b, col));
  }
  for (const ul of document.querySelectorAll('#ad-dupes .ad-merged')) {
    const s = getComputedStyle(ul), r = ul.getBoundingClientRect();
    const box = {left: r.left + parseFloat(s.paddingLeft) + parseFloat(s.borderLeftWidth),
                 right: r.right - parseFloat(s.paddingRight) - parseFloat(s.borderRightWidth)};
    for (const e of ul.querySelectorAll('.ad-merged-main, .ad-unmerge')) out.push(edge(e, box));
  }
  return out;
}"""

# What sticks out past the right of the window, outside any element that scrolls or clips sideways
# itself: the culprit when the page scrolls sideways.
STICKING_OUT = r"""() => [...document.querySelectorAll('body *')].filter(e => {
  const r = e.getBoundingClientRect();
  if (!r.width || r.right <= window.innerWidth + 0.5) return false;
  for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
    if (getComputedStyle(p).overflowX !== 'visible') return false;
  }
  return true;
}).map(e => (e.id ? '#' + e.id : e.tagName.toLowerCase() + '.' + [...e.classList].join('.')) +
  ' ' + JSON.stringify(e.innerText.trim().slice(0, 60)) + ' right=' + e.getBoundingClientRect().right)"""


def assert_fits(pg):
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    fits = pg.evaluate(FITS)
    for f in fits:
        assert f["outLeft"] <= 0.5 and f["outRight"] <= 0.5, f      # inside its note / its list
        assert f["clipped"] <= 0, f                                 # the label inside its button
    assert sideways(pg) <= 1, pg.evaluate(STICKING_OUT)
    return fits


@pytest.mark.parametrize("viewport", [PHONE, SMALLEST_PHONE], ids=["390", "320"])
def test_on_a_phone_a_long_merge_name_wraps_inside_its_note(page_as, expect, viewport):
    """"Merge into Prairie Ridge Builders, Inc." is wider than its note's text column at 320 in any
    font, and at 390 in the DejaVu Sans CI's Linux draws (#827). So it is measured per button at both
    widths: a label that cannot wrap shows here on every machine, not only on the ones whose fonts are
    wide."""
    _, pg = open_section(page_as, CASEY, viewport)
    fits = assert_fits(pg)
    assert [f["what"] for f in fits] == ["ad-merge-12-13", "ad-keep-12-13", "ad-merge-10-11", "ad-keep-10-11"]
    assert all(f["height"] >= 44 for f in fits), fits                # still a finger-sized target
    merge(pg, expect, "10-11")
    expect(pg.locator("#ad-dupes .ad-merged-row")).to_have_count(1)
    expect(toasts(pg)).to_contain_text("Merged.")
    fits = assert_fits(pg)
    assert [f["what"] for f in fits] == ["ad-merge-12-13", "ad-keep-12-13", "ad-merged-main", "ad-unmerge-1"], fits
    assert all(f["height"] >= 44 for f in fits if f["what"] != "ad-merged-main"), fits


def test_on_a_desktop_each_pairs_buttons_sit_side_by_side_on_one_line(page_as):
    """At 1280: Merge into … and Not the same side by side, each one line at btn-sm's 36 px. A wrap
    that also changed the wide layout would show here as a taller button or a second row."""
    _, pg = open_section(page_as, CASEY, DESKTOP)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    for k in ("12-13", "10-11"):
        m = pg.locator("#ad-merge-" + k).bounding_box()
        s = pg.locator("#ad-keep-" + k).bounding_box()
        assert abs(m["y"] - s["y"]) <= 0.5 and abs(m["height"] - 36) <= 0.5 and abs(s["height"] - 36) <= 0.5, (m, s)
        assert s["x"] >= m["x"] + m["width"], (m, s)
