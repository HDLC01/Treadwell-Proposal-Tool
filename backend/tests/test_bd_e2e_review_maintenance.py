"""Potential BD Contacts' Add as maintenance (/bd/review.html, #1091, spec #1089) in a real Chromium against the
live app.

The live app runs on the fixture seed (Wed 2026-11-04) with the sent-proposal people provider faked at the
one hook BD reads (tests/_bd_e2e_server.py), as tests/test_bd_e2e_review_add.py does: each test writes what
the proposal side "sent", and BD does the rest for real. After each test the contacts Add made, their
history, the accounts it made, every decision and the one archive this file makes are cleared, so the next
test starts from the seed.

    Mia Thornton  mia.thornton@switchgrass.example.com  "Switchgrass", not in BD: Add to BD and Add as maintenance
    Jo Park       jo.park@bluestem.example.com          Bluestem Logistics (16), a BD account: one "Add to ..."
    Pat Lund      pat.lund@kawvalley.example.com        Kaw Valley Cold Storage (17), a Maintenance account
    Ivy Ruiz      ivy.ruiz@cottonwoodpaving.example.com Cottonwood & Sons Paving (12), archived here; Avery owns it

BD logins: Avery Quill (salesperson, 1), Blair Fenn (salesperson, 2), Casey Moret (assistant), Devon Hale
(manager), Emery Stoll (admin).
"""
import json
import os
import pathlib

import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, require_playwright, run_sql, set_sent_proposals, sideways

AVERY = "avery.quill@example.com"         # salesperson
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
ADD = "/api/bd/review/candidates/add"
PHONE = {"width": 375, "height": 812}

MIA = "mia.thornton@switchgrass.example.com"
JO = "jo.park@bluestem.example.com"
PAT = "pat.lund@kawvalley.example.com"
IVY = "ivy.ruiz@cottonwoodpaving.example.com"
NED = "ned.varga@prairiewind.example.com"     # a second new company, Prairiewind
SAM = "sam.owner@gmail.com"                   # free mail: the company is what was typed
COTTON = 12
# Screenshots for the PR (desktop 1280 and phone 375): BD_SHOTS_DIR, when set.
SHOTS = os.environ.get("BD_SHOTS_DIR")


def line(email, sent_at, project_id, project_name, pipeline="direct", bid=42800.0, outcome="Waiting", **kw):
    out = {"project_id": project_id, "project_name": project_name, "scope_name": None, "pipeline": pipeline,
           "bid": bid, "sent_at": sent_at, "outcome": outcome, "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    line(MIA, "2026-10-30T15:00:00+00:00", "p-1", "Warehouse 2 Sealer", outcome="Won", name="Mia Thornton",
         phone="816-555-0182"),
    line(JO, "2026-10-28T15:00:00+00:00", "p-2", "Dock Floor", pipeline="gc", bid=21300.0, name="Jo Park"),
    line(PAT, "2026-10-26T15:00:00+00:00", "p-3", "Freezer Floor", bid=18450.0, name="Pat Lund"),
    line(IVY, "2026-10-24T15:00:00+00:00", "p-4", "Yard Resurface", name="Ivy Ruiz"),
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


@pytest.fixture
def page_as(env):
    base, url, b = env
    opened = []
    first_company = run_sql(url, "select coalesce(max(id), 0) as n from bd.companies")[0]["n"]
    # Cottonwood & Sons Paving is an Archived account for these tests (fixture data, the test database only)
    run_sql(url, "update bd.companies set archived_at = now(), archived_by = 5 where id = %s", (COTTON,))

    def _open(email=AVERY, viewport=DESKTOP, rows=ROWS, freshness="live", setup=None):
        set_sent_proposals(base, rows, freshness)
        p = Page(b, base, viewport, email=email)
        if setup:
            setup(p.page)
        p.posted = []
        p.page.on("request", lambda r: r.method == "POST" and r.url.endswith(ADD)
                  and p.posted.append(json.loads(r.post_data)))
        opened.append(p)
        pg = p.open_signed_in("/bd/review.html")
        pg.locator("#rv-body[aria-busy=false]").wait_for(timeout=15000)
        return p, pg
    yield _open
    run_sql(url, "update bd.companies set archived_at = null, archived_by = null where id = %s", (COTTON,))
    run_sql(url, "delete from bd.potential_contacts")
    run_sql(url, "delete from bd.events where contact_id in (select id from bd.contacts where source = 'proposal_tool')")
    run_sql(url, "delete from bd.contacts where source = 'proposal_tool'")
    run_sql(url, "delete from bd.companies c where c.id > %s and not exists"
                 " (select 1 from bd.contacts k where k.company_id = c.id)", (first_company,))
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == [], p.bd_errors()
        p.close()


