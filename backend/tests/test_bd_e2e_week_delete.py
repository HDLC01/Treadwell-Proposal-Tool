"""Delete a person, or an account with its people, for good from This Week, in a real Chromium (#904).

Hanz (2026-12-04): "we must also have the star button and delete button on the This Week for the
contacts and companies". The star came with #861; this is the delete:
  * A PERSON: the trash icon at the end of each person's line on an opened row, after Call, lined up
    down the row (Hanz, 2026-12-04: "Far right, by the Call button"), the Contacts page's rule (#853): the
    person's owner or a BD admin. It asks first; Cancel changes nothing; Delete takes them off the row.
    The company stays.
  * AN ACCOUNT: "Delete <account>..." at the bottom of the row's "..." menu, in red, for the account's
    owner or a BD admin. The dialog names the account and every person at it; Cancel sends nothing;
    Delete takes the account, its people and their history, and the row leaves This Week. On a phone,
    where a row has no "..." button, the opened row carries the same button.

On the fixture seed (backend/bd/ops/fixture_seed.py), the business day pinned to Wed 2026-11-04. Avery's
week: Kaw Valley Cold Storage (task 301, Hal and Nora, Next up), Prairie Ridge Builders LLC (302, Dana)
and Cedar Creek Concrete (303, done). Blair's week: Prairie Ridge Builders, Inc. (304, Rory) and Bluestem
Logistics (305, Sam, taken off; Bluestem is Avery's account). People added here are made up: Sue Marlow
(Avery's) and Tess Rowan (Blair's) at Prairie Ridge Builders LLC, 555-01xx phones, example.com emails.

Runs in the browser job of ci.yml (tests/_bd_browser.py).
"""
import re

import pytest

from _bd_browser import (DESKTOP, PHONE, Page, api, browser, live_app_db, menu_acts, require_playwright, reseed,
                         run_sql, sideways, toasts)

AVERY = "avery.quill@example.com"
BLAIR = "blair.fenn@example.com"
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin

HAL, DANA, RORY_T, SAM_T = 301, 302, 304, 305     # tasks
DANA_C, RORY_C, DUPE_C = 21, 22, 33
PRAIRIE, INC, BLUESTEM, KAW = 10, 11, 16, 17


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, viewport=DESKTOP):
        p = Page(b, base, viewport, email=email)
        p.sent = []
        p.page.on("request", lambda r: r.url.startswith(base) and r.method != "GET" and p.sent.append(
            r.method + " " + r.url[len(base):]))
        opened.append(p)
        pg = p.open_signed_in(path)
        pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
        pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)
        return p, pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def add_person(url, name, owner, phone, archived=False, company=PRAIRIE):
    return run_sql(url, "insert into contacts (company_id, name, title, phone, email, category, owner_id, source,"
                        " confirmed, archived_at) values (%s, %s, 'Estimator', %s, %s, 'bd', %s, 'manual', true, %s)"
                        " returning id", (company, name, phone, name.lower().replace(" ", ".") + "@example.com",
                                          owner, "2026-11-01T10:00:00-05:00" if archived else None))[0]["id"]


def row(pg, task):
    return pg.locator('#main [data-task="%d"]' % task)


def trash(pg, task, cid):
    return pg.locator('#main [data-task="%d"] [data-person="%d"] [data-act="delete-person"]' % (task, cid))


def deletes_sent(p):
    return [s for s in p.sent if s.startswith("DELETE ")]


def toggles_on_show(pg):
    """The ids of the row toggles on show in the lists, top to bottom."""
    return pg.evaluate("() => Array.from(document.querySelectorAll('#lists .wk-co-toggle'))"
                       ".filter(n => n.getClientRects().length > 0).map(n => n.id)")


def focus_after(ids, gone):
    """Where focus belongs once row `gone` is deleted: the next row on show, else the one before it, else
    Next up."""
    i = ids.index(gone)
    return (ids[i + 1:] or ids[:i][-1:] or ["wk-next"])[0]


