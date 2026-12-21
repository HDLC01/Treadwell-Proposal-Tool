"""Add all to BD and Add all as maintenance on a project box (/bd/review.html, #1094, spec #1089) in a real
Chromium.

The live app runs on the fixture seed (Wed 2026-11-04) with the sent-proposal people provider faked at the one
hook BD reads (tests/_bd_e2e_server.py), as the other review suites do. Each project box on To review that has
someone the viewer may add gets two buttons, Add all to BD and Add all as maintenance, and (for an admin or an
assistant) one Owner picker that starts on the first active salesperson. One press is one request for the
box; whoever cannot be added is skipped, and the box says who and why.

    p-1  Warehouse 2 Sealer  Direct  Oct 16  Jo Park (Bluestem, a BD account), Lee Tran and Mia Thornton
                                             (Switchgrass, new), Pat Lund (Kaw Valley, a Maintenance account),
                                             ann.roe@ (no name)
    p-4  Freezer Floor       Direct  Oct 1   Kim Ash (Kaw Valley)
    p-2  Shop Floor          Direct  Sep 2   Eli Marchetti (Brightwater, new), Mia Thornton

Seven people. After each test the contacts Add made, their history, the accounts it made, every decision and
any archive are cleared, so the next test starts from the seed.
"""
import json
import os
import pathlib

import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app_db, require_playwright, run_sql, set_sent_proposals, sideways

AVERY = "avery.quill@example.com"         # salesperson (id 1, the first active salesperson)
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
ROUTE = "/api/bd/review/candidates"
ADD, ADD_ALL = ROUTE + "/add", ROUTE + "/add-all"
SHOTS = os.environ.get("BD_SHOTS_DIR")
KAW, BLUESTEM = 17, 16
# One Add all adds a whole box, one person at a time on the server: on a loaded CI box (six browsers and their
# servers at once) its answer can take longer than an expect's default 5 seconds, so the first wait after a
# press gets longer.
ANSWER = 20000

MIA, LEE = "mia.thornton@switchgrass.example.com", "lee.tran@switchgrass.example.com"
JO, PAT = "jo.park@bluestem.example.com", "pat.lund@kawvalley.example.com"
ANN, KIM = "ann.roe@kawriver.example.com", "kim.ash@kawvalley.example.com"
ELI = "eli.marchetti@brightwater.example.com"
# the box's order: by name A to Z, then the nameless by email
WAREHOUSE_PEOPLE = [JO, LEE, MIA, PAT, ANN]


