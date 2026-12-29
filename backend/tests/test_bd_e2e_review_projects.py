"""Potential BD Contacts grouped by project (/bd/review.html, #1092, spec #1089) in a real Chromium.

The live app runs on the fixture seed (Wed 2026-11-04) with the sent-proposal people provider faked at the
one hook BD reads (tests/_bd_e2e_server.py), as the other review suites do. Each sent proposal is a box,
with the people it went to under it; a person on two proposals shows under both, and their state is still
one per person (by email), so deciding them under one box changes both.

    p-3  Tasting Room Floor        GC      Oct 30  Lost     Eli Marchetti
    p-1  Warehouse 2 Sealer, Office Direct Oct 16  Won      Mia Thornton, Zoe Brook, pm@ (no name)
    p-4  Clinic Lobby              Direct  Oct 1   Waiting  ann.roe@ (no name)
    p-5  Clinic Annex              GC      Sep 20  Waiting  ann.roe@ (no name)
    p-2  Shop Floor                Direct  Sep 2   Waiting  Mia Thornton

Five people, seven lines: the counts say 5. After each test the contacts Add made, their history, the
accounts it made and every decision are cleared, so the next test starts from the seed.
"""
import json
import os
import pathlib

import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app_db, require_playwright, run_sql, set_sent_proposals, sideways

AVERY = "avery.quill@example.com"         # salesperson
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
ROUTE = "/api/bd/review/candidates"
ADD, EDIT = ROUTE + "/add", ROUTE + "/edit"
SET_ASIDE, MOVE_BACK = ROUTE + "/set-aside", ROUTE + "/move-back"
SHOTS = os.environ.get("BD_SHOTS_DIR")

MIA, ELI, ANN = ("mia.thornton@switchgrass.example.com", "eli.marchetti@brightwater.example.com",
                 "ann.roe@kawriver.example.com")
# Zoe's email sorts before Mia's, so the list answer (newest proposal first, then by email) has them the
# other way round from the box's order by name.
ZOE, PM = "ada.brook@switchgrass.example.com", "pm@switchgrass.example.com"


