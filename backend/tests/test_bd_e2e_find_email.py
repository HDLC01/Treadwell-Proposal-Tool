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

from _bd_browser import DESKTOP, Page, browser, live_app_db, require_playwright, reseed, run_sql, sideways

AVERY = "avery.quill@example.com"         # salesperson
DEVON = "devon.hale@example.com"          # manager
DANA, MARISA, LENA, HAL, WES = 21, 23, 27, 30, 32
WARNING = "Check this is the right person before you use it."
FIND = ".cd-head-actions .cd-find-btn"          # the header's Find button, after Draft email
SAY = "#cd-find-say"                            # its one status line, in Draft email's hint slot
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

    def _open(cid, email, viewport=DESKTOP):
        p = Page(b, base, viewport, email=email)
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
    btn = pg.locator(FIND)
    expect(btn).to_have_text(label)
    expect(btn).to_be_enabled()
    expect(btn).to_have_accessible_name(label + " for " + pg.locator("#cd-title").inner_text())
    # Straight after Draft email, in the header's action row; nothing of Find's left inside Details.
    assert btn.evaluate("b => b.previousElementSibling && b.previousElementSibling.getAttribute('data-entry')") \
        == "contact"
    expect(pg.locator('#cd-details [data-act="find-email"]')).to_have_count(0)


