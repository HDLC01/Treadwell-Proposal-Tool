"""Find email's likely email from the company's email pattern (#1000, spec #947 decisions 4 and 5), at the
HTTP seam: the real app, a real Postgres, Claude faked at the runner (test_bd_find_email.py's FakeClaude).

BD accounts have no website or domain field. The only domain the CRM knows is in the emails of the
person's co-workers at the same BD account. The server reads those emails, leaves out the free mail ones
(bd/normalize.py FREE_MAIL_DOMAINS), and tells Claude each company domain and address shape it saw
("first.last@bluestem.example.com"), most common first. Claude builds a likely email from each, and it comes
back as a found detail marked "A guess" (found false). With no co-worker company email, there is no pattern
to pass: Claude may take the domain and pattern from the company's own website, and that is a guess too.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04:
    27 Lena Ortiz (Avery's), Bluestem Logistics (16): her email taken off here. Her co-workers at
       Bluestem: 28 Sam Achebe sam.achebe@bluestem.example.com, 29 Ines Varga ines.varga@bluestem.example.com
    23 Marisa Cole (Avery's), Cottonwood & Sons Paving (12): her email taken off; nobody else is at
       account 12. 24 Theo Banks theo@cottonwoodpaving.example.com is at a DIFFERENT account (13,
       Cottonwood Sons Paving Co.), the look-alike the account pairs offer to merge.
    32 Wes Calder (nobody's), Osage Plains Brewing (18): email taken off; nobody else is at account 18.
Everything is made up: example.com addresses.
"""
from __future__ import annotations

import pytest

from bd import find_email
from test_bd_find_email import AVERY, MARISA, FakeClaude, ok, on, tick, url  # noqa: F401

LENA, WES = 27, 32
BLUESTEM, COTTONWOOD, OSAGE = 16, 12, 18


@pytest.fixture
def emails_off(on, bd_db):
    bd_db.execute("update bd.contacts set email = null where id in (%s, %s)", (LENA, WES))


def coworker(bd_db, company_id, name, email, archived=False):
    return bd_db.execute(
        "insert into bd.contacts (company_id, name, email, category, owner_id, archived_at)"
        " values (%s, %s, %s, 'bd', 1, case when %s then bd_now() end) returning id",
        (company_id, name, email, archived)).fetchone()["id"]


def claude_input(bd_as_user, cid, reply=None):
    """Start a search for the contact, let the worker run it, and return (what Claude was given, the
    found details the contact now shows)."""
    ok(bd_as_user(AVERY).post(url(cid)))
    claude = FakeClaude(reply or {"results": []})
    tick(claude)
    [call] = claude.calls
    return call, ok(bd_as_user(AVERY).get(url(cid)))["find_email"]["details"]


def guess(value, source=None, reason="Built from the company's address pattern."):
    return {"kind": "email", "value": value, "source": source, "found": False, "reason": reason}


# ── the pattern that reaches Claude ──────────────────────────────────────────────────────────────
def test_coworkers_company_emails_reach_claude_as_a_domain_and_shape_and_free_mail_is_ignored(
        emails_off, bd_as_user, bd_db):
    coworker(bd_db, BLUESTEM, "Jo Free", "jo.free@gmail.com")
    coworker(bd_db, BLUESTEM, "Kim Lark", "KimLark@Yahoo.com")
    coworker(bd_db, BLUESTEM, "Rae Comcast", "rcomcast@comcast.net")
    call, _ = claude_input(bd_as_user, LENA)
    text = call["input"]
    assert "first.last@bluestem.example.com (2 co-workers)" in text, text
    for free in ("gmail.com", "yahoo.com", "comcast.net", "firstlast", "flast"):
        assert free not in text.lower(), free
    # The pattern goes to Claude, not the co-workers' own addresses or names.
    for private in ("sam.achebe", "ines.varga", "Sam Achebe", "Jo Free"):
        assert private not in text, private


def test_two_shapes_or_domains_reach_claude_most_common_first_and_two_guesses_come_back_in_that_order(
        emails_off, bd_as_user, bd_db):
    coworker(bd_db, BLUESTEM, "Pat Rowe", "prowe@bluestem.example.com")
    coworker(bd_db, BLUESTEM, "Quinn Hale", "quinn@bluestemlogistics.example.com")
    reply = {"results": [guess("lena.ortiz@bluestem.example.com"), guess("lortiz@bluestem.example.com"),
                         guess("lena@bluestemlogistics.example.com")]}
    call, details = claude_input(bd_as_user, LENA, reply)
    text = call["input"]
    lines = ["first.last@bluestem.example.com (2 co-workers)", "flast@bluestem.example.com (1 co-worker)",
             "first@bluestemlogistics.example.com (1 co-worker)"]
    at = [text.find(line) for line in lines]
    assert -1 not in at and at == sorted(at), text
    assert "one likely email" in text and "each" in text, text

    assert [(d["kind"], d["value"], d["found"], d["source_url"]) for d in details] == [
        ("email", "lena.ortiz@bluestem.example.com", False, None),
        ("email", "lortiz@bluestem.example.com", False, None),
        ("email", "lena@bluestemlogistics.example.com", False, None),
    ]


