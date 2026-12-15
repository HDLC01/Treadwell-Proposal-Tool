"""The BD CRM's side of the Call recorder (#846), through its HTTP routes, against the real app and a
real Postgres:

    GET  /api/bd/admin/recorder-keys                     admin (the list; never a key)
    POST /api/bd/admin/recorder-keys                     the super admin: a key, shown once
    POST /api/bd/admin/recorder-keys/{id}/turn-off       the super admin
    POST /api/bd/contacts/{id}/call-intents              a Call click (salesperson, admin)
    GET  /api/bd/me/recorder                             is my recorder on? (any BD role)
    GET  /api/bd/recorder/intent                         the recorder's poll (a recorder key)
    POST /api/bd/recorder/calls                          the recorder's upload (a recorder key)

The fixture seed (bd/ops/fixture_seed.py), its business day pinned to Wed 2026-11-04:
    users     1 Avery Quill (salesperson)  2 Blair Fenn (salesperson)  4 Devon Hale (manager)
              5 Emery Stoll (admin)  6 Frankie Oduya (super admin)  7 Gale Ward (login turned off)
    contacts  21 Dana Whitlow, Prairie Ridge Builders LLC (Avery's), 913-555-0101, one live talk this year
              23 Marisa Cole, Cottonwood & Sons Paving (Avery's), 816.555.0103
Everything is made up: 555-01xx numbers, example.com addresses.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging

import pytest

from bd import bizdate
from bd import config as bd_config

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE, GALE = 1, 2, 3, 4, 5, 6, 7
DANA, MARISA = 21, 23
KEYS = "/api/bd/admin/recorder-keys"
POLL = "/api/bd/recorder/intent"
UPLOAD = "/api/bd/recorder/calls"
STATUS = "/api/bd/me/recorder"
SUPER_ONLY = "Only the super admin can make or turn off a recorder key."
BAD_KEY = "That recorder key is not valid."
KEY_OFF = "That recorder key is turned off. Ask the BD admin for a new one."
NO_KEY = "Send the recorder key."
COMPUTER = "X-Recorder-Computer"            # the computer name the recorder reports (#852)


def intent_path(contact_id):
    return "/api/bd/contacts/%s/call-intents" % contact_id


def envelope(r, status, code, message=None):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is False and body["error"] == code, body
    if message is not None:
        assert body["message"] == message, body
    return body


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def bearer(key, computer=None):
    out = {"Authorization": "Bearer " + key}
    if computer is not None:
        out[COMPUTER] = computer
    return out


def make_key(bd_as_user, user_id=AVERY, label="Avery's office PC"):
    body = ok(bd_as_user(FRANKIE).post(KEYS, json={"user_id": user_id, "label": label}))
    return body["key"], body["recorder_key"]


def click_call(bd_as_user, who=AVERY, contact=DANA, phone="913-555-0101"):
    return ok(bd_as_user(who).post(intent_path(contact), json={"phone": phone}))["call_intent"]


def at(seconds_from_now):
    return (bizdate.now_central() + dt.timedelta(seconds=seconds_from_now)).replace(microsecond=0).isoformat()


def recorded(call_id, intent_id, segments=None, me=12.0, them=31.6, length=95):
    """A finished recording, as the Windows recorder sends it."""
    return {
        "recorder_call_id": call_id,
        "intent_id": intent_id,
        "started_at": at(-length - 5),
        "ended_at": at(-5),
        "segments": segments if segments is not None else [
            {"speaker": "me", "start": 0.5, "end": 3.0, "text": "Hi Dana, it's Avery at Treadwell."},
            {"speaker": "them", "start": 3.2, "end": 9.0, "text": "Oh hi Avery. Call me after the 15th."},
        ],
        "speech_seconds": {"me": me, "them": them},
    }


def count(db, sql, params=()):
    return db.execute("select count(*) as n from " + sql, params).fetchone()["n"]


# ── recorder keys ────────────────────────────────────────────────────────────────────────────────
def test_the_super_admin_makes_a_key_that_is_shown_once_and_stored_only_as_a_hash(bd_seeded, bd_as_user, bd_db):
    key, made = make_key(bd_as_user)
    assert key.startswith("twrec_") and len(key) >= 40
    assert made["user"] == {"id": AVERY, "name": "Avery Quill"}
    assert made["label"] == "Avery's office PC" and made["active"] is True
    assert made["hint"] == key[:10] and made["last_seen_at"] is None and made["turned_off_at"] is None
    assert made["created_at"].startswith("2026-11-04")
    row = bd_db.execute("select * from bd.recorder_keys where id = %s", (made["id"],)).fetchone()
    assert row["key_hash"] == hashlib.sha256(key.encode()).hexdigest()
    assert key not in repr(dict(row)), "the key itself is never stored"
    listed = ok(bd_as_user(EMERY).get(KEYS))
    assert listed["total"] == 1 and listed["items"] == [made]
    assert key not in str(listed) and "key_hash" not in str(listed)


def test_only_the_super_admin_makes_or_turns_off_a_key(bd_seeded, bd_as_user, bd_db):
    envelope(bd_as_user(EMERY).post(KEYS, json={"user_id": AVERY, "label": "PC"}), 403, "forbidden", SUPER_ONLY)
    envelope(bd_as_user(AVERY).post(KEYS, json={"user_id": AVERY, "label": "PC"}), 403, "forbidden")
    envelope(bd_as_user(AVERY).get(KEYS), 403, "forbidden")
    assert count(bd_db, "bd.recorder_keys") == 0
    _key, made = make_key(bd_as_user)
    path = "%s/%d/turn-off" % (KEYS, made["id"])
    envelope(bd_as_user(EMERY).post(path), 403, "forbidden", SUPER_ONLY)
    envelope(bd_as_user(AVERY).post(path), 403, "forbidden")
    off = ok(bd_as_user(FRANKIE).post(path))["recorder_key"]
    assert off["active"] is False and off["turned_off_at"].startswith("2026-11-04")
    again = ok(bd_as_user(FRANKIE).post(path))["recorder_key"]
    assert again == off, "turning off a key that is off changes nothing"
    envelope(bd_as_user(FRANKIE).post("%s/999/turn-off" % KEYS), 404, "not_found", "That recorder key does not exist.")


@pytest.mark.parametrize("body,fields", [
    ({}, {"user_id": "Pick a person.", "label": "Name the computer, e.g. Avery's office PC."}),
    ({"user_id": AVERY, "label": "  "}, {"label": "Name the computer, e.g. Avery's office PC."}),
    ({"user_id": AVERY, "label": "x" * 121}, {"label": "Use at most 120 characters."}),
    ({"user_id": "1", "label": "PC"}, {"user_id": "Pick a person."}),
    ({"user_id": True, "label": "PC"}, {"user_id": "Pick a person."}),
])
def test_a_key_needs_a_person_and_a_name_for_the_computer(bd_seeded, bd_as_user, body, fields):
    for who in (EMERY, FRANKIE):            # the fields are checked first, for any admin
        got = envelope(bd_as_user(who).post(KEYS, json=body), 400, "bad_request")
        assert got["fields"] == fields


def test_a_key_is_for_a_person_whose_bd_login_is_on(bd_seeded, bd_as_user):
    envelope(bd_as_user(FRANKIE).post(KEYS, json={"user_id": 999, "label": "PC"}), 404, "not_found",
             "That user does not exist.")
    got = envelope(bd_as_user(FRANKIE).post(KEYS, json={"user_id": GALE, "label": "PC"}), 400, "bad_request")
    assert got["fields"] == {"user_id": "Gale Ward's BD login is turned off."}


# ── what a key opens, and what it does not ───────────────────────────────────────────────────────
def test_a_key_acts_as_its_person_on_the_recorder_routes_only(bd_seeded, bd_as_user, bd_client):
    key, _ = make_key(bd_as_user)
    body = ok(bd_client.get(POLL, headers=bearer(key)))
    assert body["user"] == {"id": AVERY, "name": "Avery Quill"} and body["call_intent"] is None
    for method, path in (("GET", "/api/bd/me"), ("GET", "/api/bd/contacts/21"), ("GET", KEYS),
                         ("POST", intent_path(DANA)), ("GET", STATUS)):
        r = bd_client.request(method, path, headers=bearer(key), json={} if method == "POST" else None)
        assert r.status_code == 401 and "user" not in r.json() and "contact" not in r.json(), (path, r.text)


def test_without_a_good_key_the_recorder_routes_refuse(bd_seeded, bd_as_user, bd_client, bd_db):
    key, made = make_key(bd_as_user)
    for headers, message in (({}, NO_KEY), ({"Authorization": "Basic " + key}, NO_KEY),
                             (bearer("twrec_" + "x" * 43), BAD_KEY),
                             (bearer("test:avery.quill@example.com"), BAD_KEY)):   # a sign-in is not a key
        envelope(bd_client.get(POLL, headers=headers), 401, "unauthenticated", message)
        envelope(bd_client.post(UPLOAD, headers=headers, json=recorded("C-1", None)), 401, "unauthenticated", message)
    ok(bd_as_user(FRANKIE).post("%s/%d/turn-off" % (KEYS, made["id"])))
    envelope(bd_client.get(POLL, headers=bearer(key)), 401, "unauthenticated", KEY_OFF)
    envelope(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("C-1", None)), 401, "unauthenticated", KEY_OFF)
    assert count(bd_db, "bd.interactions where provider = 'treadwell-recorder'") == 0
    assert count(bd_db, "bd.unmatched_calls where provider = 'treadwell-recorder'") == 0


def test_a_key_of_a_turned_off_login_is_refused(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    bd_db.execute("update bd.users set active = false where id = %s", (AVERY,))
    envelope(bd_client.get(POLL, headers=bearer(key)), 403, "forbidden",
             "Your BD login is turned off. Ask a BD admin to turn it back on.")


def test_with_bd_off_the_recorder_routes_answer_503_first(bd_seeded, bd_as_user, bd_client, monkeypatch):
    key, _ = make_key(bd_as_user)
    monkeypatch.setattr(bd_config, "BD_ENABLED", False)
    for r in (bd_client.get(POLL, headers=bearer(key)), bd_client.post(UPLOAD, headers=bearer(key), json={}),
              bd_client.get(POLL)):
        envelope(r, 503, "unavailable", "The BD CRM is not turned on.")


def test_the_key_is_never_written_to_a_log(bd_seeded, bd_as_user, bd_client, caplog):
    caplog.set_level(logging.DEBUG)
    key, _ = make_key(bd_as_user)
    intent = click_call(bd_as_user)
    bd_client.get(POLL, headers=bearer(key, "QUILLDESK-0101"))
    bd_client.post(UPLOAD, headers=bearer(key, "QUILLDESK-0101"), json=recorded("C-LOG", intent["id"]))
    bd_client.get(POLL, headers=bearer(key + "x", "QUILLDESK-0102"))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert key not in text and key[10:] not in text
    assert "QUILLDESK" not in text, "nor the computer's name (#852)"
    assert "Call me after the 15th" not in text, "nor what was said"


# ── a Call click ─────────────────────────────────────────────────────────────────────────────────
def test_a_call_click_records_a_call_intent_for_the_signed_in_person(bd_seeded, bd_as_user, bd_db):
    body = ok(bd_as_user(AVERY).post(intent_path(DANA), json={"phone": "913-555-0101"}))
    got = body["call_intent"]
    assert got["contact_id"] == DANA and got["phone"] == "913-555-0101" and got["created_at"].startswith("2026-11-04")
    assert body["recorder"] == {"state": "none", "last_seen_at": None, "computer_names": []}
    row = bd_db.execute("select * from bd.call_intents where id = %s", (got["id"],)).fetchone()
    assert (row["user_id"], row["contact_id"], row["phone"], row["used_at"]) == (AVERY, DANA, "913-555-0101", None)
    # Without a number: the contact's own.
    got = ok(bd_as_user(AVERY).post(intent_path(MARISA), json={}))["call_intent"]
    assert got["phone"] == "816.555.0103"
    # An admin's click is theirs.
    got = ok(bd_as_user(EMERY).post(intent_path(DANA)))["call_intent"]
    assert bd_db.execute("select user_id from bd.call_intents where id = %s", (got["id"],)).fetchone()["user_id"] == EMERY


def test_a_call_click_needs_a_person_who_calls_and_a_real_contact(bd_seeded, bd_as_user, bd_db):
    for who in (CASEY, DEVON):
        envelope(bd_as_user(who).post(intent_path(DANA), json={}), 403, "forbidden")
    envelope(bd_as_user(AVERY).post(intent_path(9999), json={}), 404, "not_found", "That contact does not exist.")
    envelope(bd_as_user(AVERY).post(intent_path("abc"), json={}), 404, "not_found")
    got = envelope(bd_as_user(AVERY).post(intent_path(DANA), json={"phone": 5}), 400, "bad_request")
    assert got["fields"] == {"phone": "Use text."}
    assert count(bd_db, "bd.call_intents") == 0


# ── the poll, which is also the heartbeat ────────────────────────────────────────────────────────
def test_the_poll_gives_the_latest_unused_intent_of_the_last_2_minutes(bd_seeded, bd_as_user, bd_client, bd_db):
    key, made = make_key(bd_as_user)
    first = click_call(bd_as_user, contact=MARISA, phone="816.555.0103")
    second = click_call(bd_as_user)
    click_call(bd_as_user, who=BLAIR)                              # someone else's click is not Avery's
    got = ok(bd_client.get(POLL, headers=bearer(key)))["call_intent"]
    assert got == {"id": second["id"], "contact_id": DANA, "phone": "913-555-0101", "created_at": second["created_at"],
                   "contact": {"id": DANA, "name": "Dana Whitlow",
                               "company": {"id": got["contact"]["company"]["id"], "name": "Prairie Ridge Builders LLC"}}}
    # Over 2 minutes old: none.
    bd_db.execute("update bd.call_intents set created_at = bd_now() - interval '121 seconds' where id = %s",
                  (second["id"],))
    assert ok(bd_client.get(POLL, headers=bearer(key)))["call_intent"]["id"] == first["id"]
    bd_db.execute("update bd.call_intents set created_at = bd_now() - interval '119 seconds' where id = %s",
                  (first["id"],))
    assert ok(bd_client.get(POLL, headers=bearer(key)))["call_intent"]["id"] == first["id"]
    bd_db.execute("update bd.call_intents set created_at = bd_now() - interval '3 minutes'")
    assert ok(bd_client.get(POLL, headers=bearer(key)))["call_intent"] is None
    seen = bd_db.execute("select last_seen_at from bd.recorder_keys where id = %s", (made["id"],)).fetchone()
    assert seen["last_seen_at"] is not None, "the poll marks the recorder as seen"


def test_the_call_button_knows_whether_the_recorder_is_on(bd_seeded, bd_as_user, bd_client, bd_db):
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"] == {"state": "none", "last_seen_at": None, "computer_names": []}
    key, made = make_key(bd_as_user)
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"] == {"state": "off", "last_seen_at": None, "computer_names": []}
    ok(bd_client.get(POLL, headers=bearer(key)))
    on = ok(bd_as_user(AVERY).get(STATUS))["recorder"]
    assert on["state"] == "on" and on["last_seen_at"].startswith("2026-11-04")
    assert ok(bd_as_user(AVERY).post(intent_path(DANA)))["recorder"]["state"] == "on"
    bd_db.execute("update bd.recorder_keys set last_seen_at = bd_now() - interval '29 seconds'")
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"]["state"] == "on"
    bd_db.execute("update bd.recorder_keys set last_seen_at = bd_now() - interval '31 seconds'")
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"]["state"] == "off"
    assert ok(bd_as_user(AVERY).post(intent_path(DANA)))["recorder"]["state"] == "off"
    # Somebody else's recorder is not Avery's, and a turned-off key is no recorder at all.
    assert ok(bd_as_user(BLAIR).get(STATUS))["recorder"]["state"] == "none"
    ok(bd_as_user(FRANKIE).post("%s/%d/turn-off" % (KEYS, made["id"])))
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"] == {"state": "none", "last_seen_at": None, "computer_names": []}


# ── the recorder status: which computer, and how each key is doing (#852) ─────────────────────────
def name_of(db, key_id):
    return db.execute("select computer_name from bd.recorder_keys where id = %s", (key_id,)).fetchone()["computer_name"]


def seen_ago(db, key_id, seconds):
    db.execute("update bd.recorder_keys set last_seen_at = bd_now() - make_interval(secs => %s) where id = %s",
               (seconds, key_id))


def test_each_check_in_keeps_the_latest_computer_name_the_recorder_reports(bd_seeded, bd_as_user, bd_client, bd_db):
    key, made = make_key(bd_as_user)
    ok(bd_client.get(POLL, headers=bearer(key)))
    assert name_of(bd_db, made["id"]) is None, "a recorder that sends no name"
    ok(bd_client.get(POLL, headers=bearer(key, "AVERY-PC")))
    assert name_of(bd_db, made["id"]) == "AVERY-PC"
    ok(bd_client.get(POLL, headers=bearer(key, "  AVERY-LAPTOP ")))
    assert name_of(bd_db, made["id"]) == "AVERY-LAPTOP", "the latest name, trimmed"
    ok(bd_client.get(POLL, headers=bearer(key)))
    assert name_of(bd_db, made["id"]) == "AVERY-LAPTOP", "no name sent: the last one stays"
    ok(bd_client.post(UPLOAD, headers=bearer(key, "AVERY-DESK"), json=recorded("PC-NAME-1", None)))
    assert name_of(bd_db, made["id"]) == "AVERY-DESK", "an upload is a check-in too"


@pytest.mark.parametrize("bad", [b"x" * 65, b"PC\x01", b"PC\x7f", b"   ", "Café-PC".encode("latin-1")])
def test_a_name_too_long_or_unprintable_is_ignored_and_the_check_in_still_counts(bd_seeded, bd_as_user, bd_client,
                                                                                bd_db, bad):
    key, made = make_key(bd_as_user)
    ok(bd_client.get(POLL, headers=bearer(key, "AVERY-PC")))
    bd_db.execute("update bd.recorder_keys set last_seen_at = null")
    body = ok(bd_client.get(POLL, headers={"Authorization": "Bearer " + key, COMPUTER: bad}))
    assert body["user"]["id"] == AVERY
    row = bd_db.execute("select computer_name, last_seen_at from bd.recorder_keys where id = %s",
                        (made["id"],)).fetchone()
    assert row["computer_name"] == "AVERY-PC" and row["last_seen_at"] is not None


def test_my_recorder_names_the_computer_it_runs_on(bd_seeded, bd_as_user, bd_client, bd_db):
    office, made_office = make_key(bd_as_user, label="Avery's office PC")
    laptop, made_laptop = make_key(bd_as_user, label="Avery's laptop")
    ok(bd_client.get(POLL, headers=bearer(office, "AVERY-PC")))
    mine = ok(bd_as_user(AVERY).get(STATUS))["recorder"]
    assert mine["state"] == "on" and mine["computer_names"] == ["AVERY-PC"]
    ok(bd_client.get(POLL, headers=bearer(laptop, "AVERY-LAPTOP")))
    seen_ago(bd_db, made_office["id"], 5)
    seen_ago(bd_db, made_laptop["id"], 2)
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"]["computer_names"] == ["AVERY-LAPTOP", "AVERY-PC"], \
        "both running, the latest first"
    seen_ago(bd_db, made_office["id"], 600)
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"]["computer_names"] == ["AVERY-LAPTOP"], \
        "connected: only the computers it is running on"
    seen_ago(bd_db, made_laptop["id"], 120)
    mine = ok(bd_as_user(AVERY).get(STATUS))["recorder"]
    assert mine["state"] == "off" and mine["computer_names"] == ["AVERY-LAPTOP"], \
        "not connected: the computer it last checked in from"
    assert mine["last_seen_at"] is not None
    # A turned-off key's computer is nobody's recorder.
    ok(bd_as_user(FRANKIE).post("%s/%d/turn-off" % (KEYS, made_laptop["id"])))
    mine = ok(bd_as_user(AVERY).get(STATUS))["recorder"]
    assert mine["state"] == "off" and mine["computer_names"] == ["AVERY-PC"]
    # The Call click's answer carries the same state.
    assert ok(bd_as_user(AVERY).post(intent_path(DANA)))["recorder"] == mine
    # Seen, but never with a name (a recorder from before #852): no computer to name.
    bd_db.execute("update bd.recorder_keys set computer_name = null")
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"]["computer_names"] == []


def test_the_admin_list_says_how_each_recorder_is_doing_and_on_which_computer(bd_seeded, bd_as_user, bd_client,
                                                                              bd_db):
    _never_key, never = make_key(bd_as_user, label="Never set up")
    running_key, _running = make_key(bd_as_user, label="Running")
    stopped_key, stopped = make_key(bd_as_user, label="Stopped")
    off_key, off = make_key(bd_as_user, label="Turned off")
    ok(bd_client.get(POLL, headers=bearer(running_key, "AVERY-PC")))
    ok(bd_client.get(POLL, headers=bearer(stopped_key, "AVERY-LAPTOP")))
    seen_ago(bd_db, stopped["id"], 31)
    ok(bd_client.get(POLL, headers=bearer(off_key, "OLD-PC")))
    ok(bd_as_user(FRANKIE).post("%s/%d/turn-off" % (KEYS, off["id"])))
    items = ok(bd_as_user(EMERY).get(KEYS))["items"]
    got = {k["label"]: (k["status"], k["computer_name"]) for k in items}
    assert got == {"Never set up": ("never_connected", None), "Running": ("connected", "AVERY-PC"),
                   "Stopped": ("not_running", "AVERY-LAPTOP"), "Turned off": ("turned_off", "OLD-PC")}
    assert never["status"] == "never_connected" and never["computer_name"] is None
    seen_ago(bd_db, stopped["id"], 20)
    items = ok(bd_as_user(EMERY).get(KEYS))["items"]
    assert [k["status"] for k in items if k["id"] == stopped["id"]] == ["connected"]


def test_one_threshold_decides_connected_for_the_chip_and_the_admin_list(bd_seeded, bd_as_user, bd_client, bd_db,
                                                                       monkeypatch):
    """bd/recorder.py owns SEEN_SECONDS: the person's chip and BD Admin's list read the same one."""
    from bd import recorder
    key, made = make_key(bd_as_user)
    ok(bd_client.get(POLL, headers=bearer(key, "AVERY-PC")))
    seen_ago(bd_db, made["id"], 10)
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"]["state"] == "on"
    assert [k["status"] for k in ok(bd_as_user(EMERY).get(KEYS))["items"]] == ["connected"]
    monkeypatch.setattr(recorder, "SEEN_SECONDS", 5)
    assert ok(bd_as_user(AVERY).get(STATUS))["recorder"]["state"] == "off"
    assert [k["status"] for k in ok(bd_as_user(EMERY).get(KEYS))["items"]] == ["not_running"]


def test_not_connected_names_the_newest_computer_that_reported_a_name(bd_seeded, bd_as_user, bd_client, bd_db):
    office, made_office = make_key(bd_as_user, label="Avery's office PC")
    laptop, made_laptop = make_key(bd_as_user, label="Avery's laptop")
    ok(bd_client.get(POLL, headers=bearer(office, "AVERY-PC")))
    ok(bd_client.get(POLL, headers=bearer(laptop)))                  # a recorder from before #852: no name
    seen_ago(bd_db, made_office["id"], 600)
    seen_ago(bd_db, made_laptop["id"], 120)
    mine = ok(bd_as_user(AVERY).get(STATUS))["recorder"]
    assert mine["state"] == "off" and mine["computer_names"] == ["AVERY-PC"], \
        "the laptop was seen last but never named itself: the office PC is the newest named one"
    # Running on the unnamed laptop only: no computer to name (the office PC is not where it runs).
    seen_ago(bd_db, made_laptop["id"], 2)
    mine = ok(bd_as_user(AVERY).get(STATUS))["recorder"]
    assert mine["state"] == "on" and mine["computer_names"] == []


# ── the upload ───────────────────────────────────────────────────────────────────────────────────
def test_an_upload_files_one_call_on_the_intents_contact(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    before = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))["contact"]["touches_this_year"]
    intent = click_call(bd_as_user)
    body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0001", intent["id"])))
    assert body["result"] == "interaction_created" and body["duplicate"] is False
    assert body["outcome"] == "answered" and body["unmatched_call_id"] is None
    timeline = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d/interactions" % DANA))["items"]
    got = [t["interaction"] for t in timeline if t["type"] == "interaction" and t["interaction"]["id"] == body["interaction_id"]]
    assert len(got) == 1
    i = got[0]
    assert (i["kind"], i["outcome"], i["direction"], i["counts_as_touch"]) == ("call", "answered", "out", True)
    assert i["duration_s"] == 95 and i["provider"] == "treadwell-recorder" and i["external_id"] == "1:PC1-0001"
    assert i["user"] == {"id": AVERY, "name": "Avery Quill"}
    assert i["transcript"] == "Avery: Hi Dana, it's Avery at Treadwell.\nDana: Oh hi Avery. Call me after the 15th."
    assert i["recording_url"] is None, "audio never reaches the CRM"
    assert ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))["contact"]["touches_this_year"] == before + 1
    row = bd_db.execute("select * from bd.call_intents where id = %s", (intent["id"],)).fetchone()
    assert row["used_at"] is not None and row["interaction_id"] == body["interaction_id"]
    event = bd_db.execute("select * from bd.integration_events where provider = 'treadwell-recorder'").fetchone()
    assert (event["event_id"], event["result"], event["interaction_id"]) == ("1:PC1-0001", "interaction_created",
                                                                             body["interaction_id"])
    assert "Call me after" not in str(event["payload"]), "the event keeps no words of the call"


def test_the_same_upload_twice_files_it_once(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    intent = click_call(bd_as_user)
    first = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0002", intent["id"])))
    again = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0002", intent["id"])))
    assert again["duplicate"] is True
    assert (again["result"], again["interaction_id"]) == (first["result"], first["interaction_id"])
    assert count(bd_db, "bd.interactions where provider = 'treadwell-recorder'") == 1
    assert count(bd_db, "bd.integration_events where provider = 'treadwell-recorder'") == 1


def test_each_call_click_is_its_own_recording_and_each_intent_is_used_once(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    rang_out = click_call(bd_as_user)
    bd_db.execute("update bd.call_intents set created_at = bd_now() - interval '30 seconds'")
    again = click_call(bd_as_user)
    a = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0003", rang_out["id"], segments=[], them=0)))
    b = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0004", again["id"])))
    assert (a["result"], a["outcome"]) == ("interaction_created", "no_answer")
    assert (b["result"], b["outcome"]) == ("interaction_created", "answered")
    assert a["interaction_id"] != b["interaction_id"]
    # A third recording naming an intent already used has no intent of its own: unmatched.
    c = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0005", again["id"])))
    assert c["result"] == "unmatched" and c["interaction_id"] is None
    assert count(bd_db, "bd.interactions where provider = 'treadwell-recorder'") == 2


def test_an_upload_without_a_usable_intent_lands_in_unmatched_calls(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    blairs = click_call(bd_as_user, who=BLAIR)
    for call_id, intent_id in (("PC1-0006", None), ("PC1-0007", blairs["id"]), ("PC1-0008", 99999)):
        body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded(call_id, intent_id)))
        assert body["result"] == "unmatched" and body["interaction_id"] is None
        row = bd_db.execute("select * from bd.unmatched_calls where id = %s", (body["unmatched_call_id"],)).fetchone()
        assert (row["provider"], row["external_id"], row["kind"], row["direction"], row["status"], row["duration_s"]) == (
            "treadwell-recorder", "1:" + call_id, "call", "out", "open", 95)
        assert row["transcript"] == "Avery: Hi Dana, it's Avery at Treadwell.\nThem: Oh hi Avery. Call me after the 15th."
    assert bd_db.execute("select used_at from bd.call_intents where id = %s", (blairs["id"],)).fetchone()["used_at"] is None
    listed = ok(bd_as_user(CASEY).get("/api/bd/admin/unmatched-calls"))["items"]
    assert {u["external_id"] for u in listed} >= {"1:PC1-0006", "1:PC1-0007", "1:PC1-0008"}
    assert count(bd_db, "bd.interactions where provider = 'treadwell-recorder'") == 0


def test_a_voicemail_is_saved_as_voicemail_with_what_was_said(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    intent = click_call(bd_as_user)
    vm = [{"speaker": "them", "start": 2.0, "end": 9.0, "text": "You've reached Dana. Leave a message after the tone."},
          {"speaker": "me", "start": 10.0, "end": 20.0, "text": "Hi Dana, Avery at Treadwell, call me at 816-555-0110."}]
    body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0009", intent["id"], segments=vm,
                                                                         me=10.0, them=7.0, length=30)))
    assert body["outcome"] == "voicemail"
    row = bd_db.execute("select * from bd.interactions where id = %s", (body["interaction_id"],)).fetchone()
    assert (row["kind"], row["outcome"], row["counts_as_touch"], row["duration_s"]) == ("voicemail", "voicemail", False, 30)
    assert "Avery: Hi Dana, Avery at Treadwell" in row["transcript"]


def test_the_outcome_can_be_changed_with_the_usual_edit(bd_seeded, bd_as_user, bd_client):
    key, _ = make_key(bd_as_user)
    intent = click_call(bd_as_user)
    body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0010", intent["id"], segments=[], them=0)))
    assert body["outcome"] == "no_answer"
    changed = ok(bd_as_user(AVERY).patch("/api/bd/interactions/%d" % body["interaction_id"],
                                         json={"outcome": "answered"}))["interaction"]
    assert (changed["outcome"], changed["counts_as_touch"]) == ("answered", True)


def test_an_upload_marks_the_recorder_as_seen(bd_seeded, bd_as_user, bd_client, bd_db):
    key, made = make_key(bd_as_user)
    ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0011", None)))
    assert bd_db.execute("select last_seen_at from bd.recorder_keys where id = %s",
                         (made["id"],)).fetchone()["last_seen_at"] is not None


@pytest.mark.parametrize("change,fields", [
    ({"recorder_call_id": ""}, {"recorder_call_id": "Send the recorder's id for this call."}),
    ({"recorder_call_id": "x" * 201}, {"recorder_call_id": "Use at most 200 characters."}),
    ({"intent_id": "7"}, {"intent_id": "Use a call intent's id, or null."}),
    ({"started_at": "yesterday"}, {"started_at": "Use a date and time (ISO 8601)."}),
    ({"ended_at": None}, {"ended_at": "Use a date and time (ISO 8601)."}),
    ({"segments": "hello"}, {"segments": "Send a list of transcript segments."}),
    ({"segments": [{"speaker": "boss", "start": 0, "end": 1, "text": "hi"}]},
     {"segments": "Each segment needs a speaker (me or them), a start and end in seconds, and its text."}),
    ({"segments": [{"speaker": "me", "start": 3, "end": 1, "text": "hi"}]},
     {"segments": "Each segment needs a speaker (me or them), a start and end in seconds, and its text."}),
    ({"speech_seconds": {"me": -1, "them": 2}}, {"speech_seconds": "Use seconds of speech for me and them."}),
])
def test_a_malformed_upload_is_400_and_files_nothing(bd_seeded, bd_as_user, bd_client, bd_db, change, fields):
    key, _ = make_key(bd_as_user)
    body = recorded("PC1-0012", None)
    body.update(change)
    got = envelope(bd_client.post(UPLOAD, headers=bearer(key), json=body), 400, "bad_request")
    assert got["fields"] == fields
    assert count(bd_db, "bd.integration_events") == 0 and count(bd_db, "bd.unmatched_calls where provider = 'treadwell-recorder'") == 0


def test_a_call_that_ends_before_it_starts_is_400(bd_seeded, bd_as_user, bd_client):
    key, _ = make_key(bd_as_user)
    body = recorded("PC1-0013", None)
    body["started_at"], body["ended_at"] = body["ended_at"], body["started_at"]
    got = envelope(bd_client.post(UPLOAD, headers=bearer(key), json=body), 400, "bad_request")
    assert got["fields"] == {"ended_at": "The call must end after it starts."}


def test_without_speech_seconds_they_are_read_from_the_segments(bd_seeded, bd_as_user, bd_client):
    key, _ = make_key(bd_as_user)
    intent = click_call(bd_as_user)
    body = recorded("PC1-0014", intent["id"])
    del body["speech_seconds"]                                     # them: 9.0 - 3.2 = 5.8 s
    assert ok(bd_client.post(UPLOAD, headers=bearer(key), json=body))["outcome"] == "answered"


# ── review findings (#846): one call, one row ────────────────────────────────────────────────────
def log_own_call(bd_as_user, outcome="answered", who=AVERY, contact=DANA, **extra):
    body = {"kind": "call", "outcome": outcome}
    body.update(extra)
    return ok(bd_as_user(who).post("/api/bd/contacts/%d/interactions" % contact, json=body))


class Calls:
    """Counts the calls logged during a test (ids above the seed's): the seed has older calls too."""

    def __init__(self, db):
        self.db = db
        self.first = db.execute("select coalesce(max(id), 0) as n from bd.interactions").fetchone()["n"]

    def on(self, contact=DANA, who=AVERY):
        return count(self.db, "bd.interactions where contact_id = %s and user_id = %s"
                     " and kind in ('call', 'voicemail') and id > %s", (contact, who, self.first))


@pytest.fixture
def calls(bd_seeded, bd_db):
    return Calls(bd_db)


def touches(bd_as_user, contact=DANA):
    return ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % contact))["contact"]["touches_this_year"]


