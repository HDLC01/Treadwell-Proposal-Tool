"""The Nightly search (#1069, spec #1064; GLOSSARY.md "Nightly search", "Unconfirmed email", "Unconfirmed
phone") at the server seam: the real app, a real Postgres, Claude faked at the runner (test_bd_find_email.py's
FakeClaude), and the nightly worker ticked with a set clock.

The nightly worker (bd/nightly_search.py) queues ONE automatic Find email run at a time, inside the night's
window (1 AM to 5 AM Central by default), at most 10 a night; Find email's own worker (bd/find_email_worker.py)
runs it, and in the transaction that keeps the results puts the best result into each still-empty field as an
Unconfirmed email or phone (bd/find_email.py, _fill).

Contacts are made eligible by blanking fixture contacts' email or phone by SQL, as the Find email tests do.
The fixture seed (bd/ops/fixture_seed.py); the clock is Thu 2026-11-05, so the week is Mon 2026-11-02, the
week the seed's This Week rows are on (301 Hal 30, 302 Dana 21, 303 Priya 25, 304 Rory 22, 305 Sam 28).
    Avery Quill (1, salesperson, avery.quill@example.com) owns 21 23 25 27 30 31 (30, 31 maintenance)
    Blair Fenn (2, salesperson, blair.fenn@example.com) owns 22 24 26 28 33 (33 is a Possible duplicate)
    Devon Hale (4, manager) owns 29; 32 Wes Calder is nobody's
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import threading
import time

import pytest

from bd import bizdate, config as bd_config, db, find_email, find_email_worker, ledger, nightly_search
from test_bd_find_email import AVERY, BLAIR, FakeClaude, ok, url

DANA, RORY, MARISA, THEO, PRIYA, OWEN, LENA, SAM, INES, HAL, NORA, WES, DUP = (21, 22, 23, 24, 25, 26, 27, 28, 29,
                                                                             30, 31, 32, 33)
NIGHT = "2026-11-05T01:30:00-06:00"          # Thursday, 1:30 AM Central
REPO = pathlib.Path(__file__).resolve().parents[2]

TEAM_PAGE = "https://cottonwoodpaving.example.com/about/team"
CONTACT_PAGE = "https://cottonwoodpaving.example.com/contact"
PAGE_EMAIL = "marisa.cole@cottonwoodpaving.example.com"
GUESS_EMAIL = "mcole@cottonwoodpaving.example.com"
NOTHING = {"results": []}


def guess(value=GUESS_EMAIL, source=TEAM_PAGE):
    """A likely email built from the address pattern on the company's own website (Marisa and Theo have no
    co-worker with a company email, so a guess needs a page behind it: find_email.check_reply)."""
    return {"kind": "email", "value": value, "source": source, "found": False,
            "reason": "Built from the address pattern on the company's website."}


def page_email(value=PAGE_EMAIL, source=TEAM_PAGE):
    return {"kind": "email", "value": value, "source": source, "found": True,
            "reason": "Listed on the company's team page as Owner."}


def page_phone(value="816-555-0142", source=CONTACT_PAGE, reason="Her direct line on the team page."):
    return {"kind": "phone", "value": value, "source": source, "found": True, "reason": reason}


# ── the clock and the switches ───────────────────────────────────────────────────────────────────
@pytest.fixture
def at(monkeypatch, bd_today):
    """Move BD's clock (BD_NOW, BD's today) to a Central moment, and give the worker the same moment."""
    def move(moment):
        monkeypatch.setenv("BD_NOW", moment)
        bd_today(moment[:10])
        return lambda: bizdate.parse_ts(moment)
    yield move
    monkeypatch.delenv("BD_NOW", raising=False)


@pytest.fixture
def night(bd_seeded, at, monkeypatch):
    """BD, Find email and the nightly switch on, every owner allowed, the clock at 1:30 AM on Thursday. Returns
    the worker's clock."""
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_OWNERS", "everyone")
    return at(NIGHT)


def blank(bd_db, field, *cids):
    for cid in cids:
        bd_db.execute("update bd.contacts set " + field + " = null where id = %s", (cid,))


def queue(clock):
    """One look by a fresh nightly worker (a restart is a fresh worker)."""
    return nightly_search.Worker(clock=clock).tick()


def finish(claude):
    """Find email's worker runs what is queued."""
    return find_email_worker.Worker(runner=claude).tick()


def auto_runs(bd_db, cid=None):
    sql = "select * from bd.find_runs where automatic"
    if cid is not None:
        return bd_db.execute(sql + " and contact_id = %s order by id", (cid,)).fetchall()
    return bd_db.execute(sql + " order by id").fetchall()


def contact_row(bd_db, cid):
    return dict(bd_db.execute("select * from bd.contacts where id = %s", (cid,)).fetchone())


def details(bd_db, cid):
    return [(r["kind"], r["value"], r["status"]) for r in bd_db.execute(
        "select kind, value, status from bd.found_details where contact_id = %s order by id", (cid,)).fetchall()]


def search_night(clock, claude=None, limit=20):
    """Queue and run until the night has nothing more to queue. Returns the contacts searched, in order."""
    searched = []
    for _ in range(limit):
        made = queue(clock)
        if made is None:
            break
        searched.append(made["contact_id"])
        finish(claude or FakeClaude(NOTHING))
    return searched


