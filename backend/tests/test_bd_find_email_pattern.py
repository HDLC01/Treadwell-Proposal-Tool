"""Find email's likely email from the company's email pattern (#1000, spec #947 decisions 4 and 5), at the
HTTP seam: the real app, a real Postgres, Claude faked at the runner (test_bd_find_email.py's FakeClaude).

BD accounts have no website or domain field. The only domain the CRM knows is in the emails of the
person's co-workers at the same BD account. The server reads those emails, leaves out the free mail ones
(bd/normalize.py FREE_MAIL_DOMAINS), and tells Claude each company domain and address shape it saw
("first.last@bluestem.example.com"), most common first. Claude builds a likely email from each, and it comes
back as a found detail marked "A guess" (found false). With no co-worker company email, there is no pattern
to pass: Claude may take the domain and pattern from the company's own website, and that is a guess too,
naming that page. A guess with neither a co-worker pattern nor a page behind it is made up, and is dropped.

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


def test_with_no_coworker_pattern_a_guess_that_names_no_page_is_dropped(emails_off, bd_as_user, bd_db):
    """Wes Calder (32) is alone at Osage Plains Brewing (18). Claude can't find the brewery's site and
    makes up a domain: with no co-worker pattern and no page behind it, the server never keeps it. What
    names a page is still kept, and so is a profile link."""
    site = "https://osageplains.example.com/team"
    profile = "https://www.linkedin.com/in/wes-calder-example"
    reply = {"results": [
        guess("wes.calder@osageplainsbrewing.example.com", None, "Brewery domain, first.last."),
        guess("wcalder@osageplainsbrewing.example.com", "", "No page."),
        guess("wes.calder@osageplains.example.com", site, "The team page lists first.last addresses."),
        {"kind": "profile", "value": profile, "source": None, "found": False, "reason": "His profile."},
    ]}
    call, details = claude_input(bd_as_user, WES, reply)
    assert "No co-worker at this company in the CRM has a company email address." in call["input"]
    assert "Never make up an email" in call["prompt"], "the system prompt forbids a made-up email"
    assert [(d["kind"], d["value"], d["source_url"]) for d in details] == [
        ("email", "wes.calder@osageplains.example.com", site),
        ("profile", profile, None),
    ]


def test_with_a_coworker_pattern_a_guess_needs_no_page(emails_off, bd_as_user, bd_db):
    coworker(bd_db, OSAGE, "Gil Moss", "gil.moss@osageplains.example.com")
    _, details = claude_input(bd_as_user, WES, {"results": [guess("wes.calder@osageplains.example.com")]})
    assert [(d["value"], d["source_url"], d["found"]) for d in details] == [
        ("wes.calder@osageplains.example.com", None, False)]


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


# ── the shape of one address, as Claude is told it ───────────────────────────────────────────────
NOT_KNOWN = "an address at osageplains.example.com, shape not known (1 co-worker)"


@pytest.mark.parametrize("name,email,told", [
    ("Sam Achebe", "sam.achebe@osageplains.example.com", "first.last@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "Sam.Achebe+bids@OsagePlains.example.com", "first.last@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "sachebe@osageplains.example.com", "flast@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "s.achebe@osageplains.example.com", "f.last@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "sam@osageplains.example.com", "first@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "achebe@osageplains.example.com", "last@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "samachebe@osageplains.example.com", "firstlast@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "sam_achebe@osageplains.example.com", "first_last@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "sam-achebe@osageplains.example.com", "first-last@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "achebe.sam@osageplains.example.com", "last.first@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "achebes@osageplains.example.com", "lastf@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "sama@osageplains.example.com", "firstl@osageplains.example.com (1 co-worker)"),
    ("Mary Ann Smith", "mary.smith@osageplains.example.com", "first.last@osageplains.example.com (1 co-worker)"),
    ("Dr. Mary-Jo O'Neil Jr.", "maryjo.oneil@osageplains.example.com",
     "first.last@osageplains.example.com (1 co-worker)"),
    ("José Núñez", "jose.nunez@osageplains.example.com", "first.last@osageplains.example.com (1 co-worker)"),
    ("Robert (Bob) Hale", "rhale@osageplains.example.com", "flast@osageplains.example.com (1 co-worker)"),
    ("Sam Achebe", "info@osageplains.example.com", NOT_KNOWN),
    ("D. Whitlow", "dana.whitlow@osageplains.example.com", NOT_KNOWN),  # an initial: first.last or f.last?
    ("Cher", "cher@osageplains.example.com", NOT_KNOWN),                # one name: first or last?
], ids=["first.last", "tag-and-capitals", "flast", "f.last", "first", "last", "firstlast", "first_last",
        "first-last", "last.first", "lastf", "firstl", "middle-name", "title-and-ending", "accents", "nickname",
        "info", "initial", "one-name"])
def test_a_coworkers_address_reaches_claude_as_its_shape_or_shape_not_known(
        emails_off, bd_as_user, bd_db, name, email, told):
    coworker(bd_db, OSAGE, name, email)
    call, _ = claude_input(bd_as_user, WES)
    assert "\n- " + told + "\n" in call["input"], call["input"]
