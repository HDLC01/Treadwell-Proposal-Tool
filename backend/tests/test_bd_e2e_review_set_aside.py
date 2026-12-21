"""Potential BD Contacts' Not a BD contact and Move back (/bd/review.html, #1028, spec #1022) in a real Chromium
against the live app.

The live app runs on the fixture seed (Wed 2026-11-04) with the sent-proposal people provider faked at the
one hook BD reads (tests/_bd_e2e_server.py), as tests/test_bd_e2e_review_add.py does: each test writes what
the proposal side "sent", and BD does the rest for real. After each test every decision is cleared, so the
next test starts from the seed.

    Mia Thornton   mia.thornton@switchgrass.example.com   two proposals; "Switchgrass"
    Eli Marchetti  eli.marchetti@brightwater.example.com  one GC proposal; "Brightwater"
    Sam Owner      sam.owner@gmail.com                    free mail: no company

BD logins: Avery Quill (salesperson), Casey Moret (assistant), Devon Hale (manager), Emery Stoll (admin).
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
SET_ASIDE = "/api/bd/review/candidates/set-aside"
MOVE_BACK = "/api/bd/review/candidates/move-back"
PHONE = {"width": 375, "height": 812}

MIA, ELI, SAM = "mia.thornton@switchgrass.example.com", "eli.marchetti@brightwater.example.com", "sam.owner@gmail.com"
# Screenshots for the PR (desktop 1280 and phone 375): BD_SHOTS_DIR, when set.
SHOTS = os.environ.get("BD_SHOTS_DIR")


def line(email, sent_at, project_id, project_name, pipeline="direct", bid=42800.0, outcome="Waiting", **kw):
    out = {"project_id": project_id, "project_name": project_name, "scope_name": None, "pipeline": pipeline,
           "bid": bid, "sent_at": sent_at, "outcome": outcome, "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    line(MIA, "2026-10-16T14:30:00+00:00", "p-1", "Warehouse 2 Sealer", outcome="Won", name="Mia Thornton",
         phone="816-555-0182", scope_name="Office"),
    line(MIA, "2026-09-02T15:00:00+00:00", "p-2", "Shop Floor", bid=18450.0, name="Mia Thornton"),
    line(ELI, "2026-10-30T15:00:00+00:00", "p-3", "Tasting Room Floor", pipeline="gc", bid=21300.0,
         outcome="Lost", name="Eli Marchetti"),
    line(SAM, "2026-10-24T15:00:00+00:00", "p-9", "Owner Storage", name="Sam Owner"),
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

    def _open(email=AVERY, viewport=DESKTOP, rows=ROWS, freshness="live"):
        set_sent_proposals(base, rows, freshness)
        p = Page(b, base, viewport, email=email)
        p.posted = []
        p.page.on("request", lambda r: r.method == "POST" and (r.url.endswith(SET_ASIDE) or r.url.endswith(MOVE_BACK))
                  and p.posted.append((r.url[len(base):], json.loads(r.post_data))))
        opened.append(p)
        pg = p.open_signed_in("/bd/review.html")
        pg.locator("#rv-body[aria-busy=false]").wait_for(timeout=15000)
        return p, pg
    yield _open
    run_sql(url, "delete from bd.potential_contacts")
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


def projects_of(pg, email):
    """The headings of the project boxes a person's card is under, in page order (#1092: the box's head
    carries the proposal; the card no longer lists it)."""
    return words(pg.locator("#rv-body .rv-proj").filter(has=pg.locator('.rv-card[data-email="%s"]' % email)).locator("h2"))


def show(pg, view, expect):
    pg.locator('#rv-views button[data-view="%s"]' % view).click()
    expect(pg.locator('#rv-views button[data-view="%s"]' % view)).to_have_attribute("aria-pressed", "true")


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


def state_of(env, email):
    rows = run_sql(env[1], "select state, company from bd.potential_contacts where email = %s", (email,))
    return rows[0] if rows else None


# ── the round trip ───────────────────────────────────────────────────────────────────────────────
def test_not_a_bd_contact_then_move_back_round_trips_a_card_with_the_counts_right(env, page_as, expect):
    p, pg = page_as(AVERY)
    assert tabs(pg) == ["To review 3", "Added 0", "Not added 0"]
    shot(pg, "review-to-review-desktop.png")
    mia = card_of(pg, MIA)
    mia.locator("button[data-act=edit]").click()
    mia.locator("form.rv-edit").get_by_label("Company").fill("Switchgrass Holdings")
    mia.locator("form.rv-edit").get_by_role("button", name="Save").click()
    expect(mia.locator(".rv-company")).to_have_text("Switchgrass Holdings")

    mia.get_by_role("button", name="Mark Mia Thornton as not a BD contact").click()
    expect(card_of(pg, MIA)).to_have_count(0)
    expect(pg.locator("#rv-views")).to_contain_text("Not added 1")
    assert tabs(pg) == ["To review 2", "Added 0", "Not added 1"]
    expect(pg.locator("#bd-toasts")).to_contain_text("Set Mia Thornton aside. They're on Not added.")
    assert p.posted == [(SET_ASIDE, {"email": MIA})], "the email in the body, nothing in the address"
    assert state_of(env, MIA)["state"] == "not_a_bd_contact"

    show(pg, "not_a_bd_contact", expect)
    aside = card_of(pg, MIA)
    expect(aside.locator(".rv-aside")).to_contain_text("Set aside by Avery Quill · ")
    assert projects_of(pg, MIA) == ["Warehouse 2 Sealer · Office", "Shop Floor"], "newest first"
    shot(pg, "review-not-added-desktop.png")

    aside.get_by_role("button", name="Move back Mia Thornton to To review").click()
    expect(card_of(pg, MIA)).to_have_count(0)
    expect(pg.locator("#rv-views")).to_contain_text("Not added 0")
    assert tabs(pg) == ["To review 3", "Added 0", "Not added 0"]
    expect(pg.locator("#bd-toasts")).to_contain_text("Moved Mia Thornton back to To review.")
    assert p.posted[-1] == (MOVE_BACK, {"email": MIA})

    show(pg, "to_review", expect)
    back = card_of(pg, MIA)
    expect(back.locator(".rv-company")).to_have_text("Switchgrass Holdings")      # the correction is kept
    expect(back.get_by_role("button", name="Add Mia Thornton to BD")).to_be_enabled()
    assert state_of(env, MIA) == {"state": "to_review", "company": "Switchgrass Holdings"}

    pg.reload()                                                                     # and the server agrees
    pg.locator("#rv-body[aria-busy=false]").wait_for(timeout=15000)
    assert tabs(pg) == ["To review 3", "Added 0", "Not added 0"]


def test_a_new_proposal_does_not_bring_a_set_aside_person_back(env, page_as, expect):
    _, pg = page_as(AVERY)
    card_of(pg, ELI).get_by_role("button", name="Mark Eli Marchetti as not a BD contact").click()
    expect(pg.locator("#rv-views")).to_contain_text("Not added 1")
    later = ROWS + [line(ELI, "2026-11-03T15:00:00+00:00", "p-12", "Barrel Room", pipeline="gc", name="Eli Marchetti")]
    _, again = page_as(CASEY, rows=later)
    assert tabs(again) == ["To review 2", "Added 0", "Not added 1"]
    show(again, "not_a_bd_contact", expect)
    assert projects_of(again, ELI) == ["Barrel Room", "Tasting Room Floor"]


def test_with_the_proposal_list_down_not_added_still_shows_from_its_snapshot(env, page_as, expect):
    _, pg = page_as(AVERY)
    card_of(pg, ELI).get_by_role("button", name="Mark Eli Marchetti as not a BD contact").click()
    expect(pg.locator("#rv-views")).to_contain_text("Not added 1")
    _, down = page_as(DEVON, rows=[], freshness="offline")
    expect(down.locator("#rv-note")).to_have_text("The proposal list can't be reached right now.")
    expect(down.locator("#rv-body .rv-empty")).to_have_text("No one to show until the proposal list is back.")
    assert tabs(down) == ["To review 0", "Added 0", "Not added 1"]
    show(down, "not_a_bd_contact", expect)
    eli = card_of(down, ELI)
    expect(eli.locator(".rv-aside")).to_contain_text("Set aside by Avery Quill")
    assert projects_of(down, ELI) == ["Tasting Room Floor"]
    expect(eli.locator("button")).to_have_count(0)                  # a manager reads, and never moves back


def test_moving_back_while_the_list_is_down_says_when_they_will_show(env, page_as, expect):
    _, pg = page_as(AVERY)
    card_of(pg, ELI).get_by_role("button", name="Mark Eli Marchetti as not a BD contact").click()
    expect(pg.locator("#rv-views")).to_contain_text("Not added 1")
    _, down = page_as(EMERY, rows=[], freshness="offline")
    show(down, "not_a_bd_contact", expect)
    card_of(down, ELI).get_by_role("button", name="Move back Eli Marchetti to To review").click()
    expect(down.locator("#bd-toasts")).to_contain_text(
        "Moved Eli Marchetti back. They'll show on To review when the proposal list is back.")
    assert tabs(down) == ["To review 0", "Added 0", "Not added 0"]
    assert state_of(env, ELI) is None



def test_moving_back_someone_now_in_bd_says_so(env, page_as, expect):
    """A Not added card left open while the person became a BD contact's match (here the phone typed on
    their card is the seed's Lena Ortiz's, 913-555-0107): the toast says they won't show because they are in
    BD, from the server's answer."""
    _, pg = page_as(AVERY)
    card_of(pg, ELI).get_by_role("button", name="Mark Eli Marchetti as not a BD contact").click()
    expect(pg.locator("#rv-views")).to_contain_text("Not added 1")
    show(pg, "not_a_bd_contact", expect)
    run_sql(env[1], "update bd.potential_contacts set phone = '913-555-0107' where email = %s", (ELI,))
    card_of(pg, ELI).get_by_role("button", name="Move back Eli Marchetti to To review").click()
    expect(pg.locator("#bd-toasts")).to_contain_text(
        "Moved Eli Marchetti back. They're in BD now, so they won't show on To review.")
    expect(card_of(pg, ELI)).to_have_count(0)
    assert tabs(pg) == ["To review 2", "Added 0", "Not added 0"]


