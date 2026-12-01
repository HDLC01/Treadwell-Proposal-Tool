"""The recorder status (#852) in a real Chromium, against the live app on the fixture seed:

  * the recorder chip in the BD header (the tool's top bar), on This Week, Contacts, a contact page and
    Admin, for the signed-in person who calls: "Recorder not set up" (no key that is on), "Recorder not
    connected" with "never connected" or "last seen <date, time>", and "Recorder connected";
  * clicking it says what to do, naming the computer when one is known;
  * a recorder check-in turns it to connected while the page stays open, with no reload;
  * a person who does not call (a manager) has no chip;
  * BD Admin's Call recorders list: Connected, Installed, not running (last seen ...), Never connected:
    not installed yet, Turned off, each with the computer name its recorder reported.

The seed (backend/bd/ops/fixture_seed.py), its day pinned to Wed 2026-11-04: Avery Quill (salesperson,
1), Devon Hale (manager, 4), Emery Stoll (admin, 5). 21 Dana Whitlow. Everything is made up.
"""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app_db, require_playwright, reseed, run_sql
from bd import recorder

AVERY, EMERY = "avery.quill@example.com", "emery.stoll@example.com"
DEVON = "devon.hale@example.com"
AVERY_ID, EMERY_ID = 1, 5
DANA = 21
KEY = "twrec_" + "E2eStatusKeyForTheChip0123456789abcdefABCDE"
LONG_AGO = "2026-11-03T14:05:00-06:00"
LONG_AGO_SHOWN = "Nov 3, 2026, 2:05 PM CST"

# (path, who opens it, the id of that person, a selector that is there once the page has loaded)
PAGES = [
    ("/bd/", AVERY, AVERY_ID, "#summary .wk-progress-in"),
    ("/bd/contacts.html", AVERY, AVERY_ID, "#ct-list"),
    ("/bd/contact.html?id=%d" % DANA, AVERY, AVERY_ID, "#cd-title"),
    ("/bd/admin.html", EMERY, EMERY_ID, "#ad-s-users tr.ad-user"),
]


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, wait=None, clock=False, viewport=DESKTOP):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        if clock:                       # time still flows; the test may jump it ahead (run_for)
            p.page.clock.install()
        pg = p.open_signed_in(path)
        if wait:
            pg.locator(wait).first.wait_for(timeout=15000)
        return pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def poll(base, computer=None):
    headers = {"Authorization": "Bearer " + KEY}
    if computer:
        headers["X-Recorder-Computer"] = computer
    req = urllib.request.Request(base + "/api/bd/recorder/intent", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def add_key(url, user_id, label="Test PC", key=KEY, seen=None, computer=None, off=False):
    run_sql(url, "insert into bd.recorder_keys (user_id, label, key_hash, hint, last_seen_at, computer_name,"
                 " turned_off_at) values (%s, %s, %s, %s, %s, %s, case when %s then bd_now() end)",
            (user_id, label, recorder.hash_key(key), recorder.key_hint(key), seen, computer, off))


def chip(pg):
    return pg.locator("#tw-topbar #bd-rec-chip")


# ── the chip, in every state, on every page ──────────────────────────────────────────────────────
@pytest.mark.parametrize("path,email,uid,wait", PAGES, ids=["week", "contacts", "contact", "admin"])
def test_the_header_chip_shows_the_persons_recorder_on_every_bd_page(env, page_as, expect, path, email, uid, wait):
    base, url, _b = env
    pg = page_as(path, email, wait=wait)
    c = chip(pg)
    expect(c).to_be_visible()
    expect(c).to_have_text("Recorder not set up")
    expect(c).to_have_class(re.compile(r"\bis-none\b"))

    add_key(url, uid)                                               # a key that was never heard
    pg.reload()
    pg.locator(wait).first.wait_for(timeout=15000)
    expect(c).to_contain_text("Recorder not connected")
    expect(c).to_contain_text("never connected")
    expect(c).to_have_class(re.compile(r"\bis-off\b"))

    run_sql(url, "update bd.recorder_keys set last_seen_at = %s", (LONG_AGO,))
    pg.reload()
    pg.locator(wait).first.wait_for(timeout=15000)
    expect(c).to_contain_text("Recorder not connected")
    expect(c).to_contain_text("last seen " + LONG_AGO_SHOWN)

    status, _ = poll(base, "QUILL-PC")
    assert status == 200
    pg.reload()
    pg.locator(wait).first.wait_for(timeout=15000)
    expect(c).to_have_text("Recorder connected")
    expect(c).to_have_class(re.compile(r"\bis-on\b"))


def test_the_chip_sits_in_the_top_bar_beside_the_bell_and_fits_a_phone(env, page_as, expect):
    _base, url, _b = env
    add_key(url, AVERY_ID, seen=LONG_AGO, computer="QUILL-PC")
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title", viewport=PHONE)
    c = chip(pg)
    expect(c).to_be_visible()
    expect(c.locator(".bd-rec-chip-label")).to_be_visible()
    expect(c.locator(".bd-rec-chip-label")).to_have_text("Recorder not connected")
    short = c.locator(".bd-rec-chip-short")
    expect(short).to_be_visible()                                   # a phone still says when it was last seen
    expect(short).to_have_text("last seen Nov 3, 2:05 PM")
    expect(c.locator(".bd-rec-chip-sub:not(.bd-rec-chip-short)")).to_be_hidden()
    box, bell = c.bounding_box(), pg.locator("#tw-bell").bounding_box()
    assert box["x"] + box["width"] <= bell["x"], "left of the bell"
    assert box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"]
    assert box["height"] <= 48, "the two lines fit the 52 px top bar"
    s = short.bounding_box()
    assert s["x"] >= box["x"] and s["x"] + s["width"] <= box["x"] + box["width"] + 0.5, "not cut off"
    assert pg.evaluate("(el) => el.scrollWidth <= el.clientWidth", short.element_handle()), "not cut short"
    assert pg.evaluate("() => document.documentElement.scrollWidth") <= PHONE["width"], "no sideways scroll"
    c.click()
    pop = pg.locator("#bd-rec-pop")
    expect(pop).to_be_visible()
    p = pop.bounding_box()
    assert p["x"] >= 0 and p["x"] + p["width"] <= PHONE["width"], "the help fits the screen"


def test_a_person_who_does_not_call_has_no_chip(env, page_as, expect):
    pg = page_as("/bd/", DEVON, wait="#summary .wk-progress-in, [data-pick]")
    pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)
    expect(pg.locator("#tw-bell")).to_be_visible()
    assert pg.locator("#bd-rec-chip").count() == 0


