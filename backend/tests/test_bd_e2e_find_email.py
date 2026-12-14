"""Find email (#998) on the contact page, in a real Chromium against the live app on the fixture seed.

The live app runs with Find email switched on (tests/_bd_browser.py's server_env) and its routes are not
stubbed. Claude is never asked: the app's worker never starts under the test harness (the runner is handed
in at startup, find_email_worker.ensure_started refuses under pytest), so a search the page starts stays
queued, and each test writes the search's outcome (the run's state, the found details) straight into the
database the way the worker would. Every request to another host is aborted (tests/_bd_browser.py's Page).

The fixture seed, Wed 2026-11-04 (bd/ops/fixture_seed.py). Each test takes details off by SQL:
  23 Marisa Cole (Avery's), Cottonwood & Sons Paving: her email taken off
  27 Lena Ortiz (Avery's), Bluestem Logistics: her phone taken off
  32 Wes Calder (nobody's), Osage Plains Brewing: email and phone taken off
  30 Hal Brecken (Avery's), Kaw Valley Cold Storage, a Maintenance contact: his email taken off
  21 Dana Whitlow (Avery's): has both
  Avery Quill (salesperson), Devon Hale (manager). Everything is made up.
"""
import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, require_playwright, reseed, run_sql

AVERY = "avery.quill@example.com"         # salesperson
DEVON = "devon.hale@example.com"          # manager
DANA, MARISA, LENA, HAL, WES = 21, 23, 27, 30, 32
WARNING = "Check this is the right person before you use it."
TEAM_PAGE = "https://cottonwoodpaving.example.com/about/team"
PROFILE = "https://www.linkedin.com/in/marisa-cole-example"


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
    reseed(url)
    run_sql(url, "update contacts set email = null where id in (%s, %s)", (MARISA, HAL))
    run_sql(url, "update contacts set phone = null where id = %s", (LENA,))
    run_sql(url, "update contacts set email = null, phone = null where id = %s", (WES,))
    opened = []

    def _open(cid, email):
        p = Page(b, base, DESKTOP, email=email)
        opened.append(p)
        pg = p.open_signed_in("/bd/contact.html?id=%d" % cid)
        pg.locator("#cd-title").wait_for(timeout=15000)
        return pg
    yield _open, url
    for p in opened:
        assert p.errors == [], p.errors
        assert p.bd_errors() == [], p.bd_errors()
        p.close()


def finished_search(url, cid, state="done", finished="2026-11-04 15:00:00+00", failure=None, details=()):
    """A search the worker finished, written as the worker writes it. Returns the run's id."""
    [(rid,)] = [tuple(r.values()) if isinstance(r, dict) else tuple(r) for r in run_sql(
        url, "insert into find_runs (contact_id, started_by, created_at, state, started_at, finished_at, failure)"
             " values (%s, 1, %s, %s, %s, %s, %s) returning id", (cid, finished, state, finished, finished, failure))]
    for kind, value, source, found, reason in details:
        run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason, created_at)"
                     " values (%s, %s, %s, %s, %s, %s, %s, %s)", (cid, rid, kind, value, source, found, reason, finished))
    return rid


MARISAS = (
    ("email", "marisa.cole@cottonwoodpaving.example.com", TEAM_PAGE, True, "Listed on the team page as Owner."),
    ("profile", PROFILE, None, False, "A LinkedIn profile with her name and company."),
    ("email", "mcole@cottonwoodpaving.example.com", None, False, "Built from the company's address pattern."),
)


# ── the button ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cid,label", [(MARISA, "Find email"), (LENA, "Find phone"), (WES, "Find email and phone"),
                                       (HAL, "Find email")],
                         ids=["email-missing", "phone-missing", "both-missing", "maintenance"])
def test_the_button_names_what_is_missing(page_as, expect, cid, label):
    open_, _url = page_as
    pg = open_(cid, AVERY)
    expect(pg.locator("#cd-details .cd-find-btn")).to_have_text(label)


def test_no_button_when_both_are_there_on_an_archived_contact_or_for_a_bd_manager(page_as, expect):
    open_, url = page_as
    pg = open_(DANA, AVERY)
    expect(pg.locator("#cd-details")).to_be_visible()
    expect(pg.locator(".cd-find-btn")).to_have_count(0)
    pg = open_(MARISA, DEVON)
    expect(pg.locator("#cd-details")).to_be_visible()
    expect(pg.locator(".cd-find-btn")).to_have_count(0)
    run_sql(url, "update contacts set archived_at = bd_now() where id = %s", (MARISA,))
    pg = open_(MARISA, AVERY)
    expect(pg.locator("#cd-details")).to_be_visible()
    expect(pg.locator(".cd-find-btn")).to_have_count(0)


