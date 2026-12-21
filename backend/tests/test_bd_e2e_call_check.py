"""Check the call (#1096, spec #1095) on the contact page, in a real Chromium against the live app on the fixture seed:

  * a Recorded call that waits for its check shows, to the person who logged it, a check box in History:
    "Waiting for you to check", Claude's Call summary, the next step Claude suggests (held), and Accept, with
    the transcript under its toggle below; the contact's own next step is untouched while it waits;
  * Accept takes the box away in one click, with no confirm, and the held step goes on by today's rule (the
    Next step card shows it);
  * someone who may not check it (another salesperson, the manager) sees the call as before: no box, no
    Accept; a BD admin sees the box, which names whose check it is;
  * a page opened before Claude held the step accepts nothing: the server refuses, and the page shows the step;
  * screenshots, desktop 1280 and phone 375, when TW_SHOTS names a folder (looked at by hand).

The call is filed by the Call recorder's upload (a curl-shaped client with a recorder key) and summarised by the
summary worker's one step in this process with Claude faked at the runner boundary (test_bd_e2e_recorder's
helpers). The seed (backend/bd/ops/fixture_seed.py), its day pinned to Wed 2026-11-04: Avery Quill (salesperson,
1), Blair Fenn (salesperson), Devon Hale (manager), Emery Stoll (admin). 23 Marisa Cole (816.555.0103, no next
step). Everything is made up.
"""
from __future__ import annotations

import os
import pathlib

import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, reseed, toasts
from test_bd_e2e_recorder import add_key, expect, record_call, summarize  # noqa: F401

AVERY = "avery.quill@example.com"
BLAIR = "blair.fenn@example.com"
DEVON = "devon.hale@example.com"
EMERY = "emery.stoll@example.com"
MARISA = 23
PHONE_375 = {"width": 375, "height": 812}
SUMMARY = "Marisa wants the sealer spec sheet.\nCall her after the 15th."
REPLY = {"summary": SUMMARY, "outcome": "answered",
         "next_step": {"action": "Call Marisa about the sealer", "date": "2026-11-16"}}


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
        opened.append(p)
        pg = p.open_signed_in(path)
        pg.locator("#cd-title").first.wait_for(timeout=15000)
        return pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


def waiting_call(env, monkeypatch, call_id="E2E-CHK-1"):
    """A Recorded call on Marisa, summarised, waiting for Avery's check. Returns its id."""
    base, url, _b = env
    add_key(url)
    iid = record_call(base, MARISA, "816.555.0103", call_id, "Send me the sealer spec sheet. Call me after the 15th.")
    done = summarize(url, REPLY, monkeypatch)
    assert done["result"] == "summarized" and done["step"] == "held", done
    return iid


def shoot(pg, name, at=None):
    """The visible screen with `at` (a locator) scrolled to its middle, so a sticky bar covers nothing."""
    folder = os.environ.get("TW_SHOTS")
    if folder:
        pathlib.Path(folder).mkdir(parents=True, exist_ok=True)
        if at is not None:
            at.evaluate("e => e.scrollIntoView({block: 'center'})")
        pg.screenshot(path=str(pathlib.Path(folder) / name))


def test_a_waiting_call_shows_the_check_box_and_accept_takes_it_away_in_one_click(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch)
    pg = page_as("/bd/contact.html?id=%d" % MARISA, AVERY)
    dialogs = []
    pg.on("dialog", lambda d: (dialogs.append(d.message), d.dismiss()))
    item = pg.locator('[data-interaction="%d"]' % iid)
    box = item.locator("[data-check]")
    expect(box).to_be_visible()
    expect(box).to_contain_text("Waiting for you to check")
    expect(box.locator("[data-check-summary]")).to_have_text(SUMMARY)
    expect(box.locator("[data-check-step]")).to_have_text("Call Marisa about the sealer, Mon, Nov 16")
    text = item.inner_text().lower()                   # the labels are drawn in capitals
    assert text.index("call summary") < text.index("suggested next step") < text.index("transcript"), \
        "the summary first, then the step, the transcript under them"
    expect(item.locator(".cd-tl-transcript")).to_be_hidden()
    item.locator('[data-act="transcript"]').click()
    expect(item.locator(".cd-tl-transcript")).to_contain_text("sealer spec sheet")
    nxt = pg.locator("#cd-next")
    expect(nxt).not_to_contain_text("Call Marisa about the sealer")       # held: not on the contact yet
    accept = box.get_by_role("button", name="Accept")
    expect(accept).to_have_attribute("aria-label", "Accept today's call")   # names the call for a screen reader
    height = accept.bounding_box()["height"]
    assert height >= 44, height
    shoot(pg, "check-desktop-waiting.png", box)
    accept.click()
    expect(pg.locator("[data-check]")).to_have_count(0)
    assert dialogs == [], "Accept asks nothing"
    expect(nxt.locator(".cd-step-title")).to_have_text("Call Marisa about the sealer")
    expect(item.locator(".cd-tl-text")).to_have_text(SUMMARY)            # the call as any checked call reads
    expect(toasts(pg)).to_contain_text("Call checked. Its next step is on the contact.")
    shoot(pg, "check-desktop-accepted.png", item)