def line(email, sent_at, project_id, project_name, pipeline="direct", bid=42800.0, outcome="Waiting", **kw):
    out = {"project_id": project_id, "project_name": project_name, "scope_name": None, "pipeline": pipeline,
           "bid": bid, "sent_at": sent_at, "outcome": outcome, "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


WAREHOUSE = dict(outcome="Won", scope_name="Office")
ROWS = [
    line(MIA, "2026-10-16T14:30:00+00:00", "p-1", "Warehouse 2 Sealer", name="Mia Thornton", phone="816-555-0182",
         **WAREHOUSE),
    line(PM, "2026-10-16T14:30:00+00:00", "p-1", "Warehouse 2 Sealer", **WAREHOUSE),
    line(ZOE, "2026-10-16T14:30:00+00:00", "p-1", "Warehouse 2 Sealer", name="Zoe Brook", **WAREHOUSE),
    line(MIA, "2026-09-02T15:00:00+00:00", "p-2", "Shop Floor", bid=18450.0, name="Mia Thornton"),
    line(ELI, "2026-10-30T15:00:00+00:00", "p-3", "Tasting Room Floor", pipeline="gc", bid=21300.0,
         outcome="Lost", name="Eli Marchetti"),
    line(ANN, "2026-10-01T15:00:00+00:00", "p-4", "Clinic Lobby", bid=9800.0),
    line(ANN, "2026-09-20T15:00:00+00:00", "p-5", "Clinic Annex", pipeline="gc", bid=12000.0),
]
HEADS = [
    "Tasting Room Floor GC $21,300 Sent Oct 30, 2026 Lost",
    "Warehouse 2 Sealer · Office Direct $42,800 Sent Oct 16, 2026 Won",
    "Clinic Lobby Direct $9,800 Sent Oct 1, 2026 Waiting",
    "Clinic Annex GC $12,000 Sent Sep 20, 2026 Waiting",
    "Shop Floor Direct $18,450 Sent Sep 2, 2026 Waiting",
]
WAREHOUSE_HEAD, SHOP_HEAD = HEADS[1], HEADS[4]
LOBBY_HEAD, ANNEX_HEAD = HEADS[2], HEADS[3]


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

    def _open(email=AVERY, viewport=DESKTOP, rows=ROWS, freshness="live"):
        set_sent_proposals(base, rows, freshness)
        p = Page(b, base, viewport, email=email)
        p.asked, p.posted = [], []
        p.page.on("request", lambda r: r.url.startswith(base) and "/api/bd/review/" in r.url
                  and p.asked.append(r.method + " " + r.url[len(base):]))
        p.page.on("request", lambda r: r.method == "POST" and "/api/bd/review/" in r.url
                  and p.posted.append((r.url[len(base):], json.loads(r.post_data))))
        opened.append(p)
        pg = p.open_signed_in("/bd/review.html")
        pg.locator("#rv-body[aria-busy=false]").wait_for(timeout=15000)
        return p, pg
    yield _open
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


def heads(pg):
    return words(pg.locator("#rv-body .rv-proj .rv-proj-head"))


def box(pg, head):
    """The project box whose head reads `head`."""
    boxes = pg.locator("#rv-body .rv-proj")
    for i in range(boxes.count()):
        if " ".join(boxes.nth(i).locator(".rv-proj-head").inner_text().split()) == head:
            return boxes.nth(i)
    raise AssertionError("no box " + head + " in " + repr(heads(pg)))


def box_names(pg):
    """Each box's head and the names of the people under it, in the page's order."""
    out = []
    boxes = pg.locator("#rv-body .rv-proj")
    for i in range(boxes.count()):
        b = boxes.nth(i)
        out.append((" ".join(b.locator(".rv-proj-head").inner_text().split()), words(b.locator(".rv-card .rv-name"))))
    return out


def person(b, email):
    return b.locator('.rv-card[data-email="%s"]' % email)


def show(pg, expect, view):
    pg.locator('#rv-views button[data-view="%s"]' % view).click()
    expect(pg.locator('#rv-views button[data-view="%s"]' % view)).to_have_attribute("aria-pressed", "true")


def shot(pg, name):
    if SHOTS:
        for x in pg.locator("#bd-toasts .toast-x").all():
            x.click()
        pg.wait_for_function("() => !document.querySelector('#bd-toasts .toast')", timeout=10000)
        pg.evaluate("() => Promise.all(document.getAnimations().map(a => a.finished.catch(() => null)))")
        pg.wait_for_timeout(300)
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(pathlib.Path(SHOTS) / name), full_page=True)


def contact_of(env, email):
    rows = run_sql(env[1], "select id, owner_id, company_id from bd.contacts where email_lower = %s", (email,))
    return rows[0] if rows else None


# ── the boxes ────────────────────────────────────────────────────────────────────────────────────
def test_to_review_shows_a_box_per_proposal_newest_sent_first_with_its_people_under_it(page_as, expect):
    p, pg = page_as()
    assert box_names(pg) == [
        (HEADS[0], ["Eli Marchetti"]),
        (HEADS[1], ["Mia Thornton", "Zoe Brook", "No name yet"]),   # by name, then the nameless by email
        (HEADS[2], ["No name yet"]),
        (HEADS[3], ["No name yet"]),
        (HEADS[4], ["Mia Thornton"]),
    ]
    assert tabs(pg) == ["To review 5", "Added 0", "Not added 0"], "people, not lines or boxes"
    assert p.asked == ["GET " + ROUTE], "the page groups what it loaded: one load, no query string"
    shot(pg, "review-projects-to-review-desktop.png")


def test_each_box_has_a_heading_that_names_it(page_as, expect):
    _, pg = page_as()
    boxes = pg.locator("#rv-body .rv-proj")
    expect(boxes).to_have_count(5)
    for i in range(5):
        b = boxes.nth(i)
        h = b.locator("h2")
        expect(h).to_have_count(1)
    # a heading per box, not a landmark per box: 90 days of proposals would be dozens of regions
    expect(pg.locator("#rv-body").get_by_role("region")).to_have_count(0)
    expect(box(pg, WAREHOUSE_HEAD).locator("h2")).to_have_text("Warehouse 2 Sealer · Office")
    expect(box(pg, SHOP_HEAD).locator("h2")).to_have_text("Shop Floor")


