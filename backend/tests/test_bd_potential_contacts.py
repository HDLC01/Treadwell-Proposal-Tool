"""Potential BD Contacts (#1024, spec #1022) at the HTTP seam: the real app, a real Postgres, the proposal
side faked at the provider BD holds (bd/sent_proposals.py).

    GET /api/bd/review/candidates     any BD role: one item per person (lower-cased email), the people the
                                      tool sent a proposal to in the last 90 days who are not in BD yet

main.py hands BD the sent-proposal people provider at startup; here the test hands it a fake through the
same hook (sent_proposals.set_provider), so what BD does with the rows is all that is tested: grouping by
person, the 90-day cut (BD makes it too, whatever the provider sends), the skip list, matching on email
then phone, the card's company and its "already in BD" note (#1025), and the freshness word.
tests/test_sent_proposal_people.py tests the real provider.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04, so the window opens on Thu 2026-08-06, Central.
    21 Dana Whitlow, dana.whitlow@prairieridge.example.com, 913-555-0101 (BD)
    27 Lena Ortiz, lena.ortiz@bluestem.example.com, 913-555-0107 (BD)
    30 Hal Brecken, hal@kawvalley.example.com, 785-555-0110 (Maintenance)
    32 Wes Calder, wes@osageplains.example.com, 913-555-0112 (archived here)
    BD logins: avery.quill@ (salesperson) ... gale.ward@ (salesperson, sign-in turned off)
    Accounts: 10 Prairie Ridge Builders LLC, 11 Prairie Ridge Builders, Inc. (one person each on
    prairieridge.example.com), 14 Cedar Creek Concrete and 15 Cedar Crest Concrete (one person each on
    cedarcreek.example.com), 16 Bluestem Logistics (three on bluestem.example.com), 17 Kaw Valley Cold
    Storage (Maintenance), 18 Osage Plains Brewing (its one person archived here)
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import datetime as dt
import logging

import pytest

from bd import db, normalize, sent_proposals

URL = "/api/bd/review/candidates"
TODAY = dt.date(2026, 11, 4)
WINDOW_OPENS = dt.date(2026, 8, 6)          # 90 days before the seed's Wednesday


def row(email, sent_at="2026-10-20T15:00:00+00:00", **kw):
    """One provider row: one (proposal, person)."""
    out = {"project_id": kw.pop("project_id", "p-" + str(sent_at)[:10]), "project_name": "Warehouse 2 Sealer",
           "scope_name": None, "pipeline": "direct", "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting",
           "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


class FakeProvider:
    """What main.py registers, faked: answers its rows and freshness word, records each call. It makes no
    date cut of its own, so the cut BD makes is the one being tested. `held` records, per call, whether
    this thread held a BD request slot (and so possibly a pooled connection) while the proposal side was
    read."""

    def __init__(self, rows=(), freshness="live", raises=None):
        self.rows, self.freshness, self.raises, self.calls, self.held = list(rows), freshness, raises, [], []

    def __call__(self, since=None, project_id=None):
        self.calls.append({"since": since, "project_id": project_id})
        self.held.append(getattr(db._slot_state, "depth", 0))
        if self.raises:
            raise self.raises
        return {"rows": [dict(r) for r in self.rows], "freshness": self.freshness}


@pytest.fixture
def provide(monkeypatch):
    """provide(rows, freshness=...) registers a fake provider for this test (None registers nothing)."""
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)

    def _set(rows=(), **kw):
        fake = FakeProvider(rows, **kw)
        monkeypatch.setattr(sent_proposals, "_PROVIDER", fake)
        return fake
    return _set


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def people(body):
    return [i["email"] for i in body["items"]]


def listed(bd_as_user, who="salesperson"):
    return ok(bd_as_user(who).get(URL))


# ── one card per person ───────────────────────────────────────────────────────────────────────────
def test_two_proposals_to_one_email_make_one_card_with_two_lines_newest_first(bd_seeded, bd_as_user, provide):
    provide([
        row("Mia.Thornton@Switchgrass.example.com", "2026-09-02T15:00:00+00:00", project_id="p-old",
            project_name="Shop Floor", pipeline="gc", bid=18450.0, outcome="Lost", name="Mia Thornton"),
        row("  mia.thornton@switchgrass.example.com ", "2026-10-16T14:30:00+00:00", project_id="p-new",
            project_name="Warehouse 2 Sealer", scope_name="Office", outcome="Won", phone="816-555-0182"),
    ])
    body = listed(bd_as_user)
    assert body["total"] == 1 and body["freshness"] == "live" and body["since"] == "2026-08-06"
    [mia] = body["items"]
    assert mia == {
        "email": "mia.thornton@switchgrass.example.com", "name": "Mia Thornton", "phone": "816-555-0182",
        "company": "Switchgrass", "company_source": "email", "company_note": None,
        "state": "to_review", "added_by": None, "set_aside_by": None, "decided_at": None, "contact": None,
        "archived_account": None, "archived_contact": None, "account_kind": None, "account_name": None,
        "added_as": None,
        "proposals": [
            {"project_id": "p-new", "project_name": "Warehouse 2 Sealer", "scope_name": "Office", "pipeline": "direct",
             "bid": 42800.0, "sent_at": "2026-10-16T09:30:00-05:00", "outcome": "Won"},
            {"project_id": "p-old", "project_name": "Shop Floor", "scope_name": None, "pipeline": "gc",
             "bid": 18450.0, "sent_at": "2026-09-02T10:00:00-05:00", "outcome": "Lost"},
        ],
    }


def test_people_come_newest_proposal_first(bd_seeded, bd_as_user, provide):
    provide([row("ann@a.example.com", "2026-09-01T15:00:00+00:00"),
             row("bo@b.example.com", "2026-10-30T15:00:00+00:00"),
             row("ann@a.example.com", "2026-08-20T15:00:00+00:00", project_id="p-ann-2"),
             row("cy@c.example.com", "2026-10-01T15:00:00+00:00")])
    assert people(listed(bd_as_user)) == ["bo@b.example.com", "cy@c.example.com", "ann@a.example.com"]


def test_the_name_and_phone_come_from_the_newest_line_that_has_them(bd_seeded, bd_as_user, provide):
    provide([row("ann@a.example.com", "2026-10-30T15:00:00+00:00", project_id="p3"),
             row("ann@a.example.com", "2026-10-01T15:00:00+00:00", project_id="p2", name="Ann Ruiz", phone="913-555-0170"),
             row("ann@a.example.com", "2026-09-01T15:00:00+00:00", project_id="p1", name="Annie", phone="913-555-0171")])
    [ann] = listed(bd_as_user)["items"]
    assert (ann["name"], ann["phone"]) == ("Ann Ruiz", "913-555-0170")
    assert [p["project_id"] for p in ann["proposals"]] == ["p3", "p2", "p1"]


def test_a_row_with_no_usable_email_is_not_a_person(bd_seeded, bd_as_user, provide):
    provide([row(None), row(""), row("   "), row("not-an-address"), row("ann@a.example.com")])
    assert people(listed(bd_as_user)) == ["ann@a.example.com"]


@pytest.mark.parametrize("email", [
    "Mia <noreply@procore.com>",            # a display name: its "domain" would be "procore.com>"
    "mia thornton@a.example.com",
    "ann@a.example.com, bo@b.example.com",
    "ann@a.example.com;bo@b.example.com",
    "<ann@a.example.com>",
])
def test_a_display_string_or_a_list_is_not_an_address(bd_seeded, bd_as_user, provide, email):
    provide([row(email), row("cy@c.example.com", project_id="p-cy")])
    assert people(listed(bd_as_user)) == ["cy@c.example.com"]


def test_one_proposal_sent_to_one_person_twice_is_one_line(bd_seeded, bd_as_user, provide):
    provide([row("Ann@A.example.com", project_id="p1", name="Ann Ruiz"),
             row("ann@a.example.com", project_id="p1"),
             row("ann@a.example.com", "2026-09-01T15:00:00+00:00", project_id="p2")])
    [ann] = listed(bd_as_user)["items"]
    assert [p["project_id"] for p in ann["proposals"]] == ["p1", "p2"]


def test_the_proposal_side_is_read_with_no_bd_connection_held(bd_seeded, bd_as_user, provide):
    """A slow portal must not hold one of BD's few pooled connections (or request slots) while it
    answers: every other BD page would queue behind it."""
    fake = provide([row("ann@a.example.com")])
    assert people(listed(bd_as_user)) == ["ann@a.example.com"]
    assert fake.held == [0]


# ── the 90 days, in Central time ──────────────────────────────────────────────────────────────────
def test_sent_91_days_ago_is_left_out_and_89_days_ago_is_in(bd_seeded, bd_as_user, provide):
    fake = provide([
        # Wed Aug 5, 10 PM CDT: 91 days before Wed Nov 4 in Central, though it is Aug 6 in UTC
        row("ninety.one@a.example.com", "2026-08-06T03:00:00+00:00"),
        # Thu Aug 6, 12:00 AM CDT: the window's first moment (90 days)
        row("ninety@a.example.com", "2026-08-06T05:00:00+00:00"),
        row("eighty.nine@a.example.com", "2026-08-07T15:00:00+00:00"),
        row("no.date@a.example.com", None),
        row("bad.date@a.example.com", "last Tuesday"),
    ])
    body = listed(bd_as_user)
    assert people(body) == ["eighty.nine@a.example.com", "ninety@a.example.com"]
    assert fake.calls == [{"since": WINDOW_OPENS, "project_id": None}], "BD asks the provider for 90 days"


def test_since_moves_the_window_and_must_be_a_date(bd_seeded, bd_as_user, provide):
    fake = provide([row("old@a.example.com", "2026-07-01T15:00:00+00:00"),
                    row("new@a.example.com", "2026-10-01T15:00:00+00:00")])
    body = ok(bd_as_user("salesperson").get(URL + "?since=2026-06-30"))
    assert people(body) == ["new@a.example.com", "old@a.example.com"] and body["since"] == "2026-06-30"
    assert fake.calls[-1]["since"] == dt.date(2026, 6, 30)
    for bad in ("2026-13-01", "yesterday", "2026-6-30", " 2026-06-30"):
        r = bd_as_user("salesperson").get(URL, params={"since": bad})
        assert r.status_code == 400, (bad, r.text)
        assert r.json()["fields"] == {"since": "Use a date (YYYY-MM-DD)."}


# ── already in BD: email, then phone; any category, archived, merged ──────────────────────────────
def test_a_person_whose_email_is_a_bd_contacts_is_not_listed(bd_seeded, bd_as_user, provide):
    provide([row(" DANA.Whitlow@PrairieRidge.example.com "), row("ann@a.example.com")])
    assert people(listed(bd_as_user)) == ["ann@a.example.com"]


def test_a_person_with_no_email_match_but_a_phone_match_is_not_listed(bd_seeded, bd_as_user, provide):
    provide([row("lena.personal@a.example.com", phone="(913) 555-0107"),      # Lena Ortiz's phone
             row("ann@a.example.com", phone="913-555-0199")])
    assert people(listed(bd_as_user)) == ["ann@a.example.com"]


def test_a_phone_on_an_older_line_still_matches(bd_seeded, bd_as_user, provide):
    provide([row("lena.personal@a.example.com", "2026-10-30T15:00:00+00:00", project_id="p2"),
             row("lena.personal@a.example.com", "2026-09-01T15:00:00+00:00", project_id="p1", phone="+1 913 555 0107")])
    assert people(listed(bd_as_user)) == []


def test_a_maintenance_contact_still_counts_as_in_bd(bd_seeded, bd_as_user, provide):
    provide([row("hal@kawvalley.example.com"),                      # Hal Brecken, a Maintenance contact
             row("someone@a.example.com", phone="785-555-0111"),    # Nora's phone (Maintenance)
             row("ann@a.example.com")])
    assert people(listed(bd_as_user)) == ["ann@a.example.com"]


def test_a_contact_at_an_archived_account_is_listed_marked_not_in_bd(bd_seeded, bd_db, bd_as_user, provide):
    """#1029 (spec decision 1): a BD contact at an Archived account still shows, marked; the rest of the
    rule is tests/test_bd_potential_archived.py's."""
    bd_db.execute("update companies set archived_at = bd_now() where id = 18")    # Osage Plains, Wes Calder's (#1017)
    provide([row("wes@osageplains.example.com", "2026-10-21T15:00:00+00:00"), row("ann@a.example.com")])
    body = listed(bd_as_user)
    assert people(body) == ["wes@osageplains.example.com", "ann@a.example.com"]
    assert card(body, "wes@osageplains.example.com") == (
        "Osage Plains Brewing", "bd", "Osage Plains Brewing is archived in BD")


