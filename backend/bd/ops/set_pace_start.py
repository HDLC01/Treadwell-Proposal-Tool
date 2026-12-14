"""One-off data step (#941): set every ACTIVE BD user's "Pace counts from" date.

    python -m bd.ops.set_pace_start [--date 2026-12-07] [--url URL]            # dry run: changes nothing
    python -m bd.ops.set_pace_start [--date 2026-12-07] [--url URL] --apply    # writes it

When Pace counts from shipped (#941, Hanz 2026-12-11) everyone's date was to be Mon Dec 7, 2026: nobody
used the BD CRM before December, so a pace from January 1 asked for a goal nobody could have met. This
sets that date, once, on staging and (with Hanz's go) on prod, which are two separate BD databases. After
this each date is the admin's to change on BD Admin (users PATCH).

Scope: every ACTIVE user, whatever their role. Only a salesperson has a pace (BD Admin shows "Not used" for
the others), but a date held by an assistant or manager does nothing until they are made a salesperson, and
then it is the date they would have had. A date outside today's Central year is saved but the pace treats it
as January 1, so the step warns when --date is not in this year.

It SETS the date: a second run puts back any date an admin has changed since, for everyone who differs from
--date. Run it once, at the start; after that BD Admin owns the dates.

It is a DRY RUN unless --apply is given: it lists who would change and writes nothing. With --apply it
writes in ONE transaction (all or nothing) and logs a `user_changed` event for each person it changes
(no actor: it is the system), the same shape BD Admin's own change logs. It touches only people whose
login is on (`active`) and whose date is not already the one asked for, so running it twice changes
nothing the second time, and a turned-off login keeps whatever it had.

The connection is BD_DATABASE_URL (bd_app) unless --url is given, and the string is never printed. It
refuses a database whose bd schema is behind the code (migration 016 adds the column). The names it lists
are the people's BD names; no email or token is printed.
"""
from __future__ import annotations

import argparse
import sys

DEFAULT_DATE = "2026-12-07"


def year_warning(day) -> str | None:
    """A sentence when `day` is not in today's Central year (the pace would count it as January 1), else None."""
    from .. import bizdate

    year = bizdate.today_central().year
    if day.year == year:
        return None
    return ("%s is not in %d: the pace counts a date from another year as January 1, so people would still "
            "count from January 1." % (day.isoformat(), year))


def plan(conn, day) -> list:
    """The active users whose pace_start is not `day` yet: [{"id", "name", "role", "from"}] in id order.
    Reads only."""
    rows = conn.execute(
        "select id, name, role, pace_start from users where active and pace_start is distinct from %s order by id",
        (day,)).fetchall()
    return [{"id": r["id"], "name": r["name"], "role": r["role"],
             "from": r["pace_start"].isoformat() if r["pace_start"] else None} for r in rows]


def apply(conn, day) -> list:
    """Set `day` on everyone plan() lists, log each change, and return that list. The caller commits (or
    rolls back): both the updates and the events are in the caller's transaction."""
    from ..events import log_event

    todo = plan(conn, day)
    for p in todo:
        conn.execute("update users set pace_start = %s where id = %s", (day, p["id"]))
        log_event(conn, "user_changed", None,
                  data={"user_id": p["id"], "changes": {"pace_start": {"from": p["from"], "to": day.isoformat()}},
                        "by": "bd.ops.set_pace_start"})
    return todo


def main(argv=None) -> int:
    from .. import bizdate, config

    ap = argparse.ArgumentParser(prog="python -m bd.ops.set_pace_start",
                                 description="Set every active BD user's Pace counts from date (a dry run unless --apply).")
    ap.add_argument("--date", default=DEFAULT_DATE, help="the date, YYYY-MM-DD (default %s)" % DEFAULT_DATE)
    ap.add_argument("--url", default=None, help="database URL (default: BD_DATABASE_URL); never printed")
    ap.add_argument("--apply", action="store_true", help="write it (without this nothing is changed)")
    args = ap.parse_args(argv)
    day = bizdate.exact_date(args.date)
    if day is None or day.year < 2000:
        print("refusing: --date must be a real date like %s" % DEFAULT_DATE, file=sys.stderr)
        return 2
    warn = year_warning(day)
    if warn:
        print("warning: " + warn, file=sys.stderr)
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
        todo = apply(conn, day) if args.apply else plan(conn, day)
        if args.apply:
            conn.commit()
        else:
            conn.rollback()
    finally:
        conn.close()
    verb = "set" if args.apply else "would set"
    for p in todo:
        print("%s pace_start %s -> %s for user %d (%s, %s)" % (verb, p["from"] or "none", day.isoformat(), p["id"],
                                                               p["name"], p["role"]))
    if not todo:
        print("nothing to change: every active user already counts from %s" % day.isoformat())
    elif args.apply:
        print("done: %d user(s) now count from %s" % (len(todo), day.isoformat()))
    else:
        print("dry run: %d user(s) would change. Run again with --apply to write it." % len(todo))
    return 0


if __name__ == "__main__":
    sys.exit(main())