# ── switches ─────────────────────────────────────────────────────────────────────────────────────
def test_the_nightly_switch_is_off_by_default_and_listed_in_the_env_example_and_both_compose_files(monkeypatch):
    monkeypatch.delenv("BD_NIGHTLY_SEARCH_ENABLED", raising=False)
    monkeypatch.delenv("BD_NIGHTLY_SEARCH_OWNERS", raising=False)
    bd_config.reload()
    try:
        assert bd_config.BD_NIGHTLY_SEARCH_ENABLED is False and bd_config.BD_NIGHTLY_SEARCH_OWNERS == ""
    finally:
        monkeypatch.undo()
        bd_config.reload()
    example = (REPO / "backend" / ".env.example").read_text(encoding="utf-8")
    assert "\nBD_NIGHTLY_SEARCH_ENABLED=\n" in example.replace("\r\n", "\n")
    assert "\nBD_NIGHTLY_SEARCH_OWNERS=\n" in example.replace("\r\n", "\n")
    for compose in ("docker-compose.yml", "docker-compose.staging.yml"):
        text = (REPO / compose).read_text(encoding="utf-8")
        assert "- BD_NIGHTLY_SEARCH_ENABLED=${BD_NIGHTLY_SEARCH_ENABLED:-off}" in text, compose
        assert "- BD_NIGHTLY_SEARCH_OWNERS=${BD_NIGHTLY_SEARCH_OWNERS:-}" in text, compose


@pytest.mark.parametrize("bd_on, find_on, nightly_on, runs", [
    (True, True, True, True),
    (True, True, False, False),       # the nightly switch off: nothing, even with Find email on
    (True, False, True, False),       # Find email off: nothing, even with the nightly switch on
    (False, True, True, False),
])
def test_it_runs_only_with_bd_find_email_and_the_nightly_switch_all_on(night, bd_db, monkeypatch, bd_on, find_on,
                                                                      nightly_on, runs):
    blank(bd_db, "email", MARISA)
    monkeypatch.setattr(bd_config, "BD_ENABLED", bd_on)
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", find_on)
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_ENABLED", nightly_on)
    assert (queue(night) is not None) is runs
    assert len(auto_runs(bd_db)) == (1 if runs else 0)


def test_switched_off_a_look_never_opens_the_database(monkeypatch):
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_ENABLED", False)

    def no_db():
        raise AssertionError("the database was opened")

    monkeypatch.setattr(nightly_search.db, "connect", no_db)
    assert queue(lambda: bizdate.parse_ts(NIGHT)) is None


def test_with_the_switch_on_and_no_owner_list_and_no_everyone_nothing_runs(night, bd_db, monkeypatch):
    blank(bd_db, "email", MARISA)
    for value in ("", "  ", ",", "not-an-email"):
        monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_OWNERS", value)
        assert queue(night) is None, value
    assert auto_runs(bd_db) == []


def test_the_owner_list_keeps_the_run_to_listed_owners_contacts(night, bd_db, monkeypatch):
    blank(bd_db, "phone", DANA, RORY, INES, WES)                 # Avery's, Blair's, Devon's, nobody's
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_OWNERS", " Blair.Fenn@Example.com , devon.hale@example.com")
    assert sorted(search_night(night)) == [RORY, INES]


def test_everyone_takes_every_owners_contacts_and_the_unowned_ones(night, bd_db):
    blank(bd_db, "phone", DANA, RORY, INES, WES)
    assert sorted(search_night(night)) == [DANA, RORY, INES, WES]


def test_a_database_behind_the_code_queues_nothing(night, bd_db, monkeypatch, caplog):
    blank(bd_db, "email", MARISA)
    monkeypatch.setattr(ledger, "ledger_behind", lambda conn: True)
    with caplog.at_level("WARNING", logger="bd.nightly_search"):
        assert queue(night) is None
    assert auto_runs(bd_db) == [] and "not up to date" in caplog.text


def test_the_worker_never_starts_under_pytest(night, monkeypatch):
    find_email_worker.set_runner(lambda *a: NOTHING)
    try:
        assert nightly_search.ensure_started() is False
        assert nightly_search.current() is None
    finally:
        find_email_worker.set_runner(None)


def test_ensure_started_starts_one_worker_outside_pytest_and_only_with_a_runner(night, monkeypatch):
    started = []
    monkeypatch.setattr(nightly_search, "_under_pytest", lambda: False)
    monkeypatch.setattr(nightly_search, "start", lambda **kw: started.append(kw) or object())
    assert nightly_search.ensure_started() is False and started == []     # no web-only runner handed in
    find_email_worker.set_runner(lambda *a: NOTHING)
    try:
        assert nightly_search.ensure_started() is True and len(started) == 1
        monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_ENABLED", False)
        assert nightly_search.ensure_started() is False and len(started) == 1
    finally:
        find_email_worker.set_runner(None)


def test_a_look_that_fails_is_counted_and_never_raises(night, monkeypatch, caplog):
    def boom(*a, **kw):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(nightly_search, "queue_next", boom)
    w = nightly_search.Worker(clock=night)
    with caplog.at_level("WARNING", logger="bd.nightly_search"):
        assert w.tick() is None
    assert w.failures == 1 and w.ticks == 1
    assert "RuntimeError" in caplog.text and "went away" not in caplog.text