OXBLOOD = "rgb(158, 0, 31)"     # --bd-link, #9e001f


def _style(loc, *props):
    return loc.evaluate("(el, ps) => { const s = getComputedStyle(el); return ps.map(p => s.getPropertyValue(p)); }",
                        list(props))


def _contrast(fg, bg):
    def lum(rgb):
        def ch(c):
            c = c / 255
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        r, g, b = (ch(int(x)) for x in rgb.split("(")[1].rstrip(")").split(",")[:3])
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    hi, lo = sorted((lum(fg), lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_a_box_heads_project_name_is_oxblood_so_it_stands_apart_from_the_people(page_as, expect):
    """Hanz 2026-12-28 (#1022): the project name reads as the box's title, in the app's oxblood, so it is
    easy to tell which project each person came from. Only the name (and its scope) changes."""
    _, pg = page_as()
    for b in pg.locator("#rv-body .rv-proj").all():
        h = b.locator(".rv-proj-name")
        color, weight, line_, cursor = _style(h, "color", "font-weight", "text-decoration-line", "cursor")
        assert color == OXBLOOD, color
        assert int(weight) >= 600, weight
        assert line_ == "none" and cursor != "pointer", "a title, not a link"
        assert h.locator("a").count() == 0
        bg = _style(b, "background-color")[0]
        assert _contrast(color, bg) >= 4.5, (color, bg)
        # the people's names, the money and the date keep their own colours
        for other in (".rv-name", ".rv-money", ".rv-date"):
            for el in b.locator(other).all():
                assert _style(el, "color")[0] != OXBLOOD, other
    scope = box(pg, WAREHOUSE_HEAD).locator(".rv-scope")
    expect(scope).to_have_text("· Office")
    assert _style(scope, "color")[0] == OXBLOOD, "the scope reads in the name's colour"
    shot(pg, "review-projects-oxblood-names-desktop.png")


def test_an_untitled_project_heads_its_box_in_the_same_oxblood(page_as, expect):
    _, pg = page_as(rows=[line(MIA, "2026-10-16T14:30:00+00:00", "p-9", "", name="Mia Thornton")])
    h = pg.locator("#rv-body .rv-proj .rv-proj-name")
    expect(h).to_have_text("Untitled project")
    assert _style(h, "color")[0] == OXBLOOD


def test_a_person_under_a_box_shows_their_details_and_no_longer_repeats_their_proposals(page_as, expect):
    _, pg = page_as()
    mia = person(box(pg, WAREHOUSE_HEAD), MIA)
    expect(mia.locator(".rv-name")).to_have_text("Mia Thornton")
    expect(mia.locator(".rv-company")).to_have_text("Switchgrass")
    expect(mia.locator(".rv-reach")).to_have_text(MIA + " · 816-555-0182")
    expect(mia.locator(".rv-prop, .rv-props, .rv-count")).to_have_count(0)
    expect(pg.locator("#rv-body .rv-card .rv-prop")).to_have_count(0)


def test_every_element_id_on_the_page_is_unique(page_as, expect):
    _, pg = page_as(EMERY)                       # an admin: pickers, kind notes, every button
    person(box(pg, SHOP_HEAD), MIA).get_by_role("button", name="Edit Mia Thornton's name, company or phone").click()
    expect(pg.locator("#rv-body form.rv-edit")).to_have_count(1)
    ids = pg.evaluate("() => Array.from(document.querySelectorAll('#rv-body [id]')).map(e => e.id)")
    assert ids and len(ids) == len(set(ids)), [i for i in ids if ids.count(i) > 1]
    for name in pg.evaluate("() => Array.from(document.querySelectorAll('#rv-body [aria-labelledby], #rv-body"
                            " [aria-describedby], #rv-body label[for]')).flatMap(e => [e.getAttribute('aria-labelledby'),"
                            " e.getAttribute('aria-describedby'), e.getAttribute('for')]).filter(Boolean)"):
        for ref in name.split():
            assert ref in ids, ref


# ── one person under two boxes ───────────────────────────────────────────────────────────────────
def test_adding_a_person_under_one_box_moves_them_to_added_under_both(env, page_as, expect):
    p, pg = page_as(AVERY)
    person(box(pg, SHOP_HEAD), MIA).get_by_role("button", name="Add Mia Thornton to BD").click()
    expect(pg.locator('#rv-body .rv-card[data-email="%s"]' % MIA)).to_have_count(0)
    assert tabs(pg) == ["To review 4", "Added 1", "Not added 0"], "a person under two boxes counts once"
    assert box_names(pg) == [
        (HEADS[0], ["Eli Marchetti"]),
        (HEADS[1], ["Zoe Brook", "No name yet"]),
        (HEADS[2], ["No name yet"]),
        (HEADS[3], ["No name yet"]),
    ], "Shop Floor had no one else: it leaves To review"
    show(pg, expect, "added")
    assert box_names(pg) == [(WAREHOUSE_HEAD, ["Mia Thornton"]), (SHOP_HEAD, ["Mia Thornton"])]
    for head in (WAREHOUSE_HEAD, SHOP_HEAD):
        expect(person(box(pg, head), MIA).locator(".rv-added")).to_contain_text("Added to BD by Avery Quill · ")
        expect(person(box(pg, head), MIA).locator("button")).to_have_count(0)
    shot(pg, "review-projects-added-desktop.png")
    # A second add is impossible from the page (the buttons are gone); reached anyway, the server says 409.
    status = pg.evaluate("e => window.BDApi.post('%s', {email: e}).then(() => 200, err => err.status)" % ADD, MIA)
    assert status == 409
    assert run_sql(env[1], "select count(*) as n from bd.contacts where email_lower = %s", (MIA,))[0]["n"] == 1
    assert p.bd_errors() == [(409, ADD)]
    p.http.clear()


def test_setting_aside_and_moving_back_change_the_person_under_both_boxes(page_as, expect):
    _, pg = page_as(CASEY)
    person(box(pg, ANNEX_HEAD), ANN).get_by_role("button", name="Mark %s as not a BD contact" % ANN).click()
    expect(pg.locator('#rv-body .rv-card[data-email="%s"]' % ANN)).to_have_count(0)
    assert tabs(pg) == ["To review 4", "Added 0", "Not added 1"]
    assert [h for h, _ in box_names(pg)] == [HEADS[0], HEADS[1], HEADS[4]]
    show(pg, expect, "not_a_bd_contact")
    assert box_names(pg) == [(LOBBY_HEAD, ["No name yet"]), (ANNEX_HEAD, ["No name yet"])]
    expect(person(box(pg, ANNEX_HEAD), ANN).locator(".rv-aside")).to_contain_text("Set aside by Casey Moret")
    person(box(pg, LOBBY_HEAD), ANN).get_by_role("button", name="Move back %s to To review" % ANN).click()
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one set aside.")
    show(pg, expect, "to_review")
    assert [h for h, _ in box_names(pg)] == HEADS
    assert tabs(pg) == ["To review 5", "Added 0", "Not added 0"]


def test_a_correction_made_under_one_box_shows_under_the_other(page_as, expect):
    p, pg = page_as(AVERY)
    shop, warehouse = box(pg, SHOP_HEAD), box(pg, WAREHOUSE_HEAD)
    person(shop, MIA).get_by_role("button", name="Edit Mia Thornton's name, company or phone").click()
    expect(person(shop, MIA).locator("form.rv-edit")).to_have_count(1)
    expect(person(warehouse, MIA).locator("form.rv-edit")).to_have_count(0)   # the form opens where it was pressed
    expect(person(shop, MIA).get_by_label("Company")).to_be_focused()
    person(shop, MIA).get_by_label("Company").fill("Switchgrass Holdings")
    person(shop, MIA).get_by_role("button", name="Save").click()
    expect(person(box(pg, SHOP_HEAD), MIA).locator(".rv-company")).to_have_text("Switchgrass Holdings")
    expect(person(box(pg, WAREHOUSE_HEAD), MIA).locator(".rv-company")).to_have_text("Switchgrass Holdings")
    expect(person(box(pg, SHOP_HEAD), MIA).locator("button[data-act=edit]")).to_be_focused()
    assert p.posted == [(EDIT, {"email": MIA, "company": "Switchgrass Holdings"})]


def test_the_edit_form_moves_to_the_other_box_with_what_was_typed(page_as, expect):
    """The same person in two boxes has one form: Edit under the other box moves it there, typing kept;
    while it is open, their Add and Not a BD contact wait under the other box."""
    _, pg = page_as(AVERY)
    person(box(pg, SHOP_HEAD), MIA).get_by_role("button", name="Edit Mia Thornton's name, company or phone").click()
    person(box(pg, SHOP_HEAD), MIA).get_by_label("Name").fill("Mia Thornton-Reyes")
    other = person(box(pg, WAREHOUSE_HEAD), MIA)
    expect(other.get_by_role("button", name="Add Mia Thornton to BD")).to_be_disabled()
    expect(other.get_by_role("button", name="Mark Mia Thornton as not a BD contact")).to_be_disabled()
    expect(person(box(pg, WAREHOUSE_HEAD), ZOE).get_by_role("button", name="Add Zoe Brook to BD")).to_be_enabled()
    other.get_by_role("button", name="Edit Mia Thornton's name, company or phone").click()
    expect(pg.locator("#rv-body form.rv-edit")).to_have_count(1)
    form = person(box(pg, WAREHOUSE_HEAD), MIA).locator("form.rv-edit")
    expect(form.get_by_label("Name")).to_have_value("Mia Thornton-Reyes")
    form.get_by_label("Name").press("Enter")
    expect(pg.locator("#rv-body form.rv-edit")).to_have_count(0)
    assert words(pg.locator('#rv-body .rv-card[data-email="%s"] .rv-name' % MIA)) == ["Mia Thornton-Reyes"] * 2


def test_an_open_form_says_on_the_other_card_where_it_is_even_when_its_box_is_filtered_out(page_as, expect):
    """Ann's form is open under Clinic Annex (GC). Her card under Clinic Lobby says where, and its Add and
    Not a BD contact, which wait for the form, point at that line. With the Direct filter the Annex box is
    hidden, and the line is the one thing on screen that says why her buttons are off."""
    held = "Being corrected under Clinic Annex. Press Edit here to bring the form over."
    _, pg = page_as(AVERY)
    person(box(pg, ANNEX_HEAD), ANN).get_by_role("button", name="Edit %s's name, company or phone" % ANN).click()
    expect(person(box(pg, LOBBY_HEAD), ANN).locator(".rv-held")).to_have_text(held)
    expect(person(box(pg, ANNEX_HEAD), ANN).locator(".rv-held")).to_have_count(0)
    pg.click('#rv-pipes [data-pipe="direct"]')
    expect(pg.locator("#rv-body form.rv-edit")).to_have_count(0)
    other = person(box(pg, LOBBY_HEAD), ANN)
    note = other.locator(".rv-held")
    expect(note).to_have_text(held)
    nid = note.get_attribute("id")
    waiting = other.locator("button[data-act=add], button[data-act=add-maintenance], button[data-act=set-aside]")
    assert waiting.count() >= 2
    for b in waiting.all():
        expect(b).to_be_disabled()
        assert nid in (b.get_attribute("aria-describedby") or "").split()
    expect(person(box(pg, WAREHOUSE_HEAD), MIA).locator(".rv-held")).to_have_count(0)
    other.get_by_role("button", name="Edit %s's name, company or phone" % ANN).click()
    expect(person(box(pg, LOBBY_HEAD), ANN).locator("form.rv-edit")).to_have_count(1)
    expect(pg.locator("#rv-body .rv-held")).to_have_count(0)


def test_an_owner_picked_under_one_box_is_the_pick_under_the_other(env, page_as, expect):
    p, pg = page_as(EMERY)
    person(box(pg, WAREHOUSE_HEAD), MIA).get_by_label("Owner").select_option(label="Blair Fenn")
    expect(person(box(pg, SHOP_HEAD), MIA).get_by_label("Owner")).to_have_value("2")
    expect(person(box(pg, WAREHOUSE_HEAD), ZOE).get_by_label("Owner")).to_have_value("1")
    pg.fill("#rv-q", "thornton")                             # a redraw keeps it in both
    expect(person(box(pg, WAREHOUSE_HEAD), MIA).get_by_label("Owner")).to_have_value("2")
    expect(person(box(pg, SHOP_HEAD), MIA).get_by_label("Owner")).to_have_value("2")
    person(box(pg, SHOP_HEAD), MIA).get_by_role("button", name="Add Mia Thornton to BD").click()
    expect(pg.locator('#rv-body .rv-card[data-email="%s"]' % MIA)).to_have_count(0)
    assert p.posted == [(ADD, {"email": MIA, "owner_id": 2})]
    assert contact_of(env, MIA)["owner_id"] == 2


# ── focus after an action ────────────────────────────────────────────────────────────────────────
def test_after_an_add_focus_goes_to_the_next_add_in_the_same_box(page_as, expect):
    _, pg = page_as(AVERY)
    person(box(pg, WAREHOUSE_HEAD), ZOE).get_by_role("button", name="Add Zoe Brook to BD").click()
    # the card after Zoe's in the same box, not the box's first
    expect(person(box(pg, WAREHOUSE_HEAD), PM).locator("button[data-act=add]")).to_be_focused()
    person(box(pg, WAREHOUSE_HEAD), MIA).get_by_role("button", name="Mark Mia Thornton as not a BD contact").click()
    expect(person(box(pg, WAREHOUSE_HEAD), PM).locator("button[data-act=set-aside]")).to_be_focused()
    # the box's last person set aside: the box leaves, and focus goes to the same button in the next box
    pg.keyboard.press("Enter")
    expect(pg.locator("#rv-body .rv-proj")).to_have_count(3)
    expect(person(box(pg, LOBBY_HEAD), ANN).locator("button[data-act=set-aside]")).to_be_focused()


def test_after_an_add_that_empties_two_boxes_focus_goes_to_the_next_box_still_there(page_as, expect):
    """Mia is the only person in X and in Y. Adding her under Y takes both boxes off To review: focus goes
    to Z, the first box after Y still on the tab, not W, the box now at Y's old place."""
    rows = [
        line(MIA, "2026-10-20T15:00:00+00:00", "p-x", "Box X", name="Mia Thornton"),
        line(MIA, "2026-10-10T15:00:00+00:00", "p-y", "Box Y", name="Mia Thornton"),
        line(ELI, "2026-10-05T15:00:00+00:00", "p-z", "Box Z", name="Eli Marchetti"),
        line(ZOE, "2026-10-01T15:00:00+00:00", "p-w", "Box W", name="Zoe Brook"),
    ]
    _, pg = page_as(AVERY, rows=rows)
    boxes = pg.locator("#rv-body .rv-proj")
    expect(boxes.nth(1).locator("h2")).to_have_text("Box Y")
    boxes.nth(1).get_by_role("button", name="Add Mia Thornton to BD").click()
    expect(boxes).to_have_count(2)
    expect(boxes.nth(0).locator("h2")).to_have_text("Box Z")
    expect(person(boxes.nth(0), ELI).locator("button[data-act=add]")).to_be_focused()


def test_after_a_set_aside_focus_stays_in_the_box_it_was_taken_in(page_as, expect):
    _, pg = page_as(AVERY)
    person(box(pg, WAREHOUSE_HEAD), MIA).get_by_role("button", name="Mark Mia Thornton as not a BD contact").click()
    expect(person(box(pg, WAREHOUSE_HEAD), ZOE).locator("button[data-act=set-aside]")).to_be_focused()


# ── search and the pipeline filter ───────────────────────────────────────────────────────────────
def test_search_shows_only_boxes_with_a_match_and_only_the_matching_people(page_as, expect):
    p, pg = page_as()
    pg.fill("#rv-q", "thornton")
    assert box_names(pg) == [(WAREHOUSE_HEAD, ["Mia Thornton"]), (SHOP_HEAD, ["Mia Thornton"])]
    pg.fill("#rv-q", "switchgrass")                          # a company (and the email's domain)
    assert box_names(pg) == [(WAREHOUSE_HEAD, ["Mia Thornton", "Zoe Brook", "No name yet"]),
                             (SHOP_HEAD, ["Mia Thornton"])]
    pg.fill("#rv-q", "ann.roe@kawriver")                     # an email
    assert box_names(pg) == [(LOBBY_HEAD, ["No name yet"]), (ANNEX_HEAD, ["No name yet"])]
    pg.fill("#rv-q", "nobody at all")
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one matches.")
    expect(pg.locator("#rv-body .rv-proj")).to_have_count(0)
    assert tabs(pg) == ["To review 5", "Added 0", "Not added 0"], "a count is everyone left, not the matches"
    pg.fill("#rv-q", "")
    expect(pg.locator("#rv-body .rv-proj")).to_have_count(5)
    assert p.asked == ["GET " + ROUTE], "searching sends nothing"
    assert "thornton" not in pg.url.lower() and "kawriver" not in pg.url.lower()


def test_the_pipeline_filter_goes_by_the_boxs_proposal(page_as, expect):
    p, pg = page_as()
    pg.click('#rv-pipes [data-pipe="gc"]')
    assert box_names(pg) == [(HEADS[0], ["Eli Marchetti"]), (ANNEX_HEAD, ["No name yet"])]
    pg.click('#rv-pipes [data-pipe="direct"]')
    assert [h for h, _ in box_names(pg)] == [WAREHOUSE_HEAD, LOBBY_HEAD, SHOP_HEAD]
    pg.fill("#rv-q", "kawriver")
    assert box_names(pg) == [(LOBBY_HEAD, ["No name yet"])], "the search and the filter work together"
    pg.fill("#rv-q", "eli")
    expect(pg.locator("#rv-body .rv-empty")).to_have_text("No one matches.")
    assert p.asked == ["GET " + ROUTE], "filtering sends nothing"


# ── decided people and the proposal side down ────────────────────────────────────────────────────
def test_with_the_proposal_list_down_added_is_grouped_by_the_snapshots_proposals(env, page_as, expect):
    _, pg = page_as(AVERY)
    person(box(pg, WAREHOUSE_HEAD), MIA).get_by_role("button", name="Add Mia Thornton to BD").click()
    expect(pg.locator("#rv-views")).to_contain_text("Added 1")
    _, down = page_as(DEVON, rows=[], freshness="offline")
    expect(down.locator("#rv-note")).to_have_text("The proposal list can't be reached right now.")
    expect(down.locator("#rv-body .rv-empty")).to_have_text("No one to show until the proposal list is back.")
    show(down, expect, "added")
    assert box_names(down) == [(WAREHOUSE_HEAD, ["Mia Thornton"]), (SHOP_HEAD, ["Mia Thornton"])]
    assert tabs(down) == ["To review 0", "Added 1", "Not added 0"]


def test_a_box_head_takes_the_newest_send_of_its_project(page_as, expect):
    """p-1 went to Mia on Oct 2 and was resent (a revision) to Zoe on Oct 16. Mia's card is listed first
    (her newest proposal is Oct 20), yet the head reads the Oct 16 send and the box sorts by it."""
    rows = [
        line(MIA, "2026-10-20T15:00:00+00:00", "p-7", "Dock Floor", bid=5000.0, name="Mia Thornton"),
        line(MIA, "2026-10-02T15:00:00+00:00", "p-1", "Warehouse 2 Sealer", bid=40000.0, name="Mia Thornton"),
        line(ZOE, "2026-10-16T14:30:00+00:00", "p-1", "Warehouse 2 Sealer", outcome="Won", name="Zoe Brook"),
        line(ELI, "2026-10-10T15:00:00+00:00", "p-3", "Tasting Room Floor", pipeline="gc", bid=21300.0,
             name="Eli Marchetti"),
    ]
    _, pg = page_as(AVERY, rows=rows)
    assert heads(pg) == [
        "Dock Floor Direct $5,000 Sent Oct 20, 2026 Waiting",
        "Warehouse 2 Sealer Direct $42,800 Sent Oct 16, 2026 Won",
        "Tasting Room Floor GC $21,300 Sent Oct 10, 2026 Waiting",
    ]


@pytest.mark.parametrize("first", [ZOE, MIA], ids=["zoe-first", "mia-first"])
def test_offline_a_box_head_on_the_same_send_takes_the_settled_outcome(env, page_as, expect, first):
    """With the list down every card is its decision's snapshot. One person was added while p-1 was
    Waiting, the other after it was Won, on the same send: the head says Won whichever card comes first."""
    later = MIA if first == ZOE else ZOE
    waiting = [dict(r, outcome="Waiting") if r["project_id"] == "p-1" else r for r in ROWS]
    _, pg = page_as(AVERY, rows=waiting)
    person(box(pg, WAREHOUSE_HEAD.replace(" Won", " Waiting")), first).locator("button[data-act=add]").click()
    expect(pg.locator("#rv-views")).to_contain_text("Added 1")
    _, won = page_as(AVERY)
    # the first add made Switchgrass a BD account, so this one is "Add to Switchgrass"
    person(box(won, WAREHOUSE_HEAD), later).locator("button[data-act=add]").click()
    expect(won.locator("#rv-views")).to_contain_text("Added 2")
    _, down = page_as(DEVON, rows=[], freshness="offline")
    show(down, expect, "added")
    assert heads(down)[0] == WAREHOUSE_HEAD


def test_a_decided_person_with_no_proposal_on_record_shows_in_a_last_box(env, page_as, expect):
    """Only a decision copied from the old BD review can carry no proposal (spec open question 4)."""
    run_sql(env[1], "insert into bd.potential_contacts (email, state, decided_at, snapshot) values"
                    " ('old.lead@prairiewind.example.com', 'not_a_bd_contact', now(),"
                    " '{\"name\": \"Old Lead\", \"company\": \"Prairie Wind\", \"proposals\": []}'::jsonb)")
    _, pg = page_as(AVERY)
    person(box(pg, LOBBY_HEAD), ANN).get_by_role("button", name="Mark %s as not a BD contact" % ANN).click()
    expect(pg.locator("#rv-views")).to_contain_text("Not added 2")
    show(pg, expect, "not_a_bd_contact")
    assert box_names(pg) == [(LOBBY_HEAD, ["No name yet"]), (ANNEX_HEAD, ["No name yet"]),
                             ("No proposal on record", ["Old Lead"])]
    none = pg.locator("#rv-body .rv-proj-name", has_text="No proposal on record")
    assert _style(none, "color")[0] != OXBLOOD, "not a project's name, so it is not dressed as one"
    pg.click('#rv-pipes [data-pipe="gc"]')
    assert [h for h, _ in box_names(pg)] == [ANNEX_HEAD], "no pipeline, so not on Direct or GC"


# ── who reads what ───────────────────────────────────────────────────────────────────────────────
def test_a_manager_reads_the_grouped_tabs_with_no_buttons(page_as, expect):
    _, pg = page_as(DEVON)
    assert [h for h, _ in box_names(pg)] == HEADS
    assert pg.locator("#rv-body button, #rv-body select, #rv-body form, #rv-body input").count() == 0


@pytest.mark.parametrize("email", [AVERY, EMERY], ids=["salesperson", "admin"])
def test_on_a_phone_the_boxes_fit_and_every_control_is_big_enough(page_as, expect, email):
    _, pg = page_as(email, viewport=PHONE)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    for b in pg.locator("#rv-body .rv-proj").all():
        bb = b.bounding_box()
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, bb
    controls = pg.locator("#rv-body button, #rv-body select")
    # seven people's rows, and each of the five boxes' Add all bar (#1094: two buttons, and a picker for an admin)
    assert controls.count() == (7 * 5 + 5 * 3 if email == EMERY else 7 * 4 + 5 * 2)
    for i in range(controls.count()):
        bb = controls.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, (i, bb)
    shot(pg, "review-projects-to-review-%s-phone.png" % ("admin" if email == EMERY else "salesperson"))
