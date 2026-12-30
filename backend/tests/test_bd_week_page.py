"""This Week, /bd/ (#807): how the page starts, in node, with the tool's shell stood in for.

BD's This Week moved in over #806's greeting home page. Before it draws a week it decides, from the
one /api/bd/me answer the sidebar's BD group also reads (TWAuth.bdMe), whether to draw one at all:

  * no BD login, a turned-off one, the tool's sign-in gate's 401/403 (no message field), BD's 503s and
    no network: the page says the server's own sentence (TWAuth.bdFailure's words, the same the
    sidebar shows) and shows no data: no summary card, no week request;
  * ROLE HOME (BD's old shell's redirect, now in the page): a role whose BD home is Contacts, the
    assistant (can.week false), is sent to the Contacts page with location.replace, before any week
    request. The week route refusing a role (403) sends it there too;
  * a manager or admin with no ?owner= is asked whose week to look at (GET /api/bd/users), and no week
    is asked for until they choose;
  * a salesperson's week is asked for at /api/bd/week (BD's routes live under /api/bd/ now); a week
    that does not load says the server's sentence and offers Try again;
  * a page the tool refused (TWAuth.ready never settles) is never painted over;
  * every value goes in as text.

Executed by tests/js/bd/bd-page-harness.js with the tool's crm-core.js and the page's scripts in the
page's own order. The week itself, drawn and used, is tests/test_bd_e2e_week.py (a real Chromium).
"""
from __future__ import annotations

import json
import pathlib
import re
from html import unescape as html_unescape

import pytest

from _node import last_json_line, require_node, run_node

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "bd" / "bd-page-harness.js"
PAGE = FRONTEND / "bd" / "index.html"
IDS = ["main", "wk-eyebrow", "wk-greeting", "week-sub", "live", "summary", "wk-layout", "wk-main", "lists",
       "finish", "wk-tray", "owner-field", "owner-pick", "wk-due-banner"]
MORNING = "2026-11-04T09:30:00-06:00"
CONTACTS = "/bd/contacts.html"

# BD's can() by hand (api-contract.md): "week" for every BD role but the assistant; "send" for a
# salesperson and the admins; "run_batch" for the admins; "pick_owner" for a manager and the admins.
CAN = {
    "salesperson": {"week": True, "send": True, "run_batch": False, "pick_owner": False},
    "assistant": {"week": False, "send": False, "run_batch": False, "pick_owner": False},
    "manager": {"week": True, "send": False, "run_batch": False, "pick_owner": True},
    "admin": {"week": True, "send": True, "run_batch": True, "pick_owner": True},
}


def page_scripts():
    """The page's own local scripts after the tool's shell, in its order (bd/js/...)."""
    srcs = re.findall(r'<script src="(/[^"]+)"', PAGE.read_text(encoding="utf-8"))
    return [s.lstrip("/") for s in srcs if s.startswith("/bd/")]


def me(name, role, uid=1):
    return {"status": 200, "body": {"ok": True, "user": {"id": uid, "name": name, "email": "avery.quill@example.com",
                                                         "role": role, "active": True},
                                    "can": CAN[role], "today": "2026-11-04", "timezone": "America/Chicago"}}


def run(tmp_path, bd_me, responses=None, ready=True, name="s"):
    require_node()
    sc = {"scripts": ["js/crm-core.js"] + page_scripts(), "token": "tok", "ready": ready, "bdMe": bd_me,
          "now": MORNING, "ids": IDS, "responses": responses or {}}
    f = tmp_path / ("%s.json" % name)
    f.write_text(json.dumps(sc), encoding="utf-8")
    proc = run_node(HARNESS, FRONTEND, f)
    assert proc.returncode == 0, proc.stderr[-3000:]
    out = last_json_line(proc.stdout)
    assert out["threw"] is None, out["threw"]
    return out


def asked(out):
    return [(f["method"], f["url"].split("?")[0]) for f in out["fetches"]]


def test_the_page_runs_the_bd_shell_then_the_call_sheet_then_the_week():
    assert page_scripts() == ["bd/js/bd-api.js", "bd/js/bd-shared.js", "bd/js/bd-core.js", "bd/js/bd-call.js",
                              "bd/js/bd-check.js", "bd/js/bd-draft.js", "bd/js/bd-week.js"]


@pytest.mark.parametrize("answer,sentence", [
    ({"status": 403, "body": {"ok": False, "error": "forbidden",
                              "message": "You don't have a BD role. Ask a BD admin to add you."}},
     "You don't have a BD role. Ask a BD admin to add you."),
    ({"status": 403, "body": {"ok": False, "error": "forbidden",
                              "message": "Your BD login is turned off. Ask a BD admin to turn it back on."}},
     "Your BD login is turned off. Ask a BD admin to turn it back on."),
    # the tool's own sign-in gate: {ok: false, error: <sentence>}, no message field
    ({"status": 403, "body": {"ok": False, "error": "Your account is paused. Ask an admin to turn it back on."}},
     "Your account is paused. Ask an admin to turn it back on."),
    ({"status": 401, "body": {"ok": False, "error": "Sign-in expired. Sign in again."}},
     "Sign-in expired. Sign in again."),
    ({"status": 503, "body": {"ok": False, "error": "unavailable", "message": "The BD CRM is not turned on."}},
     "The BD CRM is not turned on."),
    ({"status": 0, "body": None}, "Can't reach the server. Check your connection and try again."),
    ({"status": 502, "body": None}, "The BD CRM isn't answering right now. Try again in a minute."),
])
def test_no_bd_access_shows_the_servers_sentence_and_no_data(tmp_path, answer, sentence):
    out = run(tmp_path, answer)
    assert out["els"]["wk-greeting"]["text"] == "BD CRM"
    assert out["els"]["week-sub"]["text"] == sentence
    assert out["els"]["summary"]["hidden"] is True
    assert out["els"]["wk-tray"]["hidden"] is True
    assert out["els"]["lists"]["text"] == ""
    assert out["fetches"] == [], "no week, no settings: there is nothing this person may read"
    assert out["replaced"] == []


def test_a_bd_code_alone_is_not_shown_as_a_sentence(tmp_path):
    out = run(tmp_path, {"status": 403, "body": {"ok": False, "error": "forbidden"}})
    assert out["els"]["week-sub"]["text"] == "You don't have a BD role."


def test_the_assistant_is_sent_to_the_contacts_page_before_any_week_request(tmp_path):
    """Her BD home is Contacts (BD's old shell sent her there; the page does it now)."""
    out = run(tmp_path, me("Casey Moret", "assistant", uid=3))
    assert out["replaced"] == [CONTACTS]
    assert out["fetches"] == []


