"""The Foreman directory on the Notification Sending page (#978, spec #967 decision 3).

EXECUTED, not read: tests/js/foreman-directory-harness.js lifts notifications.js's real foremenHtml,
saveForeman and removeForeman by name. What is checked is what an admin sees per Foreman, what they
can do there, and what is sent. The server's half is test_bell_over_budget.py; the page in a real
browser, under the strict CSP and on a phone, is test_e2e_bell_foremen.py.
"""
import json
import pathlib
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "foreman-directory-harness.js"


@pytest.fixture(scope="module")
def ran():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", str(HARNESS), str(FRONTEND)],
                          capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_each_foreman_shows_their_email_and_how_they_hear(ran):
    rows = {r["name"]: r for r in ran["rows"]}
    juan = rows["Juan Ortiz"]["text"]
    assert "juan@example.test" in juan and "email only: emailed at once" in juan
    assert "Also written: Juan O." in juan
    assert "has a sign-in: gets the bell card" in rows["Ryan James"]["text"]
    assert all((r["edits"], r["removes"]) == (1, 1) for r in ran["rows"])


def test_a_foreman_with_no_email_says_they_are_not_told(ran):
    ana = ran["rows"][2]
    assert "No email: not told" in ana["text"]


def test_markup_in_a_name_or_a_spelling_is_shown_as_text(ran):
    ana = ran["rows"][2]
    assert ana["rawImg"] is False
    assert ana["name"] == "Ana &lt;img src=x onerror=alert(1)&gt;"
    assert "Also written: &lt;img" in ana["text"]


def test_an_empty_directory_says_who_still_hears(ran):
    assert ran["empty"].startswith("No Foremen yet.")
    assert "Company owner and the Estimating head" in ran["empty"]


def test_other_spellings_are_typed_in_one_field_separated_by_commas(ran):
    assert ran["spellings"] == ["Juan O.", "J. Ortiz"]


def test_only_admins_see_the_directory(ran):
    """A member given the Notification Sending tab may change the role lists, never this list."""
    assert ran["admin"] == [True, True, False, False]


def test_save_and_remove_send_one_foreman_each(ran):
    assert [(s["method"], s["url"], s["body"]) for s in ran["sent"][:3]] == [
        ("PUT", "/api/bell/foremen", {"name": "Juan Ortiz", "email": "juan@example.test",
                                      "other_spellings": ["Juan O."], "has_sign_in": False}),
        ("DELETE", "/api/bell/foremen?name=Ana%20%26%20Co", None),
        ("PUT", "/api/bell/foremen", {"name": "Juan Ortiz", "email": "nope",
                                      "other_spellings": [], "has_sign_in": False}),
    ], "a blank name is refused on the page and never sent"


def test_a_save_clears_the_form_and_reloads_and_a_refusal_says_why(ran):
    st = ran["state"]
    assert st["reset"] == 1 and st["loads"] == 2, "one save and one remove reloaded the list"
    kinds = [a[0] for a in st["alerts"]]
    assert kinds[:4] == ["ok", "err", "ok", "err"]
    assert st["alerts"][1][1].startswith("Enter the Foreman")
    assert st["alerts"][3][1] == "Enter a valid email address."


def test_a_server_without_the_bell_tables_never_says_saved_or_removed(ran):
    tail = ran["state"]["alerts"][4:]
    assert [a[0] for a in tail] == ["err", "err"]
    assert tail[0][1].startswith("Not saved:") and tail[1][1].startswith("Not removed:")
    assert "isn't set up" in tail[0][1]