# ── what the chip says when clicked ──────────────────────────────────────────────────────────────
def open_help(pg, expect):
    c = chip(pg)
    expect(c).to_be_visible()
    c.click()
    expect(c).to_have_attribute("aria-expanded", "true")
    pop = pg.locator("#bd-rec-pop")
    expect(pop).to_be_visible()
    return pop


def test_clicking_the_chip_when_not_set_up_says_to_ask_for_a_key(env, page_as, expect):
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    pop = open_help(pg, expect)
    expect(pop).to_contain_text("You don't have a recorder key yet. Ask the super admin for one, then install "
                                "the Call recorder on this PC.")
    expect(pop).to_contain_text("Calls still dial and the after-a-call box still opens.")
    pg.keyboard.press("Escape")
    expect(pop).to_be_hidden()
    expect(chip(pg)).to_have_attribute("aria-expanded", "false")


def test_clicking_the_chip_when_never_connected_says_to_install_it(env, page_as, expect):
    _base, url, _b = env
    add_key(url, AVERY_ID)
    pg = page_as("/bd/", AVERY, wait="#summary .wk-progress-in")
    pop = open_help(pg, expect)
    expect(pop).to_contain_text("Your recorder has never connected. Install the Call recorder on this PC and "
                                "paste your recorder key into its settings.")
    pg.locator("#wk-greeting").click()                              # a click elsewhere closes it
    expect(pop).to_be_hidden()


def test_clicking_the_chip_when_it_stopped_says_when_and_where_and_how_to_start_it(env, page_as, expect):
    _base, url, _b = env
    add_key(url, AVERY_ID, seen=LONG_AGO, computer="QUILL-PC")
    pg = page_as("/bd/contacts.html", AVERY, wait="#ct-list")
    pop = open_help(pg, expect)
    expect(pop).to_contain_text("Last checked in " + LONG_AGO_SHOWN + " on QUILL-PC.")
    expect(pop).to_contain_text("Start it on that PC: double-click Start Call Recorder, or sign out of Windows "
                                "and back in.")
    chip(pg).click()                                                # the chip again closes it
    expect(pop).to_be_hidden()


