"""Contacts (/bd/contacts.html) in a real Chromium, against the live app (#810).

BD's test_e2e_contacts, moved with the page and rewritten for the live app and for the page as #810
rebuilt it: a list of BD accounts (companies) that open to their people, on two tabs, instead of BD's
flat list of people. Every test starts from the FIXTURE SEED (backend/bd/ops/fixture_seed.py), put back
before each test, on a server whose business day is pinned to the seed's Wednesday, 2026-11-04. The
expected values are worked by hand from the seed, never read back from the page's own rules:

  BD tab, by name (8 accounts, 11 people):
    16 Bluestem Logistics            Ines 29 (Devon's), Lena 27 (Avery's), Sam 28 (Blair's): Devon is the
                                     manager, so Avery and Blair tie with no live talk, the first by
                                     name, Avery, "+1"; "Never"
    14 Cedar Creek Concrete          Priya (Avery's)
    15 Cedar Crest Concrete          Owen (Blair's)
    12 Cottonwood & Sons Paving      Marisa (Avery's), a meeting Mon, Jun 15
    13 Cottonwood Sons Paving Co.    Theo (Blair's)
    18 Osage Plains Brewing          Wes, nobody's: "No owner"
    10 Prairie Ridge Builders LLC    Dana (Avery's), an answered call Tue, Oct 20; her open follow-up 302 is
                                     on Avery's list this week; last follow-up Nov 2, so not due
    11 Prairie Ridge Builders, Inc.  D. Whitlow 33 (a possible duplicate of Dana) and Rory 22, both Blair's
  Maintenance tab: 17 Kaw Valley Cold Storage, Hal 30 and Nora 31 (Avery's); Nora never followed up, so
    her follow-up is due ("Due now"); Hal's answered call Thu, Aug 20 is its last live talk.
  Every BD person but Dana needs confirming (the column's default). One possible duplicate (D. Whitlow),
  never shown as a badge, a filter or a card (Hanz, 2026-12-02). One unknown call, 801, from
  913-555-0199, Tue, Nov 3, 4:42 PM. One past import, a practice run on Thu, Oct 1.
  Avery Quill (salesperson), Casey Moret (assistant), Devon Hale (manager), Emery Stoll (admin).

What it proves, for the ticket: the BD tab's rows (people, owner and "+N", Last connection); a row opens
to its people, each linking to their contact page; the Maintenance tab is grouped by company (Q6);
?company= opens that account; search by name, phone in any format and email in any case opens the
account on the right tab with the person highlighted, and says so; the "..." menu and a right-click open
the same menu, by keyboard too, only for move_company; the one-line confirm; Make maintenance account
and Undo, and Move back to BD; the workbook import and the unknown calls are back on Contacts as BD had
them; each role's chips, sorts and buttons; no link goes to a BD page that is not there; desktop and
phone width.

BD's own Contacts tests are carried over below where their behaviour still exists on the rebuilt page;
the rest (BD's flat list of people: Show all, More filters, the row that is itself a link, "Not a
duplicate" on a row) are listed, one reason each, in the #810 PR. The second half of BD's file, Add a
contact, is carried over too (the parts #808's test_bd_e2e_contact did not already have), on the seed.

Runs in the browser job of ci.yml (tests/_bd_browser.py: the live app on a seeded BD test database,
sign-in faked only inside the test process).
"""
import re

import pytest

from _bd_browser import (DESKTOP, MOVED_PAGES, PHONE, TABLET, Page, api, bd_links, browser, live_app_db,
                         menu_acts, require_playwright, reseed, run_sql, sideways, toasts)

AVERY = "avery.quill@example.com"         # salesperson
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
FRANKIE = "frankie.oduya@example.com"     # super admin

BD_NAMES = ["Bluestem Logistics", "Cedar Creek Concrete", "Cedar Crest Concrete", "Cottonwood & Sons Paving",
            "Cottonwood Sons Paving Co.", "Osage Plains Brewing", "Prairie Ridge Builders LLC",
            "Prairie Ridge Builders, Inc."]
CSV = "Company,Name,Email\nTallgrass Dental,Rae Lindgren,rae.lindgren@tallgrass.example.com\n"


# The Call recorder's call on Dana (21), by SQL as the recorder would file it: the call with its words,
# the Call click it used up, its summary bookkeeping and a suggestion from it. Made-up words only.
RECORDED_CALL = (
    "with i as (insert into interactions (contact_id, kind, direction, outcome, occurred_at, duration_s, summary,"
    " transcript, provider, external_id, user_id) values (21, 'call', 'out', 'answered', '2026-11-03 15:00:00+00',"
    " 240, 'Made-up summary.', 'Avery: hello. Dana: hi.', 'treadwell-recorder', '1:rc-853', 1) returning id),"
    " ci as (insert into call_intents (user_id, contact_id, phone, created_at, used_at, recorder_call_id,"
    " interaction_id) select 1, 21, '913-555-0101', '2026-11-03 14:59:00+00', '2026-11-03 15:05:00+00', 'rc-853',"
    " id from i), cs as (insert into call_summary_runs (interaction_id, attempts, done_at) select id, 1, bd_now()"
    " from i) insert into ai_recommendations (contact_id, interaction_id, action, due_date, reason, source)"
    " select 21, id, 'Send the made-up price', '2026-11-09', 'Asked on the call.', 'ai' from i")


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, viewport=DESKTOP, wait="#ct-list .ct-acct"):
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
        p.close()


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def accounts(pg):
    return pg.locator("#ct-list .ct-acct")


def acct(pg, cid):
    return pg.locator('#ct-list .ct-acct[data-acct="%d"]' % cid)


def names(pg):
    return [t.strip() for t in pg.locator("#ct-list .ct-acct-name").all_inner_texts()]


def cells(row):
    return [" ".join(row.locator(sel).inner_text().split()) for sel in (".ct-c-people", ".ct-owner", ".ct-c-last")]


def opened_people(row):
    return [t.strip() for t in row.locator(".ct-p-name").all_inner_texts()]


def search(pg, words):
    pg.fill("#ct-q", words)


# ── the BD tab ────────────────────────────────────────────────────────────────────────────────────
def test_the_bd_tab_lists_each_account_with_its_people_owner_and_last_connection(page_as, expect):
    _, pg = page_as("/bd/contacts.html", CASEY)
    expect(accounts(pg)).to_have_count(8)
    assert names(pg) == BD_NAMES
    expect(pg.locator("#ct-sub")).to_have_text("11 people at 8 BD accounts · 2 maintenance contacts")
    expect(pg.locator("#ct-tab-bd")).to_have_text(re.compile(r"BD accounts\s*8"))
    expect(pg.locator("#ct-tab-maintenance")).to_have_text(re.compile(r"Maintenance\s*1"))
    assert cells(acct(pg, 16)) == ["3 people", "Avery Quill +1", "Never"]
    assert cells(acct(pg, 10)) == ["1 person", "Avery Quill", "Oct 20, 2026"]
    assert cells(acct(pg, 12)) == ["1 person", "Avery Quill", "Jun 15, 2026"]
    assert cells(acct(pg, 11)) == ["2 people", "Blair Fenn", "Never"]
    assert cells(acct(pg, 18)) == ["1 person", "No owner", "Never"]
    assert pg.locator("#ct-list .ct-person").count() == 0, "every account starts shut"


def test_an_account_opens_to_its_people_and_a_name_opens_the_contact(page_as, expect):
    """Q19: name, title, phone, email and status; each person opens their contact page."""
    _, pg = page_as("/bd/contacts.html", AVERY)
    toggle = acct(pg, 16).locator(".ct-acct-toggle")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    row = acct(pg, 16)
    assert opened_people(row) == ["Ines Varga", "Lena Ortiz", "Sam Achebe"]
    sam = row.locator('.ct-person[data-contact="28"]')
    expect(sam.locator(".ct-p-phone a")).to_have_attribute("href", "tel:+19135550108")
    expect(sam.locator(".ct-p-phone")).to_have_text("913-555-0108")
    expect(sam.locator(".ct-p-email a.ct-p-mail")).to_have_attribute(
        "href", re.compile(r"^https://mail\.google\.com/mail/\?view=cm&fs=1&to=sam\.achebe%40bluestem\.example\.com"))
    expect(sam.locator(".ct-p-status")).to_have_text("")          # no "Needs confirming" on the list
    expect(row.locator(".ct-flags")).not_to_contain_text("to confirm")
    expect(row.locator('.ct-person[data-contact="27"] .ct-p-status')).to_contain_text("Monthly until Dec 31")
    expect(row.locator(".ct-people-foot")).to_contain_text("3 people at Bluestem Logistics")
    expect(row.get_by_role("link", name="Add someone here")).to_have_attribute("href", "/bd/add.html?company=16")
    expect(toggle).to_be_focused()
    sam.locator(".ct-p-name").click()
    pg.wait_for_url(re.compile(r".*/bd/contact\.html\?id=28$"))
    expect(pg.locator("#cd-title")).to_have_text("Sam Achebe")
    # back on Contacts, a second click shuts the account again
    pg.go_back()
    acct(pg, 16).locator(".ct-acct-toggle").click()
    acct(pg, 16).locator(".ct-acct-toggle").click()
    expect(acct(pg, 16).locator(".ct-acct-toggle")).to_have_attribute("aria-expanded", "false")
    expect(acct(pg, 16).locator(".ct-person")).to_have_count(0)


def test_the_maintenance_tab_lists_companies_with_their_people(page_as, expect):
    """Q6 (replaces Q20): the same company rows as the BD tab."""
    _, pg = page_as("/bd/contacts.html", DEVON)
    pg.get_by_role("tab", name=re.compile("Maintenance")).click()
    expect(pg.locator("#ct-tab-maintenance")).to_have_attribute("aria-selected", "true")
    expect(accounts(pg)).to_have_count(1)
    assert names(pg) == ["Kaw Valley Cold Storage"]
    assert cells(acct(pg, 17)) == ["2 people", "Avery Quill", "Aug 20, 2026"]
    expect(acct(pg, 17).locator(".ct-flags")).to_contain_text("Due now")
    acct(pg, 17).locator(".ct-acct-toggle").click()
    assert opened_people(acct(pg, 17)) == ["Hal Brecken", "Nora Lindqvist"]
    expect(acct(pg, 17).locator('.ct-person[data-contact="31"] .ct-p-status')).to_contain_text("Due now")
    # Hal: not due (next on Dec 18). The list shows no "Needs confirming" (Hanz, 2026-12-02), so his
    # one status pill is the plain "Maintenance"
    assert acct(pg, 17).locator('.ct-person[data-contact="30"] .ct-p-status').inner_text().strip() == "Maintenance"
    assert "tab=maintenance" in pg.url
    # arrow keys move between the tabs
    pg.locator("#ct-tab-maintenance").press("ArrowLeft")
    expect(pg.locator("#ct-tab-bd")).to_be_focused()
    expect(accounts(pg)).to_have_count(8)


def test_a_company_link_opens_that_account(page_as, expect):
    _, pg = page_as("/bd/contacts.html?company=11", EMERY, wait='.ct-acct.is-open[data-acct="11"]')
    assert opened_people(acct(pg, 11)) == ["D. Whitlow", "Rory Sandell"]
    # D. Whitlow is flagged a possible duplicate: no pill for it, and no "possible duplicate" chip on the
    # row (Hanz, 2026-12-02); she is no key account, so she has no status pill at all.
    expect(acct(pg, 11).locator('.ct-person[data-contact="33"] .ct-p-status')).to_have_text("")
    expect(acct(pg, 11).locator(".ct-flags")).to_have_count(0)
    assert pg.locator("#ct-list .ct-acct.is-open").count() == 1
    _, pg = page_as("/bd/contacts.html?company=17", EMERY, wait='.ct-acct.is-open[data-acct="17"]')
    expect(pg.locator("#ct-tab-maintenance")).to_have_attribute("aria-selected", "true")


# ── search (Q22, Q35) ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("words", ["(913) 555-0108", "+1 913 555 0108", "9135550108", "SAM.ACHEBE@Bluestem.Example.com",
                                   "sam ach"], ids=["dashed", "plus-one", "digits", "email-case", "name"])
def test_a_search_opens_the_account_and_highlights_the_person(page_as, expect, words):
    p, pg = page_as("/bd/contacts.html", AVERY)
    search(pg, words)
    expect(pg.locator("#ct-list .ct-person.is-match")).to_have_count(1)
    expect(accounts(pg)).to_have_count(1)
    expect(acct(pg, 16)).to_have_class(re.compile(r"\bis-open\b"))
    expect(pg.locator(".ct-person.is-match")).to_have_attribute("data-contact", "28")
    expect(pg.locator("#ct-count")).to_contain_text("Sam Achebe at Bluestem Logistics.")
    expect(pg.locator("#bd-live")).to_have_text("Sam Achebe at Bluestem Logistics.")
    sent = [r for r in p.requests if r.startswith("GET /api/bd/contacts/search")]
    assert sent and all(r.split("?")[0] == "GET /api/bd/contacts/search" for r in sent), "the term rides ?q= alone"
    assert "q=" in pg.url, "Back from a contact comes back to the search"