def test_a_recording_joins_the_call_the_person_already_logged_from_the_sheet(calls, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    before = touches(bd_as_user)
    intent = click_call(bd_as_user)
    own = log_own_call(bd_as_user, "answered", summary="Call after the 15th.")["interaction"]
    body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0101", intent["id"])))
    assert body["result"] == "interaction_updated" and body["interaction_id"] == own["id"]
    assert body["outcome"] == "answered" and body["duplicate"] is False
    assert calls.on() == 1, "one Call click, one call on the timeline"
    assert touches(bd_as_user) == before + 1, "and one touch"
    row = bd_db.execute("select * from bd.interactions where id = %s", (own["id"],)).fetchone()
    assert (row["provider"], row["external_id"], row["duration_s"]) == ("treadwell-recorder", "1:PC1-0101", 95)
    assert row["summary"] == "Call after the 15th." and row["outcome"] == "answered", "the person's own words stay"
    assert row["transcript"].startswith("Avery: Hi Dana")
    used = bd_db.execute("select * from bd.call_intents where id = %s", (intent["id"],)).fetchone()
    assert used["interaction_id"] == own["id"] and used["merged_at"] is not None


def test_the_persons_own_outcome_wins_over_the_automatic_one(calls, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    intent = click_call(bd_as_user)
    own = log_own_call(bd_as_user, "no_answer")["interaction"]
    body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0102", intent["id"])))
    assert (body["interaction_id"], body["outcome"]) == (own["id"], "no_answer")
    assert calls.on() == 1


def test_the_sheet_saved_after_the_recording_changes_that_call_instead_of_adding_one(calls, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    before = touches(bd_as_user)
    intent = click_call(bd_as_user)
    filed = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0103", intent["id"], segments=[], them=0)))
    assert filed["outcome"] == "no_answer"
    out = log_own_call(bd_as_user, "answered")
    assert out["interaction"]["id"] == filed["interaction_id"], "the sheet's save is the recorded call"
    assert out["interaction"]["outcome"] == "answered" and out["interaction"]["counts_as_touch"] is True
    assert out["recommendation"] is not None, "the sheet still gets its next step to confirm"
    assert calls.on() == 1 and touches(bd_as_user) == before + 1
    # Once joined, a later log of another call on the same contact is its own row.
    again = log_own_call(bd_as_user, "no_answer")
    assert again["interaction"]["id"] != filed["interaction_id"] and calls.on() == 2


DANA_TASK = 302                                  # Dana's open follow-up on Avery's live Friday batch


def task_state(db, tid=DANA_TASK):
    row = db.execute("select status, done_at, done_by from bd.tasks where id = %s", (tid,)).fetchone()
    return (row["status"], row["done_at"], row["done_by"])


@pytest.mark.parametrize("first", ["recording", "sheet"])
def test_a_recorded_call_leaves_this_weeks_row_open_whichever_is_saved_first(calls, bd_as_user, bd_client, bd_db,
                                                                             first):
    """#1011 (only Done closes a row): the recorder's own filing (recording first, file_upload) and the
    recorder's join (the sheet saved second, join_own_log) both leave Dana's row open on This Week; the
    sheet's answer carries `task: null`. Saved the other way round (the sheet first, then the
    recording joins it) it stays open too."""
    key, _ = make_key(bd_as_user)
    assert task_state(bd_db) == ("open", None, None)
    intent = click_call(bd_as_user)
    if first == "recording":
        filed = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0111", intent["id"])))
        assert filed["result"] == "interaction_created"
        assert task_state(bd_db) == ("open", None, None)
        out = log_own_call(bd_as_user, "answered")              # the join
        assert out["interaction"]["id"] == filed["interaction_id"]
    else:
        out = log_own_call(bd_as_user, "answered")
        filed = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0112", intent["id"])))
        assert filed["result"] == "interaction_updated"
    assert out["task"] is None
    assert task_state(bd_db) == ("open", None, None)
    assert calls.on() == 1


def test_a_call_logged_before_the_click_or_on_another_contact_is_not_joined(calls, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    earlier = log_own_call(bd_as_user, "no_answer")["interaction"]
    bd_db.execute("update bd.interactions set created_at = bd_now() - interval '10 minutes' where id = %s",
                  (earlier["id"],))
    other = log_own_call(bd_as_user, "answered", contact=MARISA)["interaction"]
    intent = click_call(bd_as_user)
    body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0104", intent["id"])))
    assert body["result"] == "interaction_created" and body["interaction_id"] not in (earlier["id"], other["id"])
    assert calls.on() == 2 and calls.on(contact=MARISA) == 1
    # A backdated entry saved after the recording is another call, not this one.
    log_own_call(bd_as_user, "answered", occurred_at="2026-11-02T09:00:00-06:00")
    assert calls.on() == 3


# ── review findings (#846): an unmatched recorded call can be attached ───────────────────────────
def test_an_unmatched_recorded_call_says_who_recorded_it_what_number_and_how_it_went(bd_seeded, bd_as_user,
                                                                                    bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    intent = click_call(bd_as_user)
    ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0201", intent["id"])))
    vm = [{"speaker": "them", "start": 2.0, "end": 9.0, "text": "You've reached Dana. Leave a message after the tone."},
          {"speaker": "me", "start": 10.0, "end": 70.0, "text": "Hi Dana, Avery at Treadwell, about the sample board."}]
    # The same intent again (already used): unmatched, with that intent's number.
    body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0202", intent["id"], segments=vm,
                                                                         me=60.0, them=7.0, length=72)))
    assert (body["result"], body["outcome"]) == ("unmatched", "voicemail")
    listed = ok(bd_as_user(CASEY).get("/api/bd/admin/unmatched-calls"))["items"]
    u = [x for x in listed if x["id"] == body["unmatched_call_id"]][0]
    assert u["from_e164"] == "+19135550101"
    assert u["user"] == {"id": AVERY, "name": "Avery Quill"} and u["outcome"] == "voicemail"
    assert u["transcript_preview"].startswith("Them: You've reached Dana.")
    # Attached with no outcome given: the computed one, and the call is Avery's.
    got = ok(bd_as_user(CASEY).post("/api/bd/admin/unmatched-calls/%d/attach" % u["id"], json={"contact_id": DANA}))
    i = got["interaction"]
    assert (i["kind"], i["outcome"], i["counts_as_touch"]) == ("voicemail", "voicemail", False)
    assert i["user"] == {"id": AVERY, "name": "Avery Quill"}


def test_someone_elses_intent_gives_an_unmatched_call_no_number(bd_seeded, bd_as_user, bd_client):
    key, _ = make_key(bd_as_user)
    blairs = click_call(bd_as_user, who=BLAIR, contact=MARISA, phone="816.555.0103")
    body = ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0203", blairs["id"])))
    listed = ok(bd_as_user(CASEY).get("/api/bd/admin/unmatched-calls"))["items"]
    u = [x for x in listed if x["id"] == body["unmatched_call_id"]][0]
    assert u["from_e164"] is None and u["user"] == {"id": AVERY, "name": "Avery Quill"}
    assert u["outcome"] == "answered"


# ── review findings (#846): only the latest Call click is recorded ───────────────────────────────
def test_a_double_click_makes_one_intent(bd_seeded, bd_as_user, bd_db):
    a = click_call(bd_as_user)
    b = click_call(bd_as_user)
    assert a["id"] == b["id"] and count(bd_db, "bd.call_intents") == 1
    # Three seconds on, or another contact, is another click.
    bd_db.execute("update bd.call_intents set created_at = bd_now() - interval '4 seconds'")
    c = click_call(bd_as_user)
    d = click_call(bd_as_user, contact=MARISA, phone="816.555.0103")
    assert len({a["id"], c["id"], d["id"]}) == 3


def test_a_used_intent_retires_the_clicks_made_before_its_recording_ended(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    older = click_call(bd_as_user, contact=MARISA, phone="816.555.0103")
    bd_db.execute("update bd.call_intents set created_at = bd_now() - interval '20 seconds' where id = %s",
                  (older["id"],))
    calling = click_call(bd_as_user)
    assert ok(bd_client.get(POLL, headers=bearer(key)))["call_intent"]["id"] == calling["id"]
    during = click_call(bd_as_user, contact=MARISA, phone="816.555.0103")     # clicked while it was busy
    assert during["id"] != older["id"]
    ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC1-0301", calling["id"])))
    assert ok(bd_client.get(POLL, headers=bearer(key)))["call_intent"] is None, \
        "no Call click is waiting: nothing arms the recorder"
    bd_db.execute("update bd.call_intents set created_at = created_at - interval '5 seconds'")
    fresh = click_call(bd_as_user, contact=MARISA, phone="816.555.0103")
    assert ok(bd_client.get(POLL, headers=bearer(key)))["call_intent"]["id"] == fresh["id"]


# ── review findings (#846): one person's call id is not another's ────────────────────────────────
def test_two_recorders_may_send_the_same_call_id(bd_seeded, bd_as_user, bd_client, bd_db):
    avery_key, _ = make_key(bd_as_user)
    blair_key, _ = make_key(bd_as_user, user_id=BLAIR, label="Blair's laptop")
    a = ok(bd_client.post(UPLOAD, headers=bearer(avery_key), json=recorded("PC-0007", click_call(bd_as_user)["id"])))
    b_intent = click_call(bd_as_user, who=BLAIR, contact=MARISA, phone="816.555.0103")
    b = ok(bd_client.post(UPLOAD, headers=bearer(blair_key), json=recorded("PC-0007", b_intent["id"])))
    assert a["result"] == b["result"] == "interaction_created" and b["duplicate"] is False
    assert a["interaction_id"] != b["interaction_id"]
    rows = bd_db.execute("select user_id, contact_id from bd.interactions where provider = 'treadwell-recorder'"
                         " order by id").fetchall()
    assert [(r["user_id"], r["contact_id"]) for r in rows] == [(AVERY, DANA), (BLAIR, MARISA)]
    again = ok(bd_client.post(UPLOAD, headers=bearer(blair_key), json=recorded("PC-0007", b_intent["id"])))
    assert again["duplicate"] is True and again["interaction_id"] == b["interaction_id"]


# ── review findings (#846): a recorder clock that runs ahead ─────────────────────────────────────
def test_a_call_in_the_future_is_refused(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    body = recorded("PC1-0401", click_call(bd_as_user)["id"])
    body["started_at"], body["ended_at"] = at(3600), at(3700)
    got = envelope(bd_client.post(UPLOAD, headers=bearer(key), json=body), 400, "bad_request")
    assert set(got["fields"]) == {"started_at", "ended_at"}
    assert count(bd_db, "bd.integration_events") == 0
    # A clock a minute or two ahead is allowed.
    body["recorder_call_id"], body["started_at"], body["ended_at"] = "PC1-0402", at(-30), at(120)
    assert ok(bd_client.post(UPLOAD, headers=bearer(key), json=body))["result"] == "interaction_created"


# ── review findings (#846): the body is read only for a good key, and only so much ───────────────
def test_a_body_is_not_read_without_a_key(bd_seeded, bd_client):
    junk = b"{" * (5 * 1024 * 1024)                       # not JSON, and far over the limit
    r = bd_client.post(UPLOAD, content=junk, headers={"Content-Type": "application/json"})
    envelope(r, 401, "unauthenticated", NO_KEY)


def test_an_oversized_body_is_refused_before_it_is_parsed(bd_seeded, bd_as_user, bd_client, bd_db):
    key, _ = make_key(bd_as_user)
    junk = b"{" * (5 * 1024 * 1024)
    headers = dict(bearer(key), **{"Content-Type": "application/json"})
    envelope(bd_client.post(UPLOAD, content=junk, headers=headers), 413, "bad_request")
    envelope(bd_client.post(UPLOAD, content=b"{nope", headers=headers), 400, "bad_request",
             "The request body is not valid JSON.")
    got = envelope(bd_client.post(UPLOAD, content=b"[1, 2]", headers=headers), 400, "bad_request")
    assert got["fields"] == {"body": "Send a JSON object."}
    assert count(bd_db, "bd.integration_events") == 0