def test_a_contact_at_a_merged_away_account_still_counts_as_in_bd(bd_seeded, bd_db, bd_as_user, provide):
    co = bd_db.execute("insert into companies (name, normalized_name, merged_into, merged_at, merged_by)"
                       " values ('Old Prairie Ridge', 'old prairie ridge', 10, bd_now(), 5) returning id").fetchone()["id"]
    bd_db.execute("insert into contacts (company_id, name, email, phone) values (%s, 'Kit Moss', 'kit@oldpr.example.com',"
                  " '913-555-0177')", (co,))
    provide([row("kit@oldpr.example.com"), row("kit.other@a.example.com", phone="913.555.0177"),
             row("ann@a.example.com")])
    assert people(listed(bd_as_user)) == ["ann@a.example.com"]


# ── the skip list (spec decision 7) ──────────────────────────────────────────────────────────────
SKIPPED = [
    "team@buildingconnected.com", "bids@isqft.com", "no-reply@constructconnect.com", "projects@planhub.com",
    "invites@smartbidnet.com", "mail@procore.com", "Updates@APP.Procore.com",
    "kyle@wetreadwell.com", "estimating@WeTreadwell.com",
    "noreply@realco.example.com", "no-reply@realco.example.com", "donotreply@realco.example.com",
    "do-not-reply@realco.example.com", "mailer-daemon@realco.example.com", "notifications@realco.example.com",
    "notification@realco.example.com", "NoReply+bids@realco.example.com",
    "avery.quill@example.com", "Gale.Ward@example.com",              # BD logins (Gale's sign-in is turned off)
]