def test_the_move_back_toast_reads_the_servers_freshness_not_the_last_load(env, page_as, expect):
    """The page loaded live, then the proposal list went down: the toast says why from the Move back's own
    answer."""
    _, pg = page_as(AVERY)
    card_of(pg, ELI).get_by_role("button", name="Mark Eli Marchetti as not a BD contact").click()
    expect(pg.locator("#rv-views")).to_contain_text("Not added 1")
    show(pg, "not_a_bd_contact", expect)
    set_sent_proposals(env[0], [], "offline")
    card_of(pg, ELI).get_by_role("button", name="Move back Eli Marchetti to To review").click()
    expect(pg.locator("#bd-toasts")).to_contain_text(
        "Moved Eli Marchetti back. They'll show on To review when the proposal list is back.")
    expect(card_of(pg, ELI)).to_have_count(0)

# ── who sees what ────────────────────────────────────────────────────────────────────────────────
def test_a_manager_sees_no_not_a_bd_contact_and_no_move_back(env, page_as, expect):
    run_sql(env[1], "insert into bd.potential_contacts (email, state, decided_by, decided_at)"
                    " values (%s, 'not_a_bd_contact', 1, now())", (ELI,))
    _, pg = page_as(DEVON)
    assert tabs(pg) == ["To review 2", "Added 0", "Not added 1"]
    assert pg.locator("#rv-body button").count() == 0
    show(pg, "not_a_bd_contact", expect)
    expect(card_of(pg, ELI).locator(".rv-aside")).to_contain_text("Set aside by Avery Quill")
    assert pg.locator("#rv-body button").count() == 0