def test_a_maintenance_hit_opens_the_maintenance_tab(page_as, expect):
    _, pg = page_as("/bd/contacts.html", CASEY)
    search(pg, "785.555.0111")
    expect(pg.locator("#ct-tab-maintenance")).to_have_attribute("aria-selected", "true")
    expect(pg.locator(".ct-person.is-match")).to_have_attribute("data-contact", "31")
    expect(pg.locator("#ct-count")).to_contain_text("Nora Lindqvist at Kaw Valley Cold Storage.")


def test_an_account_name_search_shows_both_tabs_hits(page_as, expect):
    """"prairie ridge": both Prairie Ridge accounts on the BD tab, open, nobody highlighted."""
    _, pg = page_as("/bd/contacts.html", EMERY)
    search(pg, "prairie ridge")
    expect(accounts(pg)).to_have_count(2)
    assert names(pg) == ["Prairie Ridge Builders LLC", "Prairie Ridge Builders, Inc."]
    expect(pg.locator(".ct-person.is-match")).to_have_count(0)
    expect(pg.locator("#ct-count")).to_contain_text("2 accounts match.")
    pg.locator("#ct-count").get_by_role("button", name="Clear search").click()
    expect(accounts(pg)).to_have_count(8)
    expect(pg.locator("#ct-q")).to_have_value("")
    expect(pg.locator("#ct-q")).to_be_focused()


def test_no_hit_says_so_and_clear_brings_everyone_back(page_as, expect):
    _, pg = page_as("/bd/contacts.html", CASEY)
    search(pg, "kestrel wood zzz")
    expect(pg.locator("#ct-list .empty")).to_contain_text("No account or person matches “kestrel wood zzz”.")
    pg.locator('#ct-list [data-act="clear-search"]').click()
    expect(accounts(pg)).to_have_count(8)


def test_a_search_in_the_address_is_run_on_arrival(page_as, expect):
    _, pg = page_as("/bd/contacts.html?q=lena", DEVON, wait=".ct-person.is-match")
    expect(pg.locator(".ct-person.is-match")).to_have_attribute("data-contact", "27")
    expect(pg.locator("#ct-q")).to_have_value("lena")


def test_a_search_with_hits_on_both_tabs_highlights_each_on_its_own_tab(page_as, expect):
    """"nd", worked from the seed: no account name holds it; on the BD tab Priya Nandan (Cedar Creek
    Concrete) and Rory Sandell (Prairie Ridge Builders, Inc., where D. Whitlow does not match); on the
    Maintenance tab Nora Lindqvist (Kaw Valley Cold Storage), not Hal Brecken."""
    _, pg = page_as("/bd/contacts.html", AVERY)
    search(pg, "nd")
    expect(pg.locator("#ct-count")).to_contain_text("2 accounts and 2 people match.")
    expect(pg.locator("#ct-tab-bd")).to_have_attribute("aria-selected", "true")
    assert names(pg) == ["Cedar Creek Concrete", "Prairie Ridge Builders, Inc."]
    expect(pg.locator(".ct-person.is-match")).to_have_count(2)
    assert pg.locator(".ct-person.is-match").evaluate_all("els => els.map(e => e.dataset.contact)") == ["25", "22"]
    expect(acct(pg, 11).locator('.ct-person[data-contact="33"]')).not_to_have_class(re.compile(r"\bis-match\b"))
    expect(pg.locator("#bd-live")).to_have_text("2 accounts and 2 people match. 1 more on the Maintenance tab.")
    pg.locator("#ct-count").get_by_role("button", name="1 more on the Maintenance tab.").click()
    expect(pg.locator("#ct-tab-maintenance")).to_have_attribute("aria-selected", "true")
    expect(pg.locator("#ct-tab-maintenance")).to_be_focused()
    assert names(pg) == ["Kaw Valley Cold Storage"]
    expect(pg.locator(".ct-person.is-match")).to_have_count(1)
    expect(pg.locator(".ct-person.is-match")).to_have_attribute("data-contact", "31")
    expect(acct(pg, 17).locator('.ct-person[data-contact="30"]')).not_to_have_class(re.compile(r"\bis-match\b"))
    expect(pg.locator("#ct-count")).to_contain_text("Nora Lindqvist at Kaw Valley Cold Storage.")
    pg.locator("#ct-count").get_by_role("button", name="2 more on the BD tab.").click()
    expect(pg.locator("#ct-tab-bd")).to_have_attribute("aria-selected", "true")
    expect(pg.locator(".ct-person.is-match")).to_have_count(2)


# ── the "..." menu: make a maintenance account, move back to BD (2026-11-20) ──────────────────────
def test_the_menu_opens_from_the_button_by_keyboard_and_from_a_right_click(page_as, expect):
    _, pg = page_as("/bd/contacts.html", AVERY)
    more = acct(pg, 10).locator("[data-more]")
    expect(more).to_have_attribute("aria-label", "More for Prairie Ridge Builders LLC")
    more.focus()
    pg.keyboard.press("Enter")
    assert menu_acts(pg) == ["to-maintenance"]
    expect(pg.locator(".menu .menu-item")).to_have_text("Make maintenance account")
    expect(pg.locator(".menu .menu-item")).to_be_focused()
    pg.keyboard.press("Escape")
    expect(pg.locator(".menu")).to_have_count(0)
    expect(more).to_be_focused()
    pg.keyboard.press(" ")
    assert menu_acts(pg) == ["to-maintenance"]
    pg.keyboard.press("Escape")
    acct(pg, 10).locator(".ct-acct-name").click(button="right")
    assert menu_acts(pg) == ["to-maintenance"], "a right-click opens the same menu"
    pg.keyboard.press("Escape")
    expect(more).to_be_focused()
    pg.get_by_role("tab", name=re.compile("Maintenance")).click()
    acct(pg, 17).locator("[data-more]").click()
    # Avery owns Kaw Valley Cold Storage: its Start week (#866) is hers to set, before the move
    assert menu_acts(pg) == ["start-week", "to-bd"]
    expect(pg.locator(".menu .menu-item")).to_have_text(["Set first follow-up week", "Move back to BD"])


# ── delete for good (#853) ────────────────────────────────────────────────────────────────────────
def trash(pg, cid):
    return pg.locator('#ct-list .ct-person[data-contact="%d"] .ct-p-trash .ct-p-del' % cid)


@pytest.mark.parametrize("who,shown", [
    (AVERY, [27]),                    # a salesperson: her own person only (Lena), not Devon's Ines or Blair's Sam
    (EMERY, [27, 28, 29]),            # an admin: everyone
    (FRANKIE, [27, 28, 29]),          # the super admin: everyone
    (CASEY, []),                      # the assistant: nobody
    (DEVON, []),                      # the manager: nobody, not even Ines, whom he owns
], ids=["salesperson", "admin", "super admin", "assistant", "manager"])
def test_the_trash_icon_is_there_for_the_owner_and_the_admins_only(page_as, expect, who, shown):
    _, pg = page_as("/bd/contacts.html", who)
    acct(pg, 16).locator(".ct-acct-toggle").click()
    expect(acct(pg, 16).locator(".ct-person")).to_have_count(3)
    for cid, name in ((29, "Ines Varga"), (27, "Lena Ortiz"), (28, "Sam Achebe")):
        if cid in shown:
            expect(trash(pg, cid)).to_have_count(1)
            expect(trash(pg, cid)).to_have_attribute("aria-label", "Delete %s for good" % name)
        else:
            expect(trash(pg, cid)).to_have_count(0)
    if not shown:
        expect(pg.locator(".ct-p-del")).to_have_count(0)


# The trash is the row's last column, after Call, the same width on every row, so the icons line up down
# the list (Hanz, 2026-12-04: "Far right, by the Call button"; it used to follow each name and zigzag).
# One measurement, in one evaluate: the list redraws once after it loads.
TRASH_LAYOUT = """() => {
  const box = el => { const r = el.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom}; };
  const row = document.querySelector('#ct-list .ct-acct[data-acct="16"]');
  const head = {};
  document.querySelectorAll('.ct-colhead > span').forEach(s => { if (s.getClientRects().length) head[s.textContent] = box(s).l; });
  return {head, name: box(row.querySelector('.ct-acct-name')).l,
    people: [...row.querySelectorAll('.ct-person')].map(p => {
      const del = p.querySelector('.ct-p-del');
      return {id: p.dataset.contact, cell: box(p.querySelector('.ct-p-trash')), del: del && box(del),
              call: box(p.querySelector('.ct-p-call a.btn-call')), who: box(p.querySelector('.ct-p-who')),
              status: box(p.querySelector('.ct-p-status')).l, last: box(p.querySelector('.ct-p-last')).l};
    })};
}"""
WIDE_1440 = {"width": 1440, "height": 900}


@pytest.mark.parametrize("who", [EMERY, AVERY], ids=["admin", "salesperson"])
@pytest.mark.parametrize("viewport", [DESKTOP, WIDE_1440, TABLET, PHONE], ids=["1280", "1440", "820", "390"])
def test_the_trash_is_the_last_column_after_call_lined_up_down_the_list(page_as, viewport, who):
    """Bluestem (16): Lena, Sam and Ines, names of different lengths. The admin has a trash on every row,
    Avery on Lena's only (an empty cell of the same width on the others). Every trash, and every trash
    cell, starts at the same x, right of that row's Call; the people still start under the company's name
    (and at 1440, Status and Last connection under their headings); nothing scrolls sideways."""
    _, pg = page_as("/bd/contacts.html?company=16", who, viewport, wait='.ct-acct.is-open[data-acct="16"] .ct-person')
    got = pg.evaluate(TRASH_LAYOUT)
    people = got["people"]
    assert len(people) == 3, people
    dels = [p for p in people if p["del"]]
    assert len(dels) == (3 if who == EMERY else 1), dels
    cells = {round(p["cell"]["l"]) for p in people}
    assert len(cells) == 1 and {round(p["cell"]["r"] - p["cell"]["l"]) for p in people} == {
        48 if viewport is PHONE else 36}, people
    assert {round(p["del"]["l"]) for p in dels} == cells, ("every trash starts at the same x", people)
    for p in people:
        assert p["cell"]["l"] >= p["call"]["r"] - 0.5, ("the trash comes after Call", p)
        assert p["cell"]["l"] >= p["who"]["r"], ("and after the name", p)
    if viewport is not PHONE and viewport is not TABLET:
        assert all(abs(p["who"]["l"] - got["name"]) <= 1 for p in people), ("people under the name", got)
    if viewport is WIDE_1440:
        for p in people:
            assert abs(p["status"] - got["head"]["Owner"]) <= 1.5, (p, got["head"])
            assert abs(p["last"] - got["head"]["Last connection"]) <= 1.5, (p, got["head"])
    assert sideways(pg) <= 1