def words(loc):
    return [" ".join(t.split()) for t in loc.all_inner_texts()]


def tabs(pg):
    return words(pg.locator("#rv-views button"))


def card_of(pg, email):
    """The person's card in the first project box they are under (#1092: a person on two proposals has a
    card under each box; test_bd_e2e_review_projects.py checks both)."""
    return pg.locator('#rv-body .rv-card[data-email="%s"]' % email).first


def add_buttons(card):
    return card.locator("button[data-act=add], button[data-act=add-maintenance]")


def shot(pg, name):
    """A screenshot once the page is still: toasts closed, the tab change and its fade done."""
    if SHOTS:
        for x in pg.locator("#bd-toasts .toast-x").all():
            x.click()
        pg.wait_for_function("() => !document.querySelector('#bd-toasts .toast')", timeout=10000)
        pg.evaluate("() => Promise.all(document.getAnimations().map(a => a.finished.catch(() => null)))")
        pg.wait_for_timeout(300)
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(pathlib.Path(SHOTS) / name), full_page=True)


def contact_of(env, email):
    rows = run_sql(env[1], "select id, owner_id, category, company_id, lead_source, source from bd.contacts"
                           " where email_lower = %s", (email,))
    return rows[0] if rows else None


def open_added(pg, expect):
    pg.locator('#rv-views button[data-view="added"]').click()
    expect(pg.locator('#rv-views button[data-view="added"]')).to_have_attribute("aria-pressed", "true")


# ── which buttons a card has ─────────────────────────────────────────────────────────────────────
def test_the_add_buttons_follow_the_company(env, page_as, expect):
    _, pg = page_as(AVERY)
    assert tabs(pg) == ["To review 4", "Added 0", "Not added 0"]
    mia = card_of(pg, MIA)
    expect(mia.get_by_role("button", name="Add Mia Thornton as maintenance", exact=True)).to_be_visible()
    expect(mia.get_by_role("button", name="Add Mia Thornton to BD", exact=True)).to_be_visible()
    assert words(add_buttons(mia)) == ["Add as maintenance", "Add to BD"]
    expect(mia.locator(".rv-kind")).to_have_count(0)

    for email, name, company, kind in ((JO, "Jo Park", "Bluestem Logistics", "BD account"),
                                       (PAT, "Pat Lund", "Kaw Valley Cold Storage", "Maintenance account")):
        card = card_of(pg, email)
        btn = card.get_by_role("button", name="Add %s to %s" % (name, company), exact=True)
        expect(btn).to_be_visible()
        expect(btn).to_have_text("Add to " + company)
        assert words(add_buttons(card)) == ["Add to " + company], "one button, never a choice that changes nothing"
        note = card.locator(".rv-kind")
        expect(note).to_have_text(kind)
        assert btn.get_attribute("aria-describedby") == note.get_attribute("id"), "a screen reader hears the kind"
        expect(card.locator(".rv-company-note")).to_have_text(company + " is already in BD")

    ivy = card_of(pg, IVY)
    expect(add_buttons(ivy)).to_have_count(0)
    expect(ivy.locator(".rv-kind")).to_have_count(0)
    expect(ivy.get_by_role("link", name="Restore Cottonwood & Sons Paving first")).to_be_visible()   # Avery owns it
    shot(pg, "review-add-as-maintenance-salesperson-desktop.png")


@pytest.mark.parametrize("email,link", [(CASEY, False), (EMERY, True)], ids=["assistant", "admin"])
def test_a_card_at_an_archived_account_has_neither_add(page_as, expect, email, link):
    _, pg = page_as(email)
    ivy = card_of(pg, IVY)
    expect(ivy.locator(".rv-company-note")).to_have_text("Cottonwood & Sons Paving is archived in BD")
    expect(add_buttons(ivy)).to_have_count(0)
    expect(ivy.get_by_role("link", name="Restore Cottonwood & Sons Paving first")).to_have_count(1 if link else 0)
    expect(ivy.get_by_label("Owner")).to_have_count(0)


def test_a_manager_sees_neither_button(page_as, expect):
    _, pg = page_as(DEVON)
    expect(pg.locator("#rv-body .rv-card")).to_have_count(4)
    assert pg.locator("#rv-body button, #rv-body select").count() == 0
    expect(pg.locator("#rv-body .rv-kind")).to_have_count(0)