def line(email, sent_at, project_id, project_name, **kw):
    out = {"project_id": project_id, "project_name": project_name, "scope_name": None, "pipeline": "direct",
           "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting", "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


W, F, S = ("2026-10-16T14:30:00+00:00", "p-1", "Warehouse 2 Sealer"), ("2026-10-01T15:00:00+00:00", "p-4",
           "Freezer Floor"), ("2026-09-02T15:00:00+00:00", "p-2", "Shop Floor")
ROWS = [
    line(MIA, *W, name="Mia Thornton", phone="816-555-0182"),
    line(LEE, *W, name="Lee Tran"),
    line(JO, *W, name="Jo Park", phone="913-555-0150"),
    line(PAT, *W, name="Pat Lund", phone="785-555-0160"),
    line(ANN, *W),
    line(KIM, *F, name="Kim Ash"),
    line(ELI, *S, name="Eli Marchetti"),
    line(MIA, *S, name="Mia Thornton"),
]
WAREHOUSE = "Warehouse 2 Sealer"
FREEZER = "Freezer Floor"
SHOP = "Shop Floor"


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
        p.posted = []
        p.page.on("request", lambda r: r.method == "POST" and "/api/bd/review/" in r.url
                  and p.posted.append((r.url[len(base):], json.loads(r.post_data))))
        opened.append(p)
        pg = p.open_signed_in("/bd/review.html")
        pg.locator("#rv-body[aria-busy=false]").wait_for(timeout=15000)
        return p, pg
    yield _open
    run_sql(url, "update bd.companies set archived_at = null, archived_by = null where id = %s", (KAW,))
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


def box(pg, name):
    """The project box whose heading is `name`."""
    return pg.locator("#rv-body .rv-proj").filter(has=pg.locator("h2", has_text=name))


def box_names(pg):
    out = []
    boxes = pg.locator("#rv-body .rv-proj")
    for i in range(boxes.count()):
        b = boxes.nth(i)
        out.append((b.locator("h2").inner_text().strip(), words(b.locator(".rv-card .rv-name"))))
    return out


def bar(b):
    return b.locator(".rv-proj-bar")


def add_all_btn(b, maintenance=False):
    return b.locator("button[data-act=%s]" % ("add-all-maintenance" if maintenance else "add-all"))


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
    rows = run_sql(env[1], "select id, owner_id, company_id, category from bd.contacts where email_lower = %s",
                   (email,))
    assert len(rows) <= 1, rows
    return rows[0] if rows else None


def archive_kaw(env):
    run_sql(env[1], "update bd.companies set archived_at = now(), archived_by = 5 where id = %s", (KAW,))


def toast(pg):
    return pg.locator("#bd-toasts .toast").last


# ── the buttons ──────────────────────────────────────────────────────────────────────────────────────
def test_every_box_with_someone_to_add_has_both_buttons_and_a_salesperson_no_picker(page_as, expect):
    _, pg = page_as(AVERY)
    for name in (WAREHOUSE, FREEZER, SHOP):
        b = box(pg, name)
        expect(add_all_btn(b)).to_have_text("Add all to BD")
        expect(add_all_btn(b, True)).to_have_text("Add all as maintenance")
        expect(bar(b).locator("select")).to_have_count(0)     # a salesperson owns what they add
    expect(add_all_btn(box(pg, WAREHOUSE))).to_have_attribute("aria-label", "Add all 5 on Warehouse 2 Sealer to BD")
    expect(add_all_btn(box(pg, SHOP), True)).to_have_attribute("aria-label",
                                                                 "Add all 2 on Shop Floor as maintenance")
    shot(pg, "review-add-all-to-review-desktop.png")


def test_a_box_with_nobody_the_viewer_may_add_shows_neither_button(env, page_as, expect):
    """Kim, Freezer Floor's only person, is at Kaw Valley, archived: nobody there can be added."""
    archive_kaw(env)
    _, pg = page_as(AVERY)
    expect(person(box(pg, FREEZER), KIM).locator(".rv-company-note")).to_contain_text("is archived in BD")
    expect(bar(box(pg, FREEZER))).to_have_count(0)
    expect(box(pg, FREEZER).locator("button[data-act^=add-all]")).to_have_count(0)
    expect(add_all_btn(box(pg, WAREHOUSE))).to_be_visible()  # Pat is there too, but so are four others
    # the label counts who may be added: Pat, at the Archived account, is not one of them
    expect(add_all_btn(box(pg, WAREHOUSE))).to_have_attribute("aria-label", "Add all 4 on Warehouse 2 Sealer to BD")


def test_a_manager_sees_no_add_all(page_as, expect):
    _, pg = page_as(DEVON)
    expect(pg.locator("#rv-body .rv-proj")).to_have_count(3)
    expect(pg.locator("#rv-body .rv-proj-bar, #rv-body button, #rv-body select")).to_have_count(0)


def test_added_and_not_added_tabs_have_no_add_all(page_as, expect):
    _, pg = page_as(AVERY)
    person(box(pg, SHOP), ELI).locator("button[data-act=set-aside]").click()
    expect(pg.locator("#rv-views")).to_contain_text("Not added 1")
    show(pg, expect, "not_a_bd_contact")
    expect(pg.locator("#rv-body .rv-proj")).to_have_count(1)
    expect(pg.locator("#rv-body .rv-proj-bar")).to_have_count(0)


@pytest.mark.parametrize("email", [EMERY, CASEY], ids=["admin", "assistant"])
def test_the_boxs_owner_picker_starts_on_the_first_salesperson_and_the_pick_sticks(page_as, expect, email):
    _, pg = page_as(email)
    pick = bar(box(pg, WAREHOUSE)).get_by_label("Owner")
    expect(pick).to_have_value("1")
    opts = words(pick.locator("option"))
    assert ("Me (Emery Stoll)" in opts) == (email == EMERY)
    assert "Avery Quill" in opts and "Blair Fenn" in opts
    pick.select_option(label="Blair Fenn")
    expect(bar(box(pg, SHOP)).get_by_label("Owner")).to_have_value("1")     # one pick per box
    pg.fill("#rv-q", "thornton")                             # a redraw keeps it
    expect(bar(box(pg, WAREHOUSE)).get_by_label("Owner")).to_have_value("2")
    pg.fill("#rv-q", "")
    expect(bar(box(pg, WAREHOUSE)).get_by_label("Owner")).to_have_value("2")


# ── one press ────────────────────────────────────────────────────────────────────────────────────────
def test_add_all_to_bd_adds_everyone_who_can_be_and_the_box_says_who_was_skipped(env, page_as, expect):
    p, pg = page_as(AVERY)
    assert tabs(pg) == ["To review 7", "Added 0", "Not added 0"]
    add_all_btn(box(pg, WAREHOUSE)).click()
    note = box(pg, WAREHOUSE).locator(".rv-proj-note")
    expect(note).to_be_visible(timeout=ANSWER)
    assert p.posted == [(ADD_ALL, {"project_id": "p-1", "emails": WAREHOUSE_PEOPLE})], "one request for the box"
    assert tabs(pg) == ["To review 3", "Added 4", "Not added 0"], "people, at once"
    expect(note.locator("p")).to_have_text("Skipped 1 person:")
    expect(note.locator("li")).to_have_text(["%s: No name yet. Edit their card first." % ANN])
    expect(note).to_be_focused()
    assert box_names(pg) == [(WAREHOUSE, ["No name yet"]), (FREEZER, ["Kim Ash"]), (SHOP, ["Eli Marchetti"])]
    expect(toast(pg)).to_contain_text("Added 4 people: 3 to BD, 1 as maintenance. Skipped 1.")
    want = {JO: ("bd", BLUESTEM), LEE: ("bd", None), MIA: ("bd", None), PAT: ("maintenance", KAW)}
    for email, (category, company) in want.items():
        c = contact_of(env, email)
        assert (c["owner_id"], c["category"]) == (1, category), email
        if company:
            assert c["company_id"] == company, email
    assert contact_of(env, LEE)["company_id"] == contact_of(env, MIA)["company_id"], "one new Switchgrass"
    assert contact_of(env, ANN) is None
    shot(pg, "review-add-all-skipped-desktop.png")
    show(pg, expect, "added")
    assert box_names(pg) == [(WAREHOUSE, ["Jo Park", "Lee Tran", "Mia Thornton", "Pat Lund"]),
                             (SHOP, ["Mia Thornton"])], "Mia shows Added under both of her proposals"
    expect(person(box(pg, WAREHOUSE), PAT).locator(".rv-added")).to_contain_text("Added as maintenance by Avery Quill")


def test_add_all_as_maintenance_with_the_owner_picked_on_the_box(env, page_as, expect):
    p, pg = page_as(CASEY)
    bar(box(pg, WAREHOUSE)).get_by_label("Owner").select_option(label="Blair Fenn")
    add_all_btn(box(pg, WAREHOUSE), True).click()
    expect(box(pg, WAREHOUSE).locator(".rv-proj-note")).to_be_visible(timeout=ANSWER)
    assert p.posted == [(ADD_ALL, {"project_id": "p-1", "emails": WAREHOUSE_PEOPLE, "owner_id": 2,
                                   "as_maintenance": True})]
    got = {e: contact_of(env, e) for e in (JO, LEE, MIA, PAT)}
    assert {e: (c["owner_id"], c["category"]) for e, c in got.items()} == {
        JO: (2, "bd"), LEE: (2, "maintenance"), MIA: (2, "maintenance"), PAT: (2, "maintenance")}
    expect(toast(pg)).to_contain_text("Added 4 people: 1 to BD, 3 as maintenance. Skipped 1.")


def test_a_box_whose_everyone_is_added_leaves_and_focus_goes_to_the_next_boxs_add_all(page_as, expect):
    _, pg = page_as(AVERY)
    add_all_btn(box(pg, FREEZER), True).click()
    expect(box(pg, FREEZER)).to_have_count(0, timeout=ANSWER)
    expect(add_all_btn(box(pg, SHOP), True)).to_be_focused()
    expect(toast(pg)).to_contain_text("Added Kim Ash as maintenance.")


def test_people_decided_meanwhile_by_someone_else_are_skipped_and_move_to_their_tab(env, page_as, expect):
    _, pg = page_as(AVERY)
    _, other = page_as(EMERY)
    person(box(other, WAREHOUSE), LEE).locator("button[data-act=add]").click()
    expect(other.locator("#rv-views")).to_contain_text("Added 1")
    person(box(other, WAREHOUSE), JO).locator("button[data-act=set-aside]").click()
    expect(other.locator("#rv-views")).to_contain_text("Not added 1")
    lee = contact_of(env, LEE)["id"]
    add_all_btn(box(pg, WAREHOUSE)).click()
    note = box(pg, WAREHOUSE).locator(".rv-proj-note")
    expect(note).to_contain_text("Skipped 3 people:", timeout=ANSWER)
    expect(note).to_contain_text("Lee Tran: Already added to BD.")
    expect(note).to_contain_text("Jo Park: Already marked as not a BD contact.")
    assert contact_of(env, LEE)["id"] == lee and contact_of(env, JO) is None, "never twice"
    assert tabs(pg) == ["To review 3", "Added 3", "Not added 1"], "the people decided elsewhere moved at once"
    show(pg, expect, "added")
    expect(person(box(pg, WAREHOUSE), LEE).locator(".rv-added")).to_contain_text("Added to BD by Emery Stoll")


def test_a_box_left_with_nobody_on_to_review_still_says_who_was_skipped_and_why(page_as, expect):
    """Emery set Eli aside and added Kim after Avery's page loaded. Shop Floor's Add all adds Mia and skips Eli,
    and Freezer Floor's adds nobody: both boxes have nobody left To review, yet each stays with its note."""
    _, pg = page_as(AVERY)
    _, other = page_as(EMERY)
    person(box(other, SHOP), ELI).locator("button[data-act=set-aside]").click()
    expect(other.locator("#rv-views")).to_contain_text("Not added 1")
    person(box(other, FREEZER), KIM).locator("button[data-act=add]").click()
    expect(other.locator("#rv-views")).to_contain_text("Added 1")
    add_all_btn(box(pg, SHOP)).click()
    note = box(pg, SHOP).locator(".rv-proj-note")
    expect(note.locator("li")).to_have_text(["Eli Marchetti: Already marked as not a BD contact."], timeout=ANSWER)
    expect(note.locator("p")).to_have_text("Skipped 1 person:")
    expect(note).to_be_focused()
    expect(box(pg, SHOP).locator(".rv-card, .rv-proj-bar")).to_have_count(0)
    expect(toast(pg)).to_contain_text("Added Mia Thornton to BD. Skipped 1.")
    add_all_btn(box(pg, FREEZER)).click()
    note = box(pg, FREEZER).locator(".rv-proj-note")
    expect(note.locator("li")).to_have_text(["Kim Ash: Already added to BD."], timeout=ANSWER)
    expect(box(pg, FREEZER).locator(".rv-card, .rv-proj-bar")).to_have_count(0)
    expect(toast(pg)).to_contain_text("Nobody was added. Skipped 1.")
    assert tabs(pg) == ["To review 4", "Added 2", "Not added 1"]
    assert [n for n, _ in box_names(pg)] == [WAREHOUSE, FREEZER, SHOP], "the boxes keep their order"
    shot(pg, "review-add-all-empty-box-desktop.png")


def test_a_failure_after_some_were_added_reloads_the_list(env, page_as, expect):
    """The server added everyone it could, then the answer was lost (a 500 from a proxy, say): the page reloads
    rather than showing people in BD as still To review."""
    p, pg = page_as(AVERY)

    def lost(route):
        route.fetch()                                        # the server does the work
        route.fulfill(status=500, content_type="application/json",
                      body='{"ok": false, "error": "error", "message": "Something went wrong."}')
    pg.route("**" + ADD_ALL, lost)
    add_all_btn(box(pg, WAREHOUSE)).click()
    expect(pg.locator("#rv-views")).to_contain_text("Added 4", timeout=ANSWER)
    assert tabs(pg) == ["To review 3", "Added 4", "Not added 0"]
    expect(person(box(pg, WAREHOUSE), MIA)).to_have_count(0)
    expect(toast(pg)).to_contain_text("Something went wrong.")
    assert contact_of(env, MIA) is not None
    assert p.bd_errors() == [(500, ADD_ALL)]
    p.http.clear()


def test_with_the_proposal_list_down_add_all_adds_nobody_and_the_page_says_so(env, page_as, expect):
    p, pg = page_as(AVERY)
    set_sent_proposals(env[0], [], "offline")                # it went down after the page loaded
    add_all_btn(box(pg, WAREHOUSE)).click()
    expect(pg.locator("#rv-body")).to_contain_text("No one to show until the proposal list is back.", timeout=ANSWER)
    expect(toast(pg)).to_contain_text("The proposal list can't be reached right now. Nobody was added.")
    assert all(contact_of(env, e) is None for e in WAREHOUSE_PEOPLE)
    assert p.bd_errors() == [(503, ADD_ALL)]
    p.http.clear()


def test_the_add_all_buttons_are_off_while_the_box_is_busy_so_a_double_press_is_one_request(env, page_as, expect):
    p, pg = page_as(AVERY)
    held = []
    pg.route("**" + ADD_ALL, lambda route: held.append(route))     # the answer waits until the checks below are done
    add_all_btn(box(pg, SHOP)).click()
    expect(add_all_btn(box(pg, SHOP))).to_be_disabled()
    expect(add_all_btn(box(pg, SHOP))).to_have_attribute("aria-busy", "true")
    expect(add_all_btn(box(pg, WAREHOUSE))).to_be_disabled()   # every other button waits too
    expect(person(box(pg, WAREHOUSE), MIA).locator("button[data-act=add]")).to_be_disabled()
    add_all_btn(box(pg, SHOP)).click(force=True)
    pg.wait_for_timeout(300)
    assert len(held) == 1
    held[0].continue_()
    expect(box(pg, SHOP)).to_have_count(0, timeout=ANSWER)
    assert [u for u, _b in p.posted] == [ADD_ALL]
    assert contact_of(env, ELI) is not None and contact_of(env, MIA) is not None


def test_search_narrows_the_box_and_add_all_sends_only_the_people_shown(page_as, expect):
    p, pg = page_as(AVERY)
    pg.fill("#rv-q", "switchgrass")
    expect(add_all_btn(box(pg, WAREHOUSE))).to_have_attribute("aria-label", "Add all 2 on Warehouse 2 Sealer to BD")
    add_all_btn(box(pg, WAREHOUSE)).click()
    expect(pg.locator("#rv-views")).to_contain_text("Added 2", timeout=ANSWER)
    assert p.posted == [(ADD_ALL, {"project_id": "p-1", "emails": [LEE, MIA]})]


def test_add_all_waits_while_a_form_in_the_box_is_open(page_as, expect):
    _, pg = page_as(AVERY)
    person(box(pg, WAREHOUSE), ANN).locator("button[data-act=edit]").click()
    expect(add_all_btn(box(pg, WAREHOUSE))).to_be_disabled()
    expect(add_all_btn(box(pg, WAREHOUSE), True)).to_be_disabled()
    expect(add_all_btn(box(pg, SHOP))).to_be_enabled()
    person(box(pg, WAREHOUSE), ANN).get_by_label("Name").fill("Ann Roe")
    person(box(pg, WAREHOUSE), ANN).get_by_role("button", name="Save").click()
    expect(add_all_btn(box(pg, WAREHOUSE))).to_be_enabled()


def test_an_archived_accounts_person_in_the_box_is_skipped_with_restore_first(env, page_as, expect):
    archive_kaw(env)
    _, pg = page_as(AVERY)
    add_all_btn(box(pg, WAREHOUSE)).click()
    note = box(pg, WAREHOUSE).locator(".rv-proj-note")
    expect(note).to_contain_text("Pat Lund: Restore Kaw Valley Cold Storage first.", timeout=ANSWER)
    assert contact_of(env, PAT) is None and contact_of(env, MIA) is not None


# ── a phone ──────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email", [AVERY, EMERY], ids=["salesperson", "admin"])
def test_on_a_phone_the_box_buttons_fit_and_are_big_enough(page_as, expect, email):
    _, pg = page_as(email, viewport=PHONE)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    controls = pg.locator("#rv-body .rv-proj-bar button, #rv-body .rv-proj-bar select")
    assert controls.count() == 3 * (3 if email == EMERY else 2)
    for i in range(controls.count()):
        bb = controls.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, (i, bb)
    tag = "admin" if email == EMERY else "salesperson"
    shot(pg, "review-add-all-%s-phone.png" % tag)
    if email == AVERY:
        add_all_btn(box(pg, WAREHOUSE)).click()
        expect(box(pg, WAREHOUSE).locator(".rv-proj-note")).to_be_visible(timeout=ANSWER)
        assert sideways(pg) <= 1
        shot(pg, "review-add-all-skipped-phone.png")