# ── the night's window, in Central time ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("moment, queued", [
    ("2026-11-05T00:59:59-06:00", False),
    ("2026-11-05T01:00:00-06:00", True),
    ("2026-11-05T04:59:59-06:00", True),
    ("2026-11-05T05:00:00-06:00", False),        # nothing is queued after 5 AM
    ("2026-11-05T14:00:00-06:00", False),        # a missed night is not made up during the day
    ("2026-11-05T07:30:00+00:00", True),         # 1:30 AM Central, given in UTC: judged in Central
    ("2026-11-05T01:30:00+00:00", False),        # 7:30 PM Central the day before
])
def test_it_queues_only_inside_the_nights_window_judged_in_central_time(bd_seeded, at, bd_db, monkeypatch, moment,
                                                                       queued):
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_OWNERS", "everyone")
    clock = at(moment)
    blank(bd_db, "email", MARISA)
    assert (queue(clock) is not None) is queued


def test_the_window_comes_from_its_two_settings(night, bd_db, at, monkeypatch):
    blank(bd_db, "email", MARISA)
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_START_HOUR", 2)
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_END_HOUR", 3)
    assert queue(night) is None                                  # 1:30 is before 2 AM now
    assert queue(at("2026-11-05T02:10:00-06:00")) is not None


def test_two_workers_at_once_queue_one_run_the_database_lock_is_held(night, bd_db):
    blank(bd_db, "email", MARISA, THEO)
    bd_db.execute("select pg_advisory_lock(%s)", (nightly_search.LOCK,))
    try:
        assert queue(night) is None                              # another process holds the night's lock
    finally:
        bd_db.execute("select pg_advisory_unlock(%s)", (nightly_search.LOCK,))
    assert queue(night) is not None


# ── how many, and one at a time ──────────────────────────────────────────────────────────────────
def test_only_one_automatic_run_is_queued_at_a_time(night, bd_db):
    blank(bd_db, "email", MARISA, THEO, PRIYA)
    first = queue(night)
    assert queue(night) is None and queue(night) is None         # the last one has not ended
    assert [r["state"] for r in auto_runs(bd_db)] == ["queued"]
    finish(FakeClaude(NOTHING))
    second = queue(night)
    assert second is not None and second["contact_id"] != first["contact_id"]
    assert len(auto_runs(bd_db)) == 2


def test_never_more_than_10_in_one_night_even_after_a_restart_and_a_new_contact_joins_a_later_night(
        night, bd_db, at):
    blank(bd_db, "phone", *range(21, 33))                        # 12 eligible (33 is a Possible duplicate)
    first = search_night(night, limit=4)                         # one worker does 4, then the app restarts
    assert len(first) == 4
    rest = search_night(at("2026-11-05T03:15:00-06:00"))         # a fresh worker, later the same night
    assert len(first) + len(rest) == 10
    assert len(set(first + rest)) == 10
    assert len(auto_runs(bd_db)) == 10                           # the count lives in the database

    blank(bd_db, "email", DUP)
    bd_db.execute("update bd.contacts set duplicate_of = null where id = %s", (DUP,))   # now eligible too
    later = search_night(at("2026-11-06T01:05:00-06:00"))
    assert sorted(later) == sorted(set(range(21, 34)) - set(first + rest))


def test_automatic_runs_have_no_starter_and_leave_every_persons_limits_untouched(night, bd_db, bd_as_user):
    blank(bd_db, "phone", *range(21, 33))
    assert len(search_night(night)) == 10
    assert [r["started_by"] for r in auto_runs(bd_db)] == [None] * 10
    # Avery's 5 a minute (and 50 a day) are all still hers, in the same minute as the night's runs.
    blank(bd_db, "email", THEO, OWEN, SAM, INES, DUP)
    avery = bd_as_user(AVERY)
    for cid in (THEO, OWEN, SAM, INES, DUP):
        assert ok(avery.post(url(cid)))["started"] is True, cid


# ── who is searched ──────────────────────────────────────────────────────────────────────────────
def test_missing_email_missing_phone_and_missing_both_are_picked_and_maintenance_too(night, bd_db):
    blank(bd_db, "email", MARISA, HAL)                          # HAL is a Maintenance contact
    blank(bd_db, "phone", LENA)
    blank(bd_db, "email", PRIYA)
    blank(bd_db, "phone", PRIYA)
    assert sorted(search_night(night)) == [MARISA, PRIYA, LENA, HAL]


def test_archived_duplicate_flagged_and_already_searched_contacts_are_skipped(night, bd_db):
    blank(bd_db, "email", MARISA, THEO, OWEN, LENA)
    blank(bd_db, "phone", DUP)                                   # already blank in the seed: a Possible duplicate
    # Archived account (#1017, migration 028): the company's mark puts everyone there to sleep.
    bd_db.execute("update bd.companies set archived_at = bd_now() where id = 13")          # Theo's
    bd_db.execute("update bd.contacts set duplicate_of = %s, duplicate_reason = 'Same phone' where id = %s",
                  (PRIYA, OWEN))
    bd_db.execute("insert into bd.find_runs (contact_id, automatic, state, started_at, finished_at)"
                  " values (%s, true, 'done', bd_now(), bd_now())", (LENA,))           # searched on its own before
    assert search_night(night) == [MARISA]


