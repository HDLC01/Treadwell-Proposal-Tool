"""The calls due on each salesperson's This Week (#979, spec #967): what the bell's morning list says.

    from bd import calls_due
    calls_due.calls_due(conn, day)   # -> [{"owner_id", "email", "name", "companies": [name, ...]}]

The proposal tool's notification worker reads this once a Central office day (backend/bell_bd.py,
backend/notification_worker.py) and puts one Normal item on each salesperson's own bell, listing
their calls due (decision 17 on #967: every salesperson, each for their own).

A CALL DUE IS AN OPEN ROW OF THIS WEEK, exactly as the This Week page shows it (bd/routers/week.py):
the owner's tasks on every list of `day`'s week (the Friday batch, Give Me 10 More, the maintenance
rows), grouped into company rows by the page's own rule (week._row_key), each row's status by
company_facts.row_status, in the page's order (each row's first task, the lists in the order they
were made). A row marked Done, taken off with "Not this week", or carried is not due.

Only active salespersons are read. It reads and never writes, and it holds no lock: the caller closes
the connection before anything reaches the bell, so a BD transaction and a notification are never one.
"""
from __future__ import annotations

from typing import Any

from . import bizdate, company_facts

_TASKS = (
    "select b.owner_id, u.email, u.name, t.kind, t.batch_id, t.status, c.company_id, co.name as company_name"
    " from tasks t join task_batches b on b.id = t.batch_id join users u on u.id = b.owner_id"
    " join contacts c on c.id = t.contact_id left join companies co on co.id = c.company_id"
    " where b.week_start = %s and u.role = 'salesperson' and u.active"
    " order by b.owner_id, b.id, t.carried_from_task_id is null, t.id"
)


def _row_key(kind: Any, batch_id: Any, company_id: Any) -> tuple:
    """routers/week.py's _row_key: a maintenance task's row is its company's "Due now" row, any other
    task's is its batch's row at its company."""
    return ("due", company_id) if kind == "maintenance" else (batch_id, company_id)


def calls_due(conn: Any, day: Any) -> list:
    """Every active salesperson with an open row on `day`'s week, with the companies of those rows in
    This Week's order. A salesperson with nothing open is left out."""
    week = bizdate.week_start(bizdate.parse_date(day) if isinstance(day, str) else day)
    people: dict = {}
    rows: dict = {}
    for t in conn.execute(_TASKS, (week,)).fetchall():
        people.setdefault(t["owner_id"], t)
        rows.setdefault(t["owner_id"], {}).setdefault(
            _row_key(t["kind"], t["batch_id"], t["company_id"]), []).append(t)
    out = []
    for owner_id, groups in rows.items():
        names = [g[0]["company_name"] or "A company" for key, g in groups.items()
                 if company_facts.row_status((t["status"] for t in g), due=key[0] == "due") == "open"]
        if names:
            who = people[owner_id]
            out.append({"owner_id": owner_id, "email": (who["email"] or "").strip().lower(),
                        "name": who["name"] or "", "companies": names})
    return out
