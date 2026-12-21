"""Potential BD Contacts 9/9 (#1031, spec #1022): Add to BD on a sent project's drawer, at the BD API seam.

The drawer on Direct Projects and GC Projects opens a pop-up listing everyone a sent proposal went to, with
their BD state, and calls the SAME BD routes the Potential BD Contacts page calls:

    GET  /api/bd/review/candidates?project_id=<id>   any BD role: that one proposal's people, in the
                                                     portal's order, the 90-day window ignored (decided 8),
                                                     people already in BD and skipped addresses included,
                                                     each marked (`state` in_bd | not_a_person)
    POST /api/bd/review/candidates/add | set-aside | move-back | edit
                                                     with `project_id` in the body: the person may be on a
                                                     proposal older than the window

So an add from the drawer is one shared record: the page's Added tab shows it, Added by the same person.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04, so the window opens on Thu 2026-08-06, Central.
BD logins: 1 Avery Quill (salesperson), 3 Casey Moret (assistant), 4 Devon Hale (manager), 5 Emery Stoll
(admin). 21 Dana Whitlow is dana.whitlow@prairieridge.example.com; 27 Lena Ortiz's phone is 913-555-0107.
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import logging

import pytest

from bd import bizdate, db, sent_proposals

LIST = "/api/bd/review/candidates"
EDIT = LIST + "/edit"
ADD = LIST + "/add"
SET_ASIDE = LIST + "/set-aside"
MOVE_BACK = LIST + "/move-back"
NOT_ON_LIST = "That person is not on the review list."
ALREADY_ADDED = "Already added to BD."

OLD = "00000000-0000-4000-8000-000000000910"      # sent 2026-03-02: far outside the 90 days
NEW = "00000000-0000-4000-8000-000000000911"      # sent 2026-10-20: inside them
OLD_SENT = "2026-03-02T15:00:00+00:00"

MIA = "mia.thornton@switchgrass.example.com"
ELI = "eli.marchetti@brightwater.example.com"
JO = "jo.park@bluestem.example.com"
DANA = "dana.whitlow@prairieridge.example.com"     # a BD contact (21) by email
LENA2 = "lena.home@example.net"                    # a BD contact (27, Lena Ortiz) by phone
RELAY = "bids@buildingconnected.com"               # a bid platform's mailbox: never a person
NOREPLY = "no-reply@switchgrass.example.com"
AVERY, CASEY, EMERY = 1, 3, 5


def row(email, project_id=OLD, sent_at=OLD_SENT, **kw):
    out = {"project_id": project_id, "project_name": "Old Mill Retrofit", "scope_name": None,
           "pipeline": "gc", "bid": 61200.0, "sent_at": sent_at, "outcome": "Lost",
           "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


# The OLD proposal's recipients, in the portal's order (the primary first).
OLD_ROWS = [
    row(MIA, name="Mia Thornton", phone="816-555-0182", company="Switchgrass Holdings", is_contact=True),
    row(DANA),
    row(RELAY),
    row(ELI),
    row(LENA2, phone="913-555-0107"),
    row(NOREPLY),
    row(JO),
]
NEW_ROWS = [
    row(JO, project_id=NEW, sent_at="2026-10-20T15:00:00+00:00", project_name="Dock Floor", pipeline="direct",
        outcome="Waiting", name="Jo Park", phone="913-555-0150"),
]
ROWS = OLD_ROWS + NEW_ROWS


class FakeProvider:
    """The proposal side as main.py's provider answers it: `since` cuts by the latest send (that day's
    start in Central), `project_id` picks one proposal and ignores `since`."""

    def __init__(self, rows=(), freshness="live"):
        self.rows, self.freshness, self.calls, self.held = list(rows), freshness, [], []

    def __call__(self, since=None, project_id=None):
        self.held.append(getattr(db._slot_state, "depth", 0))
        self.calls.append({"since": since, "project_id": project_id})
        if project_id is not None:
            rows = [r for r in self.rows if r["project_id"] == project_id]
        elif since is not None:
            cut = bizdate.central_midnight(since)
            rows = [r for r in self.rows if bizdate.parse_ts(r["sent_at"]) >= cut]
        else:
            rows = list(self.rows)
        return {"rows": [dict(r) for r in rows], "freshness": self.freshness}


@pytest.fixture
def provide(monkeypatch):
    def _set(rows=ROWS, **kw):
        fake = FakeProvider(rows, **kw)
        monkeypatch.setattr(sent_proposals, "_PROVIDER", fake)
        return fake
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    return _set


def ok(r, status=200):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def refused(r, status, words):
    assert r.status_code == status, r.text
    assert r.json()["message"] == words, r.text


def drawer(bd_as_user, project_id=OLD, who="salesperson", extra=""):
    return ok(bd_as_user(who).get(LIST + "?project_id=" + project_id + extra))


def page(bd_as_user, who="salesperson", state=None):
    return ok(bd_as_user(who).get(LIST + ("?state=" + state if state else "")))


def on_page(bd_as_user, email, who="salesperson"):
    hits = [i for i in page(bd_as_user, who)["items"] if i["email"] == email]
    return hits[0] if hits else None


def states(body):
    return [(i["email"], i["state"]) for i in body["items"]]


def stored(bd_db, email):
    return bd_db.execute("select * from bd.potential_contacts where email = %s", (email,)).fetchone()


# ── the list for one project ──────────────────────────────────────────────────────────────────────
def test_the_drawer_list_is_one_projects_people_in_the_portals_order_each_marked(bd_seeded, bd_as_user, provide):
    """Criterion 1: one project id, the 90 days ignored, people in BD and skipped addresses included and
    marked; in the portal's order (the primary first), not newest first."""
    provide()
    body = drawer(bd_as_user)
    assert states(body) == [(MIA, "to_review"), (DANA, "in_bd"), (RELAY, "not_a_person"), (ELI, "to_review"),
                            (LENA2, "in_bd"), (NOREPLY, "not_a_person"), (JO, "to_review")]
    assert body["total"] == 7 and body["freshness"] == "live" and body["project_id"] == OLD
    assert body["since"] is None, "one project: no window"
    by = {i["email"]: i for i in body["items"]}
    assert by[DANA]["contact"] == {"id": 21, "name": "Dana Whitlow"}, "In BD links to the BD contact"
    assert by[LENA2]["contact"] == {"id": 27, "name": "Lena Ortiz"}, "matched on the phone"
    assert (by[MIA]["name"], by[MIA]["company"], by[MIA]["company_source"]) == (
        "Mia Thornton", "Switchgrass Holdings", "intake")
    assert [p["project_id"] for p in by[MIA]["proposals"]] == [OLD]
    for skipped in (RELAY, NOREPLY):
        item = by[skipped]
        assert (item["company"], item["phone"], item["contact"], item["proposals"]) == (None, None, None, []), skipped