def test_a_role_the_week_route_refuses_is_sent_to_the_contacts_page(tmp_path):
    refused = {"status": 403, "body": {"ok": False, "error": "forbidden", "message": "The weekly list is the salesperson's."}}
    out = run(tmp_path, me("Avery Quill", "salesperson"), responses={"GET /api/bd/week": refused,
                                                                     "GET /api/bd/settings": {"status": 200, "body": {"ok": True, "settings": {}}}})
    assert ("GET", "/api/bd/week") in asked(out)
    assert out["replaced"] == [CONTACTS]


def test_a_salesperson_asks_for_the_week_and_the_settings_under_api_bd(tmp_path):
    down = {"status": 503, "body": {"ok": False, "error": "unavailable", "message": "The BD database is not answering."}}
    out = run(tmp_path, me("Avery Quill", "salesperson"), responses={"GET /api/bd/week": down})
    # /api/bd/me/recorder: whether the Call recorder is on, for the warning by the Call buttons (#846).
    assert sorted(set(asked(out))) == [("GET", "/api/bd/me/recorder"), ("GET", "/api/bd/settings"), ("GET", "/api/bd/week")]
    assert all(f["headers"].get("Authorization") == "Bearer tok" for f in out["fetches"])
    assert "The BD database is not answering." in out["els"]["lists"]["text"]
    assert 'id="retry"' in out["els"]["lists"]["html"] and "Try again" in out["els"]["lists"]["text"]
    assert out["replaced"] == []


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_a_manager_or_admin_is_asked_whose_week_and_no_week_is_asked_for(tmp_path, role):
    users = {"status": 200, "body": {"ok": True, "total": 4, "items": [
        {"id": 1, "name": "Avery Quill", "role": "salesperson"},
        {"id": 2, "name": "Blair Fenn", "role": "salesperson"},
        {"id": 3, "name": "Casey Moret", "role": "assistant"},
        {"id": 4, "name": "Devon Hale", "role": "manager"}]}}
    out = run(tmp_path, me("Devon Hale", role, uid=4), responses={"GET /api/bd/users": users}, name=role)
    assert ("GET", "/api/bd/week") not in asked(out)
    assert out["els"]["week-sub"]["text"] == "Choose whose week to look at."
    assert out["els"]["wk-greeting"]["text"] == "Good morning, Devon"
    lists = out["els"]["lists"]
    assert "Whose week?" in lists["text"]
    # The salespeople, and only they: an assistant or a manager has no weekly list.
    assert re.findall(r'data-pick="(\d+)"', lists["html"]) == ["1", "2"]
    assert "Casey" not in lists["text"] and "Devon" not in lists["text"]


def test_one_request_for_me_shared_with_the_sidebar(tmp_path):
    out = run(tmp_path, me("Casey Moret", "assistant", uid=3))
    assert ("GET", "/api/bd/me") not in asked(out), "the page asks TWAuth.bdMe(), never /api/bd/me on its own"


def test_a_page_the_tool_refused_is_not_painted_over(tmp_path):
    out = run(tmp_path, me("Avery Quill", "salesperson"), ready=False)
    assert out["els"]["wk-greeting"]["text"] == "" and out["els"]["week-sub"]["text"] == ""
    assert out["fetches"] == [] and out["replaced"] == []


def test_values_go_in_as_text(tmp_path):
    hostile = {"status": 403, "body": {"ok": False, "error": "forbidden", "message": "<b>No</b> role"}}
    out = run(tmp_path, hostile)
    sub = out["els"]["week-sub"]
    assert sub["text"] == "<b>No</b> role" and "<b>" not in sub["html"]
    users = {"status": 200, "body": {"ok": True, "total": 1, "items": [
        {"id": 1, "name": "<img src=x onerror=alert(1)>", "role": "salesperson"}]}}
    out = run(tmp_path, me("Devon Hale", "manager", uid=4), responses={"GET /api/bd/users": users}, name="hostile")
    assert "<img" not in out["els"]["lists"]["html"] and "&lt;img" in out["els"]["lists"]["html"]


# ── the empty week (no list yet): its words and buttons come from the server ─────────────────────
def empty_week():
    """A WeekView with no batch (docs/bd/api-contract.md), as GET /api/bd/week answers before Friday."""
    return {"status": 200, "body": {"ok": True, "week": {
        "week_start": "2026-11-02", "week_end": "2026-11-08", "owner": {"id": 1, "name": "Avery Quill"},
        "batch": None, "batches": [], "tasks": [], "rows": [], "done_count": 0, "total": 0, "due_count": 0,
        "pace": {"year": 2026, "as_of": "2026-11-04", "required_to_date": 0.0, "completed": 0, "target_total": 0,
                 "pct": 0, "delta": 0, "label": "2026 BD Pace: 0%"},
        "weekly_meetings": {"count": 0, "goal": 5}, "touches_this_week": 0}}}


def settings(run_day="friday", run_hour=16):
    return {"status": 200, "body": {"ok": True, "settings": {"ai_enabled": False, "weekly": {
        "new_count": 5, "followup_count": 5, "run_day": run_day, "run_hour": run_hour, "enabled": True}}}}


def empty_text(out):
    return re.sub(r"\s+", " ", out["els"]["lists"]["text"])


@pytest.mark.parametrize("run_day, run_hour, words", [
    ("thursday", 9, "The next list arrives Thursday at 9 AM."),
    ("friday", 16, "The next list arrives Friday at 4 PM."),
    ("monday", 0, "The next list arrives Monday at 12 AM."),
    ("saturday", 12, "The next list arrives Saturday at 12 PM."),
    ("sunday", 23, "The next list arrives Sunday at 11 PM."),
])
def test_the_empty_week_says_when_the_next_list_arrives_from_the_settings(tmp_path, run_day, run_hour, words):
    """settings.weekly.run_day / run_hour are what the Friday worker runs on (bd/weekly_worker.py)."""
    out = run(tmp_path, me("Avery Quill", "salesperson"),
              responses={"GET /api/bd/week": empty_week(), "GET /api/bd/settings": settings(run_day, run_hour)})
    assert "Nothing on the list this week." in empty_text(out)
    assert words in empty_text(out), empty_text(out)


def test_without_the_settings_the_empty_week_says_friday_at_4_pm(tmp_path):
    down = {"status": 503, "body": {"ok": False, "error": "unavailable", "message": "Not now."}}
    out = run(tmp_path, me("Avery Quill", "salesperson"),
              responses={"GET /api/bd/week": empty_week(), "GET /api/bd/settings": down})
    assert "The next list arrives Friday at 4 PM." in empty_text(out), empty_text(out)