def test_delete_asks_first_cancel_keeps_them_and_delete_takes_them_off_everywhere(env, page_as, expect):
    """Dana (21) with a recorded call, her open follow-up 302 on Avery's list and the pending suggestion 401;
    D. Whitlow (33) is flagged as her duplicate. Avery owns her."""
    _base, url, _b = env
    run_sql(url, RECORDED_CALL)
    _, pg = page_as("/bd/contacts.html?company=10", AVERY)
    row = acct(pg, 10)
    expect(row.locator(".ct-person")).to_have_count(1)
    trash(pg, 21).click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg.locator(".dialog-title")).to_have_text("Delete Dana Whitlow for good?")
    expect(dlg.locator(".dialog-text")).to_have_text(
        "Their calls, notes and call transcripts are erased too. This can't be undone.")
    expect(dlg.get_by_role("button", name="Delete for good")).to_be_visible()
    dlg.get_by_role("button", name="Cancel").click()
    expect(pg.locator(".dialog")).to_have_count(0)
    expect(row.locator('.ct-person[data-contact="21"]')).to_have_count(1)
    expect(trash(pg, 21)).to_be_focused()
    assert api(pg, "/api/bd/contacts/21")["contact"]["name"] == "Dana Whitlow", "Cancel changes nothing"
    assert run_sql(url, "select count(*) as n from interactions where contact_id = 21") == [{"n": 3}]

    trash(pg, 21).click()
    pg.locator(".dialog.is-open").get_by_role("button", name="Delete for good").click()
    # Off the row at once: she was the only one there, so the account leaves the BD tab.
    expect(acct(pg, 10)).to_have_count(0)
    expect(accounts(pg)).to_have_count(7)
    expect(toasts(pg)).to_contain_text("Dana Whitlow was deleted for good.")
    assert run_sql(url, "select (select count(*) from contacts where id = 21) + (select count(*) from interactions"
                        " where contact_id = 21) + (select count(*) from tasks where contact_id = 21)"
                        " + (select count(*) from ai_recommendations where contact_id = 21)"
                        " + (select count(*) from call_intents where contact_id = 21) as n") == [{"n": 0}]
    assert run_sql(url, "select count(*) as n from companies where id = 10") == [{"n": 1}], "the company stays"
    assert run_sql(url, "select detail from events where kind = 'contact_deleted'") == \
        [{"detail": "Avery Quill deleted Dana Whitlow (Prairie Ridge Builders LLC) on Nov 4, 2026"}]

    # A reload shows her nowhere: Contacts, its search, the duplicates, This Week, the company.
    pg.reload()
    accounts(pg).first.wait_for()
    assert "Prairie Ridge Builders LLC" not in names(pg)
    search(pg, "Whitlow")
    expect(pg.locator("#ct-list .ct-person.is-match")).to_have_count(1)        # D. Whitlow, not Dana
    expect(pg.locator('#ct-list .ct-person[data-contact="21"]')).to_have_count(0)
    expect(pg.locator("#ct-list")).not_to_contain_text("Dana Whitlow")
    assert api(pg, "/api/bd/companies/10")["contacts"] == []
    assert api(pg, "/api/bd/contacts?duplicates=true")["total"] == 0
    _, week = page_as("/bd/", AVERY, wait="#summary .wk-progress-in")
    week.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)
    expect(week.locator("#main")).not_to_contain_text("Dana Whitlow")
    expect(week.locator("#main")).to_contain_text("Hal Brecken")
    # Her duplicate flag went with Dana. The two likely account pairs stay on BD Admin (the Duplicates card
    # left Contacts on 2026-12-02); the empty Prairie Ridge Builders LLC still pairs with the Inc., whose
    # people are left (#811's rule).
    _, admin = page_as("/bd/admin.html", CASEY, wait="#ad-dupes")
    expect(admin.locator("#ad-dupes .ad-pair")).to_have_count(2)
    expect(admin.locator("#main")).not_to_contain_text("Dana Whitlow")


def test_a_failed_delete_keeps_the_person_and_says_why(page_as, expect):
    """The server refuses (here: Blair took Lena over meanwhile, so she is not Avery's to delete any more)."""
    p, pg = page_as("/bd/contacts.html?company=16", AVERY)
    pg.evaluate("() => BDApi.patch('/api/bd/contacts/27', {owner_id: 2})")
    trash(pg, 27).click()
    pg.locator(".dialog.is-open").get_by_role("button", name="Delete for good").click()
    expect(toasts(pg)).to_contain_text("You can delete only your own contacts.")
    expect(acct(pg, 16).locator('.ct-person[data-contact="27"]')).to_have_count(1)
    assert api(pg, "/api/bd/contacts/27")["contact"]["name"] == "Lena Ortiz"
    p.errors.clear()                 # the refused DELETE is the console's one 403, on purpose


def test_make_maintenance_account_then_undo(page_as, expect):
    """Prairie Ridge Builders LLC: Dana moves; her open follow-up 302 comes off Avery's list (snoozed),
    nothing is pinned (her last follow-up was Nov 2). Undo puts the account and the call back."""
    _, pg = page_as("/bd/contacts.html", AVERY)
    acct(pg, 10).locator("[data-more]").click()
    pg.locator('.menu [data-act="to-maintenance"]').click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg.locator(".dialog-title")).to_have_text("Make Prairie Ridge Builders LLC a maintenance account?")
    expect(dlg.locator(".dialog-text")).to_have_text("1 person moves to the Maintenance tab.")
    dlg.get_by_role("button", name="Make maintenance account").click()
    expect(toasts(pg)).to_contain_text("Prairie Ridge Builders LLC is a maintenance account. 1 call came off this week's list.")
    expect(accounts(pg)).to_have_count(7)
    expect(pg.locator("#ct-tab-maintenance")).to_have_text(re.compile(r"Maintenance\s*2"))
    expect(page_undo(pg)).to_be_focused()
    week = api(pg, "/api/bd/week")["week"]
    assert [t["status"] for t in week["tasks"] if t["id"] == 302] == ["snoozed"]
    toasts(pg).get_by_role("button", name="Undo").click()
    expect(toasts(pg)).to_contain_text("Put back: Prairie Ridge Builders LLC is on the BD tab again.")
    expect(pg.locator("#ct-moved")).to_be_hidden()           # one Undo used: the page's goes too
    expect(accounts(pg)).to_have_count(8)
    expect(pg.locator("#ct-tab-maintenance")).to_have_text(re.compile(r"Maintenance\s*1"))
    week = api(pg, "/api/bd/week")["week"]
    assert [t["status"] for t in week["tasks"] if t["id"] == 302] == ["open"]


def page_undo(pg):
    return pg.locator("#ct-moved").get_by_role("button", name=re.compile(r"^Undo"))


def test_the_page_keeps_its_own_undo_for_as_long_as_the_server_allows_one(page_as, expect):
    """WCAG 2.2.1. The toast's Undo goes in 10 seconds, too soon to reach from the keyboard, so the page
    keeps an Undo of its own under the tabs, focused after the move, and says that it is there. It
    stays when the toast goes and leaves when the server's two minutes are up."""
    _, pg = page_as("/bd/contacts.html", EMERY)
    pg.clock.install()
    acct(pg, 14).locator("[data-more]").focus()
    pg.keyboard.press("Enter")
    pg.keyboard.press("Enter")
    pg.locator(".dialog.is-open").get_by_role("button", name="Make maintenance account").focus()
    pg.keyboard.press("Enter")
    line = pg.locator("#ct-moved")
    expect(line).to_contain_text("Cedar Creek Concrete is a maintenance account.")
    expect(page_undo(pg)).to_be_focused()
    expect(page_undo(pg)).to_have_accessible_name("Undo making Cedar Creek Concrete a maintenance account")
    expect(pg.locator("#bd-live")).to_have_text("Cedar Creek Concrete is a maintenance account. Undo is available.")
    pg.clock.fast_forward(11000)
    expect(toasts(pg).locator(".toast")).to_have_count(0)
    expect(line).to_be_visible()
    pg.clock.fast_forward(108000)                              # 119 s after the move: still offered
    expect(line).to_be_visible()
    pg.clock.fast_forward(2000)
    expect(line).to_be_hidden()
    expect(pg.locator("#ct-tab-bd")).to_be_focused(), "focus never drops to the page when the line goes"


def test_the_pages_undo_works_from_the_keyboard(page_as, expect):
    """Make Cedar Creek Concrete a maintenance account, then Enter on the page's Undo puts it back."""
    _, pg = page_as("/bd/contacts.html", AVERY)
    acct(pg, 14).locator("[data-more]").click()
    pg.locator('.menu [data-act="to-maintenance"]').click()
    pg.locator(".dialog.is-open").get_by_role("button", name="Make maintenance account").click()
    expect(page_undo(pg)).to_be_focused()
    expect(toasts(pg).get_by_role("button", name="Undo")).to_have_count(1)
    pg.keyboard.press("Enter")
    expect(toasts(pg)).to_contain_text("Put back: Cedar Creek Concrete is on the BD tab again.")
    expect(acct(pg, 14)).to_have_count(1)
    expect(pg.locator("#ct-moved")).to_be_hidden()
    expect(pg.locator("#ct-tab-bd")).to_be_focused()
    # One Undo used: the move's toast goes too, so its Undo cannot be pressed a second time.
    expect(toasts(pg).get_by_role("button", name="Undo")).to_have_count(0)
    expect(toasts(pg)).not_to_contain_text("Cedar Creek Concrete is a maintenance account.")


def test_a_move_during_a_search_follows_the_company_to_its_tab(page_as, expect):
    """"prairie ridge" finds both Prairie Ridge accounts on the BD tab. Once Prairie Ridge Builders LLC
    is a maintenance account, the search says 1 account here and 1 more on the Maintenance tab, where
    the LLC now is."""
    _, pg = page_as("/bd/contacts.html", AVERY)
    search(pg, "prairie ridge")
    expect(pg.locator("#ct-count")).to_contain_text("2 accounts match.")
    acct(pg, 10).locator("[data-more]").click()
    pg.locator('.menu [data-act="to-maintenance"]').click()
    pg.locator(".dialog.is-open").get_by_role("button", name="Make maintenance account").click()
    expect(toasts(pg)).to_contain_text("Prairie Ridge Builders LLC is a maintenance account.")
    expect(pg.locator("#ct-count")).to_contain_text("1 account matches. 1 more on the Maintenance tab.")
    assert names(pg) == ["Prairie Ridge Builders, Inc."]
    pg.locator("#ct-count").get_by_role("button", name="1 more on the Maintenance tab.").click()
    assert names(pg) == ["Prairie Ridge Builders LLC"]


def test_the_undo_is_offered_even_when_the_list_then_fails_to_load(page_as, expect):
    """The move is made by the time the list is asked for again: a failed reload must not swallow
    its Undo (nor raise an unhandled error)."""
    _, pg = page_as("/bd/contacts.html", AVERY)
    lists = re.compile(r"/api/bd/contacts/accounts\?category=")
    acct(pg, 10).locator("[data-more]").click()
    pg.locator('.menu [data-act="to-maintenance"]').click()
    pg.route(lists, lambda r: r.fulfill(status=500, content_type="application/json",
                                        body='{"ok": false, "error": {"code": "server_error", "message": "No."}}'))
    pg.locator(".dialog.is-open").get_by_role("button", name="Make maintenance account").click()
    expect(toasts(pg)).to_contain_text("Prairie Ridge Builders LLC is a maintenance account.")
    pg.unroute(lists)
    toasts(pg).get_by_role("button", name="Undo").click()
    expect(toasts(pg)).to_contain_text("Put back: Prairie Ridge Builders LLC is on the BD tab again.")
    expect(accounts(pg)).to_have_count(8)


def test_cancel_changes_nothing(page_as, expect):
    p, pg = page_as("/bd/contacts.html", EMERY)
    acct(pg, 16).locator("[data-more]").click()
    pg.locator('.menu [data-act="to-maintenance"]').click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg.locator(".dialog-title")).to_have_text("Make Bluestem Logistics a maintenance account?")
    expect(dlg.locator(".dialog-text")).to_have_text("3 people move to the Maintenance tab.")
    dlg.get_by_role("button", name="Cancel").click()
    expect(pg.locator(".dialog.is-open")).to_have_count(0)
    expect(acct(pg, 16).locator("[data-more]")).to_be_focused()
    assert not [r for r in p.requests if r.startswith("POST ")]


def test_a_manager_moves_a_company_back_to_bd(page_as, expect):
    _, pg = page_as("/bd/contacts.html?tab=maintenance", DEVON)
    expect(pg.locator("#ct-tab-maintenance")).to_have_attribute("aria-selected", "true")
    acct(pg, 17).locator("[data-more]").click()
    pg.locator('.menu [data-act="to-bd"]').click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg.locator(".dialog-title")).to_have_text("Move Kaw Valley Cold Storage back to BD?")
    expect(dlg.locator(".dialog-text")).to_have_text("2 people move to the BD tab.")
    dlg.get_by_role("button", name="Move back to BD").click()
    expect(toasts(pg)).to_contain_text("Kaw Valley Cold Storage is back on the BD tab.")
    expect(pg.locator("#ct-list .empty")).to_contain_text("No maintenance accounts yet.")
    expect(pg.locator("#ct-tab-bd")).to_have_text(re.compile(r"BD accounts\s*9"))


def test_a_due_follow_up_is_said_to_come_up_on_a_friday_list(page_as, expect):
    """Hanz, 2026-12-02 (#859): Bluestem Logistics made a maintenance account. Sam Achebe (Blair's) was
    never followed up, so he is due; Lena's email was Oct 28, and Ines is the manager's, who has no
    weekly list. Nothing is pinned to this week any more: the page says his follow-up will come up on
    a Friday list."""
    _, pg = page_as("/bd/contacts.html", AVERY)
    acct(pg, 16).locator("[data-more]").click()
    pg.locator('.menu [data-act="to-maintenance"]').click()
    pg.locator(".dialog.is-open").get_by_role("button", name="Make maintenance account").click()
    said = "Bluestem Logistics is a maintenance account. 1 follow-up is due and will come up on a Friday list."
    expect(toasts(pg)).to_contain_text(said)
    expect(pg.locator("#ct-moved")).to_contain_text(said)
    expect(pg.locator("#bd-live")).to_have_text(said + " Undo is available.")
    expect(toasts(pg)).not_to_contain_text("pinned")
    expect(pg.locator("#ct-moved")).not_to_contain_text("pinned")


