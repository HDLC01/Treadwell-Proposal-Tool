"""Keep unconfirmed values out of matching (#1070, spec #1064 settled question 1; GLOSSARY.md "Unconfirmed
email", "Unconfirmed phone") at the HTTP seam: the real app, a real Postgres, Claude faked at the runner.

An Unconfirmed email or phone counts as EMPTY for every match, so a machine guess never:
    flags a co-worker as a Possible duplicate (Add contact, Details, Use, Add to BD),
    names the person on the Add page's "This phone/email belongs to" (GET /api/bd/contacts/duplicates),
    hides a person on Potential BD Contacts ("already in BD") or names their company (company by email domain),
    becomes the Company email pattern Claude is told for the next co-worker,
    adds a shared phone or email-domain hint on Likely duplicate accounts,
    breaks the Workbook import's contact match or its duplicate index.
Confirmed then runs the Possible duplicate check the way Use does. Free-text search still finds the value.

Each reader is tested twice: with the value unconfirmed (no match) and with the same value confirmed (the
'filled' detail set to 'used', the state Confirmed leaves: it matches), so a test can never pass because the
value was simply not there.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04:
    21 Dana Whitlow (Avery's), Prairie Ridge Builders LLC (10)
    22 Rory Sandell (Blair's), Prairie Ridge Builders, Inc. (11)
    23 Marisa Cole (Avery's), Cottonwood & Sons Paving (12), the only person there
    27 Lena Ortiz (Avery's), 28 Sam Achebe, 29 Ines Varga, Bluestem Logistics (16)
    32 Wes Calder (nobody's), Osage Plains Brewing (18), the only person there
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import pytest

from bd import config as bd_config
from bd import normalize, sent_proposals
from test_bd_find_email import AVERY, CASEY, FakeClaude, ok, tick  # noqa: F401
from test_bd_import_workbook import BD_HEADER, ok_import, upload, users, workbook_bytes  # noqa: F401
from test_bd_unconfirmed_values import confirm_url, filled

DANA, RORY, MARISA, LENA, SAM, WES = 21, 22, 23, 27, 28, 32
NOW = "2026-11-04T10:30:00-06:00"
# Dana's guessed email and found phone: nobody else in the seed has either.
GUESS = "dana.w@quillfield.example.com"
PHONE = "+19135550142"                   # Dana's field reads 913-555-0142 (filled()'s default)


@pytest.fixture
def seeded(bd_seeded, bd_today, monkeypatch):
    monkeypatch.setenv("BD_NOW", NOW)
    bd_today("2026-11-04")
    yield
    monkeypatch.delenv("BD_NOW", raising=False)


def settle(bd_db, did):
    """The value confirmed: the state Confirmed (and a person's Use) leaves behind."""
    bd_db.execute("update bd.found_details set status = 'used' where id = %s", (did,))


@pytest.fixture(params=["unconfirmed", "confirmed"])
def state(request):
    return request.param


def dana_email(bd_db, state):
    """Dana's email is GUESS, unconfirmed or confirmed. True when it should match."""
    did = filled(bd_db, DANA, "email", GUESS)
    if state == "confirmed":
        settle(bd_db, did)
    return state == "confirmed"


def dana_phone(bd_db, state):
    did = filled(bd_db, DANA, "phone", PHONE, source="https://quillfield.example.com/team", found=True)
    if state == "confirmed":
        settle(bd_db, did)
    return state == "confirmed"


def dup_ids(items):
    return [(d["contact_id"], d["reason"]) for d in items]


# ── the Possible duplicate check: the Add page's "belongs to" ────────────────────────────────────
def test_the_add_pages_belongs_to_check_skips_an_unconfirmed_email(seeded, bd_as_user, bd_db, state):
    match = dana_email(bd_db, state)
    items = ok(bd_as_user(AVERY).get("/api/bd/contacts/duplicates?email=" + GUESS.upper()))["items"]
    assert dup_ids(items) == ([(DANA, "Same email")] if match else [])


def test_the_add_pages_belongs_to_check_skips_an_unconfirmed_phone(seeded, bd_as_user, bd_db, state):
    match = dana_phone(bd_db, state)
    items = ok(bd_as_user(AVERY).get("/api/bd/contacts/duplicates?phone=(913)%20555-0142"))["items"]
    assert dup_ids(items) == ([(DANA, "Same phone")] if match else [])


def test_a_contact_with_an_unconfirmed_email_still_matches_on_its_confirmed_phone(seeded, bd_as_user, bd_db):
    """Only the unconfirmed field counts as empty: the rest of the person still matches."""
    filled(bd_db, DANA, "email", GUESS)
    items = ok(bd_as_user(AVERY).get("/api/bd/contacts/duplicates?phone=913-555-0101&email=" + GUESS))["items"]
    assert dup_ids(items) == [(DANA, "Same phone")]


# ── the Possible duplicate check: Add contact, Details, Use, Add to BD ──────────────────────────
def test_add_contact_does_not_flag_a_match_on_an_unconfirmed_value(seeded, bd_as_user, bd_db, state):
    match = dana_email(bd_db, state)
    dana_phone(bd_db, state)
    r = bd_as_user(AVERY).post("/api/bd/contacts", json={
        "company": {"name": "Juniper Hollow Dental"}, "name": "Ari Mendel", "email": GUESS,
        "phone": "913.555.0142"})
    assert r.status_code == 201, r.text
    body = r.json()
    if match:
        assert dup_ids(body["possible_duplicates"]) == [(DANA, "Same email")]
        assert body["contact"]["duplicate_of"]["contact_id"] == DANA
    else:
        assert body["possible_duplicates"] == [] and body["contact"]["duplicate_of"] is None


@pytest.mark.parametrize("kind", ["email", "phone"])
def test_details_does_not_flag_a_match_on_an_unconfirmed_value(seeded, bd_as_user, bd_db, state, kind):
    match = (dana_email if kind == "email" else dana_phone)(bd_db, state)
    typed = {"email": GUESS, "phone": "913 555 0142"}[kind]
    body = ok(bd_as_user(AVERY).patch("/api/bd/contacts/%d" % MARISA, json={kind: typed}))
    reason = "Same email" if kind == "email" else "Same phone"
    assert dup_ids(body["possible_duplicates"]) == ([(DANA, reason)] if match else [])
    assert (body["contact"]["duplicate_of"] or {}).get("contact_id") == (DANA if match else None)


def test_use_does_not_flag_a_match_on_an_unconfirmed_value(seeded, bd_as_user, bd_db, state, monkeypatch):
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)
    match = dana_email(bd_db, state)
    bd_db.execute("update bd.contacts set email = null where id = %s", (WES,))
    run = bd_db.execute("insert into bd.find_runs (contact_id, started_by, state, started_at, finished_at)"
                        " values (%s, %s, 'done', bd_now(), bd_now()) returning id", (WES, AVERY)).fetchone()["id"]
    did = bd_db.execute("insert into bd.found_details (contact_id, run_id, kind, value, found, reason)"
                        " values (%s, %s, 'email', %s, false, 'A guess.') returning id",
                        (WES, run, GUESS)).fetchone()["id"]
    body = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/found-details/%d/use" % (WES, did), json={}))
    assert dup_ids(body["possible_duplicates"]) == ([(DANA, "Same email")] if match else [])
    assert (body["contact"]["duplicate_of"] or {}).get("contact_id") == (DANA if match else None)


