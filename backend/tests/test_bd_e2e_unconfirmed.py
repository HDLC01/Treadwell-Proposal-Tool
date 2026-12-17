"""Unconfirmed email and Unconfirmed phone on the contact page (#1066, spec #1064), in a real Chromium against the
live app on the fixture seed (tests/test_bd_e2e_find_email.py's set-up: Find email on, the routes not stubbed).

The Nightly search (#1069) is not built yet, so each test writes what it will leave behind by SQL, the way the
Find email browser tests write a finished search: an automatic run with no starter, a Found detail with status
'filled', and the same value in the contact's Email or Phone, so the field matches the Found detail.

The fixture seed, Wed 2026-11-04 (bd/ops/fixture_seed.py):
  23 Marisa Cole (Avery's), Cottonwood & Sons Paving: her email is a co-worker guess here
  27 Lena Ortiz (Avery's), Bluestem Logistics: her phone was found on a page here
  Avery Quill (salesperson), Devon Hale (manager). Everything is made up.
"""
import re

import pytest

from _bd_browser import DESKTOP, Page, run_sql
from test_bd_e2e_find_email import AVERY, DEVON, LENA, MARISA, env, expect  # noqa: F401
from _bd_browser import reseed
from test_bd_e2e_admin_help import TouchBrowser

PHONE_375 = {"width": 375, "height": 812}
GUESS = "mcole@cottonwoodpaving.example.com"
LENA_PAGE = "https://bluestem.example.com/contact"
CAUTION_TEXT = "rgb(122, 92, 0)"          # --bd-warn
CAUTION_GROUND = "rgb(253, 246, 227)"     # --bd-warn-bg
GUESS_WORDS = "Found by search, not confirmed. A guess from co-workers' emails."
PAGE_WORDS = "Found by search, not confirmed. Found on bluestem.example.com."


def filled(url, cid, kind, value, field, source=None, found=False):
    [run] = run_sql(url, "insert into find_runs (contact_id, started_by, automatic, state, started_at, finished_at)"
                         " values (%s, null, true, 'done', bd_now(), bd_now()) returning id", (cid,))
    rid = run["id"] if isinstance(run, dict) else run[0]
    [det] = run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason, status)"
                         " values (%s, %s, %s, %s, %s, %s, 'From the search.', 'filled') returning id",
                    (cid, rid, kind, value, source, found))
    run_sql(url, "update contacts set " + kind + " = %s where id = %s", (field, cid))
    return det["id"] if isinstance(det, dict) else det[0]


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    filled(url, MARISA, "email", GUESS, GUESS)
    filled(url, LENA, "phone", "+19135550142", "913-555-0142", source=LENA_PAGE, found=True)
    opened = []

    def _open(cid, email, viewport=DESKTOP, touch=False):
        p = Page(TouchBrowser(b) if touch else b, base, viewport, email=email)
        opened.append(p)
        pg = p.open_signed_in("/bd/contact.html?id=%d" % cid)
        pg.locator("#cd-title").wait_for(timeout=15000)
        return pg
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == [], p.bd_errors()
        p.close()


def field(pg, label):
    return pg.locator("#cd-details .cd-kv-item", has=pg.locator("dt", has_text=re.compile("^" + label + "$"))).locator("dd")


def sign(pg, label):
    return field(pg, label).locator("button.unc-sign")


def tip(pg):
    return pg.locator("#bd-tip")


def box(pg):
    return pg.get_by_role("dialog", name=re.compile("not confirmed"))


def button_names(dlg):
    return [b.get_attribute("aria-label") or b.inner_text() for b in dlg.get_by_role("button").all()]


def colours(locator):
    return locator.evaluate("el => { const s = getComputedStyle(el); return [s.color, s.backgroundColor]; }")


# ── how it looks ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["desktop", "phone"])
def test_an_unconfirmed_email_and_phone_show_in_the_caution_style_with_the_warning_sign(page_as, expect, viewport):
    open_, _url = page_as
    pg = open_(MARISA, AVERY, viewport)
    if viewport is PHONE_375:
        pg.locator("#cd-details-fold summary").click()
    email = field(pg, "Email")
    value = email.locator(".unc-val")
    expect(value).to_contain_text(GUESS)
    assert colours(value) == [CAUTION_TEXT, CAUTION_GROUND]
    s = sign(pg, "Email")
    expect(s).to_have_accessible_name("Marisa Cole's email: found by search, not confirmed. Open to confirm.")
    expect(s.locator("svg")).to_have_count(1)                   # the warning icon, never colour alone
    box_size = s.bounding_box()
    if viewport is PHONE_375:
        assert box_size["width"] >= 44 and box_size["height"] >= 44

    pg = open_(LENA, AVERY, viewport)
    if viewport is PHONE_375:
        pg.locator("#cd-details-fold summary").click()
    phone = field(pg, "Phone").locator(".unc-val")
    expect(phone).to_contain_text("913-555-0142")
    assert colours(phone) == [CAUTION_TEXT, CAUTION_GROUND]
    expect(phone.locator("a.cd-tel")).to_have_attribute("href", "tel:+19135550142")     # calling still works
    expect(sign(pg, "Phone")).to_have_accessible_name("Lena Ortiz's phone: found by search, not confirmed. Open to confirm.")


