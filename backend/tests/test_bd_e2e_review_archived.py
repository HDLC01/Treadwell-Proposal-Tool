"""Potential BD Contacts 7/9 (#1029, spec #1022 decided 1): people at an Archived account on /bd/review.html, in a
real Chromium against the live app on the fixture seed, the sent-proposal people provider faked at the one hook BD
reads (tests/_bd_e2e_server.py), as tests/test_bd_e2e_review_add.py does.

A person who is a BD contact at an Archived account, and a new person whose company is one, show on To review
marked "<Company> is archived in BD", with no Add to BD. In its place "Restore <Company> first", a link to the
Contacts page's Archived tab opened on that account, for the account's owner and BD admins; the note alone for
everyone else. Both keep Edit and Not a BD contact (spec decision 1 replaces Add to BD only). The card follows
the account on every load.

    12 Cottonwood & Sons Paving   Avery's: Marisa Cole (23), marisa@cottonwoodpaving.example.com, alone there.
                                  Archived here by SQL (the archive's own route is tests/test_bd_account_archive.py's).
    Ivy Ruiz                      ivy.ruiz@cottonwoodpaving.example.com: nobody in BD; the domain's account is 12.
    Mia Thornton                  a live card beside them, Add to BD as usual.

BD logins: Avery Quill (salesperson, 1, the account's owner), Blair Fenn (salesperson, 2), Devon Hale (manager),
Emery Stoll (admin). Everything is made up.
"""
import os
import pathlib

import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, require_playwright, run_sql, set_sent_proposals, sideways

AVERY = "avery.quill@example.com"         # salesperson, Cottonwood's owner
BLAIR = "blair.fenn@example.com"          # salesperson, not the owner
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
PHONE = {"width": 375, "height": 812}
COTTON = 12
NOTE = "Cottonwood & Sons Paving is archived in BD"
RESTORE = "Restore Cottonwood & Sons Paving first"
MARISA, IVY, MIA = ("marisa@cottonwoodpaving.example.com", "ivy.ruiz@cottonwoodpaving.example.com",
                    "mia.thornton@switchgrass.example.com")
# Screenshots for the PR (desktop 1280 and phone 375): BD_SHOTS_DIR, when set.
SHOTS = os.environ.get("BD_SHOTS_DIR")


def line(email, sent_at, project_id, project_name, **kw):
    out = {"project_id": project_id, "project_name": project_name, "scope_name": None, "pipeline": "direct",
           "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting", "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    line(MARISA, "2026-10-28T15:00:00+00:00", "p-21", "Yard Resurface", name="Marisa Cole"),
    line(IVY, "2026-10-27T15:00:00+00:00", "p-22", "Shop Apron", name="Ivy Ruiz", phone="816-555-0190"),
    line(MIA, "2026-10-16T14:30:00+00:00", "p-1", "Warehouse 2 Sealer", name="Mia Thornton", phone="816-555-0182"),
]


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def set_archived(url, archived):
    run_sql(url, "update bd.companies set archived_at = case when %s then now() end,"
                 " archived_by = case when %s then 5 end where id = %s", (archived, archived, COTTON))


@pytest.fixture
def page_as(env):
    base, url, b = env
    opened = []
    set_archived(url, True)

    def _open(email=AVERY, viewport=DESKTOP):
        set_sent_proposals(base, ROWS, "live")
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        pg = p.open_signed_in("/bd/review.html")
        pg.locator("#rv-body[aria-busy=false]").wait_for(timeout=15000)
        return p, pg
    yield _open
    set_archived(url, False)
    run_sql(url, "delete from bd.potential_contacts")
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == [], p.bd_errors()
        p.close()


def card_of(pg, email):
    """The person's card in the first project box they are under (#1092: a person on two proposals has a
    card under each box; test_bd_e2e_review_projects.py checks both)."""
    return pg.locator('#rv-body .rv-card[data-email="%s"]' % email).first


def words(loc):
    return [" ".join(t.split()) for t in loc.all_inner_texts()]


def shot(pg, name):
    if SHOTS:
        pg.evaluate("() => Promise.all(document.getAnimations().map(a => a.finished.catch(() => null)))")
        pg.wait_for_timeout(300)
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(pathlib.Path(SHOTS) / name), full_page=True)


def buttons(card):
    return words(card.locator("button"))


# ── the account's owner ──────────────────────────────────────────────────────────────────────────
def test_the_owner_sees_the_note_and_restore_first_in_place_of_add(page_as, expect):
    _, pg = page_as(AVERY)
    expect(pg.locator("#rv-views")).to_contain_text("To review 3")
    marisa, ivy = card_of(pg, MARISA), card_of(pg, IVY)
    expect(marisa.locator(".rv-company-note")).to_have_text(NOTE)
    expect(ivy.locator(".rv-company-note")).to_have_text(NOTE)
    # a BD contact there: Edit and Not a BD contact stay, Add is the link
    assert buttons(marisa) == ["Edit", "Not a BD contact"]
    link = marisa.get_by_role("link", name=RESTORE)
    assert link.get_attribute("href") == "/bd/contacts.html?tab=archived&company=%d" % COTTON
    # a new person there: Edit and Not a BD contact stay, Add is the link
    assert buttons(ivy) == ["Edit", "Not a BD contact"]
    expect(ivy.get_by_role("link", name=RESTORE)).to_have_count(1)
    expect(ivy.get_by_role("button", name="Add Ivy Ruiz to BD")).to_have_count(0)
    # the live card beside them is as before
    assert buttons(card_of(pg, MIA)) == ["Edit", "Not a BD contact", "Add as maintenance", "Add to BD"]   # #1091
    shot(pg, "review-archived-owner-desktop.png")


