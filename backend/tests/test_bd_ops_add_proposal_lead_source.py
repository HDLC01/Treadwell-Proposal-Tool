"""The one-off data step python -m bd.ops.add_proposal_lead_source (#1027, spec #1022 decision 10): "Proposal"
is appended to a SAVED lead source list, so Add to BD's lead source can be picked and filtered on like the
others. A dry run unless --apply; one transaction; idempotent; no saved list is left alone (the default holds
"Proposal"). A release step: prod gets it by hand with Hanz's go."""
from __future__ import annotations

import json

from bd.ops import add_proposal_lead_source as step

import _bd_db


def saved(db):
    row = db.execute("select value from bd.settings where key = 'lead_sources'").fetchone()
    return None if row is None else row["value"]


def save(db, words):
    db.execute("insert into bd.settings (key, value) values ('lead_sources', %s::jsonb)"
               " on conflict (key) do update set value = excluded.value", (json.dumps(words),))


def events(db):
    return db.execute("select actor_id, data from bd.events where kind = 'settings_changed' order by id").fetchall()


def test_no_saved_list_is_left_alone_because_the_default_holds_proposal(bd_seeded, bd_db):
    from bd import appsettings

    assert saved(bd_db) is None
    assert step.plan(bd_db) is None and step.apply(bd_db) is None
    assert saved(bd_db) is None and events(bd_db) == []
    assert "Proposal" in appsettings.load(bd_db)["lead_sources"]


def test_a_saved_list_without_proposal_gets_it_at_the_end_with_one_event(bd_seeded, bd_db, bd_as_user):
    save(bd_db, ["Referral", "Trade Show", "Other/Misc"])
    assert step.plan(bd_db) == {"from": ["Referral", "Trade Show", "Other/Misc"],
                                "to": ["Referral", "Trade Show", "Other/Misc", "Proposal"]}
    assert saved(bd_db) == ["Referral", "Trade Show", "Other/Misc"], "the plan writes nothing"
    step.apply(bd_db)
    assert saved(bd_db) == ["Referral", "Trade Show", "Other/Misc", "Proposal"]
    assert [(e["actor_id"], e["data"]) for e in events(bd_db)] == [
        (None, {"keys": ["lead_sources"], "by": "bd.ops.add_proposal_lead_source"})]
    r = bd_as_user("salesperson").get("/api/bd/settings")
    assert r.json()["settings"]["lead_sources"][-1] == "Proposal", "pickable on every page now"


def test_running_it_again_changes_nothing(bd_seeded, bd_db):
    save(bd_db, ["Referral"])
    step.apply(bd_db)
    assert step.plan(bd_db) is None and step.apply(bd_db) is None
    assert saved(bd_db) == ["Referral", "Proposal"] and len(events(bd_db)) == 1


def test_a_list_that_already_holds_it_in_another_case_is_left_alone(bd_seeded, bd_db):
    save(bd_db, ["Referral", " proposal "])
    assert step.apply(bd_db) is None and saved(bd_db) == ["Referral", " proposal "]


def test_the_command_is_a_dry_run_unless_apply_is_given(bd_seeded, bd_db_url, bd_db, capsys):
    url = _bd_db.app_login_url(bd_db_url)
    save(bd_db, ["Referral", "Other/Misc"])
    assert step.main(["--url", url]) == 0
    out = capsys.readouterr().out
    assert "dry run: lead sources would go from Referral, Other/Misc to Referral, Other/Misc, Proposal" in out
    assert "@" not in out and "postgresql" not in out
    assert saved(bd_db) == ["Referral", "Other/Misc"]
    assert step.main(["--url", url, "--apply"]) == 0
    assert "done: lead sources are now Referral, Other/Misc, Proposal" in capsys.readouterr().out
    assert saved(bd_db) == ["Referral", "Other/Misc", "Proposal"]
    assert step.main(["--url", url, "--apply"]) == 0
    assert "nothing to change" in capsys.readouterr().out


def test_no_database_is_refused(monkeypatch, capsys):
    from bd import config

    monkeypatch.setattr(config, "BD_DATABASE_URL", "")
    assert step.main([]) == 2
    assert "no database" in capsys.readouterr().err