@pytest.mark.parametrize("email", SKIPPED)
def test_a_relay_no_reply_treadwell_or_login_address_is_left_out(bd_seeded, bd_as_user, provide, email):
    provide([row(email), row("ann@a.example.com")])
    assert people(listed(bd_as_user)) == ["ann@a.example.com"]


@pytest.mark.parametrize("email", ["estimating@realco.example.com", "bids@realco.example.com",
                                   "noreply.person@realco.example.com", "pat@buildingconnected.com.example.com",
                                   "pat@notprocore.com"])
def test_a_shared_mailbox_at_a_real_company_is_kept(bd_seeded, bd_as_user, provide, email):
    provide([row(email)])
    assert people(listed(bd_as_user)) == [email]


def test_the_tools_sign_in_domain_is_left_out_too(bd_seeded, bd_as_user, provide, monkeypatch):
    import supabase_client

    monkeypatch.setattr(supabase_client, "ALLOWED_DOMAIN", "treadwell-staff.example.com")
    provide([row("rj@treadwell-staff.example.com"), row("ann@a.example.com"),
             row("pat@crew.treadwell-staff.example.com", "2026-09-01T15:00:00+00:00")])
    # exactly the sign-in domain: the browser suites sign in on example.com and list x.example.com people
    assert people(listed(bd_as_user)) == ["ann@a.example.com", "pat@crew.treadwell-staff.example.com"]


