"""Claude's tie-break and notes (#880) on the Project Analytics page, in a real Chromium.

Served and faked exactly as test_e2e_pva_budget.py does (its harness and FakeApi, borrowed): the
Project Analytics routes are answered inside the test's browser context with made-up rows, so what
is checked is the page. The server's side is test_pva_claude.py.

What it proves:
  * a Behind or Over budget job's note (the server's "note") shows under that job's row in the
    list, marked as Claude's, and only there; it never scrolls a phone sideways;
  * a suggestion Claude picked from a tie shows its reason in the job detail, to everyone, and an
    admin's Yes POSTs that estimate for that job, exactly as for any suggestion;
  * a suggestion without a reason shows no reason line.

PUBLIC REPO: every job, estimate and figure is made up.
"""
import copy

from _bd_browser import PHONE, sideways
from test_e2e_pva_budget import (ADMIN, DATA, MEMBER, env, lines, open_as,  # noqa: F401
                                 open_detail)

NOTE = "Actual crew size averaged 3 a day against a Budgeted crew size of 4; 1 booked day missed."
REASON = "Same building name and the newest bid"


def with_claude():
    data = copy.deepcopy(DATA)
    rows = {p["key"]: p for p in data["projects"]}
    rows["job:26.501"]["statuses"] = ["behind"]
    rows["job:26.501"]["note"] = NOTE
    rows["job:26.502"]["budget"]["suggestion"]["reason"] = REASON
    return data


def test_a_flagged_jobs_note_shows_under_its_row(open_as):  # noqa: F811
    p, _fake = open_as(MEMBER, data=with_claude())
    pg = p.page
    notes = pg.locator("#pva-body tr.pva-note")
    assert notes.count() == 1, "only the job with a note gets a line"
    after = pg.locator('#pva-body tr[data-key="job:26.501"] + tr.pva-note')
    assert after.count() == 1, "right under its own row"
    assert after.locator(".pva-note-by").text_content() == "Claude"
    assert after.locator(".pva-note-text").inner_text() == NOTE
    columns = pg.locator("table:has(#pva-body) thead th").count()
    assert after.locator("td").get_attribute("colspan") == str(columns), "spans the whole row"
    assert pg.locator('#pva-body tr[data-key="job:26.502"] + tr.pva-note').count() == 0
    assert p.errors == []


def test_a_note_never_scrolls_a_phone_sideways(open_as):  # noqa: F811
    p, _fake = open_as(MEMBER, viewport=PHONE, data=with_claude())
    pg = p.page
    assert pg.locator("#pva-body tr.pva-note").count() == 1
    assert sideways(pg) <= 1
    assert p.errors == []


def test_claudes_pick_of_a_tie_shows_its_reason_and_yes_confirms_it(open_as):  # noqa: F811
    p, fake = open_as(ADMIN, data=with_claude())
    pg = p.page
    open_detail(pg, "job:26.502")
    assert pg.inner_text("#pd-est-line") == "Is this the estimate?"
    assert lines(pg, "#pd-est-list li .pd-est-name") == ["Example Depot Annex"]
    assert pg.locator("#pd-est-why").is_visible()
    assert pg.inner_text("#pd-est-why") == "Claude's reason: " + REASON
    assert lines(pg, "#pd-est-actions button") == ["Yes", "Pick another"]
    pg.click('#pd-est-actions [data-est-act="confirm"]')
    pg.wait_for_function("document.getElementById('pd-est-line').textContent"
                         " === 'Confirmed by an admin'")
    assert fake.posts == [{"key": "job:26.502", "draft_id": "d-9"}]
    assert pg.locator("#pd-est-why").is_hidden(), "a confirmed estimate needs no reason"
    assert p.errors == []


def test_everyone_reads_the_reason_and_only_an_admin_gets_buttons(open_as):  # noqa: F811
    p, _fake = open_as(MEMBER, data=with_claude())
    pg = p.page
    open_detail(pg, "job:26.502")
    assert pg.locator("#pd-est-why").is_visible()
    assert pg.inner_text("#pd-est-why") == "Claude's reason: " + REASON
    assert pg.locator("#pd-est-actions").is_hidden()
    assert p.errors == []


def test_a_suggestion_without_a_reason_shows_no_reason_line(open_as):  # noqa: F811
    p, _fake = open_as(ADMIN)
    pg = p.page
    open_detail(pg, "job:26.502")
    assert pg.locator("#pd-est-why").is_hidden()
    assert pg.locator("#pva-body tr.pva-note").count() == 0
    assert p.errors == []