def test_move_back_to_bd_says_which_follow_up_came_off_and_undo_puts_it_back(page_as, expect):
    """Q3 both ways. Kaw Valley Cold Storage back to BD: Hal's open maintenance follow-up 301 on Avery's
    list comes off (snoozed), and the toast calls it a maintenance follow-up, not a BD call. Undo puts
    the company on the Maintenance tab again, Nora's "Due now" and Hal's follow-up with it."""
    _, pg = page_as("/bd/contacts.html?tab=maintenance", DEVON)
    acct(pg, 17).locator("[data-more]").click()
    pg.locator('.menu [data-act="to-bd"]').click()
    pg.locator(".dialog.is-open").get_by_role("button", name="Move back to BD").click()
    expect(toasts(pg)).to_contain_text(
        "Kaw Valley Cold Storage is back on the BD tab. 1 maintenance follow-up came off this week's list.")
    week = api(pg, "/api/bd/week?owner=1")["week"]
    assert [t["status"] for t in week["tasks"] if t["id"] == 301] == ["snoozed"]
    toasts(pg).get_by_role("button", name="Undo").click()
    expect(toasts(pg)).to_contain_text("Put back: Kaw Valley Cold Storage is on the Maintenance tab again.")
    expect(pg.locator("#ct-tab-maintenance")).to_have_attribute("aria-selected", "true")
    expect(accounts(pg)).to_have_count(1)
    expect(acct(pg, 17).locator(".ct-flags")).to_contain_text("Due now")
    expect(pg.locator("#ct-tab-bd")).to_have_text(re.compile(r"BD accounts\s*8"))
    week = api(pg, "/api/bd/week?owner=1")["week"]
    assert [t["status"] for t in week["tasks"] if t["id"] == 301] == ["open"]


def test_the_whole_move_works_from_the_keyboard(page_as, expect):
    """Tab from the row's star (#860, at the row's left) past the row to its "..." button, Enter opens the
    menu on its item, Enter asks, Escape cancels and puts focus back on the row's button; then Space,
    Enter and Enter make the move."""
    p, pg = page_as("/bd/contacts.html", EMERY)
    more = acct(pg, 14).locator("[data-more]")
    acct(pg, 14).locator('[data-act="star"]').focus()
    pg.keyboard.press("Tab")
    expect(acct(pg, 14).locator(".ct-acct-toggle")).to_be_focused()
    pg.keyboard.press("Tab")
    expect(more).to_be_focused()
    pg.keyboard.press("Enter")
    expect(pg.locator('.menu [data-act="to-maintenance"]')).to_be_focused()
    pg.keyboard.press("Enter")
    dlg = pg.locator(".dialog.is-open")
    expect(dlg.locator(".dialog-title")).to_have_text("Make Cedar Creek Concrete a maintenance account?")
    expect(dlg.locator(".dialog-text")).to_have_text("1 person moves to the Maintenance tab.")
    pg.keyboard.press("Escape")
    expect(pg.locator(".dialog.is-open")).to_have_count(0)
    expect(more).to_be_focused()
    assert not [r for r in p.requests if r.startswith("POST ")]
    pg.keyboard.press(" ")
    expect(pg.locator('.menu [data-act="to-maintenance"]')).to_be_focused()
    pg.keyboard.press("Enter")
    expect(pg.locator(".dialog.is-open .dialog-title")).to_have_text("Make Cedar Creek Concrete a maintenance account?")
    pg.locator(".dialog.is-open").get_by_role("button", name="Make maintenance account").focus()
    pg.keyboard.press("Enter")
    expect(toasts(pg)).to_contain_text("Cedar Creek Concrete is a maintenance account.")
    expect(pg.locator("#ct-tab-maintenance")).to_have_text(re.compile(r"Maintenance\s*2"))
    expect(acct(pg, 14)).to_have_count(0)


# ── the start week (#866) ─────────────────────────────────────────────────────────────────────────
START_FLAG = ".ct-flags .ct-start"


def start_week_box(pg):
    return pg.locator(".dialog.is-open")


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_the_owner_sets_the_first_follow_up_week_and_the_row_says_so(page_as, expect, viewport):
    """Avery sets Kaw Valley Cold Storage's start week by a Wednesday, Dec 16: the server keeps its
    Monday, Dec 14. Until then nobody there is due, so "Due now" goes and Hal's open follow-up 301 comes
    off this week's list; the row says "First follow-up: week of Dec 14"; so does Nora's contact page."""
    _, pg = page_as("/bd/contacts.html?tab=maintenance", AVERY, viewport)
    expect(acct(pg, 17).locator(".ct-flags")).to_contain_text("Due now")
    expect(acct(pg, 17).locator(START_FLAG)).to_have_count(0)
    acct(pg, 17).locator("[data-more]").click()
    pg.locator('.menu [data-act="start-week"]').click()
    box = start_week_box(pg)
    expect(box.locator(".dialog-title")).to_have_text("First follow-up for Kaw Valley Cold Storage")
    expect(box.locator("#ct-sw-date")).to_be_focused()
    expect(box.locator("#ct-sw-date")).to_have_value("2026-11-09")          # next Monday to start from
    expect(box.get_by_role("button", name="Clear start week")).to_have_count(0)
    assert sideways(pg) <= 1
    box.locator("#ct-sw-date").fill("2026-12-16")
    box.get_by_role("button", name="Save").click()
    said = "Kaw Valley Cold Storage's first follow-up comes up the week of Dec 14. 1 follow-up came off the list."
    expect(toasts(pg)).to_contain_text(said)
    expect(pg.locator("#bd-live")).to_have_text(said)
    expect(acct(pg, 17).locator(START_FLAG)).to_have_text("First follow-up: week of Dec 14")
    expect(acct(pg, 17).locator(".ct-flags")).not_to_contain_text("Due now")
    expect(acct(pg, 17).locator(".ct-acct-toggle")).to_be_focused()
    week = api(pg, "/api/bd/week?owner=1")["week"]
    assert [t["status"] for t in week["tasks"] if t["id"] == 301] == ["snoozed"]
    assert sideways(pg) <= 1
    _, nora = page_as("/bd/contact.html?id=31", AVERY, viewport, wait="#cd-cadence")
    expect(nora.locator("#cd-cadence p.cd-cad-line")).to_have_text("First follow-up: week of Dec 14.")


def test_clearing_the_start_week_brings_due_now_back_and_cancel_changes_nothing(env, page_as, expect):
    run_sql(env[1], "update companies set start_week = '2026-12-07' where id = 17")
    _, pg = page_as("/bd/contacts.html?tab=maintenance", EMERY)
    expect(acct(pg, 17).locator(START_FLAG)).to_have_text("First follow-up: week of Dec 7")
    acct(pg, 17).locator("[data-more]").click()
    expect(pg.locator('.menu [data-act="start-week"]')).to_have_text("Change first follow-up week")
    pg.locator('.menu [data-act="start-week"]').click()
    box = start_week_box(pg)
    expect(box.locator("#ct-sw-date")).to_have_value("2026-12-07")
    box.get_by_role("button", name="Cancel").click()
    expect(box).to_have_count(0)
    expect(acct(pg, 17).locator("[data-more]")).to_be_focused()
    assert run_sql(env[1], "select start_week::text as w from companies where id = 17") == [{"w": "2026-12-07"}]
    acct(pg, 17).locator("[data-more]").click()
    pg.locator('.menu [data-act="start-week"]').click()
    start_week_box(pg).get_by_role("button", name="Clear start week").click()
    expect(toasts(pg)).to_contain_text("Kaw Valley Cold Storage has no start week now. Its follow-ups come due as usual.")
    expect(acct(pg, 17).locator(START_FLAG)).to_have_count(0)
    expect(acct(pg, 17).locator(".ct-flags")).to_contain_text("Due now")


def test_a_start_week_that_has_come_shows_nothing(env, page_as, expect):
    run_sql(env[1], "update companies set start_week = '2026-11-02' where id = 17")
    _, pg = page_as("/bd/contacts.html?tab=maintenance", AVERY)
    expect(acct(pg, 17).locator(".ct-flags")).to_contain_text("Due now")
    expect(acct(pg, 17).locator(START_FLAG)).to_have_count(0)


@pytest.mark.parametrize("who, acts", [(EMERY, ["start-week", "to-bd"]), (FRANKIE, ["start-week", "to-bd"]),
                                       (DEVON, ["to-bd"])], ids=["admin", "super admin", "manager"])
def test_only_the_owner_and_the_bd_admins_get_the_start_week_item(page_as, who, acts):
    _, pg = page_as("/bd/contacts.html?tab=maintenance", who)
    acct(pg, 17).locator("[data-more]").click()
    assert menu_acts(pg) == acts


def test_the_assistant_has_no_menu_and_a_right_click_is_the_browsers(page_as, expect):
    """Q5: never the assistant. No "..." on any row, and a right-click opens no BD menu."""
    _, pg = page_as("/bd/contacts.html", CASEY)
    assert pg.locator("#ct-list [data-more]").count() == 0
    acct(pg, 10).locator(".ct-acct-name").click(button="right")
    pg.wait_for_timeout(200)
    assert pg.locator(".menu").count() == 0


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_the_assistant_who_opens_bd_lands_on_contacts_her_bd_home(page_as, expect, viewport):
    """Her BD home (spec #802, role home): /bd/ sends her to Contacts, which is the lit section, and her
    sidebar is BD's rail for her: Contacts, Add contact, Potential BD Contacts (no This Week, no Admin;
    she reaches Admin's unknown calls from the Attach links on Contacts)."""
    p, pg = page_as("/bd/", CASEY, viewport)
    assert re.search(r"/bd/contacts\.html(\?[^#]*)?$", pg.url), pg.url
    expect(pg.locator("main h1")).to_have_text("Contacts")
    expect(accounts(pg)).to_have_count(8)
    pg.locator("#tw-bd-sections a").first.wait_for(state="attached", timeout=15000)
    hrefs = pg.locator("#tw-bd-sections a").evaluate_all("els => els.map(e => e.getAttribute('href'))")
    assert hrefs == ["/bd/contacts.html", "/bd/add.html", "/bd/review.html"], hrefs
    expect(pg.locator('#tw-bd-sections a[aria-current="page"]')).to_have_attribute("href", "/bd/contacts.html")
    # the redirect can land while /bd/ is still loading; the browser then cancels the rest of that load
    p.errors[:] = [e for e in p.errors if e != "failed /bd/"]


# ── the import and the unknown calls, back on Contacts as BD had them ─────────────────────────────
def test_a_salesperson_imports_a_workbook_from_contacts(page_as, expect, tmp_path):
    """No menu for them (Past imports are on Admin, which is not theirs): Import goes to the file."""
    csv = tmp_path / "made up contacts.csv"
    csv.write_text(CSV, encoding="utf-8")
    _, pg = page_as("/bd/contacts.html", AVERY)
    expect(pg.locator("#ct-import")).to_be_visible()
    # no menu, so no "Import, collapsed": the button opens the file picker
    assert pg.locator("#ct-import").evaluate("e => [e.hasAttribute('aria-haspopup'), e.hasAttribute('aria-expanded')]") == [
        False, False]
    with pg.expect_file_chooser() as chooser:
        pg.locator("#ct-import").click()
    chooser.value.set_files(str(csv))
    dlg = pg.locator(".dialog.is-open")
    expect(dlg).to_contain_text("1 contact read, 0 possible duplicates.")
    expect(dlg).to_contain_text("This was a test run. Nothing has been imported yet.")
    assert api(pg, "/api/bd/contacts?q=Rae%20Lindgren")["total"] == 0, "a test run adds no one"
    dlg.get_by_role("button", name="Import now").click()
    expect(toasts(pg)).to_contain_text("Imported: 1 added, 0 updated.")
    expect(pg.locator(".dialog.is-open")).to_have_count(0)
    expect(accounts(pg)).to_have_count(9)
    assert "Tallgrass Dental" in names(pg)
    expect(pg.locator("#ct-import")).to_be_focused()


def test_the_import_menu_lists_upload_and_past_imports(page_as, expect):
    _, pg = page_as("/bd/contacts.html", CASEY)
    expect(pg.locator("#ct-import")).to_have_attribute("aria-haspopup", "menu")
    expect(pg.locator("#ct-import")).to_have_attribute("aria-expanded", "false")
    pg.locator("#ct-import").click()
    assert menu_acts(pg) == ["import-file", "imports"]
    menu = pg.locator(".menu")
    expect(menu.locator('[data-act="import-file"]')).to_contain_text("Upload a workbook")
    expect(menu.locator('[data-act="imports"]')).to_contain_text("Last one Thu, Oct 1")
    expect(menu.locator('[data-act="imports"]')).to_have_attribute("href", "/bd/admin.html#ad-s-imports")
    pg.keyboard.press("Escape")
    expect(pg.locator(".menu")).to_have_count(0)