# ── the company (#1025): a BD account by the email's domain, else a name from it, else blank ─────
def card(body, email):
    [p] = [i for i in body["items"] if i["email"] == email]
    return p["company"], p["company_source"], p["company_note"]


def merge(bd_as_user, loser, into, name_from):
    r = bd_as_user("admin").post("/api/bd/contacts/accounts/%d/merge" % loser, json={"into": into, "name_from": name_from})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("email, company", [
    ("jo.park@bluestem.example.com", "Bluestem Logistics"),          # three people there: the domain's account
    ("Kit.Ross@BlueStem.example.com", "Bluestem Logistics"),         # case ignored
    ("rae@kawvalley.example.com", "Kaw Valley Cold Storage"),       # a Maintenance account is a BD account too
    ("tom@osageplains.example.com", "Osage Plains Brewing"),        # an Archived account: still its people
    ("bea@cedarcreek.example.com", "Cedar Creek Concrete"),         # two accounts, one person each: the older
])
def test_a_bd_account_whose_people_share_the_email_domain_is_the_company(bd_seeded, bd_db, bd_as_user, provide,
                                                                          email, company):
    bd_db.execute("update companies set archived_at = bd_now() where id = 18")     # Osage Plains (#1017)
    provide([row(email)])
    # an Archived account says so (#1029, spec decision 1)
    words = " is archived in BD" if company == "Osage Plains Brewing" else " is already in BD"
    assert card(listed(bd_as_user), email.lower()) == (company, "bd", company + words)


