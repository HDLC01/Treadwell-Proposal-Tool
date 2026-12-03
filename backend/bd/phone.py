"""Phone numbers, no library: the same rules as BD's page helpers (shared.js) `e164()` / `fmtPhone()`.

A US number is 10 digits, or 11 starting with 1. A number from any other country starts with +
and its country code, 8 to 15 digits in all (Hanz, 2026-12-01). A + number starting with 1 is a US
one, so it is exactly 11 digits. A "(0)" in another country's number is the trunk 0 a UK or European
number is written with and is dropped ("+44 (0)20 7946 0958" -> "+442079460958"); never from a US
one, and the result never starts with 1. Without the +, nothing but a
US number is accepted, exactly as before. One saved shape changes meaning: a US number typed with a +
but no 1 ("+816 555 0110") now reads as a country code (+81); migration 006 rewrote the saved ones
to "+1 ..." so they stayed US.

    to_e164("816.555.0110")      -> "+18165550110"
    to_e164("(913) 555-0117")    -> "+19135550117"
    to_e164("+1 816 555 0110")   -> "+18165550110"
    to_e164("+44 20 7946 0958")  -> "+442079460958"
    to_e164("020 7946 0958")     -> None   (no +: read as US, and not 10 digits)
    to_e164("555-0110")          -> None   (not 10 digits)
    last10("+1 (816) 555-0110")  -> "8165550110"   the key calls are matched on
    display("816.555.0110")      -> "816-555-0110"
    display("+44 20 7946 0958")  -> "+442079460958"

"Starts with +" means the first character after any spaces and tabs (only those two, so Python,
JavaScript and Postgres agree). Only ASCII digits count (a Unicode digit such as "٣" is not a phone
digit). The database derives
`contacts.phone_e164` with the SQL function bd_e164(), which follows the same rule; both are
tested against the same table.
"""
from __future__ import annotations

import re
from typing import Any

_NOT_DIGIT = re.compile(r"[^0-9]")


def digits(phone: Any) -> str:
    return _NOT_DIGIT.sub("", "" if phone is None else str(phone))


def to_e164(phone: Any) -> str | None:
    """"+1XXXXXXXXXX" for a US number, "+" and 8 to 15 digits for a number typed with + and another
    country code, else None."""
    if phone is not None and str(phone).lstrip(" \t").startswith("+"):   # no regex: linear on any input
        d = digits(phone)
        if d[:1] == "1":
            return "+" + d if len(d) == 11 else None
        d = digits(str(phone).replace("(0)", ""))
        return "+" + d if 8 <= len(d) <= 15 and d[:1] != "1" else None
    d = digits(phone)
    if len(d) == 11 and d[0] == "1":
        d = d[1:]
    return "+1" + d if len(d) == 10 else None


def last10(phone: Any) -> str | None:
    """The last 10 digits (what a call is matched on), or None with fewer than 10."""
    d = digits(phone)
    return d[-10:] if len(d) >= 10 else None


def display(phone: Any) -> str:
    """"816-555-0110" for a US number; "+442079460958" for another country's; anything else as given
    ("" for nothing)."""
    e = to_e164(phone)
    if not e:
        return "" if phone is None else str(phone)
    if not e.startswith("+1") or len(e) != 12:
        return e
    return "%s-%s-%s" % (e[2:5], e[5:8], e[8:])
