"""Unconfirmed email and Unconfirmed phone on the Contacts page, its company view and This Week's 10 (#1067,
spec #1064), in a real Chromium against the live app on the fixture seed.

#1066 put the caution style, the warning sign, its words and the confirm box on the contact page. This file
proves the same marking wherever else a contact's email or phone shows: each person row on the Contacts page
(the phone cell, the phone line under the name at phone width, the email cell), the company view on the
Contacts page (?company=, the same row), and This Week's 10 (each person's line, next week's preview row, the
read-only row and the read-only phone line on Next up). The "Call <number>" buttons carry the sign as an
icon with "not confirmed" in their spoken label, and still call (settled question 20).

The Nightly search (#1069) is not built yet, so each test writes what it will leave behind by SQL, the way the
Find email browser tests write a finished search: an automatic run with no starter and a Found detail with
status 'filled' whose value is the contact's own email (lower case) or phone (E.164), so the field matches it.

The fixture seed, Wed 2026-11-04 (bd/ops/fixture_seed.py):
  21 Dana Whitlow (Avery's), Prairie Ridge Builders LLC (company 10): 913-555-0101,
     dana.whitlow@prairieridge.example.com; her follow-up 302 is on Avery's week ("Rest of your 10")
  31 Nora Lindqvist (Avery's), Kaw Valley Cold Storage: 785-555-0111; she leads Next up (task 301)
  23, 25, 27, 30: Avery's other contacts (next week's preview is built from them)
  Avery Quill (salesperson), Devon Hale (manager), Emery Stoll (admin). Everything is made up.
"""
import re
import time

import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, require_playwright, reseed, run_sql
from test_bd_e2e_admin_help import TouchBrowser
from test_bd_e2e_week import post_status, reload_week, settled, wait_week

AVERY = "avery.quill@example.com"         # salesperson
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin

PHONE_375 = {"width": 375, "height": 812}
WIDTHS = [DESKTOP, PHONE_375]
WIDTH_IDS = ["1280", "375"]

DANA, NORA = 21, 31
AVERYS = (21, 23, 25, 27, 30, 31)
PRAIRIE = 10                              # Dana's company
DANA_TASK, HAL_TASK = 302, 301
DANA_PHONE, DANA_TEL = "913-555-0101", "tel:+19135550101"
DANA_EMAIL = "dana.whitlow@prairieridge.example.com"
NORA_PHONE = "785-555-0111"
DANA_PAGE = "https://prairieridge.example.com/team"

CAUTION_TEXT = "rgb(122, 92, 0)"          # --bd-warn
CAUTION_GROUND = "rgb(253, 246, 227)"     # --bd-warn-bg
PAGE_WORDS = "Found by search, not confirmed. Found on prairieridge.example.com."
GUESS_WORDS = "Found by search, not confirmed. A guess from co-workers' emails."


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, viewport=DESKTOP, touch=False):
        p = Page(TouchBrowser(b) if touch else b, base, viewport, email=email)
        opened.append(p)
        return p.open_signed_in(path)
    _open.expected = []       # (status, path) answers a test means to get
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        assert [e for e in p.bd_errors() if e not in _open.expected] == [], p.bd_errors()
        p.close()


def mark(url, cid, *kinds, source=None, found=False):
    """What the Nightly search leaves behind on contact `cid`: one automatic run, and a 'filled' Found detail
    holding the contact's own email and/or phone, so the field reads unconfirmed."""
    [run] = run_sql(url, "insert into find_runs (contact_id, started_by, automatic, state, started_at, finished_at)"
                         " values (%s, null, true, 'done', bd_now(), bd_now()) returning id", (cid,))
    rid = run["id"] if isinstance(run, dict) else run[0]
    for kind in kinds:
        value = "lower(btrim(email))" if kind == "email" else "phone_e164"
        run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason, status)"
                     " select id, %s, %s, " + value + ", %s, %s, 'From the search.', 'filled' from contacts where id = %s",
                (rid, kind, source, found, cid))