def test_what_the_page_offers_follows_can_and_not_the_role_name(tmp_path):
    """The page reads /api/bd/me's can (bd/auth.py can()), never a role name: a login whose can grants
    only "week" gets no picker and no buttons, whatever its role says, and one whose can grants
    "send" and "run_batch" gets Give me another and the manual run."""
    bare = me("Emery Stoll", "admin", uid=5)
    bare["body"]["can"] = {"week": True, "send": False, "run_batch": False, "pick_owner": False}
    out = run(tmp_path, bare, responses={"GET /api/bd/week": empty_week(), "GET /api/bd/settings": settings()},
              name="bare")
    assert ("GET", "/api/bd/week") in asked(out), "no pick_owner: no chooser, the week is asked for"
    html = out["els"]["lists"]["html"]
    assert "Nothing on the list this week." in out["els"]["lists"]["text"]
    assert 'data-act="ten-more"' not in html and 'data-act="run-weekly"' not in html

    full = me("Avery Quill", "salesperson")
    full["body"]["can"] = {"week": True, "send": True, "run_batch": True, "pick_owner": False}
    out = run(tmp_path, full, responses={"GET /api/bd/week": empty_week(), "GET /api/bd/settings": settings()},
              name="full")
    html = out["els"]["lists"]["html"]
    assert 'data-act="ten-more"' in html and 'data-act="run-weekly"' in html
    assert "Give me another" in out["els"]["lists"]["text"] and "10 more" not in out["els"]["lists"]["text"]

    picker = me("Avery Quill", "salesperson")
    picker["body"]["can"] = {"week": True, "send": False, "run_batch": False, "pick_owner": True}
    users = {"status": 200, "body": {"ok": True, "total": 1, "items": [{"id": 1, "name": "Avery Quill", "role": "salesperson"}]}}
    out = run(tmp_path, picker, responses={"GET /api/bd/users": users}, name="picker")
    assert ("GET", "/api/bd/week") not in asked(out)
    assert out["els"]["week-sub"]["text"] == "Choose whose week to look at."


# ── a task's name opens the contact page (#808) ──────────────────────────────────────────────────
def week_with_dana():
    """Avery's week with one open follow-up, Dana Whitlow (contact 21), as GET /api/bd/week answers."""
    out = empty_week()
    w = out["body"]["week"]
    w["batch"] = {"id": 201, "kind": "friday", "owner": {"id": 1, "name": "Avery Quill"}, "week_start": "2026-11-02",
                  "generated_at": "2026-10-30T16:00:00-05:00"}
    w["batches"] = [w["batch"]]
    w["tasks"] = [{"id": 302, "batch_id": 201, "kind": "followup", "status": "open", "score": 82,
                   "reason": "Key account.", "reasons": ["Key account"], "done_at": None, "snoozed_until": None,
                   "contact": {"id": 21, "name": "Dana Whitlow", "title": "Project Manager", "phone": "913-555-0101",
                               "phone_e164": "+19135550101", "company": {"id": 10, "name": "Prairie Ridge Builders LLC"},
                               "category": "bd", "importance": 3, "confirmed": True}}]
    w["rows"] = [row_of(w["tasks"][0], "ten")]
    w["total"] = 1
    return out


def person_of(task, **over):
    """A WeekRow person (docs/bd/api-contract.md) for a task's contact."""
    c = task["contact"]
    p = {"id": c["id"], "name": c["name"], "title": c.get("title"), "phone": c.get("phone"),
         "phone_e164": c.get("phone_e164"), "email": None, "confirmed": c.get("confirmed", True),
         "last_live_at": None, "attempts_since_live": 0, "promised_date": None, "next_step": None,
         "next_step_date": None, "task_id": task["id"], "not_right_person": False}
    p.update(over)
    return p


def row_of(task, section, people=None, **over):
    """The WeekRow of one task (its company, its person first), as GET /api/bd/week answers (#828)."""
    r = {"id": task["id"], "section": section, "batch_id": task["batch_id"], "task_ids": [task["id"]],
         "kind": task["kind"], "status": task["status"], "done_at": task["done_at"],
         "snoozed_until": task["snoozed_until"], "reason": task["reason"], "reasons": task["reasons"],
         "score": task["score"], "company": task["contact"]["company"], "misses": 0, "last_live_at": None,
         "people": people or [person_of(task)]}
    r.update(over)
    return r


def test_a_task_names_its_contact_with_a_link_to_the_contact_page(tmp_path):
    """The contact page has moved (#808): the name, Next up's "Open Dana Whitlow" go there, back to This Week."""
    out = run(tmp_path, me("Avery Quill", "salesperson"),
              responses={"GET /api/bd/week": week_with_dana(), "GET /api/bd/settings": settings()}, name="dana")
    html = out["els"]["lists"]["html"]
    links = re.findall(r'href="(/bd/[^"]*)"', html)
    assert links and set(links) == {"/bd/contact.html?id=21&amp;from=week"}, links
    assert "Open Dana Whitlow" in html



# ── a list made only to pin a maintenance follow-up (#810) ────────────────────────────────────────
def week_with_a_pin_only_list(bd_call=False):
    """Dana's week, plus a list of its own (batch 210, ten_more) the server made when a company became a
    maintenance account and Hal's follow-up had to be pinned (#810; a move adds nothing mid-week since
    #859, 2026-12-02, but such lists already made stay and are still drawn): it holds that pin alone.
    With `bd_call`, a Give me another list (211) holds one BD call too, and an older one of the same week
    (212, a week from before #1016 may hold several) one more."""
    out = week_with_dana()
    w = out["body"]["week"]
    pin_list = {"id": 210, "kind": "ten_more", "owner": {"id": 1, "name": "Avery Quill"}, "week_start": "2026-11-02",
                "generated_at": "2026-11-04T09:00:00-06:00"}
    w["batches"] = [w["batch"], pin_list]
    w["tasks"] = [{"id": 320, "batch_id": 210, "kind": "maintenance", "status": "open", "score": 0,
                   "reason": "Maintenance follow-up is due.", "reasons": ["Maintenance follow-up is due"],
                   "done_at": None, "snoozed_until": None,
                   "contact": {"id": 30, "name": "Hal Brecken", "title": "", "phone": "785-555-0110",
                               "phone_e164": "+17855550110", "company": {"id": 17, "name": "Kaw Valley Cold Storage"},
                               "category": "maintenance", "importance": 1, "confirmed": False}}] + w["tasks"]
    if bd_call:
        w["batches"].append({"id": 211, "kind": "ten_more", "owner": {"id": 1, "name": "Avery Quill"},
                             "week_start": "2026-11-02", "generated_at": "2026-11-04T10:00:00-06:00"})
        w["tasks"].append({"id": 321, "batch_id": 211, "kind": "new", "status": "open", "score": 40,
                           "reason": "Never reached.", "reasons": ["Never reached"], "done_at": None,
                           "snoozed_until": None,
                           "contact": {"id": 32, "name": "Wes Calder", "title": "", "phone": "913-555-0112",
                                       "phone_e164": "+19135550112", "company": {"id": 18, "name": "Osage Plains Brewing"},
                                       "category": "bd", "importance": 1, "confirmed": False}})
        w["batches"].append({"id": 212, "kind": "ten_more", "owner": {"id": 1, "name": "Avery Quill"},
                             "week_start": "2026-11-02", "generated_at": "2026-11-04T11:00:00-06:00"})
        w["tasks"].append({"id": 322, "batch_id": 212, "kind": "new", "status": "done", "score": 40,
                           "reason": "Never reached.", "reasons": ["Never reached"],
                           "done_at": "2026-11-04T11:30:00-06:00", "snoozed_until": None,
                           "contact": {"id": 33, "name": "Ada Reyes", "title": "", "phone": "913-555-0113",
                                       "phone_e164": "+19135550113", "company": {"id": 20, "name": "Flint Hills Millwork"},
                                       "category": "bd", "importance": 1, "confirmed": False}})
    by_id = {t["id"]: t for t in w["tasks"]}
    w["rows"] = [row_of(by_id[320], "due"), row_of(by_id[302], "ten")] + (
        [row_of(by_id[321], "more"), row_of(by_id[322], "more")] if bd_call else [])
    return out