def test_details_show_the_missing_value_as_none_and_nothing_else(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    email = pg.locator("#cd-details .cd-kv-item", has=pg.locator("dt", has_text="Email")).locator("dd")
    expect(email).to_have_text("None")
    expect(pg.locator("#cd-details button", has_text="Find")).to_have_count(0)
    expect(pg.locator("#cd-gd-why-contact")).to_have_text(
        "Add an email address for Marisa in Details first, or press Find email.")


def test_no_button_when_both_are_there_on_an_archived_contact_or_for_a_bd_manager(page_as, expect):
    open_, url = page_as
    pg = open_(DANA, AVERY)
    expect(pg.locator("#cd-details")).to_be_visible()
    expect(pg.locator(".cd-find-btn")).to_have_count(0)
    pg = open_(MARISA, DEVON)
    expect(pg.locator("#cd-details")).to_be_visible()
    expect(pg.locator(".cd-find-btn")).to_have_count(0)
    run_sql(url, "update companies set archived_at = bd_now() where id = 12")     # Marisa's (#1017)
    pg = open_(MARISA, AVERY)
    expect(pg.locator("#cd-details")).to_be_visible()
    expect(pg.locator(".cd-find-btn")).to_have_count(0)


# ── a search, from the press to the results ──────────────────────────────────────────────────────
def test_pressing_find_shows_searching_and_the_results_appear_on_their_own(page_as, expect):
    open_, url = page_as
    pg = open_(MARISA, AVERY)
    pg.locator(FIND).click()
    # The same button, in the same place: off, busy, a spinner and "Searching…".
    btn = pg.locator(FIND)
    expect(btn).to_have_text("Searching…")
    expect(btn).to_be_disabled()
    expect(btn).to_have_attribute("aria-busy", "true")
    expect(btn.locator(".spinner")).to_have_count(1)
    # Its own searching look, not the faint look of a switched-off button.
    assert btn.evaluate("b => getComputedStyle(b).opacity") == "1"
    say = pg.locator(SAY)
    expect(say).to_have_text("Searching the web for Marisa's email. It takes about a minute.")
    expect(say).to_have_attribute("role", "status")
    expect(say).to_have_attribute("aria-live", "polite")
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Add an email address for Marisa in Details first.")
    # Details shows only None: no Searching… beside it, and no box until there is something to show.
    expect(pg.locator("#cd-details")).not_to_contain_text("Searching")
    expect(pg.locator("#cd-find")).to_have_count(0)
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
    expect(btn).to_have_text("Find email")
    expect(btn).to_be_enabled()
    expect(btn).not_to_have_attribute("aria-busy", "true")
    expect(say).to_have_text("Found 2 results on the web. See Details.")
    # One instruction in the slot: the results are waiting, so Draft email's reason no longer says to press Find.
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Add an email address for Marisa in Details first.")
    expect(box).to_have_attribute("role", "group")
    expect(box).to_have_accessible_name("Found on the web")
    expect(box.locator(".cd-find-warn")).to_have_text(WARNING)
    expect(box.locator(".cd-find-when")).to_contain_text("Searched on Nov 4")
    expect(box.locator(".cd-find-again")).to_have_text("Search again")
    # See Details takes the person to the box.
    say.get_by_role("button", name="See Details").click()
    expect(box).to_be_focused()

    # She saves the found email: nothing is missing, so the button and the line about the search both go.
    pg.locator('#cd-details [data-act="edit"]').click()
    sheet = pg.locator("#cd-edit-sheet")
    sheet.locator("#cd-f-email").fill("marisa.cole@cottonwoodpaving.example.com")
    sheet.locator('[data-act="edit-save"]').click()
    expect(pg.locator(".cd-head-actions")).not_to_contain_text("Add an email address")
    expect(pg.locator(".cd-find-btn")).to_have_count(0)
    expect(pg.locator(SAY)).to_have_count(0)


def test_reduced_motion_keeps_the_searching_spinner_still(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    pg.emulate_media(reduced_motion="reduce")
    pg.locator(FIND).click()
    spin = pg.locator(FIND + " .cd-find-spin")
    expect(spin).to_have_count(1)
    assert spin.evaluate("s => getComputedStyle(s).animationName") == "none"


def test_pressing_find_leaves_the_rest_of_the_header_alone(page_as, expect):
    # The line under the row comes in place: the other header buttons are the same elements, so one
    # that is mid-save (off and busy) stays that way.
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    pg.evaluate("() => { window.__draft = document.querySelector('.cd-head [data-act=\"gmail-draft\"]'); }")
    pg.locator(FIND).click()
    expect(pg.locator(SAY)).to_be_visible()
    assert pg.evaluate("() => !!window.__draft && document.contains(window.__draft)")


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
    pg.locator(FIND).click()
    status = pg.locator(SAY)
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
        pg.locator(FIND).click()
        expect(pg.locator(SAY)).to_be_visible()
        _next_look(pg)
        pg.wait_for_timeout(5500)                          # longer than one more look would take
        assert len(looks) == 1, looks
        # No spinner left turning for nothing: the button is back, and the line says plainly what happened.
        expect(pg.locator(FIND)).to_have_text("Find email")
        expect(pg.locator(FIND)).to_be_enabled()
        expect(pg.locator(SAY)).to_have_text("The page lost track of the search. Reload the page to see how it went.")
        expect(pg.locator("#cd-find")).to_have_count(0)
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
    # Results from an earlier visit: the box says it all; the header has no line about them.
    expect(pg.locator(SAY)).to_have_count(0)
    # The box sits right under Email, before the rest of the details.
    assert pg.evaluate("""() => { const box = document.getElementById('cd-find');
        const dts = [...document.querySelectorAll('#cd-details dt')].map(d => d.textContent);
        const email = [...document.querySelectorAll('#cd-details dt')].find(d => d.textContent === 'Email');
        const ind = [...document.querySelectorAll('#cd-details dt')].find(d => d.textContent === 'Industry');
        return !!(email.compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING)
            && !!(box.compareDocumentPosition(ind) & Node.DOCUMENT_POSITION_FOLLOWING); }""")

    found = items.nth(0)
    expect(found.locator(".cd-find-val")).to_have_text("marisa.cole@cottonwoodpaving.example.com")
    # It may break after the @ and before the domain's first dot only, so ".com" is never left on its own.
    assert found.locator(".cd-find-val").evaluate("v => v.innerHTML") == \
        "marisa.cole@<wbr>cottonwoodpaving<wbr>.example.com"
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


def test_likely_emails_from_the_company_pattern_each_say_a_guess_not_found_in_the_order_kept(page_as, expect):
    """#1000: one guess per co-worker pattern, most common first, and one from the company's own website
    (it names the page it took the pattern from). Each is "A guess, not found" and can be used."""
    open_, url = page_as
    site = "https://cottonwoodpaving.example.com/contact"
    finished_search(url, MARISA, details=[
        ("email", "marisa.cole@cottonwoodpaving.example.com", None, False,
         "Built from first.last, the pattern most co-workers use."),
        ("email", "mcole@cottonwoodpaving.example.com", None, False, "Built from flast, a second pattern."),
        ("email", "marisa@cottonwoodpaving.example.com", site, False,
         "Built from the pattern on the company's contact page."),
    ])
    pg = open_(MARISA, AVERY)
    items = pg.locator("#cd-find .cd-find-item")
    expect(items.locator(".cd-find-val")).to_have_text([
        "marisa.cole@cottonwoodpaving.example.com", "mcole@cottonwoodpaving.example.com",
        "marisa@cottonwoodpaving.example.com"])
    expect(items.locator(".cd-find-mark")).to_have_text(["A guess, not found"] * 3)
    expect(items.nth(0).locator("a")).to_have_count(0)
    src = items.nth(2).locator("a.cd-find-src")
    expect(src).to_have_attribute("href", site)
    expect(src).to_have_text("From cottonwoodpaving.example.com")
    for i in range(3):
        expect(items.nth(i).locator("button")).to_have_text(["Use this email", "Not them"])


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
    expect(pg.locator(FIND)).to_have_text("Searching…")
    expect(pg.locator(FIND)).to_be_disabled()
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(1)        # the old results stay
    # Pressed down in Details: the focus stays in the box, on its quiet "searching again" line.
    expect(pg.locator("#cd-find .cd-find-wait")).to_be_focused()
    rows = run_sql(url, "select state from find_runs where contact_id = %s order by id", (MARISA,))
    assert [r["state"] if isinstance(r, dict) else r[0] for r in rows] == ["done", "queued"]


def test_nothing_found_and_a_failed_search_say_so_plainly(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA)
    finished_search(url, WES, state="failed", failure="The search took too long.")
    pg = open_(MARISA, AVERY)
    expect(pg.locator("#cd-find .cd-find-none")).to_have_text("Nothing was found for Marisa on the web.")
    pg = open_(WES, AVERY)
    # The box says what happened; its Search again button, right under it, is the way to try again.
    expect(pg.locator("#cd-find .cd-find-failed")).to_have_text(
        "The search didn't work. The search took too long.")
    expect(pg.locator("#cd-find .cd-find-again")).to_be_visible()


def test_search_again_after_a_failed_search_keeps_the_box_and_the_focus_in_it(page_as, expect):
    open_, url = page_as
    finished_search(url, WES, state="failed", failure="The search took too long.")
    pg = open_(WES, AVERY)
    pg.locator("#cd-find .cd-find-again").click()
    expect(pg.locator(FIND)).to_have_text("Searching…")
    # The box stays where the person is, with its quiet "searching again" line, and the page does not jump.
    expect(pg.locator("#cd-find .cd-find-wait")).to_be_focused()
    expect(pg.locator("#cd-find .cd-find-failed")).to_have_count(0)
    _next_look(pg)
    expect(pg.locator("#cd-find .cd-find-wait")).to_be_focused()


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
    run_sql(url, "update companies set archived_at = bd_now() where id = 18")     # Wes's (#1017)
    pg = open_(WES, AVERY)                                  # archived: no button for anyone
    expect(pg.locator("#cd-find .cd-find-failed")).to_have_text(
        "The search didn't work. The search took too long.")
    expect(pg.locator("#cd-find button")).to_have_count(0)


# ── how a search the page watched ends, in the header's line ─────────────────────────────────────
def _the_worker_ends_it(url, cid, state, failure=None):
    [row] = run_sql(url, "select id from find_runs where contact_id = %s and state = 'queued'", (cid,))
    rid = row["id"] if isinstance(row, dict) else row[0]
    run_sql(url, "update find_runs set state = %s, started_at = %s, finished_at = %s, failure = %s where id = %s",
            (state, "2026-11-04 16:30:00+00", "2026-11-04 16:31:00+00", failure, rid))


def test_a_watched_search_that_fails_or_finds_nothing_says_so_in_the_header(page_as, expect):
    open_, url = page_as
    pg = open_(WES, AVERY)
    pg.locator(FIND).click()
    expect(pg.locator(SAY)).to_have_text("Searching the web for Wes's email and phone. It takes about a minute.")
    _the_worker_ends_it(url, WES, "failed", "The search took too long.")
    expect(pg.locator(SAY)).to_have_text("The search didn't work. The search took too long. "
                                         "Press Find email and phone to try again.", timeout=15000)
    expect(pg.locator(FIND)).to_be_enabled()
    # One "press Find" in the slot, not two stacked.
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Add an email address for Wes in Details first.")
    assert pg.locator(".cd-head-actions").inner_text().count("ress Find") == 1

    pg = open_(MARISA, AVERY)
    pg.locator(FIND).click()
    expect(pg.locator(SAY)).to_be_visible()
    _the_worker_ends_it(url, MARISA, "done")
    expect(pg.locator(SAY)).to_have_text("Nothing was found for Marisa on the web.", timeout=15000)


# ── the action row's shape at every width ────────────────────────────────────────────────────────
ROW_SHAPE = """() => {
  const row = document.querySelector('.cd-head-actions');
  const kids = [...row.children].filter(e => e.offsetParent !== null && !e.matches('.cd-head-why'))
    .map(e => { const r = e.getBoundingClientRect(); return {act: e.getAttribute('data-act') || e.className,
      top: r.top, left: r.left, right: r.right, bottom: r.bottom, h: r.height}; });
  const hints = [...row.querySelectorAll('.cd-head-why')].map(e => { const r = e.getBoundingClientRect();
      return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, lines: Math.round(r.height / 16.8)}; });
  return {kids, hints, vw: window.innerWidth};
}"""


def _overlap(a, b):
    return a["left"] < b["right"] - 0.5 and b["left"] < a["right"] - 0.5 and a["top"] < b["bottom"] - 0.5 \
        and b["top"] < a["bottom"] - 0.5


def _check_row(pg, phone):
    shape = pg.evaluate(ROW_SHAPE)
    kids, vw = shape["kids"], shape["vw"]
    for i, k in enumerate(kids):
        assert k["left"] >= 0 and k["right"] <= vw + 0.5, ("clipped", k, vw)
        if phone:
            assert k["h"] >= 44, ("under 44px", k)
        for other in kids[i + 1:]:
            assert not _overlap(k, other), (k, other)
    lowest = max(k["bottom"] for k in kids)
    for h in shape["hints"]:
        assert h["top"] >= lowest - 0.5, ("a hint line sits beside a button", h, lowest)
        assert h["right"] <= vw + 0.5
    for a, b in zip(shape["hints"], shape["hints"][1:]):
        assert b["top"] >= a["bottom"] - 0.5, ("hint lines overlap", a, b)
    assert sideways(pg) <= 1
    return kids


@pytest.mark.parametrize("width", [375, 320])
def test_on_a_phone_the_row_wraps_with_every_button_44px_and_nothing_overlapping(page_as, expect, width):
    open_, url = page_as
    pg = open_(MARISA, AVERY, {"width": width, "height": 800})
    expect(pg.locator(FIND)).to_be_visible()
    _check_row(pg, phone=True)
    pg.locator(FIND).click()
    expect(pg.locator(FIND)).to_have_text("Searching…")
    expect(pg.locator(SAY)).to_be_visible()
    _check_row(pg, phone=True)
    # The results: See Details, on the line, is a whole thumb tall and clear of the buttons above it.
    _the_worker_ends_it(url, MARISA, "done")
    rid = run_sql(url, "select max(id) as id from find_runs where contact_id = %s", (MARISA,))[0]
    rid = rid["id"] if isinstance(rid, dict) else rid[0]
    run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason)"
                 " values (%s, %s, 'email', %s, %s, true, 'Team page.')", (MARISA, rid, MARISAS[0][1], TEAM_PAGE))
    see = pg.locator(SAY).get_by_role("button", name="See Details")
    expect(see).to_be_visible(timeout=15000)
    kids = _check_row(pg, phone=True)
    r = see.bounding_box()
    assert r["height"] >= 44, r
    assert r["y"] >= max(k["bottom"] for k in kids) - 0.5, ("See Details reaches over a button", r)
    assert r["x"] >= 0 and r["x"] + r["width"] <= width + 0.5, r