# ── Potential BD Contacts ────────────────────────────────────────────────────────────────────────
class _Provider:
    def __init__(self, rows):
        self.rows = rows

    def __call__(self, since=None, project_id=None):
        return {"rows": [dict(r) for r in self.rows], "freshness": "live"}


def _row(email, **kw):
    out = {"project_id": "p-1", "project_name": "Warehouse 2 Sealer", "scope_name": None, "pipeline": "direct",
           "bid": 42800.0, "sent_at": "2026-10-20T15:00:00+00:00", "outcome": "Waiting", "email": email,
           "name": "Pat Doyle", "phone": None}
    out.update(kw)
    return out


@pytest.fixture
def provide(monkeypatch):
    def _set(rows):
        monkeypatch.setattr(sent_proposals, "_PROVIDER", _Provider(rows))
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    return _set


def cards(bd_as_user):
    return {i["email"]: i for i in ok(bd_as_user(AVERY).get("/api/bd/review/candidates"))["items"]}


def test_potential_bd_already_in_bd_ignores_an_unconfirmed_email(seeded, bd_as_user, bd_db, provide, state):
    match = dana_email(bd_db, state)
    provide([_row(GUESS)])
    listed = cards(bd_as_user)
    if match:
        assert GUESS not in listed                       # already in BD: never on the list
    else:
        assert listed[GUESS]["state"] == "to_review" and listed[GUESS]["contact"] is None


