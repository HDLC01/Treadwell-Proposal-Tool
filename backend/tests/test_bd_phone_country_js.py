"""The phone fields' country picker (Hanz, 2026-12-01: "add a prefix for the number and identify what
country it's from", all countries with search). bd-shared.js turns the picked country and the number as
typed locally into the number the server stores; js/bd-countries.js is the list (from libphonenumber).

Numbers are fictional: US 555-01xx, the UK drama range 020 7946 0xxx, and all-zero numbers elsewhere.
"""
from __future__ import annotations

import json
import pathlib
from html import unescape
import tempfile

import pytest

from _bd_pages import CRM_CORE_JS, SHARED_JS
from _node import last_json_line, require_node, run_node

COUNTRIES_JS = SHARED_JS.parent / "bd-countries.js"

RUNNER = """
const fs = require("fs"), vm = require("vm");
const ctx = {}; ctx.window = ctx; vm.createContext(ctx);
for (const f of [process.argv[2], process.argv[3], process.argv[4]]) vm.runInContext(fs.readFileSync(f, "utf8"), ctx);
const calls = JSON.parse(fs.readFileSync(process.argv[5], "utf8"));
console.log(JSON.stringify(calls.map(([name, args]) => {
  try { return { ok: ctx.BD[name].apply(ctx.BD, args) }; } catch (e) { return { error: String(e) }; }
})));
"""


def call(*calls):
    require_node()
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp) / "run.js"
        data = pathlib.Path(tmp) / "calls.json"
        js.write_text(RUNNER, encoding="utf-8")
        data.write_text(json.dumps([[n, list(a)] for n, a in calls]), encoding="utf-8")
        proc = run_node(js, COUNTRIES_JS, CRM_CORE_JS, SHARED_JS, data)
    assert proc.returncode == 0, proc.stderr[-3000:]
    res = last_json_line(proc.stdout)
    errors = [r["error"] for r in res if "error" in r]
    assert not errors, errors
    return [r["ok"] for r in res]


def one(name, *args):
    return call((name, args))[0]


@pytest.mark.parametrize("iso,typed,want", [
    ("US", "816-555-0142", "816-555-0142"),            # the US: exactly as typed, as today
    ("CA", "613-555-0142", "613-555-0142"),            # the other +1 countries read the same way
    ("GB", "020 7946 0958", "+44 20 7946 0958"),       # the local leading 0 goes, the code comes in
    ("GB", "20 7946 0958", "+44 20 7946 0958"),        # typed without it: nothing to drop
    ("GB", "(020) 7946 0958", "+44 (20) 7946 0958"),
    ("IT", "06 0000 0000", "+39 06 0000 0000"),        # Italy keeps its 0
    ("RU", "8 999 000 00 00", "+7 999 000 00 00"),     # Russia's local prefix is 8
    ("RU", "812 123 00 00", "+7 812 123 00 00"),       # 10 digits already: that 8 is the number's
    ("HU", "06 1 234 0000", "+36 1 234 0000"),         # a two-digit trunk
    ("GB", "0044 20 7946 0958", "+44 20 7946 0958"),   # 00 = the international prefix, like +
    ("PH", "00 44 20 7946 0958", "+44 20 7946 0958"),
    ("US", "011 44 20 7946 0958", "+44 20 7946 0958"), # 011 from a +1 country
    ("PH", "0900 000 0000", "+63 900 000 0000"),
    ("PH", "+44 20 7946 0958", "+44 20 7946 0958"),    # a typed + wins over the picker
    ("PH", "  +44 20 7946 0958 ", "+44 20 7946 0958"),
    ("PH", "", ""),
    ("ZZ", "816-555-0142", "816-555-0142"),            # an unknown country reads as the US
])
def test_compose_phone(iso, typed, want):
    assert one("composePhone", iso, typed) == want


def test_a_composed_number_is_the_e164_the_server_derives():
    got = call(("e164", ["+44 20 7946 0958"]), ("e164", ["+63 900 000 0000"]), ("e164", ["+7 999 000 00 00"]))
    assert got == ["+442079460958", "+639000000000", "+79990000000"]


@pytest.mark.parametrize("phone,want", [
    ("+442079460958", "GB"), ("+44 20 7946 0958", "GB"), ("816-555-0142", "US"), ("+1 613 555 0142", "US"),
    ("+79990000000", "RU"),                            # +7 is Russia's and Kazakhstan's: the main one
    ("+63 900 000 0000", "PH"), ("+39 06 0000 0000", "IT"), ("", "US"), (None, "US"), ("call me", "US"),
])
def test_country_of_phone(phone, want):
    assert one("countryOfPhone", phone) == want


@pytest.mark.parametrize("phone,iso,want", [
    ("+44 20 7946 0958", "GB", "02079460958"),         # the edit field shows it as written locally
    ("+7 812 123 00 00", "RU", "88121230000"),
    ("913-555-0101", "US", "913-555-0101"),            # a US number as typed
    ("", "US", ""),
])
def test_national_of_phone(phone, iso, want):
    assert one("nationalOfPhone", phone, iso) == want


EXAMPLES = json.loads((pathlib.Path(__file__).parent / "fixtures" / "bd_phone_examples.json").read_text(encoding="utf-8"))


def test_every_countrys_number_comes_back_the_same_from_the_edit_box():
    """libphonenumber's example number for each main country: the Edit box shows it the local way
    (nationalOfPhone) and saving that unchanged gives the same number back (composePhone). Numbers
    under 8 digits are outside the + rule and skipped."""
    calls = []
    for iso, e in sorted(EXAMPLES.items()):
        calls.append(("e164", [e]))
        calls.append(("countryOfPhone", [e]))
    got = call(*calls)
    usable = [(iso, e) for (iso, e), ok in zip(sorted(EXAMPLES.items()), got[0::2]) if ok == e]
    assert len(usable) > 190
    assert [c for (iso, _), c in zip(sorted(EXAMPLES.items()), got[1::2]) if (iso, _) in usable] == [iso for iso, _ in usable]
    national = call(*[("nationalOfPhone", [e, iso]) for iso, e in usable])
    back = call(*[("composePhone", [iso, n]) for (iso, _), n in zip(usable, national)])
    again = call(*[("e164", [b]) for b in back])
    assert [(iso, a) for (iso, e), a in zip(usable, again) if a != e] == []


def test_the_error_names_what_to_type():
    us, gb, ok, empty = call(("phoneError", ["US", "555-01"]), ("phoneError", ["GB", "123"]),
                             ("phoneError", ["GB", "020 7946 0958"]), ("phoneError", ["US", ""]))
    assert us == "Enter a 10-digit US number, like 816-555-0142, or pick the number's country"
    assert gb == "That doesn't look like a United Kingdom number."
    assert (ok, empty) == ("", "")


def test_the_options_put_the_us_first_then_every_country_by_name():
    html = one("countryOptions", "PH")
    first = html.split("</option>")[0]
    assert first == '<option value="US">United States +1'
    assert '<option disabled>' in html.split("</option>")[1]
    assert '<option value="PH" selected>Philippines +63' in html
    assert html.count("<option value=") == 245 and html.count(" selected") == 1
    names = [unescape(part.split(">")[-1]).rsplit(" +", 1)[0] for part in html.split("</option>")[2:-1]]
    assert names == sorted(names, key=str.lower)
