"""A bell card for a Lead opens the Lead itself (#973, spec #967 seam 2), in a real Chromium.

The bell's "New lead" and "Scored pursue" cards link to /leads.html?open=<id>. This checks the page:
it opens that Lead's drawer once the list holds it, takes the id out of the address (a reload shows
the list), shows the Lead's text as text, and says so for an id the list no longer holds. The
page is served by the live app (tests/_bd_browser.py); /api/leads is answered inside the test's
browser context, so no Basisboard is asked.

PUBLIC REPO: every Lead below is made up.
"""
import json

import pytest

from _bd_browser import Page, browser, live_app

ME = "pat.estimator@example.com"


def _lead(mid, name, company="Acme Builders"):
    return {"id": mid, "subject": "Invitation to bid: " + name, "project_name": name,
            "company": company, "lead_status": "new", "has_ai": False,
            "received_at": "2026-12-15T15:00:00Z", "bid_deadline_at": None}


LEADS = {"ok": True, "configured": True, "stats": {}, "shown": 2, "total": 2,
         "leads": [_lead("m900", "Riverside Clinic"),
                   _lead("m901", '<img src=x onerror="window.__ran=1"> Nearman')]}


@pytest.fixture(scope="module")
def env():
    with live_app({ME: "admin"}) as base, browser() as b:
        yield base, b


@pytest.fixture
def page(env):
    base, b = env
    made = []

    def _open(path):
        p = Page(b, base, email=ME)
        made.append(p)
        p.page.route("**/api/leads", lambda r: r.fulfill(status=200, content_type="application/json",
                                                         body=json.dumps(LEADS)))
        p.page.route("**/api/leads/*/body", lambda r: r.fulfill(
            status=200, content_type="application/json", body=json.dumps({"ok": True, "text": "Hi"})))
        p.open_signed_in(path)
        return p
    yield _open
    for p in made:
        p.close()


def test_the_lead_in_the_address_opens_in_the_drawer(page):
    p = page("/leads.html?open=m900")
    pg = p.page
    pg.wait_for_selector("#drawer.open h2", timeout=15000)
    assert pg.inner_text("#drawer.open h2").strip() == "Riverside Clinic"
    assert "open=" not in pg.url, "a reload shows the list, not the drawer again"
    assert p.errors == []


def test_a_lead_name_holding_markup_is_shown_as_text(page):
    p = page("/leads.html?open=m901")
    pg = p.page
    pg.wait_for_selector("#drawer.open h2", timeout=15000)
    assert pg.inner_text("#drawer.open h2").strip().startswith("<img src=x")
    assert pg.evaluate("() => window.__ran") is None


def test_an_id_the_list_does_not_hold_opens_nothing_and_says_so(page):
    p = page("/leads.html?open=gone")
    pg = p.page
    pg.wait_for_selector("#alert:not([hidden])", timeout=15000)
    assert pg.inner_text("#alert").strip() == ("That lead is no longer in the inbox. It may have "
                                               "been linked to a project already.")
    assert "open" not in (pg.get_attribute("#drawer", "class") or "").split()
    assert "open=" not in pg.url, "a reload shows the list"
    assert p.errors == []
