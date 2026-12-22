"""Find email (#998) on the contact page, in a real Chromium against the live app on the fixture seed. Nightly
only since #1103 (spec #1102): nobody searches by hand, so the page has no Find button, no "Searching..."
state, no line about how a search ended, no Search again and no "older than 90 days" mark, and it never
polls a search. The results box in Details stays, with Use and Not them.

The live app runs with Find email switched on (tests/_bd_browser.py's server_env) and its routes are not
stubbed. Claude is never asked: the app's worker never starts under the test harness (the runner is handed
in at startup, find_email_worker.ensure_started refuses under pytest), so each test writes a search's outcome
(the run's state, the found details) straight into the database the way the worker would. Every request to
another host is aborted (tests/_bd_browser.py's Page).

The fixture seed, Wed 2026-11-04 (bd/ops/fixture_seed.py). Each test takes details off by SQL:
  23 Marisa Cole (Avery's), Cottonwood & Sons Paving: her email taken off
  27 Lena Ortiz (Avery's), Bluestem Logistics: her phone taken off
  32 Wes Calder (nobody's), Osage Plains Brewing: email and phone taken off
  30 Hal Brecken (Avery's), Kaw Valley Cold Storage, a Maintenance contact: his email taken off
  21 Dana Whitlow (Avery's): has both
  Avery Quill (salesperson), Casey Moret (assistant), Devon Hale (manager), Emery Stoll (admin). Everything is
  made up.
"""
import pytest

from _bd_browser import DESKTOP, Page, browser, live_app_db, require_playwright, reseed, run_sql, sideways

AVERY = "avery.quill@example.com"         # salesperson
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin
DANA, MARISA, LENA, HAL, WES = 21, 23, 27, 30, 32
WARNING = "Check this is the right person before you use it."
TEAM_PAGE = "https://cottonwoodpaving.example.com/about/team"
PROFILE = "https://www.linkedin.com/in/marisa-cole-example"
# What the page had while a person could search by hand (#1103 took every one away).
GONE = ['[data-act="find-email"]', ".cd-find-btn", "#cd-find-say", ".cd-find-again", ".cd-find-old",
        ".cd-find-wait", '[data-act="find-see"]']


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