# ── a search, from the press to the results ──────────────────────────────────────────────────────
def test_pressing_find_shows_searching_and_the_results_appear_on_their_own(page_as, expect):
    open_, url = page_as
    pg = open_(MARISA, AVERY)
    pg.locator(".cd-find-btn").click()
    expect(pg.locator("#cd-details .cd-find-busy")).to_have_text("Searching…")
    expect(pg.locator("#cd-find .cd-find-status")).to_contain_text("This takes about a minute")
    expect(pg.locator(".cd-find-btn")).to_have_count(0)
    # The page is still usable while it searches.
    expect(pg.locator('[data-act="edit"]')).to_be_enabled()

    # The worker finishes it.
    [row] = run_sql(url, "select id from find_runs where contact_id = %s and state = 'queued'", (MARISA,))
    rid = row["id"] if isinstance(row, dict) else row[0]
    run_sql(url, "update find_runs set state = 'done', started_at = %s, finished_at = %s where id = %s",
            ("2026-11-04 16:30:00+00", "2026-11-04 16:31:00+00", rid))
    for kind, value, source, found, reason in MARISAS[:2]:
        run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason)"
                     " values (%s, %s, %s, %s, %s, %s, %s)", (MARISA, rid, kind, value, source, found, reason))

    box = pg.locator("#cd-find")
    expect(box.locator(".cd-find-item")).to_have_count(2, timeout=15000)
    expect(pg.locator(".cd-find-busy")).to_have_count(0)
    expect(box.locator(".cd-find-warn")).to_have_text(WARNING)
    expect(box.locator(".cd-find-when")).to_contain_text("Searched on Nov 4")
    expect(box.locator(".cd-find-again")).to_have_text("Search again")


def _next_look(pg):
    """Wait for the page's next look at the open search (a poll), and a moment for it to be drawn."""
    with pg.expect_response(lambda r: r.request.method == "GET" and r.url.endswith("/find-email"),
                            timeout=10000):
        pass
    pg.wait_for_timeout(300)


def test_while_it_searches_the_focus_stays_where_the_person_put_it(page_as, expect):
    # A keyboard or screen-reader user: the page's looks at the search must not take the focus away.
    open_, url = page_as
    pg = open_(MARISA, AVERY)
    pg.locator(".cd-find-btn").click()
    status = pg.locator("#cd-find .cd-find-status")
    expect(status).to_be_focused()
    _next_look(pg)                                         # nothing new: still queued
    expect(status).to_be_focused()

    pg.locator("#cd-confirm").focus()
    [row] = run_sql(url, "select id from find_runs where contact_id = %s and state = 'queued'", (MARISA,))
    rid = row["id"] if isinstance(row, dict) else row[0]
    run_sql(url, "update find_runs set state = 'running', started_at = %s where id = %s",
            ("2026-11-04 16:30:00+00", rid))                # the worker picks it up: still Searching…
    _next_look(pg)
    expect(pg.locator("#cd-confirm")).to_be_focused()

    edit = pg.locator('#cd-details [data-act="edit"]')
    edit.focus()
    run_sql(url, "update find_runs set state = 'done', finished_at = %s where id = %s",
            ("2026-11-04 16:31:00+00", rid))
    for kind, value, source, found, reason in MARISAS[:1]:
        run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason)"
                     " values (%s, %s, %s, %s, %s, %s, %s)", (MARISA, rid, kind, value, source, found, reason))
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(1, timeout=10000)
    expect(edit).to_be_focused()                            # the results arrived around it


@pytest.mark.parametrize("status", [404, 401], ids=["contact-gone", "signed-out"])
def test_the_page_stops_looking_when_the_contact_is_gone_or_the_sign_in_ended(env, expect, status):
    base, url, b = env
    reseed(url)
    run_sql(url, "update contacts set email = null where id = %s", (MARISA,))
    p = Page(b, base, DESKTOP, email=AVERY)
    try:
        pg = p.open_signed_in("/bd/contact.html?id=%d" % MARISA)
        pg.locator("#cd-title").wait_for(timeout=15000)
        looks = []

        def answer(route):
            # Deleted for good in another tab (404), or the sign-in ended (401), after the press.
            if route.request.method != "GET":
                route.fallback()
                return
            looks.append(route.request.url)
            route.fulfill(status=status, json={"ok": False, "error": "gone", "message": "Gone."})
        pg.route("**/api/bd/contacts/%d/find-email" % MARISA, answer)
        pg.locator(".cd-find-btn").click()
        expect(pg.locator("#cd-find .cd-find-status")).to_be_visible()
        _next_look(pg)
        pg.wait_for_timeout(5500)                          # longer than one more look would take
        assert len(looks) == 1, looks
        assert p.errors == [], p.errors
        assert set(p.bd_errors()) == {(status, "/api/bd/contacts/%d/find-email" % MARISA)}, p.bd_errors()
    finally:
        p.close()