def test_a_normal_value_has_no_sign(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    expect(field(pg, "Phone").locator(".unc-val")).to_have_count(0)
    expect(pg.locator("#cd-details button.unc-sign")).to_have_count(1)


# ── the hover words ──────────────────────────────────────────────────────────────────────────────
def test_the_words_show_on_mouse_hover_and_keyboard_focus(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    sign(pg, "Email").hover()
    expect(tip(pg)).to_be_visible()
    expect(tip(pg)).to_have_text(GUESS_WORDS)
    pg.mouse.move(0, 0)
    expect(tip(pg)).to_be_hidden()

    pg = open_(LENA, AVERY)
    s = sign(pg, "Phone")
    pg.keyboard.press("Shift")                                  # a key was the last thing pressed
    s.focus()
    expect(tip(pg)).to_have_text(PAGE_WORDS)
    expect(s).to_have_attribute("aria-describedby", re.compile("bd-tip"))


def test_the_words_show_on_a_tap(page_as, expect):
    open_, _url = page_as
    pg = open_(LENA, AVERY, PHONE_375, touch=True)
    pg.locator("#cd-details-fold summary").click()
    sign(pg, "Phone").tap()
    expect(tip(pg)).to_have_text(PAGE_WORDS)
    expect(box(pg)).to_be_visible()


# ── the confirm box ──────────────────────────────────────────────────────────────────────────────
def test_the_box_repeats_the_words_links_the_page_in_a_new_tab_and_escape_returns_to_the_sign(page_as, expect):
    open_, _url = page_as
    pg = open_(LENA, AVERY)
    s = sign(pg, "Phone")
    expect(s).to_have_attribute("aria-expanded", "false")
    s.click()
    dlg = box(pg)
    expect(dlg).to_be_visible()
    expect(s).to_have_attribute("aria-expanded", "true")
    expect(dlg).to_contain_text(PAGE_WORDS)
    expect(dlg).to_contain_text("913-555-0142")
    link = dlg.locator("a.unc-pop-src")
    expect(link).to_have_attribute("href", LENA_PAGE)
    expect(link).to_have_attribute("target", "_blank")
    expect(link).to_have_attribute("rel", re.compile("noopener"))
    assert button_names(dlg) == ["Close", "Confirmed", "Wrong, remove"]
    expect(tip(pg)).to_be_hidden()                              # the box, not the words over it

    pg.keyboard.press("Escape")
    expect(dlg).to_have_count(0)
    expect(s).to_be_focused()
    expect(s).to_have_attribute("aria-expanded", "false")


def test_the_words_stay_hidden_while_the_box_is_open(page_as, expect):
    """The box already says them: pointing at the sign again, or focusing it by keyboard, adds no words over it."""
    open_, _url = page_as
    pg = open_(LENA, AVERY)
    s = sign(pg, "Phone")
    s.click()
    expect(box(pg)).to_be_visible()
    pg.mouse.move(0, 0)
    s.hover()
    pg.wait_for_timeout(600)
    expect(tip(pg)).to_be_hidden()
    pg.keyboard.press("Shift")
    s.focus()
    pg.wait_for_timeout(600)
    expect(tip(pg)).to_be_hidden()
    expect(box(pg)).to_be_visible()


def test_tabbing_out_of_the_box_closes_it_and_returns_to_the_sign(page_as, expect):
    """The box sits at the end of the page: Tab past its last control, or Shift+Tab before its first, closes it
    and puts the focus back on the sign, never in the browser bar or at the far end of the page."""
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    s = sign(pg, "Email")
    s.click()
    dlg = box(pg)
    expect(dlg.get_by_role("button", name="Confirmed")).to_be_focused()
    pg.keyboard.press("Tab")
    expect(dlg.get_by_role("button", name="Wrong, remove")).to_be_focused()
    pg.keyboard.press("Tab")
    expect(dlg).to_have_count(0)
    expect(s).to_be_focused()
    expect(s).to_have_attribute("aria-expanded", "false")

    s.press("Enter")
    expect(dlg.get_by_role("button", name="Confirmed")).to_be_focused()
    pg.keyboard.press("Shift+Tab")
    expect(dlg.get_by_role("button", name="Close")).to_be_focused()
    pg.keyboard.press("Shift+Tab")
    expect(dlg).to_have_count(0)
    expect(s).to_be_focused()


def test_the_box_on_a_phone_is_a_sheet_at_the_bottom(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, AVERY, PHONE_375)
    pg.locator("#cd-details-fold summary").click()
    sign(pg, "Email").click()
    dlg = box(pg)
    expect(dlg).to_be_visible()
    rect = dlg.bounding_box()
    assert abs(rect["y"] + rect["height"] - PHONE_375["height"]) <= 2 and rect["width"] >= PHONE_375["width"] - 2
    for b in dlg.get_by_role("button").all():
        assert b.bounding_box()["height"] >= 44
    expect(dlg.locator("a.unc-pop-src")).to_have_count(0)        # a co-worker guess has no page
    pg = open_(LENA, AVERY, PHONE_375)                           # a found phone links its page
    pg.locator("#cd-details-fold summary").click()
    sign(pg, "Phone").click()
    link = box(pg).locator("a.unc-pop-src")
    expect(link).to_be_visible()
    assert link.bounding_box()["height"] >= 44


def test_confirmed_turns_the_value_normal_and_history_names_who(page_as, expect):
    open_, url = page_as
    pg = open_(MARISA, AVERY)
    sign(pg, "Email").click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(box(pg)).to_have_count(0)
    expect(field(pg, "Email").locator(".unc-val")).to_have_count(0)
    expect(field(pg, "Email")).to_contain_text(GUESS)
    expect(pg.locator(".toast").last).to_contain_text("Email confirmed.")
    line = pg.locator("#cd-history .cd-tl-item.is-event").filter(has_text="Email confirmed")
    expect(line.locator(".cd-tl-note")).to_have_text("Avery Quill confirmed the email " + GUESS + ".")
    expect(line).to_contain_text("A guess, not found on a page.")
    [row] = run_sql(url, "select status from found_details where contact_id = %s", (MARISA,))
    assert (row["status"] if isinstance(row, dict) else row[0]) == "used"


def test_wrong_remove_empties_the_field_and_history_names_who(page_as, expect):
    open_, _url = page_as
    pg = open_(LENA, AVERY)
    sign(pg, "Phone").click()
    box(pg).get_by_role("button", name="Wrong, remove").click()
    expect(box(pg)).to_have_count(0)
    expect(field(pg, "Phone")).to_have_text("None")
    expect(pg.locator(".toast").last).to_contain_text("Phone removed.")
    line = pg.locator("#cd-history .cd-tl-item.is-event").filter(has_text="Phone removed")
    expect(line.locator(".cd-tl-note")).to_have_text("Avery Quill removed the phone 913-555-0142: wrong.")
    expect(line.locator("a.cd-tl-src")).to_have_attribute("href", LENA_PAGE)


def test_a_bd_manager_sees_the_box_with_no_buttons(page_as, expect):
    open_, _url = page_as
    pg = open_(LENA, DEVON)
    s = sign(pg, "Phone")
    expect(s).to_have_accessible_name("Lena Ortiz's phone: found by search, not confirmed. Open to see where it came from.")
    s.click()
    dlg = box(pg)
    expect(dlg).to_contain_text(PAGE_WORDS)
    expect(dlg.locator("a.unc-pop-src")).to_have_attribute("href", LENA_PAGE)
    assert button_names(dlg) == ["Close"]


def test_typing_a_different_email_in_edit_details_turns_it_normal(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    pg.locator('#cd-details [data-act="edit"]').click()
    sheet = pg.locator("#cd-edit-sheet")
    expect(sheet.locator("#cd-f-email")).to_have_value(GUESS)
    sheet.locator("#cd-f-email").fill("marisa.cole@cottonwoodpaving.example.com")
    sheet.locator('[data-act="edit-save"]').click()
    expect(field(pg, "Email")).to_contain_text("marisa.cole@cottonwoodpaving.example.com")
    expect(field(pg, "Email").locator(".unc-val")).to_have_count(0)


# ── the Find email box ───────────────────────────────────────────────────────────────────────────
def test_the_find_email_box_marks_the_filled_detail_with_confirm_and_remove(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    [item] = pg.locator("#cd-find .cd-find-item").all()
    expect(item.locator(".cd-find-filled")).to_have_text("Filled in by the nightly search, not confirmed")
    expect(item.locator("button")).to_have_text(["Confirmed", "Wrong, remove"])
    item.get_by_role("button", name="Confirmed").click()
    expect(field(pg, "Email").locator(".unc-val")).to_have_count(0)
    expect(pg.locator("#cd-find .cd-find-item .cd-find-used")).to_have_text("Used")


def test_the_find_email_box_shows_no_buttons_to_a_bd_manager(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, DEVON)
    [item] = pg.locator("#cd-find .cd-find-item").all()
    expect(item.locator(".cd-find-filled")).to_have_text("Filled in by the nightly search, not confirmed")
    expect(item.locator("button")).to_have_count(0)
