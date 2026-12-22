"""The new Maintenance clock and maintenance tries while due (#994, spec #988: BD auto email 6/7; GLOSSARY.md
"Maintenance account", "Maintenance follow-up").

A maintenance person's 120 days run from their CLOCK: the latest of their last Real conversation (a live talk, or
an email or text they sent us), the last round's email To them (a saved No-answer email or header Draft email, or
our own "I sent it" email that reached the count) and, dated before release day only, their last follow-up of any
kind but a note. With no release day every follow-up counts, as before #994. At a Maintenance account a try counts
toward the No-answer email only on or after the person's follow-up date. The rule lives in ONE place on each side:
contacts_summary and bd_no_answer_walk (backend/bd/migrations/036_maintenance_clock.sql) on the server, and
BDCore.maintenanceClockAt / deriveContact / maintenanceTryCounts (frontend/bd/js/bd-core.js) on the page. Each
table below runs through BOTH sides and must give the same answer.

Everything is invented (Clock Co, Pat Example).
"""
from __future__ import annotations

import datetime as dt
import json

import pytest

from bd import no_answer
from _node import last_json_line, require_node, run_node
from test_bd_core_js import CORE, HARNESS

TODAY = "2026-11-04"          # a Wednesday
RELEASE = "2026-11-03"

# A history is a list of "token:day", each at 16:00 UTC (10 or 11 AM Central, the same day):
#   live   an answered call (a Real conversation)
#   in     an email they sent us (a Real conversation)
#   vm     a voicemail we left (an Unanswered try)
#   out    an email we sent, logged "I sent it" (an Unanswered try)
#   saved  a saved No-answer email To them
#   own    an "I sent it" email that reaches the count (on the server the walk finds it; the page is handed it)
# Expected: (maintenance_clock_at's Central day, maintenance_due_date, maintenance_due).
# (case id, history, release day, cadence_from, start_week, expected)
CLOCK_CASES = [
    ("nothing_logged_is_due_with_no_date", [], RELEASE, None, None, (None, None, True)),
    ("our_voicemail_after_release_day_restarts_nothing", ["vm:2026-11-03"], RELEASE, None, None, (None, None, True)),
    ("our_email_after_release_day_restarts_nothing", ["out:2026-11-04"], RELEASE, None, None, (None, None, True)),
    ("a_voicemail_before_release_day_restarts_it_the_old_way", ["vm:2026-10-01"], RELEASE, None, None,
     ("2026-10-01", "2027-01-29", False)),
    ("an_email_before_release_day_restarts_it_the_old_way", ["out:2026-10-01"], RELEASE, None, None,
     ("2026-10-01", "2027-01-29", False)),
    ("a_live_talk_restarts_it", ["live:2026-11-04"], RELEASE, None, None, ("2026-11-04", "2027-03-04", False)),
    ("an_email_they_sent_restarts_it", ["in:2026-11-02", "vm:2026-11-04"], RELEASE, None, None,
     ("2026-11-02", "2027-03-02", False)),
    ("the_saved_email_restarts_it", ["live:2026-06-01", "vm:2026-11-03", "saved:2026-11-04"], RELEASE, None, None,
     ("2026-11-04", "2027-03-04", False)),
    ("an_old_live_talk_then_our_voicemail_stays_due", ["live:2026-06-01", "vm:2026-11-04"], RELEASE, None, None,
     ("2026-06-01", "2026-09-29", True)),
    ("our_own_email_that_reached_the_count_restarts_it", ["vm:2026-11-04", "own:2026-11-04"], RELEASE, None, None,
     ("2026-11-04", "2027-03-04", False)),
    ("with_no_release_day_every_follow_up_restarts_it", ["live:2026-06-01", "vm:2026-10-01"], None, None, None,
     ("2026-10-01", "2027-01-29", False)),
    ("the_restore_day_still_holds_it_back", ["live:2026-06-01"], RELEASE, "2026-10-15", None,
     ("2026-06-01", "2027-02-12", False)),
    ("the_start_week_still_holds_it_back", ["live:2026-06-01"], RELEASE, None, "2026-11-16",
     ("2026-06-01", "2026-11-16", False)),
    ("a_live_talk_dated_tomorrow_is_not_read_yet", ["live:2026-11-05"], RELEASE, None, None, (None, None, True)),
]

