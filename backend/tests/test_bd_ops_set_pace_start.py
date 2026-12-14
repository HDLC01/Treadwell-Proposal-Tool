"""The one-off data step python -m bd.ops.set_pace_start (#941): every active BD user's "Pace counts from"
date is set to Mon Dec 7, 2026. A dry run unless --apply; one transaction; idempotent; turned-off logins
are left alone. Made-up people only (the fixture seed's, example.com addresses)."""
from __future__ import annotations

import datetime as dt

import pytest

from bd.ops import set_pace_start as step

import _bd_db

DAY = dt.date(2026, 12, 7)


def starts(db):
    return {r["id"]: (r["pace_start"].isoformat() if r["pace_start"] else None)
            for r in db.execute("select id, pace_start from bd.users order by id").fetchall()}


def test_the_default_date_is_the_ticket_date():
    assert step.DEFAULT_DATE == DAY.isoformat()


def test_the_plan_lists_every_active_user_and_writes_nothing(bd_seeded, bd_db):
    todo = step.plan(bd_db, DAY)
    assert [p["id"] for p in todo] == [1, 2, 3, 4, 5, 6]            # 7 (Gale Ward) is turned off
    assert todo[0] == {"id": 1, "name": "Avery Quill", "role": "salesperson", "from": None}
    assert set(starts(bd_db).values()) == {None}


def test_apply_sets_every_active_user_logs_it_and_leaves_the_turned_off_login(bd_seeded, bd_db):
    todo = step.apply(bd_db, DAY)
    assert len(todo) == 6
    assert starts(bd_db) == {1: "2026-12-07", 2: "2026-12-07", 3: "2026-12-07", 4: "2026-12-07", 5: "2026-12-07",
                             6: "2026-12-07", 7: None}
    ev = bd_db.execute("select actor_id, data from bd.events where kind = 'user_changed' order by id").fetchall()
    assert len(ev) == 6 and {e["actor_id"] for e in ev} == {None}
    assert ev[0]["data"] == {"user_id": 1, "changes": {"pace_start": {"from": None, "to": "2026-12-07"}},
                             "by": "bd.ops.set_pace_start"}


def test_running_it_again_changes_nothing(bd_seeded, bd_db):
    step.apply(bd_db, DAY)
    assert step.plan(bd_db, DAY) == [] and step.apply(bd_db, DAY) == []
    assert bd_db.execute("select count(*) as n from bd.events where kind = 'user_changed'").fetchone()["n"] == 6


def test_a_date_an_admin_already_chose_is_replaced_only_when_it_differs(bd_seeded, bd_db):
    bd_db.execute("update bd.users set pace_start = '2026-12-07' where id = 1")
    bd_db.execute("update bd.users set pace_start = '2026-12-14' where id = 2")
    todo = step.apply(bd_db, DAY)
    assert 1 not in [p["id"] for p in todo]
    assert [p["from"] for p in todo if p["id"] == 2] == ["2026-12-14"]


# ── the command ────────────────────────────────────────────────────────────────────────────────────
def test_the_command_is_a_dry_run_unless_apply_is_given(bd_seeded, bd_db_url, bd_db, capsys):
    url = _bd_db.app_login_url(bd_db_url)
    assert step.main(["--url", url]) == 0
    out = capsys.readouterr().out
    assert "would set pace_start none -> 2026-12-07 for user 1 (Avery Quill, salesperson)" in out
    assert "dry run: 6 user(s) would change" in out and "@" not in out
    assert set(starts(bd_db).values()) == {None}
    assert step.main(["--url", url, "--apply"]) == 0
    assert "done: 6 user(s) now count from 2026-12-07" in capsys.readouterr().out
    assert starts(bd_db)[1] == "2026-12-07" and starts(bd_db)[7] is None
    assert step.main(["--url", url, "--apply"]) == 0
    assert "nothing to change" in capsys.readouterr().out


@pytest.mark.parametrize("bad", ["2026-02-30", "12/07/2026", "soon", "", "0026-12-07", " 2026-12-07"])
def test_a_bad_date_is_refused_before_any_database_is_touched(bad, capsys):
    assert step.main(["--date", bad, "--url", "postgresql://u:p@127.0.0.1:1/bd_test_x", "--apply"]) == 2
    assert "refusing: --date" in capsys.readouterr().err


def test_a_date_outside_this_years_is_warned_about_not_silently_taken(monkeypatch, capsys):
    """A date from another year is saved but the pace treats it as January 1: say so before touching anything."""
    from bd import bizdate

    this_year = bizdate.today_central().year
    assert step.year_warning(dt.date(this_year, 12, 7)) is None
    msg = step.year_warning(dt.date(this_year - 1, 12, 7))
    assert msg and "January 1" in msg and str(this_year) in msg
    from bd import config

    monkeypatch.setattr(config, "BD_DATABASE_URL", "")             # stop at "no database": nothing is touched
    assert step.main(["--date", "%d-12-07" % (this_year - 1)]) == 2
    err = capsys.readouterr().err
    assert "warning:" in err and "no database" in err


def test_no_database_is_refused(monkeypatch, capsys):
    from bd import config

    monkeypatch.setattr(config, "BD_DATABASE_URL", "")
    assert step.main([]) == 2
    assert "no database" in capsys.readouterr().err