def test_to_tidy_has_only_the_unknown_calls_card(page_as, expect):
    """No To confirm card (#855) and no Duplicates card (Hanz, 2026-12-02): this replaces #811's test of
    the Duplicates card and the "Same account?" notes it opened. The Needs confirming filter stays."""
    p, pg = page_as("/bd/contacts.html", CASEY)
    expect(pg.locator("#ct-tidy")).to_be_visible()
    expect(pg.locator("[data-tidy]")).to_have_count(1)
    expect(pg.locator('[data-tidy="unknown"] .ct-tidy-n')).to_have_text("1")
    assert pg.locator("#ct-dupes").count() == 0
    assert not any("/api/bd/contacts/accounts/duplicates" in r for r in p.requests), p.requests
    pg.locator('#ct-chips [data-chip="confirm"]').click()          # the filter still finds them
    expect(accounts(pg)).to_have_count(7)                          # every BD account but Dana's


@pytest.mark.parametrize("email", [CASEY, EMERY, FRANKIE], ids=["assistant", "admin", "super_admin"])
def test_the_old_possible_duplicates_link_is_the_whole_list(page_as, expect, email):
    """?filter=dupes opened #811's likely duplicate accounts; the view is gone (2026-12-02), so the link
    shows every BD account under All, with no "Same account?" note and no request for the pairs."""
    p, pg = page_as("/bd/contacts.html?filter=dupes", email)
    expect(accounts(pg)).to_have_count(8)
    expect(pg.locator('#ct-chips [data-chip="all"]')).to_have_attribute("aria-pressed", "true")
    assert pg.locator("#ct-chips [data-chip=\"dupes\"]").count() == 0
    assert pg.get_by_text("Same company?").count() == 0
    assert not any("/api/bd/contacts/accounts/duplicates" in r for r in p.requests), p.requests


def test_the_unknown_call_card_opens_its_calls_with_attach_and_dismiss(page_as, expect):
    _, pg = page_as("/bd/contacts.html", CASEY)
    card = pg.locator('[data-tidy="unknown"]')
    card.click()
    expect(card).to_have_attribute("aria-expanded", "true")
    panel = pg.locator("#ct-unknown")
    expect(panel).to_be_visible()
    expect(panel).to_contain_text("913-555-0199 called us Tue, Nov 3, 4:42 PM")
    expect(panel).to_contain_text("“Caller asked about a quote for a shop floor.” · 2 min")
    attach = panel.get_by_role("link", name=re.compile("Attach to a contact"))
    expect(attach).to_have_attribute("href", "/bd/admin.html#ad-s-phone")
    panel.get_by_role("button", name=re.compile("Not a contact")).click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg).to_contain_text("The call from 913-555-0199 on Tue, Nov 3, 4:42 PM leaves this list for good.")
    dlg.get_by_role("button", name="Dismiss call").click()
    expect(toasts(pg)).to_contain_text("Call dismissed.")
    # The unknown calls are To tidy's one card since the Duplicates card went (2026-12-02): with none
    # left there is nothing to tidy, and focus goes to the section's heading.
    expect(pg.locator("#ct-tidy-cards")).to_have_text("Nothing to tidy. Nice.")
    expect(pg.locator("#ct-tidy-h")).to_be_focused()
    items = api(pg, "/api/bd/admin/unmatched-calls?status=all")["items"]
    assert [(c["id"], c["status"]) for c in items] == [(801, "dismissed")]


def test_to_tidy_shows_the_newest_three_calls_and_sends_the_rest_to_admin(env, page_as, expect):
    """BD's rule: three calls here, newest first; "See all 4 in Admin" for the rest."""
    _base, url, _b = env
    _, pg = page_as("/bd/contacts.html", EMERY, wait=None)
    for i, at in enumerate(("2026-11-02 15:00:00", "2026-11-04 14:00:00", "2026-11-01 15:00:00"), start=1):
        run_sql(url, "insert into unmatched_calls (provider, kind, direction, from_e164, occurred_at, duration_s, status)"
                     " values ('quo', 'call', 'in', %s, %s, 30, 'open')", ("+1913555015%d" % i, at + "+00:00"))
    pg.reload()
    card = pg.locator('[data-tidy="unknown"]')
    expect(card.locator(".ct-tidy-n")).to_have_text("4")
    card.click()
    calls = pg.locator("#ct-unknown .ct-call .ct-call-tel")
    expect(calls).to_have_text(["913-555-0152", "913-555-0199", "913-555-0151"])
    more = pg.locator("#ct-unknown").get_by_role("link", name=re.compile("See all 4 in Admin"))
    expect(more).to_have_attribute("href", "/bd/admin.html#ad-s-phone")


def test_attach_to_a_contact_lands_on_admins_unknown_calls(page_as, expect):
    """The assistant's way to her unknown calls now that Admin is not in her sidebar (#810)."""
    _, pg = page_as("/bd/contacts.html", CASEY)
    pg.locator('[data-tidy="unknown"]').click()
    pg.locator("#ct-unknown").get_by_role("link", name=re.compile("Attach to a contact")).click()
    pg.wait_for_url(re.compile(r".*/bd/admin\.html#ad-s-phone$"))
    expect(pg.locator("#ad-s-phone .ad-call")).to_have_count(1)
    expect(pg.locator("#ad-s-phone")).to_be_in_viewport()


# ── the cadence pill on a person (BD's "cadence pills on the rows", on the account's people) ──────
def test_a_person_carries_one_cadence_pill_and_only_when_it_says_something(page_as, expect):
    """Lena: an active override ("Monthly until Dec 31"); Nora: a due follow-up ("Due now"); Ines, Sam
    and Hal: none. One cadence pill at most per person."""
    _, pg = page_as("/bd/contacts.html?company=16", CASEY, wait='.ct-acct.is-open[data-acct="16"]')
    statuses = {int(pid): " ".join(t.split()) for pid, t in zip(
        acct(pg, 16).locator(".ct-person").evaluate_all("els => els.map(e => e.dataset.contact)"),
        acct(pg, 16).locator(".ct-p-status").all_inner_texts())}
    assert statuses == {29: "", 27: "Key account Monthly until Dec 31", 28: ""}
    _, pg = page_as("/bd/contacts.html?company=17", CASEY, wait='.ct-acct.is-open[data-acct="17"]')
    statuses = [" ".join(t.split()) for t in acct(pg, 17).locator(".ct-p-status").all_inner_texts()]
    assert statuses == ["Maintenance", "Maintenance Due now"]


def test_a_cadence_change_on_the_contact_shows_on_its_row(page_as, expect):
    """Clearing Lena's override takes her pill off; an email logged for Nora (a follow-up) takes her
    Due now off."""
    _, pg = page_as("/bd/contacts.html", AVERY)
    pg.evaluate("""() => BDApi.patch("/api/bd/contacts/27", { cadence_override: null })""")
    pg.evaluate("""() => BDApi.post("/api/bd/contacts/31/interactions", { kind: "email", summary: "Sent the price sheet." })""")
    pg.goto(pg.url.split("/bd/")[0] + "/bd/contacts.html?company=16")
    acct(pg, 16).locator(".ct-person").first.wait_for(timeout=15000)
    expect(acct(pg, 16).locator('.ct-person[data-contact="27"] .ct-p-status')).to_have_text("Key account")
    pg.goto(pg.url.split("/bd/")[0] + "/bd/contacts.html?company=17")
    acct(pg, 17).locator(".ct-person").first.wait_for(timeout=15000)
    expect(acct(pg, 17).locator('.ct-person[data-contact="31"] .ct-p-status')).to_have_text("Maintenance")
    # Nothing left to flag at that company (no "to confirm" either, since 2026-12-02): no flags at all
    expect(acct(pg, 17).locator(".ct-flags")).to_have_count(0)


# ── Add a contact (the second half of BD's test_e2e_contacts) ─────────────────────────────────────
# #808 moved Add contact and its own tests (test_bd_e2e_contact: the type-ahead, the duplicate warning,
# a phone already on a contact, a new company, what is missing, the assistant, the manager). These are
# the rest of BD's, on the seed: Bluestem Logistics has Lena, Sam and Ines; Dana's phone is
# 913-555-0101 (Prairie Ridge Builders LLC). The page's own link back is Contacts again (#810).
def open_add(page_as, email, path="/bd/add.html"):
    return page_as(path, email, wait="#add-form")


def pick_bluestem(pg, expect):
    pg.fill("#add-company", "Blue")
    opt = pg.locator("#add-company-list .add-option", has_text="Bluestem Logistics").first
    expect(opt).to_be_visible()
    opt.click()
    expect(pg.locator("#add-company")).to_have_value("Bluestem Logistics")
    expect(pg.locator("#add-company-check")).to_be_visible()


def added(pg, name):
    found = api(pg, "/api/bd/contacts?q=" + name.replace(" ", "%20"))
    assert found["total"] == 1, found
    return api(pg, "/api/bd/contacts/%d" % found["items"][0]["id"])["contact"]


def test_the_assistant_adds_someone_new_at_a_company_with_people(page_as, expect):
    _, pg = open_add(page_as, CASEY)
    expect(pg.locator(".add-back")).to_have_attribute("href", "/bd/contacts.html")
    pick_bluestem(pg, expect)
    dupe = pg.locator("#add-dupe")
    expect(dupe).to_contain_text("Lena Ortiz, Sam Achebe and Ines Varga already work at Bluestem Logistics. "
                                 "Is this person someone new?")
    expect(dupe.locator('[data-dup="new"]')).to_have_attribute("aria-checked", "true")
    pg.fill("#add-name", "Mia Thornton")
    expect(dupe).to_contain_text("Is Mia someone new?")
    pg.fill("#add-phone", "913-555-0182")
    expect(pg.locator("#add-city")).to_have_value("Lenexa")       # the company's city
    expect(pg.locator("#add-pills")).to_contain_text("Owner Avery Quill")
    # The Needs confirming switch starts on, but the summary wears no "Needs confirming" pill (Hanz,
    # 2026-12-02): the switch's own label says it.
    expect(pg.locator("#add-confirm")).to_have_attribute("aria-checked", "true")
    expect(pg.locator("#add-pills")).not_to_contain_text("Needs confirming")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Mia Thornton added.")
    assert added(pg, "Mia")["duplicate_of"] is None, "Yes, someone new clears a same-company flag for the assistant"
    # the form is ready for the next person at the same company
    expect(pg.locator("#add-name")).to_have_value("")
    expect(pg.locator("#add-name")).to_be_focused()
    expect(pg.locator("#add-company")).to_have_value("Bluestem Logistics")
    expect(dupe).to_contain_text("Mia Thornton")


def test_maybe_keeps_the_flag(page_as, expect):
    """Maybe keeps the server's flag (the contact page's notice shows it). Add contact shows no "Possible
    duplicate" pill for it any more (Hanz, 2026-12-02)."""
    _, pg = open_add(page_as, CASEY)
    pick_bluestem(pg, expect)
    pg.click('#add-dupe [data-dup="same"]')
    expect(pg.locator('#add-dupe [data-dup="same"]')).to_have_attribute("aria-checked", "true")
    expect(pg.locator("#add-pills")).not_to_contain_text("Possible duplicate")
    pg.fill("#add-name", "Mia Thornton")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Mia Thornton added.")
    assert added(pg, "Mia")["duplicate_of"] is not None


def test_a_number_from_another_country_saves_with_its_country_code(page_as, expect):
    """Hanz, 2026-12-01: "+ country code". The number without its + is still turned away."""
    _, pg = open_add(page_as, CASEY)
    pg.fill("#add-company", "Brightwater Cider House")
    pg.fill("#add-name", "Thaddeus Calloway")
    pg.fill("#add-phone", "020 7946 0958")
    pg.locator("#add-email").focus()
    expect(pg.locator("#add-phone-err")).to_contain_text("pick the number's country")
    pg.fill("#add-phone", "+44 20 7946 0958")
    pg.locator("#add-email").focus()
    expect(pg.locator("#add-phone-err")).to_have_text("")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Thaddeus Calloway added.")
    assert added(pg, "Thaddeus")["phone_e164"] == "+442079460958"


def test_a_picked_country_turns_a_local_number_into_its_international_one(page_as, expect):
    """Hanz, 2026-12-01: pick the country, type the number the local way."""
    _, pg = open_add(page_as, CASEY)
    expect(pg.locator("#add-phone-cc")).to_have_value("US")         # the default, as before
    pg.fill("#add-company", "Brightwater Cider House")
    pg.fill("#add-name", "Odile Fairbanks")
    pg.select_option("#add-phone-cc", "GB")
    pg.fill("#add-phone", "020 7946 0958")
    pg.locator("#add-email").focus()
    expect(pg.locator("#add-phone-err")).to_have_text("")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Odile Fairbanks added.")
    c = added(pg, "Odile")
    assert (c["phone"], c["phone_e164"]) == ("+44 20 7946 0958", "+442079460958")


def test_a_plus_one_number_keeps_a_picked_plus_one_country(page_as, expect):
    _, pg = open_add(page_as, CASEY)
    pg.select_option("#add-phone-cc", "CA")
    pg.fill("#add-phone", "+1 613 555 0142")
    pg.locator("#add-email").focus()
    expect(pg.locator("#add-phone-cc")).to_have_value("CA")