def test_a_shape_two_coworkers_share_beats_one_the_first_coworker_used(emails_off, bd_as_user, bd_db):
    """Most common first, whatever order the co-workers were added in: Sam Achebe (28), added first,
    keeps first.last; Ines Varga (29) and Pat Rowe, added after him, both write flast."""
    bd_db.execute("update bd.contacts set email = 'ivarga@bluestem.example.com' where id = 29")
    coworker(bd_db, BLUESTEM, "Pat Rowe", "prowe@bluestem.example.com")
    call, _ = claude_input(bd_as_user, LENA)
    text = call["input"]
    assert text.find("flast@bluestem.example.com (2 co-workers)") < text.find(
        "first.last@bluestem.example.com (1 co-worker)"), text


def test_an_account_with_no_company_email_sends_no_pattern_and_a_guess_from_the_website_is_stored_as_a_guess(
        on, bd_as_user, bd_db):
    coworker(bd_db, COTTONWOOD, "Jo Free", "jo.free@gmail.com")
    coworker(bd_db, COTTONWOOD, "No Email", None)
    site = "https://cottonwoodpaving.example.com/contact"
    reply = {"results": [guess("marisa.cole@cottonwoodpaving.example.com", site,
                               "The contact page lists first.last addresses.")]}
    call, details = claude_input(bd_as_user, MARISA, reply)
    text = call["input"]
    assert "@" not in text, text
    assert "No co-worker at this company in the CRM has a company email address." in text, text
    assert "company's own website" in text, text
    assert "own website" in call["prompt"], "the system prompt allows a guess from the company's website"

    [d] = details
    assert (d["kind"], d["value"], d["source_url"], d["found"]) == (
        "email", "marisa.cole@cottonwoodpaving.example.com", site, False)


def test_coworkers_at_a_different_account_never_shape_the_guess(on, bd_as_user, bd_db):
    """Theo Banks (24) is at Cottonwood Sons Paving Co. (13), the look-alike of Marisa's account (12)."""
    bd_db.execute("update bd.contacts set email = 'theo.banks@cottonwoodpaving.example.com' where id = 24")
    coworker(bd_db, 13, "Uma Pike", "uma.pike@cottonwoodpaving.example.com")
    call, _ = claude_input(bd_as_user, MARISA)
    assert "cottonwoodpaving" not in call["input"], call["input"]
    assert "No co-worker at this company in the CRM has a company email address." in call["input"]


def test_a_company_domain_whose_shape_is_not_known_still_reaches_claude(emails_off, bd_as_user, bd_db):
    coworker(bd_db, OSAGE, "Gina Rourke", "office@osageplains.example.com")
    call, _ = claude_input(bd_as_user, WES)
    assert "an address at osageplains.example.com, shape not known (1 co-worker)" in call["input"], call["input"]


def test_an_archived_coworker_still_shows_how_the_company_writes_addresses(emails_off, bd_as_user, bd_db):
    coworker(bd_db, OSAGE, "Gil Moss", "gil.moss@osageplains.example.com", archived=True)
    call, _ = claude_input(bd_as_user, WES)
    assert "first.last@osageplains.example.com (1 co-worker)" in call["input"], call["input"]


def test_a_contact_missing_only_a_phone_gets_no_email_pattern(on, bd_as_user, bd_db):
    bd_db.execute("update bd.contacts set phone = null where id = %s", (LENA,))
    call, _ = claude_input(bd_as_user, LENA)
    assert "bluestem.example.com" not in call["input"] and "co-worker" not in call["input"], call["input"]


# ── the shape of one address ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("name,email,shape", [
    ("Sam Achebe", "sam.achebe@x.example.com", "first.last"),
    ("Sam Achebe", "Sam.Achebe+bids@X.example.com", "first.last"),
    ("Sam Achebe", "sachebe@x.example.com", "flast"),
    ("Sam Achebe", "s.achebe@x.example.com", "f.last"),
    ("Sam Achebe", "sam@x.example.com", "first"),
    ("Sam Achebe", "achebe@x.example.com", "last"),
    ("Sam Achebe", "samachebe@x.example.com", "firstlast"),
    ("Sam Achebe", "sam_achebe@x.example.com", "first_last"),
    ("Sam Achebe", "sam-achebe@x.example.com", "first-last"),
    ("Sam Achebe", "achebe.sam@x.example.com", "last.first"),
    ("Sam Achebe", "achebes@x.example.com", "lastf"),
    ("Sam Achebe", "sama@x.example.com", "firstl"),
    ("Mary Ann Smith", "mary.smith@x.example.com", "first.last"),
    ("Dr. Mary-Jo O'Neil Jr.", "maryjo.oneil@x.example.com", "first.last"),
    ("José Núñez", "jose.nunez@x.example.com", "first.last"),
    ("Robert (Bob) Hale", "rhale@x.example.com", "flast"),
    ("Sam Achebe", "info@x.example.com", None),
    ("D. Whitlow", "dana.whitlow@x.example.com", None),      # an initial only: first.last and f.last look alike
    ("Cher", "cher@x.example.com", None),                    # one name: first and last look alike
])
def test_the_address_shape_of_a_coworkers_email(name, email, shape):
    assert find_email.email_shape(name, email) == shape