def test_someone_else_deciding_first_says_why_and_reloads(env, page_as, expect):
    p, pg = page_as(AVERY)
    _, other = page_as(CASEY)
    card_of(other, MIA).get_by_role("button", name="Mark Mia Thornton as not a BD contact").click()
    expect(card_of(other, MIA)).to_have_count(0)
    card_of(pg, MIA).get_by_role("button", name="Mark Mia Thornton as not a BD contact").click()
    expect(pg.locator("#bd-toasts")).to_contain_text("Already marked as not a BD contact.")
    expect(pg.locator("#rv-views")).to_contain_text("Not added 1")
    expect(pg.locator("#rv-title")).to_be_focused()
    assert p.bd_errors() == [(409, SET_ASIDE)]
    p.http.clear()


def test_while_a_set_aside_is_out_every_other_button_waits(env, page_as, expect):
    _, pg = page_as(AVERY)
    held = []
    pg.route("**" + SET_ASIDE, lambda route: held.append(route))
    card_of(pg, MIA).get_by_role("button", name="Mark Mia Thornton as not a BD contact").click()
    for _ in range(100):
        if held:
            break
        pg.wait_for_timeout(50)
    assert held, "the page never sent it"
    expect(card_of(pg, MIA).locator("button[data-act=set-aside]")).to_have_attribute("aria-busy", "true")
    for b in card_of(pg, ELI).locator("button").all():
        expect(b).to_be_disabled()
    held[0].continue_()
    expect(card_of(pg, MIA)).to_have_count(0)
    expect(card_of(pg, ELI).locator("button[data-act=add]")).to_be_enabled()


# ── on a phone ───────────────────────────────────────────────────────────────────────────────────
def test_on_a_phone_both_buttons_fit_and_are_big_enough(env, page_as, expect):
    _, pg = page_as(AVERY, viewport=PHONE)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    aside_btns = pg.locator("#rv-body button[data-act=set-aside]")
    assert aside_btns.count() == 4                  # Mia's card under each of her two boxes (#1092)
    for i in range(aside_btns.count()):
        bb = aside_btns.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, (i, bb)
    shot(pg, "review-to-review-phone.png")
    card_of(pg, MIA).get_by_role("button", name="Mark Mia Thornton as not a BD contact").click()
    expect(card_of(pg, MIA)).to_have_count(0)
    show(pg, "not_a_bd_contact", expect)
    back = card_of(pg, MIA).get_by_role("button", name="Move back Mia Thornton to To review")
    bb = back.bounding_box()
    assert bb["height"] >= 44 and bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, bb
    assert sideways(pg) <= 1
    shot(pg, "review-not-added-phone.png")
