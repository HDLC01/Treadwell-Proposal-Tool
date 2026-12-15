"""Potential BD Contacts 6/9 (#1028, spec #1022): Not a BD contact sets a person aside for good, and Move back
returns them. At the HTTP seam: the real app, a real Postgres, the proposal side faked at the provider BD holds
(bd/sent_proposals.py), as tests/test_bd_potential_add.py does.

    POST /api/bd/review/candidates/set-aside    salesperson, assistant, admin. Body {email}
    POST /api/bd/review/candidates/move-back    the same roles. Body {email}

Not a BD contact is sticky: a later proposal to the same person does not bring them back to To review. The
Not added card says who set them aside and when, and shows their newest proposals (live, or the snapshot
the set-aside saved when the proposal side is down). Move back puts them on To review with what was typed
on their card kept. A set-aside person who becomes a BD contact another way drops off Not added.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04, so the window opens on Thu 2026-08-06, Central.
BD logins: 1 Avery Quill (salesperson), 3 Casey Moret (assistant), 4 Devon Hale (manager), 5 Emery Stoll
(admin), 6 Frankie Oduya (super admin). Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import logging

import pytest

from bd import db, sent_proposals
from bd.routers import pending

LIST = "/api/bd/review/candidates"
EDIT = LIST + "/edit"
ADD = LIST + "/add"
SET_ASIDE = LIST + "/set-aside"
MOVE_BACK = LIST + "/move-back"
NOT_ON_LIST = "That person is not on the review list."
ALREADY_SET_ASIDE = "Already marked as not a BD contact."
ALREADY_ADDED = "Already added to BD."
ALREADY_ON_TO_REVIEW = "That person is already on To review."
MIA = "mia.thornton@switchgrass.example.com"
ELI = "eli.marchetti@brightwater.example.com"
ANN = "ann.roe@kawriver.example.com"
AVERY, CASEY, EMERY, FRANKIE = 1, 3, 5, 6


def row(email, sent_at="2026-10-20T15:00:00+00:00", **kw):
    out = {"project_id": kw.pop("project_id", "p-" + str(sent_at)[:10]), "project_name": "Warehouse 2 Sealer",
           "scope_name": None, "pipeline": "direct", "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting",
           "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    row(MIA, "2026-09-02T15:00:00+00:00", project_id="p-2", project_name="Shop Floor", name="Mia Thornton"),
    row(MIA, "2026-10-16T15:00:00+00:00", project_id="p-1", project_name="Warehouse 2 Sealer", name="Mia Thornton",
        phone="816-555-0182", outcome="Won"),
    row(ELI, "2026-10-30T15:00:00+00:00", project_id="p-3", pipeline="gc", name="Eli Marchetti",
        project_name="Tasting Room Floor"),
    row(ANN, "2026-10-01T15:00:00+00:00", project_id="p-4", project_name="Clinic Lobby"),
]
# A new proposal to Mia, sent after she was set aside (still inside the 90 days).
LATER = row(MIA, "2026-11-03T15:00:00+00:00", project_id="p-10", project_name="Cold Storage Floor",
            name="Mia Thornton", phone="816-555-0182")


class FakeProvider:
    def __init__(self, rows=(), freshness="live"):
        self.rows, self.freshness, self.held = list(rows), freshness, []

    def __call__(self, since=None, project_id=None):
        self.held.append(getattr(db._slot_state, "depth", 0))
        return {"rows": [dict(r) for r in self.rows], "freshness": self.freshness}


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


def set_aside(bd_as_user, email, who="salesperson"):
    return bd_as_user(who).post(SET_ASIDE, json={"email": email})


def move_back(bd_as_user, email, who="salesperson"):
    return bd_as_user(who).post(MOVE_BACK, json={"email": email})


def listing(bd_as_user, who="salesperson", state=None):
    return ok(bd_as_user(who).get(LIST + ("?state=" + state if state else "")))


def emails(bd_as_user, state, who="salesperson"):
    return [i["email"] for i in listing(bd_as_user, who, state)["items"]]


def card(bd_as_user, email, who="salesperson"):
    items = [i for i in listing(bd_as_user, who)["items"] if i["email"] == email]
    return items[0] if items else None


def stored(bd_db, email):
    return bd_db.execute("select * from bd.potential_contacts where email = %s", (email,)).fetchone()


# ── the route is built ────────────────────────────────────────────────────────────────────────────
def test_the_set_aside_placeholder_is_gone_and_both_routes_are_documented():
    from _bd_routes import documented

    assert not [p for _m, p, *_ in pending.PENDING_ROUTES if "review/candidates" in p], "built: off the list"
    docs = documented()
    assert ("POST", SET_ASIDE) in docs and ("POST", MOVE_BACK) in docs
    assert ("POST", LIST + "/{id}/ignore") not in docs


# ── Not a BD contact ──────────────────────────────────────────────────────────────────────────────
def test_not_a_bd_contact_moves_the_card_to_not_added_with_who_and_when(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    body = ok(set_aside(bd_as_user, "  Mia.Thornton@Switchgrass.example.com "))
    item = body["item"]
    assert (item["email"], item["state"], item["set_aside_by"], item["added_by"], item["contact"]) == (
        MIA, "not_a_bd_contact", {"id": AVERY, "name": "Avery Quill"}, None, None)
    assert item["decided_at"] and [p["project_id"] for p in item["proposals"]] == ["p-1", "p-2"]
    r = stored(bd_db, MIA)
    assert (r["state"], r["decided_by"], r["contact_id"]) == ("not_a_bd_contact", AVERY, None)
    assert r["snapshot"]["name"] == "Mia Thornton" and "phone" not in r["snapshot"] and "email" not in r["snapshot"]
    for who in ("salesperson", "assistant", "manager", "admin"):
        mia = card(bd_as_user, MIA, who)
        assert (mia["state"], mia["set_aside_by"], mia["decided_at"]) == (
            "not_a_bd_contact", {"id": AVERY, "name": "Avery Quill"}, item["decided_at"]), who
    assert MIA not in emails(bd_as_user, "to_review")
    assert emails(bd_as_user, "not_a_bd_contact") == [MIA]


def test_a_new_proposal_inside_the_window_does_not_bring_them_back(bd_seeded, bd_as_user, provide):
    provide()
    ok(set_aside(bd_as_user, MIA))
    provide(ROWS + [LATER])
    assert MIA not in emails(bd_as_user, "to_review")
    mia = card(bd_as_user, MIA)
    assert mia["state"] == "not_a_bd_contact"
    assert [p["project_id"] for p in mia["proposals"]] == ["p-10", "p-1", "p-2"], "their newest proposals, live"


def test_move_back_returns_them_to_to_review_with_the_corrections_kept(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(bd_as_user("salesperson").post(EDIT, json={"email": ANN, "name": "Ann Roe", "company": "Kaw River Clinic",
                                                  "phone": "785-555-0144"}))
    ok(set_aside(bd_as_user, ANN, "assistant"))
    provide(ROWS + [row(ANN, "2026-11-02T15:00:00+00:00", project_id="p-11", project_name="Clinic Annex")])
    body = ok(move_back(bd_as_user, ANN))
    item = body["item"]
    assert (body["listed"], body["in_bd"], body["freshness"]) == (True, False, "live")
    assert (item["state"], item["set_aside_by"], item["decided_at"], item["added_by"]) == ("to_review", None, None,
                                                                                           None)
    assert (item["name"], item["company"], item["company_source"], item["phone"]) == (
        "Ann Roe", "Kaw River Clinic", "typed", "785-555-0144")
    assert [p["project_id"] for p in item["proposals"]] == ["p-11", "p-4"]
    assert ANN in emails(bd_as_user, "to_review") and ANN not in emails(bd_as_user, "not_a_bd_contact")
    r = stored(bd_db, ANN)
    assert (r["state"], r["name"], r["company"], r["phone"], r["decided_by"], r["decided_at"], r["snapshot"]) == (
        "to_review", "Ann Roe", "Kaw River Clinic", "785-555-0144", None, None, None)
    ok(bd_as_user("salesperson").post(ADD, json={"email": ANN}), 201)       # and can then be added


def test_move_back_with_nothing_typed_leaves_no_row(bd_seeded, bd_db, bd_as_user, provide):
    """An untouched person has no row (spec "What BD stores"): Move back of a person nobody corrected
    leaves them as if never decided."""
    provide()
    ok(set_aside(bd_as_user, ELI))
    ok(move_back(bd_as_user, ELI, "admin"))
    assert stored(bd_db, ELI) is None
    eli = card(bd_as_user, ELI)
    assert (eli["state"], eli["set_aside_by"], eli["decided_at"]) == ("to_review", None, None)


def test_set_aside_and_move_back_round_trip_the_counts(bd_seeded, bd_as_user, provide):
    provide()

    def counts():
        items = listing(bd_as_user)["items"]
        return [sum(1 for i in items if i["state"] == s) for s in ("to_review", "added", "not_a_bd_contact")]

    assert counts() == [3, 0, 0]
    ok(set_aside(bd_as_user, ELI))
    assert counts() == [2, 0, 1]
    ok(move_back(bd_as_user, ELI))
    assert counts() == [3, 0, 0]


# ── refusals ──────────────────────────────────────────────────────────────────────────────────────
def test_setting_aside_twice_is_409(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    first = ok(set_aside(bd_as_user, MIA))["item"]
    refused(set_aside(bd_as_user, MIA, "admin"), 409, ALREADY_SET_ASIDE)
    r = stored(bd_db, MIA)
    assert r["decided_by"] == AVERY and first["set_aside_by"]["id"] == AVERY, "the first decision stands"


def test_setting_aside_an_added_person_is_409(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(bd_as_user("salesperson").post(ADD, json={"email": MIA}), 201)
    refused(set_aside(bd_as_user, MIA), 409, ALREADY_ADDED)
    assert stored(bd_db, MIA)["state"] == "added"


def test_moving_back_someone_not_set_aside_is_409_with_a_plain_sentence(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    refused(move_back(bd_as_user, MIA), 409, ALREADY_ON_TO_REVIEW)
    ok(bd_as_user("salesperson").post(EDIT, json={"email": ELI, "company": "Brightwater Cellars"}))
    refused(move_back(bd_as_user, ELI), 409, ALREADY_ON_TO_REVIEW)
    assert stored(bd_db, MIA) is None and stored(bd_db, ELI)["company"] == "Brightwater Cellars"


def test_moving_back_an_added_person_is_409(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(bd_as_user("salesperson").post(ADD, json={"email": MIA}), 201)
    refused(move_back(bd_as_user, MIA), 409, ALREADY_ADDED)
    assert stored(bd_db, MIA)["state"] == "added"


@pytest.mark.parametrize("email", ["nobody@else.example.com", "team@buildingconnected.com",
                                   "dana.whitlow@prairieridge.example.com", "avery.quill@example.com"],
                         ids=["no proposal", "relay", "already in BD", "a BD login"])
def test_a_person_not_on_the_list_is_404_both_ways(bd_seeded, bd_db, bd_as_user, provide, email):
    provide(ROWS + [row("team@buildingconnected.com"), row("dana.whitlow@prairieridge.example.com"),
                    row("avery.quill@example.com")])
    refused(set_aside(bd_as_user, email), 404, NOT_ON_LIST)
    refused(move_back(bd_as_user, email), 404, NOT_ON_LIST)
    assert stored(bd_db, email) is None


def test_with_the_proposal_list_down_nobody_new_can_be_set_aside(bd_seeded, bd_db, bd_as_user, provide):
    provide([], freshness="offline")
    refused(set_aside(bd_as_user, MIA), 404, NOT_ON_LIST)
    assert stored(bd_db, MIA) is None


@pytest.mark.parametrize("body", [{}, {"email": ""}, {"email": ["a@b.example.com"]},
                                  {"email": "Mia <mia@switchgrass.example.com>"}])
@pytest.mark.parametrize("route", [SET_ASIDE, MOVE_BACK])
def test_a_bad_body_is_400(bd_seeded, bd_as_user, provide, body, route):
    provide()
    r = bd_as_user("salesperson").post(route, json=body)
    assert r.status_code == 400 and r.json()["fields"] == {"email": "Use one email address."}, r.text


def test_add_on_a_set_aside_person_is_409_until_moved_back(bd_seeded, bd_as_user, provide):
    provide()
    ok(set_aside(bd_as_user, MIA))
    refused(bd_as_user("salesperson").post(ADD, json={"email": MIA}), 409, ALREADY_SET_ASIDE)
    ok(move_back(bd_as_user, MIA))
    ok(bd_as_user("salesperson").post(ADD, json={"email": MIA}), 201)


# ── BD stays the truth ────────────────────────────────────────────────────────────────────────────
def test_a_set_aside_person_who_becomes_a_bd_contact_drops_off_not_added(bd_seeded, bd_as_user, provide):
    provide()
    ok(set_aside(bd_as_user, ELI))
    ok(bd_as_user("salesperson").post("/api/bd/contacts", json={"name": "Eli Marchetti", "email": ELI.upper(),
                                                               "company": {"name": "Brightwater"}}), 201)
    assert card(bd_as_user, ELI) is None
    assert emails(bd_as_user, "not_a_bd_contact") == []


def test_a_set_aside_person_out_of_the_window_who_becomes_a_bd_contact_drops_off(bd_seeded, bd_as_user, provide):
    """Read from their snapshot (out of the window, or the provider down), they still drop off once BD holds
    their email, or the phone typed on their card."""
    provide()
    ok(bd_as_user("salesperson").post(EDIT, json={"email": ANN, "phone": "785-555-0144"}))
    ok(set_aside(bd_as_user, ELI))
    ok(set_aside(bd_as_user, ANN))
    provide([], freshness="offline")
    assert sorted(emails(bd_as_user, "not_a_bd_contact")) == [ANN, ELI]
    ok(bd_as_user("salesperson").post("/api/bd/contacts", json={"name": "Eli Marchetti", "email": ELI,
                                                               "company": {"name": "Brightwater"}}), 201)
    ok(bd_as_user("salesperson").post("/api/bd/contacts", json={"name": "Ann Roe", "phone": "(785) 555-0144",
                                                               "company": {"name": "Kaw River Clinic"}}), 201)
    assert emails(bd_as_user, "not_a_bd_contact") == []


# ── the Not added tab when the proposal side is down ──────────────────────────────────────────────
def test_the_not_added_tab_reads_from_its_snapshot_when_the_proposal_list_is_down(bd_seeded, bd_as_user, provide):
    provide()
    live = ok(set_aside(bd_as_user, MIA))["item"]
    provide([], freshness="offline")
    body = listing(bd_as_user)
    assert body["freshness"] == "offline"
    assert [(i["email"], i["state"]) for i in body["items"]] == [(MIA, "not_a_bd_contact")]
    mia = body["items"][0]
    assert (mia["name"], mia["company"], mia["set_aside_by"], mia["decided_at"]) == (
        "Mia Thornton", "Switchgrass", live["set_aside_by"], live["decided_at"])
    assert mia["proposals"] == live["proposals"], "the newest proposals as they were at the set-aside"
    assert mia["phone"] is None, "a snapshot keeps no phone"
    assert listing(bd_as_user, state="to_review")["items"] == []


def test_a_set_aside_person_out_of_the_window_stays_on_not_added(bd_seeded, bd_as_user, provide):
    provide()
    ok(set_aside(bd_as_user, MIA))
    provide([r for r in ROWS if r["email"] != MIA])
    mia = card(bd_as_user, MIA)
    assert (mia["state"], [p["project_id"] for p in mia["proposals"]]) == ("not_a_bd_contact", ["p-1", "p-2"])


def test_move_back_while_the_proposal_list_is_down_says_they_are_not_listed_yet(bd_seeded, bd_db, bd_as_user,
                                                                               provide):
    provide()
    ok(set_aside(bd_as_user, MIA))
    provide([], freshness="offline")
    body = ok(move_back(bd_as_user, MIA))
    assert (body["listed"], body["item"]["state"], body["item"]["proposals"]) == (False, "to_review", [])
    assert (body["in_bd"], body["freshness"]) == (False, "offline"), "not listed because the list is down"
    assert stored(bd_db, MIA) is None and listing(bd_as_user)["items"] == []


@pytest.mark.parametrize("how", ["email", "typed phone"])
def test_move_back_on_someone_now_in_bd_says_they_are_in_bd(bd_seeded, bd_as_user, provide, how):
    """A Not added card left open while the person became a BD contact another way (by their email, or the
    phone typed on their card): Move back still clears the decision, and says they are not listed because
    they are in BD, not for want of a proposal."""
    provide()
    if how == "typed phone":
        ok(bd_as_user("salesperson").post(EDIT, json={"email": ANN, "phone": "785-555-0144"}))
        who, contact = ANN, {"name": "Ann Roe", "phone": "(785) 555-0144", "company": {"name": "Kaw River Clinic"}}
    else:
        who, contact = ELI, {"name": "Eli Marchetti", "email": ELI, "company": {"name": "Brightwater"}}
    ok(set_aside(bd_as_user, who))
    ok(bd_as_user("salesperson").post("/api/bd/contacts", json=contact), 201)
    body = ok(move_back(bd_as_user, who))
    assert (body["listed"], body["in_bd"], body["freshness"]) == (False, True, "live")
    assert card(bd_as_user, who) is None


# ── roles ─────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,uid", [("salesperson", AVERY), ("assistant", CASEY), ("admin", EMERY),
                                     ("super_admin", FRANKIE)])
def test_salesperson_assistant_and_admins_may_set_aside_and_move_back(bd_seeded, bd_db, bd_as_user, provide, who,
                                                                      uid):
    provide()
    assert ok(set_aside(bd_as_user, MIA, who))["item"]["set_aside_by"]["id"] == uid
    assert stored(bd_db, MIA)["decided_by"] == uid
    ok(move_back(bd_as_user, MIA, who))
    assert card(bd_as_user, MIA)["state"] == "to_review"


def test_a_manager_gets_403_both_ways_and_nothing_is_written(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    r = set_aside(bd_as_user, MIA, "manager")
    assert r.status_code == 403, r.text
    assert stored(bd_db, MIA) is None
    ok(set_aside(bd_as_user, ELI))
    r = move_back(bd_as_user, ELI, "manager")
    assert r.status_code == 403, r.text
    assert stored(bd_db, ELI)["state"] == "not_a_bd_contact"


def test_no_bd_login_is_refused(bd_seeded, bd_db, bd_client, provide):
    from _bd_conftest import bd_token_headers

    provide()
    for route in (SET_ASIDE, MOVE_BACK):
        r = bd_client.post(route, json={"email": MIA}, headers=bd_token_headers("stranger@example.com"))
        assert r.status_code == 403
    assert stored(bd_db, MIA) is None


# ── locks, what is held and what is logged ────────────────────────────────────────────────────────
def test_a_set_aside_takes_the_persons_lock(bd_seeded, bd_db, bd_db_url, bd_as_user, provide):
    """The same per-person lock as Add and a correction: while another transaction holds it, the set-aside
    waits, and then answers with the decision that won."""
    import threading

    import _bd_db
    from bd import db as dbmod, potential_contacts

    provide()
    holder = dbmod.direct(_bd_db.app_login_url(bd_db_url), autocommit=False)
    try:
        holder.execute("select pg_advisory_xact_lock(%s::integer, hashtext(%s::text))",
                       (potential_contacts.PERSON_LOCK_NS, MIA))
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", set_aside(bd_as_user, MIA)))
        t.start()
        t.join(1.5)
        assert t.is_alive(), "the set-aside waits for the person's lock"
        holder.execute("insert into bd.potential_contacts (email, state, decided_by, decided_at)"
                       " values (%s, 'not_a_bd_contact', 3, now())", (MIA,))
        holder.commit()
        t.join(15)
        refused(out["r"], 409, ALREADY_SET_ASIDE)
        assert stored(bd_db, MIA)["decided_by"] == CASEY
    finally:
        holder.close()


def test_a_move_back_takes_the_persons_lock(bd_seeded, bd_db, bd_db_url, bd_as_user, provide):
    """Move back takes the same per-person lock as a set-aside, Add and a correction: while another
    transaction holds it (here, a set-aside of Mia not yet committed, so there is no row to lock), the Move
    back waits, and then answers with what that transaction decided."""
    import threading

    import _bd_db
    from bd import db as dbmod, potential_contacts

    provide()
    holder = dbmod.direct(_bd_db.app_login_url(bd_db_url), autocommit=False)
    try:
        holder.execute("select pg_advisory_xact_lock(%s::integer, hashtext(%s::text))",
                       (potential_contacts.PERSON_LOCK_NS, MIA))
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", move_back(bd_as_user, MIA)))
        t.start()
        t.join(1.5)
        assert t.is_alive(), "the Move back waits for the person's lock"
        holder.execute("insert into bd.potential_contacts (email, state, decided_by, decided_at)"
                       " values (%s, 'not_a_bd_contact', 3, now())", (MIA,))
        holder.commit()
        t.join(15)
        assert ok(out["r"])["listed"] is True, "it moved back the set-aside that won the lock"
        assert stored(bd_db, MIA) is None
    finally:
        holder.close()


def test_the_proposal_side_is_read_with_no_bd_connection_held(bd_seeded, bd_as_user, provide):
    fake = provide()
    ok(set_aside(bd_as_user, MIA))
    ok(move_back(bd_as_user, MIA))
    assert fake.held == [0, 0]


def test_a_set_aside_and_a_move_back_log_no_email_or_phone(bd_seeded, bd_as_user, provide, caplog):
    caplog.set_level(logging.DEBUG)
    provide()
    ok(set_aside(bd_as_user, MIA))
    ok(move_back(bd_as_user, MIA))
    ok(set_aside(bd_as_user, MIA, "admin"))
    set_aside(bd_as_user, MIA)                    # 409
    move_back(bd_as_user, ELI)                    # 409
    set_aside(bd_as_user, "nobody@else.example.com")
    provide([], freshness="offline")
    listing(bd_as_user)
    ok(move_back(bd_as_user, MIA))
    text = "\n".join(r.getMessage() for r in caplog.records).lower()
    assert "set aside" in text and "moved back" in text, "both log that they happened"
    for secret in (MIA, ELI, "nobody@else", "816-555-0182", "8165550182", "thornton", "marchetti", "switchgrass",
                   "warehouse 2 sealer", "shop floor"):
        assert secret.lower() not in text, secret