def test_a_contact_a_person_already_searched_is_still_searched(night, bd_db):
    """Settled question 3 (b): a person's search does not use up the contact's automatic one."""
    blank(bd_db, "email", MARISA)
    bd_db.execute("insert into bd.find_runs (contact_id, started_by, state, started_at, finished_at)"
                  " values (%s, %s, 'done', bd_now(), bd_now())", (MARISA, AVERY))
    assert search_night(night) == [MARISA]


def test_a_contact_with_a_search_open_is_left_for_this_look(night, bd_db, bd_as_user):
    blank(bd_db, "email", MARISA, THEO)
    ok(bd_as_user(AVERY).post(url(MARISA)))                     # a person's search is waiting
    made = queue(night)
    assert made["contact_id"] == THEO


def test_order_this_weeks_rows_first_then_bd_before_maintenance_then_oldest_first(night, bd_db):
    """Settled question 15. On this week's list: Rory 22 (BD) and Hal 30 (maintenance). Not on it: Lena 27 and
    Marisa 23 (BD; Lena added first) and Nora 31 (maintenance)."""
    blank(bd_db, "phone", MARISA, LENA, NORA, HAL, RORY)
    bd_db.execute("update bd.contacts set created_at = '2026-01-10 15:00:00+00' where id = %s", (LENA,))
    bd_db.execute("update bd.contacts set created_at = '2026-03-10 15:00:00+00' where id = %s", (MARISA,))
    bd_db.execute("update bd.contacts set created_at = '2025-05-10 15:00:00+00' where id = %s", (NORA,))
    assert search_night(night) == [RORY, HAL, LENA, MARISA, NORA]


# ── once only ────────────────────────────────────────────────────────────────────────────────────
def test_a_contact_whose_automatic_search_finished_is_never_queued_again(night, bd_db, at):
    blank(bd_db, "email", MARISA)
    assert search_night(night) == [MARISA]                       # found nothing
    assert search_night(at("2026-11-06T01:30:00-06:00")) == []
    assert search_night(at("2026-12-06T01:30:00-06:00")) == []
    assert [r["state"] for r in auto_runs(bd_db, MARISA)] == ["done"]


def test_a_failed_automatic_search_is_tried_again_on_a_later_night_up_to_3_times(night, bd_db, at):
    """Settled question 2: a failed or stopped run does not use up the contact's search; 3 failed tries and
    it is left for a person."""
    blank(bd_db, "email", MARISA)
    broken = FakeClaude(RuntimeError("the CLI fell over"))
    assert search_night(night, broken) == [MARISA]
    assert search_night(night, broken) == []                     # not again the same night
    assert search_night(at("2026-11-06T01:30:00-06:00"), broken) == [MARISA]
    assert search_night(at("2026-11-07T01:30:00-06:00"), broken) == [MARISA]
    assert search_night(at("2026-11-08T01:30:00-06:00"), broken) == []
    assert [r["state"] for r in auto_runs(bd_db, MARISA)] == ["failed"] * 3


def test_a_run_stopped_by_a_restart_does_not_use_up_the_search(night, bd_db, at):
    blank(bd_db, "email", MARISA)
    made = queue(night)
    bd_db.execute("update bd.find_runs set state = 'running', started_at = %s where id = %s",
                  ("2026-11-05T01:30:00-06:00", made["run_id"]))
    clock = at("2026-11-05T01:45:00-06:00")                      # the app stopped under it 15 minutes ago
    assert queue(clock) is None                                  # still open, so nothing new yet
    finish(FakeClaude(NOTHING))                                  # the next look fails it as stopped
    assert [r["state"] for r in auto_runs(bd_db, MARISA)] == ["failed"]
    assert search_night(at("2026-11-06T01:30:00-06:00"), FakeClaude({"results": [page_email()]})) == [MARISA]
    assert contact_row(bd_db, MARISA)["email"] == PAGE_EMAIL


def test_a_person_pressing_find_email_on_a_queued_automatic_search_skips_only_the_fill(night, bd_db, bd_as_user, at):
    """Settled question 4: the run keeps no starter and its automatic mark (never in the person's limits); its
    results stay as found details, nothing is filled, and the contact's automatic search is used up."""
    blank(bd_db, "email", MARISA)
    made = queue(night)
    pressed = ok(bd_as_user(AVERY).post(url(MARISA)))
    assert pressed["started"] is False and pressed["find_email"]["run"]["id"] == made["run_id"]
    finish(FakeClaude({"results": [page_email()]}))
    [run] = auto_runs(bd_db, MARISA)
    assert (run["state"], run["started_by"], run["automatic"]) == ("done", None, True)
    assert contact_row(bd_db, MARISA)["email"] is None
    assert details(bd_db, MARISA) == [("email", PAGE_EMAIL, "shown")]
    assert search_night(at("2026-11-06T01:30:00-06:00")) == []