@pytest.mark.parametrize("width", [1280, 1600])
def test_on_a_desktop_find_sits_on_draft_emails_line(page_as, expect, width):
    open_, _url = page_as
    pg = open_(MARISA, AVERY, {"width": width, "height": 900})
    expect(pg.locator(FIND)).to_be_visible()
    widths = []
    for searching in (False, True):
        if searching:
            pg.locator(FIND).click()
            expect(pg.locator(FIND)).to_have_text("Searching…")
        kids = {k["act"]: k for k in _check_row(pg, phone=False)}
        draft, find = kids["gmail-draft"], kids["find-email"]
        assert abs(draft["top"] - find["top"]) < 1 and abs(draft["h"] - find["h"]) < 1, (draft, find)
        assert 0 <= find["left"] - draft["right"] <= 9, "the row's own gap"
        widths.append(find["right"] - find["left"])
    assert abs(widths[0] - widths[1]) < 1, ("pressing Find changed its width", widths)

# ── the per-person limits (#1001) ────────────────────────────────────────────────────────────────
LIMITS = [
    # Five searches in the last minute (the live app's clock is the real one).
    ("select %s, 1, t, 'done', t, t from generate_series(now() - interval '50 seconds', now(),"
     " interval '10 seconds') t limit 5", "That's a lot of searches in a minute. Wait a minute and try again."),
    # Fifty on the fixture day (the live app's today), from 9 AM Central.
    ("select %s, 1, t, 'done', t, t from generate_series(timestamptz '2026-11-04 15:00:00+00',"
     " timestamptz '2026-11-04 15:00:00+00' + interval '49 minutes', interval '1 minute') t",
     "You've used today's searches. Try again tomorrow."),
]


