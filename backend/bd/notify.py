"""BD's one door into the proposal tool's bell (#979, spec #967).

    from bd import notify
    with db.connect() as conn:
        ...                                   # the BD change, committed when the block ends
    notify.send("contact_given", contact_id=21, ...)   # then, and only then, the bell

THE RULE (spec #967, "BD writes into this bell, but not in the same transaction"): BD code tells the
bell AFTER its own transaction has committed and its connection is closed, never inside a `with
db.connect()` block. The BD login has no rights on the tool's tables, so the item goes to the tool's
notification store (backend/bell_bd.py), which writes on the tool's service-role connection. A BD
change and its notification are therefore not atomic: a crash between the two can lose the
notification, never the BD change.

BEST-EFFORT: a bell that cannot record (its tables not applied yet, the data store down) never fails
or undoes the BD change, and is logged by the error's class only (never an email, a name or a word
of the item). Only the items below may be sent; anything else is a bug and raises. A call site that
passes the wrong words (a TypeError or AttributeError: a programming error, not a bell that is down)
still never fails the BD change, but is logged at ERROR, so it stands out from a passing outage.

The items, each a function of backend/bell_bd.py with the same name:
    contact_given        a BD contact given to a new salesperson (Normal, for that salesperson)
    friday_built         the Friday batch built a salesperson's next Weekly 10 (Info, for them)
    next_step_pending    a call summary left a suggested next step pending (Info, the salesperson)
    gmail_ended          Google ended a Gmail connection (Normal, for whoever owns it)
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("bd.notify")

ITEMS = ("contact_given", "friday_built", "next_step_pending", "gmail_ended")


def send(item: str, **facts: Any) -> None:
    """Hand one BD item to the bell. Call it only after the BD transaction has committed."""
    if item not in ITEMS:
        raise ValueError("not a BD bell item")
    try:
        import bell_bd                    # the tool's side; BD never imports it at load time
        getattr(bell_bd, item)(**facts)
    except (TypeError, AttributeError) as exc:    # a bug at a call site or in bell_bd.py
        log.error("bell: a BD item was not recorded, a programming error (%s)", type(exc).__name__)
    except Exception as exc:  # noqa: BLE001 - see the module docstring
        if type(exc).__name__ != "NotSetUp":
            log.warning("bell: a BD item was not recorded (%s)", type(exc).__name__)