def test_a_press_that_meets_a_nightly_run_queued_that_same_moment_still_skips_the_fill(night, bd_db, bd_as_user,
                                                                                       monkeypatch):
    """Settled question 4, at the same instant: the press saw no open search, then the nightly look queued one
    before the press's own insert. The press answers that run, so it marks it pressed too."""
    blank(bd_db, "email", MARISA)
    real = find_email._check_limits

    def nightly_queues_meanwhile(conn, user):
        real(conn, user)
        assert queue(night) is not None

    monkeypatch.setattr(find_email, "_check_limits", nightly_queues_meanwhile)
    pressed = ok(bd_as_user(AVERY).post(url(MARISA)))
    [run] = auto_runs(bd_db, MARISA)
    assert pressed["started"] is False and pressed["find_email"]["run"]["id"] == run["id"]
    finish(FakeClaude({"results": [page_email()]}))
    assert contact_row(bd_db, MARISA)["email"] is None
    assert details(bd_db, MARISA) == [("email", PAGE_EMAIL, "shown")]


# ── what is kept ─────────────────────────────────────────────────────────────────────────────────
def test_a_page_found_email_beats_a_guess_and_the_others_stay_shown(night, bd_db):
    blank(bd_db, "email", MARISA)
    search_night(night, FakeClaude({"results": [guess(), page_email()]}))
    c = contact_row(bd_db, MARISA)
    assert c["email"] == PAGE_EMAIL
    assert details(bd_db, MARISA) == [("email", GUESS_EMAIL, "shown"), ("email", PAGE_EMAIL, "filled")]


def test_a_guess_is_used_only_when_nothing_was_found_on_a_page_and_the_first_guess_wins(night, bd_db):
    blank(bd_db, "email", MARISA)
    second = "marisa.cole@cottonwoodpaving.example.com"
    search_night(night, FakeClaude({"results": [guess(), guess(second)]}))
    assert contact_row(bd_db, MARISA)["email"] == GUESS_EMAIL
    assert details(bd_db, MARISA) == [("email", GUESS_EMAIL, "filled"), ("email", second, "shown")]


def test_a_co_worker_pattern_guess_with_no_page_fills_when_nothing_was_found_on_a_page(night, bd_db, bd_as_user):
    """Lena (27) has co-workers at Bluestem (28 Sam, 29 Ines) who write first.last@bluestem.example.com: the
    guess built from that pattern names no page, and its hover reads "A guess from co-workers' emails"."""
    blank(bd_db, "email", LENA)
    search_night(night, FakeClaude({"results": [guess("lena.ortiz@bluestem.example.com", None)]}))
    assert contact_row(bd_db, LENA)["email"] == "lena.ortiz@bluestem.example.com"
    got = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % LENA))["contact"]["unconfirmed_email"]
    assert (got["source_url"], got["found"]) == (None, False)


def test_the_filled_email_is_lower_case_and_the_filled_phone_is_written_as_use_writes_it(night, bd_db):
    blank(bd_db, "email", MARISA)
    blank(bd_db, "phone", MARISA)
    search_night(night, FakeClaude({"results": [page_email("Marisa.Cole@CottonwoodPaving.example.com"),
                                                page_phone("816.555.0142")]}))
    c = contact_row(bd_db, MARISA)
    assert (c["email"], c["phone"], c["phone_e164"]) == (PAGE_EMAIL, "816-555-0142", "+18165550142")


def test_email_and_phone_are_filled_on_their_own(night, bd_db):
    blank(bd_db, "phone", MARISA)                                # her email stays
    search_night(night, FakeClaude({"results": [page_phone()]}))
    c = contact_row(bd_db, MARISA)
    assert c["email"] == "marisa@cottonwoodpaving.example.com" and c["phone"] == "816-555-0142"
    # Missing both: a page-found phone and only a guessed email: both filled.
    blank(bd_db, "email", THEO)
    blank(bd_db, "phone", THEO)
    search_night(night, FakeClaude({"results": [guess("tbanks@cottonwoodpaving.example.com"),
                                                page_phone("816-555-0144")]}))
    c = contact_row(bd_db, THEO)
    assert (c["email"], c["phone"]) == ("tbanks@cottonwoodpaving.example.com", "816-555-0144")
    assert [s for _k, _v, s in details(bd_db, THEO)] == ["filled", "filled"]


def test_a_phone_guess_never_fills_the_field(night, bd_db):
    """Settled question 6: phones only when found on a page."""
    blank(bd_db, "phone", MARISA)
    search_night(night, FakeClaude({"results": [
        {"kind": "phone", "value": "816-555-0142", "source": None, "found": False, "reason": "Likely her line."}]}))
    assert contact_row(bd_db, MARISA)["phone"] is None
    assert details(bd_db, MARISA) == [("phone", "+18165550142", "shown")]