_KINDS = {"live": ("call", "answered", None), "in": ("email", None, "in"), "vm": ("voicemail", "voicemail", "out"),
          "out": ("email", None, "out"), "own": ("email", None, "out")}


def _ts(day):
    return day + "T16:00:00Z"


def _iso_day(v):
    return None if v is None else v.astimezone(dt.timezone(dt.timedelta(hours=-6))).date().isoformat()


def _setup(db, history, release, fresh, start, n):
    if release:
        db.execute("insert into settings (key, value) values ('no_answer_tries_from', to_jsonb(%s::text))"
                   " on conflict (key) do update set value = excluded.value", (release,))
    else:
        db.execute("delete from settings where key = 'no_answer_tries_from'")
    owner = db.execute("insert into users (email, name, role) values (%s, 'Avery Example', 'salesperson')"
                       " returning id", ("avery%d@example.com" % n,)).fetchone()["id"]
    co = db.execute("insert into companies (name, normalized_name, cadence_from, start_week) values (%s, %s, %s, %s)"
                    " returning id", ("Clock Co %d" % n, "clock co %d" % n, fresh, start)).fetchone()["id"]
    cid = db.execute("insert into contacts (company_id, name, category, owner_id, confirmed) values"
                     " (%s, %s, 'maintenance', %s, true) returning id",
                     (co, "Pat Example %d" % n, owner)).fetchone()["id"]
    last = None
    for h in history:
        token, day = h.split(":")
        if token == "saved":
            db.execute("insert into no_answer_emails (company_id, contact_id, owner_id, try_interaction_id, week_start,"
                       " saved_at, saved_by, gmail_draft_id) values (%s, %s, %s, %s, %s, %s, %s, 'r-1')",
                       (co, cid, owner, last, "2026-11-02", _ts(day), owner))
            continue
        kind, outcome, direction = _KINDS[token]
        last = db.execute("insert into interactions (contact_id, kind, outcome, direction, occurred_at, provider)"
                          " values (%s, %s, %s, %s, %s, 'manual') returning id",
                          (cid, kind, outcome, direction, _ts(day))).fetchone()["id"]
    return co, cid


def _view(db, cid):
    r = db.execute("select maintenance_clock_at, maintenance_due_date, maintenance_due from contacts_summary"
                   " where id = %s", (cid,)).fetchone()
    return (_iso_day(r["maintenance_clock_at"]), r["maintenance_due_date"].isoformat() if r["maintenance_due_date"]
            else None, r["maintenance_due"])


@pytest.mark.parametrize("case, history, release, fresh, start, want", CLOCK_CASES, ids=[c[0] for c in CLOCK_CASES])
def test_the_view(bd_db, bd_today, case, history, release, fresh, start, want):
    bd_today(TODAY)
    _, cid = _setup(bd_db, history, release, fresh, start, 0)
    assert _view(bd_db, cid) == want


def _js_contact(cid, fresh, start):
    return {"id": cid, "name": "Person %d" % cid, "category": "maintenance", "frequency_per_year": 3,
            "confirmed": True, "importance": 1, "start_week": start, "cadence_from": fresh}


def _js_inputs(cid, history, release, first_id):
    acts, emails = [], []
    for k, h in enumerate(history):
        token, day = h.split(":")
        if token in ("saved", "own"):
            emails.append(_ts(day))
        if token == "saved":
            continue
        kind, outcome, direction = _KINDS[token]
        acts.append({"id": first_id + k, "contact_id": cid, "kind": kind, "outcome": outcome, "direction": direction,
                     "occurred_at": _ts(day), "counts_as_touch": outcome == "answered"})
    return acts, {"release_day": release, "round_emails": emails}


def _harness(cases, tmp_path):
    require_node()
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, proc.stderr
    out = last_json_line(proc.stdout)
    assert out["vm_disagrees"] == []
    return out["results"]


def test_the_page_gives_the_same_answers(tmp_path):
    js = []
    for n, (_, history, release, fresh, start, _) in enumerate(CLOCK_CASES):
        acts, inputs = _js_inputs(n + 1, history, release, 10000 + 10 * n)
        js.append({"id": "c:%d" % n, "fn": "deriveContact",
                   "args": [_js_contact(n + 1, fresh, start), acts, TODAY, "quarterly", None, inputs]})
    res = _harness(js, tmp_path)
    got = []
    for n in range(len(CLOCK_CASES)):
        r = res["c:%d" % n]
        clock = r["maintenance_clock_at"]
        got.append((_iso_day(dt.datetime.fromisoformat(clock.replace("Z", "+00:00"))) if clock else None,
                    r["maintenance_due_date"], r["maintenance_due"]))
    assert got == [c[5] for c in CLOCK_CASES]


