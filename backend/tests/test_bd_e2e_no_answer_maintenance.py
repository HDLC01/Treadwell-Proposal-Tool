"""Maintenance accounts between tries, and the two tries settings on BD Admin (#994, BD auto email 6/7), in a
real Chromium against the live app on the fixture seed (Avery Quill's week, business day Wed 2026-11-04;
release day pinned to Tue 2026-11-03).

Kaw Valley Cold Storage (company 17) is Avery's Maintenance account; batch 201's task 301 is moved from Hal
Brecken (not due until Dec 18) to Nora Lindqvist (31, never followed up, so due). The miss is logged through
the page's own BDApi (POST .../interactions), as the call box would, and the page reloaded. Google and Claude
are never reached: no email is due after one try, so nothing asks for one.

What is proven:
  * after one unanswered try, Kaw Valley's row stays open and reads "1 of 2 tries", with the plain reason
    "No email until 2 tries with no answer.", on a desktop and a phone, the whole chip on screen;
  * with no try yet, or with the BD Admin's maintenance number set to 1, there is no chip (at 1 the email
    is due instead, and the row says so);
  * BD Admin's Goals section shows both fields, "Unanswered tries before the email (BD accounts)" at 1 and
    "(maintenance accounts)" at 2, each with its approved hover words on keyboard focus;
  * 0 and 6 are refused in the page with "Use a whole number from 1 to 5." and nothing is sent; the server
    gives the same words when the page is bypassed; 3 saves, and This Week's chip then reads "1 of 3 tries";
  * on a phone both fields are at least 44px tall.

Screenshots (desktop 1280, phone 375) go to BD_SHOTS_DIR when it is set.
"""
import os
import pathlib

import pytest

from _bd_browser import DESKTOP, Page, api, browser, live_app_db, require_playwright, reseed, run_sql, toasts

AVERY = "avery.quill@example.com"         # salesperson, Kaw Valley's owner
EMERY = "emery.stoll@example.com"         # admin
NORA, KAW_ROW = 31, 301
DANA_C, DANA_ROW = 21, 302
PHONE = {"width": 375, "height": 812}
WHOLE = "Use a whole number from 1 to 5."
TRIES_BD = ("How many calls, voicemails, emails or texts with no answer before the CRM writes an email for you to "
            "check and save. The count starts again when they answer or when you save the email. 1 to 5.")
TRIES_MAINT = ("The same, for maintenance accounts. The tries can be in different weeks, and only tries made while "
               "the person is due count. The email stays due until you save it or they answer. 1 to 5.")
MAINT_DUE = "120 days after their last real conversation with us, or after the no-answer email to them was saved."
SHOTS = os.environ.get("BD_SHOTS_DIR")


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
def open_as(env):
    """open_as(email, path, viewport, wait) -> (Page, page), with release day pinned and row 301 for Nora."""
    base, url, b = env
    reseed(url)
    run_sql(url, "insert into settings (key, value) values ('no_answer_tries_from', to_jsonb('2026-11-03'::text))")
    run_sql(url, "update tasks set contact_id = %s where id = %s", (NORA, KAW_ROW))
    opened = []

    def _open(email, path="/bd/", viewport=DESKTOP, wait="#summary .wk-progress-in"):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        pg = p.open_signed_in(path)
        pg.wait_for_selector(wait, timeout=15000)
        pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)
        return p, pg
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


def miss(pg, cid=NORA):
    pg.evaluate("c => BDApi.post(BDApi.path('contacts', c, 'interactions'), {kind: 'call', outcome: 'no_answer'})",
                cid)


def miss_nora(pg):
    miss(pg, NORA)


def reload_week(pg):
    pg.reload()
    pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
    pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)


def kaw(pg):
    """Kaw Valley's row: Next up, as the week's first open maintenance row (the lists then leave it out)."""
    return pg.locator('#main article.wk-next[data-task="%d"]' % KAW_ROW)


def dana_row(pg):
    """Prairie Ridge's row in the week's list (a BD account, Dana Whitlow)."""
    return pg.locator('#main li.wk-row[data-task="%d"]' % DANA_ROW)


def shot(pg, name):
    if SHOTS:
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.screenshot(path=str(pathlib.Path(SHOTS) / name), full_page=False)


# ── This Week: the chip between tries ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_one_unanswered_try_leaves_the_row_open_with_1_of_2_tries(open_as, expect, viewport):
    _open, _ = open_as
    p, pg = _open(AVERY, viewport=viewport)
    expect(pg.locator("#main .wk-tries")).to_have_count(0)
    miss_nora(pg)
    reload_week(pg)
    row = kaw(pg)
    expect(row).to_have_attribute("data-status", "open")
    chip = row.locator(".wk-tries")
    expect(chip).to_have_count(1)
    expect(chip).to_have_attribute("data-tries", "1")
    expect(chip.locator(".pill")).to_have_text("1 of 2 tries")
    expect(chip).to_contain_text("No email until 2 tries with no answer.")
    expect(row.locator(".wk-na-btn")).to_have_count(0)
    box = chip.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"] + 0.5, box
    wk = [r for r in api(pg, "/api/bd/week")["week"]["rows"] if r["id"] == KAW_ROW][0]
    assert (wk["status"], wk["tries"], wk["no_answer_email"]) == ("open", {"count": 1, "needed": 2}, None)
    chip.scroll_into_view_if_needed()
    shot(pg, "week-1-of-2-tries-%s.png" % ("desktop" if viewport is DESKTOP else "phone"))