def test_a_generic_email_a_main_line_and_a_co_workers_phone_are_skipped_and_stay_found_details(night, bd_db):
    """Settled question 16. Theo (24) is at company 13; Rory (22) is at 11. Theo's phone 816 555 0104."""
    blank(bd_db, "email", RORY)
    blank(bd_db, "phone", RORY)
    search_night(night, FakeClaude({"results": [
        page_email("info@prairieridgebuilders.example.com", "https://prairieridgebuilders.example.com/contact"),
        page_email("Office@prairieridgebuilders.example.com", "https://prairieridgebuilders.example.com/contact"),
        page_phone("913-555-0150", "https://prairieridgebuilders.example.com/contact",
                   "The company's main office line on its contact page."),
        page_phone("913-555-0151", "https://prairieridgebuilders.example.com/contact", "The front desk number."),
        page_phone("913-555-0152", "https://prairieridgebuilders.example.com/contact", "Listed as the switchboard."),
    ]}))
    c = contact_row(bd_db, RORY)
    assert (c["email"], c["phone"]) == (None, None)
    assert [s for _k, _v, s in details(bd_db, RORY)] == ["shown"] * 5

    # The switchboard as Claude finds it on a contact page, marked as the prompt asks.
    blank(bd_db, "phone", MARISA)
    search_night(night, FakeClaude({"results": [
        page_phone(reason="Company line: listed on the company's contact page.")]}))
    assert contact_row(bd_db, MARISA)["phone"] is None
    assert details(bd_db, MARISA) == [("phone", "+18165550142", "shown")]

    # A co-worker at the same account already has the number: skipped. Lena (27) and Sam (28) share company 16.
    blank(bd_db, "phone", LENA)
    search_night(night, FakeClaude({"results": [page_phone("913-555-0108", "https://bluestem.example.com/team"),
                                                page_phone("913-555-0160", "https://bluestem.example.com/team")]}))
    assert contact_row(bd_db, LENA)["phone"] == "913-555-0160"


@pytest.mark.parametrize("reason, company", [
    ("Company line: listed on the company's contact page.", True),
    ("The company's main office line on its contact page.", True),
    ("The front desk number.", True),
    ("Listed as the switchboard.", True),
    ("Her direct line, listed beside the main office number.", False),
    ("Her office phone on the team page.", False),
    ("Her direct line, given by reception.", False),
    ("Her cell, on the company's contact page.", False),
    ("Her direct line on the team page.", False),
    ("", False),
])
def test_only_a_company_line_is_skipped_never_the_persons_own_line(reason, company):
    """Settled question 16 skips a main, office or company line, not a person's own desk or direct line."""
    assert find_email.company_line(reason) is company


# Prod, 2026-12-22: Claude's reasons name an own line only to say there is none. "No direct line" is not the
# person's own line, so the office number stays a found detail; a real own line (direct, cell, an extension) wins.
# Accepted miss, the safe way: a "no" about something else earlier in the clause ("Listed with no title as her
# direct line beside the main number") also skips. The number stays a found detail a person can still pick.
@pytest.mark.parametrize("reason, company", [
    ("General office line for the apartment community; no direct personal line listed", True),
    ("The main office number; no direct line is listed for her.", True),
    ("Company main line, not a direct line.", True),
    ("The general number on the contact page, not her own.", True),
    ("Front desk number, without a direct extension.", True),
    ("Main office line. No cell or mobile number listed.", True),
    ("The site doesn't list a direct number, only the main line.", True),
    ("Corporate phone number; there is no personal number.", True),
    ("It doesn\u2019t list her cell; the general number only.", True),
    ("Her direct line, listed beside the main office number.", False),
    ("Her cell phone, given on the company's contact page.", False),
    ("Ext. 214 at the main office.", False),
    ("Main line, ask for extension 12.", False),
    ("No cell listed, but her direct line is on the team page beside the main number.", False),
    ("No cell, direct line to her desk, beside the main number.", False),
    ("No cell but her direct line is listed beside the main number.", False),
    ("Not the main office number: her own line.", False),
    # The "not" comes after the own-line word.
    ("Main office line; direct line not listed.", True),
    ("Main office line; a direct line is not listed.", True),
    ("Main office line; her direct line isn't published.", True),
    ("The company's main number; a direct number for her was not found.", True),
    ("Main number only. Direct line: none listed.", True),
    ("Main office line; direct line unavailable.", True),
    ("Main office line; no direct line.\nHer cell is not listed.", True),
    # A list of own-line words shares one "no".
    ("Main office line; no direct, cell, or mobile line", True),
    ("Main office number for the company, with no direct, cell or personal number shown for her", True),
    ("Main office line, not a direct or a personal or a mobile line", True),
    ("Main office line; she has no listed direct line or cell.", True),
    # Other ways to say there is none.
    ("General company number - neither a direct nor a cell number is listed", True),
    ("General office line; nothing direct listed.", True),
    ("Main office line rather than a direct line.", True),
    ("Main office line instead of her cell.", True),
    ("Main office line; lacks a direct line.", True),
    ("Main office line; unable to find a direct line.", True),
    # A plain office line is a company line too.
    ("Office line for the apartment community; no direct personal line listed", True),
    ("Office number on the leasing page; no direct line listed", True),
    ("Leasing office phone; no direct line listed", True),
    ("The property's phone number; no direct line listed", True),
    # Real own lines still win.
    ("Direct line, not the main office.", False),
    ("Cell, not the office number.", False),
    ("Main office: no; her cell: yes.", False),
    ("Not the main office line; this is her direct line.", False),
    ("Not the main line but her direct line.", False),
    ("Her direct line (not the main office number).", False),
    ("Not the main number, her cell.", False),
    ("Not a general office number - her direct extension", False),
    ("Main line ext. 214 for Jane.", False),
    ("No main office number listed; this is her cell.", False),
    ("Her personal cell; not the company line.", False),
    ("Her office line, on the team page.", False),
])
def test_a_negated_own_line_does_not_save_an_office_line(reason, company):
    """Settled question 16: "no direct line" says the number is NOT the person's own, so it does not cancel a main line."""
    assert find_email.company_line(reason) is company