# ── a person ──────────────────────────────────────────────────────────────────────────────────────
def dana_to_blair_and_sue_for_avery(url):
    """Dana (302's person) becomes Blair's; Sue Marlow (made up) joins Prairie Ridge as Avery's. Avery's
    Prairie Ridge row then shows Dana (its task's person, someone else's now) and Sue (Avery's own)."""
    run_sql(url, "update contacts set owner_id = 2 where id = %s", (DANA_C,))
    return add_person(url, "Sue Marlow", 1, "913-555-0141")


@pytest.mark.parametrize("who,path,mine", [
    (AVERY, "/bd/", {"sue"}),                     # her own person, not Dana, now Blair's
    (EMERY, "/bd/?owner=1", {"sue", "dana"}),     # an admin: everyone
    (DEVON, "/bd/?owner=1", set()),               # the manager: nobody (he cannot act on a week)
], ids=["salesperson", "admin", "manager"])
def test_the_trash_sits_beside_each_person_for_their_owner_and_the_admins_only(env, page_as, expect, who, path, mine):
    ids = {"dana": DANA_C, "sue": dana_to_blair_and_sue_for_avery(env[1])}
    _, pg = page_as(path, who)
    pg.locator("#wk-t-%d" % DANA).click()
    expect(row(pg, DANA).locator("[data-person]")).to_have_count(2)
    for key, name in (("dana", "Dana Whitlow"), ("sue", "Sue Marlow")):
        if key in mine:
            expect(trash(pg, DANA, ids[key])).to_have_accessible_name("Delete %s for good" % name)
        else:
            expect(trash(pg, DANA, ids[key])).to_have_count(0)


def test_deleting_a_person_asks_first_cancel_keeps_them_and_delete_takes_them_off_the_row(env, page_as, expect):
    url = env[1]
    sue = add_person(url, "Sue Marlow", 1, "913-555-0141")
    p, pg = page_as("/bd/", AVERY)
    pg.locator("#wk-t-%d" % DANA).click()
    trash(pg, DANA, sue).click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg.locator(".dialog-title")).to_have_text("Delete Sue Marlow for good?")
    expect(dlg.locator(".dialog-text")).to_have_text(
        "Their calls, notes and call transcripts are erased too. This can't be undone.")
    dlg.get_by_role("button", name="Cancel").click()
    expect(pg.locator(".dialog")).to_have_count(0)
    expect(row(pg, DANA).locator('[data-person="%d"]' % sue)).to_have_count(1)
    assert deletes_sent(p) == [], "Cancel sends nothing"
    assert run_sql(url, "select count(*) as n from contacts where id = %s", (sue,)) == [{"n": 1}]

    trash(pg, DANA, sue).click()
    pg.locator(".dialog.is-open").get_by_role("button", name="Delete for good").click()
    expect(toasts(pg)).to_contain_text("Sue Marlow was deleted for good.")
    expect(row(pg, DANA).locator('[data-person="%d"]' % sue)).to_have_count(0)
    expect(row(pg, DANA).locator('[data-person="%d"]' % DANA_C)).to_have_count(1)
    assert deletes_sent(p) == ["DELETE /api/bd/contacts/%d" % sue]
    assert run_sql(url, "select count(*) as n from contacts where id = %s", (sue,)) == [{"n": 0}]
    assert run_sql(url, "select count(*) as n from companies where id = %s", (PRAIRIE,)) == [{"n": 1}], "it stays"
    assert pg.evaluate("() => document.activeElement && document.activeElement !== document.body")