def test_the_drawers_people_are_not_on_the_page_when_their_proposal_is_older_than_the_window(
        bd_seeded, bd_as_user, provide):
    provide()
    assert [i["email"] for i in page(bd_as_user)["items"]] == [JO], "the page keeps its 90 days"
    assert len(drawer(bd_as_user)["items"]) == 7, "the drawer works on a project of any age (decided 8)"


def test_since_and_state_are_ignored_for_one_project(bd_seeded, bd_as_user, provide):
    provide()
    full = states(drawer(bd_as_user))
    assert states(drawer(bd_as_user, extra="&since=2026-11-01&state=added")) == full


def test_the_project_id_rides_the_query_string_and_never_an_email(bd_seeded, bd_as_user, provide):
    fake = provide()
    drawer(bd_as_user)
    assert {"since": None, "project_id": OLD} in fake.calls, "the provider is asked for that one proposal"
    assert fake.held and set(fake.held) == {0}, "the proposal side is read with no BD connection held"


@pytest.mark.parametrize("bad", ["", " ", "a/b", "x" * 101, "p 1", "mia@x.example.com"])
def test_a_project_id_that_is_not_one_is_400(bd_seeded, bd_as_user, provide, bad):
    provide()
    r = bd_as_user("salesperson").get(LIST, params={"project_id": bad})
    assert r.status_code == 400, r.text
    assert r.json()["fields"] == {"project_id": "Use a project id."}


def test_a_project_the_provider_does_not_know_lists_nobody(bd_seeded, bd_as_user, provide):
    """A Test, trashed or unknown project: the provider leaves it out, so the pop-up lists nobody."""
    provide()
    body = drawer(bd_as_user, "00000000-0000-4000-8000-000000000999")
    assert (body["items"], body["total"], body["freshness"]) == ([], 0, "live")


def test_offline_lists_nobody_and_says_so(bd_seeded, bd_as_user, provide):
    provide([], freshness="offline")
    body = drawer(bd_as_user)
    assert (body["items"], body["freshness"]) == ([], "offline")


def test_an_old_project_whose_own_read_is_offline_says_offline(bd_seeded, bd_as_user, monkeypatch):
    """The 90-day read answers, but the separate read for a project older than the window does not: the
    pop-up must say the list can't be reached, not "nobody to list". Two reads give the worse word."""

    class Split(FakeProvider):
        def __call__(self, since=None, project_id=None):
            got = super().__call__(since=since, project_id=project_id)
            return {"rows": [], "freshness": "offline"} if project_id is not None else got

    monkeypatch.setattr(sent_proposals, "_PROVIDER", Split(ROWS))
    body = drawer(bd_as_user)
    assert (body["items"], body["freshness"]) == ([], "offline")