def test_restore_first_opens_the_archived_tab_on_the_account(page_as, expect):
    _, pg = page_as(AVERY)
    card_of(pg, MARISA).get_by_role("link", name=RESTORE).click()
    pg.wait_for_url("**/bd/contacts.html**")
    expect(pg.locator("#ct-tab-archived")).to_have_attribute("aria-selected", "true", timeout=15000)
    expect(pg.locator("#ct-a-archived-%d" % COTTON)).to_be_visible(timeout=15000)
    expect(pg.get_by_role("button", name="Restore Cottonwood & Sons Paving")).to_be_visible()


# ── who sees the link ────────────────────────────────────────────────────────────────────────────
def test_another_salesperson_reads_the_note_alone(page_as, expect):
    _, pg = page_as(BLAIR)
    marisa, ivy = card_of(pg, MARISA), card_of(pg, IVY)
    expect(marisa.locator(".rv-company-note")).to_have_text(NOTE)
    expect(pg.locator("#rv-body a.rv-restore")).to_have_count(0)
    assert buttons(marisa) == ["Edit", "Not a BD contact"], "no Add, and no link: not the owner"
    assert buttons(ivy) == ["Edit", "Not a BD contact"], "no Add, and no link: not the owner"
    shot(pg, "review-archived-other-salesperson-desktop.png")


def test_an_admin_sees_the_link_and_no_owner_picker_on_those_cards(page_as, expect):
    _, pg = page_as(EMERY)
    expect(card_of(pg, MARISA).get_by_role("link", name=RESTORE)).to_have_count(1)
    expect(card_of(pg, IVY).get_by_role("link", name=RESTORE)).to_have_count(1)
    expect(card_of(pg, IVY).locator("select")).to_have_count(0)
    expect(card_of(pg, MIA).get_by_label("Owner")).to_have_count(1)


def test_a_manager_reads_the_note_with_no_buttons_or_link(page_as, expect):
    _, pg = page_as(DEVON)
    expect(card_of(pg, MARISA).locator(".rv-company-note")).to_have_text(NOTE)
    expect(card_of(pg, IVY).locator(".rv-company-note")).to_have_text(NOTE)
    assert pg.locator("#rv-body button, #rv-body select, #rv-body a.rv-restore").count() == 0


# ── the card follows the account ─────────────────────────────────────────────────────────────────
def test_after_a_restore_the_contact_leaves_and_the_new_person_can_be_added(env, page_as, expect):
    _, pg = page_as(AVERY)
    expect(card_of(pg, MARISA)).to_have_count(1)
    set_archived(env[1], False)
    pg.reload()
    pg.locator("#rv-body[aria-busy=false]").wait_for(timeout=15000)
    expect(card_of(pg, MARISA)).to_have_count(0)
    ivy = card_of(pg, IVY)
    expect(ivy.locator(".rv-company-note")).to_have_text("Cottonwood & Sons Paving is already in BD")
    # #1091: a BD account again, so one "Add to <Company>" that joins it as it is
    expect(ivy.get_by_role("button", name="Add Ivy Ruiz to Cottonwood & Sons Paving")).to_be_visible()
    expect(ivy.locator(".rv-kind")).to_have_text("BD account")
    expect(pg.locator("#rv-body a.rv-restore")).to_have_count(0)


# ── on a phone ───────────────────────────────────────────────────────────────────────────────────
def test_on_a_phone_the_archived_cards_fit_and_the_link_is_big_enough(page_as, expect):
    _, pg = page_as(AVERY, viewport=PHONE)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    links = pg.locator("#rv-body a.rv-restore")
    expect(links).to_have_count(2)
    for i in range(links.count()):
        bb = links.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, (i, bb)
    shot(pg, "review-archived-owner-phone.png")


def test_on_a_narrow_phone_a_long_company_name_wraps_inside_the_card(page_as, expect):
    """"Restore Cottonwood & Sons Paving first" is wider than a 320px phone on one line (and on CI's
    fonts, wider than 375px): the link wraps its text instead of spilling past the card."""
    _, pg = page_as(AVERY, viewport={"width": 320, "height": 700})
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    links = pg.locator("#rv-body a.rv-restore")
    expect(links).to_have_count(2)
    for i in range(links.count()):
        bb = links.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= 320.5, (i, bb)
    shot(pg, "review-archived-owner-phone-320.png")