def test_the_account_with_more_people_on_the_domain_wins(bd_seeded, bd_db, bd_as_user, provide):
    bd_db.execute("insert into contacts (company_id, name, email) values (15, 'Ida Moss', 'ida@cedarcreek.example.com')")
    provide([row("bea@cedarcreek.example.com")])
    assert card(listed(bd_as_user), "bea@cedarcreek.example.com")[:2] == ("Cedar Crest Concrete", "bd")


def test_people_at_a_merged_away_account_lead_to_the_account_it_was_merged_into(bd_seeded, bd_db, bd_as_user,
                                                                               provide):
    co = bd_db.execute("insert into companies (name, normalized_name, merged_into, merged_at, merged_by)"
                       " values ('Old Prairie Ridge', 'old prairie ridge', 10, bd_now(), 5) returning id").fetchone()["id"]
    bd_db.execute("insert into contacts (company_id, name, email) values (%s, 'Kit Moss', 'kit@oldpr.example.com')", (co,))
    provide([row("jo@oldpr.example.com")])
    assert card(listed(bd_as_user), "jo@oldpr.example.com") == (
        "Prairie Ridge Builders LLC", "bd", "Prairie Ridge Builders LLC is already in BD")


@pytest.mark.parametrize("email, company", [
    ("mia@switchgrass.example.com", "Switchgrass"),
    ("pat@acmebuilders.com", "Acme Builders"),
    ("pat@mail.acmebuilders.com", "Acme Builders"),
    ("pat@kc-concrete-contractors.com", "KC Concrete Contractors"),
    ("pat@a1concrete.net", "A1 Concrete"),
    ("pat@harborfloors.co.uk", "Harbor Floors"),
    ("pat@olatheschools.org", "Olathe Schools"),
    ("pat@concrete.com", "Concrete"),
    ("pat@kcbuilders.com", "KC Builders"),                      # initials in front of a tail word
    ("pat@olathe.k12.ks.us", "Olathe"),                         # a K-12 district: the district's name
    # a tail word inside a real word is not split off
    ("pat@velocityconstruction.com", "Velocity Construction"),
    ("pat@simplicitydesign.com", "Simplicity Design"),
    ("pat@electricity.com", "Electricity"),
    ("pat@occidental.com", "Occidental"),
    ("pat@redesign.com", "Redesign"),
    ("pat@mainc.com", "Mainc"),
])
def test_with_no_bd_people_on_the_domain_the_company_is_a_name_made_from_it(bd_seeded, bd_as_user, provide,
                                                                             email, company):
    provide([row(email)])
    assert card(listed(bd_as_user), email) == (company, "email", None)


@pytest.mark.parametrize("email", ["ann@a.example.com", "ann@example.com", "ann@example.org"])
def test_a_domain_that_makes_no_name_leaves_the_company_blank(bd_seeded, bd_as_user, provide, email):
    provide([row(email)])
    assert card(listed(bd_as_user), email) == (None, "none", None)


