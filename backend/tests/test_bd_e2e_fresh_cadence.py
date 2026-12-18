"""Fresh cadence from the restore day (#1018) in a real Chromium, against the live app.

Every test starts from the FIXTURE SEED (backend/bd/ops/fixture_seed.py), put back before each test, on a
server whose business day is pinned to the seed's Wednesday, 2026-11-04. Dana Whitlow (21) at Prairie Ridge
Builders LLC (10, Avery's account) last talked live on Oct 20, so her next live talk is due by Jan 19, 2027
(quarterly: 91 days). Archived and restored the same Wednesday, her cadence starts fresh from Nov 4: next
one due by Feb 3, 2027. Desktop 1280 and phone 375.
"""
import re

import pytest

from _bd_browser import DESKTOP, Page, api, browser, live_app_db, reseed, sideways

AVERY = "avery.quill@example.com"
DANA, PRAIRIE = 21, 10
PHONE_375 = {"width": 375, "height": 812}


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


def _archive(pg, archived):
    return pg.evaluate("async ([id, b]) => { try { return await BDApi.post(BDApi.path('contacts', 'accounts', id,"
                       " 'archive'), b); } catch (e) { return {status: e.status, message: e.message}; } }",
                       [PRAIRIE, {"archived": archived}])


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["desktop", "phone"])
def test_the_contact_page_reads_the_fresh_cadence_after_a_restore(env, viewport):
    base, url, b = env
    reseed(url)
    p = Page(b, base, viewport, email=AVERY)
    try:
        pg = p.open_signed_in("/bd/contact.html?id=%d" % DANA)
        due = pg.locator("#cd-year .cd-year-due")
        due.wait_for(timeout=15000)
        assert re.sub(r"\s+", " ", due.inner_text()).strip() == "Next one due by Tue, Jan 19, 2027"
        _archive(pg, True)
        _archive(pg, False)
        assert api(pg, "/api/bd/contacts/%d" % DANA)["contact"]["cadence_from"] == "2026-11-04"
        pg.reload()
        due = pg.locator("#cd-year .cd-year-due")
        due.wait_for(timeout=15000)
        assert re.sub(r"\s+", " ", due.inner_text()).strip() == "Next one due by Wed, Feb 3, 2027"
        assert pg.locator("#cd-year .pill").inner_text().strip() != "Behind"
        assert sideways(pg) <= 1
        assert p.errors == [], p.errors
    finally:
        p.close()