def intents(url):
    return [tuple(r.values()) if isinstance(r, dict) else tuple(r)
            for r in run_sql(url, "select user_id, contact_id, phone from bd.call_intents order by id")]


def detail_id(url, cid):
    [r] = run_sql(url, "select id from found_details where contact_id = %s", (cid,))
    return r["id"] if isinstance(r, dict) else r[0]


def focused_inside(pg, selector):
    """The focus is on `selector` or inside it (never left on the page's body)."""
    return pg.evaluate("s => { const a = document.activeElement; return !!(a && a.closest && a.closest(s)); }", selector)


def lines_of(el):
    """How many lines `el`'s text takes, about: its height over its font size (a line is 1.2 to 1.5 of it)."""
    return el.evaluate("e => e.getBoundingClientRect().height / parseFloat(getComputedStyle(e).fontSize)")


def wait_for(fn, want, seconds=8.0):
    end = time.monotonic() + seconds
    got = fn()
    while got != want and time.monotonic() < end:
        time.sleep(0.1)
        got = fn()
    return got


def colours(locator):
    return locator.evaluate("el => { const s = getComputedStyle(el); return [s.color, s.backgroundColor]; }")


def box(pg):
    return pg.get_by_role("dialog", name=re.compile("not confirmed"))


def button_names(dlg):
    return [b.get_attribute("aria-label") or b.inner_text() for b in dlg.get_by_role("button").all()]


def tip(pg):
    return pg.locator("#bd-tip")


def assert_marked(expect, value, words, name, kind="phone"):
    """`value` (a .unc-val) is on show in the caution style, its warning sign a real button named for the
    person and the state, with the warning icon (never colour alone)."""
    expect(value).to_be_visible()
    expect(value).to_contain_text(words)
    assert colours(value) == [CAUTION_TEXT, CAUTION_GROUND]
    sign = value.locator("button.unc-sign")
    expect(sign).to_have_accessible_name(name + "'s " + kind + ": found by search, not confirmed. Open to confirm.")
    expect(sign.locator("svg")).to_have_count(1)
    return sign


def big_enough(sign, viewport):
    if viewport is PHONE_375:
        r = sign.bounding_box()
        assert r["width"] >= 44 and r["height"] >= 44, r


def one_line(value):
    """The number is never broken across lines ("913-555- / 0101")."""
    text = value.locator(".unc-text")
    assert text.evaluate("el => el.getClientRects().length === 1 && el.getBoundingClientRect().height < 30"), \
        text.evaluate("el => el.getBoundingClientRect().height")


def below(upper, lower):
    settled(upper.page)
    u = upper.bounding_box()
    assert u["y"] + u["height"] <= lower.bounding_box()["y"] + 1


def inside(outer, inner):
    """`inner` sits inside `outer`'s box (it does not run over the next column or the screen's edge).

    Read once the layout has settled: the rows can land inside the 200ms slide of <body>'s margin-left that
    auth.js plays when it draws the sidebar, every column moving as it goes, and the two boxes are read a
    few ms apart (CI once read the cell before the slide's last frames and the value after them)."""
    settled(outer.page)
    o, i = outer.bounding_box(), inner.bounding_box()
    assert i["x"] >= o["x"] - 1 and i["x"] + i["width"] <= o["x"] + o["width"] + 1, (o, i)


def mark_in_place(pg):
    """A flag on the window: still there afterwards means the page was not reloaded."""
    pg.evaluate("() => { window.__same_page = 1; }")


def same_page(pg):
    return pg.evaluate("() => window.__same_page === 1")


