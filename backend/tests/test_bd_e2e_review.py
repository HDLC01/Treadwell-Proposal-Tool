"""Potential BD Contacts (/bd/review.html, #1024, spec #1022) in a real Chromium against the live app.

Since #1092 (spec #1089) the page is grouped by project: a box per sent proposal, newest sent first, with
the cards of the people it went to under it, so a person on two proposals has a card under each box
(test_bd_e2e_review_projects.py tests the grouping itself). NAMES below is the cards in page order.

The live app runs on the fixture seed (Wed 2026-11-04, so the 90 days open on Thu 2026-08-06) with the
sent-proposal people provider faked at the one hook BD reads (tests/_bd_e2e_server.py): each test writes
what the proposal side "sent" with set_sent_proposals, and BD does the rest for real (one card per
person, the window, the skip list, matching against the seed's BD contacts, the company and its "already
in BD" note). Nothing is stubbed between the page and BD's route.

The made-up people on the proposals:
  Mia Thornton    mia.thornton@switchgrass.example.com   two Direct proposals (Won, Waiting); "Switchgrass"
  Eli Marchetti   eli.marchetti@brightwater.example.com  one GC proposal (Lost); "Brightwater"
  (no name)       ann.roe@kawriver.example.com           one Direct and one GC proposal; "Kawriver"
  Jo Park         jo.park@bluestem.example.com           (COMPANY_ROWS) the seed's Bluestem Logistics, in BD
  Sam Owner       sam.owner@gmail.com                    (COMPANY_ROWS) free mail: no company
  Dana Whitlow    dana.whitlow@prairieridge.example.com  already in BD (the seed's contact 21): not listed
  team@buildingconnected.com                             a bid platform's relay: not listed

Corrections (#1026): a To review card's Edit (salesperson, assistant, admin: /api/bd/me's review_potential)
saves the name, company and phone for everyone (bd.potential_contacts). Each test starts with no
corrections: the module's database is cleared of them after every test.
"""
import pytest

import json

from _bd_browser import (DESKTOP, PHONE, Page, browser, live_app_db, require_playwright, run_sql,
                         set_sent_proposals, sideways)

AVERY = "avery.quill@example.com"         # salesperson
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
ROUTE = "/api/bd/review/candidates"
EDIT = ROUTE + "/edit"

MIA, ELI, ANN = ("mia.thornton@switchgrass.example.com", "eli.marchetti@brightwater.example.com",
                 "ann.roe@kawriver.example.com")


def line(email, sent_at, project_id, project_name, pipeline="direct", bid=42800.0, outcome="Waiting", **kw):
    out = {"project_id": project_id, "project_name": project_name, "scope_name": None, "pipeline": pipeline,
           "bid": bid, "sent_at": sent_at, "outcome": outcome, "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    line(MIA, "2026-10-16T14:30:00+00:00", "p-1", "Warehouse 2 Sealer", outcome="Won", name="Mia Thornton",
         phone="816-555-0182", scope_name="Office"),
    line(MIA.upper(), "2026-09-02T15:00:00+00:00", "p-2", "Shop Floor", bid=18450.0, name="Mia Thornton"),
    line(ELI, "2026-10-30T15:00:00+00:00", "p-3", "Tasting Room Floor", pipeline="gc", bid=21300.0,
         outcome="Lost", name="Eli Marchetti"),
    line(ANN, "2026-10-01T15:00:00+00:00", "p-4", "Clinic Lobby", bid=9800.0),
    line(ANN, "2026-09-20T15:00:00+00:00", "p-5", "Clinic Annex", pipeline="gc", bid=12000.0),
    line("dana.whitlow@prairieridge.example.com", "2026-10-20T15:00:00+00:00", "p-6", "Dock Floor"),
    line("team@buildingconnected.com", "2026-10-20T15:00:00+00:00", "p-7", "Dock Floor"),
]