def _used_up(url, earlier):
    """Avery's earlier searches, all on Dana, so Marisa has none of her own."""
    reseed(url)
    run_sql(url, "update contacts set email = null where id = %s", (MARISA,))
    run_sql(url, "insert into find_runs (contact_id, started_by, created_at, state, started_at, finished_at) "
            + earlier, (DANA,))


@pytest.mark.parametrize("earlier,sentence", LIMITS, ids=["five-a-minute", "fifty-a-day"])
def test_over_a_limit_the_header_line_says_so_plainly_and_starts_nothing(env, expect, earlier, sentence):
    base, url, b = env
    _used_up(url, earlier)
    p = Page(b, base, DESKTOP, email=AVERY)
    try:
        pg = p.open_signed_in("/bd/contact.html?id=%d" % MARISA)
        pg.locator("#cd-title").wait_for(timeout=15000)
        pg.locator(FIND).click()
        # The sentence is the header's one line, under the row, not a toast and nothing in Details.
        expect(pg.locator(SAY)).to_have_text(sentence)
        expect(pg.locator(SAY)).to_be_focused()
        expect(pg.locator("#bd-toasts > *", has_text=sentence)).to_have_count(0)
        expect(pg.locator("#cd-find")).to_have_count(0)
        expect(pg.locator("#cd-details", has_text=sentence)).to_have_count(0)
        # Nothing is searching: the button is as it was, and the slot gives one thing to do.
        expect(pg.locator(FIND)).to_be_enabled()
        expect(pg.locator(FIND)).to_have_text("Find email")
        expect(pg.locator(FIND)).not_to_have_attribute("aria-busy", "true")
        expect(pg.locator("#cd-gd-why-contact")).to_have_text("Add an email address for Marisa in Details first.")
        assert run_sql(url, "select id from find_runs where contact_id = %s", (MARISA,)) == []
        # Once the limit has passed, the next press searches and the line says so instead.
        run_sql(url, "delete from find_runs where contact_id = %s", (DANA,))
        pg.locator(FIND).click()
        expect(pg.locator(SAY)).to_have_text("Searching the web for Marisa's email. It takes about a minute.")
        assert p.errors == [], p.errors
        assert p.bd_errors() == [(429, "/api/bd/contacts/%d/find-email" % MARISA)], p.bd_errors()
    finally:
        p.close()


def test_search_again_over_a_limit_says_so_in_the_header_line_and_leaves_the_box(env, expect):
    base, url, b = env
    earlier, sentence = LIMITS[0]
    _used_up(url, earlier)
    finished_search(url, MARISA, details=MARISAS[:1], finished="2026-11-03 15:00:00+00")
    p = Page(b, base, DESKTOP, email=AVERY)
    try:
        pg = p.open_signed_in("/bd/contact.html?id=%d" % MARISA)
        pg.locator("#cd-title").wait_for(timeout=15000)
        box = pg.locator("#cd-find").inner_text()
        pg.locator("#cd-find .cd-find-again").click()
        expect(pg.locator(SAY)).to_have_text(sentence)
        expect(pg.locator(SAY)).to_be_focused()
        assert pg.locator("#cd-find").inner_text() == box          # the box is as it was
        expect(pg.locator("#cd-find .cd-find-again")).to_be_enabled()
        expect(pg.locator("#cd-find .cd-find-item button", has_text="Use this email")).to_be_enabled()
        assert p.errors == [], p.errors
        assert p.bd_errors() == [(429, "/api/bd/contacts/%d/find-email" % MARISA)], p.bd_errors()
    finally:
        p.close()
