"""Results waiting (#1104, spec #1102 S1; GLOSSARY.md "Results waiting") in a real Chromium against the live app
on the fixture seed (Find email switched on by tests/_bd_browser.py's server_env, its routes not stubbed).

An empty email or phone with a Found detail of that kind still shown (not used, not Not them, not filled) no
longer reads "None", "No email" or "No phone". It reads "Found on the web, pick one" on the contact page,
linking to the results box (focus lands on the box), and "Found, pick one" on the Contacts list (wide and phone
width), its company view and This Week (person line, preview row, read-only row, Next up's phone line),
linking to the contact page. BD's caution style, with the warning icon and words, never colour alone. Picking
stays Use (a confirmed value). Draft email's reason says to pick a found email.

Each test writes what the Nightly search leaves behind by SQL (tests/test_bd_e2e_unconfirmed_lists.py's way):
an automatic run that finished, and Found details on it.

The fixture seed, Wed 2026-11-04 (bd/ops/fixture_seed.py):
  21 Dana Whitlow (Avery's), Prairie Ridge Builders LLC (company 10): her follow-up 302 is on Avery's week
  22 Rory (Avery's colleague at Prairie Ridge), 23 Marisa Cole (Avery's), Cottonwood & Sons Paving
  31 Nora Lindqvist (Avery's), Kaw Valley Cold Storage: she leads Next up (task 301)
  Avery Quill (salesperson), Devon Hale (manager), Emery Stoll (admin). Everything is made up.
"""
import re

import pytest

from _bd_browser import DESKTOP, Page, reseed, run_sql
from test_bd_e2e_unconfirmed_lists import (AVERY, AVERYS, CAUTION_GROUND, CAUTION_TEXT, DANA, DANA_TASK,  # noqa: F401
                                           DEVON, EMERY, NORA, PHONE_375, WIDTH_IDS, WIDTHS, below, colours, contacts,
                                           env, expect, inside, lines_of, mark, open_row, person, person_line, week)
from test_bd_e2e_week import post_status, reload_week

MARISA = 23
RORY, RORYS = 22, 11                      # Rory Sandell and his company
DANAS_COMPANY = 10                        # Prairie Ridge Builders LLC
CONNECTED = {"available": True, "connected": True, "email": AVERY, "connected_at": "2026-11-04T09:00:00-06:00",
             "message": None}
PAGE_WORDS = "Found on the web, pick one"
LIST_WORDS = "Found, pick one"
TEAM = "https://prairieridge.example.com/team"
EMAIL_A = "dana.w@prairieridge.example.com"
EMAIL_B = "dwhitlow@prairieridge.example.com"
PHONE_A = "+19135550142"


@pytest.fixture
def page_as(env):
    """test_bd_e2e_unconfirmed_lists.py's page_as, with `gmail=True` answering Gmail as connected (so Draft email
    is off only for want of an address, as in test_bd_e2e_find_email_use.py)."""
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, viewport=DESKTOP, touch=False, gmail=False):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        if gmail:
            p.page.route(re.compile(r"/api/bd/gmail(\?.*)?$"),
                         lambda r: r.fulfill(status=200, json={"ok": True, "gmail": CONNECTED}))
        return p.open_signed_in(path)
    _open.expected = []
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        assert [e for e in p.bd_errors() if e not in _open.expected] == [], p.bd_errors()
        p.close()


def run_of(url, cid):
    """The contact's automatic search (one per contact), made when missing."""
    got = run_sql(url, "select id from find_runs where contact_id = %s and automatic and state = 'done'", (cid,))
    if got:
        r = got[0]
        return r["id"] if isinstance(r, dict) else r[0]
    [r] = run_sql(url, "insert into find_runs (contact_id, started_by, automatic, state, started_at, finished_at)"
                       " values (%s, null, true, 'done', bd_now(), bd_now()) returning id", (cid,))
    return r["id"] if isinstance(r, dict) else r[0]