def test_a_list_holding_only_a_pinned_follow_up_is_not_an_extra_list(tmp_path):
    """Stage 1's open item (a): the pin shows under Due now (here as Next up), and there is no
    "Extra companies" list for the list the server made to hold it."""
    out = run(tmp_path, me("Avery Quill", "salesperson"),
              responses={"GET /api/bd/week": week_with_a_pin_only_list(), "GET /api/bd/settings": settings()}, name="pin")
    text = out["els"]["lists"]["text"]
    assert "Hal Brecken" in text
    assert "Extra companies" not in text and 'id="wk-extra"' not in out["els"]["lists"]["html"], text[:600]


def test_give_me_another_rows_are_one_list_whatever_batch_holds_them(tmp_path):
    """#1016: the rows Give me another added (section "more") are ONE "Extra companies" list, even across
    two ten_more batches of one week, after a pin-only list that is not one of them: Wes (open) listed,
    Ada (done) counted, "1 of 2 extra done"; the old "N more (to get ahead)" lists are gone."""
    out = run(tmp_path, me("Avery Quill", "salesperson"),
              responses={"GET /api/bd/week": week_with_a_pin_only_list(bd_call=True), "GET /api/bd/settings": settings()},
              name="pin-and-extra")
    text, html = out["els"]["lists"]["text"], out["els"]["lists"]["html"]
    assert "to get ahead" not in text and "data-batch=" not in html, text[:800]
    assert html.count('class="section wk-extra"') == 1 and html.count("Extra companies") == 1
    assert "1 of 2 extra done" in text
    extra = html[html.index('id="wk-extra"'):]
    assert "Osage Plains Brewing" in extra and 'data-task="321"' in extra and 'data-task="320"' not in extra


# ── one row per company (#828) ────────────────────────────────────────────────────────────────────
def task(tid, kind, status, cid, name, company, title=None, phone=None, score=50, reasons=None, done_at=None,
         category="bd", importance=1):
    return {"id": tid, "batch_id": 201, "kind": kind, "status": status, "score": score,
            "reason": ". ".join(reasons or []) + ".", "reasons": reasons or [], "done_at": done_at,
            "snoozed_until": None,
            "contact": {"id": cid, "name": name, "title": title, "phone": phone,
                        "phone_e164": ("+1" + phone.replace("-", "")) if phone else None, "company": company,
                        "category": category, "importance": importance, "confirmed": True}}


KAW = {"id": 17, "name": "Kaw Valley Cold Storage"}
PRAIRIE = {"id": 10, "name": "Prairie Ridge Builders LLC"}
CEDAR = {"id": 14, "name": "Cedar Creek Concrete"}
JUNIPER = {"id": 19, "name": "Juniper Hollow Dental & Orthodontics Professional Building Partners"}


def company_week():
    """Avery's week, worked by hand. The 10 (batch 201), four companies (#859: maintenance rows are
    inside the 10): Kaw Valley (Hal 301 and Nora 331, both due: ONE maintenance row), Prairie Ridge (a
    week built before #828 with two tasks there, Dana 302 and Sue 340: ONE row, Dana first; 2 misses
    since a live talk on Jun 1), Juniper Hollow (Ivy 304, never reached after 2 tries, no phone) and
    Cedar Creek (Priya 303, done). So "1 of 4 done", "Due now: 1 maintenance account", "3 calls to go",
    and four task nodes, not six."""
    out = empty_week()
    w = out["body"]["week"]
    w["batch"] = {"id": 201, "kind": "friday", "owner": {"id": 1, "name": "Avery Quill"}, "week_start": "2026-11-02",
                  "generated_at": "2026-10-30T16:00:00-05:00"}
    w["batches"] = [w["batch"]]
    hal = task(301, "maintenance", "open", 30, "Hal Brecken", KAW, "Plant Manager", "785-555-0110",
               reasons=["Follow-up was due Fri, Oct 30"], category="maintenance")
    nora = task(331, "maintenance", "open", 31, "Nora Lindqvist", KAW, "Maintenance Lead", "785-555-0111",
                reasons=["No follow-up logged yet"], category="maintenance")
    dana = task(302, "followup", "open", 21, "Dana Whitlow", PRAIRIE, "Project Manager", "913-555-0101", score=82,
                reasons=["Key account", "Quote out 3 weeks"], importance=3)
    sue = task(340, "followup", "open", 34, "Sue Marlow", PRAIRIE, "Estimator", "913-555-0107", score=61,
               reasons=["Last live talk 5 months ago"])
    ivy = task(304, "new", "open", 36, "Ivy Torres", JUNIPER, "Office Manager", None, score=44,
               reasons=["Never reached after 2 tries"])
    priya = task(303, "new", "done", 25, "Priya Nandan", CEDAR, "Superintendent", "913-555-0105", score=40,
                 reasons=["Never contacted"], done_at="2026-11-03T10:15:00-06:00")
    w["tasks"] = [hal, nora, dana, sue, ivy, priya]
    w["rows"] = [
        row_of(hal, "ten", [person_of(hal), person_of(nora)], task_ids=[301, 331]),
        row_of(dana, "ten", [
            person_of(dana, attempts_since_live=1, promised_date="2026-11-06"),
            person_of(sue, last_live_at="2026-06-01T10:00:00-05:00", attempts_since_live=1,
                      next_step="Send the floor samples", next_step_date="2026-11-20"),
        ], task_ids=[302, 340], misses=2, last_live_at="2026-06-01T10:00:00-05:00"),
        row_of(ivy, "ten", [person_of(ivy, attempts_since_live=2)], misses=2),
        row_of(priya, "ten"),
    ]
    w["done_count"], w["total"], w["due_count"] = 1, 4, 1
    return out