def test_without_clock_inputs_the_page_keeps_the_old_rule(tmp_path):
    """deriveContact's old callers pass no clock inputs: no release day, so our voicemail restarts it."""
    acts = [{"id": 1, "contact_id": 1, "kind": "voicemail", "outcome": "voicemail", "direction": "out",
             "occurred_at": _ts("2026-11-03"), "counts_as_touch": False}]
    r = _harness([{"id": "old", "fn": "deriveContact", "args": [_js_contact(1, None, None), acts, TODAY]}],
                 tmp_path)["old"]
    assert (r["maintenance_due_date"], r["maintenance_due"]) == ("2027-03-03", False)


# ── maintenance tries while due ────────────────────────────────────────────────────────────────────────
# A Maintenance account's one person, with (their last live talk or None), and one voicemail we left on the try
# day (today). Expected: whether it counts (the No-answer email's `tries` count 1, else 0).
# (case id, last live talk, try day, follow-up date, counts)
TRY_CASES = [
    ("never_followed_up_counts", None, TODAY, None, True),
    ("the_day_before_the_due_date_does_not", "2026-08-20", "2026-12-17", "2026-12-18", False),
    ("the_due_date_itself_counts", "2026-08-20", "2026-12-18", "2026-12-18", True),
    ("long_after_the_due_date_counts", "2026-06-01", TODAY, "2026-09-29", True),
    ("just_talked_does_not", "2026-11-02", TODAY, "2027-03-02", False),
]


@pytest.mark.parametrize("case, live, day, due, counts", TRY_CASES, ids=[c[0] for c in TRY_CASES])
def test_the_server_counts_a_try_only_while_the_person_is_due(bd_db, bd_today, case, live, day, due, counts):
    bd_today(day)
    co, cid = _setup(bd_db, ["live:%s" % live] if live else [], "2026-08-01", None, None, 0)
    assert _view(bd_db, cid)[1] == due
    bd_db.execute("insert into interactions (contact_id, kind, outcome, direction, occurred_at, provider)"
                  " values (%s, 'voicemail', 'voicemail', 'out', %s, 'manual')", (cid, day + "T15:00:00Z"))
    assert no_answer.load(bd_db, [co])[co]["tries"] == {"count": 1 if counts else 0, "needed": 2}


def test_the_page_counts_the_same_tries(tmp_path):
    res = _harness([{"id": "t:%d" % n, "fn": "maintenanceTryCounts", "args": [due, day + "T15:00:00Z"]}
                    for n, (_, _, day, due, _) in enumerate(TRY_CASES)], tmp_path)
    assert [res["t:%d" % n] for n in range(len(TRY_CASES))] == [c[4] for c in TRY_CASES]


# ── release day as the database reads it ───────────────────────────────────────────────────────────────
# bd_no_answer_release(): settings.no_answer_tries_from as a date, or null when it is missing or not a real
# YYYY-MM-DD date (nothing counts then). (stored jsonb or None for no entry, the date it reads)
RELEASE_READS = [
    ('"2026-11-03"', dt.date(2026, 11, 3)),
    ('"2024-02-29"', dt.date(2024, 2, 29)),
    ('"2026-12-31"', dt.date(2026, 12, 31)),
    ('"2026-02-29"', None),
    ('"2026-02-30"', None),
    ('"2026-04-31"', None),
    ('"2026-13-01"', None),
    ('"2026-00-10"', None),
    ('"0000-01-01"', None),
    ('"2026-11-3"', None),
    ('"11/03/2026"', None),
    ('"2026-11-03T10:00"', None),
    ('5', None),
    ('null', None),
    (None, None),
]


@pytest.mark.parametrize("stored, want", RELEASE_READS, ids=[str(r[0]) for r in RELEASE_READS])
def test_release_day_is_read_as_a_real_date_or_nothing(bd_db, stored, want):
    bd_db.execute("delete from settings where key = 'no_answer_tries_from'")
    if stored is not None:
        bd_db.execute("insert into settings (key, value) values ('no_answer_tries_from', %s::jsonb)", (stored,))
    assert bd_db.execute("select bd_no_answer_release() as d").fetchone()["d"] == want
