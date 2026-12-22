"""#989 (BD auto email 1/7, spec #988): the prefactor. Nothing changes for RJ.

  * THE DRAFT POP-UP IS A SHARED PAGE PART. The pop-up the contact header's Draft email (and a call's
    Draft follow-up email) opens moved out of the contact page's own code into /bd/js/bd-draft.js
    (window.BDDraft), which This Week and the contact page both load, after the BD shell and before
    their own page script. The contact page keeps the reasons the button is on or off, its routes and
    where focus goes; the pop-up itself (its markup, Claude's wait, the boxes, Save, the Saved view and
    the words kept in this tab) is drawn only by the shared part. That the pop-up still behaves exactly
    as before is the BD browser Gmail tests (test_bd_e2e_gmail.py, unchanged); that This Week loads it
    with no console errors, and that it opens there on its own, is test_bd_e2e_draft_popup.py.
  * THE REST QUERY. In the company facts the "try" query for the 3-day rest is now the rest query
    (REST_SQL), so "try" is never mixed up with an Unanswered try (spec #988). The view column that records
    the last attempt, last_attempt_at, keeps its name. That the 3-day rest, Misses, the score and the
    Miss chips read as before is the week, priority and BD core rules tests, unchanged.
"""
from __future__ import annotations

import pathlib
import re

from bd import company_facts

ROOT = pathlib.Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
BD_JS = FRONTEND / "bd" / "js"
PART = BD_JS / "bd-draft.js"


def page_scripts(page):
    srcs = re.findall(r'<script src="(/[^"]+)"', (FRONTEND / "bd" / page).read_text(encoding="utf-8"))
    return [s.lstrip("/") for s in srcs if s.startswith("/bd/")]


def read(path):
    return path.read_text(encoding="utf-8")


# ── the shared draft pop-up ─────────────────────────────────────────────────────────────────────────
def test_this_week_and_the_contact_page_both_load_the_shared_pop_up_part_before_their_own_script():
    assert PART.is_file(), "the shared pop-up part is bd/js/bd-draft.js"
    for page, own in (("index.html", "bd/js/bd-week.js"), ("contact.html", "bd/js/bd-contact.js")):
        got = page_scripts(page)
        assert got.count("bd/js/bd-draft.js") == 1, "%s loads the pop-up part once: %r" % (page, got)
        at = got.index("bd/js/bd-draft.js")
        assert at > got.index("bd/js/bd-core.js") and at < got.index(own), \
            "%s: after the BD shell, before the page's own script: %r" % (page, got)


def test_no_other_bd_page_loads_the_pop_up_part():
    for page in ("contacts.html", "add.html", "admin.html", "review.html", "analytics.html"):
        assert "bd/js/bd-draft.js" not in page_scripts(page), page


def test_the_pop_up_is_drawn_only_by_the_shared_part():
    """Its markup (the centred pop-up / bottom sheet, the boxes, Save, the Saved view) and the tab's
    kept words are the shared part's; the contact page no longer builds any of it."""
    part, contact = read(PART), read(BD_JS / "bd-contact.js")
    for piece in ('"sheet sheet-pop cd-gd-sheet"', '"cd-gd-sheet"', 'id="cd-gd-form"', 'id="cd-gd-done"',
                  ">Save to Gmail drafts</button>", ">Saved to your Gmail drafts</h3>",
                  '"bd_gmail_draft"'):
        assert piece in part, "the shared part draws %s" % piece
        assert piece not in contact, "the contact page still builds %s" % piece
    others = [p.name for p in BD_JS.glob("*.js") if p != PART and '"sheet sheet-pop cd-gd-sheet"' in read(p)]
    assert others == [], others


def test_the_shared_part_is_window_bddraft_and_asks_no_route_itself():
    """The page hands it what to ask for (preview, save), so the No-answer email (#991) can use it with
    its own routes; the part never names a BD route."""
    part = read(PART)
    assert "window.BDDraft" in part
    assert "/api/" not in part and "Api.path(" not in part and "BDApi" not in part
    assert "BDDraft.open(" in read(BD_JS / "bd-contact.js"), "the contact page opens the shared pop-up"


# ── the rest query ──────────────────────────────────────────────────────────────────────────────────
def test_the_3_day_rest_counts_any_call_or_voicemail_through_the_rest_query():
    assert company_facts.REST_SQL == "i.kind in ('call', 'voicemail')"
    assert "filter (where " + company_facts.REST_SQL + ") as last_attempt_at" in company_facts._FACTS_SQL, \
        "last_attempt_at (the view column keeps its name) is the latest call or voicemail"
    assert "filter (where " + company_facts.REST_SQL + ") as last_attempt_at" in \
        company_facts._FACTS_WITH_CONNECTION_SQL, "the This Week rows' facts too"


def test_no_reader_of_the_company_facts_uses_the_old_name_for_the_rest_query():
    assert not hasattr(company_facts, "TRY_SQL")
    old = re.compile(r"\bTRY_SQL\b")
    here = pathlib.Path(__file__).resolve()
    hits = []
    for base, pattern in ((ROOT / "backend", "*.py"), (FRONTEND, "*.js")):
        for f in base.rglob(pattern):
            if f.resolve() == here or ".venv" in f.parts or "node_modules" in f.parts or "vendor" in f.parts:
                continue
            if old.search(f.read_text(encoding="utf-8", errors="replace")):
                hits.append(str(f.relative_to(ROOT)))
    assert hits == [], hits
    words = read(ROOT / "backend" / "bd" / "company_facts.py")
    assert "rest query" in words and "REST_SQL" in words
