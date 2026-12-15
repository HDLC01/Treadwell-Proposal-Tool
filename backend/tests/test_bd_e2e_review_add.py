"""Potential BD Contacts' Add to BD (/bd/review.html, #1027, spec #1022) in a real Chromium against the live app.

The live app runs on the fixture seed (Wed 2026-11-04) with the sent-proposal people provider faked at the
one hook BD reads (tests/_bd_e2e_server.py), as tests/test_bd_e2e_review.py does: each test writes what the
proposal side "sent", and BD does the rest for real, Add to BD included (a real BD contact is made). After
each test the contacts Add made, their history, the accounts it made and every decision are cleared, so
the next test starts from the seed.

    Mia Thornton   mia.thornton@switchgrass.example.com   two proposals; "Switchgrass" (a new account)
    Eli Marchetti  eli.marchetti@brightwater.example.com  one GC proposal; "Brightwater" (a new account)
    Sam Owner      sam.owner@gmail.com                    free mail: no company, so Add needs one typed

BD logins: Avery Quill (salesperson, 1), Blair Fenn (salesperson, 2), Casey Moret (assistant), Devon Hale
(manager), Emery Stoll (admin). Gale Ward is a salesperson whose login is off.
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
    first_company = run_sql(url, "select coalesce(max(id), 0) as n from bd.companies")[0]["n"]

    def _open(email=AVERY, viewport=DESKTOP, rows=ROWS, freshness="live"):
        set_sent_proposals(base, rows, freshness)
        p = Page(b, base, viewport, email=email)
        p.posted = []
        p.page.on("request", lambda r: r.method == "POST" and r.url.endswith(ADD)
                  and p.posted.append(json.loads(r.post_data)))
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


def card_of(pg, email):
    return pg.locator('#rv-body .rv-card[data-email="%s"]' % email)


def shot(pg, name):
    if SHOTS:
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(pathlib.Path(SHOTS) / name), full_page=True)


def contact_of(env, email):
    rows = run_sql(env[1], "select id, owner_id, lead_source, source from bd.contacts where email_lower = %s", (email,))
    return rows[0] if rows else None


# ── a salesperson adds a person ──────────────────────────────────────────────────────────────────
def test_add_moves_the_card_to_added_with_who_and_a_link_to_the_new_contact(env, page_as, expect):
    p, pg = page_as(AVERY)
    assert tabs(pg) == ["To review 3", "Added 0", "Not added 0"]
    expect(pg.locator("#rv-body select[data-act=owner]")).to_have_count(0)   # a salesperson owns what they add
    shot(pg, "review-to-review-salesperson-desktop.png")
    mia = card_of(pg, MIA)
    mia.get_by_role("button", name="Add Mia Thornton to BD").click()
    expect(card_of(pg, MIA)).to_have_count(0)
    expect(pg.locator("#rv-views")).to_contain_text("Added 1")
    assert tabs(pg) == ["To review 2", "Added 1", "Not added 0"]
    expect(pg.locator("#bd-toasts")).to_contain_text("Added Mia Thornton to BD.")
    assert p.posted == [{"email": MIA}], "the email in the body, and no owner from a salesperson"
    made = contact_of(env, MIA)
    assert (made["owner_id"], made["lead_source"], made["source"]) == (1, "Proposal", "proposal_tool")

    pg.locator('#rv-views button[data-view="added"]').click()
    added = card_of(pg, MIA)
    expect(added.locator(".rv-added")).to_contain_text("Added by Avery Quill · ")
    expect(added.locator("button")).to_have_count(0)
    link = added.get_by_role("link", name="Open contact Mia Thornton")
    assert link.get_attribute("href") == "/bd/contact.html?id=%d" % made["id"]
    shot(pg, "review-added-desktop.png")
    link.click()
    pg.wait_for_url("**/bd/contact.html?id=%d" % made["id"])
    expect(pg.locator("h1")).to_contain_text("Mia Thornton", timeout=15000)


def test_the_added_card_shows_after_a_reload_for_everyone_and_with_the_proposal_side_down(env, page_as, expect):
    _, pg = page_as(AVERY)
    card_of(pg, ELI).get_by_role("button", name="Add Eli Marchetti to BD").click()
    expect(pg.locator("#rv-views")).to_contain_text("Added 1")
    _, other = page_as(DEVON, rows=[], freshness="offline")
    assert tabs(other) == ["To review 0", "Added 1", "Not added 0"]
    other.locator('#rv-views button[data-view="added"]').click()
    eli = card_of(other, ELI)
    expect(eli.locator(".rv-added")).to_contain_text("Added by Avery Quill")
    expect(eli.locator(".rv-prop")).to_contain_text("Tasting Room Floor")


def test_a_blank_company_opens_the_form_with_add_contacts_words(env, page_as, expect):
    p, pg = page_as(AVERY)
    card_of(pg, SAM).get_by_role("button", name="Add Sam Owner to BD").click()
    form = card_of(pg, SAM).locator("form.rv-edit")
    expect(form).to_be_visible()
    expect(form.locator('[data-field="company"] .field-error')).to_have_text("Pick or type a company.")
    assert p.bd_errors() == [(400, ADD)]
    p.http.clear()
    assert contact_of(env, SAM) is None
    form.get_by_label("Company").fill("Owner Storage LLC")
    form.locator("button[data-act=save]").click()
    expect(form).to_have_count(0)
    card_of(pg, SAM).get_by_role("button", name="Add Sam Owner to BD").click()
    expect(card_of(pg, SAM)).to_have_count(0)
    assert contact_of(env, SAM) is not None


# ── who sees what ────────────────────────────────────────────────────────────────────────────────
def test_a_manager_sees_no_add(page_as, expect):
    _, pg = page_as(DEVON)
    expect(pg.locator("#rv-body .rv-card")).to_have_count(3)
    assert pg.locator("#rv-body button, #rv-body select").count() == 0


def test_an_admins_owner_picker_starts_on_the_admin(env, page_as, expect):
    p, pg = page_as(EMERY)
    pick = card_of(pg, MIA).get_by_label("Owner")
    expect(pick).to_have_value("5")
    assert words(pick.locator("option")) == ["Me (Emery Stoll)", "Avery Quill", "Blair Fenn"], "active salespeople"
    shot(pg, "review-owner-picker-admin-desktop.png")
    card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton to BD").click()
    expect(card_of(pg, MIA)).to_have_count(0)
    assert p.posted == [{"email": MIA, "owner_id": 5}]
    assert contact_of(env, MIA)["owner_id"] == 5


def test_an_assistants_owner_picker_starts_on_the_first_salesperson_and_any_can_be_picked(env, page_as, expect):
    p, pg = page_as(CASEY)
    pick = card_of(pg, ELI).get_by_label("Owner")
    expect(pick).to_have_value("1")
    assert words(pick.locator("option")) == ["Avery Quill", "Blair Fenn"]
    pick.select_option(label="Blair Fenn")
    pg.fill("#rv-q", "eli")                          # a redraw keeps the pick
    expect(card_of(pg, ELI).get_by_label("Owner")).to_have_value("2")
    card_of(pg, ELI).get_by_role("button", name="Add Eli Marchetti to BD").click()
    expect(card_of(pg, ELI)).to_have_count(0)
    assert p.posted == [{"email": ELI, "owner_id": 2}]
    assert contact_of(env, ELI)["owner_id"] == 2


# ── on a phone ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email", [AVERY, EMERY], ids=["salesperson", "admin"])
def test_on_a_phone_the_card_fits_and_every_control_is_big_enough(page_as, expect, email):
    _, pg = page_as(email, viewport=PHONE)
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    assert sideways(pg) <= 1
    controls = pg.locator("#rv-body .rv-card-foot button, #rv-body .rv-card-foot select")
    assert controls.count() == (9 if email == EMERY else 6)
    for i in range(controls.count()):
        bb = controls.nth(i).bounding_box()
        assert bb["height"] >= 44, (i, bb)
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, (i, bb)
    shot(pg, "review-to-review-%s-phone.png" % ("admin" if email == EMERY else "salesperson"))
    if email == AVERY:
        card_of(pg, MIA).get_by_role("button", name="Add Mia Thornton to BD").click()
        expect(card_of(pg, MIA)).to_have_count(0)
        pg.locator('#rv-views button[data-view="added"]').click()
        link = card_of(pg, MIA).get_by_role("link", name="Open contact Mia Thornton")
        assert link.bounding_box()["height"] >= 44
        assert sideways(pg) <= 1
        shot(pg, "review-added-phone.png")