def test_on_a_phone_the_check_box_fits_and_accept_is_a_full_size_control(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-CHK-2")
    pg = page_as("/bd/contact.html?id=%d" % MARISA, AVERY, viewport=PHONE_375)
    box = pg.locator('[data-interaction="%d"] [data-check]' % iid)
    box.scroll_into_view_if_needed()
    expect(box).to_be_visible()
    accept = box.get_by_role("button", name="Accept")
    assert accept.bounding_box()["height"] >= 44
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth"), "nothing runs sideways"
    shoot(pg, "check-phone-waiting.png", accept)
    accept.click()
    expect(pg.locator("[data-check]")).to_have_count(0)
    shoot(pg, "check-phone-accepted.png", pg.locator('[data-interaction="%d"]' % iid))


@pytest.mark.parametrize("email", [BLAIR, DEVON])
def test_someone_who_may_not_check_it_sees_the_call_as_before(env, page_as, expect, monkeypatch, email):
    iid = waiting_call(env, monkeypatch, "E2E-CHK-3")
    pg = page_as("/bd/contact.html?id=%d" % MARISA, email)
    item = pg.locator('[data-interaction="%d"]' % iid)
    expect(item.locator(".cd-tl-text")).to_have_text(SUMMARY)
    expect(item.locator("[data-check]")).to_have_count(0)
    expect(item.get_by_role("button", name="Accept")).to_have_count(0)
    expect(item).not_to_contain_text("Waiting for you to check")


def test_a_bd_admin_sees_the_check_box_on_someone_elses_call(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-CHK-4")
    pg = page_as("/bd/contact.html?id=%d" % MARISA, EMERY)
    box = pg.locator('[data-interaction="%d"] [data-check]' % iid)
    expect(box).to_be_visible()
    expect(box.locator(".cd-check-wait")).to_have_text("Waiting for Avery Quill to check")


def test_a_page_opened_before_claudes_step_accepts_nothing_and_shows_the_step(env, page_as, expect, monkeypatch):
    """Avery opens Marisa while Claude is still writing, Claude then holds a step, and she presses Accept on the
    old page: the server takes nothing, and the page is read again so the step shows for her to check."""
    base, url, _b = env
    add_key(url)
    iid = record_call(base, MARISA, "816.555.0103", "E2E-CHK-5", "Send me the sealer spec sheet. Call me after the 15th.")
    pg = page_as("/bd/contact.html?id=%d" % MARISA, AVERY)
    box = pg.locator('[data-interaction="%d"] [data-check]' % iid)
    expect(box.locator("[data-check-step]")).to_have_text("It comes with the summary.")
    assert summarize(url, REPLY, monkeypatch)["step"] == "held"
    box.get_by_role("button", name="Accept").click()
    expect(toasts(pg)).to_contain_text("Claude's suggested next step changed after you opened this call.")
    expect(box.locator("[data-check-step]")).to_have_text("Call Marisa about the sealer, Mon, Nov 16")
    expect(pg.locator("#cd-next")).not_to_contain_text("Call Marisa about the sealer")
    box.get_by_role("button", name="Accept").click()
    expect(pg.locator("[data-check]")).to_have_count(0)
    expect(pg.locator("#cd-next .cd-step-title")).to_have_text("Call Marisa about the sealer")