def test_typing_a_plus_number_shows_its_country(page_as, expect):
    _, pg = open_add(page_as, CASEY)
    pg.fill("#add-phone", "+44 20 7946 0958")
    pg.locator("#add-email").focus()
    expect(pg.locator("#add-phone-cc")).to_have_value("GB")


def test_a_known_phone_keeps_the_flag_whatever_the_choice(page_as, expect):
    """BD's 09 M7: the choice only answers the company question; a same phone is always kept."""
    _, pg = open_add(page_as, CASEY)
    pick_bluestem(pg, expect)
    pg.fill("#add-name", "Mia Thornton")
    pg.fill("#add-phone", "913.555.0101")                   # Dana Whitlow's, at another company
    pg.locator("#add-email").focus()
    expect(pg.locator("#add-phone-match")).to_contain_text("This phone belongs to Dana Whitlow.")
    expect(pg.locator('#add-dupe [data-dup="new"]')).to_have_attribute("aria-checked", "true")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Mia Thornton added.")
    assert added(pg, "Mia")["duplicate_of"]["contact_id"] == 21


def test_stage_set_under_change_lands_on_the_contact(page_as, expect):
    _, pg = open_add(page_as, CASEY)
    pg.fill("#add-company", "Brightwater Cider House")
    pg.locator("#add-name").focus()                  # leaving the box: a new company
    expect(pg.locator("#add-company-hint")).to_have_text("New company")
    expect(pg.locator("#add-dupe")).to_be_hidden()
    pg.fill("#add-name", "Eli Marchetti")
    pg.click('[data-act="defaults"]')
    expect(pg.locator("#add-more")).to_be_visible()
    pg.select_option("#add-stage", "Met")
    expect(pg.locator("#add-pills")).to_contain_text("Met")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Eli Marchetti added.")
    c = added(pg, "Eli")
    assert c["stage"] == "Met"
    assert c["company"]["name"] == "Brightwater Cider House"


def test_a_bad_phone_is_caught_and_nothing_is_saved(page_as, expect):
    _, pg = open_add(page_as, CASEY)
    pg.fill("#add-phone", "555-01")
    pg.locator("#add-email").focus()
    expect(pg.locator("#add-phone-err")).to_have_text(
        "Enter a 10-digit US number, like 816-555-0142, or pick the number's country")
    pg.fill("#add-company", "Brightwater Cider House")
    pg.fill("#add-name", "Test Person")
    pg.click("#add-submit")
    expect(pg.locator("#add-phone")).to_be_focused()
    assert api(pg, "/api/bd/contacts?q=Test%20Person")["total"] == 0


def test_a_salespersons_add_keeps_the_same_company_flag(page_as, expect):
    """The server flags every same-company add; only the assistant or an admin may clear it."""
    _, pg = open_add(page_as, AVERY)
    pick_bluestem(pg, expect)
    pg.fill("#add-name", "Mia Thornton")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Mia Thornton added.")
    assert added(pg, "Mia")["duplicate_of"] is not None


def test_add_marks_company_as_required(page_as, expect):
    _, pg = open_add(page_as, CASEY)
    assert pg.locator("#add-name").get_attribute("required") is not None
    assert pg.locator("#add-company").get_attribute("aria-required") == "true"


def test_add_someone_here_opens_add_contact_on_that_company(page_as, expect):
    """BD's test_add_opens_with_a_company_from_the_link, from where the link now is: an opened account."""
    _, pg = page_as("/bd/contacts.html?company=16", CASEY, wait='.ct-acct.is-open[data-acct="16"]')
    acct(pg, 16).get_by_role("link", name="Add someone here").click()
    pg.locator("#add-form").wait_for(timeout=15000)
    expect(pg.locator("#add-company")).to_have_value("Bluestem Logistics")
    expect(pg.locator("#add-dupe")).to_contain_text("Lena Ortiz")
    expect(pg.locator("#add-name")).to_be_focused()


def open_more(pg, expect):
    pg.click('[data-act="defaults"]')
    expect(pg.locator("#add-more")).to_be_visible()


def record_posts(pg):
    pg.evaluate("""() => { window.__posts = []; const o = BDApi.post;
        BDApi.post = function (p, b) { window.__posts.push([p, b]); return o.apply(this, arguments); }; }""")


def contact_posts(pg):
    return [b for p, b in pg.evaluate("window.__posts") if p == "/api/bd/contacts"]


def test_a_bd_contact_has_the_cadence_note_and_no_number_a_maintenance_one_has_the_number(page_as, expect):
    """BD (the default): "Follows the BD cadence (quarterly)." and no live-talks field. Maintenance: the
    number field, starting at the maintenance default (3), and no note. Switching swaps them."""
    _, pg = open_add(page_as, CASEY)
    open_more(pg, expect)
    cad = pg.locator('#add-more [data-field="cadence"]')
    expect(cad.locator(".label")).to_have_text("Follow-up cadence")
    note = cad.locator("#add-freq-note")
    expect(note).to_have_text("Follows the BD cadence (quarterly).")
    expect(note).to_be_visible()
    expect(pg.locator("#add-freq")).to_be_hidden()
    pg.select_option("#add-category", "maintenance")
    expect(pg.locator("#add-freq")).to_be_visible()
    expect(pg.locator("#add-freq")).to_have_value("3")
    expect(pg.get_by_label("Live talks a year")).to_be_visible()
    expect(note).to_be_hidden()
    pg.select_option("#add-category", "bd")
    expect(note).to_be_visible()
    expect(pg.locator("#add-freq")).to_be_hidden()


def test_the_note_names_the_current_bd_cadence(page_as, expect):
    p, pg = open_add(page_as, EMERY)
    pg.evaluate("""() => BDApi.put("/api/bd/admin/settings", { bd_cadence: "monthly" })""")
    pg.reload()
    pg.locator("#add-form").wait_for(timeout=15000)
    open_more(pg, expect)
    expect(pg.locator("#add-more").get_by_text("Follows the BD cadence (monthly).", exact=True)).to_be_visible()


def test_switching_the_category_keeps_what_was_typed(page_as, expect):
    _, pg = open_add(page_as, CASEY)
    pick_bluestem(pg, expect)
    pg.fill("#add-name", "Mia Thornton")
    pg.fill("#add-phone", "913-555-0182")
    pg.fill("#add-city", "Lenexa, KS")
    open_more(pg, expect)
    pg.fill("#add-notes", "Met at the trade show.")
    pg.select_option("#add-stage", "Met")
    pg.select_option("#add-category", "maintenance")
    pg.fill("#add-freq", "8")
    pg.select_option("#add-category", "bd")
    pg.select_option("#add-category", "maintenance")
    for sel, want in (("#add-company", "Bluestem Logistics"), ("#add-name", "Mia Thornton"),
                      ("#add-phone", "913-555-0182"), ("#add-city", "Lenexa, KS"),
                      ("#add-notes", "Met at the trade show."), ("#add-stage", "Met"), ("#add-freq", "8")):
        expect(pg.locator(sel)).to_have_value(want)


def test_a_created_bd_contact_follows_the_bd_cadence_and_sends_no_number(page_as, expect):
    """No frequency_per_year is sent for a BD contact (the server refuses one); it is 4 (quarterly)."""
    p, pg = open_add(page_as, AVERY)
    record_posts(pg)
    pg.fill("#add-company", "Brightwater Cider House")
    pg.locator("#add-name").focus()
    pg.fill("#add-name", "Eli Marchetti")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Eli Marchetti added.")
    posts = contact_posts(pg)
    assert len(posts) == 1 and "frequency_per_year" not in posts[0], posts
    assert posts[0]["category"] == "bd"
    c = added(pg, "Eli")
    assert c["category"] == "bd" and c["frequency_per_year"] == 4
    pg.goto("%s/bd/contact.html?id=%d" % (p.base, c["id"]))
    pg.locator("#cd-title").wait_for()
    expect(pg.locator("#cd-cadence p.cd-cad-line")).to_have_text("Follow up quarterly.")


def test_a_created_maintenance_contact_keeps_the_number_typed(page_as, expect):
    p, pg = open_add(page_as, CASEY)
    record_posts(pg)
    pg.fill("#add-company", "Brightwater Cider House")
    pg.locator("#add-name").focus()
    pg.fill("#add-name", "Pat Newcomer")
    open_more(pg, expect)
    pg.select_option("#add-category", "maintenance")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Pat Newcomer added.")
    assert contact_posts(pg)[-1]["frequency_per_year"] == 3
    assert added(pg, "Pat")["frequency_per_year"] == 3
    pg.fill("#add-name", "Quinn Rowe")
    pg.select_option("#add-category", "maintenance")
    pg.fill("#add-freq", "6")
    pg.click("#add-submit")
    expect(toasts(pg)).to_contain_text("Quinn Rowe added.")
    assert contact_posts(pg)[-1]["frequency_per_year"] == 6
    c = added(pg, "Quinn")
    assert (c["category"], c["frequency_per_year"]) == ("maintenance", 6)
    pg.goto("%s/bd/contact.html?id=%d" % (p.base, c["id"]))
    pg.locator("#cd-title").wait_for()
    expect(pg.locator('#cd-cadence [data-act="cadence"]')).to_have_text("Change live talks a year")


# ── each role ─────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email, chips, sorts, add, imp, tidy", [
    (AVERY, ["all", "mine"], ["name", "people"], True, True, False),
    (CASEY, ["all", "mine", "confirm", "never"], ["name", "people", "last"], True, True, True),
    (DEVON, ["all", "mine", "confirm", "never"], ["name", "people", "last"], False, False, False),
    (EMERY, ["all", "mine", "confirm", "never"], ["name", "people", "last"], True, True, True),
    (FRANKIE, ["all", "mine", "confirm", "never"], ["name", "people", "last"], True, True, True),
], ids=["salesperson", "assistant", "manager", "admin", "super_admin"])
def test_each_role_gets_its_chips_sorts_and_buttons(page_as, expect, email, chips, sorts, add, imp, tidy):
    """BD's rules, read from can: a salesperson working their own list gets All and Mine and no "Last
    live talk" sort (BD's no-overdue-pile rule). No Possible duplicates chip for anyone (2026-12-02)."""
    _, pg = page_as("/bd/contacts.html", email)
    assert pg.locator("#ct-chips [data-chip]").evaluate_all("els => els.map(e => e.dataset.chip)") == chips
    assert pg.locator("#ct-sort option").evaluate_all("els => els.map(e => e.value)") == sorts
    for sel, on in (("#ct-add", add), ("#ct-import", imp), ("#ct-tidy", tidy)):
        assert pg.locator(sel).is_visible() is on, sel


def test_mine_and_never_reached_and_the_sorts(page_as, expect):
    _, pg = page_as("/bd/contacts.html", EMERY)
    pg.locator('#ct-chips [data-chip="never"]').click()
    assert names(pg) == ["Bluestem Logistics", "Cedar Creek Concrete", "Cedar Crest Concrete",
                         "Cottonwood Sons Paving Co.", "Osage Plains Brewing", "Prairie Ridge Builders, Inc."]
    pg.locator('#ct-chips [data-chip="all"]').click()
    pg.select_option("#ct-sort", "people")
    assert names(pg)[:2] == ["Bluestem Logistics", "Prairie Ridge Builders, Inc."]
    pg.select_option("#ct-sort", "last")
    assert names(pg)[:2] == ["Prairie Ridge Builders LLC", "Cottonwood & Sons Paving"]
    _, pg = page_as("/bd/contacts.html", AVERY)
    pg.locator('#ct-chips [data-chip="mine"]').click()
    assert names(pg) == ["Bluestem Logistics", "Cedar Creek Concrete", "Cottonwood & Sons Paving",
                         "Prairie Ridge Builders LLC"]


@pytest.mark.parametrize("email", [AVERY, CASEY, DEVON, EMERY], ids=["salesperson", "assistant", "manager", "admin"])
def test_no_link_goes_to_a_bd_page_that_is_not_there(page_as, email):
    """Spec #802, page links, with an account open and the menus open too."""
    _, pg = page_as("/bd/contacts.html?company=16", email, wait='.ct-acct.is-open[data-acct="16"]')
    pg.locator("#tw-bd-sections a").first.wait_for(timeout=15000)
    seen = set(bd_links(pg))
    if pg.locator("#ct-import").is_visible():
        pg.locator("#ct-import").click()
        if pg.locator(".menu").count():
            seen |= set(bd_links(pg))
            pg.keyboard.press("Escape")
    assert "/bd/contact.html" in seen and "/bd/contacts.html" in seen
    assert seen <= MOVED_PAGES, sorted(seen - MOVED_PAGES)


