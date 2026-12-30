"""Every way the app saves a logged entry records the account its person is at (#1175, spec #1140): manual log,
the call recorder, Record a Call, the admin's Unmatched-call attach and the workbook import (the cut-over copy:
test_bd_cutover_forward.py). The database stamps it (migration 037). Fixture people only."""
from __future__ import annotations

import test_bd_admin_api as admin
import test_bd_import_workbook as workbook
import test_bd_record_a_call_api as record
import test_bd_recorder_api as recorder
from test_bd_import_workbook import casey, users  # noqa: F401  (fixtures)


def unstamped(db) -> int:
    """Entries with no account, or (nobody has moved) another account than their person's."""
    return db.execute("select count(*) as n from bd.interactions i join bd.contacts c on c.id = i.contact_id"
                      " where i.company_id is distinct from c.company_id").fetchone()["n"]


def total(db) -> int:
    return db.execute("select count(*) as n from bd.interactions").fetchone()["n"]


def test_the_seeded_entries_and_every_app_path_record_the_account(bd_seeded, bd_as_user, bd_client, bd_db):
    assert total(bd_db) and unstamped(bd_db) == 0
    start = total(bd_db)

    r = bd_as_user(recorder.AVERY).post("/api/bd/contacts/%d/interactions" % recorder.DANA,
                                        json={"kind": "note", "summary": "A note."})
    assert r.status_code == 200, r.text

    key, _ = recorder.make_key(bd_as_user)
    intent = recorder.click_call(bd_as_user)
    recorder.ok(bd_client.post(recorder.UPLOAD, headers=recorder.bearer(key),
                               json=recorder.recorded("PC1-0001", intent["id"])))

    record.ok(record.send(bd_as_user(record.AVERY), record.upload_path(record.DANA)))

    cid = admin.add_unmatched(bd_db, external_id="STAMP-1")
    r = bd_as_user(admin.CASEY).post("/api/bd/admin/unmatched-calls/%d/attach" % cid, json=admin.ATTACH)
    assert r.status_code == 200, r.text

    assert total(bd_db) == start + 4 and unstamped(bd_db) == 0


def test_the_workbook_import_records_the_account(casey, bd_db):
    workbook.ok_import(workbook.upload(casey, workbook.workbook_bytes(), dry_run="false"))
    assert total(bd_db) > 0 and unstamped(bd_db) == 0