def found(url, cid, kind, value, status="shown"):
    """One Found detail on the contact's automatic search."""
    run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason, status)"
                 " values (%s, %s, %s, %s, %s, true, 'From the search.', %s)",
            (cid, run_of(url, cid), kind, value, TEAM, status))


def blank(url, cid, *kinds):
    for kind in kinds:
        run_sql(url, "update contacts set " + kind + " = null where id = %s", (cid,))


def assert_waiting_link(expect, link, words, name, kind, href_part):
    """`link` is a real link on show in the caution style, its words and the warning icon (never colour
    alone), named for the person and the field, pointing at `href_part`."""
    expect(link).to_be_visible()
    expect(link).to_have_text(words)
    assert colours(link) == [CAUTION_TEXT, CAUTION_GROUND]
    expect(link.locator("svg")).to_have_count(1)
    expect(link).to_have_accessible_name(
        words + ": " + name + "'s " + kind + (". Go to the results." if words == PAGE_WORDS else ". Open the contact page."))
    assert href_part in link.get_attribute("href")
    assert link.get_attribute("style") is None and link.get_attribute("onclick") is None


def big_enough(link, viewport):
    if viewport is PHONE_375:
        r = link.bounding_box()
        assert r["height"] >= 44, r


# ── the contact page ─────────────────────────────────────────────────────────────────────────────
def contact_page(page_as, cid, email, viewport=DESKTOP):
    open_, _url = page_as
    pg = open_("/bd/contact.html?id=%d" % cid, email, viewport, gmail=True)
    pg.locator("#cd-title").wait_for(timeout=15000)
    if viewport is not DESKTOP and pg.locator("#cd-details-fold").get_attribute("open") is None:
        pg.locator("#cd-details-fold summary").click()
    return pg


def detail(pg, label):
    return pg.locator("#cd-details .cd-kv-item").filter(has=pg.locator("dt", has_text=label)).locator("dd")


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_the_contact_page_email_and_phone_read_found_on_the_web_and_link_to_the_box(page_as, expect, viewport):
    _open, url = page_as
    blank(url, DANA, "email", "phone")
    found(url, DANA, "email", EMAIL_A)
    found(url, DANA, "phone", PHONE_A)
    pg = contact_page(page_as, DANA, AVERY, viewport)
    email = detail(pg, "Email").locator("a.rw-link")
    phone = detail(pg, "Phone").locator("a.rw-link")
    assert_waiting_link(expect, email, PAGE_WORDS, "Dana Whitlow", "email", "#cd-find")
    assert_waiting_link(expect, phone, PAGE_WORDS, "Dana Whitlow", "phone", "#cd-find")
    big_enough(email, viewport)
    expect(detail(pg, "Email").locator(".cd-none-val")).to_have_count(0)
    # Keyboard: the link takes the focus, and Enter lands on the results box.
    email.focus()
    expect(email).to_be_focused()
    pg.keyboard.press("Enter")
    expect(pg.locator("#cd-find")).to_be_focused()
    # A tap or click on the phone's does the same.
    phone.click()
    expect(pg.locator("#cd-find")).to_be_focused()
    # The header's Draft email says to pick one.
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Pick one of the emails found for Dana in Details first.")


def test_use_on_a_waiting_email_turns_the_field_normal_and_draft_email_on(page_as, expect):
    _open, url = page_as
    blank(url, DANA, "email")
    found(url, DANA, "email", EMAIL_A)
    pg = contact_page(page_as, DANA, AVERY)
    expect(detail(pg, "Email").locator("a.rw-link")).to_have_text(PAGE_WORDS)
    pg.locator("#cd-find").get_by_role("button", name="Use this email").click()
    expect(pg.locator('#cd-details [data-act="mail-detail"]')).to_have_text(EMAIL_A)
    expect(pg.locator("#cd-details a.rw-link")).to_have_count(0)
    expect(pg.locator(".cd-head .cd-draft")).to_be_enabled()
    expect(pg.locator("#cd-gd-why-contact")).to_have_count(0)