# ── widths ────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", [PHONE, TABLET], ids=["390", "820"])
def test_the_list_stacks_on_a_narrow_screen(page_as, expect, viewport):
    _, pg = page_as("/bd/contacts.html?company=16", AVERY, viewport, wait='.ct-acct.is-open[data-acct="16"]')
    if viewport is PHONE:
        expect(pg.locator(".ct-colhead")).to_be_hidden()
        expect(acct(pg, 16).locator(".ct-c-owner")).to_be_hidden()
        expect(acct(pg, 16).locator(".ct-phone-only")).to_contain_text("3 people")
        sam = acct(pg, 16).locator('.ct-person[data-contact="28"]')
        expect(sam.locator(".ct-p-email")).to_be_hidden()
        call = sam.locator(".ct-p-call a.btn-call")
        expect(call).to_be_visible()
        assert call.get_attribute("aria-label") == "Call Sam Achebe, 913-555-0108"
        # on touch, the "..." button is the way in: a bottom sheet of one item
        acct(pg, 16).locator("[data-more]").click()
        expect(pg.locator(".menu.is-sheet")).to_be_visible()
        bb = acct(pg, 16).locator("[data-more]").bounding_box()
        assert bb["width"] >= 44 and bb["height"] >= 44, bb
        pg.keyboard.press("Escape")
    over = sideways(pg)
    assert over <= 1, "scrolls sideways by %dpx" % over


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_nothing_scrolls_sideways(page_as, viewport):
    for email in (CASEY, EMERY):
        _, pg = page_as("/bd/contacts.html?company=11", email, viewport, wait='.ct-acct.is-open[data-acct="11"]')
        pg.locator('[data-tidy="unknown"]').click()
        pg.evaluate("() => document.fonts.ready.then(() => true)")
        assert sideways(pg) <= 1, (email, viewport)


# ── 25 account rows a page ────────────────────────────────────────────────────────────────────────
# The seed has 8 BD accounts, so these tests add made-up ones after them by name ("Test Account 01",
# ...), one person each (Avery's). 20 more make 28: page 1 is the seed's 8 and Test Account 01 to 17,
# page 2 is Test Account 18 to 20.
PHONE_320 = {"width": 320, "height": 700}
# CI's Linux draws the page in DejaVu Sans, wider than Windows' fonts: a pager that fits in it fits.
DEJAVU = '#main, #main * { font-family: "DejaVu Sans", sans-serif !important; }'


def add_accounts(url, n):
    from bd.normalize import normalize_company
    names = ["Test Account %02d" % (i + 1) for i in range(n)]
    run_sql(url, "with co as (insert into companies (name, normalized_name, city, industry)"
                 " select n, nn, 'Lawrence', 'Testing' from unnest(%s::text[], %s::text[]) as t(n, nn)"
                 " returning id, name)"
                 " insert into contacts (company_id, name, category, frequency_per_year, owner_id)"
                 " select id, 'Person at ' || name, 'bd', 4, 1 from co",
            (names, [normalize_company(x) for x in names]))


def address(pg):
    """The page's own keys in the address (the tool's shared.js may add its own draft key, d=)."""
    from urllib.parse import parse_qsl, urlparse
    u = urlparse(pg.url)
    assert u.path == "/bd/contacts.html", u.path
    return {k: v for k, v in parse_qsl(u.query) if k != "d"}


def pager_of(pg):
    return pg.locator("#ct-pager")


def first_toggle_focused(pg):
    return pg.evaluate("() => { const t = document.querySelector('#ct-list .ct-acct-toggle');"
                       " return !!t && document.activeElement === t; }")


def test_the_list_shows_25_accounts_a_page_and_next_and_previous_move_through_them(env, page_as, expect):
    add_accounts(env[1], 20)
    p, pg = page_as("/bd/contacts.html", AVERY)
    expect(accounts(pg)).to_have_count(25)
    nav = pager_of(pg)
    expect(nav).to_be_visible()
    expect(nav.locator(".ct-range")).to_have_text("1–25 of 28")
    expect(nav.get_by_role("button", name="Previous")).to_be_disabled()
    expect(nav.get_by_role("button", name="Page 1")).to_have_attribute("aria-current", "page")
    expect(pg.locator("#ct-tab-bd")).to_have_text(re.compile(r"BD accounts\s*28"))
    nav.get_by_role("button", name="Next").click()
    expect(accounts(pg)).to_have_count(3)
    assert names(pg) == ["Test Account 18", "Test Account 19", "Test Account 20"]
    expect(nav.locator(".ct-range")).to_have_text("26–28 of 28")
    expect(nav.get_by_role("button", name="Next")).to_be_disabled()
    expect(nav.get_by_role("button", name="Page 2")).to_have_attribute("aria-current", "page")
    assert address(pg) == {"page": "2"}
    expect(pg.locator("#bd-live")).to_have_text("Page 2 of 2")
    assert first_toggle_focused(pg), "focus goes to the page's first row, never the page"
    top = pg.locator("#ct-list").evaluate("el => el.getBoundingClientRect().top")
    assert 0 <= top <= 800, "the top of the list is in view: %s" % top
    expect(pg.locator("#ct-tab-bd")).to_have_text(re.compile(r"BD accounts\s*28")), "the tab counts every account"
    nav.get_by_role("button", name="Previous").click()
    expect(accounts(pg)).to_have_count(25)
    assert address(pg) == {}
    expect(pg.locator("#bd-live")).to_have_text("Page 1 of 2")
    assert first_toggle_focused(pg)
    # a page number, from the keyboard
    nav.get_by_role("button", name="Page 2").focus()
    pg.keyboard.press("Enter")
    expect(accounts(pg)).to_have_count(3)
    assert first_toggle_focused(pg)


TOP_BAR = 52  # the tool's fixed top bar (auth.js #tw-topbar)


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_a_full_next_page_scrolls_back_to_the_top_of_the_list(env, page_as, expect, viewport):
    """60 more accounts make 68, so page 2 is a full 25 rows and the page stays long: the browser does
    not scroll back on its own, the page's own scroll has to bring the list's top out from under the
    top bar, with the focused first row on screen."""
    add_accounts(env[1], 60)
    _, pg = page_as("/bd/contacts.html", AVERY, viewport)
    pg.add_style_tag(content=DEJAVU)
    expect(accounts(pg)).to_have_count(25)
    nav = pager_of(pg)
    nav.get_by_role("button", name="Next").click()
    expect(nav.locator(".ct-range")).to_have_text("26–50 of 68")
    expect(accounts(pg)).to_have_count(25)
    assert first_toggle_focused(pg)
    top = pg.locator("#ct-list").evaluate("el => el.getBoundingClientRect().top")
    assert TOP_BAR <= top <= 120, "the list's top sits just under the top bar: %s" % top
    box = pg.evaluate("() => { const r = document.activeElement.getBoundingClientRect();"
                      " return {top: r.top, bottom: r.bottom, h: window.innerHeight}; }")
    assert TOP_BAR <= box["top"] and box["bottom"] <= box["h"], "the focused first row is on screen: %s" % box

def test_refresh_and_back_keep_the_page_and_opening_an_account_stays_on_it(env, page_as, expect):
    add_accounts(env[1], 20)
    _, pg = page_as("/bd/contacts.html?page=2", AVERY)
    assert names(pg) == ["Test Account 18", "Test Account 19", "Test Account 20"]
    pg.reload()
    accounts(pg).first.wait_for()
    assert names(pg) == ["Test Account 18", "Test Account 19", "Test Account 20"]
    row = accounts(pg).nth(1)
    row.locator(".ct-acct-toggle").click()
    expect(row.locator(".ct-acct-toggle")).to_have_attribute("aria-expanded", "true")
    expect(accounts(pg)).to_have_count(3)
    assert address(pg) == {"page": "2"}
    row.locator(".ct-p-name").click()
    pg.wait_for_url(re.compile(r".*/bd/contact\.html\?id=\d+$"))
    expect(pg.locator("#cd-title")).to_have_text("Person at Test Account 19")
    pg.go_back()
    accounts(pg).first.wait_for()
    assert names(pg) == ["Test Account 18", "Test Account 19", "Test Account 20"]
    expect(pager_of(pg).locator(".ct-range")).to_have_text("26–28 of 28")


def test_a_page_past_the_end_shows_the_last_page(env, page_as, expect):
    add_accounts(env[1], 20)
    _, pg = page_as("/bd/contacts.html?page=40", AVERY)
    assert names(pg) == ["Test Account 18", "Test Account 19", "Test Account 20"]
    assert address(pg) == {"page": "2"}


def test_a_new_tab_or_search_goes_back_to_page_1_and_search_hits_are_paged(env, page_as, expect):
    add_accounts(env[1], 30)
    _, pg = page_as("/bd/contacts.html?page=2", AVERY)
    expect(accounts(pg)).to_have_count(13)
    pg.locator("#ct-tab-maintenance").click()
    expect(accounts(pg)).to_have_count(1)
    expect(pager_of(pg)).to_be_hidden()
    assert address(pg) == {"tab": "maintenance"}
    pg.locator("#ct-tab-bd").click()
    expect(accounts(pg)).to_have_count(25)
    pager_of(pg).get_by_role("button", name="Next").click()
    expect(accounts(pg)).to_have_count(13)
    search(pg, "test account")
    expect(pg.locator("#ct-count")).to_contain_text("30 accounts")
    expect(accounts(pg)).to_have_count(25)
    expect(pager_of(pg).locator(".ct-range")).to_have_text("1–25 of 30")
    assert address(pg) == {"q": "test account"}
    pager_of(pg).get_by_role("button", name="Next").click()
    expect(accounts(pg)).to_have_count(5)
    assert names(pg) == ["Test Account 26", "Test Account 27", "Test Account 28", "Test Account 29", "Test Account 30"]
    assert address(pg) == {"q": "test account", "page": "2"}


def test_a_move_stays_on_the_page_and_an_emptied_last_page_falls_back_a_page(env, page_as, expect):
    """27 accounts: page 2 holds Test Account 18 and 19. Making 19 a maintenance account leaves page 2
    with 18; making 18 one empties page 2, so the list shows page 1, now everything on one page."""
    add_accounts(env[1], 19)
    _, pg = page_as("/bd/contacts.html?page=2", AVERY)
    assert names(pg) == ["Test Account 18", "Test Account 19"]
    for name, left in (("Test Account 19", ["Test Account 18"]), ("Test Account 18", None)):
        row = accounts(pg).filter(has=pg.locator(".ct-acct-name", has_text=name))
        row.locator("[data-more]").click()
        pg.locator('.menu [data-act="to-maintenance"]').click()
        pg.locator(".dialog.is-open").get_by_role("button", name="Make maintenance account").click()
        expect(toasts(pg)).to_contain_text(name + " is a maintenance account.")
        if left:
            expect(accounts(pg)).to_have_count(1)
            assert names(pg) == left
            assert address(pg) == {"page": "2"}
            expect(pager_of(pg).locator(".ct-range")).to_have_text("26–26 of 26")
        else:
            expect(accounts(pg)).to_have_count(25)
            expect(pager_of(pg)).to_be_hidden()
            assert address(pg) == {}
    expect(pg.locator("#ct-tab-maintenance")).to_have_text(re.compile(r"Maintenance\s*3"))


@pytest.mark.parametrize("viewport", [PHONE, PHONE_320], ids=["390", "320"])
def test_on_a_phone_the_pager_is_previous_page_n_of_m_and_next_with_nothing_sideways(env, page_as, expect, viewport):
    add_accounts(env[1], 200)          # 208 accounts, 9 pages: the desktop would show an ellipsis
    _, pg = page_as("/bd/contacts.html?page=3", AVERY, viewport)
    pg.add_style_tag(content=DEJAVU)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    nav = pager_of(pg)
    expect(nav.locator(".ct-range")).to_have_text("51–75 of 208")
    expect(nav.locator(".ct-pg-of")).to_have_text("Page 3 of 9")
    expect(nav.locator(".ct-pg-num").first).to_be_hidden()
    prev, nxt = nav.get_by_role("button", name="Previous"), nav.get_by_role("button", name="Next")
    expect(prev).to_be_visible()
    expect(nxt).to_be_visible()
    a, b, of = prev.bounding_box(), nxt.bounding_box(), nav.locator(".ct-pg-of").bounding_box()
    assert abs(a["y"] - b["y"]) <= 2 and abs(of["y"] + of["height"] / 2 - (a["y"] + a["height"] / 2)) <= 4, \
        "Previous, Page N of M and Next share one line"
    assert a["height"] >= 44 and b["height"] >= 44, (a, b)
    assert b["x"] + b["width"] <= viewport["width"] - 8, b
    assert sideways(pg) <= 1, "scrolls sideways by %dpx" % sideways(pg)
    nxt.click()
    expect(nav.locator(".ct-pg-of")).to_have_text("Page 4 of 9")
    assert first_toggle_focused(pg)
    assert sideways(pg) <= 1