def test_each_result_shows_its_value_its_source_and_how_far_to_trust_it(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA, details=MARISAS)
    pg = open_(MARISA, AVERY)
    items = pg.locator("#cd-find .cd-find-item")
    expect(items).to_have_count(3)
    expect(pg.locator("#cd-find .cd-find-warn")).to_have_text(WARNING)

    found = items.nth(0)
    expect(found.locator(".cd-find-val")).to_have_text("marisa.cole@cottonwoodpaving.example.com")
    expect(found.locator(".cd-find-mark")).to_have_text("Found on a page")
    src = found.locator("a.cd-find-src")
    expect(src).to_have_attribute("href", TEAM_PAGE)
    expect(src).to_have_attribute("target", "_blank")
    expect(src).to_have_text("From cottonwoodpaving.example.com")

    profile = items.nth(1)
    expect(profile.locator("a.cd-find-val")).to_have_attribute("href", PROFILE)
    expect(profile.locator("a.cd-find-val")).to_have_attribute("target", "_blank")
    expect(profile.locator(".cd-find-mark")).to_have_text("A guess")

    guess = items.nth(2)
    expect(guess.locator(".cd-find-val")).to_have_text("mcole@cottonwoodpaving.example.com")
    expect(guess.locator(".cd-find-mark")).to_have_text("A guess, not found")
    expect(guess.locator("a")).to_have_count(0)

    hrefs = pg.eval_on_selector_all("#cd-find a", "els => els.map(a => [a.getAttribute('href'), a.target, a.rel])")
    assert hrefs and all(h.startswith(("https://", "http://")) and t == "_blank" and "noopener" in r
                         for h, t, r in hrefs), hrefs


def test_a_found_phone_is_shown_the_way_the_crm_shows_every_phone(page_as, expect):
    open_, url = page_as
    finished_search(url, LENA, details=[("phone", "+19135550142", "https://bluestem.example.com/contact", True,
                                         "The front desk.")])
    pg = open_(LENA, AVERY)
    expect(pg.locator("#cd-find .cd-find-val")).to_have_text("913-555-0142")


def test_an_old_search_is_marked_and_search_again_starts_a_new_one(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA, finished="2026-07-01 15:00:00+00", details=MARISAS[:1])
    pg = open_(MARISA, AVERY)
    when = pg.locator("#cd-find .cd-find-when")
    expect(when).to_contain_text("Searched on Jul 1")
    expect(when.locator(".cd-find-old")).to_have_text("older than 90 days")
    pg.locator("#cd-find .cd-find-again").click()
    expect(pg.locator("#cd-details .cd-find-busy")).to_have_text("Searching…")
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(1)        # the old results stay
    rows = run_sql(url, "select state from find_runs where contact_id = %s order by id", (MARISA,))
    assert [r["state"] if isinstance(r, dict) else r[0] for r in rows] == ["done", "queued"]


def test_nothing_found_and_a_failed_search_say_so_plainly(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA)
    finished_search(url, WES, state="failed", failure="The search took too long.")
    pg = open_(MARISA, AVERY)
    expect(pg.locator("#cd-find .cd-find-none")).to_have_text("Nothing was found for Marisa on the web.")
    pg = open_(WES, AVERY)
    expect(pg.locator("#cd-find .cd-find-failed")).to_have_text(
        "The search didn't work. The search took too long. Try Search again.")
    expect(pg.locator("#cd-find .cd-find-again")).to_be_visible()


def test_a_bd_manager_sees_the_box_read_only(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA, details=MARISAS)
    pg = open_(MARISA, DEVON)
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(3)
    expect(pg.locator("#cd-find .cd-find-warn")).to_have_text(WARNING)
    expect(pg.locator("#cd-find button")).to_have_count(0)
    expect(pg.locator(".cd-find-btn")).to_have_count(0)


def test_a_failed_search_offers_search_again_only_to_whoever_has_the_button(page_as, expect):
    open_, url = page_as
    finished_search(url, WES, state="failed", failure="The search took too long.")
    pg = open_(WES, DEVON)                                  # a BD manager reads it; no Search again
    expect(pg.locator("#cd-find .cd-find-failed")).to_have_text(
        "The search didn't work. The search took too long.")
    expect(pg.locator("#cd-find button")).to_have_count(0)
    run_sql(url, "update contacts set archived_at = bd_now() where id = %s", (WES,))
    pg = open_(WES, AVERY)                                  # archived: no button for anyone
    expect(pg.locator("#cd-find .cd-find-failed")).to_have_text(
        "The search didn't work. The search took too long.")
    expect(pg.locator("#cd-find button")).to_have_count(0)