def test_clearing_the_email_in_details_turns_it_found_on_the_web(page_as, expect):
    _open, url = page_as
    found(url, DANA, "email", EMAIL_A)
    pg = contact_page(page_as, DANA, AVERY)
    expect(pg.locator('#cd-details [data-act="mail-detail"]')).to_be_visible()
    expect(pg.locator("#cd-details a.rw-link")).to_have_count(0)
    pg.locator('#cd-details [data-act="edit"]').click()
    sheet = pg.locator("#cd-edit-sheet")
    sheet.locator("#cd-f-email").fill("")
    sheet.locator('[data-act="edit-save"]').click()
    expect(detail(pg, "Email").locator("a.rw-link")).to_have_text(PAGE_WORDS)


def test_nothing_found_or_before_a_search_reads_plain_none(page_as, expect):
    _open, url = page_as
    blank(url, DANA, "email", "phone")
    found(url, DANA, "profile", "https://www.linkedin.com/in/dana-whitlow-example")
    blank(url, MARISA, "email")                                    # never searched
    pg = contact_page(page_as, DANA, AVERY)
    expect(detail(pg, "Email").locator(".cd-none-val")).to_have_text("None")
    expect(detail(pg, "Phone").locator(".cd-none-val")).to_have_text("None")
    expect(pg.locator("#cd-details a.rw-link")).to_have_count(0)
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Add an email address for Dana in Details first.")
    pg2 = contact_page(page_as, MARISA, AVERY)
    expect(detail(pg2, "Email").locator(".cd-none-val")).to_have_text("None")
    expect(pg2.locator("#cd-details a.rw-link")).to_have_count(0)


def test_not_them_on_the_last_result_turns_the_field_plain(page_as, expect):
    _open, url = page_as
    blank(url, DANA, "phone")
    found(url, DANA, "phone", PHONE_A)
    pg = contact_page(page_as, DANA, AVERY)
    expect(detail(pg, "Phone").locator("a.rw-link")).to_be_visible()
    pg.locator("#cd-find").get_by_role("button", name="Not them").click()
    expect(detail(pg, "Phone").locator(".cd-none-val")).to_have_text("None")
    expect(pg.locator("#cd-details a.rw-link")).to_have_count(0)


def test_not_them_on_the_last_email_turns_draft_emails_reasons_to_add_one(page_as, expect):
    """Nothing left to pick after Not them: the header's and every call entry's Draft email reason say to add
    an email, in place (no reload)."""
    _open, url = page_as
    blank(url, DANA, "email")
    found(url, DANA, "email", EMAIL_A)
    pg = contact_page(page_as, DANA, AVERY)
    whys = pg.locator('[id^="cd-gd-why-"]')
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Pick one of the emails found for Dana in Details first.")
    pg.locator("#cd-find").get_by_role("button", name="Not them").click()
    expect(detail(pg, "Email").locator(".cd-none-val")).to_have_text("None")
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Add an email address for Dana in Details first.")
    expect(whys.filter(has_text="Pick one")).to_have_count(0)
    expect(pg.locator("#cd-find")).to_be_focused()


def test_an_archived_accounts_person_reads_plain_none_on_the_contact_page(page_as, expect):
    """Nobody picks for an Archived account's people until it is restored (the box has no Use): no link."""
    _open, url = page_as
    blank(url, DANA, "email", "phone")
    found(url, DANA, "email", EMAIL_A)
    found(url, DANA, "phone", PHONE_A)
    run_sql(url, "update companies set archived_at = bd_now() where id = (select company_id from contacts where id = %s)",
            (DANA,))
    pg = contact_page(page_as, DANA, AVERY)
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(2)
    expect(detail(pg, "Email").locator(".cd-none-val")).to_have_text("None")
    expect(detail(pg, "Phone").locator(".cd-none-val")).to_have_text("None")
    expect(pg.locator("#cd-details a.rw-link")).to_have_count(0)


