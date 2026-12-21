"""The bell's role lists on the Notification Sending page (#970, spec #967).

EXECUTED, not read: tests/js/bell-roles-harness.js lifts notifications.js's real bellRolesHtml by
name and renders the lists for an editor and for somebody who may only look. What is checked is
what a person sees per role and what they can do there.
"""
import json
import pathlib
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "bell-roles-harness.js"


@pytest.fixture(scope="module")
def ran():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", str(HARNESS), str(FRONTEND)],
                          capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_each_role_shows_its_label_and_its_people(ran):
    rows = {r["role"]: r for r in ran["viewer"]}
    assert list(rows) == ["billing", "company_owner", "estimating_head"]
    assert rows["billing"]["text"].startswith("Billing")
    assert "kylene@example.test" in rows["billing"]["text"]
    assert rows["company_owner"]["text"] == "Company ownerNobody yet."


def test_an_editor_can_add_to_and_remove_from_each_list(ran):
    for row in ran["editor"]:
        assert (row["inputs"], row["adds"]) == (1, 1), row["role"]
    removes = {r["role"]: r["removes"] for r in ran["editor"]}
    assert removes == {"billing": 1, "company_owner": 0, "estimating_head": 1}


def test_somebody_who_may_only_look_gets_no_controls(ran):
    for row in ran["viewer"]:
        assert (row["inputs"], row["adds"], row["removes"]) == (0, 0, 0), row["role"]


def test_a_save_sends_only_its_own_change(ran):
    """Two admins in two tabs: a tab that sent its whole copy of the list dropped the other tab's
    new person. Each save is one person added or taken off."""
    assert [(s["method"], s["url"], s["body"]) for s in ran["sent"]] == [
        ("PUT", "/api/bell/roles", {"role": "billing", "add": ["rj@example.test"]}),
        ("PUT", "/api/bell/roles", {"role": "billing", "remove": ["kylene@example.test"]}),
    ]


def test_an_address_holding_markup_is_shown_as_text(ran):
    head = next(r for r in ran["editor"] if r["role"] == "estimating_head")
    assert head["rawImg"] is False
    assert "&lt;img" in head["text"]
