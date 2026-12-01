"""phone.py: phone numbers to E.164 and the last-10 match key, the same answers as the frontend's
shared.js e164() and the database's bd_e164() (which derives contacts.phone_e164).

A US number is 10 digits (or 11 starting with 1). Any other country's number starts with + and its
country code (Hanz, 2026-12-01: "+ country code"). Every number here is fictional: US 555-01xx and
the UK's drama range 020 7946 0xxx."""
from __future__ import annotations

import json
import pathlib
import tempfile

import pytest

from bd import phone
from _node import last_json_line, run_node
from _bd_pages import SHARED_JS, needs_bd_page_helpers


CASES = [
    ("816.555.0110", "+18165550110"),
    ("816-555-0110", "+18165550110"),
    ("(913) 555-0117", "+19135550117"),
    ("913 555 0117", "+19135550117"),
    ("+1 816 555 0110", "+18165550110"),
    ("+1 (816) 555-0110", "+18165550110"),
    ("1-816-555-0110", "+18165550110"),
    ("18165550110", "+18165550110"),
    ("8165550110", "+18165550110"),
    ("816.555.0110 ext. 4", None),         # 11 digits not starting with 1
    ("555-0110", None),                    # 7 digits
    ("2-816-555-0110", None),              # 11 digits starting with 2
    # Another country: + and the country code, 8 to 15 digits in all.
    ("+44 20 7946 0958", "+442079460958"),
    ("+44 (0)20 7946 0958", "+442079460958"),      # the "(0)" a UK or European number is written with
    ("+44 (0) 20 7946 0958", "+442079460958"),
    ("+816 555 0110", "+8165550110"),              # + means a country code: +81. Migration 006 keeps
                                                   # a SAVED number like this US (test_bd_migrate_006)
    ("\n+44 20 7946 0958", None),                  # only spaces and tabs may come before the +
    ("\u00a0+44 20 7946 0958", None),
    ("  +44 20 7946 0958", "+442079460958"),       # spaces before the + are fine
    ("\t+44 20 7946 0958", "+442079460958"),
    ("+44 2079 46", "+44207946"),                   # 8 digits, the shortest
    ("+44 20 7946 0958 123", "+442079460958123"),  # 15 digits, the longest
    ("+44 20 7946 0958 1234", None),                # 16 digits
    ("+44 2079 4", None),                           # 7 digits
    ("020 7946 0958", None),                        # no + : not US, and no country code
    ("44 20 7946 0958", None),                      # the country code without its +
    ("tel +44 20 7946 0958", None),                 # the + must come first
    # A + number starting with 1 is a US one, so it is exactly 11 digits.
    ("+1 816 555 0110 ext 4", None),
    ("+1 816 555 011", None),
    ("+18165550110", "+18165550110"),
    ("", None),
    (None, None),
    ("call the office", None),
    ("٨١٦٥٥٥٠١١٠", None),                  # Arabic-Indic digits are not phone digits
]


@pytest.mark.parametrize("raw,want", CASES)
def test_to_e164(raw, want):
    assert phone.to_e164(raw) == want


def test_last10_is_the_match_key():
    assert phone.last10("+1 (816) 555-0110") == "8165550110"
    assert phone.last10("816.555.0110") == "8165550110"
    assert phone.last10("+18165550110") == "8165550110"
    assert phone.last10("555-0110") is None
    assert phone.last10(None) is None
    assert phone.last10("+44 20 7946 0958") == "2079460958"


def test_display_matches_fmtPhone():
    assert phone.display("816.555.0110") == "816-555-0110"
    assert phone.display("+1 913 555 0117") == "913-555-0117"
    assert phone.display("555-0110") == "555-0110"
    assert phone.display("+44 20 7946 0958") == "+442079460958"     # another country: its E.164
    assert phone.display("020 7946 0958") == "020 7946 0958"         # not a number: as typed
    assert phone.display(None) == ""


@needs_bd_page_helpers
def test_python_and_the_frontend_agree():
    raws = [raw for raw, _ in CASES]
    script = """
const fs = require("fs"), vm = require("vm");
const ctx = {}; ctx.window = ctx; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
const raws = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));
console.log(JSON.stringify(raws.map((r) => ctx.BD.e164(r))));
"""
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp) / "e164.js"
        data = pathlib.Path(tmp) / "raws.json"
        js.write_text(script, encoding="utf-8")
        data.write_text(json.dumps(raws), encoding="utf-8")
        proc = run_node(js, SHARED_JS, data)
    assert proc.returncode == 0, proc.stderr
    assert last_json_line(proc.stdout) == [phone.to_e164(r) for r in raws]


def test_the_database_derives_the_same_e164(bd_db):
    for raw, want in CASES:
        got = bd_db.execute("select bd_e164(%s) as e", (raw,)).fetchone()["e"]
        assert got == want, (raw, got)