def test_wrong_remove_with_others_left_reads_waiting_then_use_turns_it_normal(page_as, expect):
    """Spec S2: after Wrong, remove the other results stay; the field points at them; Use saves a confirmed
    value (no warning sign)."""
    _open, url = page_as
    run_sql(url, "update contacts set email = %s where id = %s", (EMAIL_A, DANA))
    found(url, DANA, "email", EMAIL_A, status="filled")
    found(url, DANA, "email", EMAIL_B)
    pg = contact_page(page_as, DANA, AVERY)
    expect(detail(pg, "Email").locator(".unc-val")).to_be_visible()
    pg.locator("#cd-find").get_by_role("button", name="Wrong, remove").click()
    link = detail(pg, "Email").locator("a.rw-link")
    expect(link).to_have_text(PAGE_WORDS)
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Pick one of the emails found for Dana in Details first.")
    pg.locator("#cd-find").get_by_role("button", name="Use this email").click()
    expect(pg.locator('#cd-details [data-act="mail-detail"]')).to_have_text(EMAIL_B)
    expect(pg.locator("#cd-details .unc-val")).to_have_count(0)
    expect(pg.locator("#cd-details a.rw-link")).to_have_count(0)


def test_wrong_remove_with_nothing_left_reads_plain_none(page_as, expect):
    _open, url = page_as
    run_sql(url, "update contacts set email = %s where id = %s", (EMAIL_A, DANA))
    found(url, DANA, "email", EMAIL_A, status="filled")
    pg = contact_page(page_as, DANA, AVERY)
    pg.locator("#cd-find").get_by_role("button", name="Wrong, remove").click()
    expect(detail(pg, "Email").locator(".cd-none-val")).to_have_text("None")
    expect(pg.locator("#cd-details a.rw-link")).to_have_count(0)


def test_a_bd_manager_sees_the_words_and_the_link_and_the_box_read_only(page_as, expect):
    _open, url = page_as
    blank(url, DANA, "email")
    found(url, DANA, "email", EMAIL_A)
    pg = contact_page(page_as, DANA, DEVON)
    link = detail(pg, "Email").locator("a.rw-link")
    assert_waiting_link(expect, link, PAGE_WORDS, "Dana Whitlow", "email", "#cd-find")
    link.click()
    expect(pg.locator("#cd-find")).to_be_focused()
    expect(pg.locator("#cd-find button")).to_have_count(0)


# ── the Contacts list and its company view ───────────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
@pytest.mark.parametrize("open_by_click", [True, False], ids=["list", "company-view"])
def test_the_contacts_row_reads_found_pick_one_and_links_to_the_contact_page(page_as, expect, viewport, open_by_click):
    _open, url = page_as
    blank(url, DANA, "email", "phone")
    found(url, DANA, "email", EMAIL_A)
    found(url, DANA, "phone", PHONE_A)
    pg = contacts(page_as, AVERY, viewport, open_by_click=open_by_click)
    row = person(pg, DANA)
    href = "/bd/contact.html?id=%d" % DANA
    if viewport is not PHONE_375:
        assert_waiting_link(expect, row.locator(".ct-p-phone a.rw-link"), LIST_WORDS, "Dana Whitlow", "phone", href)
        assert_waiting_link(expect, row.locator(".ct-p-email a.rw-link"), LIST_WORDS, "Dana Whitlow", "email", href)
        expect(row.locator(".ct-none:visible")).to_have_count(0)
        expect(row.locator(".ct-p-call a")).to_have_count(0)                         # nothing to call
    else:
        link = row.locator(".ct-p-sub-phone a.rw-link")
        assert_waiting_link(expect, link, LIST_WORDS, "Dana Whitlow", "phone", href)
        big_enough(link, viewport)
        expect(row.locator("a.rw-link:visible")).to_have_count(1)
        below(row.locator(".ct-p-name"), link)
        inside(row, link)


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_a_contacts_row_with_nothing_found_reads_no_phone_and_no_email(page_as, expect, viewport):
    """Rory (22, Prairie Ridge Builders, Inc., company 11): a search that found only a profile link."""
    _open, url = page_as
    blank(url, RORY, "email", "phone")
    found(url, RORY, "profile", "https://www.linkedin.com/in/rory-sandell-example")
    pg = contacts(page_as, AVERY, viewport, company=RORYS)
    rory = person(pg, RORY)
    expect(rory.locator("a.rw-link")).to_have_count(0)
    if viewport is not PHONE_375:
        expect(rory.locator(".ct-p-phone .ct-none")).to_have_text("No phone")
        expect(rory.locator(".ct-p-email .ct-none")).to_have_text("No email")
    else:
        expect(rory.locator(".ct-p-sub-phone")).to_have_text("No phone")


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_the_contacts_link_opens_the_contact_page_on_the_results(page_as, expect, viewport):
    """The list's link lands on the contact page's results box, with Details unfolded on a phone."""
    _open, url = page_as
    blank(url, DANA, "email", "phone")
    found(url, DANA, "email", EMAIL_A)
    found(url, DANA, "phone", PHONE_A)
    pg = contacts(page_as, AVERY, viewport)
    cell = ".ct-p-sub-phone" if viewport is PHONE_375 else ".ct-p-email"
    person(pg, DANA).locator(cell + " a.rw-link").click()
    pg.locator("#cd-title").wait_for(timeout=15000)
    expect(pg.locator("#cd-find")).to_be_focused()
    expect(pg.locator("#cd-details-fold")).to_have_attribute("open", "")
    expect(pg.locator("#cd-details a.rw-link").first).to_have_text(PAGE_WORDS)