def test_the_prompt_asks_claude_to_mark_a_company_line():
    assert 'start its reason with "Company line:"' in find_email.SYSTEM_PROMPT


def test_a_shown_found_detail_from_an_earlier_persons_search_is_a_candidate_too(night, bd_db):
    """Settled question 3 (b): the run's new results and the contact's shown found details, page beats guess."""
    blank(bd_db, "email", MARISA)
    rid = bd_db.execute("insert into bd.find_runs (contact_id, started_by, state, started_at, finished_at)"
                        " values (%s, %s, 'done', bd_now(), bd_now()) returning id", (MARISA, AVERY)).fetchone()["id"]
    bd_db.execute("insert into bd.found_details (contact_id, run_id, kind, value, source_url, found, reason)"
                  " values (%s, %s, 'email', %s, %s, true, 'On the team page.')", (MARISA, rid, PAGE_EMAIL, TEAM_PAGE))
    search_night(night, FakeClaude({"results": [guess()]}))
    assert contact_row(bd_db, MARISA)["email"] == PAGE_EMAIL
    assert details(bd_db, MARISA) == [("email", PAGE_EMAIL, "filled"), ("email", GUESS_EMAIL, "shown")]


def test_a_value_marked_not_them_is_never_filled(night, bd_db):
    blank(bd_db, "email", MARISA)
    rid = bd_db.execute("insert into bd.find_runs (contact_id, started_by, state, started_at, finished_at)"
                        " values (%s, %s, 'done', bd_now(), bd_now()) returning id", (MARISA, AVERY)).fetchone()["id"]
    bd_db.execute("insert into bd.found_details (contact_id, run_id, kind, value, source_url, found, reason, status)"
                  " values (%s, %s, 'email', %s, %s, true, '', 'not_them')", (MARISA, rid, PAGE_EMAIL, TEAM_PAGE))
    search_night(night, FakeClaude({"results": [page_email()]}))
    assert contact_row(bd_db, MARISA)["email"] is None


def test_a_field_filled_while_claude_searched_is_never_overwritten(night, bd_db):
    blank(bd_db, "email", MARISA)
    blank(bd_db, "phone", MARISA)

    class TypedMeanwhile(FakeClaude):
        def __call__(self, user_input, system_prompt, model):
            # A person types her email into Details while the search runs.
            bd_db.execute("update bd.contacts set email = 'marisa@cottonwood.example.com' where id = %s", (MARISA,))
            return super().__call__(user_input, system_prompt, model)

    search_night(night, TypedMeanwhile({"results": [page_email(), page_phone()]}))
    c = contact_row(bd_db, MARISA)
    assert c["email"] == "marisa@cottonwood.example.com"         # the person's, untouched
    assert c["phone"] == "816-555-0142"                        # still empty when the results were kept
    assert details(bd_db, MARISA) == [("email", PAGE_EMAIL, "shown"), ("phone", "+18165550142", "filled")]


def test_the_fill_waits_for_a_details_save_holding_the_contact_and_never_overwrites_it(night, bd_db):
    """A Details save running at the very moment the results are kept: its update holds the contact's row (a
    lock a found detail's insert does not wait for), the keep waits for it, then reads the contact again and
    leaves the typed email alone."""
    blank(bd_db, "email", MARISA)
    waited = []

    def details_save(locked):
        with db.connect() as conn:                              # commits when the block ends
            conn.execute("update contacts set email = 'marisa@cottonwood.example.com' where id = %s", (MARISA,))
            locked.set()
            for _ in range(100):
                conn.execute("select pg_stat_clear_snapshot()")   # pg_stat_activity is read once a transaction
                if conn.execute("select count(*) as n from pg_stat_activity where wait_event_type = 'Lock'"
                                " and datname = current_database()").fetchone()["n"]:
                    waited.append(True)
                    break
                time.sleep(0.05)

    class SavedMeanwhile(FakeClaude):
        saver = None

        def __call__(self, user_input, system_prompt, model):
            locked = threading.Event()
            self.saver = threading.Thread(target=details_save, args=(locked,))
            self.saver.start()
            assert locked.wait(5)
            return super().__call__(user_input, system_prompt, model)

    claude = SavedMeanwhile({"results": [page_email()]})
    assert queue(night) is not None
    finish(claude)
    claude.saver.join(10)
    assert waited == [True]                                     # the keep did wait on the save
    assert contact_row(bd_db, MARISA)["email"] == "marisa@cottonwood.example.com"
    assert details(bd_db, MARISA) == [("email", PAGE_EMAIL, "shown")]