FREE_MAIL = ["gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "live.com", "icloud.com", "aol.com", "msn.com",
             "comcast.net", "att.net", "sbcglobal.net"]           # spec decision 7


@pytest.mark.parametrize("domain", FREE_MAIL)
def test_free_mail_never_guesses_and_a_direct_jobs_project_name_is_never_the_company(bd_seeded, bd_db, bd_as_user,
                                                                                    provide, domain):
    # a BD person on the same free domain, and a Direct project named like a BD account: neither is used
    bd_db.execute("insert into contacts (company_id, name, email) values (14, 'Priya Home', %s)", ("priya.n@" + domain,))
    email = "sam.owner@" + domain
    provide([row(email.upper(), pipeline="direct", project_name="Cedar Creek Concrete", name="Sam Owner"),
             row(email, "2026-09-01T15:00:00+00:00", project_id="p-2", pipeline="direct",
                 project_name="Smith Residence Garage")])
    assert card(listed(bd_as_user), email) == (None, "none", None)


# Free mail beyond decision 7's list: KS/MO internet providers' addresses (a homeowner's on a Direct job)
# and the big providers in other countries. One BD person on such a domain must not make it a company.
OTHER_FREE_MAIL = ["centurytel.net", "sunflower.com", "mo.rr.com", "twc.com", "prodigy.net", "tds.net",
                   "gmail.co.uk", "yahoo.co.uk", "hotmail.co.uk", "outlook.de", "live.ca", "aol.co.uk"]


@pytest.mark.parametrize("domain", OTHER_FREE_MAIL)
def test_an_internet_providers_mail_and_free_mail_abroad_never_guess_either(bd_seeded, bd_db, bd_as_user, provide,
                                                                          domain):
    bd_db.execute("insert into contacts (company_id, name, email) values (14, 'Priya Home', %s)", ("priya.n@" + domain,))
    provide([row("sam.owner@" + domain)])
    assert card(listed(bd_as_user), "sam.owner@" + domain) == (None, "none", None)


def test_a_bd_email_stored_with_a_trailing_tab_still_counts_on_its_domain(bd_seeded, bd_db, bd_as_user, provide):
    bd_db.execute("insert into contacts (company_id, name, email) values (16, 'Ida Moss', %s)",
                  ("ida@bluestemfreight.example.com\t",))
    provide([row("jo@bluestemfreight.example.com")])
    assert card(listed(bd_as_user), "jo@bluestemfreight.example.com")[:2] == ("Bluestem Logistics", "bd")


def joins(bd_db, bd_as_user, company):
    """The BD account Add contact puts a person at, given the card's company by name (as #1027's Add to BD
    will send it); and no new account is made. The card's company must lead to the account its note
    names, never to a duplicate (spec story 32)."""
    before = bd_db.execute("select count(*) as n from companies").fetchone()["n"]
    r = bd_as_user("admin").post("/api/bd/contacts", json={"name": "Nell Brandt", "company": {"name": company}})
    assert r.status_code == 201, r.text
    assert bd_db.execute("select count(*) as n from companies").fetchone()["n"] == before, "a new account was made"
    return r.json()["contact"]["company"]["name"]


@pytest.mark.parametrize("email, bd_name, account", [
    # the email's name, cleaned as Likely duplicate accounts cleans names, is a BD account's: the card
    # shows that account, as BD spells it, so Add joins it rather than making "Switchgrass"
    ("mia@switchgrass.example.com", "Switch Grass Co.", "Switch Grass Co."),
    ("pat@cedarcrestconcrete.example.com", None, "Cedar Crest Concrete"),
    ("pat@tallgrass-const.example.com", "Tallgrass Construction, LLC", "Tallgrass Construction, LLC"),
])
def test_a_name_from_the_email_that_is_a_bd_accounts_cleaned_name_is_that_account(bd_seeded, bd_db, bd_as_user,
                                                                                 provide, email, bd_name, account):
    if bd_name:
        bd_db.execute("insert into companies (name, normalized_name) values (%s, %s)",
                      (bd_name, normalize.normalize_company(bd_name)))
    provide([row(email)])
    assert card(listed(bd_as_user), email) == (account, "bd", account + " is already in BD")
    assert joins(bd_db, bd_as_user, account) == account


