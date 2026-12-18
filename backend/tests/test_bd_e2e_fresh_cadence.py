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
HAL, KAW = 30, 17          # maintenance; Hal last followed up Aug 20, so next due Dec 18
MAINT_RULE = "A follow-up comes due 120 days after the last call, meeting, email or text."
PHONE_375 = {"width": 375, "height": 812}


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


def _archive(pg, archived, company=PRAIRIE):
    return pg.evaluate("async ([id, b]) => { try { return await BDApi.post(BDApi.path('contacts', 'accounts', id,"
                       " 'archive'), b); } catch (e) { return {status: e.status, message: e.message}; } }",
                       [company, {"archived": archived}])


def _text(loc):
    return re.sub(r"\s+", " ", loc.inner_text()).strip()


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


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["desktop", "phone"])
def test_a_restored_maintenance_card_says_the_date_counts_from_the_restore(env, viewport):
    """Hal (Kaw Valley, maintenance) was last followed up Aug 20: next due Dec 18 under the 120-day rule.
    Archived and restored on Nov 4, he is next due 120 days after the restore, Mar 4, 2027, and the line
    under the date says so instead of the last-follow-up rule, which would not give that date."""
    base, url, b = env
    reseed(url)
    p = Page(b, base, viewport, email=AVERY)
    try:
        pg = p.open_signed_in("/bd/contact.html?id=%d" % HAL)
        card = pg.locator("#cd-cadence")
        card.locator("p.cd-cad-line").wait_for(timeout=15000)
        assert _text(card.locator("p.cd-cad-line")) == "Next follow-up due Dec 18."
        assert _text(card.locator("p.cd-cad-sub")) == MAINT_RULE
        _archive(pg, True, KAW)
        _archive(pg, False, KAW)
        pg.reload()
        card = pg.locator("#cd-cadence")
        card.locator("p.cd-cad-line").wait_for(timeout=15000)
        assert _text(card.locator("p.cd-cad-line")) == "Next follow-up due Mar 4, 2027."
        assert _text(card.locator("p.cd-cad-sub")) == \
            "Restored Nov 4. The next follow-up comes due 120 days after the restore."
        assert sideways(pg) <= 1
        assert p.errors == [], p.errors
    finally:
        p.close()