def test_with_the_maintenance_number_at_1_the_email_is_due_and_there_is_no_chip(open_as, expect):
    _open, url = open_as
    run_sql(url, "insert into settings (key, value) values ('tries_before_email', '{\"bd\": 1, \"maintenance\": 1}')")
    p, pg = _open(AVERY)
    miss_nora(pg)
    reload_week(pg)
    expect(pg.locator("#main .wk-tries")).to_have_count(0)
    expect(kaw(pg)).to_contain_text("Email to write")
    wk = [r for r in api(pg, "/api/bd/week")["week"]["rows"] if r["id"] == KAW_ROW][0]
    assert wk["tries"] == {"count": 1, "needed": 1} and wk["no_answer_email"]["state"] == "due", wk


def test_a_bd_number_above_1_shows_the_same_chip_on_a_bd_row_in_the_list(open_as, expect):
    """The BD admin's change applies at once to BD accounts too: at 2, Dana's first miss opens no email."""
    _open, url = open_as
    run_sql(url, "insert into settings (key, value) values ('tries_before_email', '{\"bd\": 2, \"maintenance\": 2}')")
    p, pg = _open(AVERY)
    miss(pg, DANA_C)
    reload_week(pg)
    row = dana_row(pg)
    expect(row).to_have_attribute("data-status", "open")
    chip = row.locator(".wk-tries")
    expect(chip.locator(".pill")).to_have_text("1 of 2 tries")
    expect(chip).to_contain_text("No email until 2 tries with no answer.")
    expect(row.locator(".wk-na-btn")).to_have_count(0)
    chip.scroll_into_view_if_needed()
    shot(pg, "week-bd-row-1-of-2-tries-desktop.png")


# ── BD Admin: the two fields ──────────────────────────────────────────────────────────────────────
def admin(_open, viewport=DESKTOP):
    return _open(EMERY, "/bd/admin.html", viewport, wait="#ad-tries-mt")


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_bd_admin_shows_both_tries_fields_with_their_hover_words(open_as, expect, viewport):
    _open, _ = open_as
    p, pg = admin(_open, viewport)
    bd, mt = pg.locator("#ad-tries-bd"), pg.locator("#ad-tries-mt")
    expect(pg.get_by_label("Unanswered tries before the email (BD accounts)")).to_have_value("1")
    expect(pg.get_by_label("Unanswered tries before the email (maintenance accounts)")).to_have_value("2")
    for f in (bd, mt):
        expect(f).to_have_attribute("min", "1")
        expect(f).to_have_attribute("max", "5")
    tip = pg.locator("#bd-tip")
    bd.focus()
    expect(tip).to_be_visible()
    expect(tip).to_have_text(TRIES_BD)
    mt.focus()
    expect(tip).to_have_text(TRIES_MAINT)
    pg.keyboard.press("Escape")
    expect(tip).to_be_hidden()
    if viewport is PHONE:
        for f in (bd, mt):
            h = f.bounding_box()["height"]
            assert h >= 44, "a tries field is %spx tall on a phone" % h
    # "When maintenance contacts come due" says the new clock.
    pg.locator('#ad-s-rules .ad-kv button.tip[data-help="maint-due"]').hover()
    expect(tip).to_have_text(MAINT_DUE)
    expect(pg.locator("#ad-s-rules .ad-kv")).to_contain_text("Our own calls, voicemails, emails and texts with no "
                                                              "answer do not restart it.")
    pg.mouse.move(1, 1)
    pg.evaluate("() => document.getElementById('ad-tries-bd').scrollIntoView({block: 'center'})")
    shot(pg, "admin-tries-%s.png" % ("desktop" if viewport is DESKTOP else "phone"))


def test_bd_admin_refuses_0_and_6_and_saves_3_which_this_week_then_uses(open_as, expect):
    _open, _ = open_as
    p, pg = admin(_open)
    puts = []
    pg.on("request", lambda r: r.method == "PUT" and "/api/bd/admin/settings" in r.url and puts.append(r.post_data))
    form = pg.locator("#ad-goals-form")
    mt = pg.locator("#ad-tries-mt")
    for bad in ("0", "6"):
        mt.fill(bad)
        form.get_by_role("button", name="Save goals").click()
        expect(form).to_contain_text(WHOLE)
        expect(mt).to_be_focused()
    pg.locator("#ad-tries-bd").fill("9")
    form.get_by_role("button", name="Save goals").click()
    expect(pg.locator("#ad-tries-bd").locator("xpath=ancestor::div[contains(@class,'field')]")).to_contain_text(WHOLE)
    assert puts == []
    # The server says the same when the page is bypassed.
    err = pg.evaluate("() => BDApi.put('/api/bd/admin/settings', {tries_before_email: {bd: 1, maintenance: 6}})"
                      ".then(() => null, e => ({message: e.message, fields: e.fields}))")
    assert err == {"message": err["message"], "fields": {"tries_before_email": WHOLE}}, err
    pg.locator("#ad-tries-bd").fill("1")
    mt.fill("3")
    form.get_by_role("button", name="Save goals").click()
    expect(toasts(pg)).to_contain_text("Goals saved.")
    assert api(pg, "/api/bd/settings")["settings"]["tries_before_email"] == {"bd": 1, "maintenance": 3}
    expect(pg.locator("#ad-tries-mt")).to_have_value("3")
    # This Week counts to the new number at once.
    w, wpg = _open(AVERY)
    miss_nora(wpg)
    reload_week(wpg)
    expect(kaw(wpg).locator(".wk-tries .pill")).to_have_text("1 of 3 tries")
    expect(kaw(wpg).locator(".wk-tries")).to_contain_text("No email until 3 tries with no answer.")