def test_this_weeks_link_opens_the_contact_page_on_the_results(page_as, expect):
    _open, url = page_as
    blank(url, NORA, "phone")
    found(url, NORA, "phone", PHONE_A)
    pg = week(page_as, AVERY, PHONE_375)
    pg.locator("#wk-next a.rw-link").click()
    pg.locator("#cd-title").wait_for(timeout=15000)
    expect(pg.locator("#cd-find")).to_be_focused()
    expect(pg.locator("#cd-details-fold")).to_have_attribute("open", "")


def test_the_archived_tab_reads_no_phone_and_no_email_not_found_pick_one(page_as, expect):
    """Contacts' Archived tab: nobody picks for an Archived account's people until it is restored."""
    open_, url = page_as
    blank(url, DANA, "email", "phone")
    found(url, DANA, "email", EMAIL_A)
    found(url, DANA, "phone", PHONE_A)
    run_sql(url, "update companies set archived_at = bd_now() where id = (select company_id from contacts where id = %s)",
            (DANA,))
    pg = open_("/bd/contacts.html?tab=archived&company=%d" % DANAS_COMPANY, AVERY)
    pg.locator('.ct-acct.is-open[data-acct="%d"] .ct-person' % DANAS_COMPANY).first.wait_for(timeout=15000)
    row = person(pg, DANA)
    expect(row.locator("a.rw-link")).to_have_count(0)
    expect(row.locator(".ct-p-phone .ct-none")).to_have_text("No phone")
    expect(row.locator(".ct-p-email .ct-none")).to_have_text("No email")


def test_a_contacts_rows_wrong_remove_with_others_left_reads_found_pick_one_in_place(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "phone")
    found(url, DANA, "phone", PHONE_A)
    pg = contacts(page_as, AVERY)
    row = person(pg, DANA)
    row.locator(".ct-p-phone button.unc-sign").click()
    pg.get_by_role("dialog").get_by_role("button", name="Wrong, remove").click()
    expect(row.locator(".ct-p-phone a.rw-link")).to_have_text(LIST_WORDS)