# ── the Contacts page ────────────────────────────────────────────────────────────────────────────
def contacts(page_as, email, viewport=DESKTOP, company=PRAIRIE, open_by_click=False, touch=False):
    open_, _url = page_as
    if open_by_click:
        pg = open_("/bd/contacts.html", email, viewport, touch)
        pg.locator('#ct-list .ct-acct[data-acct="%d"]' % company).wait_for(timeout=15000)
        pg.locator("#ct-a-bd-%d" % company).click()
    else:
        pg = open_("/bd/contacts.html?company=%d" % company, email, viewport, touch)
    pg.locator('.ct-acct.is-open[data-acct="%d"] .ct-person' % company).first.wait_for(timeout=15000)
    return pg


def person(pg, cid):
    return pg.locator('.ct-person[data-contact="%d"]' % cid)


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
@pytest.mark.parametrize("open_by_click", [True, False], ids=["list", "company-view"])
def test_a_contacts_row_marks_an_unconfirmed_phone_and_email(page_as, expect, viewport, open_by_click):
    """Wide: the phone cell and the email cell. Phone width: the phone line under the name (the email stays
    hidden there, settled question 21). The same in the list and in the company view (?company=)."""
    _open, url = page_as
    mark(url, DANA, "phone", "email", source=DANA_PAGE, found=True)
    pg = contacts(page_as, AVERY, viewport, open_by_click=open_by_click)
    row = person(pg, DANA)
    if viewport is DESKTOP:
        phone = row.locator(".ct-p-phone .unc-val")
        assert_marked(expect, phone, DANA_PHONE, "Dana Whitlow")
        one_line(phone)
        inside(row.locator(".ct-p-phone"), phone)                                   # within its column
        expect(phone.locator("a")).to_have_attribute("href", DANA_TEL)             # the number still calls
        email = row.locator(".ct-p-email .unc-val")
        assert_marked(expect, email, DANA_EMAIL, "Dana Whitlow", "email")
        expect(row.locator("a.ct-p-mail")).to_have_count(0)                         # text, not a Gmail link
        expect(row.locator(".ct-p-sub-phone")).to_be_hidden()
        # The phone-width line is not drawn as well: one phone and one email on show, one sign each.
        expect(row.locator(".ct-p-uphone")).to_be_hidden()
        expect(row.locator(".unc-val:visible")).to_have_count(2)
        expect(row.locator("button.unc-sign:visible")).to_have_count(2)
    else:
        # The phone line under the name: its own line, the sign and the whole number on it.
        line = row.locator(".ct-p-uphone .unc-val")
        big_enough(assert_marked(expect, line, DANA_PHONE, "Dana Whitlow"), viewport)
        one_line(line)
        below(row.locator(".ct-p-name"), line)
        expect(row.locator(".ct-p-sub-phone")).to_be_hidden()
        expect(row.locator(".ct-p-phone")).to_be_hidden()
        expect(row.locator(".ct-p-email")).to_be_hidden()
        inside(row, line)
    # A normal value beside it has no sign: Rory (22), at the same company.
    expect(person(pg, 22).locator(".unc-val")).to_have_count(0)


def test_a_contacts_row_marks_a_value_with_no_page_too(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "email")                                                        # a co-worker guess
    pg = contacts(page_as, AVERY)
    email = person(pg, DANA).locator(".ct-p-email .unc-val")
    sign = assert_marked(expect, email, DANA_EMAIL, "Dana Whitlow", "email")
    sign.hover()
    expect(tip(pg)).to_have_text(GUESS_WORDS)
    expect(person(pg, DANA).locator(".ct-p-phone .unc-val")).to_have_count(0)       # her phone is normal