def test_potential_bd_already_in_bd_ignores_an_unconfirmed_phone(seeded, bd_as_user, bd_db, provide, state):
    match = dana_phone(bd_db, state)
    provide([_row("pat.doyle@a.example.com", phone="913-555-0142")])
    listed = cards(bd_as_user)
    assert ("pat.doyle@a.example.com" in listed) is not match
    if not match:
        assert listed["pat.doyle@a.example.com"]["state"] == "to_review"


def test_a_person_is_never_in_bd_on_a_contacts_unconfirmed_email_when_someone_else_matched_her_phone(
        seeded, bd_as_user, bd_db, provide):
    """Dana is fetched for Pat's phone (her checked 913-555-0101); her unconfirmed email is Kim's. Only Pat is in
    BD: the unconfirmed email names nobody, even on a row read for another reason."""
    dana_email(bd_db, "unconfirmed")
    provide([_row(GUESS, name="Kim Rowe", project_id="p-2"),
             _row("pat.doyle@a.example.com", phone="913-555-0101")])
    listed = cards(bd_as_user)
    assert "pat.doyle@a.example.com" not in listed
    assert listed[GUESS]["state"] == "to_review" and listed[GUESS]["contact"] is None


def test_potential_bds_company_by_email_domain_ignores_an_unconfirmed_email(seeded, bd_as_user, bd_db, provide,
                                                                             state):
    """Dana's guessed domain, quillfield.example.com, is nobody else's: confirmed, it names her account."""
    match = dana_email(bd_db, state)
    provide([_row("pat.doyle@quillfield.example.com")])
    c = cards(bd_as_user)["pat.doyle@quillfield.example.com"]
    if match:
        assert (c["company"], c["company_source"]) == ("Prairie Ridge Builders LLC", "bd")
    else:
        assert (c["company"], c["company_source"], c["company_note"]) == ("Quillfield", "email", None)