def test_deleting_the_only_person_on_a_row_takes_the_row_off(env, page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    pg.locator("#wk-t-%d" % DANA).click()
    trash(pg, DANA, DANA_C).click()
    pg.locator(".dialog.is-open").get_by_role("button", name="Delete for good").click()
    expect(toasts(pg)).to_contain_text("Dana Whitlow was deleted for good.")
    expect(row(pg, DANA)).to_have_count(0)
    expect(pg.locator("#main")).not_to_contain_text("Dana Whitlow")
    assert run_sql(env[1], "select count(*) as n from companies where id = %s", (PRAIRIE,)) == [{"n": 1}]


# ── an account ────────────────────────────────────────────────────────────────────────────────────
def open_menu(pg, task):
    btn = pg.locator('#main [data-task="%d"] [data-act="more"]:visible' % task).first
    btn.click()
    return menu_acts(pg)


@pytest.mark.parametrize("who,path,task,offered", [
    (AVERY, "/bd/", DANA, True),                 # her account's row
    (AVERY, "/bd/", HAL, True),                  # Next up: her Kaw Valley
    (EMERY, "/bd/?owner=1", DANA, True),         # an admin
    (BLAIR, "/bd/", RORY_T, True),               # Blair's Prairie Ridge Builders, Inc.
    (BLAIR, "/bd/", SAM_T, False),               # Bluestem is Avery's account, though Sam is Blair's
], ids=["own row", "own next up", "admin", "blair's own", "someone else's account"])
def test_the_menu_ends_with_delete_account_in_red_for_its_owner_and_the_admins(env, page_as, who, path, task, offered):
    run_sql(env[1], "update tasks set status = 'open', snoozed_until = null, snooze_reason = null where id = 305")
    _, pg = page_as(path, who)
    acts = open_menu(pg, task)
    if not offered:
        assert "delete-company" not in acts, acts
        return
    assert acts[-1] == "delete-company", acts
    item = pg.locator('.menu [data-act="delete-company"]')
    name = {DANA: "Prairie Ridge Builders LLC", HAL: "Kaw Valley Cold Storage", RORY_T: "Prairie Ridge Builders, Inc."}[task]
    assert item.inner_text().strip() == "Delete %s…" % name
    assert "is-danger" in item.get_attribute("class")
    red = item.evaluate("el => getComputedStyle(el).color")
    assert red == "rgb(186, 26, 26)", red


def test_a_manager_has_no_delete_anywhere(page_as, expect):
    _, pg = page_as("/bd/?owner=1", DEVON)
    pg.locator("#wk-t-%d" % DANA).click()
    expect(pg.locator('#main [data-act="delete-company"], #main [data-act="delete-person"]')).to_have_count(0)


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_deleting_an_account_names_everyone_cancel_sends_nothing_and_delete_takes_its_row_off(env, page_as, expect,
                                                                                            viewport):
    """Prairie Ridge Builders LLC: Dana, Sue and Ola Brandt (archived, so on no list, but at the account)."""
    url = env[1]
    sue = add_person(url, "Sue Marlow", 1, "913-555-0141")
    ola = add_person(url, "Ola Brandt", 1, "913-555-0143", archived=True)
    p, pg = page_as("/bd/", AVERY, viewport)

    def ask():
        toggle = pg.locator("#wk-t-%d" % DANA)
        if toggle.get_attribute("aria-expanded") != "true":
            toggle.click()
        foot = row(pg, DANA).locator('.wk-co-foot [data-act="delete-company"]')
        if viewport is PHONE:
            expect(row(pg, DANA).locator('.wk-co-head [data-act="more"]:visible')).to_have_count(0)
            expect(foot).to_have_text("Delete Prairie Ridge Builders LLC…")
            foot.click()
        else:
            expect(foot).to_be_hidden()
            open_menu(pg, DANA)
            pg.locator('.menu [data-act="delete-company"]').click()
        return pg.locator(".dialog.is-open")

    dlg = ask()
    expect(dlg.locator(".dialog-title")).to_have_text(
        "Delete Prairie Ridge Builders LLC and 3 people: Dana Whitlow, Ola Brandt and Sue Marlow?")
    expect(dlg.locator(".dialog-text")).to_have_text("Their history goes too. This can't be undone.")
    expect(dlg.get_by_role("button", name="Delete for good")).to_be_visible()
    dlg.get_by_role("button", name="Cancel").click()
    expect(pg.locator(".dialog")).to_have_count(0)
    expect(row(pg, DANA)).to_have_count(1)
    assert deletes_sent(p) == [], "Cancel sends nothing"
    assert run_sql(url, "select count(*) as n from contacts where company_id = %s", (PRAIRIE,)) == [{"n": 3}]

    dlg = ask()
    want = focus_after(toggles_on_show(pg), "wk-t-%d" % DANA)
    dlg.get_by_role("button", name="Delete for good").click()
    expect(toasts(pg)).to_contain_text("Prairie Ridge Builders LLC and 3 people were deleted for good.")
    expect(row(pg, DANA)).to_have_count(0)
    expect(pg.locator("#main")).not_to_contain_text("Prairie Ridge Builders LLC")
    sent = deletes_sent(p)
    assert len(sent) == 1 and re.fullmatch(r"DELETE /api/bd/contacts/accounts/%d\?people=3&check=[0-9a-f]{32}" % PRAIRIE,
                                           sent[0]), sent
    assert run_sql(url, "select count(*) as n from companies where id = %s", (PRAIRIE,)) == [{"n": 0}]
    assert run_sql(url, "select count(*) as n from contacts where id in (%s, %s, %s)", (DANA_C, sue, ola)) == [{"n": 0}]
    assert run_sql(url, "select detail from events where kind = 'company_deleted'") == \
        [{"detail": "Avery Quill deleted Prairie Ridge Builders LLC and 3 people on Nov 4, 2026"}]
    # The other rows are as they were, focus is on the row that came after it (the week read again
    # keeps it there), and nothing scrolls sideways.
    expect(row(pg, HAL)).to_have_count(1)
    expect(pg.locator("#" + want)).to_be_focused()
    pg.wait_for_load_state("networkidle")
    expect(pg.locator("#" + want)).to_be_focused()
    assert sideways(pg) <= 1
    pg.reload()
    pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
    expect(pg.locator("#main")).not_to_contain_text("Prairie Ridge Builders LLC")


def test_someone_added_while_the_dialog_is_open_stops_the_delete(env, page_as, expect):
    url = env[1]
    p, pg = page_as("/bd/", AVERY)
    open_menu(pg, DANA)
    pg.locator('.menu [data-act="delete-company"]').click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg.locator(".dialog-title")).to_have_text("Delete Prairie Ridge Builders LLC and 1 person: Dana Whitlow?")
    add_person(url, "Sue Marlow", 1, "913-555-0141")
    dlg.get_by_role("button", name="Delete for good").click()
    expect(toasts(pg)).to_contain_text(
        "Someone was added to or taken off this account since you looked. Look again before you delete it.")
    expect(row(pg, DANA)).to_have_count(1)
    assert run_sql(url, "select count(*) as n from contacts where company_id = %s", (PRAIRIE,)) == [{"n": 2}]
    p.errors.clear()                 # the refused DELETE is the console's one 409, on purpose