@pytest.mark.parametrize("change", ["archive the account", "flag a possible duplicate"])
def test_a_contact_archived_or_flagged_while_claude_searched_is_not_filled(night, bd_db, change):
    """The run was picked before; the fill looks at the account and the flag again when it keeps the results."""
    blank(bd_db, "email", MARISA)

    class ChangedMeanwhile(FakeClaude):
        def __call__(self, user_input, system_prompt, model):
            if change == "archive the account":
                bd_db.execute("update bd.companies set archived_at = bd_now()"
                              " where id = (select company_id from bd.contacts where id = %s)", (MARISA,))
            else:
                bd_db.execute("update bd.contacts set duplicate_of = %s, duplicate_reason = 'Same company name'"
                              " where id = %s", (DANA, MARISA))
            return super().__call__(user_input, system_prompt, model)

    search_night(night, ChangedMeanwhile({"results": [page_email()]}))
    assert contact_row(bd_db, MARISA)["email"] is None
    assert details(bd_db, MARISA) == [("email", PAGE_EMAIL, "shown")]


def test_the_fill_never_sets_the_possible_duplicate_flag(night, bd_db):
    """Settled question 1. Dana (21) has dana.whitlow@prairieridge.example.com and 913-555-0101; Marisa is at
    another account."""
    blank(bd_db, "email", MARISA)
    blank(bd_db, "phone", MARISA)
    search_night(night, FakeClaude({"results": [
        page_email("dana.whitlow@prairieridge.example.com", "https://prairieridge.example.com/team"),
        page_phone("913-555-0101", "https://prairieridge.example.com/team")]}))
    c = contact_row(bd_db, MARISA)
    assert c["email"] == "dana.whitlow@prairieridge.example.com" and c["phone_e164"] == "+19135550101"
    assert (c["duplicate_of"], c["duplicate_reason"]) == (None, None)


def test_the_filled_field_reads_unconfirmed_on_the_contact(night, bd_db, bd_as_user):
    blank(bd_db, "email", MARISA)
    search_night(night, FakeClaude({"results": [page_email()]}))
    [filled_id] = [r["id"] for r in bd_db.execute("select id from bd.found_details where contact_id = %s",
                                                  (MARISA,)).fetchall()]
    got = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % MARISA))["contact"]
    assert got["unconfirmed_email"] == {"found_detail_id": filled_id, "source_url": TEAM_PAGE, "found": True}


# ── history ──────────────────────────────────────────────────────────────────────────────────────
def test_the_fill_logs_a_history_line_with_no_person_carrying_the_page_and_found_or_guessed(night, bd_db,
                                                                                            bd_as_user):
    blank(bd_db, "email", MARISA)
    blank(bd_db, "phone", MARISA)
    search_night(night, FakeClaude({"results": [guess(), page_phone()]}))
    items = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d/interactions" % MARISA))["items"]
    lines = {i["event"]["action"]: i["event"] for i in items if i["type"] == "event"}
    assert lines["email_search_filled"] == {"action": "email_search_filled", "by": None, "detail": GUESS_EMAIL,
                                            "source_url": TEAM_PAGE, "found": False}
    assert lines["phone_search_filled"] == {"action": "phone_search_filled", "by": None,
                                            "detail": "816-555-0142", "source_url": CONTACT_PAGE, "found": True}
    assert "confirmed" not in lines and "unconfirmed" not in lines


def test_nothing_found_fills_nothing_and_logs_nothing(night, bd_db):
    blank(bd_db, "email", MARISA)
    search_night(night)
    assert contact_row(bd_db, MARISA)["email"] is None
    assert bd_db.execute("select count(*) as n from bd.events where contact_id = %s and kind like %s",
                         (MARISA, "%search_filled")).fetchone()["n"] == 0


def test_the_logs_never_name_the_person_or_a_value(night, bd_db, caplog):
    blank(bd_db, "email", MARISA)
    with caplog.at_level("INFO"):
        search_night(night, FakeClaude({"results": [page_email()]}))
    assert "Marisa" not in caplog.text and PAGE_EMAIL not in caplog.text and "cottonwood" not in caplog.text


def test_a_person_s_find_email_still_fills_nothing_on_its_own(bd_seeded, at, bd_db, bd_as_user, monkeypatch):
    """Only the Nightly search makes an Unconfirmed value: a person's search waits for their Use, as before."""
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)
    at("2026-11-04T10:30:00-06:00")
    blank(bd_db, "email", MARISA)
    ok(bd_as_user(AVERY).post(url(MARISA)))
    finish(FakeClaude({"results": [page_email()]}))
    assert contact_row(bd_db, MARISA)["email"] is None
    assert details(bd_db, MARISA) == [("email", PAGE_EMAIL, "shown")]


def test_night_bounds_are_the_central_date_of_the_start_hour():
    start, end = nightly_search.night_bounds(dt.date(2026, 11, 5), 1)
    assert start.isoformat() == "2026-11-05T01:00:00-06:00" and end.isoformat() == "2026-11-06T01:00:00-06:00"


def test_the_startup_hook_starts_the_worker_after_find_emails(monkeypatch):
    import main

    calls = []
    monkeypatch.setattr(nightly_search, "ensure_started", lambda: calls.append(True) or True)
    main._start_bd_nightly_search()
    assert calls == [True]
    hooks = main.app.router.on_startup
    assert hooks.index(main._start_bd_find_email) < hooks.index(main._start_bd_nightly_search)