def test_clicking_the_chip_when_connected_names_the_computer(env, page_as, expect):
    base, url, _b = env
    add_key(url, AVERY_ID)
    poll(base, "QUILL-PC")
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    pop = open_help(pg, expect)
    expect(pop).to_contain_text("The Call recorder is running on QUILL-PC. Calls you start here with a Call "
                                "button are recorded.")


def test_a_recorder_that_never_sent_a_name_is_still_explained(env, page_as, expect):
    base, url, _b = env
    add_key(url, AVERY_ID)
    poll(base)                                                      # a recorder from before #852
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title")
    pop = open_help(pg, expect)
    expect(pop).to_contain_text("The Call recorder is running on your PC.")


# ── a check-in, seen without a reload ────────────────────────────────────────────────────────────
def test_a_check_in_turns_the_chip_connected_without_a_reload(env, page_as, expect):
    base, url, _b = env
    add_key(url, AVERY_ID)
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title", clock=True)
    c = chip(pg)
    expect(c).to_contain_text("Recorder not connected")
    expect(pg.locator("#cd-next [data-rec-off]")).to_be_visible()   # the Call button's warning stays
    pg.wait_for_function("() => window.BD.recorder.state() === 'off'", timeout=15000)
    status, _ = poll(base, "QUILL-PC")
    assert status == 200
    pg.clock.run_for(21000)
    expect(c).to_have_text("Recorder connected")
    expect(pg.locator("#cd-next [data-rec-off]")).to_be_hidden()
    pop = open_help(pg, expect)
    expect(pop).to_contain_text("running on QUILL-PC")


def test_a_person_setting_up_sees_the_chip_turn_connected_without_a_reload(env, page_as, expect):
    """The setup path the grey chip's help sends people down: no key while the page is open, then a key
    is made and the recorder checks in. The chip keeps re-reading in "not set up" (#852 item 5)."""
    base, url, _b = env
    pg = page_as("/bd/contact.html?id=%d" % DANA, AVERY, wait="#cd-title", clock=True)
    c = chip(pg)
    expect(c).to_contain_text("Recorder not set up")
    pg.wait_for_function("() => window.BD.recorder.state() === 'none'", timeout=15000)
    add_key(url, AVERY_ID)
    status, _ = poll(base, "QUILL-PC")
    assert status == 200
    pg.clock.run_for(21000)
    expect(c).to_have_text("Recorder connected")
    expect(pg.locator("#cd-next [data-rec-off]")).to_be_hidden()


# ── BD Admin's Call recorders list ───────────────────────────────────────────────────────────────
def test_the_admin_list_shows_each_recorders_status_and_computer(env, page_as, expect):
    base, url, _b = env
    add_key(url, AVERY_ID, label="Avery's office PC")                                   # 1: polled below
    add_key(url, AVERY_ID, label="Avery's laptop", key=KEY + "2", seen=LONG_AGO, computer="QUILL-LAPTOP")
    add_key(url, AVERY_ID, label="Avery's new PC", key=KEY + "3")
    add_key(url, AVERY_ID, label="Avery's old PC", key=KEY + "4", seen=LONG_AGO, computer="QUILL-OLD", off=True)
    poll(base, "QUILL-PC")
    pg = page_as("/bd/admin.html", EMERY, wait="#ad-s-recorders .ad-rec")
    rows = pg.locator("#ad-s-recorders .ad-rec")
    expect(rows).to_have_count(4)

    def row(label):
        return rows.filter(has_text=label)

    def status(label):
        return row(label).locator(".who-name .pill")
    expect(status("Avery's office PC")).to_have_text("Connected")
    expect(status("Avery's office PC")).to_have_class(re.compile(r"\bpill-ok\b"))
    expect(row("Avery's office PC")).to_contain_text("Computer: QUILL-PC")
    expect(status("Avery's laptop")).to_have_text("Installed, not running (last seen " + LONG_AGO_SHOWN + ")")
    expect(status("Avery's laptop")).to_have_class(re.compile(r"\bpill-warn\b"))
    expect(row("Avery's laptop")).to_contain_text("Computer: QUILL-LAPTOP")
    expect(status("Avery's new PC")).to_have_text("Never connected: not installed yet")
    assert "Computer:" not in row("Avery's new PC").inner_text()
    expect(status("Avery's old PC")).to_have_text("Turned off")
    expect(row("Avery's old PC")).to_contain_text("Computer: QUILL-OLD")