def test_deleting_next_ups_account_brings_the_next_row_up(env, page_as, expect):
    """Kaw Valley (Hal and Nora) is Next up; deleting it makes Dana's Prairie Ridge row Next up."""
    _, pg = page_as("/bd/", AVERY)
    pg.locator('#wk-next .wk-next-acts [data-act="more"]').click()
    menu_acts(pg)
    pg.locator('.menu [data-act="delete-company"]').click()
    dlg = pg.locator(".dialog.is-open")
    expect(dlg.locator(".dialog-title")).to_have_text(
        "Delete Kaw Valley Cold Storage and 2 people: Hal Brecken and Nora Lindqvist?")
    dlg.get_by_role("button", name="Delete for good").click()
    expect(toasts(pg)).to_contain_text("Kaw Valley Cold Storage and 2 people were deleted for good.")
    expect(pg.locator("#wk-next .wk-next")).to_have_attribute("data-task", str(DANA))
    assert run_sql(env[1], "select count(*) as n from companies where id = %s", (KAW,)) == [{"n": 0}]
    assert api(pg, "/api/bd/week")["week"]["due_count"] == 0


WEEK_TRASH = """(task) => {
  const box = el => { const r = el.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom}; };
  const row = document.querySelector('#main [data-task="' + task + '"]');
  return [...row.querySelectorAll('.wk-person')].map(p => {
    const q = s => { const e = p.querySelector(s); return e && e.getClientRects().length ? box(e) : null; };
    return {id: Number(p.dataset.person), del: q('.wk-p-del'), gap: q('.wk-p-del-gap'),
            call: q('.btn-call') || q('.wk-nophone'), more: q('.wk-p-more')};
  });
}"""