# ── This Week ────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_a_persons_line_on_this_week_reads_found_pick_one_and_call_stays_off(page_as, expect, viewport):
    _open, url = page_as
    blank(url, DANA, "phone")
    found(url, DANA, "phone", PHONE_A)
    pg = week(page_as, AVERY, viewport)
    open_row(pg, DANA_TASK)
    line = person_line(pg, DANA_TASK, DANA)
    link = line.locator("a.rw-link:visible")
    expect(link).to_have_count(1)
    assert_waiting_link(expect, link, LIST_WORDS, "Dana Whitlow", "phone", "/bd/contact.html?id=%d" % DANA)
    big_enough(link, viewport)
    inside(line, link)
    if viewport is PHONE_375:
        # Its own line under the name, so the name keeps its room (never squeezed by the 48px link).
        below(line.locator(".wk-p-name"), link)
        assert lines_of(line.locator(".wk-p-name")) < 2.2, lines_of(line.locator(".wk-p-name"))
    expect(line.locator('[data-act="call"]')).to_have_count(0)
    expect(line.locator(".wk-nophone")).to_have_count(0)


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_the_read_only_row_and_next_ups_phone_line_read_found_pick_one(page_as, expect, viewport):
    _open, url = page_as
    for cid in (DANA, NORA):
        blank(url, cid, "phone")
        found(url, cid, "phone", PHONE_A)
    pg = week(page_as, DEVON, viewport, "/bd/?owner=1")
    row = pg.locator('.wk-co.is-readonly[data-task="%d"]' % DANA_TASK)
    meta = row.locator(".wk-row-meta a.rw-link")
    assert_waiting_link(expect, meta, LIST_WORDS, "Dana Whitlow", "phone", "/bd/contact.html?id=%d" % DANA)
    inside(row, meta)
    if viewport is PHONE_375:
        # Under the company, which keeps its width (as an Unconfirmed phone does there).
        below(row.locator(".wk-who"), meta)
        assert lines_of(row.locator(".wk-co-name")) < 2.2, lines_of(row.locator(".wk-co-name"))
    nxt = pg.locator("#wk-next .wk-next-phone a.rw-link")
    assert_waiting_link(expect, nxt, LIST_WORDS, "Nora Lindqvist", "phone", "/bd/contact.html?id=%d" % NORA)
    # A manager's opened row: the person's line says it too.
    open_row(pg, DANA_TASK)
    line = person_line(pg, DANA_TASK, DANA)
    expect(line.locator("a.rw-link:visible")).to_have_text(LIST_WORDS)
    if viewport is PHONE_375:
        below(line.locator(".wk-p-name"), line.locator("a.rw-link:visible"))


def test_next_up_for_a_salesperson_keeps_call_off_and_says_found_pick_one(page_as, expect):
    _open, url = page_as
    blank(url, NORA, "phone")
    found(url, NORA, "phone", PHONE_A)
    pg = week(page_as, AVERY)
    expect(pg.locator("#wk-next .wk-call")).to_have_count(0)
    # "Found, pick one" in the Call button's place, never beside a "No phone number" (spec #1102 S1).
    expect(pg.locator("#wk-next").get_by_text("No phone number")).to_have_count(0)
    link = pg.locator("#wk-next .wk-next-acts a.rw-link")
    assert_waiting_link(expect, link, LIST_WORDS, "Nora Lindqvist", "phone", "/bd/contact.html?id=%d" % NORA)


def test_next_weeks_preview_rows_read_found_pick_one(page_as, expect):
    _open, url = page_as
    for cid in AVERYS:
        blank(url, cid, "phone")
        found(url, cid, "phone", PHONE_A)
    pg = week(page_as, EMERY, DESKTOP, "/bd/?owner=1")
    assert post_status(pg, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    reload_week(pg)
    pg.locator('[data-act="next-week"]').click()
    rows = pg.locator("#wk-preview [data-preview-task]")
    expect(rows.first).to_be_visible()
    for i in range(rows.count()):
        expect(rows.nth(i).locator(".wk-row-meta a.rw-link")).to_have_text(LIST_WORDS)


def test_nothing_found_on_this_week_reads_no_phone(page_as, expect):
    _open, url = page_as
    blank(url, DANA, "phone")
    pg = week(page_as, AVERY)
    open_row(pg, DANA_TASK)
    line = person_line(pg, DANA_TASK, DANA)
    expect(line.locator(".wk-nophone")).to_have_text("No phone")
    expect(line.locator("a.rw-link")).to_have_count(0)