# The cards in page order (#1092): Tasting Room Floor (Eli), Warehouse 2 Sealer (Mia), Clinic Lobby (Ann),
# Clinic Annex (Ann), Shop Floor (Mia). Three people, five cards.
NAMES = ["Eli Marchetti", "Mia Thornton", "No name yet", "No name yet", "Mia Thornton"]
HEADS = [
    "Tasting Room Floor GC $21,300 Sent Oct 30, 2026 Lost",
    "Warehouse 2 Sealer · Office Direct $42,800 Sent Oct 16, 2026 Won",
    "Clinic Lobby Direct $9,800 Sent Oct 1, 2026 Waiting",
    "Clinic Annex GC $12,000 Sent Sep 20, 2026 Waiting",
    "Shop Floor Direct $18,450 Sent Sep 2, 2026 Waiting",
]


JO, SAM = "jo.park@bluestem.example.com", "sam.owner@gmail.com"
COMPANY_ROWS = ROWS + [
    line(JO, "2026-10-25T15:00:00+00:00", "p-8", "Dock Floor", name="Jo Park", phone="913-555-0150"),
    line(SAM, "2026-10-24T15:00:00+00:00", "p-9", "Bluestem Logistics", name="Sam Owner"),  # a project name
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
    base, _url, b = env
    opened = []

    def _open(email=AVERY, viewport=DESKTOP, rows=ROWS, freshness="live", before=None):
        set_sent_proposals(base, rows, freshness)
        p = Page(b, base, viewport, email=email)
        p.asked = []
        p.page.on("request", lambda r: r.url.startswith(base) and "/api/bd/review/" in r.url
                  and p.asked.append(r.method + " " + r.url[len(base):]))
        if before:
            before(p.page)
        opened.append(p)
        pg = p.open_signed_in("/bd/review.html")
        pg.locator("#rv-body[aria-busy=false]").wait_for(timeout=15000)
        return p, pg
    yield _open
    run_sql(env[1], "delete from bd.potential_contacts")
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == [], p.bd_errors()
        p.close()


def words(loc):
    return [" ".join(t.split()) for t in loc.all_inner_texts()]


def names(pg):
    return words(pg.locator("#rv-body .rv-card .rv-name"))


def tabs(pg):
    return words(pg.locator("#rv-views button"))


# ── the page and its cards ───────────────────────────────────────────────────────────────────────
def test_the_page_says_what_it_lists_and_names_its_three_tabs(page_as, expect):
    _, pg = page_as()
    expect(pg.locator("main h1")).to_have_text("Potential BD Contacts")
    expect(pg.locator("main .page-sub")).to_have_text("People we sent a proposal to in the last 90 days who are not in BD yet")
    assert tabs(pg) == ["To review 3", "Added 0", "Not added 0"]


def test_to_review_shows_a_box_per_proposal_newest_sent_first_with_each_persons_card_under_it(page_as, expect):
    p, pg = page_as()
    assert words(pg.locator("#rv-body .rv-proj-head")) == HEADS, "newest sent first (#1092)"
    assert names(pg) == NAMES
    mia = card_of(pg, MIA)
    expect(mia.locator(".rv-reach")).to_have_text(MIA + " · 816-555-0182")
    # a card no longer repeats its proposals: the box's head carries them
    expect(pg.locator("#rv-body .rv-card .rv-prop, #rv-body .rv-card .rv-count")).to_have_count(0)
    ann = card_of(pg, ANN)
    expect(ann.locator(".rv-reach")).to_have_text(ANN)
    assert pg.locator("#rv-body").inner_text().count("dana.whitlow") == 0, "already in BD"
    assert "buildingconnected" not in pg.locator("#rv-body").inner_text(), "a relay address"
    assert p.asked == ["GET " + ROUTE], "one load, no query string"
    assert pg.locator("#rv-body button:not([data-act=edit]):not([data-act=add]):not([data-act=set-aside])"
                      ":not([data-act=add-maintenance]):not([data-act=add-all]):not([data-act=add-all-maintenance]),"
                      " #rv-body a").count() == 0, (
        "Edit (#1026), Add to BD (#1027), Not a BD contact (#1028), Add as maintenance (#1091) and a box's Add all"
        " (#1094) only")


def test_the_other_tabs_are_empty_until_people_are_decided(page_as, expect):
    _, pg = page_as()
    pg.click('#rv-views [data-view="added"]')
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one added yet.")
    pg.click('#rv-views [data-view="not_a_bd_contact"]')
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one set aside.")
    assert "show=not_a_bd_contact" in pg.url
    pg.click('#rv-views [data-view="to_review"]')
    expect(pg.locator("#rv-body .rv-card")).to_have_count(5)


@pytest.mark.parametrize("email", [CASEY, DEVON, EMERY], ids=["assistant", "manager", "admin"])
def test_every_bd_role_reads_the_same_list(page_as, expect, email):
    _, pg = page_as(email)
    assert names(pg) == NAMES


# ── search and the pipeline filter, in the browser ───────────────────────────────────────────────
def test_search_by_name_or_email_narrows_the_list_and_asks_nothing(page_as, expect):
    p, pg = page_as()
    pg.fill("#rv-q", "thornton")
    expect(pg.locator("#rv-body .rv-card")).to_have_count(2)            # under both her boxes
    assert names(pg) == ["Mia Thornton", "Mia Thornton"]
    assert tabs(pg) == ["To review 3", "Added 0", "Not added 0"], "a count is everyone left, not the matches"
    pg.fill("#rv-q", "KAWRIVER.example")
    assert names(pg) == ["No name yet", "No name yet"]
    pg.fill("#rv-q", "nobody at all")
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one matches.")
    pg.fill("#rv-q", "")
    expect(pg.locator("#rv-body .rv-card")).to_have_count(5)
    assert p.asked == ["GET " + ROUTE], "searching sends nothing"
    assert "thornton" not in pg.url.lower(), "a search never goes in the address"


def test_search_by_company_narrows_the_list(page_as, expect):
    _, pg = page_as(rows=COMPANY_ROWS)
    expect(pg.locator('#rv-body .rv-card[data-email="%s"] .rv-company' % JO)).to_have_text("Bluestem Logistics")
    pg.fill("#rv-q", "logistics")                     # in Jo's company, not in Jo's email
    expect(pg.locator("#rv-body .rv-card")).to_have_count(1)
    assert names(pg) == ["Jo Park"]


# ── the company (#1025) ───────────────────────────────────────────────────────────────────────────
def test_a_card_shows_its_company_and_says_when_the_company_is_already_in_bd(page_as, expect):
    _, pg = page_as(rows=COMPANY_ROWS)
    jo = card_of(pg, JO)
    expect(jo.locator(".rv-company")).to_have_text("Bluestem Logistics")
    expect(jo.locator(".rv-company-note")).to_be_visible()
    expect(jo.locator(".rv-company-note")).to_have_text("Bluestem Logistics is already in BD")
    mia = card_of(pg, MIA)
    expect(mia.locator(".rv-company")).to_have_text("Switchgrass")         # a name from the email: BD has none
    expect(mia.locator(".rv-company-note")).to_have_count(0)
    sam = card_of(pg, SAM)
    expect(sam.locator(".rv-name")).to_have_text("Sam Owner")
    expect(sam.locator(".rv-company, .rv-company-note")).to_have_count(0)  # free mail never guesses


# ── the intake's Company box (#1030) ──────────────────────────────────────────────────────────────
IVY, PM = "ivy.lane@riverbend.example.com", "pm@riverbend.example.com"
BOX_ROWS = ROWS + [
    line(IVY, "2026-10-28T15:00:00+00:00", "p-10", "Mill Floor", name="Ivy Lane", company="Riverbend Holdings",
         is_contact=True),
    line(PM, "2026-10-28T15:00:00+00:00", "p-10", "Mill Floor", company="Riverbend Holdings"),
    line(ELI, "2026-10-28T15:00:00+00:00", "p-10", "Mill Floor", company="Riverbend Holdings"),
]


def test_a_card_shows_the_projects_company_box_and_the_edit_says_where_it_came_from(page_as, expect):
    """The project's Company box is the company of its own contact and of a colleague at the same
    domain; a recipient at another domain keeps the email's guess."""
    _, pg = page_as(rows=BOX_ROWS)
    expect(card_of(pg, IVY).locator(".rv-company")).to_have_text("Riverbend Holdings")
    expect(card_of(pg, PM).locator(".rv-company")).to_have_text("Riverbend Holdings")
    expect(card_of(pg, ELI).locator(".rv-company")).to_have_text("Brightwater")
    ivy = card_of(pg, IVY)
    ivy.locator("button[data-act=edit]").click()
    form = ivy.locator("form.rv-edit")
    expect(form.get_by_label("Company")).to_have_value("Riverbend Holdings")
    expect(form.locator(".field-hint")).to_have_text("From the project's Company box.")


def test_the_pipeline_filter_shows_the_boxes_on_it(page_as, expect):
    """#1092: the filter goes by the box's proposal, not by any proposal the person has."""
    p, pg = page_as()
    pg.click('#rv-pipes [data-pipe="gc"]')
    expect(pg.locator('#rv-pipes [data-pipe="gc"]')).to_have_attribute("aria-pressed", "true")
    assert names(pg) == ["Eli Marchetti", "No name yet"] and tabs(pg)[0] == "To review 3"
    pg.click('#rv-pipes [data-pipe="direct"]')
    assert names(pg) == ["Mia Thornton", "No name yet", "Mia Thornton"]
    pg.fill("#rv-q", "mia")
    assert names(pg) == ["Mia Thornton", "Mia Thornton"], "the search and the filter work together"
    pg.click('#rv-pipes [data-pipe="all"]')
    pg.fill("#rv-q", "")
    assert names(pg) == NAMES
    assert p.asked == ["GET " + ROUTE], "filtering sends nothing"


# ── the proposal side down ────────────────────────────────────────────────────────────────────────
def test_a_stale_list_says_it_may_be_out_of_date(page_as, expect):
    _, pg = page_as(freshness="stale")
    expect(pg.locator("#rv-note .rv-fresh")).to_be_visible()
    expect(pg.locator("#rv-note")).to_have_text(
        "The proposal list can't be reached right now, so this list may be out of date.")
    expect(pg.locator("#rv-body .rv-card")).to_have_count(5)


def test_an_offline_list_says_the_proposals_cannot_be_reached(page_as, expect):
    _, pg = page_as(rows=[], freshness="offline")
    expect(pg.locator("#rv-note .rv-fresh")).to_be_visible()
    expect(pg.locator("#rv-note")).to_have_text("The proposal list can't be reached right now.")
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one to show until the proposal list is back.")
    assert tabs(pg) == ["To review 0", "Added 0", "Not added 0"]


def test_a_live_list_shows_no_note(page_as, expect):
    _, pg = page_as()
    expect(pg.locator("#rv-note")).to_be_hidden()
    expect(pg.locator("#rv-note .rv-fresh")).to_have_count(0)


def test_nobody_to_review_says_so(page_as, expect):
    _, pg = page_as(rows=ROWS[5:])
    expect(pg.locator("#rv-body .rv-empty")).to_have_text(
        "No one to review. Everyone we sent a proposal to lately is in BD.")


# ── a phone ──────────────────────────────────────────────────────────────────────────────────────
def test_on_a_phone_it_fits_and_every_control_is_big_enough(page_as, expect):
    _, pg = page_as(viewport=PHONE)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    controls = pg.locator("#rv-views button, #rv-pipes button, #rv-q")
    assert controls.count() == 7
    for i in range(controls.count()):
        bb = controls.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, (i, bb)


def test_on_a_phone_the_phone_number_gets_its_own_line_with_no_stray_dot(page_as, expect):
    _, pg = page_as(viewport=PHONE)
    mia = card_of(pg, MIA)
    expect(mia.locator(".rv-sep")).to_be_hidden()
    expect(mia.locator(".rv-phone")).to_have_text("816-555-0182", use_inner_text=True)
    phone, reach = mia.locator(".rv-phone").bounding_box(), mia.locator(".rv-reach").bounding_box()
    assert phone["x"] == pytest.approx(reach["x"], abs=0.5), "the number starts its own line"


# ── correcting a card (#1026) ────────────────────────────────────────────────────────────────────
def card_of(pg, email):
    """The person's card in the first project box they are under (#1092: a person on two proposals has a
    card under each box; test_bd_e2e_review_projects.py checks both)."""
    return pg.locator('#rv-body .rv-card[data-email="%s"]' % email).first


def test_a_correction_shows_on_another_fixture_users_page_after_reload(page_as, expect):
    p, pg = page_as(AVERY)
    posted = []
    pg.on("request", lambda r: r.method == "POST" and r.url.endswith(EDIT) and posted.append(json.loads(r.post_data)))
    mia = card_of(pg, MIA)
    mia.locator("button[data-act=edit]").click()
    form = mia.locator("form.rv-edit")
    expect(form).to_be_visible()
    expect(form.get_by_label("Name")).to_have_value("Mia Thornton")
    expect(form.get_by_label("Company")).to_have_value("Switchgrass")
    expect(form.get_by_label("Phone")).to_have_value("816-555-0182")
    expect(form.get_by_label("Company")).to_be_focused()
    expect(form.locator(".field-hint")).to_have_text("A guess from the email address.")
    form.get_by_label("Company").fill("Switchgrass Holdings")
    expect(form.locator(".field-hint")).to_be_hidden()
    form.get_by_role("button", name="Save").click()
    expect(mia.locator(".rv-company")).to_have_text("Switchgrass Holdings")
    expect(mia.locator("form.rv-edit")).to_have_count(0)
    expect(mia.locator("button[data-act=edit]")).to_be_focused()
    assert posted == [{"email": MIA, "company": "Switchgrass Holdings"}], "only what changed is sent"
    assert p.asked == ["GET " + ROUTE, "POST " + EDIT], "the email goes in the body, never the address"
    assert "switchgrass" not in pg.url.lower()
    _, other = page_as(CASEY)                                    # another fixture user, a fresh load
    expect(card_of(other, MIA).locator(".rv-company")).to_have_text("Switchgrass Holdings")
    pg.reload()
    expect(card_of(pg, MIA).locator(".rv-company")).to_have_text("Switchgrass Holdings")


def test_the_name_and_phone_are_corrected_the_same_way(page_as, expect):
    _, pg = page_as(EMERY)                                       # an admin
    ann = card_of(pg, ANN)
    ann.locator("button[data-act=edit]").click()
    form = ann.locator("form.rv-edit")
    expect(form.get_by_label("Name")).to_have_value("")
    form.get_by_label("Name").fill("Ann Roe")
    form.get_by_label("Phone").fill("785-555-0144")
    form.get_by_label("Phone").press("Enter")
    expect(ann.locator(".rv-name")).to_have_text("Ann Roe")
    expect(ann.locator(".rv-reach")).to_have_text(ANN + " · 785-555-0144")
    assert names(pg) == ["Eli Marchetti", "Mia Thornton", "Ann Roe", "Ann Roe", "Mia Thornton"], "under both her boxes"


def test_cancel_and_escape_leave_the_card_as_it_was(page_as, expect):
    p, pg = page_as(CASEY)                                       # an assistant
    mia = card_of(pg, MIA)
    mia.locator("button[data-act=edit]").click()
    mia.locator("form.rv-edit").get_by_label("Company").fill("Somebody Else")
    mia.locator("form.rv-edit").get_by_role("button", name="Cancel").click()
    expect(mia.locator(".rv-company")).to_have_text("Switchgrass")
    expect(mia.locator("button[data-act=edit]")).to_be_focused()
    mia.locator("button[data-act=edit]").click()
    expect(mia.locator("form.rv-edit").get_by_label("Company")).to_have_value("Switchgrass")
    mia.locator("form.rv-edit").get_by_label("Name").press("Escape")
    expect(mia.locator("form.rv-edit")).to_have_count(0)
    assert p.asked == ["GET " + ROUTE], "nothing was saved"


def test_saving_with_nothing_changed_sends_nothing(page_as, expect):
    p, pg = page_as()
    eli = card_of(pg, ELI)
    eli.locator("button[data-act=edit]").click()
    eli.locator("form.rv-edit").get_by_role("button", name="Save").click()
    expect(eli.locator("form.rv-edit")).to_have_count(0)
    assert p.asked == ["GET " + ROUTE]


def test_a_search_while_editing_keeps_what_was_typed(page_as, expect):
    _, pg = page_as()
    mia = card_of(pg, MIA)
    mia.locator("button[data-act=edit]").click()
    mia.locator("form.rv-edit").get_by_label("Company").fill("Switchgrass Holdings")
    pg.fill("#rv-q", "mia")
    expect(card_of(pg, MIA).locator("form.rv-edit").get_by_label("Company")).to_have_value("Switchgrass Holdings")


def test_a_manager_sees_no_edit_control(page_as, expect):
    _, pg = page_as(DEVON)
    expect(pg.locator("#rv-body .rv-card")).to_have_count(5)
    assert pg.locator("#rv-body button, #rv-body form, #rv-body input").count() == 0
    _, sales = page_as(AVERY)
    expect(sales.locator("#rv-body .rv-card button[data-act=edit]")).to_have_count(5)


@pytest.mark.parametrize("email,may", [(AVERY, False), (DEVON, True)], ids=["salesperson-without", "manager-with"])
def test_the_edit_control_follows_review_potential(page_as, expect, email, may):
    """The page reads /api/bd/me's review_potential, not a role or another key: flip it and Edit follows."""
    def flip(page):
        def answer(route):
            body = route.fetch().json()
            body["can"]["review_potential"] = may
            route.fulfill(status=200, json=body)
        page.route("**/api/bd/me", answer)
    _, pg = page_as(email, before=flip)
    expect(pg.locator("#rv-body .rv-card")).to_have_count(5)
    expect(pg.locator("#rv-body .rv-card button[data-act=edit]")).to_have_count(5 if may else 0)


def set_aside(env, email):
    """Somebody else's Not a BD contact, straight in the database, while this page still shows the card."""
    run_sql(env[1], "insert into bd.potential_contacts (email, state, decided_at)"
                    " values (%s, 'not_a_bd_contact', now())", (email,))


def hold_saves(pg):
    """Every correction's POST waits in `held` until the test lets it go (route.continue_())."""
    held = []
    pg.route("**" + EDIT, lambda route: held.append(route))
    return held


def wait_for(pg, held):
    for _ in range(100):
        if held:
            return held[0]
        pg.wait_for_timeout(50)
    raise AssertionError("the page never sent the correction")


def test_while_a_save_is_out_no_other_card_opens_and_its_answer_lands_on_its_own_card(page_as, expect):
    _, pg = page_as()
    held = hold_saves(pg)
    mia, eli = card_of(pg, MIA), card_of(pg, ELI)
    mia.locator("button[data-act=edit]").click()
    mia.locator("form.rv-edit").get_by_label("Company").fill("Switchgrass Holdings")
    mia.locator("form.rv-edit").get_by_role("button", name="Save").click()
    route = wait_for(pg, held)
    expect(eli.locator("button[data-act=edit]")).to_be_disabled()
    mia.locator("form.rv-edit").get_by_label("Name").press("Escape")
    expect(mia.locator("form.rv-edit")).to_have_count(1)
    expect(mia.locator("form.rv-edit button[data-act=save]")).to_be_disabled()
    pg.fill("#rv-q", "switch")                                  # a redraw while the save is out
    expect(card_of(pg, MIA).locator("form.rv-edit button[data-act=cancel]")).to_be_disabled()
    pg.fill("#rv-q", "")
    expect(card_of(pg, ELI).locator("button[data-act=edit]")).to_be_disabled()   # and after a redraw
    route.continue_()
    expect(mia.locator(".rv-company")).to_have_text("Switchgrass Holdings")
    expect(pg.locator("#bd-toasts")).to_contain_text("Saved. Everyone sees the change.")
    expect(eli.locator("button[data-act=edit]")).to_be_enabled()
    eli.locator("button[data-act=edit]").click()
    expect(eli.locator("form.rv-edit")).to_have_count(1)


def test_a_refused_save_says_why_even_when_its_card_is_out_of_sight(env, page_as, expect):
    """Somebody else sets Mia aside while RJ's correction is out: the 409's words reach him."""
    p, pg = page_as()
    held = hold_saves(pg)
    mia = card_of(pg, MIA)
    mia.locator("button[data-act=edit]").click()
    mia.locator("form.rv-edit").get_by_label("Company").fill("Switchgrass Holdings")
    mia.locator("form.rv-edit").get_by_role("button", name="Save").click()
    route = wait_for(pg, held)
    pg.fill("#rv-q", "eli")                                     # Mia's card is filtered away
    expect(mia).to_have_count(0)
    set_aside(env, MIA)
    route.continue_()
    expect(pg.locator("#bd-toasts")).to_contain_text("Already marked as not a BD contact.")
    pg.fill("#rv-q", "")
    form = card_of(pg, MIA).locator("form.rv-edit")
    expect(form.get_by_label("Company")).to_have_value("Switchgrass Holdings")
    expect(form.locator("button[data-act=save]")).to_be_enabled()
    assert p.bd_errors() == [(409, EDIT)]
    p.http.clear()                                              # the one refusal this test asked for


def test_a_refused_save_shows_its_words_on_the_open_card(env, page_as, expect):
    p, pg = page_as()
    held = hold_saves(pg)
    mia = card_of(pg, MIA)
    mia.locator("button[data-act=edit]").click()
    mia.locator("form.rv-edit").get_by_label("Company").fill("Switchgrass Holdings")
    mia.locator("form.rv-edit").get_by_role("button", name="Save").click()
    route = wait_for(pg, held)
    set_aside(env, MIA)
    route.continue_()
    expect(mia.locator("form.rv-edit .rv-edit-err")).to_have_text("Already marked as not a BD contact.")
    expect(mia.locator("form.rv-edit button[data-act=save]")).to_be_enabled()
    assert p.bd_errors() == [(409, EDIT)]
    p.http.clear()


def test_blanking_the_proposals_phone_is_refused_in_place(page_as, expect):
    """Nothing typed, so a blank has nothing to clear: the Phone box says so and nothing says Saved."""
    p, pg = page_as()
    mia = card_of(pg, MIA)
    mia.locator("button[data-act=edit]").click()
    form = mia.locator("form.rv-edit")
    form.get_by_label("Phone").fill("")
    form.get_by_role("button", name="Save").click()
    expect(form.locator('[data-field="phone"] .field-error')).to_have_text(
        "This came from the proposal, so it can't be left blank. Type a new one instead.")
    expect(form.get_by_label("Phone")).to_be_focused()
    expect(pg.locator("#bd-toasts .toast-ok")).to_have_count(0)
    assert p.bd_errors() == [(400, EDIT)]
    p.http.clear()


def test_a_typed_phone_that_is_a_bd_contacts_says_the_person_is_in_bd(page_as, expect):
    """913-555-0107 is the seed's Lena Ortiz: Mia now matches a BD contact and leaves To review."""
    _, pg = page_as()
    mia = card_of(pg, MIA)
    mia.locator("button[data-act=edit]").click()
    mia.locator("form.rv-edit").get_by_label("Phone").fill("913.555.0107")
    mia.locator("form.rv-edit").get_by_role("button", name="Save").click()
    expect(pg.locator("#bd-toasts")).to_contain_text(
        "Saved. A BD contact already has that phone, so this person is in BD now.")
    expect(card_of(pg, MIA)).to_have_count(0)
    expect(pg.locator('#rv-views [data-count="to_review"]')).to_have_text("2")


def test_on_a_phone_the_correction_form_fits_and_every_control_is_big_enough(page_as, expect):
    _, pg = page_as(viewport=PHONE)
    mia = card_of(pg, MIA)
    edit_btn = mia.locator("button[data-act=edit]")
    assert edit_btn.bounding_box()["height"] >= 44
    edit_btn.click()
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    controls = mia.locator("form.rv-edit input, form.rv-edit button")
    assert controls.count() == 5
    for i in range(controls.count()):
        bb = controls.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, (i, bb)