@pytest.mark.parametrize("width", [1920, 1280, 820, 390, 320])
def test_the_trash_is_the_last_cell_after_call_lined_up_down_the_row(env, page_as, width):
    """Avery's Prairie Ridge row: Dana (Blair's now: no trash, an empty cell of the same width), Sue and
    Wren (Avery's; Wren has no phone, so "No phone" stands where Call does). Both trash icons, and Dana's
    empty cell, start at the same x, after that line's Call and More; on a phone the trash sits under
    More at the line's right edge, still right of Call. Measured in one evaluate."""
    sue = dana_to_blair_and_sue_for_avery(env[1])
    wren = add_person(env[1], "Wren Dalby", 1, None)
    _, pg = page_as("/bd/", AVERY, {"width": width, "height": 844})
    pg.locator("#wk-t-%d" % DANA).click()
    row(pg, DANA).locator('[data-person="%d"]' % wren).wait_for(timeout=15000)
    people = {p["id"]: p for p in pg.evaluate(WEEK_TRASH, DANA)}
    assert set(people) == {DANA_C, sue, wren}, people
    assert people[DANA_C]["del"] is None and people[sue]["del"] and people[wren]["del"], people
    xs = {round(people[c]["del"]["l"]) for c in (sue, wren)}
    if width >= 768:
        assert people[DANA_C]["gap"], people
        xs.add(round(people[DANA_C]["gap"]["l"]))
    assert len(xs) == 1, ("the trash icons line up", people)
    for p in people.values():
        cell = p["del"] or p["gap"]
        if not cell:
            continue
        assert cell["l"] >= p["call"]["r"] - 0.5, ("the trash comes after Call", p)
        if width >= 768:
            assert cell["l"] >= p["more"]["r"] - 0.5 and cell["t"] < p["more"]["b"] and cell["b"] > p["more"]["t"], p
        else:
            assert cell["t"] >= p["more"]["b"] - 1, ("under More on a phone", p)
    assert sideways(pg) <= 1


@pytest.mark.parametrize("width", [1280, 390, 320])
def test_the_trash_takes_no_room_from_the_name(env, page_as, width):
    """Sue (with the trash, Avery's) and Dana (without, Blair's now) on one opened row. On a phone the trash
    sits under More, so Sue's name gets the width Dana's does; on a wide screen it follows More. It fits on
    screen, and nothing scrolls sideways."""
    sue = dana_to_blair_and_sue_for_avery(env[1])
    _, pg = page_as("/bd/", AVERY, {"width": width, "height": 844})
    pg.locator("#wk-t-%d" % DANA).click()
    box = trash(pg, DANA, sue).bounding_box()
    assert box["x"] + box["width"] <= width and box["width"] >= 24 and box["height"] >= 24, box
    name = lambda cid: pg.locator('#main [data-person="%d"] .wk-p-name' % cid).bounding_box()
    if width < 768:      # the trash is under More: the name column is the one a person without it gets
        assert abs(name(sue)["width"] - name(DANA_C)["width"]) <= 1, (name(sue), name(DANA_C))
    else:
        assert name(sue)["width"] >= 100, name(sue)
    more = pg.locator('#main [data-person="%d"] .wk-p-more' % sue).bounding_box()
    if width < 768:
        assert box["y"] >= more["y"] + more["height"] - 1, (box, more)
    else:
        assert box["x"] >= more["x"] + more["width"] - 8 and abs(box["y"] - more["y"]) <= 8, (box, more)
    assert sideways(pg) <= 1
