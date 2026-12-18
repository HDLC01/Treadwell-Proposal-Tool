"""A contact's email and phone as every MATCH reads them (#1070, spec #1064 settled question 1; GLOSSARY.md
"Unconfirmed email", "Unconfirmed phone").

An Unconfirmed email or phone (the field holds the value of a Found detail the Nightly search filled in,
found_details.status 'filled', and nobody pressed Confirmed) counts as EMPTY for every match, so a machine
guess never:
    flags a co-worker as a Possible duplicate (contacts_service.find_duplicates: Add contact, Details, Use,
    Add to BD, and the Add page's "This phone/email belongs to"),
    hides a person on Potential BD Contacts or names their company (potential_contacts.in_bd,
    potential_company.Accounts),
    becomes the Company email pattern Claude is told (find_email.company_patterns),
    adds a hint on Likely duplicate accounts (account_pairs_service.hints),
    breaks the Workbook import's contact match or duplicate index (ops/import_workbook.py).
Free-text search (GET /api/bd/contacts?q=, /api/bd/contacts/search) and the pages still read the stored value.

Not a match, so not here: the Nightly search's own fill (find_email._skipped) passes over a phone a co-worker at
the same account already holds, unconfirmed or not. Two people handed one number by the search is the mark of a
company line, the very thing that guard keeps out of the field.

ONE test, `filled_detail`, which serialize.CONTACT_SELECT also reads for the payload's unconfirmed_email /
unconfirmed_phone, so the page and every match never disagree: a 'filled' detail of that kind whose value
equals the field (the email in lower case, contacts.email_lower; the phone in E.164, contacts.phone_e164).
Nothing is stored on the contact, so a writer of a different value ends the state on its own, and Confirmed
(the detail becomes 'used') makes the value match again at once.

Each function takes the alias of a `contacts` row in the caller's query and returns SQL text: no value is ever
spliced in, so the caller's parameters stay parameters. The aliases are the callers' own constants.
"""
from __future__ import annotations

_COLUMN = {"email": "email_lower", "phone": "phone_e164"}


def filled_detail(fd: str, c: str, kind: str) -> str:
    """SQL, true for a found_details row `fd` that makes contact `c`'s email (kind "email") or phone ("phone")
    unconfirmed. `c` is a contacts or contacts_summary row: both carry email_lower and phone_e164."""
    return (fd + ".contact_id = " + c + ".id and " + fd + ".kind = '" + kind + "' and " + fd + ".status = 'filled'"
            " and " + fd + ".value = " + c + "." + _COLUMN[kind])


def email_unconfirmed(c: str = "c") -> str:
    """SQL, true while the contact's email is an Unconfirmed email."""
    return "exists (select 1 from found_details fdm where " + filled_detail("fdm", c, "email") + ")"


def phone_unconfirmed(c: str = "c") -> str:
    """SQL, true while the contact's phone is an Unconfirmed phone."""
    return "exists (select 1 from found_details fdm where " + filled_detail("fdm", c, "phone") + ")"


def email(c: str = "c") -> str:
    """SQL: contacts.email_lower as a match reads it, null while it is unconfirmed."""
    return "(case when " + email_unconfirmed(c) + " then null else " + c + ".email_lower end)"


def phone(c: str = "c") -> str:
    """SQL: contacts.phone_e164 as a match reads it, null while it is unconfirmed."""
    return "(case when " + phone_unconfirmed(c) + " then null else " + c + ".phone_e164 end)"