def finished_search(url, cid, state="done", finished="2026-11-04 15:00:00+00", failure=None, details=(),
                    automatic=False):
    """A search the worker finished, written as the worker writes it. Returns the run's id. `automatic` is the
    Nightly search's own run (no starter); else a run a person started before #1103 (Avery)."""
    [(rid,)] = [tuple(r.values()) if isinstance(r, dict) else tuple(r) for r in run_sql(
        url, "insert into find_runs (contact_id, started_by, automatic, created_at, state, started_at, finished_at,"
             " failure) values (%s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (cid, None if automatic else 1, automatic, finished, state, finished, finished, failure))]
    for kind, value, source, found, reason in details:
        run_sql(url, "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason, created_at)"
                     " values (%s, %s, %s, %s, %s, %s, %s, %s)", (cid, rid, kind, value, source, found, reason, finished))
    return rid


MARISAS = (
    ("email", "marisa.cole@cottonwoodpaving.example.com", TEAM_PAGE, True, "Listed on the team page as Owner."),
    ("profile", PROFILE, None, False, "A LinkedIn profile with her name and company."),
    ("email", "mcole@cottonwoodpaving.example.com", None, False, "Built from the company's address pattern."),
)


def nothing_of_the_press(pg, expect):
    for sel in GONE:
        expect(pg.locator(sel)).to_have_count(0)
    for words in ("Search again", "Searching", "older than 90 days", "Find email", "Find phone"):
        expect(pg.locator("#cd-root")).not_to_contain_text(words)


# ── no manual search, for anyone (#1103) ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("who", [AVERY, CASEY, EMERY, DEVON], ids=["salesperson", "assistant", "admin", "manager"])
def test_no_find_button_no_searching_no_search_line_and_no_search_again_for_any_role(page_as, expect, who):
    """BD and Maintenance contacts, missing an email, a phone or both, with a search waiting, failed, or old."""
    open_, url = page_as
    run_sql(url, "insert into find_runs (contact_id, automatic) values (%s, true)", (MARISA,))       # waiting
    finished_search(url, WES, state="failed", failure="The search took too long.")
    finished_search(url, LENA, finished="2026-07-01 15:00:00+00", automatic=True,
                    details=[("phone", "+19135550142", None, False, "A guess from the front desk.")])
    for cid in (MARISA, LENA, WES, HAL):
        pg = open_(cid, who)
        expect(pg.locator("#cd-details")).to_be_visible()
        nothing_of_the_press(pg, expect)


def test_details_show_the_missing_value_as_none_and_draft_email_never_mentions_find(page_as, expect):
    open_, _url = page_as
    pg = open_(MARISA, AVERY)
    email = pg.locator("#cd-details .cd-kv-item", has=pg.locator("dt", has_text="Email")).locator("dd")
    expect(email).to_have_text("None")
    expect(pg.locator("#cd-gd-why-contact")).to_have_text("Add an email address for Marisa in Details first.")
    expect(pg.locator("#cd-find")).to_have_count(0)


def test_the_page_never_polls_a_search_that_is_open(page_as, expect):
    """An automatic run is queued on Marisa: the page reads it with the contact and never asks again."""
    open_, url = page_as
    run_sql(url, "insert into find_runs (contact_id, automatic) values (%s, true)", (MARISA,))
    looks = []
    pg = open_(MARISA, AVERY)
    pg.on("request", lambda r: "/find-email" in r.url and looks.append(r.method))
    pg.wait_for_timeout(6000)                      # the old page looked every 4 seconds
    assert looks == []
    nothing_of_the_press(pg, expect)


# ── the box of results stays ─────────────────────────────────────────────────────────────────────
def test_each_result_shows_its_value_its_source_and_how_far_to_trust_it(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA, details=MARISAS, automatic=True)
    pg = open_(MARISA, AVERY)
    items = pg.locator("#cd-find .cd-find-item")
    expect(items).to_have_count(3)
    expect(pg.locator("#cd-find .cd-find-warn")).to_have_text(WARNING)
    # The box sits right under Email, before the rest of the details.
    assert pg.evaluate("""() => { const box = document.getElementById('cd-find');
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
    expect(found.locator("button")).to_have_text(["Use this email", "Not them"])

    profile = items.nth(1)
    expect(profile.locator("a.cd-find-val")).to_have_attribute("href", PROFILE)
    expect(profile.locator("a.cd-find-val")).to_have_attribute("target", "_blank")
    expect(profile.locator(".cd-find-mark")).to_have_text("A guess")
    expect(profile.locator("button")).to_have_text(["Not them"])

    guess = items.nth(2)
    expect(guess.locator(".cd-find-val")).to_have_text("mcole@cottonwoodpaving.example.com")
    expect(guess.locator(".cd-find-mark")).to_have_text("A guess, not found")
    expect(guess.locator("a")).to_have_count(0)

    hrefs = pg.eval_on_selector_all("#cd-find a", "els => els.map(a => [a.getAttribute('href'), a.target, a.rel])")
    assert hrefs and all(h.startswith(("https://", "http://")) and t == "_blank" and "noopener" in r
                         for h, t, r in hrefs), hrefs
    nothing_of_the_press(pg, expect)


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


def test_an_old_search_shows_its_searched_on_date_with_no_older_than_90_days_mark(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA, finished="2026-07-01 15:00:00+00", details=MARISAS[:1], automatic=True)
    pg = open_(MARISA, AVERY)
    expect(pg.locator("#cd-find .cd-find-foot")).to_have_text("Searched on Jul 1")
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(1)
    nothing_of_the_press(pg, expect)


def test_nothing_found_and_a_failed_search_say_so_plainly(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA, automatic=True)
    finished_search(url, WES, state="failed", failure="The search took too long.", automatic=True)
    pg = open_(MARISA, AVERY)
    expect(pg.locator("#cd-find .cd-find-none")).to_have_text("Nothing was found for Marisa on the web.")
    expect(pg.locator("#cd-find button")).to_have_count(0)
    pg = open_(WES, AVERY)
    expect(pg.locator("#cd-find .cd-find-failed")).to_have_text(
        "The search didn't work. The search took too long.")
    expect(pg.locator("#cd-find button")).to_have_count(0)


def test_a_bd_manager_sees_the_box_read_only(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA, details=MARISAS, automatic=True)
    pg = open_(MARISA, DEVON)
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(3)
    expect(pg.locator("#cd-find .cd-find-warn")).to_have_text(WARNING)
    expect(pg.locator("#cd-find .cd-find-foot")).to_have_text("Searched on Nov 4")
    expect(pg.locator("#cd-find button")).to_have_count(0)


def test_an_archived_contacts_box_is_read_only_for_everyone(page_as, expect):
    open_, url = page_as
    finished_search(url, MARISA, details=MARISAS, automatic=True)
    run_sql(url, "update companies set archived_at = bd_now() where id = 12")     # Marisa's (#1017)
    pg = open_(MARISA, AVERY)
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(3)
    expect(pg.locator("#cd-find button")).to_have_count(0)


# ── when the nightly search looks again (#1105) ──────────────────────────────────────────────────
def test_a_field_with_nothing_found_says_when_the_nightly_search_looks_again(page_as, expect):
    """Nov 4 + 90 days is Feb 2, 2027 (the page names the year when it is not this one's). A manager reads it too."""
    open_, url = page_as
    finished_search(url, MARISA, automatic=True)
    for who in (AVERY, DEVON):
        pg = open_(MARISA, who)
        expect(pg.locator("#cd-find .cd-find-next")).to_have_text(
            "Nothing found yet. The nightly search looks again after Feb 2, 2027.")
        expect(pg.locator("#cd-find .cd-find-foot")).to_contain_text("Searched on Nov 4")


def test_each_field_names_its_own_date_when_they_differ_and_results_waiting_shows_none(page_as, expect):
    """Wes: the search on Oct 1 found nothing (phone: Dec 30); his email was removed as wrong on Oct 20 (email:
    Jan 18, 2027). Lena: a phone guess waits to be picked, so nothing is said about a next look."""
    open_, url = page_as
    finished_search(url, WES, finished="2026-10-01 15:00:00+00", automatic=True)
    run_sql(url, "insert into events (kind, actor_id, contact_id, detail, at) values ('email_wrong', 1, %s,"
                 " 'wes@osageplains.example.com', '2026-10-20 15:00:00+00')", (WES,))
    pg = open_(WES, AVERY)
    expect(pg.locator("#cd-find .cd-find-next")).to_have_text([
        "Email: Nothing found yet. The nightly search looks again after Jan 18, 2027.",
        "Phone: Nothing found yet. The nightly search looks again after Dec 30."])
    finished_search(url, LENA, automatic=True, details=[("phone", "+19135550142", None, False, "A guess.")])
    pg = open_(LENA, AVERY)
    expect(pg.locator("#cd-find .cd-find-item")).to_have_count(1)
    expect(pg.locator("#cd-find .cd-find-next")).to_have_count(0)


def test_failed_tries_alone_name_the_date_without_nothing_found_and_a_passed_date_reads_coming_nights(page_as,
                                                                                                     expect):
    """Marisa: 3 failed automatic tries, the last on Oct 3 (Jan 1, 2027), and no finished search. Wes: a search on
    Jul 1 found nothing, and its 90 days are long past while he waits his turn."""
    open_, url = page_as
    for day in ("2026-10-01", "2026-10-02", "2026-10-03"):
        finished_search(url, MARISA, state="failed", finished=day + " 15:00:00+00", failure="Claude couldn't search the web just now.",
                        automatic=True)
    pg = open_(MARISA, AVERY)
    expect(pg.locator("#cd-find .cd-find-next")).to_have_text("The nightly search looks again after Jan 1, 2027.")
    finished_search(url, WES, finished="2026-07-01 15:00:00+00", automatic=True)
    pg = open_(WES, AVERY)
    expect(pg.locator("#cd-find .cd-find-next")).to_have_text(
        "Nothing found yet. The nightly search looks again on one of the coming nights.")


# ── the action row's shape, now without Find ─────────────────────────────────────────────────────
ROW_SHAPE = """() => {
  const row = document.querySelector('.cd-head-actions');
  const kids = [...row.children].filter(e => e.offsetParent !== null && !e.matches('.cd-head-why'))
    .map(e => { const r = e.getBoundingClientRect(); return {act: e.getAttribute('data-act') || e.className,
      top: r.top, left: r.left, right: r.right, bottom: r.bottom, h: r.height}; });
  const hints = [...row.querySelectorAll('.cd-head-why')].map(e => { const r = e.getBoundingClientRect();
      return {top: r.top, bottom: r.bottom, left: r.left, right: r.right}; });
  return {kids, hints, vw: window.innerWidth};
}"""


def _overlap(a, b):
    return a["left"] < b["right"] - 0.5 and b["left"] < a["right"] - 0.5 and a["top"] < b["bottom"] - 0.5 \
        and b["top"] < a["bottom"] - 0.5


@pytest.mark.parametrize("width", [375, 1280])
def test_the_header_row_keeps_every_button_whole_with_draft_emails_reason_under_it(page_as, expect, width):
    open_, url = page_as
    finished_search(url, MARISA, details=MARISAS, automatic=True)
    pg = open_(MARISA, AVERY, {"width": width, "height": 900})
    expect(pg.locator("#cd-gd-why-contact")).to_be_visible()
    shape = pg.evaluate(ROW_SHAPE)
    kids, vw = shape["kids"], shape["vw"]
    for i, k in enumerate(kids):
        assert k["left"] >= 0 and k["right"] <= vw + 0.5, ("clipped", k, vw)
        if width < 768:
            assert k["h"] >= 44, ("under 44px", k)
        for other in kids[i + 1:]:
            assert not _overlap(k, other), (k, other)
    lowest = max(k["bottom"] for k in kids)
    for h in shape["hints"]:
        assert h["top"] >= lowest - 0.5, ("a hint line sits beside a button", h, lowest)
    assert sideways(pg) <= 1
    if width < 768:
        pg.locator("#cd-details-fold summary").click()
    for b in pg.locator("#cd-find button").all():
        box = b.bounding_box()
        assert box["height"] >= (44 if width < 768 else 32), box
