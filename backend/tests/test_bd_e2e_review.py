"""Potential BD Contacts (/bd/review.html, #1024, spec #1022) in a real Chromium against the live app.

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
"""
import pytest

from _bd_browser import (DESKTOP, PHONE, Page, browser, live_app_db, require_playwright, set_sent_proposals,
                         sideways)

AVERY = "avery.quill@example.com"         # salesperson
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
ROUTE = "/api/bd/review/candidates"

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


def test_to_review_shows_one_card_per_person_with_their_proposals_newest_first(page_as, expect):
    p, pg = page_as()
    assert names(pg) == ["Eli Marchetti", "Mia Thornton", "No name yet"], "newest proposal first"
    mia = pg.locator('#rv-body .rv-card[data-email="%s"]' % MIA)
    expect(mia.locator(".rv-reach")).to_have_text(MIA + " · 816-555-0182")
    expect(mia.locator(".rv-count")).to_have_text("2 proposals")
    assert words(mia.locator(".rv-prop")) == [
        "Warehouse 2 Sealer · Office Direct $42,800 Sent Oct 16, 2026 Won",
        "Shop Floor Direct $18,450 Sent Sep 2, 2026 Waiting",
    ]
    eli = pg.locator('#rv-body .rv-card[data-email="%s"]' % ELI)
    expect(eli.locator(".rv-count")).to_have_text("1 proposal")
    assert words(eli.locator(".rv-prop")) == ["Tasting Room Floor GC $21,300 Sent Oct 30, 2026 Lost"]
    ann = pg.locator('#rv-body .rv-card[data-email="%s"]' % ANN)
    expect(ann.locator(".rv-reach")).to_have_text(ANN)
    assert pg.locator("#rv-body").inner_text().count("dana.whitlow") == 0, "already in BD"
    assert "buildingconnected" not in pg.locator("#rv-body").inner_text(), "a relay address"
    assert p.asked == ["GET " + ROUTE], "one load, no query string"
    assert pg.locator("#rv-body button, #rv-body a").count() == 0, "Add and Not a BD contact come later"


def test_the_other_tabs_are_empty_until_people_are_decided(page_as, expect):
    _, pg = page_as()
    pg.click('#rv-views [data-view="added"]')
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one added yet.")
    pg.click('#rv-views [data-view="not_a_bd_contact"]')
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one set aside.")
    assert "show=not_a_bd_contact" in pg.url
    pg.click('#rv-views [data-view="to_review"]')
    expect(pg.locator("#rv-body .rv-card")).to_have_count(3)


@pytest.mark.parametrize("email", [CASEY, DEVON, EMERY], ids=["assistant", "manager", "admin"])
def test_every_bd_role_reads_the_same_list(page_as, expect, email):
    _, pg = page_as(email)
    assert names(pg) == ["Eli Marchetti", "Mia Thornton", "No name yet"]


# ── search and the pipeline filter, in the browser ───────────────────────────────────────────────
def test_search_by_name_or_email_narrows_the_list_and_asks_nothing(page_as, expect):
    p, pg = page_as()
    pg.fill("#rv-q", "thornton")
    expect(pg.locator("#rv-body .rv-card")).to_have_count(1)
    assert names(pg) == ["Mia Thornton"]
    assert tabs(pg) == ["To review 3", "Added 0", "Not added 0"], "a count is everyone left, not the matches"
    pg.fill("#rv-q", "KAWRIVER.example")
    assert names(pg) == ["No name yet"]
    pg.fill("#rv-q", "nobody at all")
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one matches.")
    pg.fill("#rv-q", "")
    expect(pg.locator("#rv-body .rv-card")).to_have_count(3)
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
    jo = pg.locator('#rv-body .rv-card[data-email="%s"]' % JO)
    expect(jo.locator(".rv-company")).to_have_text("Bluestem Logistics")
    expect(jo.locator(".rv-company-note")).to_be_visible()
    expect(jo.locator(".rv-company-note")).to_have_text("Bluestem Logistics is already in BD")
    mia = pg.locator('#rv-body .rv-card[data-email="%s"]' % MIA)
    expect(mia.locator(".rv-company")).to_have_text("Switchgrass")         # a name from the email: BD has none
    expect(mia.locator(".rv-company-note")).to_have_count(0)
    sam = pg.locator('#rv-body .rv-card[data-email="%s"]' % SAM)
    expect(sam.locator(".rv-name")).to_have_text("Sam Owner")
    expect(sam.locator(".rv-company, .rv-company-note")).to_have_count(0)  # free mail never guesses


def test_the_pipeline_filter_shows_the_people_with_a_proposal_on_it(page_as, expect):
    p, pg = page_as()
    pg.click('#rv-pipes [data-pipe="gc"]')
    expect(pg.locator('#rv-pipes [data-pipe="gc"]')).to_have_attribute("aria-pressed", "true")
    assert names(pg) == ["Eli Marchetti", "No name yet"] and tabs(pg)[0] == "To review 3"
    pg.click('#rv-pipes [data-pipe="direct"]')
    assert names(pg) == ["Mia Thornton", "No name yet"]
    pg.fill("#rv-q", "mia")
    assert names(pg) == ["Mia Thornton"], "the search and the filter work together"
    pg.click('#rv-pipes [data-pipe="all"]')
    pg.fill("#rv-q", "")
    assert names(pg) == ["Eli Marchetti", "Mia Thornton", "No name yet"]
    assert p.asked == ["GET " + ROUTE], "filtering sends nothing"


# ── the proposal side down ────────────────────────────────────────────────────────────────────────
def test_a_stale_list_says_it_may_be_out_of_date(page_as, expect):
    _, pg = page_as(freshness="stale")
    expect(pg.locator("#rv-note .rv-fresh")).to_be_visible()
    expect(pg.locator("#rv-note")).to_have_text(
        "The proposal list can't be reached right now, so this list may be out of date.")
    expect(pg.locator("#rv-body .rv-card")).to_have_count(3)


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
    mia = pg.locator('#rv-body .rv-card[data-email="%s"]' % MIA)
    expect(mia.locator(".rv-sep")).to_be_hidden()
    expect(mia.locator(".rv-phone")).to_have_text("816-555-0182", use_inner_text=True)
    phone, reach = mia.locator(".rv-phone").bounding_box(), mia.locator(".rv-reach").bounding_box()
    assert phone["x"] == pytest.approx(reach["x"], abs=0.5), "the number starts its own line"