def test_two_accounts_with_one_cleaned_name_the_one_spelled_the_same_is_named(bd_seeded, bd_db, bd_as_user, provide):
    for name in ("Acme Bldrs", "Acme Builders"):          # the older one spelled short, the newer in full
        bd_db.execute("insert into companies (name, normalized_name) values (%s, %s)",
                      (name, normalize.normalize_company(name)))
    provide([row("pat@acmebuilders.com")])
    assert card(listed(bd_as_user), "pat@acmebuilders.com") == ("Acme Builders", "bd", "Acme Builders is already in BD")
    assert joins(bd_db, bd_as_user, "Acme Builders") == "Acme Builders"


def test_a_merged_away_accounts_name_says_the_account_it_was_merged_into(bd_seeded, bd_db, bd_as_user, provide):
    merge(bd_as_user, 15, 14, name_from=14)              # Cedar Crest Concrete merged into Cedar Creek Concrete
    provide([row("pat@cedarcrestconcrete.example.com")])
    assert card(listed(bd_as_user), "pat@cedarcrestconcrete.example.com") == (
        "Cedar Creek Concrete", "bd", "Cedar Creek Concrete is already in BD")
    assert joins(bd_db, bd_as_user, "Cedar Creek Concrete") == "Cedar Creek Concrete"


def test_a_name_a_merge_renamed_away_still_leads_to_the_account(bd_seeded, bd_db, bd_as_user, provide):
    merge(bd_as_user, 14, 15, name_from=14)              # 15 survives, renamed "Cedar Creek Concrete"
    provide([row("pat@cedarcrestconcrete.example.com")])
    assert card(listed(bd_as_user), "pat@cedarcrestconcrete.example.com") == (
        "Cedar Creek Concrete", "bd", "Cedar Creek Concrete is already in BD")
    assert joins(bd_db, bd_as_user, "Cedar Creek Concrete") == "Cedar Creek Concrete"


def test_an_undone_merge_leaves_no_trail(bd_seeded, bd_db, bd_as_user, provide):
    # 14 survives the merge renamed "Cedar Crest Concrete"; Undo puts its name back, and a later rename by
    # hand frees "Cedar Creek Concrete": a stale trail would still lead that name to 14
    r = bd_as_user("admin").post("/api/bd/contacts/accounts/15/merge", json={"into": 14, "name_from": 15})
    assert r.status_code == 200, r.text
    undo = bd_as_user("admin").post("/api/bd/contacts/accounts/merges/%s/undo" % r.json()["merge"]["id"], json={})
    assert undo.status_code == 200, undo.text
    assert bd_as_user("admin").patch("/api/bd/companies/14", json={"name": "Cedar Creek Group"}).status_code == 200
    provide([row("pat@cedarcreekconcrete.example.com")])
    assert card(listed(bd_as_user), "pat@cedarcreekconcrete.example.com") == ("Cedarcreek Concrete", "email", None)


def test_a_merge_of_a_merge_leads_to_the_last_account(bd_seeded, bd_db, bd_as_user, provide):
    merge(bd_as_user, 15, 14, name_from=14)
    merge(bd_as_user, 14, 16, name_from=16)              # Cedar Creek, with Cedar Crest in it, into Bluestem
    provide([row("pat@cedarcrestconcrete.example.com")])
    assert card(listed(bd_as_user), "pat@cedarcrestconcrete.example.com") == (
        "Bluestem Logistics", "bd", "Bluestem Logistics is already in BD")
    assert joins(bd_db, bd_as_user, "Bluestem Logistics") == "Bluestem Logistics"