def test_a_contacts_rows_words_show_on_hover_keyboard_focus_and_tap(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = contacts(page_as, AVERY)
    sign = person(pg, DANA).locator(".ct-p-phone button.unc-sign")
    sign.hover()
    expect(tip(pg)).to_have_text(PAGE_WORDS)
    pg.mouse.move(0, 0)
    expect(tip(pg)).to_be_hidden()
    pg.keyboard.press("Shift")
    sign.focus()
    expect(tip(pg)).to_have_text(PAGE_WORDS)
    expect(sign).to_have_attribute("aria-describedby", re.compile("bd-tip"))

    pg = contacts(page_as, AVERY, PHONE_375, touch=True)
    person(pg, DANA).locator(".ct-p-uphone button.unc-sign").tap()
    expect(tip(pg)).to_have_text(PAGE_WORDS)
    expect(box(pg)).to_be_visible()


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_the_contacts_sign_opens_the_confirm_box_and_confirmed_turns_the_row_normal_in_place(page_as, expect, viewport):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = contacts(page_as, AVERY, viewport)
    mark_in_place(pg)
    cell = ".ct-p-phone" if viewport is DESKTOP else ".ct-p-uphone"
    sign = person(pg, DANA).locator(cell + " button.unc-sign")
    sign.click()
    dlg = box(pg)
    expect(dlg).to_be_visible()
    expect(dlg).to_contain_text(PAGE_WORDS)
    expect(dlg).to_contain_text(DANA_PHONE)
    link = dlg.locator("a.unc-pop-src")
    expect(link).to_have_attribute("href", DANA_PAGE)
    expect(link).to_have_attribute("target", "_blank")
    assert button_names(dlg) == ["Close", "Confirmed", "Wrong, remove"]
    pg.keyboard.press("Escape")
    expect(dlg).to_have_count(0)
    expect(sign).to_be_focused()

    sign.click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(box(pg)).to_have_count(0)
    row = person(pg, DANA)
    expect(row.locator(".unc-val")).to_have_count(0)
    expect(row.locator(".ct-p-phone" if viewport is DESKTOP else ".ct-p-sub-phone")).to_contain_text(DANA_PHONE)
    expect(pg.locator(".toast").last).to_contain_text("Phone confirmed.")
    assert same_page(pg), "the row changed in place, the page was not loaded again"
    [r] = run_sql(url, "select status from found_details where contact_id = %s", (DANA,))
    assert (r["status"] if isinstance(r, dict) else r[0]) == "used"


def test_the_contacts_wrong_remove_empties_the_email_cell_in_place(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "email", source=DANA_PAGE, found=True)
    pg = contacts(page_as, AVERY)
    mark_in_place(pg)
    person(pg, DANA).locator(".ct-p-email button.unc-sign").click()
    box(pg).get_by_role("button", name="Wrong, remove").click()
    expect(box(pg)).to_have_count(0)
    expect(person(pg, DANA).locator(".ct-p-email")).to_have_text("No email")
    expect(pg.locator(".toast").last).to_contain_text("Email removed.")
    assert same_page(pg)
    [r] = run_sql(url, "select email from contacts where id = %s", (DANA,))
    assert (r["email"] if isinstance(r, dict) else r[0]) is None


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_a_bd_manager_sees_the_contacts_box_with_no_buttons(page_as, expect, viewport):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = contacts(page_as, DEVON, viewport)
    cell = ".ct-p-phone" if viewport is DESKTOP else ".ct-p-uphone"
    sign = person(pg, DANA).locator(cell + " button.unc-sign")
    expect(sign).to_have_accessible_name("Dana Whitlow's phone: found by search, not confirmed. Open to see where it came from.")
    sign.click()
    dlg = box(pg)
    expect(dlg).to_contain_text(PAGE_WORDS)
    expect(dlg.locator("a.unc-pop-src")).to_have_attribute("href", DANA_PAGE)
    assert button_names(dlg) == ["Close"]


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_a_search_matched_row_still_marks_the_unconfirmed_value(page_as, expect, viewport):
    """The matched row is already pale yellow (the caution ground): the value keeps a bronze outline and its
    sign (settled question 22)."""
    _open, url = page_as
    mark(url, DANA, "phone", "email", source=DANA_PAGE, found=True)
    open_, _url = page_as
    pg = open_("/bd/contacts.html?q=Dana%20Whitlow", AVERY, viewport)
    row = pg.locator('.ct-person.is-match[data-contact="%d"]' % DANA)
    row.wait_for(timeout=15000)
    assert colours(row)[1] == CAUTION_GROUND
    cells = [".ct-p-phone", ".ct-p-email"] if viewport is DESKTOP else [".ct-p-uphone"]
    for cell in cells:
        value = row.locator(cell + " .unc-val")
        expect(value).to_be_visible()
        expect(value.locator("button.unc-sign")).to_be_visible()
        outline = value.evaluate("el => getComputedStyle(el).boxShadow")
        assert CAUTION_TEXT in outline, outline                                    # a solid bronze line
    # ... and stronger than outside a match, where the ground alone sets it apart.
    pg2 = contacts(page_as, AVERY, viewport)
    plain = person(pg2, DANA).locator((cells[0]) + " .unc-val").evaluate("el => getComputedStyle(el).boxShadow")
    assert CAUTION_TEXT not in plain, plain


def test_calling_an_unconfirmed_phone_from_the_contacts_page_still_records_the_call(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = contacts(page_as, AVERY)
    row = person(pg, DANA)
    icon = row.locator(".ct-p-call a.btn-call")
    expect(icon).to_have_attribute("href", DANA_TEL)
    expect(icon).to_have_accessible_name("Call Dana Whitlow, " + DANA_PHONE + ", not confirmed")
    before = pg.url
    row.locator(".ct-p-phone .unc-val a").click()                                  # the number itself
    assert pg.url == before
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]
    run_sql(url, "delete from call_intents")
    icon.click()
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]