# ── pressing them ────────────────────────────────────────────────────────────────────────────────
def test_add_as_maintenance_moves_the_card_to_added_and_says_so(env, page_as, expect):
    p, pg = page_as(AVERY)
    card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton as maintenance").click()
    expect(card_of(pg, MIA)).to_have_count(0)
    expect(pg.locator("#rv-views")).to_contain_text("Added 1")
    assert tabs(pg) == ["To review 3", "Added 1", "Not added 0"]
    expect(pg.locator("#bd-toasts")).to_contain_text("Added Mia Thornton as maintenance.")
    assert p.posted == [{"email": MIA, "as_maintenance": True}]
    made = contact_of(env, MIA)
    assert (made["owner_id"], made["category"], made["lead_source"], made["source"]) == (
        1, "maintenance", "Proposal", "proposal_tool")
    expect(pg.locator("#rv-body button[data-act=add]").first).to_be_focused()   # the next card's Add

    open_added(pg, expect)
    added = card_of(pg, MIA)
    said = added.locator(".rv-added")
    expect(said).to_contain_text("Added as maintenance by Avery Quill · ")
    assert said.inner_text().split(" · ")[1].strip(), "with the date"
    expect(added.locator("button")).to_have_count(0)
    link = added.get_by_role("link", name="Open contact Mia Thornton")
    assert link.get_attribute("href") == "/bd/contact.html?id=%d" % made["id"]
    shot(pg, "review-added-as-maintenance-desktop.png")
    link.click()
    pg.wait_for_url("**/bd/contact.html?id=%d" % made["id"])
    expect(pg.locator("h1")).to_contain_text("Mia Thornton", timeout=15000)


def test_the_admins_owner_pick_owns_the_person_added_as_maintenance(env, page_as, expect):
    p, pg = page_as(EMERY)
    mia = card_of(pg, MIA)
    expect(mia.get_by_label("Owner")).to_have_value("1")
    mia.get_by_label("Owner").select_option(label="Blair Fenn")
    shot(pg, "review-add-as-maintenance-admin-desktop.png")
    mia.get_by_role("button", name="Add Mia Thornton as maintenance").click()
    expect(card_of(pg, MIA)).to_have_count(0)
    assert p.posted == [{"email": MIA, "owner_id": 2, "as_maintenance": True}]
    made = contact_of(env, MIA)
    assert (made["owner_id"], made["category"]) == (2, "maintenance")
    open_added(pg, expect)
    expect(card_of(pg, MIA).locator(".rv-added")).to_contain_text("Added as maintenance by Emery Stoll")


def test_add_to_an_account_joins_it_as_it_is_and_the_added_card_names_the_kind(env, page_as, expect):
    p, pg = page_as(CASEY)
    card_of(pg, PAT).get_by_role("button", name="Add Pat Lund to Kaw Valley Cold Storage").click()
    expect(card_of(pg, PAT)).to_have_count(0)
    expect(pg.locator("#bd-toasts")).to_contain_text("Added Pat Lund as maintenance.")
    card_of(pg, JO).get_by_role("button", name="Add Jo Park to Bluestem Logistics").click()
    expect(card_of(pg, JO)).to_have_count(0)
    expect(pg.locator("#bd-toasts")).to_contain_text("Added Jo Park to BD.")
    assert p.posted == [{"email": PAT, "owner_id": 1}, {"email": JO, "owner_id": 1}], "no choice sent: none was offered"
    pat, jo = contact_of(env, PAT), contact_of(env, JO)
    assert (pat["company_id"], pat["category"], jo["company_id"], jo["category"]) == (17, "maintenance", 16, "bd")
    open_added(pg, expect)
    expect(card_of(pg, PAT).locator(".rv-added")).to_contain_text("Added as maintenance by Casey Moret")
    expect(card_of(pg, JO).locator(".rv-added")).to_contain_text("Added to BD by Casey Moret")


def test_the_added_card_keeps_its_kind_with_the_proposal_list_down(env, page_as, expect):
    _, pg = page_as(AVERY)
    card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton as maintenance").click()
    expect(pg.locator("#rv-views")).to_contain_text("Added 1")
    card_of(pg, JO).get_by_role("button", name="Add Jo Park to Bluestem Logistics").click()
    expect(pg.locator("#rv-views")).to_contain_text("Added 2")
    _, other = page_as(DEVON, rows=[], freshness="offline")
    assert tabs(other) == ["To review 0", "Added 2", "Not added 0"]
    open_added(other, expect)
    expect(card_of(other, MIA).locator(".rv-added")).to_contain_text("Added as maintenance by Avery Quill")
    expect(card_of(other, JO).locator(".rv-added")).to_contain_text("Added to BD by Avery Quill")


def hold_adds(pg):
    """Every add's POST waits in `held` until the test lets it go (route.continue_()), as
    test_bd_e2e_review.py holds a save: the checks run while it is out, however slow the browser is."""
    held = []
    pg.route("**" + ADD, lambda route: held.append(route))
    return held