def test_a_company_bd_has_never_seen_has_no_note(bd_seeded, bd_as_user, provide):
    provide([row("mia@switchgrass.example.com")])
    assert card(listed(bd_as_user), "mia@switchgrass.example.com")[2] is None


# ── tabs ──────────────────────────────────────────────────────────────────────────────────────────
def test_state_picks_a_tab_and_all_is_the_default(bd_seeded, bd_as_user, provide):
    provide([row("ann@a.example.com")])
    me = bd_as_user("salesperson")
    assert people(ok(me.get(URL))) == ["ann@a.example.com"]
    assert people(ok(me.get(URL + "?state=all"))) == ["ann@a.example.com"]
    assert people(ok(me.get(URL + "?state=to_review"))) == ["ann@a.example.com"]
    for decided in ("added", "not_a_bd_contact"):
        body = ok(me.get(URL + "?state=" + decided))
        assert body["items"] == [] and body["total"] == 0
    r = me.get(URL + "?state=ignored")
    assert r.status_code == 400
    assert r.json()["fields"] == {"state": "Use to_review, added, not_a_bd_contact or all."}


# ── every BD role reads it ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("role", ["salesperson", "assistant", "manager", "admin", "super_admin"])
def test_every_bd_role_reads_the_list(bd_seeded, bd_as_user, provide, role):
    provide([row("ann@a.example.com")])
    assert people(listed(bd_as_user, role)) == ["ann@a.example.com"]


def test_no_bd_login_is_refused_as_today(bd_seeded, bd_client, provide):
    from _bd_conftest import bd_token_headers

    fake = provide([row("ann@a.example.com")])
    r = bd_client.get(URL, headers=bd_token_headers("stranger@example.com"))
    assert r.status_code == 403 and r.json()["message"] == "You don't have a BD role. Ask a BD admin to add you."
    assert fake.calls == [], "nobody's people are read for a stranger"


# ── stale and offline ─────────────────────────────────────────────────────────────────────────────
def test_a_stale_provider_still_lists_and_says_so(bd_seeded, bd_as_user, provide):
    provide([row("ann@a.example.com")], freshness="stale")
    body = listed(bd_as_user)
    assert body["freshness"] == "stale" and people(body) == ["ann@a.example.com"]


@pytest.mark.parametrize("how", ["offline", "raises", "nothing registered"])
def test_an_offline_provider_lists_no_one_and_says_so(bd_seeded, bd_as_user, provide, how):
    if how == "offline":
        provide([], freshness="offline")
    elif how == "raises":
        provide([row("ann@a.example.com")], raises=RuntimeError("portal down for ann@a.example.com"))
    body = listed(bd_as_user)
    assert body["freshness"] == "offline" and body["items"] == [] and body["total"] == 0


# ── nothing about a person reaches a log ──────────────────────────────────────────────────────────
def test_a_list_logs_no_email_or_phone(bd_seeded, bd_as_user, provide, caplog):
    emails = ["mia.thornton@switchgrass.example.com", "ann@a.example.com", "dana.whitlow@prairieridge.example.com",
              "team@buildingconnected.com", "avery.quill@example.com"]
    phones = ["816-555-0182", "913-555-0107", "8165550182", "+18165550182", "9135550107"]
    caplog.set_level(logging.DEBUG)
    provide([row(emails[0], phone=phones[0], name="Mia Thornton"), row(emails[1]), row(emails[2]),
             row(emails[3]), row(emails[4]), row("lena.personal@a.example.com", phone=phones[1]),
             row("jo.park@bluestem.example.com"), row("pat@cedarcrestconcrete.example.com")])
    listed(bd_as_user)
    provide([row(emails[0], phone=phones[0])], freshness="stale")
    listed(bd_as_user)
    provide([row(emails[0], phone=phones[0])], raises=ValueError("bad row " + emails[0] + " " + phones[0]))
    listed(bd_as_user)
    text = "\n".join(r.getMessage() for r in caplog.records).lower()
    assert caplog.records, "the list logs its counts"
    for secret in emails + phones + ["mia thornton", "switchgrass", "jo.park", "bluestem", "cedar"]:
        assert secret.lower() not in text, secret