# ── This Week's 10 ───────────────────────────────────────────────────────────────────────────────
def week(page_as, email, viewport=DESKTOP, path="/bd/", touch=False):
    open_, _url = page_as
    pg = open_(path, email, viewport, touch)
    wait_week(pg)
    return pg


def open_row(pg, task):
    t = pg.locator("#wk-t-%d" % task)
    if t.get_attribute("aria-expanded") != "true":
        t.click()


def person_line(pg, task, cid):
    return pg.locator('[data-task="%d"] [data-person="%d"]' % (task, cid))


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_a_persons_line_on_this_week_marks_an_unconfirmed_phone(page_as, expect, viewport):
    """The phone is its own piece of markup on the line ("Title · 913-555-0101"), in the caution style
    with the sign; the person's Call button says "not confirmed" and still calls."""
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = week(page_as, AVERY, viewport)
    open_row(pg, DANA_TASK)
    line = person_line(pg, DANA_TASK, DANA)
    # Wide: after the title, on the name's line. A phone: a line of its own under the name, beside nothing.
    value = line.locator((".wk-p-sub" if viewport is DESKTOP else ".wk-p-uphone") + " .unc-val")
    big_enough(assert_marked(expect, value, DANA_PHONE, "Dana Whitlow"), viewport)
    one_line(value)
    inside(line, value)
    expect(line.locator(".unc-val:visible")).to_have_count(1)
    call = line.locator('[data-act="call"]')
    expect(call).to_have_attribute("href", DANA_TEL)
    expect(call).to_have_accessible_name("Call Dana Whitlow, " + DANA_PHONE + ", not confirmed")


def test_a_normal_phone_on_this_week_is_its_own_markup_with_no_sign(page_as, expect):
    pg = week(page_as, AVERY)
    open_row(pg, DANA_TASK)
    line = person_line(pg, DANA_TASK, DANA)
    expect(line.locator(".wk-p-sub .wk-phone")).to_have_text(DANA_PHONE)
    expect(line.locator(".unc-val")).to_have_count(0)
    expect(line.locator('[data-act="call"]')).to_have_accessible_name("Call Dana Whitlow, " + DANA_PHONE)
    expect(pg.locator("#wk-next .wk-call")).to_have_accessible_name("Call " + NORA_PHONE)


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_next_ups_call_carries_the_warning_icon_and_still_calls(page_as, expect, viewport):
    """Settled question 20: the sign is an icon inside "Call <number>", with "not confirmed" in its spoken
    label; not a separate button. Pressing it still opens the after-a-call sheet and records the call."""
    _open, url = page_as
    mark(url, NORA, "phone")
    pg = week(page_as, AVERY, viewport)
    call = pg.locator("#wk-next .wk-call")
    expect(call).to_have_accessible_name("Call " + NORA_PHONE + ", not confirmed")
    expect(call.locator(".unc-call svg")).to_have_count(1)
    expect(call.locator("button")).to_have_count(0)
    expect(call).to_have_attribute("href", "tel:+17855550111")
    call.click()
    expect(pg.locator("#call-sheet")).to_be_visible()
    assert wait_for(lambda: intents(url), [(1, NORA, "+17855550111")]) == [(1, NORA, "+17855550111")]