def test_at_1280_many_pages_fit_one_line_in_dejavu_sans(env, page_as, expect):
    add_accounts(env[1], 250)          # 258 accounts, 11 pages
    _, pg = page_as("/bd/contacts.html?page=6", AVERY)
    pg.add_style_tag(content=DEJAVU)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    nav = pager_of(pg)
    expect(nav.locator(".ct-range")).to_have_text("126–150 of 258")
    labels = nav.locator(".ct-pages > *").evaluate_all(
        "els => els.filter(e => getComputedStyle(e).display !== 'none').map(e => e.textContent.trim())")
    assert labels == ["Previous", "1", "…", "5", "6", "7", "…", "11", "Next"]
    ys = nav.locator(".ct-pages > .btn").evaluate_all("els => els.map(e => Math.round(e.getBoundingClientRect().top))")
    assert len(set(ys)) == 1, ys
    assert sideways(pg) <= 1


# ── Last connection (#858) ───────────────────────────────────────────────────────────────────────
def test_the_last_connection_column_shows_exact_dates_for_accounts_and_people(page_as, expect):
    """Kaw Valley: Hal's answered call Thu Aug 20, nothing with Nora. Nora texts us on Tue Nov 3: the
    account and Nora read Nov 3, Hal keeps Aug 20. The admin's sort reads Last connection."""
    _, pg = page_as("/bd/contacts.html?company=17", EMERY, wait='.ct-acct.is-open[data-acct="17"]')
    head = [" ".join(t.split()) for t in pg.locator("#ct-list .ct-colhead span").all_text_contents()]
    assert "Last connection" in head and "Last live talk" not in head, head
    assert pg.locator('#ct-sort option[value="last"]').text_content() == "Last connection"
    row = acct(pg, 17)
    expect(row.locator(".ct-c-last")).to_have_text("Aug 20, 2026")
    expect(row.locator('.ct-person[data-contact="30"] .ct-p-last')).to_have_text("Aug 20, 2026")
    expect(row.locator('.ct-person[data-contact="31"] .ct-p-last')).to_have_text("Never")
    pg.evaluate("([cid, b]) => BDApi.post(BDApi.path('contacts', cid, 'interactions'), b)",
                [31, {"kind": "sms", "direction": "in", "occurred_at": "2026-11-03T09:15:00-06:00",
                      "summary": "Made-up test reply."}])
    _, pg = page_as("/bd/contacts.html?company=17", EMERY, wait='.ct-acct.is-open[data-acct="17"]')
    row = acct(pg, 17)
    expect(row.locator(".ct-c-last")).to_have_text("Nov 3, 2026")
    expect(row.locator('.ct-person[data-contact="31"] .ct-p-last')).to_have_text("Nov 3, 2026")
    expect(row.locator('.ct-person[data-contact="30"] .ct-p-last')).to_have_text("Aug 20, 2026")


# ── Starred accounts (#860) ───────────────────────────────────────────────────────────────────────
TOO_MANY = "You can star up to 5 companies. Take a star off first."


def star_of(pg, cid):
    return acct(pg, cid).locator('[data-act="star"]')


def test_the_owner_stars_an_account_on_both_tabs_and_the_sixth_is_refused(env, page_as, expect):
    run_sql(env[1], "update contacts set owner_id = 1 where id = 32")       # Osage Plains is Avery's too
    _, pg = page_as("/bd/contacts.html", AVERY)
    expect(accounts(pg)).to_have_count(8)
    btn = star_of(pg, 16)
    expect(btn).to_have_attribute("aria-pressed", "false")
    expect(btn).to_have_accessible_name("Star Bluestem Logistics")
    btn.click()
    expect(star_of(pg, 16)).to_have_attribute("aria-pressed", "true")
    expect(star_of(pg, 16)).to_be_focused()
    expect(toasts(pg)).to_contain_text("Bluestem Logistics is starred.")
    for cid in (10, 12, 14):
        star_of(pg, cid).click()
        expect(star_of(pg, cid)).to_have_attribute("aria-pressed", "true")
    pg.get_by_role("tab", name=re.compile("Maintenance")).click()
    star_of(pg, 17).click()
    expect(star_of(pg, 17)).to_have_attribute("aria-pressed", "true")
    pg.get_by_role("tab", name=re.compile("BD accounts")).click()
    star_of(pg, 18).click()
    expect(toasts(pg)).to_contain_text(TOO_MANY)
    expect(star_of(pg, 18)).to_have_attribute("aria-pressed", "false")
    star_of(pg, 16).click()
    expect(star_of(pg, 16)).to_have_attribute("aria-pressed", "false")
    star_of(pg, 18).click()
    expect(star_of(pg, 18)).to_have_attribute("aria-pressed", "true")
    got = run_sql(env[1], "select id from companies where starred_by = 1 order by id")
    assert [r["id"] for r in got] == [10, 12, 14, 17, 18]


def test_someone_else_sees_the_star_but_has_no_button(env, page_as, expect):
    run_sql(env[1], "update companies set starred_by = 1, starred_at = bd_now() where id = 16")
    _, pg = page_as("/bd/contacts.html", CASEY)
    expect(accounts(pg)).to_have_count(8)
    expect(acct(pg, 16).locator(".bd-star.is-static")).to_be_visible()
    expect(pg.locator('#ct-list [data-act="star"]')).to_have_count(0)
    _, admin = page_as("/bd/contacts.html", EMERY)
    expect(star_of(admin, 16)).to_have_attribute("aria-pressed", "true")
    expect(star_of(admin, 18)).to_have_count(1)


def test_the_star_follows_the_accounts_owner_and_whoever_holds_it(env, page_as, expect):
    """Review #2 and #5. Nora (31) moves to Kaw Valley's BD tab as Blair's, so the account's star would
    be Blair's: Avery's Maintenance row for Kaw Valley offers her none. Blair holds an old star on
    Bluestem (Avery's account): his Contacts row offers it to him, and once he takes it off it is gone."""
    run_sql(env[1], "update contacts set category = 'bd', owner_id = 2 where id = 31")
    run_sql(env[1], "update companies set starred_by = 2, starred_at = bd_now() where id = 16")
    _, pg = page_as("/bd/contacts.html", AVERY)
    expect(star_of(pg, 16)).to_have_attribute("aria-pressed", "true")
    pg.get_by_role("tab", name=re.compile("Maintenance")).click()
    expect(acct(pg, 17)).to_be_visible()
    expect(star_of(pg, 17)).to_have_count(0)
    _, blair = page_as("/bd/contacts.html", "blair.fenn@example.com")
    expect(star_of(blair, 16)).to_have_attribute("aria-pressed", "true")
    star_of(blair, 16).click()
    expect(toasts(blair)).to_contain_text("Bluestem Logistics is no longer starred.")
    expect(star_of(blair, 16)).to_have_count(0)
    expect(blair.locator("#ct-a-bd-16")).to_be_focused()     # the button went away: focus goes to its row
    assert run_sql(env[1], "select starred_by from companies where id = 16")[0]["starred_by"] is None


# ── the star heads the row; icon buttons are square (Hanz, 2026-12-04) ─────────────────────────────
ROW_LAYOUT = """() => {
  const row = document.querySelector('#ct-list .ct-acct[data-acct="16"]');
  const box = el => el.getBoundingClientRect();
  const glyph = sel => [...document.querySelectorAll(sel)].map(b => {
    const r = box(b.querySelector('svg')); return [Math.round(r.width), Math.round(r.height)]; });
  return {star: box(row.querySelector('[data-act="star"]')).right, icon: box(row.querySelector('.ct-acct-toggle')).left,
          name: Math.round(box(row.querySelector('.ct-acct-name')).left),
          person: Math.round(box(row.querySelector('.ct-person .ct-p-who')).left),
          heading: Math.round(box(document.querySelector('.ct-colhead span:nth-child(2)')).left),
          glyphs: glyph('#ct-list .bd-star, #ct-list .ct-p-del, #ct-list .ct-more')};
}"""


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_the_star_is_left_of_the_name_and_icon_buttons_draw_their_icons_full_size(page_as, viewport):
    """The star sits at the row's left, before the company's icon and name; the Account heading and an
    open account's people still line up with the name; the star, the trash and the "..." icons are drawn
    18 x 18 (a small icon button once squeezed them to 10px wide)."""
    _, pg = page_as("/bd/contacts.html", EMERY, viewport)
    acct(pg, 16).locator(".ct-acct-toggle").click()
    acct(pg, 16).locator(".ct-person").first.wait_for(timeout=15000)
    got = pg.evaluate(ROW_LAYOUT)
    assert got["star"] <= got["icon"], "the star comes before the company's icon and name"
    if viewport is DESKTOP:
        assert got["heading"] == got["name"] == got["person"], "the Account heading, the name and the people line up"
    assert got["glyphs"] and set(map(tuple, got["glyphs"])) == {(18, 18)}, got["glyphs"]
    assert sideways(pg) <= 1


# ── Starred contacts (#861) ───────────────────────────────────────────────────────────────────────
def pstar(pg, cid):
    return pg.locator('#ct-list .ct-person[data-contact="%d"] [data-contact-star]' % cid)


def lead_of(url, company):
    return run_sql(url, "select starred_contact_id from companies where id = %s", (company,))[0]["starred_contact_id"]


def test_the_owner_stars_a_person_and_starring_another_moves_the_star(env, page_as, expect):
    """Kaw Valley Cold Storage (17, Maintenance): Avery owns Hal (30) and Nora (31). She stars Nora, then
    Hal: one star per company, so it moves, and the toast says from whom."""
    _, pg = page_as("/bd/contacts.html?company=17&tab=maintenance", AVERY)
    acct(pg, 17).locator(".ct-person").first.wait_for(timeout=15000)
    btn = pstar(pg, 31)
    expect(btn).to_have_attribute("aria-pressed", "false")
    expect(btn).to_have_accessible_name("Star Nora Lindqvist")
    btn.click()
    expect(pstar(pg, 31)).to_have_attribute("aria-pressed", "true")
    expect(pstar(pg, 31)).to_be_focused()
    expect(toasts(pg)).to_contain_text("Nora Lindqvist is starred at Kaw Valley Cold Storage.")
    assert lead_of(env[1], 17) == 31
    pstar(pg, 30).click()
    expect(pstar(pg, 30)).to_have_attribute("aria-pressed", "true")
    expect(pstar(pg, 31)).to_have_attribute("aria-pressed", "false")
    expect(toasts(pg)).to_contain_text("The star moved from Nora Lindqvist.")
    assert lead_of(env[1], 17) == 30
    pstar(pg, 30).click()
    expect(pstar(pg, 30)).to_have_attribute("aria-pressed", "false")
    assert lead_of(env[1], 17) is None


@pytest.mark.parametrize("who,buttons", [
    (AVERY, [27]),                    # a salesperson: her own person only (Lena), not Blair's Sam or Devon's Ines
    (EMERY, [27, 28, 29]),            # an admin: everyone
    (CASEY, []),                      # the assistant: nobody
    (DEVON, []),                      # the manager: nobody, not even Ines, whom he owns
], ids=["salesperson", "admin", "assistant", "manager"])
def test_the_person_star_is_a_button_for_the_contacts_owner_and_the_admins_only(env, page_as, expect, who, buttons):
    """Bluestem (16) with Sam (28, Blair's) starred: whoever may not press a star sees Sam's as a plain one."""
    run_sql(env[1], "update companies set starred_contact_id = 28 where id = 16")
    _, pg = page_as("/bd/contacts.html", who)
    acct(pg, 16).locator(".ct-acct-toggle").click()
    expect(acct(pg, 16).locator(".ct-person")).to_have_count(3)
    for cid in (27, 28, 29):
        if cid in buttons:
            expect(pstar(pg, cid)).to_have_attribute("data-act", "star-person")
        elif cid == 28:
            expect(pstar(pg, cid)).to_have_class(re.compile(r"(^|\s)is-static(\s|$)"))
        else:
            expect(pstar(pg, cid)).to_have_count(0)
    expect(pg.locator('#ct-list [data-act="star-person"]')).to_have_count(len(buttons))


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_a_persons_star_sits_left_of_their_avatar_and_name(page_as, viewport):
    _, pg = page_as("/bd/contacts.html", EMERY, viewport)
    acct(pg, 16).locator(".ct-acct-toggle").click()
    acct(pg, 16).locator(".ct-person").first.wait_for(timeout=15000)
    got = pg.evaluate("""() => {
      const p = document.querySelector('#ct-list .ct-person[data-contact="27"]');
      const b = el => { const r = el.getBoundingClientRect(); return {x: r.left, y: r.top, width: r.width, height: r.height}; };
      const star = p.querySelector('[data-contact-star]');
      return {star: b(star), av: b(p.querySelector('.avatar')), name: b(p.querySelector('.ct-p-name')),
              svg: b(star.querySelector('svg'))};
    }""")
    star, av, name, svg = got["star"], got["av"], got["name"], got["svg"]
    assert star["x"] + star["width"] <= av["x"] < name["x"], "star, then the avatar, then the name"
    assert (round(svg["width"]), round(svg["height"])) == (18, 18)
    assert sideways(pg) <= 1
