"""Company history and its Name tags on the BD contact page in a real Chromium (#1176, spec #1140).

The fixture seed's Bluestem Logistics: Lena Ortiz (27), Sam Achebe (28) and Ines Varga (29); the seed's
one entry there is Blair's email on Lena (105). Made-up people only.

Runs in the browser job of ci.yml (tests/_bd_browser.py).
"""
import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app_db, require_playwright, reseed, run_sql, sideways

AVERY = "avery.quill@example.com"
LENA, SAM = 27, 28
ADD = ("insert into bd.interactions (contact_id, kind, occurred_at, summary, user_id)"
       " select %s, 'note', timestamptz '2026-11-01 12:00+00' - make_interval(mins => n), %s || n, 1"
       " from generate_series(1, %s) n")


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(cid, viewport=DESKTOP):
        p = Page(b, base, viewport, email=AVERY)
        opened.append(p)
        pg = p.open_signed_in("/bd/contact.html?id=%d" % cid)
        pg.locator("#cd-title").wait_for(timeout=15000)
        return pg
    yield url, _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


def tags(pg):
    """[(name, is it another person's, its background)] down History."""
    return [tuple(t) for t in pg.locator("#cd-history .cd-nametag").evaluate_all(
        "els => els.map(e => [e.textContent.trim(), e.classList.contains('is-other'),"
        " getComputedStyle(e).backgroundColor])")]


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_name_tags_plain_for_this_person_one_colour_for_everyone_else(page_as, expect, viewport):
    url, open_page = page_as
    run_sql(url, ADD, (SAM, "Sam note ", 1))
    run_sql(url, ADD, (29, "Ines note ", 1))
    pg = open_page(SAM, viewport)
    expect(pg.locator("#cd-hist-h")).to_have_text("History")
    got = tags(pg)
    mine = {t[1:] for t in got if t[0] == "Sam Achebe"}
    others = {t[1:] for t in got if t[0] != "Sam Achebe"}
    assert {t[0] for t in got} == {"Sam Achebe", "Lena Ortiz", "Ines Varga"}, got
    assert len(mine) == 1 and len(others) == 1, got
    [(mine_other, mine_bg)], [(their_other, their_bg)] = mine, others
    assert (mine_other, their_other) == (False, True) and mine_bg != their_bg, got
    assert len(got) == pg.locator("#cd-history .cd-tl-item").count(), "every line has a tag"
    assert sideways(pg) <= 0


def test_an_archived_accounts_people_keep_their_tags(page_as):
    url, open_page = page_as
    run_sql(url, ADD, (SAM, "Sam note ", 1))
    run_sql(url, "update companies set archived_at = now(), archived_by = 1 where id = 16")
    got = tags(open_page(SAM))
    assert ("Lena Ortiz", True) in [t[:2] for t in got] and ("Sam Achebe", False) in [t[:2] for t in got], got


def test_show_more_counts_everyones_entries(page_as, expect):
    url, open_page = page_as
    run_sql(url, ADD, (LENA, "Lena note ", 24))
    pg = open_page(SAM)
    # 24 notes, the email, and Sam's "created" line if he has one.
    expect(pg.locator("#cd-history .cd-tl-item")).to_have_count(20)
    more = pg.locator('[data-act="more-history"]')
    total = len(pg.evaluate("() => BDApi.get('/api/bd/contacts/28/interactions').then(r => r.items)"))
    expect(more).to_have_text("Show %d more" % min(20, total - 20))
    more.click()
    expect(pg.locator("#cd-history .cd-tl-item")).to_have_count(total)


def test_a_colleagues_entry_changes_nothing_else_on_the_page(page_as, expect):
    url, open_page = page_as

    def rest(pg):
        pg.locator("#cd-next").wait_for()
        return [pg.locator(".cd-head").inner_text(), pg.locator("#cd-next").inner_text()]

    before = rest(open_page(SAM))
    run_sql(url, "insert into bd.interactions (contact_id, kind, outcome, direction, occurred_at, summary, user_id)"
                 " values (27, 'call', 'answered', 'out', '2026-11-03 15:00+00', 'Made-up talk with Lena.', 1)")
    pg = open_page(SAM)
    expect(pg.locator("#cd-history")).to_contain_text("Made-up talk with Lena.")
    assert rest(pg) == before
