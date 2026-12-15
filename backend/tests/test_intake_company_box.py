"""Potential BD Contacts 8/9 (#1030, spec #1022): an optional Company box on both intakes.

The box is the draft key `contact_company`, beside the contact's name on the live intake (index.html) and
the v2 intake (polish-intake.html). It is one of the contact keys a project's scopes share
(drafts.SIBLING_INTAKE_KEYS), the beta sandbox copies it like the other contact fields, and the
"Project name / company" box is left as it was. The AI autofill fills it only when the notes name the
company outright: the prompt asks for that, and the server drops any company the notes do not contain,
so a guess never reaches the page (decided 9).

Saving and reloading through the real pages is the harnesses' (test_beta_intake_routing.py,
test_polish_intake_page.py), the Lead Inbox's fill is test_leads.py's, the autofill click on the page is
test_taxable_flag_reaches_every_sheet.py's, and what BD does with it is test_bd_potential_intake_company.py's.
Everything here is a fixture.
"""
import pathlib
import re

import pytest
from fastapi.testclient import TestClient

import drafts
import main

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
PAGES = ["index.html", "polish-intake.html"]


def _page(name):
    return (FRONTEND / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def _contact_box(html):
    start = html.index("<legend>Contact</legend>")
    return html[start:html.index("</fieldset>", start)]


# ── the box on both intakes ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("page", PAGES)
def test_both_intakes_have_an_optional_company_box_beside_the_contacts_name(page):
    box = _contact_box(_page(page))
    tags = re.findall(r"<input\b[^>]*>", box)
    names = [re.search(r'name="([^"]+)"', t).group(1) for t in tags if 'name="' in t]
    assert names[:2] == ["contact_name", "contact_company"], names
    company = [t for t in tags if 'name="contact_company"' in t][0]
    assert 'type="text"' in company
    assert "required" not in company, "the Company box must never block intake"
    assert "style=" not in company and not re.search(r"\son\w+=", company), "CSP: no inline style or handler"
    # beside the name: the two share one row, as Email and Phone do
    row = re.search(r'<div class="row">\s*<label>Contact name[\s\S]*?</div>', box)
    assert row and 'name="contact_company"' in row.group(0), "the Company box is not beside the name"
    label = re.search(r"<label>([^<]*?)\s*<input[^>]*name=\"contact_company\"", box)
    assert label and label.group(1).strip() == "Company (optional)", label and label.group(1)


@pytest.mark.parametrize("page", PAGES)
def test_the_project_name_company_box_is_unchanged(page):
    html = _page(page)
    assert re.search(r'Project name / company\s*<input[^>]*name="project_name"', html), (
        "the Project name / company box changed")
    assert html.count('name="contact_company"') == 1


def test_the_two_intakes_contact_boxes_agree_on_the_company_box():
    """The v2 intake keeps the live intake's Contact box; the Company box is the same tag on both."""
    def tag(page):
        return re.search(r'<input[^>]*name="contact_company"[^>]*>', _page(page)).group(0)
    assert tag("index.html") == tag("polish-intake.html")


# ── shared across a project's scopes ──────────────────────────────────────────────────────────────
def test_the_company_box_is_one_of_the_keys_a_projects_scopes_share():
    keys = drafts.SIBLING_INTAKE_KEYS
    assert "contact_company" in keys
    assert keys.index("contact_company") == keys.index("contact_name") + 1, "kept with the contact's keys"


def test_a_new_scope_copies_the_company_box(fake_supabase, monkeypatch):
    store = {"drafts": [{"id": "p1", "data": {"project_name": "Acme HQ", "contact_name": "Pat",
                                               "contact_email": "pat@acme.example.com",
                                               "contact_company": "Acme Builders"},
                         "owner_email": "kyle@x.test", "created_at": "2026-10-01",
                         "updated_at": "2026-10-20T10:00:00+00:00", "deleted_at": None}],
             "events": [], "draft_revisions": []}
    fake = fake_supabase(store)
    monkeypatch.setattr(drafts, "get_client", lambda: fake)
    out = drafts.create_sibling("p1", "Lab 2", "rj@x.test")
    child = next(r for r in store["drafts"] if r["id"] == out["id"])["data"]
    assert child["contact_company"] == "Acme Builders"


def test_a_proposal_made_from_another_estimate_carries_the_company_box():
    """Create Multiple Proposals: a child proposal copies the parent's intake (PROPOSAL_ESTIMATE_KEYS)."""
    assert "contact_company" in drafts.PROPOSAL_ESTIMATE_KEYS


def test_the_beta_sandbox_copies_the_company_box_with_the_contacts_other_fields():
    src = (FRONTEND / "js" / "polish-sandbox.js").read_text(encoding="utf-8")
    keys = re.search(r"var COPYABLE_KEYS = \[([\s\S]*?)\];", src).group(1)
    assert '"contact_company"' in keys


# ── the AI autofill fills it only when the notes name the company outright ────────────────────────
def test_the_autofill_prompt_asks_for_the_company_only_when_named_outright():
    p = main._AUTOFILL_SYSTEM_PROMPT
    assert '"contact_company":' in p
    assert "ONLY when the notes name" in p and "never guess" in p.lower()


def _autofill(monkeypatch, reply, notes, project="cobox-1"):
    monkeypatch.setattr(main, "_autofill_via_cli", lambda text: dict(reply))
    r = TestClient(main.app).post("/api/autofill", json={"notes": notes, "project_name": "Dock Floor"},
                                  headers={"Authorization": "Bearer x", "X-Project-Id": project})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body["cell_values"]


def test_an_autofill_on_notes_that_name_the_company_fills_it(monkeypatch):
    cv = _autofill(monkeypatch, {"Epoxy!B4": "Yes", "contact_company": "Prairie Ridge Builders",
                                 "reasoning": {"contact_company": "signature"}},
                   "Pat Owner, Estimator\nPrairie  Ridge builders\nNeeds a quote on 4,000 SF.", "cobox-2")
    assert cv["contact_company"] == "Prairie Ridge Builders"
    assert cv["reasoning"]["contact_company"] == "signature"


@pytest.mark.parametrize("reply", [
    {"contact_company": "Acme Builders"},          # a guess: the notes never say it
    {"contact_company": "Acme"},                   # a guess off the email domain
    {"contact_company": ""},
    {"contact_company": ["Acme Builders"]},
    {"contact_company": {"name": "Acme Builders"}},
])
def test_an_autofill_on_notes_that_do_not_name_the_company_leaves_it_blank(monkeypatch, reply):
    reply = dict(reply, **{"Epoxy!B4": "Yes", "reasoning": {"contact_company": "domain"}})
    cv = _autofill(monkeypatch, reply, "Call Pat at pat@acmebuilders.example.com about the warehouse.",
                   "cobox-3-" + re.sub(r"\W", "", repr(reply)))
    assert "contact_company" not in cv
    assert "contact_company" not in cv.get("reasoning", {})
    assert cv["Epoxy!B4"] == "Yes", "the rest of the answer is untouched"


@pytest.mark.parametrize("notes", [
    "Questions to jo@brightwater.com about the warehouse.",
    "Bid docs at https://www.brightwater.com/bids/412 for the warehouse.",
    "See www.brightwater.com for the warehouse plans.",
    "Plans on brightwater.com, warehouse job.",
    "Plans online (Brightwater.com). Warehouse job.",
    "Bid site:brightwater.com for the warehouse.",
])
def test_an_email_address_or_web_address_in_the_notes_does_not_name_the_company(monkeypatch, notes):
    """A one-word domain is not the company named outright: "Brightwater" off jo@brightwater.com is the
    domain guess the guard exists to stop (decided 9)."""
    cv = _autofill(monkeypatch, {"Epoxy!B4": "Yes", "contact_company": "Brightwater",
                                 "reasoning": {"contact_company": "domain"}},
                   notes, "cobox-5-" + re.sub(r"\W", "", notes)[:40])
    assert "contact_company" not in cv
    assert "contact_company" not in cv.get("reasoning", {})


def test_a_company_named_outright_beside_its_email_address_is_kept(monkeypatch):
    cv = _autofill(monkeypatch, {"contact_company": "Brightwater"},
                   "Brightwater asked for a quote. Questions to jo@brightwater.com.", "cobox-6")
    assert cv["contact_company"] == "Brightwater"


@pytest.mark.parametrize("filler", ["!" * 200_000, "a" * 200_000, "a." * 100_000, "a@" * 100_000],
                         ids=["bangs", "letters", "dots", "ats"])
def test_long_pasted_notes_are_read_in_linear_time(filler):
    """Pasted notes are user text: the address scan is word by word, never a backtracking pattern that
    runs in quadratic time on a long run of one character (CodeQL py/polynomial-redos)."""
    import time
    started = time.perf_counter()
    out = main._company_named_in({"contact_company": "Brightwater"}, "Brightwater asked. " + filler)
    assert time.perf_counter() - started < 2.0
    assert out == {"contact_company": "Brightwater"}


def test_a_blank_company_box_leaves_the_estimate_digest_as_it_was():
    """Both intakes save the blank box as "": an older parent that never had the key must not call its
    proposals stale the first time its intake is saved again. A typed company does move it."""
    before = {"job_name": "Dock Floor", "cell_values": {"Epoxy!E20": 4000}}
    for blank in ("", "   ", None):
        assert drafts.estimate_digest(dict(before, contact_company=blank)) == drafts.estimate_digest(before)
    assert drafts.estimate_digest(dict(before, contact_company="Acme Builders")) != drafts.estimate_digest(before)


def test_an_autofill_with_no_company_in_its_answer_changes_nothing(monkeypatch):
    cv = _autofill(monkeypatch, {"Epoxy!B4": "No", "texture": "Smooth"}, "Prairie Ridge Builders asked.",
                   "cobox-4")
    assert cv == {"Epoxy!B4": "No", "texture": "Smooth"}