def test_the_dot_before_an_unconfirmed_phone_stays_with_it(page_as, expect):
    """"Plant Manager · [sign 785-555-0111]": when the line wraps, the dot goes down with the phone, never
    left alone at the end of the title's line."""
    _open, url = page_as
    for cid in AVERYS:
        mark(url, cid, "phone")
    pg = week(page_as, AVERY)
    subs = pg.locator(".wk-p-subphone:visible")
    expect(subs.first).to_be_visible()
    for i in range(subs.count()):
        s = subs.nth(i)
        if s.locator(".unc-val").count():
            assert s.evaluate("el => el.getClientRects().length") == 1, s.inner_text()


def test_calling_an_unconfirmed_phone_from_a_persons_line_still_records_the_call(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "phone")
    pg = week(page_as, AVERY)
    open_row(pg, DANA_TASK)
    before = pg.url
    person_line(pg, DANA_TASK, DANA).locator('[data-act="call"]').click()
    assert pg.url == before
    expect(pg.locator("#call-sheet")).to_be_visible()                              # log it, as before
    assert wait_for(lambda: intents(url), [(1, DANA, "+19135550101")]) == [(1, DANA, "+19135550101")]


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_the_read_only_row_and_next_ups_phone_line_mark_an_unconfirmed_phone(page_as, expect, viewport):
    """A manager looks at Avery's week: the read-only row's phone, and Next up's phone line, each in the
    caution style with a sign that opens the box with no buttons."""
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    mark(url, NORA, "phone")
    pg = week(page_as, DEVON, viewport, "/bd/?owner=1")
    row = pg.locator('.wk-co.is-readonly[data-task="%d"]' % DANA_TASK)
    value = row.locator(".wk-row-meta .unc-val")
    expect(value).to_be_visible()
    expect(value).to_contain_text(DANA_PHONE)
    assert colours(value) == [CAUTION_TEXT, CAUTION_GROUND]
    sign = value.locator("button.unc-sign")
    expect(sign).to_have_accessible_name("Dana Whitlow's phone: found by search, not confirmed. Open to see where it came from.")
    big_enough(sign, viewport)
    inside(row, value)
    if viewport is PHONE_375:
        # The phone and its 44px sign take a line of their own under the company, which keeps its width.
        below(row.locator(".wk-who"), value)
        assert lines_of(row.locator(".wk-co-name")) < 2.2, lines_of(row.locator(".wk-co-name"))
    expect(row.locator(".wk-co-toggle")).to_have_attribute("aria-expanded", "false")
    sign.click()
    expect(row.locator(".wk-co-toggle")).to_have_attribute("aria-expanded", "false")   # the sign, not the row
    dlg = box(pg)
    expect(dlg).to_contain_text(PAGE_WORDS)
    assert button_names(dlg) == ["Close"]
    pg.keyboard.press("Escape")
    expect(dlg).to_have_count(0)

    nxt = pg.locator("#wk-next .wk-next-phone .unc-val")
    expect(nxt).to_be_visible()
    expect(nxt).to_contain_text(NORA_PHONE)
    assert colours(nxt) == [CAUTION_TEXT, CAUTION_GROUND]
    expect(nxt.locator("button.unc-sign")).to_have_accessible_name(
        "Nora Lindqvist's phone: found by search, not confirmed. Open to see where it came from.")
    nxt.locator("button.unc-sign").click()
    expect(box(pg)).to_contain_text(NORA_PHONE)
    assert button_names(box(pg)) == ["Close"]