def wait_for(pg, held):
    for _ in range(100):
        if held:
            return held[0]
        pg.wait_for_timeout(50)
    raise AssertionError("the page never sent the add")


def test_while_an_add_is_out_both_buttons_of_every_card_are_off(page_as, expect):
    """The pressed button is busy; every other Add, Add as maintenance and picker waits for the answer."""
    p, pg = page_as(EMERY)
    held = hold_adds(pg)
    card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton as maintenance").click()
    route = wait_for(pg, held)
    expect(card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton as maintenance")).to_have_attribute(
        "aria-busy", "true")
    expect(card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton to BD")).to_be_disabled()
    expect(card_of(pg, JO).get_by_role("button", name="Add Jo Park to Bluestem Logistics")).to_be_disabled()
    expect(card_of(pg, JO).locator("select[data-act=owner]")).to_be_disabled()
    route.continue_()
    expect(card_of(pg, MIA)).to_have_count(0)
    expect(card_of(pg, JO).get_by_role("button", name="Add Jo Park to Bluestem Logistics")).to_be_enabled()


def test_after_add_as_maintenance_focus_goes_to_the_next_cards_add_as_maintenance(env, page_as, expect):
    """A keyboard run of Add as maintenance needs no Shift+Tab: focus lands on the next card's Add as
    maintenance, and on "Add to <Account>" when the next card is at an account (it has no other Add)."""
    rows = [ROWS[0], line(NED, "2026-10-29T15:00:00+00:00", "p-5", "Barn Floor", name="Ned Varga"), ROWS[1]]
    _, pg = page_as(AVERY, rows=rows)
    card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton as maintenance").click()
    expect(card_of(pg, MIA)).to_have_count(0)
    expect(card_of(pg, NED).get_by_role("button", name="Add Ned Varga as maintenance")).to_be_focused()
    pg.keyboard.press("Enter")
    expect(card_of(pg, NED)).to_have_count(0)
    expect(card_of(pg, JO).get_by_role("button", name="Add Jo Park to Bluestem Logistics")).to_be_focused()
    assert [contact_of(env, e)["category"] for e in (MIA, NED)] == ["maintenance", "maintenance"]


def test_the_one_button_names_the_account_the_person_joins(env, page_as, expect):
    """Sam's company was typed "Kaw Valley Cold Storage LLC", which is the account Kaw Valley Cold Storage:
    the button and its name say the account's own name, the one the person joins."""
    def typed(_page):
        run_sql(env[1], "insert into bd.potential_contacts (email, company) values (%s, %s)",
                (SAM, "Kaw Valley Cold Storage LLC"))
    _, pg = page_as(AVERY, rows=[line(SAM, "2026-10-29T15:00:00+00:00", "p-6", "Owner Storage", name="Sam Owner")],
                    setup=typed)
    sam = card_of(pg, SAM)
    expect(sam.locator(".rv-company")).to_have_text("Kaw Valley Cold Storage LLC")
    btn = sam.get_by_role("button", name="Add Sam Owner to Kaw Valley Cold Storage", exact=True)
    expect(btn).to_have_text("Add to Kaw Valley Cold Storage")
    expect(btn).to_have_accessible_description("Maintenance account")
    btn.click()
    expect(sam).to_have_count(0)
    assert (contact_of(env, SAM)["company_id"], contact_of(env, SAM)["category"]) == (17, "maintenance")


# ── on a phone ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email", [AVERY, EMERY], ids=["salesperson", "admin"])
def test_on_a_phone_the_buttons_fit_and_are_big_enough(page_as, expect, email):
    _, pg = page_as(email, viewport=PHONE)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    controls = pg.locator("#rv-body .rv-card-foot button, #rv-body .rv-card-foot select, #rv-body .rv-card-foot a")
    # Edit and Not a BD contact on all four; Mia's two Adds, Jo's and Pat's one; Ivy's Restore; a picker on the
    # three that may be added
    assert controls.count() == (16 if email == EMERY else 13)
    for i in range(controls.count()):
        bb = controls.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, (i, bb)
    shot(pg, "review-add-as-maintenance-%s-phone.png" % ("admin" if email == EMERY else "salesperson"))
    if email == AVERY:
        card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton as maintenance").click()
        expect(card_of(pg, MIA)).to_have_count(0)
        open_added(pg, expect)
        expect(card_of(pg, MIA).locator(".rv-added")).to_contain_text("Added as maintenance by Avery Quill")
        assert sideways(pg) <= 1
        shot(pg, "review-added-as-maintenance-phone.png")