def test_an_in_bd_row_carries_nothing_the_pop_up_does_not_show(bd_seeded, bd_as_user, provide):
    """Any BD role (a manager too) reads the drawer's list: a person already in BD comes back with the BD
    contact it links to and no phone, company guess or proposals, the way a Not a person row does."""
    provide()
    by = {i["email"]: i for i in drawer(bd_as_user, who="manager")["items"]}
    for email in (DANA, LENA2):
        item = by[email]
        assert item["state"] == "in_bd" and item["contact"]["id"], email
        assert (item["phone"], item["company"], item["company_note"], item["proposals"]) == (None, None, None, []), \
            email


def test_decided_people_show_their_decision_on_the_drawer(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(bd_as_user("salesperson").post(ADD, json={"email": MIA, "project_id": OLD}), 201)
    ok(bd_as_user("assistant").post(SET_ASIDE, json={"email": ELI, "project_id": OLD}))
    by = {i["email"]: i for i in drawer(bd_as_user)["items"]}
    assert (by[MIA]["state"], by[MIA]["added_by"]) == ("added", {"id": AVERY, "name": "Avery Quill"})
    assert by[MIA]["contact"]["id"] == stored(bd_db, MIA)["contact_id"]
    assert (by[ELI]["state"], by[ELI]["set_aside_by"]) == ("not_a_bd_contact", {"id": CASEY, "name": "Casey Moret"})
    assert states(drawer(bd_as_user))[1:3] == [(DANA, "in_bd"), (RELAY, "not_a_person")], "order kept"


def test_a_person_set_aside_who_becomes_a_bd_contact_reads_in_bd(bd_seeded, bd_as_user, provide):
    provide()
    ok(bd_as_user("salesperson").post(SET_ASIDE, json={"email": ELI, "project_id": OLD}))
    made = ok(bd_as_user("salesperson").post("/api/bd/contacts", json={
        "name": "Eli Marchetti", "email": ELI, "company": {"name": "Brightwater"}}), 201)
    eli = [i for i in drawer(bd_as_user)["items"] if i["email"] == ELI][0]
    assert (eli["state"], eli["contact"]["id"]) == ("in_bd", made["contact"]["id"])


@pytest.mark.parametrize("who", ["salesperson", "assistant", "manager", "admin"])
def test_every_bd_role_reads_the_drawer_list(bd_seeded, bd_as_user, provide, who):
    provide()
    assert len(drawer(bd_as_user, who=who)["items"]) == 7


def test_no_bd_login_is_refused(bd_seeded, bd_client, provide):
    from _bd_conftest import bd_token_headers

    provide()
    r = bd_client.get(LIST + "?project_id=" + OLD, headers=bd_token_headers("stranger@example.com"))
    assert r.status_code == 403


# ── the same routes, from the drawer ──────────────────────────────────────────────────────────────
def test_an_add_from_the_drawer_shows_on_the_page_as_added_by_the_same_person(bd_seeded, bd_db, bd_as_user,
                                                                                 provide):
    """Criterion 4: one shared record. Mia is only on a proposal older than the window: the drawer's add
    names the project, and the page's Added tab shows her, Added by whoever pressed it."""
    provide()
    refused(bd_as_user("salesperson").post(ADD, json={"email": MIA}), 404, NOT_ON_LIST)
    body = ok(bd_as_user("salesperson").post(ADD, json={"email": MIA, "project_id": OLD}), 201)
    assert body["item"]["state"] == "added" and body["contact"]["lead_source"] == "Proposal"
    assert body["contact"]["last_quote_date"] == "2026-03-02", "the person's latest send"
    assert body["contact"]["company"]["name"] == "Switchgrass Holdings"
    detail = bd_db.execute("select detail from bd.events where contact_id = %s order by id",
                           (body["contact"]["id"],)).fetchall()
    assert any("Added from a proposal: Old Mill Retrofit" == (d["detail"] or "") for d in detail)
    added = page(bd_as_user, state="added")["items"]
    assert [(i["email"], i["added_by"], i["contact"]["id"]) for i in added] == [
        (MIA, {"id": AVERY, "name": "Avery Quill"}, body["contact"]["id"])]
    assert [p["project_id"] for p in added[0]["proposals"]] == [OLD], "read from the snapshot the add saved"
    refused(bd_as_user("salesperson").post(ADD, json={"email": MIA, "project_id": OLD}), 409, ALREADY_ADDED)


def test_an_assistants_add_from_the_drawer_is_added_by_the_assistant(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    body = ok(bd_as_user("assistant").post(ADD, json={"email": MIA, "project_id": OLD, "owner_id": AVERY}), 201)
    assert body["contact"]["owner"]["id"] == AVERY
    assert on_page(bd_as_user, MIA)["added_by"] == {"id": CASEY, "name": "Casey Moret"}


def test_the_drawer_takes_the_persons_newer_proposals_too(bd_seeded, bd_as_user, provide):
    """Jo is on the old proposal and on one inside the window: the drawer's card and the add read both,
    so last quote date is the latest send and the page and the drawer agree."""
    provide()
    jo = [i for i in drawer(bd_as_user)["items"] if i["email"] == JO][0]
    assert (jo["name"], [p["project_id"] for p in jo["proposals"]]) == ("Jo Park", [NEW, OLD])
    body = ok(bd_as_user("salesperson").post(ADD, json={"email": JO, "project_id": OLD}), 201)
    assert body["contact"]["last_quote_date"] == "2026-10-20"


def test_a_correction_set_aside_and_move_back_work_from_the_drawer(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    refused(bd_as_user("salesperson").post(EDIT, json={"email": ELI, "name": "Eli Marchetti"}), 404, NOT_ON_LIST)
    item = ok(bd_as_user("salesperson").post(EDIT, json={"email": ELI, "project_id": OLD, "name": "Eli Marchetti",
                                                         "company": "Brightwater"}))["item"]
    assert (item["name"], item["company"], item["company_source"]) == ("Eli Marchetti", "Brightwater", "typed")
    ok(bd_as_user("salesperson").post(SET_ASIDE, json={"email": ELI, "project_id": OLD}))
    assert stored(bd_db, ELI)["state"] == "not_a_bd_contact"
    assert on_page(bd_as_user, ELI)["state"] == "not_a_bd_contact", "the page's Not added tab shows it"
    back = ok(bd_as_user("salesperson").post(MOVE_BACK, json={"email": ELI, "project_id": OLD}))
    assert back["item"]["state"] == "to_review" and back["item"]["name"] == "Eli Marchetti"
    assert back["listed"] is False, "listed is the page's To review, whose 90 days the old proposal is outside"
    assert [i["state"] for i in drawer(bd_as_user)["items"] if i["email"] == ELI] == ["to_review"]


def test_move_back_reads_the_window_once_so_midnight_cannot_split_it(bd_seeded, bd_as_user, provide,
                                                                     monkeypatch):
    """listed is "on the page's To review now", judged against the same 90 days the person's lines were
    read for: a Move back that straddles Central midnight must not read the window twice."""
    from bd import potential_contacts

    provide()
    ok(bd_as_user("salesperson").post(SET_ASIDE, json={"email": JO}))
    first = potential_contacts.default_since()
    later = bizdate.add_days(bizdate.parse_ts("2026-10-20T15:00:00+00:00").date(), 1)
    asked = []

    def ticking():
        asked.append(1)
        return first if len(asked) == 1 else later        # the day after Jo's only recent send
    monkeypatch.setattr(potential_contacts, "default_since", ticking)
    back = ok(bd_as_user("salesperson").post(MOVE_BACK, json={"email": JO}))
    assert back["listed"] is True, "Jo's proposal is inside the window this Move back read"


def test_a_skipped_or_in_bd_person_cannot_be_added_from_the_drawer(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    for email in (RELAY, NOREPLY, DANA, LENA2):
        refused(bd_as_user("salesperson").post(ADD, json={"email": email, "project_id": OLD}), 404, NOT_ON_LIST)
        assert stored(bd_db, email) is None, email


@pytest.mark.parametrize("route", [ADD, SET_ASIDE, MOVE_BACK, EDIT])
@pytest.mark.parametrize("bad", ["", "a/b", 7, ["x"], "x" * 101])
def test_a_bad_project_id_in_a_body_is_400(bd_seeded, bd_as_user, provide, route, bad):
    provide()
    r = bd_as_user("salesperson").post(route, json={"email": MIA, "project_id": bad, "name": "Mia"})
    assert r.status_code == 400, r.text
    assert r.json()["fields"] == {"project_id": "Use a project id."}


def test_a_manager_cannot_add_from_the_drawer(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    assert bd_as_user("manager").post(ADD, json={"email": MIA, "project_id": OLD}).status_code == 403
    assert stored(bd_db, MIA) is None


def test_the_drawer_logs_no_email_phone_name_company_or_project(bd_seeded, bd_as_user, provide, caplog):
    caplog.set_level(logging.DEBUG)
    provide()
    drawer(bd_as_user)
    ok(bd_as_user("salesperson").post(ADD, json={"email": MIA, "project_id": OLD}), 201)
    ok(bd_as_user("salesperson").post(SET_ASIDE, json={"email": ELI, "project_id": OLD}))
    provide([], freshness="offline")
    drawer(bd_as_user)
    text = "\n".join(r.getMessage() for r in caplog.records).lower()
    for secret in (MIA, ELI, JO, DANA, LENA2, RELAY, "816-555-0182", "913-555-0107", "thornton", "switchgrass",
                   "old mill retrofit", "dock floor"):
        assert secret.lower() not in text, secret