def test_add_to_bd_does_not_flag_a_match_on_an_unconfirmed_phone(seeded, bd_as_user, bd_db, provide):
    """Add to BD runs Add contact's check: the new person's phone is Dana's unconfirmed one. Only the unconfirmed
    case can run here: with Dana's phone confirmed the card is "already in BD" and has no Add to BD. The confirmed
    side of the same create_contact check is test_add_contact_does_not_flag_a_match_on_an_unconfirmed_value's."""
    dana_phone(bd_db, "unconfirmed")
    provide([_row("pat.doyle@juniperhollow.example.com", phone="913-555-0142")])
    r = bd_as_user(AVERY).post("/api/bd/review/candidates/add", json={"email": "pat.doyle@juniperhollow.example.com"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["possible_duplicates"] == [] and body["contact"]["duplicate_of"] is None


# ── the Company email pattern sent to Claude ─────────────────────────────────────────────────────
def test_the_company_email_pattern_leaves_out_an_unconfirmed_email(seeded, bd_as_user, bd_db, state, monkeypatch):
    """Sam's guessed sachebe@bluestemco.example.com is the only address on that domain: unconfirmed, Claude is
    never told the shape (flast@bluestemco.example.com) when it searches for his co-worker Lena."""
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)
    did = filled(bd_db, SAM, "email", "sachebe@bluestemco.example.com")
    if state == "confirmed":
        settle(bd_db, did)
    bd_db.execute("update bd.contacts set email = null where id = %s", (LENA,))
    ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/find-email" % LENA))
    claude = FakeClaude({"results": []})
    tick(claude)
    [call] = claude.calls
    assert ("bluestemco" in call["input"]) is (state == "confirmed"), call["input"]
    assert "first.last@bluestem.example.com (1 co-worker" in call["input"]     # Ines still teaches the shape


# ── Likely duplicate accounts: the shared phone and email-domain hints ───────────────────────────
def _account(bd_db, name):
    return bd_db.execute("insert into bd.companies (name, normalized_name, city) values (%s, %s, 'Lenexa')"
                         " returning id", (name, normalize.normalize_company(name))).fetchone()["id"]


def _person(bd_db, company_id, name, phone=None, email=None):
    return bd_db.execute("insert into bd.contacts (company_id, name, owner_id, phone, email, category)"
                         " values (%s, %s, 1, %s, %s, 'bd') returning id",
                         (company_id, name, phone, email)).fetchone()["id"]


def test_likely_duplicate_accounts_hints_ignore_unconfirmed_values(seeded, bd_as_user, bd_db, state):
    a, b = _account(bd_db, "Bison Flooring"), _account(bd_db, "Bison Flooring LLC")
    _person(bd_db, a, "Rae Lindgren", phone="913-555-0131", email="rae@bisonflooring.example.com")
    tom = _person(bd_db, b, "Tom Ashby")
    de = filled(bd_db, tom, "email", "tom@bisonflooring.example.com")
    dp = filled(bd_db, tom, "phone", "+19135550131", field="913.555.0131")
    if state == "confirmed":
        settle(bd_db, de)
        settle(bd_db, dp)
    items = ok(bd_as_user(CASEY).get("/api/bd/contacts/accounts/duplicates"))["items"]
    [pair] = [p for p in items if (p["a"]["id"], p["b"]["id"]) == (a, b)]
    want = ({"phones": ["+19135550131"], "email_domains": ["bisonflooring.example.com"]} if state == "confirmed"
            else {"phones": [], "email_domains": []})
    assert pair["hints"] == want


# ── the Workbook import ──────────────────────────────────────────────────────────────────────────
def _sheet(*rows):
    return workbook_bytes(bd=[dict({"Owner": "Avery"}, **r) for r in rows], maint=None)


def _contacts(bd_db, name):
    return bd_db.execute("select id, email, phone, duplicate_of, duplicate_reason from bd.contacts where name = %s"
                         " order by id", (name,)).fetchall()


@pytest.mark.parametrize("sheet_email", [None, "nell.ash@harrowmill.example.com"])
def test_a_reimport_matches_the_contact_whose_email_the_nightly_search_filled(users, bd_as_user, bd_db,
                                                                             sheet_email):
    """Imported with no email; the Nightly search fills one. The same row again, with no email or with that
    same address typed in, is that contact: no second contact is made."""
    casey = bd_as_user("casey.moret@example.com")
    first = {"Company Name": "Harrow Mill Supply", "Contact Name": "Nell Ash", "Phone": "913-555-0161"}
    ok_import(upload(casey, _sheet(first), dry_run="false"))
    [nell] = _contacts(bd_db, "Nell Ash")
    filled(bd_db, nell["id"], "email", "nell.ash@harrowmill.example.com")
    again = dict(first, **({"Email": sheet_email} if sheet_email else {}))
    rec = ok_import(upload(casey, _sheet(again), dry_run="false"))
    assert rec["created"] == 0, rec
    assert [c["id"] for c in _contacts(bd_db, "Nell Ash")] == [nell["id"]]


def test_a_reimport_with_a_different_email_than_the_unconfirmed_one_is_a_new_person(users, bd_as_user, bd_db):
    """The unconfirmed email reads as empty, exactly as a blank email does today: a row with another address
    at that company is not matched to the person on an unchecked guess."""
    casey = bd_as_user("casey.moret@example.com")
    first = {"Company Name": "Harrow Mill Supply", "Contact Name": "Nell Ash", "Phone": "913-555-0161"}
    ok_import(upload(casey, _sheet(first), dry_run="false"))
    [nell] = _contacts(bd_db, "Nell Ash")
    filled(bd_db, nell["id"], "email", "nell.ash@harrowmill.example.com")
    blank = {"Company Name": "Harrow Mill Supply", "Contact Name": "Nell Ash", "Email": "n.ash@harrowmill.example.com"}
    rec = ok_import(upload(casey, _sheet(blank), dry_run="false"))
    assert rec["created"] == 1, rec


def test_the_imports_duplicate_index_ignores_unconfirmed_values(users, bd_as_user, bd_db, state):
    """A new person at ANOTHER company whose email and phone are an existing person's: "Same email" only when
    that person's values are confirmed."""
    casey = bd_as_user("casey.moret@example.com")
    ok_import(upload(casey, _sheet({"Company Name": "Harrow Mill Supply", "Contact Name": "Nell Ash"}),
                     dry_run="false"))
    [nell] = _contacts(bd_db, "Nell Ash")
    de = filled(bd_db, nell["id"], "email", "nell.ash@harrowmill.example.com")
    dp = filled(bd_db, nell["id"], "phone", "+19135550161", field="913-555-0161")
    if state == "confirmed":
        settle(bd_db, de)
        settle(bd_db, dp)
    rec = ok_import(upload(casey, _sheet({"Company Name": "Ferrous Yard Co", "Contact Name": "Ole Brand",
                                          "Email": "Nell.Ash@harrowmill.example.com", "Phone": "(913) 555-0161"}),
                           dry_run="false"))
    [ole] = _contacts(bd_db, "Ole Brand")
    if state == "confirmed":
        assert rec["possible_duplicates"] == 1 and (ole["duplicate_of"], ole["duplicate_reason"]) == (
            nell["id"], "Same email")
    else:
        assert rec["possible_duplicates"] == 0 and ole["duplicate_of"] is None


def test_the_imports_duplicate_index_ignores_an_unconfirmed_phone(users, bd_as_user, bd_db):
    casey = bd_as_user("casey.moret@example.com")
    ok_import(upload(casey, _sheet({"Company Name": "Harrow Mill Supply", "Contact Name": "Nell Ash"}),
                     dry_run="false"))
    [nell] = _contacts(bd_db, "Nell Ash")
    filled(bd_db, nell["id"], "phone", "+19135550161", field="913-555-0161")
    rec = ok_import(upload(casey, _sheet({"Company Name": "Ferrous Yard Co", "Contact Name": "Ole Brand",
                                          "Phone": "913.555.0161"}), dry_run="false"))
    assert rec["possible_duplicates"] == 0 and _contacts(bd_db, "Ole Brand")[0]["duplicate_of"] is None


# ── Confirmed runs the Possible duplicate check ──────────────────────────────────────────────────
def test_confirmed_flags_a_possible_duplicate_on_the_email_as_use_does(seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.contacts set email = %s where id = %s", (GUESS.upper(), WES))   # Wes's, checked
    did = filled(bd_db, DANA, "email", GUESS)
    body = ok(bd_as_user(AVERY).post(confirm_url(DANA, did)))
    assert dup_ids(body["possible_duplicates"]) == [(WES, "Same email")]
    assert body["contact"]["duplicate_of"] == {"contact_id": WES, "name": "Wes Calder",
                                               "company": "Osage Plains Brewing", "reason": "Same email"}


def test_confirmed_flags_a_possible_duplicate_on_the_phone(seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.contacts set phone = '(913) 555-0142' where id = %s", (WES,))
    did = filled(bd_db, DANA, "phone", PHONE)
    body = ok(bd_as_user(AVERY).post(confirm_url(DANA, did)))
    assert dup_ids(body["possible_duplicates"]) == [(WES, "Same phone")]
    assert body["contact"]["duplicate_of"]["contact_id"] == WES


def test_confirmed_keeps_a_flag_the_contact_already_has(seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.contacts set email = %s where id = %s", (GUESS, WES))
    bd_db.execute("update bd.contacts set duplicate_of = %s, duplicate_reason = 'Same company name' where id = %s",
                  (RORY, DANA))
    did = filled(bd_db, DANA, "email", GUESS)
    body = ok(bd_as_user(AVERY).post(confirm_url(DANA, did)))
    assert dup_ids(body["possible_duplicates"]) == [(WES, "Same email")]
    assert (body["contact"]["duplicate_of"]["contact_id"], body["contact"]["duplicate_of"]["reason"]) == (
        RORY, "Same company name")


def test_confirmed_with_no_match_sets_no_flag(seeded, bd_as_user, bd_db):
    did = filled(bd_db, DANA, "email", GUESS)
    body = ok(bd_as_user(AVERY).post(confirm_url(DANA, did)))
    assert body["possible_duplicates"] == [] and body["contact"]["duplicate_of"] is None


def test_confirmed_never_matches_another_persons_unconfirmed_value(seeded, bd_as_user, bd_db):
    """Wes holds the same guess, unconfirmed: it is empty for the match, so Dana's Confirmed flags nobody."""
    filled(bd_db, WES, "email", GUESS)
    did = filled(bd_db, DANA, "email", GUESS)
    body = ok(bd_as_user(AVERY).post(confirm_url(DANA, did)))
    assert body["possible_duplicates"] == [] and body["contact"]["duplicate_of"] is None


def test_wrong_remove_runs_no_duplicate_check(seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.contacts set email = %s where id = %s", (GUESS, WES))
    did = filled(bd_db, DANA, "email", GUESS)
    body = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/found-details/%d/remove-value" % (DANA, did)))
    assert "possible_duplicates" not in body and body["contact"]["duplicate_of"] is None


# ── free-text search still finds the value ───────────────────────────────────────────────────────
def test_free_text_search_still_finds_a_contact_by_its_unconfirmed_email_and_phone(seeded, bd_as_user, bd_db):
    filled(bd_db, DANA, "email", GUESS)
    filled(bd_db, DANA, "phone", PHONE)
    avery = bd_as_user(AVERY)
    for q in ("quillfield", "913-555-0142"):
        listed = ok(avery.get("/api/bd/contacts?q=" + q))["items"]
        assert [c["id"] for c in listed] == [DANA], q
        found = ok(avery.get("/api/bd/contacts/search?q=" + q))["items"]
        assert [p["id"] for i in found for p in i["people"]] == [DANA], q
