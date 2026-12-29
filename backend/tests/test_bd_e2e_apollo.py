"""An Apollo result on the contact page (#1148), in a real Chromium against the live app on the fixture seed
(tests/test_bd_e2e_unconfirmed.py's set-up). Apollo is never asked: what the Nightly search writes for an
Apollo lookup is written straight into the database.

The box of found details, the filled mark and History say "From Apollo" with a link to the person's Apollo
record; Use saves a confirmed value; Draft email stays blocked until the filled email is confirmed.
"""
import json
import re

import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, require_playwright, reseed, run_sql

AVERY = "avery.quill@example.com"
MARISA = 23
RECORD = "https://app.apollo.io/#/people/standin-0000abcd"
EMAIL = "marisa.cole@cottonwoodpaving.example.com"
OTHER = "m.cole@cottonwoodpaving.example.com"


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def one(rows):
    [row] = rows
    return row["id"] if isinstance(row, dict) else row[0]


@pytest.fixture
def page(env):
    """Marisa's page after a night: Apollo filled her email and returned a second address the box keeps."""
    base, url, b = env
    reseed(url)
    rid = one(run_sql(url, "insert into find_runs (contact_id, automatic, apollo_queued, wanted, state, started_at,"
                           " finished_at) values (%s, true, true, '{}', 'done', bd_now(), bd_now()) returning id",
                      (MARISA,)))
    ids = [one(run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason,"
                            " status, provider, email_status) values (%s, %s, 'email', %s, %s, true, '', %s,"
                            " 'apollo', 'verified') returning id", (MARISA, rid, value, RECORD, status)))
           for value, status in ((EMAIL, "filled"), (OTHER, "shown"))]
    run_sql(url, "update contacts set email = %s where id = %s", (EMAIL, MARISA))
    run_sql(url, "insert into events (kind, contact_id, detail, data) values ('email_search_filled', %s, %s, %s)",
            (MARISA, EMAIL, json.dumps({"found_detail_id": ids[0], "value": EMAIL, "source_url": RECORD,
                                        "found": True, "provider": "apollo"})))
    p = Page(b, base, DESKTOP, email=AVERY)
    pg = p.open_signed_in("/bd/contact.html?id=%d" % MARISA)
    pg.locator("#cd-title").wait_for(timeout=15000)
    yield pg
    assert p.errors == [], p.errors
    assert p.bd_errors() == [], p.bd_errors()
    p.close()


def test_the_box_the_filled_mark_and_history_say_from_apollo(page, expect):
    links = page.locator("#cd-find a.cd-find-src")
    expect(links).to_have_text(["From Apollo", "From Apollo"])
    expect(links.first).to_have_attribute("href", RECORD)
    expect(page.locator("#cd-find .cd-find-filled")).to_have_text(
        "Filled in by the nightly search, not confirmed. From Apollo")
    line = page.locator("#cd-history li", has_text="Email found by search, not confirmed")
    expect(line.locator("a.cd-tl-src")).to_have_text("From Apollo")
    expect(line.locator("a.cd-tl-src")).to_have_attribute("href", RECORD)
    expect(line).not_to_contain_text("Avery")
    expect(page.locator("#cd-root")).not_to_contain_text("From app.apollo.io")


def test_use_on_an_apollo_result_saves_it_confirmed_and_history_says_from_apollo(page, expect):
    # Gmail answered as connected, so only the unconfirmed address can keep Draft email off.
    page.route(re.compile(r"/api/bd/gmail(\?.*)?$"), lambda r: r.fulfill(status=200, json={"ok": True, "gmail": {
        "available": True, "connected": True, "email": AVERY, "connected_at": "2026-11-04T09:00:00-06:00",
        "message": None}}))
    page.reload()
    page.locator("#cd-title").wait_for(timeout=15000)
    draft = page.locator(".cd-head .cd-draft")
    expect(draft).to_have_attribute("aria-label", "Confirm the email first: Draft email to Marisa Cole")
    page.locator('#cd-find [data-act="find-use"]').click()
    line = page.locator("#cd-history li", has_text="Email found on the web")
    expect(line.locator("a.cd-tl-src")).to_have_text("From Apollo")
    expect(line).to_contain_text("Avery")
    expect(page.locator("#cd-find .cd-find-used")).to_have_count(1)
    expect(page.locator("#cd-find .cd-find-filled")).to_have_count(0)
    expect(draft).not_to_have_class(re.compile("is-confirm-first"))
