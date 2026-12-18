"""Keep unconfirmed values out of matching (#1070, spec #1064 settled question 1), in a real Chromium against
the live app on the fixture seed: what a person sees of it.

  * Confirmed runs the Possible duplicate check the way Use does: the toast names the match (as Use's does) and
    the contact page shows the "Possible duplicate of" notice. On the contact page, the Contacts page row and
    This Week's 10.
  * The Add page's "This phone/email belongs to" never names a person on their Unconfirmed value.
The server side of every reader is in tests/test_bd_unconfirmed_matching.py.

Each test writes what the Nightly search leaves behind by SQL (test_bd_e2e_unconfirmed_lists.mark): an
automatic run with no starter and a 'filled' Found detail holding the contact's own email or phone.

The fixture seed, Wed 2026-11-04 (bd/ops/fixture_seed.py):
  21 Dana Whitlow (Avery's), Prairie Ridge Builders LLC (10): 913-555-0101, dana.whitlow@prairieridge.example.com;
     her follow-up 302 is on Avery's week
  33 D. Whitlow (Blair's), Prairie Ridge Builders, Inc. (11): holds Dana's email, checked
  27 Lena Ortiz (Avery's), Bluestem Logistics (16): 913-555-0107, lena.ortiz@bluestem.example.com, nobody else's
  32 Wes Calder (nobody's), Osage Plains Brewing (18): given Dana's phone or email here, checked
  Avery Quill (salesperson), Casey Moret (assistant). Everything is made up.
"""
import os
import pathlib

import pytest

from _bd_browser import DESKTOP, run_sql
from test_bd_e2e_unconfirmed_lists import (AVERY, DANA, DANA_EMAIL, DANA_PHONE, DANA_TASK, PHONE_375, box,  # noqa: F401
                                           contacts, env, expect, mark, open_row, page_as, person, person_line, week)

CASEY = "casey.moret@example.com"
WES, LENA = 32, 27
LENA_PHONE, LENA_EMAIL = "913-555-0107", "lena.ortiz@bluestem.example.com"
DUP_WORDS = "This may be the same person as Wes Calder at Osage Plains Brewing."
# Screenshots for the PR, when SHOTS_DIR is set (never in CI): LOOK at them before shipping.
SHOTS = os.environ.get("SHOTS_DIR")


def shot(pg, name):
    if SHOTS:
        pathlib.Path(SHOTS).mkdir(parents=True, exist_ok=True)
        pg.wait_for_timeout(500)                    # the toast's slide-in done
        pg.screenshot(path=str(pathlib.Path(SHOTS) / (name + ".png")), full_page=False)


def give_wes(url, kind):
    """Wes holds Dana's email or phone as a normal (checked) value."""
    value = DANA_EMAIL.upper() if kind == "email" else "(913) 555-0101"
    run_sql(url, "update contacts set " + kind + " = %s where id = %s", (value, WES))


def contact_page(page_as, cid, email, viewport=DESKTOP):
    open_, _url = page_as
    pg = open_("/bd/contact.html?id=%d" % cid, email, viewport)
    pg.locator("#cd-title").wait_for(timeout=15000)
    if viewport is PHONE_375:
        pg.locator("#cd-details-fold summary").click()
    return pg


def details_sign(pg, label):
    item = pg.locator("#cd-details .cd-kv-item", has=pg.locator("dt", has_text=label))
    return item.locator("button.unc-sign")


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["1280", "375"])
def test_confirmed_on_the_contact_page_names_the_possible_duplicate_and_shows_the_notice(page_as, expect, viewport):
    _open, url = page_as
    give_wes(url, "email")
    mark(url, DANA, "email")
    pg = contact_page(page_as, DANA, AVERY, viewport)
    expect(pg.locator(".cd-dupe")).to_have_count(0)            # the guess flagged nobody while unconfirmed
    details_sign(pg, "Email").click()
    expect(box(pg)).to_be_visible()
    shot(pg, "contact-confirm-box-%d" % viewport["width"])
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(box(pg)).to_have_count(0)
    expect(pg.locator(".toast").last).to_contain_text("Email confirmed. " + DUP_WORDS)
    expect(pg.locator(".cd-dupe")).to_contain_text("Possible duplicate of Wes Calder")
    shot(pg, "contact-confirmed-duplicate-%d" % viewport["width"])


