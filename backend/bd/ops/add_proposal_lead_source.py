"""One-off data step (#1027, spec #1022 decision 10): add the lead source "Proposal" to a SAVED lead source list.

    python -m bd.ops.add_proposal_lead_source [--url URL]            # dry run: changes nothing
    python -m bd.ops.add_proposal_lead_source [--url URL] --apply    # writes it

Potential BD Contacts' Add to BD writes the lead source "Proposal" on every contact it makes, whatever the
admins' list holds, and "Proposal" is in the default list (bd/appsettings.py). But once a BD admin has saved
the list on BD Admin (Dropdown choices), the saved list is served instead of the default, so "Proposal" would
not be pickable or filterable on the Contacts page and Add contact. This appends it to that saved list, once,
on release day: on prod with Hanz's go, and on staging if its list was saved. They are two separate BD
databases.

What it does, by the `settings` row for `lead_sources`:
  * no row (nobody saved the list): nothing; the default already holds "Proposal";
  * a row that already holds "Proposal" (any case, spaces trimmed, as the admin page compares): nothing;
  * otherwise: "Proposal" appended at the end, the admins' own order and words kept.

It is a DRY RUN unless --apply is given: it prints what it would write and writes nothing. With --apply it
writes in ONE transaction, under the lock BD Admin's settings save takes (so it never merges into an admin's
save in flight), and logs one `settings_changed` event (no actor: it is the system), the shape BD Admin's own
save logs. Running it twice changes nothing the second time.

The connection is BD_DATABASE_URL (bd_app) unless --url is given, and the string is never printed. It refuses
a database whose bd schema is behind the code. It prints lead source words only.
"""
from __future__ import annotations

import argparse
import sys

SOURCE = "Proposal"
KEY = "lead_sources"
BY = "bd.ops.add_proposal_lead_source"


def _same(a, b) -> bool:
    return isinstance(a, str) and a.strip().lower() == b.strip().lower()


def plan(conn) -> dict | None:
    """{"from": [...], "to": [...]} when the saved list lacks "Proposal", else None. Reads only."""
    row = conn.execute("select value from settings where key = %s", (KEY,)).fetchone()
    if row is None or not isinstance(row["value"], list):
        return None
    saved = list(row["value"])
    if any(_same(v, SOURCE) for v in saved):
        return None
    return {"from": saved, "to": saved + [SOURCE]}


def apply(conn) -> dict | None:
    """Append "Proposal" to the saved list (plan()) and log it; returns the plan or None. The caller commits
    (or rolls back): the write and the event are in the caller's transaction."""
    from .. import appsettings
    from ..events import log_event

    conn.execute("select pg_advisory_xact_lock(hashtext('bd.admin.settings'))")
    todo = plan(conn)
    if todo is not None:
        appsettings.store(conn, {KEY: todo["to"]}, None)
        log_event(conn, "settings_changed", None, data={"keys": [KEY], "by": BY})
    return todo


def main(argv=None) -> int:
    from .. import config

    ap = argparse.ArgumentParser(prog="python -m bd.ops.add_proposal_lead_source",
                                 description='Add the lead source "Proposal" to a saved lead source list '
                                             "(a dry run unless --apply).")
    ap.add_argument("--url", default=None, help="database URL (default: BD_DATABASE_URL); never printed")
    ap.add_argument("--apply", action="store_true", help="write it (without this nothing is changed)")
    args = ap.parse_args(argv)
    url = args.url or config.BD_DATABASE_URL
    if not url:
        print("refusing: no database (set BD_DATABASE_URL or pass --url)", file=sys.stderr)
        return 2

    from .. import db, migrate

    conn = db.direct(url, autocommit=False)
    try:
        if migrate.ledger_behind(conn):
            print("refusing: the bd schema is not migrated up to date (run python -m bd.migrate first)",
                  file=sys.stderr)
            return 1
        todo = apply(conn) if args.apply else plan(conn)
        if args.apply:
            conn.commit()
        else:
            conn.rollback()
    finally:
        conn.close()
    if todo is None:
        print('nothing to change: no saved lead source list, or it already holds "%s"' % SOURCE)
    elif args.apply:
        print("done: lead sources are now %s" % ", ".join(todo["to"]))
    else:
        print("dry run: lead sources would go from %s to %s. Run again with --apply to write it."
              % (", ".join(todo["from"]), ", ".join(todo["to"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