def company_run(tmp_path, who=None, name="co", search="", week=None):
    require_node()
    users = {"status": 200, "body": {"ok": True, "total": 1, "items": [
        {"id": 1, "name": "Avery Quill", "role": "salesperson"}]}}
    sc = {"scripts": ["js/crm-core.js"] + page_scripts(), "token": "tok", "ready": True,
          "bdMe": who or me("Avery Quill", "salesperson"), "now": MORNING, "ids": IDS, "search": search,
          "responses": {"GET /api/bd/week": week or company_week(), "GET /api/bd/settings": settings(),
                        "GET /api/bd/users": users}}
    f = tmp_path / ("%s.json" % name)
    f.write_text(json.dumps(sc), encoding="utf-8")
    proc = run_node(HARNESS, FRONTEND, f)
    assert proc.returncode == 0, proc.stderr[-3000:]
    out = last_json_line(proc.stdout)
    assert out["threw"] is None, out["threw"]
    return out


def node_html(html, task_id):
    """The markup from the node that carries data-task="<task_id>" up to the next such node."""
    at = html.index('data-task="%d"' % task_id)
    nxt = re.search(r'data-task="\d+"', html[at + 10:])
    return html[at:at + 10 + nxt.start()] if nxt else html[at:]


def words(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace(" ,", ",").strip()


def test_a_company_is_one_row_and_the_10_counts_companies(tmp_path):
    out = company_run(tmp_path)
    html = out["els"]["lists"]["html"]
    assert re.findall(r'data-task="(\d+)"', html) == ["301", "302", "304", "303"], \
        "one node per company row (its first task), never one per task"
    summary = words(out["els"]["summary"]["html"])
    assert "1 of 4 done" in summary and "Due now: 1 maintenance account" in summary, summary
    # Every row of the 10 has a dot (#859): Maintenance, then New (done first), then Follow-ups.
    assert re.findall(r'data-dot-task="(\d+)"', out["els"]["summary"]["html"]) == ["301", "303", "304", "302"]
    assert "Maintenance: 0 of 1" in summary and "New: 1 of 2" in summary and "Follow-ups: 0 of 1" in summary, summary
    dots = re.search(r'<div class="dots wk-dots"[^>]*aria-label="([^"]*)"', out["els"]["summary"]["html"]).group(1)
    assert dots == "1 of 4 done: 0 of 1 maintenance, 1 of 2 new, 0 of 1 follow-ups", dots
    assert out["els"]["week-sub"]["text"] == "3 calls to go this week."
    # The maintenance row is Next up, and is not drawn again under "Rest of your 10".
    rest = html[html.index('id="wk-rest"'):]
    assert 'data-task="301"' not in rest and re.findall(r'data-task="(\d+)"', rest)[:2] == ["302", "304"]


def pace_card(tmp_path, pace, today="2026-12-15"):
    """The summary card's HTML for a WeekView whose pace is `pace`, read on `today`."""
    week = empty_week()
    week["body"]["week"]["pace"] = pace
    bd_me = me("Avery Quill", "salesperson")
    bd_me["body"]["today"] = today
    out = run(tmp_path, bd_me, responses={"GET /api/bd/week": week, "GET /api/bd/settings": settings()},
              name="%s-%s" % (today, re.sub(r"\W", "", str(pace.get("state")))))
    return out["els"]["summary"]["html"]


RJ_PACE = {"year": 2026, "as_of": "2026-12-15", "start": "2026-12-07", "annual_target": 520, "required_to_date": 12.8,
           "completed": 11, "target_total": 35, "pct": 31, "delta": -2, "state": "behind",
           "label": "2026 BD Pace: 31% — 2 companies behind pace"}


def test_the_pace_card_counts_companies_done_from_the_start_against_the_new_goal(tmp_path):
    """#1013: RJ on Dec 15, counted from Dec 7: "31% of the way to 35", "Today's pace: 12.8", and the caption
    "11 of 35 companies done since Dec 7 . 2 weeks left"."""
    html = pace_card(tmp_path, RJ_PACE)
    text = html_unescape(words(html))
    assert "31% of the way to 35" in text, text
    assert "Today's pace: 12.8" in text, text
    assert "Where you should be today: 12.8." in html, html
    assert "11 of 35 companies done since Dec 7 · 2 weeks left" in text, text
    assert "this year" not in text and "interaction" not in text and "extra call" not in text
    whole = dict(RJ_PACE, start="2026-01-01", target_total=520, required_to_date=438.8, completed=1, pct=0,
                 as_of="2026-11-04")
    text = html_unescape(words(pace_card(tmp_path, whole, today="2026-11-04")))
    assert "of the way to 520" in text and "1 of 520 companies done this year · 8 weeks left" in text, text


@pytest.mark.parametrize("done, state, word, pill", [
    (13, "ahead", "Ahead", "pill-ok"),
    (12, "close", "Close", "pill-warn"),
    (11, "behind", "Behind", "pill-danger"),
])
def test_the_bar_is_coloured_and_worded_by_its_state(tmp_path, done, state, word, pill):
    """P3: green and Ahead at or above Today's pace, amber and Close less than 10% under it, red and Behind
    further under. The word shows at every width (a pill), the bar carries the state's class, and its
    label says it too."""
    html = pace_card(tmp_path, dict(RJ_PACE, completed=done, state=state))
    bar = re.search(r'<div class="progress wk-bar ([^"]*)" role="img" aria-label="([^"]*)"', html)
    assert bar, html
    assert bar.group(1) == "is-" + state
    assert html_unescape(bar.group(2)).endswith(word + "."), bar.group(2)
    tag = re.search(r'<span class="pill ([^"]*)" id="pace-state">([^<]*)</span>', html)
    assert tag and tag.group(2) == word and pill in tag.group(1).split(), html
    assert 'class="wk-delta is-%s"' % state in html
    assert "show-phone" not in html[html.index('id="pace-state"') - 200:html.index('id="pace-state"')], \
        "the word is not a phone-only pill any more"
    for other in {"ahead", "close", "behind"} - {state}:
        assert "is-" + other not in html


def test_the_pace_words_go_in_as_text(tmp_path):
    html = pace_card(tmp_path, dict(RJ_PACE, state="<img src=x>", start="<b>"))
    assert "<img" not in html and "<b>" not in html


def test_two_maintenance_rows_of_the_10_are_drawn_once_each_under_due_now(tmp_path):
    """A second maintenance row in the 10 (Osage Plains, Wes 350) sits under "Due now", green, and
    never again under "Rest of your 10"; both have a dot and count in "N of 10"."""
    week = company_week()
    w = week["body"]["week"]
    wes = task(350, "maintenance", "open", 32, "Wes Calder", {"id": 18, "name": "Osage Plains Brewing"},
               "Plant Manager", "913-555-0112", reasons=["No follow-up logged yet"], category="maintenance")
    w["tasks"].insert(2, wes)
    w["rows"].insert(1, row_of(wes, "ten"))
    w["total"], w["due_count"] = 5, 2
    out = run(tmp_path, me("Avery Quill", "salesperson"),
              responses={"GET /api/bd/week": week, "GET /api/bd/settings": settings()}, name="two-maint")
    html = out["els"]["lists"]["html"]
    assert re.findall(r'data-task="(\d+)"', html) == ["301", "350", "302", "304", "303"]
    due = html[html.index('id="wk-due"'):html.index('id="wk-rest"')]
    assert re.findall(r'data-task="(\d+)"', due) == ["350"] and "wk-maint" in due
    summary = words(out["els"]["summary"]["html"])
    assert "1 of 5 done" in summary and "Maintenance: 0 of 2" in summary, summary
    assert re.findall(r'data-dot-task="(\d+)"', out["els"]["summary"]["html"])[:2] == ["301", "350"]


def test_no_row_says_possible_duplicate_or_needs_confirming(tmp_path):
    """Hanz, 2026-12-02: neither badge on This Week. Ivy (the first person on Juniper Hollow's row) is
    flagged a possible duplicate and needs confirming, and Sue (inside Prairie Ridge's row) needs
    confirming: Ivy's row has no warning pill, Sue has no flag, and Dana still wears Key account."""
    week = company_week()
    w = week["body"]["week"]
    ivy = [t for t in w["tasks"] if t["id"] == 304][0]
    ivy["contact"].update(duplicate_of={"contact_id": 21, "name": "Dana Whitlow", "reason": "Same email"},
                          confirmed=False)
    for r in w["rows"]:
        for p in r["people"]:
            if p["id"] in (36, 34):
                p["confirmed"] = False
    html = company_run(tmp_path, week=week)["els"]["lists"]["html"]
    assert "Possible duplicate" not in html and "Needs confirming" not in html
    assert "pill-warn" not in node_html(html, 304)
    assert "Key account" in node_html(html, 302)


def test_a_closed_row_shows_the_company_the_person_to_call_first_the_reason_and_the_misses(tmp_path):
    html = company_run(tmp_path)["els"]["lists"]["html"]
    row = node_html(html, 302)
    toggle = re.search(r'<button[^>]*data-act="toggle"[^>]*>', row).group(0)
    assert 'aria-expanded="false"' in toggle and 'aria-controls="wk-p-302"' in toggle
    head = words(row[:row.index('id="wk-p-302"')])
    for want in ("Prairie Ridge Builders LLC", "Dana Whitlow", "Quote out 3 weeks", "2 tries since the last live talk",
                 "Key account"):
        assert want in head, (want, head)
    assert "Sue Marlow" not in head, "only the person to call first shows on a closed row"
    assert re.search(r'<div[^>]*id="wk-p-302"[^>]*\shidden', row), "closed: the people are there, hidden"
    # Juniper Hollow: nobody there has had a live talk.
    assert "Never reached after 2 tries" in words(node_html(html, 304))


def test_the_company_line_has_custom_cadence_done_and_more_but_no_call(tmp_path):
    """Hanz, 2026-12-15: "remove the call icon on the company container. So the call icon would be for
    the contacts only", and quick buttons on the line. The line holds Custom cadence (#1107: it replaced
    Not this week, which is gone), Done and More, in that order, each named for the company; no Call and
    no phone link. Each person inside keeps a Call."""
    row = node_html(company_run(tmp_path)["els"]["lists"]["html"], 302)
    head, panel = row[:row.index('id="wk-p-302"')], row[row.index('id="wk-p-302"'):]
    assert 'data-act="call"' not in head and "tel:" not in head, "no Call on the company line"
    acts = re.findall(r'<button[^>]*data-act="(snooze|done|more)"[^>]*aria-label="([^"]*)"', head)
    assert acts == [("snooze", "Custom cadence for Prairie Ridge Builders LLC"),
                    ("done", "Done for Prairie Ridge Builders LLC"),
                    ("more", "More for Prairie Ridge Builders LLC")], acts
    assert "Key account Custom cadence Done" in words(head), "each button says what it does: " + words(head)
    assert "Not this week" not in row, "the old button is gone"
    assert re.findall(r'<a[^>]*href="(tel:[^"]+)"[^>]*data-act="call"', panel) == ["tel:+19135550101", "tel:+19135550107"]
    assert 'data-act="snooze"' not in panel and 'data-act="done"' not in panel, "the line holds them, once"


def test_next_up_has_custom_cadence_named_for_its_company_and_no_not_this_week(tmp_path):
    """#1107: Next up's own button is Custom cadence too, named for the company, and nothing on the page
    says Not this week while no row was taken off with it."""
    html = company_run(tmp_path)["els"]["lists"]["html"]
    nxt = node_html(html, 301)
    assert re.findall(r'<button[^>]*data-act="snooze"[^>]*aria-label="([^"]*)"', nxt) == \
        ["Custom cadence for Kaw Valley Cold Storage"]
    assert "Custom cadence" in words(nxt)
    assert "Not this week" not in html


def test_a_row_taken_off_with_custom_cadence_reads_back_the_week_of_and_an_old_one_not_this_week(tmp_path):
    """#1107: under "Taken off this week" a Custom cadence row reads "Back the week of <its return week>"
    (WeekRow taken_off "custom_cadence", return_week); a row an old Not this week took off still reads
    "Not this week" (taken_off null); an archived one "Archived". Worked by hand: Juniper Hollow back the
    week of Nov 16, Prairie Ridge the old way."""
    out = company_week()
    w = out["body"]["week"]
    for r in w["rows"]:
        if r["id"] == 304:
            r.update(status="snoozed", snoozed_until="2026-11-16", taken_off="custom_cadence", return_week="2026-11-16")
        if r["id"] == 302:
            r.update(status="snoozed", snoozed_until="2026-11-09", taken_off=None, return_week=None)
    for t in w["tasks"]:
        if t["id"] in (304, 302, 340):
            t["status"] = "snoozed"
    html = company_run(tmp_path, week=out)["els"]["lists"]["html"]
    juniper = words(node_html(html, 304))
    assert "Juniper Hollow" in juniper and "Back the week of Nov 16" in juniper and "Not this week" not in juniper, juniper
    assert "Not this week" in words(node_html(html, 302)) and "Back the week" not in words(node_html(html, 302))


def test_a_custom_cadence_row_whose_return_week_was_cleared_reads_taken_off_this_week(tmp_path):
    """#1108: Clear on the contact page or the Contacts list reopens nothing, and the row no longer names a
    week (return_week null): it reads "Taken off this week", never "Not this week"."""
    out = company_week()
    w = out["body"]["week"]
    for r in w["rows"]:
        if r["id"] == 304:
            r.update(status="snoozed", snoozed_until=None, taken_off="custom_cadence", return_week=None)
    for t in w["tasks"]:
        if t["id"] in (304, 340):
            t["status"] = "snoozed"
    juniper = words(node_html(company_run(tmp_path, week=out)["els"]["lists"]["html"], 304))
    assert "Taken off this week" in juniper and "Not this week" not in juniper and "Back the week" not in juniper, juniper


def test_opening_a_row_shows_each_person_with_how_to_reach_them_and_where_things_stand(tmp_path):
    row = node_html(company_run(tmp_path)["els"]["lists"]["html"], 302)
    panel = row[row.index('id="wk-p-302"'):]
    assert re.findall(r'data-person="(\d+)"', panel) == ["21", "34"], "the person to call first on top"
    dana = words(panel[panel.index('data-person="21"'):panel.index('data-person="34"')])
    sue = words(panel[panel.index('data-person="34"'):])
    assert "Project Manager" in dana and "913-555-0101" in dana, dana
    assert "No live talk yet" in dana and "1 try" in dana and "Promised a call by Fri, Nov 6" in dana, dana
    assert "Estimator" in sue and "913-555-0107" in sue, sue
    assert "Last live talk Mon, Jun 1" in sue and "1 try since" in sue, sue
    assert "Next step: Send the floor samples, Fri, Nov 20" in sue, sue
    calls = re.findall(r'<a[^>]*href="(tel:[^"]+)"[^>]*data-act="call"', panel)
    assert calls == ["tel:+19135550101", "tel:+19135550107"], calls
    assert "/bd/contact.html?id=34&amp;from=week" in panel, "each name opens the contact page"


def test_due_now_is_one_row_per_company_and_next_up_lists_the_others_there(tmp_path):
    html = company_run(tmp_path)["els"]["lists"]["html"]
    nxt = node_html(html, 301)
    assert "Hal Brecken" in words(nxt) and "Also at Kaw Valley Cold Storage" in words(nxt), words(nxt)
    assert 'data-person="31"' in nxt and "Nora Lindqvist" in words(nxt)
    assert 'data-task="331"' not in html


def test_the_manager_sees_the_company_score_and_nothing_to_press(tmp_path):
    out = company_run(tmp_path, me("Devon Hale", "manager", uid=4), name="mgr", search="?owner=1")
    html = out["els"]["lists"]["html"]
    assert "Priority 82" in words(node_html(html, 302))
    for act in ("call", "more", "snooze", "done", "reopen", "ten-more"):
        assert 'data-act="%s"' % act not in html, act
    assert 'data-act="toggle"' in html, "a manager can still open a row to read it"
    assert "913-555-0107" in words(node_html(html, 302)), "the phone number as text"


def test_a_long_company_name_goes_in_as_text(tmp_path):
    html = company_run(tmp_path)["els"]["lists"]["html"]
    assert "Juniper Hollow Dental &amp; Orthodontics" in html and "Dental & Orthodontics" not in html



# ── the maintenance banner at the top of This Week ────────────────────────────────────────────────
# Hanz asked for "a banner for maintenance accounts", at the top of This Week: when the list being
# looked at has open "Due now" rows (WeekView due_count, companies), a banner under the page header and
# above the progress card says how many and offers Show, which takes focus to the first due row.
BANNER = "wk-due-banner"
OSAGE = {"id": 18, "name": "Osage Plains Brewing"}
BLUESTEM = {"id": 22, "name": "Bluestem Logistics"}


def due_week(n_due, with_ten=True):
    """Avery's week with `n_due` maintenance companies due (Kaw Valley, Osage Plains, Bluestem: one row
    each, the server's order, due_count n_due) and, `with_ten`, Dana's open follow-up as the 10.
    Without the 10 it is a week with no Friday list: "No list yet", with only the pins on it."""
    out = empty_week()
    w = out["body"]["week"]
    pins = {"id": 210, "kind": "ten_more", "owner": {"id": 1, "name": "Avery Quill"}, "week_start": "2026-11-02",
            "generated_at": "2026-11-04T09:00:00-06:00"}
    friday = {"id": 201, "kind": "friday", "owner": {"id": 1, "name": "Avery Quill"}, "week_start": "2026-11-02",
              "generated_at": "2026-10-30T16:00:00-05:00"}
    w["batch"] = friday if with_ten else None
    w["batches"] = ([friday] if with_ten else []) + [pins]
    people = [(301, 30, "Hal Brecken", KAW, "785-555-0110"), (331, 31, "Nora Lindqvist", OSAGE, "785-555-0111"),
              (332, 33, "Odell Pruitt", BLUESTEM, "785-555-0113")][:n_due]
    tasks = []
    for tid, cid, name, co, phone in people:
        t = task(tid, "maintenance", "open", cid, name, co, "Plant Manager", phone,
                 reasons=["Follow-up was due Fri, Oct 30"], category="maintenance")
        t["batch_id"] = 210
        tasks.append(t)
    rows = [row_of(t, "due") for t in tasks]
    if with_ten:
        dana = task(302, "followup", "open", 21, "Dana Whitlow", PRAIRIE, "Project Manager", "913-555-0101", score=82,
                    reasons=["Key account"], importance=3)
        tasks.append(dana)
        rows.append(row_of(dana, "ten"))
    w["tasks"], w["rows"] = tasks, rows
    w["due_count"], w["total"] = n_due, 1 if with_ten else 0
    return out


def banner_run(tmp_path, week, who=None, name="banner", search=""):
    require_node()
    users = {"status": 200, "body": {"ok": True, "total": 1, "items": [
        {"id": 1, "name": "Avery Quill", "role": "salesperson"}]}}
    sc = {"scripts": ["js/crm-core.js"] + page_scripts(), "token": "tok", "ready": True,
          "bdMe": who or me("Avery Quill", "salesperson"), "now": MORNING, "ids": IDS, "search": search,
          "responses": {"GET /api/bd/week": week, "GET /api/bd/settings": settings(), "GET /api/bd/users": users}}
    f = tmp_path / ("%s.json" % name)
    f.write_text(json.dumps(sc), encoding="utf-8")
    proc = run_node(HARNESS, FRONTEND, f)
    assert proc.returncode == 0, proc.stderr[-3000:]
    out = last_json_line(proc.stdout)
    assert out["threw"] is None, out["threw"]
    return out


def banner_absent(out):
    b = out["els"][BANNER]
    return b["hidden"] is True and b["html"] == ""


def show_button(html):
    m = re.search(r'<button[^>]*data-act="show-due"[^>]*>(.*?)</button>', html)
    assert m, html
    return m.group(0), words(m.group(1))


def test_the_banner_is_in_the_page_between_the_header_and_the_progress_card_and_starts_hidden():
    """Hidden until a week with something due is drawn: never there while the page loads."""
    html = PAGE.read_text(encoding="utf-8")
    tag = re.search(r'<section[^>]*id="wk-due-banner"[^>]*>', html).group(0)
    assert re.search(r"\shidden[\s>]", tag), tag
    assert 'aria-labelledby="wk-due-banner-h"' in tag, tag
    at = html.index('id="wk-due-banner"')
    assert html.index("</header>") < at < html.index('id="summary"'), "under the page header, above the progress card"


def test_one_maintenance_account_due_shows_the_banner_and_show_goes_to_next_up(tmp_path):
    out = banner_run(tmp_path, due_week(1))
    b = out["els"][BANNER]
    assert b["hidden"] is False
    text = words(b["html"])
    assert "1 maintenance account due this week" in text and "accounts" not in text, text
    assert "stay on the list" not in text, text           # #1011: only Done closes a row
    assert re.search(r'<h2[^>]*id="wk-due-banner-h"[^>]*>1 maintenance account due this week</h2>', b["html"]), b["html"]
    tag, label = show_button(b["html"])
    assert label == "Show" and 'data-target="wk-next"' in tag and 'type="button"' in tag, tag
    # Next up is the due row, and it can take focus (Show moves focus there).
    nxt = re.search(r'<section[^>]*id="wk-next"[^>]*>', out["els"]["lists"]["html"]).group(0)
    assert 'tabindex="-1"' in nxt, nxt
    # The progress card's own line stays.
    assert "Due now: 1 maintenance account" in words(out["els"]["summary"]["html"])
    # The first paint announces nothing: only a change after it is said.
    assert "maintenance" not in out["els"]["live"]["text"], out["els"]["live"]["text"]


def test_several_due_says_accounts_and_the_due_now_heading_can_take_focus(tmp_path):
    out = banner_run(tmp_path, due_week(3), name="three")
    b = out["els"][BANNER]
    assert b["hidden"] is False
    assert re.search(r'id="wk-due-banner-h"[^>]*>3 maintenance accounts due this week</h2>', b["html"]), b["html"]
    tag, _ = show_button(b["html"])
    assert 'data-target="wk-next"' in tag, "Next up is the first due row"
    head = re.search(r'<h2[^>]*id="wk-due-h"[^>]*>', out["els"]["lists"]["html"]).group(0)
    assert 'tabindex="-1"' in head, head
    assert "Due now: 3 maintenance accounts" in words(out["els"]["summary"]["html"])


def test_a_week_with_no_list_yet_but_something_due_shows_the_banner(tmp_path):
    out = banner_run(tmp_path, due_week(2, with_ten=False), name="nolist")
    assert "No list yet" in words(out["els"]["summary"]["html"])
    b = out["els"][BANNER]
    assert b["hidden"] is False
    assert "2 maintenance accounts due this week" in words(b["html"]), words(b["html"])


@pytest.mark.parametrize("which", ["nothing-due", "no-list-yet"])
def test_no_banner_when_nothing_is_due(tmp_path, which):
    week = week_with_dana() if which == "nothing-due" else empty_week()
    out = banner_run(tmp_path, week, name=which)
    assert banner_absent(out), out["els"][BANNER]


def test_no_banner_when_the_week_does_not_load(tmp_path):
    down = {"status": 503, "body": {"ok": False, "error": "unavailable", "message": "The BD database is not answering."}}
    out = banner_run(tmp_path, down, name="down")
    assert "The BD database is not answering." in out["els"]["lists"]["text"]
    assert banner_absent(out), out["els"][BANNER]


def test_no_banner_without_bd_access_or_before_a_manager_picks_a_list(tmp_path):
    refused = run(tmp_path, {"status": 403, "body": {"ok": False, "error": "forbidden", "message": "No BD role."}},
                  name="refused")
    assert banner_absent(refused), refused["els"][BANNER]
    chooser = banner_run(tmp_path, due_week(1), who=me("Devon Hale", "manager", uid=4), name="chooser")
    assert "Whose week?" in chooser["els"]["lists"]["text"]
    assert banner_absent(chooser), chooser["els"][BANNER]


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_a_manager_or_admin_looking_at_a_list_sees_its_banner(tmp_path, role):
    out = banner_run(tmp_path, due_week(1), who=me("Devon Hale", role, uid=4), name=role, search="?owner=1")
    b = out["els"][BANNER]
    assert b["hidden"] is False and "1 maintenance account due this week" in words(b["html"])
    tag, label = show_button(b["html"])
    assert label == "Show", "Show only moves focus, so a read-only viewer has it too"


def test_next_up_reads_the_persons_own_history_not_a_colleagues(tmp_path):
    """The History route answers for the whole account (#1176, Company history). This Week stays per
    person: Nora's live talk, on Hal's history, is not Hal's last talk."""
    require_node()
    nora_talk = {"type": "interaction", "at": "2026-11-03T09:00:00-06:00", "interaction": {
        "id": 900, "contact_id": 31, "kind": "call", "counts_as_touch": True,
        "occurred_at": "2026-11-03T09:00:00-06:00", "duration_s": 300, "summary": "Made-up talk with Nora.",
        "contact": {"id": 31, "name": "Nora Lindqvist"}}}
    responses = {"GET /api/bd/week": company_week(), "GET /api/bd/settings": settings(),
                 "GET /api/bd/contacts/30": {"status": 200, "body": {"ok": True, "contact": {
                     "id": 30, "name": "Hal Brecken"}}},
                 "GET /api/bd/contacts/30/interactions": {"status": 200, "body": {"ok": True,
                                                                                  "items": [nora_talk]}}}
    html = run(tmp_path, me("Avery Quill", "salesperson"), responses=responses, name="own")["els"]["lists"]["html"]
    nxt = words(html[html.index('id="wk-next"'):])
    assert "Hal Brecken" in nxt and "No live talk yet." in nxt, nxt[:600]
    assert "Made-up talk with Nora." not in html