def test_a_managers_opened_row_marks_the_persons_line(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = week(page_as, DEVON, DESKTOP, "/bd/?owner=1")
    open_row(pg, DANA_TASK)
    value = person_line(pg, DANA_TASK, DANA).locator(".wk-p-sub .unc-val")
    one_line(value)
    expect(value).to_be_visible()
    expect(value.locator("button.unc-sign")).to_have_accessible_name(re.compile("Open to see where it came from"))


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_next_weeks_preview_rows_mark_an_unconfirmed_phone(page_as, expect, viewport):
    """The admin builds Avery's next list, so the week reads finished and offers "See next week's 10"; every
    one of Avery's phones is unconfirmed, so each preview row's phone carries the sign."""
    _open, url = page_as
    for cid in AVERYS:
        mark(url, cid, "phone")
    pg = week(page_as, EMERY, viewport, "/bd/?owner=1")
    assert post_status(pg, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    reload_week(pg)
    pg.locator('[data-act="next-week"]').click()
    rows = pg.locator("#wk-preview [data-preview-task]")
    expect(rows.first).to_be_visible()
    for i in range(rows.count()):
        value = rows.nth(i).locator(".wk-row-meta .unc-val")
        expect(value).to_be_visible()
        assert colours(value) == [CAUTION_TEXT, CAUTION_GROUND]
        big_enough(value.locator("button.unc-sign"), viewport)
        inside(rows.nth(i), value)
        if viewport is PHONE_375:
            below(rows.nth(i).locator(".wk-who"), value)
            name = rows.nth(i).locator(".wk-co-name")
            assert lines_of(name) < 3.4, (name.inner_text(), lines_of(name))          # never 3 or 4 lines
    rows.first.locator("button.unc-sign").click()
    assert button_names(box(pg)) == ["Close", "Confirmed", "Wrong, remove"]


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_confirmed_on_a_preview_row_turns_it_normal_in_place_and_keeps_the_focus_there(page_as, expect, viewport):
    """Next week's 10 is a list of its own (no person line, no Next up while it shows): Confirmed turns the
    row's phone normal where it is, and the focus stays on that row, not the top of the page."""
    _open, url = page_as
    for cid in AVERYS:
        mark(url, cid, "phone")
    pg = week(page_as, EMERY, viewport, "/bd/?owner=1")
    assert post_status(pg, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    reload_week(pg)
    pg.locator('[data-act="next-week"]').click()
    first = pg.locator("#wk-preview [data-preview-task]").first
    expect(first).to_be_visible()
    tid = first.get_attribute("data-preview-task")
    row = pg.locator('#wk-preview [data-preview-task="%s"]' % tid)
    n = pg.locator("#wk-preview .unc-val").count()
    mark_in_place(pg)
    row.locator("button.unc-sign").click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(box(pg)).to_have_count(0)
    expect(row.locator(".unc-val")).to_have_count(0)
    expect(row.locator(".wk-row-meta .wk-phone")).to_be_visible()
    expect(pg.locator("#wk-preview .unc-val")).to_have_count(n - 1)
    expect(pg.locator(".toast").last).to_contain_text("Phone confirmed.")
    assert same_page(pg)
    assert wait_for(lambda: focused_inside(pg, '#wk-preview [data-preview-task="%s"]' % tid), True), \
        pg.evaluate("() => document.activeElement && document.activeElement.outerHTML.slice(0, 120)")


def test_an_archived_task_contact_gets_no_confirm_buttons_after_the_refusal(page_as, expect):
    """Their company archived mid-week, a task's person still shows on the row. Confirmed is refused (the contact is
    archived), the page reads the person again, and the box then offers no Confirmed: no loop."""
    open_, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = week(page_as, AVERY)
    open_row(pg, DANA_TASK)
    # An archive is the company's (#1017): Dana's, behind the page's back.
    run_sql(url, "update companies set archived_at = bd_now() where id = (select company_id from contacts where id = %s)",
            (DANA,))
    open_.expected.append((409, "/api/bd/contacts/%d/found-details/%d/confirm-value" % (DANA, detail_id(url, DANA))))
    person_line(pg, DANA_TASK, DANA).locator("button.unc-sign:visible").click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(pg.locator(".toast").last).to_contain_text("archived")
    sign = person_line(pg, DANA_TASK, DANA).locator("button.unc-sign:visible")
    expect(sign).to_have_accessible_name(re.compile("Open to see where it came from"))
    sign.click()
    assert button_names(box(pg)) == ["Close"]


@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_confirmed_on_this_week_turns_the_line_normal_in_place(page_as, expect, viewport):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = week(page_as, AVERY, viewport)
    open_row(pg, DANA_TASK)
    mark_in_place(pg)
    line = person_line(pg, DANA_TASK, DANA)
    line.locator("button.unc-sign:visible").click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(box(pg)).to_have_count(0)
    expect(line.locator(".unc-val")).to_have_count(0)
    expect(line.locator(".wk-p-sub .wk-phone")).to_have_text(DANA_PHONE)
    expect(line.locator('[data-act="call"]')).to_have_accessible_name("Call Dana Whitlow, " + DANA_PHONE)
    expect(pg.locator("#wk-t-%d" % DANA_TASK)).to_have_attribute("aria-expanded", "true")    # still open
    expect(line.locator(".wk-p-name")).to_be_focused()                                      # back on her line
    expect(pg.locator(".toast").last).to_contain_text("Phone confirmed.")
    assert same_page(pg)


def test_wrong_remove_on_this_week_takes_the_phone_off_the_line_in_place(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = week(page_as, AVERY)
    open_row(pg, DANA_TASK)
    mark_in_place(pg)
    line = person_line(pg, DANA_TASK, DANA)
    line.locator("button.unc-sign:visible").click()
    box(pg).get_by_role("button", name="Wrong, remove").click()
    expect(box(pg)).to_have_count(0)
    expect(line.locator(".wk-phone")).to_have_count(0)
    expect(line.locator(".wk-nophone")).to_have_text("No phone")
    expect(pg.locator(".toast").last).to_contain_text("Phone removed.")
    assert same_page(pg)


def test_this_weeks_words_show_on_a_tap(page_as, expect):
    _open, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = week(page_as, AVERY, PHONE_375, touch=True)
    open_row(pg, DANA_TASK)
    person_line(pg, DANA_TASK, DANA).locator("button.unc-sign:visible").tap()
    expect(tip(pg)).to_have_text(PAGE_WORDS)
    expect(box(pg)).to_be_visible()


# ── the contact page's Call buttons (settled question 20) ────────────────────────────────────────
@pytest.mark.parametrize("viewport", WIDTHS, ids=WIDTH_IDS)
def test_the_contact_pages_call_buttons_carry_the_warning_icon(page_as, expect, viewport):
    """The Next step card's Call and, on a phone, the call bar at the foot of the page."""
    open_, url = page_as
    mark(url, DANA, "phone", source=DANA_PAGE, found=True)
    pg = open_("/bd/contact.html?id=%d" % DANA, AVERY, viewport)
    pg.locator("#cd-title").wait_for(timeout=15000)
    calls = pg.locator(".cd-call:visible")
    expect(calls.first).to_be_visible()
    for i in range(calls.count()):
        c = calls.nth(i)
        expect(c).to_have_accessible_name("Call " + DANA_PHONE + ", not confirmed")
        expect(c.locator(".unc-call svg")).to_have_count(1)
        expect(c).to_have_attribute("href", DANA_TEL)
    if viewport is PHONE_375:
        expect(pg.locator(".cd-callbar .cd-call")).to_be_visible()