def test_confirmed_with_no_match_says_only_confirmed(page_as, expect):
    _open, url = page_as
    mark(url, LENA, "email")
    pg = contact_page(page_as, LENA, AVERY)
    details_sign(pg, "Email").click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(pg.locator(".toast").last).to_have_text("Email confirmed.")
    expect(pg.locator(".cd-dupe")).to_have_count(0)


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["1280", "375"])
def test_confirmed_on_a_contacts_row_names_the_possible_duplicate(page_as, expect, viewport):
    _open, url = page_as
    give_wes(url, "phone")
    mark(url, DANA, "phone")
    pg = contacts(page_as, AVERY, viewport)
    cell = ".ct-p-phone" if viewport is DESKTOP else ".ct-p-uphone"
    person(pg, DANA).locator(cell + " button.unc-sign").click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(box(pg)).to_have_count(0)
    expect(pg.locator(".toast").last).to_contain_text("Phone confirmed. " + DUP_WORDS)
    shot(pg, "contacts-confirmed-duplicate-%d" % viewport["width"])
    [r] = run_sql(url, "select duplicate_of from contacts where id = %s", (DANA,))
    assert (r["duplicate_of"] if isinstance(r, dict) else r[0]) == WES


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["1280", "375"])
def test_confirmed_on_this_weeks_10_names_the_possible_duplicate(page_as, expect, viewport):
    _open, url = page_as
    give_wes(url, "phone")
    mark(url, DANA, "phone")
    pg = week(page_as, AVERY, viewport)
    open_row(pg, DANA_TASK)
    line = person_line(pg, DANA_TASK, DANA)
    # Wide: the phone after the title, on the name's line. A phone: a line of its own under the name.
    line.locator((".wk-p-sub" if viewport is DESKTOP else ".wk-p-uphone") + " button.unc-sign").click()
    box(pg).get_by_role("button", name="Confirmed").click()
    expect(box(pg)).to_have_count(0)
    expect(pg.locator(".toast").last).to_contain_text("Phone confirmed. " + DUP_WORDS)
    # The focus goes back to Dana's line, never lost to the page under the toast.
    assert pg.evaluate("() => !!document.activeElement.closest('[data-task=\"%d\"] [data-person=\"%d\"]')"
                       % (DANA_TASK, DANA))
    shot(pg, "week-confirmed-duplicate-%d" % viewport["width"])


def test_details_and_confirmed_name_a_company_ending_in_a_full_stop_the_same_way(page_as, expect):
    """Saved in Details, Use and Confirmed share one sentence: "Prairie Ridge Builders, Inc." ends it with its
    own full stop, never two."""
    _open, url = page_as
    run_sql(url, "update contacts set phone = '913-555-0177' where id = 33")     # D. Whitlow, ..., Inc.
    pg = contact_page(page_as, LENA, AVERY)
    pg.locator('#cd-details [data-act="edit"]').click()
    sheet = pg.locator("#cd-edit-sheet")
    sheet.locator("#cd-f-phone").fill("913-555-0177")
    sheet.locator('[data-act="edit-save"]').click()
    expect(pg.locator(".toast").last).to_have_text(
        "Saved. This may be the same person as D. Whitlow at Prairie Ridge Builders, Inc.")


# ── the Add page's "This phone/email belongs to" ──────────────────────────────────────────────────
def checked(pg, key, leave_to):
    """Leave the Phone or Email box and wait for its "belongs to" check to answer."""
    with pg.expect_response(lambda r: "/api/bd/contacts/duplicates?" + key + "=" in r.url):
        pg.locator(leave_to).focus()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE_375], ids=["1280", "375"])
def test_the_add_page_never_says_an_unconfirmed_value_belongs_to_someone(page_as, expect, viewport):
    open_, url = page_as
    mark(url, LENA, "phone", "email")
    pg = open_("/bd/add.html", CASEY, viewport)
    pg.locator("#add-form").wait_for(timeout=15000)
    pg.fill("#add-company", "Juniper Hollow Dental")
    pg.fill("#add-name", "Ari Mendel")
    pg.fill("#add-phone", LENA_PHONE)
    checked(pg, "phone", "#add-email")
    pg.fill("#add-email", LENA_EMAIL)
    checked(pg, "email", "#add-name")
    expect(pg.locator("#add-phone-match")).to_have_count(0)
    expect(pg.locator("#add-email-match")).to_have_count(0)
    shot(pg, "add-no-belongs-to-%d" % viewport["width"])

    # Confirmed, the same value names her at once.
    run_sql(url, "update found_details set status = 'used' where contact_id = %s", (LENA,))
    pg.fill("#add-phone", "913.555.0107")
    checked(pg, "phone", "#add-email")
    expect(pg.locator("#add-phone-match")).to_contain_text("This phone belongs to Lena Ortiz.")
