"""Admin (/bd/admin.html), Potential BD Contacts (/bd/review.html) and Analytics (/bd/analytics.html)
(#809): how each page starts and what it asks the server for, role by role, in node with the tool's
shell stood in for.

Each page reads who this is from the one /api/bd/me answer the sidebar's BD group reads (TWAuth.bdMe),
and what the person may do from its `can`, never from a role name. The `can` maps here are the real
bd/auth.py can(), so the page and the server's map are tested together; what each role should get is
written out by hand from BD's role checks:

  Admin       admin, super admin  People, settings, the phone status, unmatched calls, imports, and the
                                  likely duplicate accounts ("Same account?", can.merge_companies)
              assistant           unmatched calls, imports and the likely duplicate accounts only
                                  (nothing admin-only is asked for)
              salesperson,        "Admin isn't part of your BD role." and no request: BD's page gate is
              manager             admin_area (#810: the salesperson's import is back on Contacts)
  Review      every BD role       GET /api/bd/review/candidates, no query string (#1024): one card a person
  Analytics   manager, admins     GET /api/bd/contacts (the owners) and GET /api/bd/analytics
              anyone else         "Analytics isn't part of your BD role." and no request
  a refused /api/bd/me: the server's own sentence, and no request, on all three.

Executed by tests/js/bd/bd-page-harness.js. The pages used for real, in Chromium against the live app,
are tests/test_bd_e2e_mgmt.py.
"""
from __future__ import annotations

import html as htmlmod
import json
import pathlib
import re

import pytest

from _node import last_json_line, require_node, run_node
from bd import auth as bd_auth

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "bd" / "bd-page-harness.js"
MORNING = "2026-11-04T09:30:00-06:00"

PEOPLE = {"salesperson": (1, "Avery Quill"), "assistant": (3, "Casey Moret"), "manager": (4, "Devon Hale"),
          "admin": (5, "Emery Stoll"), "super_admin": (6, "Frankie Oduya")}

ADMIN_IDS = ["ad-note", "ad-navbar", "ad-nav", "ad-s-users", "ad-s-friday", "ad-s-rules", "ad-s-lists", "ad-s-phone",
             "ad-s-imports", "ad-users", "ad-friday", "ad-rules", "ad-lists", "ad-phone", "ad-imports", "ad-h-phone",
             "ad-phone-status", "ad-add-jump", "ad-import", "ad-import-file", "ad-attach", "ad-attach-q",
             "ad-attach-results", "ad-attach-status", "ad-attach-outcome", "ad-attach-save", "ad-attach-save-label",
             "ad-attach-save-hint", "ad-attach-yes", "ad-s-recorders", "ad-recorders", "ad-h-recorders",
             "ad-s-dupes", "ad-dupes", "ad-h-dupes", "ad-dupes-count"]
REVIEW_IDS = ["rv-body", "rv-views", "rv-note", "rv-tools", "rv-q", "rv-q-ico", "rv-pipes"]
ANALYTICS_IDS = ["an-body", "an-tools", "an-sub", "an-export", "an-period", "an-custom", "an-from", "an-to",
                 "an-range-error", "an-owner"]

NOT_BUILT_7 = {"status": 503, "body": {"ok": False, "error": "unavailable", "message": "This part is not built yet (Phase 7)."}}
NO_BD_ROLE = {"status": 403, "body": {"ok": False, "error": "forbidden",
                                      "message": "You don't have a BD role. Ask a BD admin to add you."}}


def ok(body):
    return {"status": 200, "body": dict({"ok": True}, **body)}


def page_scripts(page):
    srcs = re.findall(r'<script src="(/[^"]+)"', (FRONTEND / "bd" / page).read_text(encoding="utf-8"))
    return [s.lstrip("/") for s in srcs if s.startswith("/bd/")]


def me(role):
    uid, name = PEOPLE[role]
    return {"status": 200, "body": {"ok": True, "user": {"id": uid, "name": name, "role": role, "active": True,
                                                         "email": "%s@example.com" % name.lower().replace(" ", ".")},
                                    "can": bd_auth.can({"role": role}), "today": "2026-11-04",
                                    "timezone": "America/Chicago"}}


RESPONSES = {
    "GET /api/bd/admin/users": ok({"items": [{"id": 1, "name": "Avery Quill", "email": "avery.quill@example.com",
                                               "role": "salesperson", "active": True, "last_seen_at": None}],
                                    "total": 1}),
    "GET /api/bd/settings": ok({"settings": {"bd_cadence": "quarterly", "default_frequency": {"maintenance": 3},
                                             "maintenance_touch_days": 120, "weekly_meeting_goal": 5,
                                             "weekly": {"new_count": 5, "followup_count": 5, "run_day": "friday",
                                                        "run_hour": 16, "enabled": False},
                                             "lead_sources": ["Other/Misc"],
                                             "industries": ["Other"], "touch_kinds": ["meeting"]}}),
    "GET /api/bd/admin/telephony": ok({"telephony": {"provider": "null", "connected": False, "last_event_at": None,
                                                     "unmatched_open": 0, "message": "No phone system connected yet."}}),
    "GET /api/bd/admin/unmatched-calls": ok({"items": [], "total": 0}),
    "GET /api/bd/admin/imports": ok({"items": [], "total": 0}),
    "GET /api/bd/contacts/accounts/duplicates": ok({"items": [
        {"a": {"id": 10, "name": "Prairie Ridge Builders LLC", "people_count": 1, "city": "Lenexa"},
         "b": {"id": 11, "name": "Prairie Ridge Builders, Inc.", "people_count": 2, "city": "Lenexa"},
         "hints": {"phones": [], "email_domains": ["prairieridge.example.com"]}}], "total": 1, "merges": []}),
    "GET /api/bd/review/candidates": ok({"items": [
        {"email": "mia.thornton@switchgrass.example.com", "name": "Mia <b>Thornton</b>", "company": None,
         "company_source": "none", "company_note": None, "phone": "816-555-0182", "state": "to_review",
         "added_by": None, "decided_at": None, "contact": None,
         "proposals": [{"project_id": "p-1", "project_name": "Warehouse <i>2</i>", "scope_name": None,
                        "pipeline": "gc", "bid": 42800.0, "sent_at": "2026-10-16T09:30:00-05:00", "outcome": "Won"}]}],
        "total": 1, "freshness": "live", "since": "2026-08-06"}),
    # Potential BD Contacts' owner picker (#1027: an admin's and an assistant's page)
    "GET /api/bd/users": ok({"items": [{"id": 1, "name": "Avery Quill", "role": "salesperson"},
                                       {"id": 2, "name": "Blair <b>Fenn</b>", "role": "salesperson"},
                                       {"id": 4, "name": "Devon Hale", "role": "manager"}], "total": 3}),
    "GET /api/bd/analytics": NOT_BUILT_7,
    "GET /api/bd/contacts": ok({"items": [{"id": 21, "name": "Dana Whitlow", "owner": {"id": 1, "name": "Avery <b>Quill</b>"}}],
                                "total": 1}),
}


def run(tmp_path, page, ids, bd_me, name="s", responses=None):
    """`responses` replaces the answers of the routes it names; the rest are RESPONSES'."""
    require_node()
    sc = {"scripts": ["js/crm-core.js"] + page_scripts(page), "token": "tok", "ready": True, "bdMe": bd_me,
          "now": MORNING, "ids": ids, "responses": dict(RESPONSES, **(responses or {})), "search": "",
          "pathname": "/bd/" + page}
    f = tmp_path / ("%s.json" % name)
    f.write_text(json.dumps(sc), encoding="utf-8")
    proc = run_node(HARNESS, FRONTEND, f)
    assert proc.returncode == 0, proc.stderr[-3000:]
    out = last_json_line(proc.stdout)
    assert out["threw"] is None, out["threw"]
    return out


def asked(out):
    return sorted({"%s %s" % (f["method"], f["url"].split("?")[0]) for f in out["fetches"]})


def text(out, el):
    return htmlmod.unescape(out["els"][el]["text"])


def shown(out):
    """The Admin sections left showing. Every section starts hidden in the markup; the harness's
    stand-in elements start shown, so the page must set each one."""
    return sorted(i for i in ("ad-s-users", "ad-s-friday", "ad-s-rules", "ad-s-lists", "ad-s-phone", "ad-s-imports",
                              "ad-s-recorders", "ad-s-dupes") if not out["els"][i]["hidden"])


# ── Admin ───────────────────────────────────────────────────────────────────────────────────────
ADMIN_SHOWN = {
    "admin": ["ad-s-dupes", "ad-s-friday", "ad-s-imports", "ad-s-lists", "ad-s-phone", "ad-s-recorders", "ad-s-rules",
              "ad-s-users"],
    "super_admin": ["ad-s-dupes", "ad-s-friday", "ad-s-imports", "ad-s-lists", "ad-s-phone", "ad-s-recorders",
                    "ad-s-rules", "ad-s-users"],
    "assistant": ["ad-s-dupes", "ad-s-imports", "ad-s-phone"],
    "salesperson": [],
    "manager": [],
}
ADMIN_ASKED = {
    "admin": ["GET /api/bd/admin/imports", "GET /api/bd/admin/recorder-keys", "GET /api/bd/admin/telephony",
              "GET /api/bd/admin/unmatched-calls", "GET /api/bd/admin/users", "GET /api/bd/contacts/accounts/duplicates",
              "GET /api/bd/settings"],
    "assistant": ["GET /api/bd/admin/imports", "GET /api/bd/admin/unmatched-calls",
                  "GET /api/bd/contacts/accounts/duplicates"],
    "salesperson": [],
    "manager": [],
}
ADMIN_ASKED["super_admin"] = ADMIN_ASKED["admin"]


@pytest.mark.parametrize("role", list(ADMIN_SHOWN))
def test_admin_shows_and_asks_for_exactly_what_the_role_may_use(tmp_path, role):
    out = run(tmp_path, "admin.html", ADMIN_IDS, me(role), name=role)
    assert asked(out) == ADMIN_ASKED[role]
    if role in ("manager", "salesperson"):
        assert text(out, "ad-note") == "Admin isn't part of your BD role."
        assert out["els"]["ad-note"]["hidden"] is False
        return
    assert shown(out) == ADMIN_SHOWN[role]
    assert out["els"]["ad-note"]["hidden"] is True or text(out, "ad-note") == ""


def test_the_page_calls_unmatched_calls_calls_from_unknown_numbers(tmp_path):
    """The API's unmatched calls are "Calls from unknown numbers" on the page (GLOSSARY.md "Unmatched
    call"; Hanz, 2026-12-08), a heading that says what it is on hover, focus or a tap."""
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("assistant"))
    assert text(out, "ad-h-phone") == "Calls from unknown numbers"
    assert 'data-help="unknown"' in out["els"]["ad-h-phone"]["html"]
    assert "No unknown calls." in text(out, "ad-phone")
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("admin"), name="admin")
    assert text(out, "ad-h-phone") == "", "an admin's keeps the page's own heading"
    assert "Not connected" in text(out, "ad-phone-status")
    assert "Calls from unknown numbers</button></h3>" in out["els"]["ad-phone"]["html"]
    assert "No unknown calls." in text(out, "ad-phone")


@pytest.mark.parametrize("role", ["assistant", "admin"])
def test_duplicate_companies_shows_the_pairs_with_a_count(tmp_path, role):
    """The likely duplicate accounts (#811) moved here from Contacts (Hanz, 2026-12-02): the section
    titled "Duplicate companies", its count, each pair's note with Merge and Not the same."""
    out = run(tmp_path, "admin.html", ADMIN_IDS, me(role), name=role)
    assert text(out, "ad-h-dupes") == "", "the heading is the page's own (admin.html)"
    assert 'aria-label="1 pair"' in out["els"]["ad-dupes-count"]["html"]
    body = out["els"]["ad-dupes"]["html"]
    assert "Same company?" in body and 'id="ad-merge-10-11"' in body and 'id="ad-keep-10-11"' in body
    assert "Merge into Prairie Ridge Builders, Inc." in htmlmod.unescape(body)
    # The hint names the shared email domain, as a sentence (a regex, not a bare host substring:
    # CodeQL reads "host in text" as URL checking).
    assert re.search(r"use the email domain prairieridge\.example\.com\b", htmlmod.unescape(body))


# The notes, Merge and Recently merged, word for word: Contacts' #811 checks, ported with the view.
# Company names come from the server and may hold markup, so each one must go in as text.
PAIR_COTTON = {"a": {"id": 12, "name": "Cottonwood & Sons Paving", "city": "Olathe", "people_count": 1},
               "b": {"id": 13, "name": "Cottonwood Sons Paving Co.", "city": "Olathe", "people_count": 1},
               "hints": {"phones": [], "email_domains": ["cottonwoodpaving.example.com"]}}
PAIR_PRAIRIE = {"a": {"id": 10, "name": "Prairie Ridge <b>Builders</b> LLC", "city": "Overland Park", "people_count": 1},
                "b": {"id": 11, "name": "Prairie Ridge Builders, <i>Inc.</i>", "city": "Overland Park",
                      "people_count": 2},
                "hints": {"phones": ["+19135550101"], "email_domains": ["prairieridge.example.com"]}}
MERGE_41 = {"id": 41, "account": {"id": 13, "name": "Cottonwood Sons <b>Paving</b> Co."},
            "into": {"id": 12, "name": "Cottonwood & Sons Paving"}, "name_before": "Cottonwood & Sons Paving",
            "people": 1, "at": "2026-11-04T10:30:00-06:00", "by": {"id": 3, "name": "Casey Moret"}}
# A merge that kept the merged-away account's name, so the survivor was renamed.
MERGE_40 = {"id": 40, "account": {"id": 19, "name": "Kaw-Point Electric LLC"},
            "into": {"id": 20, "name": "Kaw-Point Electric LLC"}, "name_before": "Kaw Point Electric",
            "people": 2, "at": "2026-11-03T15:00:00-06:00", "by": {"id": 5, "name": "Emery Stoll"}}


def dupes(items, merges=()):
    return {"GET /api/bd/contacts/accounts/duplicates": ok({"total": len(items), "items": list(items),
                                                           "merges": list(merges)})}


def words_of(fragment):
    return " ".join(htmlmod.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def notes(out):
    """The words of each "Same company?" note, in order."""
    return [words_of(m) for m in re.findall(r'<p class="ad-pair-text">(.*?)</p>', out["els"]["ad-dupes"]["html"], re.S)]


def buttons(out, act):
    """The visible words of each data-act=`act` button (screen-reader-only words cut)."""
    html = re.sub(r'<span class="sr-only">.*?</span>', "", out["els"]["ad-dupes"]["html"])
    return [words_of(m) for m in re.findall(r'<button[^>]*data-act="%s"[^>]*>(.*?)</button>' % act, html, re.S)]


def test_each_pair_is_a_same_company_note_with_the_names_as_text(tmp_path):
    """Both names, each one's people and the hint, worked by hand; the phone is written as a person
    reads it. Merge offers the account with more people (Prairie Ridge Builders, <i>Inc.</i>, 2 people),
    the first on a tie (Cottonwood). The markup in a name is shown, never made: no <b> or <i> element,
    in the note, on Merge, or in Keep separate's screen-reader words."""
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("assistant"), responses=dupes([PAIR_COTTON, PAIR_PRAIRIE]))
    assert notes(out) == [
        "Same company? \u201cCottonwood & Sons Paving\u201d (1 person) and \u201cCottonwood Sons Paving Co.\u201d "
        "(1 person). Both use the email domain cottonwoodpaving.example.com.",
        "Same company? \u201cPrairie Ridge <b>Builders</b> LLC\u201d (1 person) and "
        "\u201cPrairie Ridge Builders, <i>Inc.</i>\u201d (2 people). "
        "Both have the phone 913-555-0101 and use the email domain prairieridge.example.com.",
    ]
    assert buttons(out, "merge") == ["Merge into Cottonwood & Sons Paving", "Merge into Prairie Ridge Builders, <i>Inc.</i>"]
    assert buttons(out, "keep") == ["Not the same", "Not the same"]
    html = out["els"]["ad-dupes"]["html"]
    assert [htmlmod.unescape(m) for m in re.findall(r'data-act="keep"[^>]*>Not the same<span class="sr-only">(.*?)</span>', html)] == [
        ": Cottonwood & Sons Paving and Cottonwood Sons Paving Co.",
        ": Prairie Ridge <b>Builders</b> LLC and Prairie Ridge Builders, <i>Inc.</i>"]
    assert "<b>" not in html and "<i>" not in html, "a company name goes in as text"
    assert "Cottonwood &amp; Sons Paving" in html
    assert 'aria-label="2 pairs"' in out["els"]["ad-dupes-count"]["html"]


def test_a_pair_with_no_hint_says_so(tmp_path):
    bare = dict(PAIR_COTTON, hints={"phones": [], "email_domains": []})
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("admin"), responses=dupes([bare]))
    assert notes(out) == ["Same company? \u201cCottonwood & Sons Paving\u201d (1 person) and "
                          "\u201cCottonwood Sons Paving Co.\u201d (1 person). No shared phone or email domain."]


def test_recently_merged_lists_each_merge_with_its_undo(tmp_path):
    """The merges the route lists, newest first, each with an Undo naming it. Kaw-Point's merge kept
    the merged-away account's name, so its survivor is "now named" that. Names go in as text."""
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("super_admin"), responses=dupes([PAIR_PRAIRIE], [MERGE_41, MERGE_40]))
    html = out["els"]["ad-dupes"]["html"]
    assert ">Recently merged</button></h3>" in html
    merged = [words_of(m) for m in re.findall(r'<li class="ad-merged-row">(.*?)</li>', html, re.S)]
    assert merged == [
        "Cottonwood Sons <b>Paving</b> Co. into Cottonwood & Sons Paving 1 person moved \u00b7 Wed, Nov 4 by Casey Moret "
        "Undo merge : Cottonwood Sons <b>Paving</b> Co. into Cottonwood & Sons Paving",
        "Kaw-Point Electric LLC into Kaw Point Electric, now named Kaw-Point Electric LLC 2 people moved \u00b7 Tue, Nov 3 "
        "by Emery Stoll Undo merge : Kaw-Point Electric LLC into Kaw Point Electric",
    ]
    assert re.findall(r'data-act="unmerge" data-id="(\d+)"', html) == ["41", "40"]
    assert "<b>" not in html and "<i>" not in html, "a company name goes in as text"


def test_the_goals_have_no_dsbc_box_and_every_lead_source_can_be_removed(tmp_path):
    """Hanz, 2026-12-08: the "Of those, not from DSBC or website" goal is gone, so Goals has two
    numbers and no DSBC box, and DSBC Sales and Website Lead are ordinary lead sources, each with
    its x, even when an older server still sends system_lead_sources."""
    settings = RESPONSES["GET /api/bd/settings"]["body"]["settings"]
    old = dict(settings, lead_sources=["Current Account", "DSBC Sales", "Website Lead", "Other/Misc"],
               system_lead_sources=["DSBC Sales", "Website Lead"], non_dsbc_website_min=1)
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("admin"), name="admin",
              responses={"GET /api/bd/settings": ok({"settings": old})})
    rules = out["els"]["ad-rules"]["html"]
    assert 'id="ad-meet-goal"' in rules and 'id="ad-freq-mt"' in rules
    assert "ad-meet-min" not in rules and "non_dsbc" not in rules and "DSBC" not in text(out, "ad-rules")
    assert "Meetings goal each week" in text(out, "ad-rules")
    assert "Maintenance follow-up cadence" in text(out, "ad-rules")
    lists = out["els"]["ad-lists"]["html"]
    assert re.findall(r'aria-label="Remove ([^"]+)"', lists)[:4] == ["Current Account", "DSBC Sales", "Website Lead",
                                                                    "Other/Misc"]
    assert "is-locked" not in lists and "always kept" not in lists


def test_a_plain_admin_is_offered_no_admin_role_and_the_super_admin_is(tmp_path):
    plain = run(tmp_path, "admin.html", ADMIN_IDS, me("admin"), name="admin")["els"]["ad-users"]["html"]
    assert 'value="admin"' not in plain and 'value="super_admin"' not in plain
    assert "Only a super admin can add an admin." in plain
    sup = run(tmp_path, "admin.html", ADMIN_IDS, me("super_admin"), name="super")["els"]["ad-users"]["html"]
    assert 'value="admin"' in sup and 'value="super_admin"' in sup
    assert "Only a super admin can add an admin." not in sup


def test_people_shows_whose_gmail_is_connected_read_only(tmp_path):
    """Gmail follow-up drafts: the People table's Gmail column, from the list's items[].gmail. A connected
    person shows the address and since when; anyone else "Not connected". Nothing to press."""
    users = [{"id": 1, "name": "Avery Quill", "email": "avery.quill@example.com", "role": "salesperson", "active": True,
              "last_seen_at": None, "gmail": {"email": "avery.<b>quill</b>@example.com",
                                              "connected_at": "2026-11-03T09:30:00-06:00"}},
             {"id": 2, "name": "Blair Fenn", "email": "blair.fenn@example.com", "role": "salesperson", "active": True,
              "last_seen_at": None, "gmail": None}]
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("admin"), name="gmail",
              responses={"GET /api/bd/admin/users": ok({"items": users, "total": 2})})
    html = out["els"]["ad-users"]["html"]
    # The header carries its hover words like every other column (BD.tips, "col-gmail").
    assert re.search(r'<th scope="col"><[^>]*data-help="col-gmail"[^>]*>Gmail<', html), html[:600]
    cells = re.findall(r'<td class="ad-c-gmail">(.*?)</td>', html)
    assert len(cells) == 2, cells
    avery = htmlmod.unescape(re.sub(r"<[^>]+>", "", cells[0]))
    assert avery == "Gmail: avery.<b>quill</b>@example.comSince Tue, Nov 3", avery
    assert "<b>" not in html, "the address goes in as text"
    assert htmlmod.unescape(re.sub(r"<[^>]+>", "", cells[1])) == "Gmail: Not connected"
    assert "gmail" not in " ".join(re.findall(r'data-act="([^"]+)"', cells[0] + cells[1])), "read only"


def test_people_has_a_pace_counts_from_date_for_each_salesperson_only(tmp_path):
    """#941: the People table's "Pace counts from" column: a date control with the person's date (empty
    when they have none) for a salesperson, "Not used" for anyone else, hover words on the header, and
    values going in as text."""
    users = [{"id": 1, "name": "Avery Quill", "email": "avery.quill@example.com", "role": "salesperson", "active": True,
              "last_seen_at": None, "pace_start": "2026-12-07", "gmail": None},
             {"id": 2, "name": "Blair Fenn", "email": "blair.fenn@example.com", "role": "salesperson", "active": True,
              "last_seen_at": None, "pace_start": None, "gmail": None},
             {"id": 3, "name": "Casey Moret", "email": "casey.moret@example.com", "role": "assistant", "active": True,
              "last_seen_at": None, "pace_start": None, "gmail": None},
             {"id": 5, "name": "Emery Stoll", "email": "emery.stoll@example.com", "role": "admin", "active": True,
              "last_seen_at": None, "pace_start": None, "gmail": None}]
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("admin"), name="pace",
              responses={"GET /api/bd/admin/users": ok({"items": users, "total": 4})})
    html = out["els"]["ad-users"]["html"]
    assert re.search(r'<th scope="col"><[^>]*data-help="col-pace"[^>]*>Pace counts from<', html), html[:900]
    cells = re.findall(r'<td class="ad-c-pace">(.*?)</td>', html)
    assert len(cells) == 4, cells
    assert 'type="date"' in cells[0] and 'id="ad-pace-1"' in cells[0] and 'value="2026-12-07"' in cells[0]
    assert 'type="date"' in cells[1] and 'id="ad-pace-2"' in cells[1] and 'value=""' in cells[1]
    assert "Pace counts from, for Avery Quill" in cells[0]
    for plain in cells[2:]:
        assert "<input" not in plain and "Not used" in plain
    assert " disabled" not in cells[0] and " disabled" not in cells[1], "a salesperson is never an admin's login"


def test_people_has_a_done_before_the_crm_number_for_each_salesperson_only(tmp_path):
    """#1014 (spec #1009 P7): beside Pace counts from, a "Done before the CRM" column: a whole-number box with
    the person's number (0 when they have none) for a salesperson, "Not used" for anyone else, hover words
    on the header, values going in as text."""
    users = [{"id": 1, "name": "Avery Quill", "email": "avery.quill@example.com", "role": "salesperson", "active": True,
              "last_seen_at": None, "pace_start": "2026-11-23", "done_before_crm": 20, "gmail": None},
             {"id": 2, "name": "Blair <b>Fenn</b>", "email": "blair.fenn@example.com", "role": "salesperson",
              "active": True, "last_seen_at": None, "pace_start": None, "done_before_crm": 0, "gmail": None},
             {"id": 3, "name": "Casey Moret", "email": "casey.moret@example.com", "role": "assistant", "active": True,
              "last_seen_at": None, "pace_start": None, "done_before_crm": 0, "gmail": None}]
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("admin"), name="before",
              responses={"GET /api/bd/admin/users": ok({"items": users, "total": 3})})
    html = out["els"]["ad-users"]["html"]
    heads = re.findall(r'<th scope="col"[^>]*><[^>]*data-help="([^"]+)"', html)
    assert heads.index("col-before") == heads.index("col-pace") + 1, heads            # beside Pace counts from
    assert re.search(r'<th scope="col" class="ad-th-before"><[^>]*data-help="col-before"[^>]*>Done before the CRM<', html), html[:900]
    cells = re.findall(r'<td class="ad-c-before">(.*?)</td>', html)
    assert len(cells) == 3, cells
    assert 'type="number"' in cells[0] and 'id="ad-before-1"' in cells[0] and 'value="20"' in cells[0]
    assert 'min="0"' in cells[0] and 'step="1"' in cells[0] and "data-before-crm" in cells[0]
    assert 'id="ad-before-2"' in cells[1] and 'value="0"' in cells[1]
    assert "Done before the CRM, for Avery Quill" in cells[0]
    assert "Blair &lt;b&gt;Fenn&lt;/b&gt;" in cells[1] and "<b>" not in html, "names go in as text"
    assert "<input" not in cells[2] and "Not used" in cells[2]


def test_an_assistant_never_sees_done_before_the_crm(tmp_path):
    """Only a BD admin sees the People table, so an assistant on BD Admin has no box to change it and the
    page never asks for the people list."""
    out = run(tmp_path, "admin.html", ADMIN_IDS, me("assistant"), name="assistant-before")
    assert "/api/bd/admin/users" not in [f["url"] for f in out["fetches"]]
    every = " ".join(e.get("html") or "" for e in out["els"].values())
    assert "data-before-crm" not in every and "ad-before-" not in every


# ── Potential BD Contacts ───────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("role", list(PEOPLE))
def test_review_asks_every_role_once_with_no_query_string_and_shows_the_cards(tmp_path, role):
    out = run(tmp_path, "review.html", REVIEW_IDS, me(role), name=role)
    picks_owner = role in ("assistant", "admin", "super_admin")      # Add to BD's owner picker (#1027)
    assert [f["url"] for f in out["fetches"]] == (["/api/bd/users"] if picks_owner else []) + [
        "/api/bd/review/candidates"]
    body = out["els"]["rv-body"]["html"]
    if picks_owner:
        assert "Blair &lt;b&gt;Fenn&lt;/b&gt;" in body and "Devon Hale" not in body, "salespeople only, as text"
    else:
        assert "<select" not in body
    assert ('data-act="add"' in body) is (role != "manager")
    assert ('data-act="set-aside"' in body) is (role != "manager"), "Not a BD contact (#1028)"
    assert "Mia &lt;b&gt;Thornton&lt;/b&gt;" in body and "Warehouse &lt;i&gt;2&lt;/i&gt;" in body, "names go in as text"
    assert "mia.thornton@switchgrass.example.com" in body and "816-555-0182" in body
    assert "$42,800" in body and "Won" in body and ">GC<" in body
    assert 'class="card rv-proj"' in body, "a box per proposal, the cards under it (#1092)"
    assert out["els"]["rv-tools"]["hidden"] is False
    assert text(out, "rv-note") == "", "a live list has no note"


@pytest.mark.parametrize("freshness, words", [
    ("stale", "The proposal list can't be reached right now, so this list may be out of date."),
    ("offline", "The proposal list can't be reached right now."),
])
def test_review_says_when_the_proposal_list_is_stale_or_offline(tmp_path, freshness, words):
    answer = ok({"items": [], "total": 0, "freshness": freshness, "since": "2026-08-06"})
    out = run(tmp_path, "review.html", REVIEW_IDS, me("salesperson"), name=freshness,
              responses={"GET /api/bd/review/candidates": answer})
    assert out["els"]["rv-note"]["hidden"] is False
    assert text(out, "rv-note") == words
    assert "role=" not in out["els"]["rv-note"]["html"], "the box itself is the live region, not the note"


def test_reviews_note_box_is_a_live_region_from_the_first_paint():
    """A live region inserted already holding its words is often not read out: #rv-note is in the page,
    role="status" and never hidden, and only its contents change."""
    page = (FRONTEND / "bd" / "review.html").read_text(encoding="utf-8")
    assert re.search(r'<div id="rv-note" role="status"></div>', page), "role=status, not hidden"


def test_review_shows_the_servers_sentence_when_the_list_fails(tmp_path):
    down = {"status": 503, "body": {"ok": False, "error": "unavailable", "message": "The BD CRM is not turned on."}}
    out = run(tmp_path, "review.html", REVIEW_IDS, me("manager"), name="down",
              responses={"GET /api/bd/review/candidates": down})
    assert "The BD CRM is not turned on." in text(out, "rv-body") and "Try again" in text(out, "rv-body")


# ── Analytics ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("role", ["manager", "admin", "super_admin"])
def test_analytics_asks_for_the_owners_and_the_year_for_the_roles_allowed(tmp_path, role):
    out = run(tmp_path, "analytics.html", ANALYTICS_IDS, me(role), name=role)
    assert [f["url"] for f in out["fetches"]] == ["/api/bd/contacts?limit=500",
                                                  "/api/bd/analytics?from=2026-01-01&to=2026-11-04"]
    assert "This part is not built yet (Phase 7)." in text(out, "an-body")
    assert text(out, "an-sub") == "Jan 1 - Wed, Nov 4, 2026"
    assert out["els"]["an-tools"]["hidden"] is False
    owners = out["els"]["an-owner"]["html"]
    assert '<option value="1">Avery &lt;b&gt;Quill&lt;/b&gt;</option>' in owners, "an owner's name goes in as text"


@pytest.mark.parametrize("role", ["salesperson", "assistant"])
def test_analytics_is_not_part_of_the_other_roles(tmp_path, role):
    out = run(tmp_path, "analytics.html", ANALYTICS_IDS, me(role), name=role)
    assert out["fetches"] == []
    assert text(out, "an-body") == "Analytics isn't part of your BD role."


# ── a refused /api/bd/me ────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("page, ids, box", [("admin.html", ADMIN_IDS, "ad-note"), ("review.html", REVIEW_IDS, "rv-body"),
                                            ("analytics.html", ANALYTICS_IDS, "an-body")])
def test_a_person_with_no_bd_role_gets_the_servers_sentence_and_no_request(tmp_path, page, ids, box):
    out = run(tmp_path, page, ids, NO_BD_ROLE)
    assert out["fetches"] == []
    assert text(out, box) == "You don't have a BD role. Ask a BD admin to add you."


@pytest.mark.parametrize("page, ids, box", [("admin.html", ADMIN_IDS, "ad-note"), ("review.html", REVIEW_IDS, "rv-body"),
                                            ("analytics.html", ANALYTICS_IDS, "an-body")])
def test_the_servers_sentence_goes_in_as_text(tmp_path, page, ids, box):
    refused = {"status": 403, "body": {"ok": False, "error": "forbidden", "message": "Ask <b>Frankie</b> to add you."}}
    out = run(tmp_path, page, ids, refused)
    assert text(out, box) == "Ask <b>Frankie</b> to add you."
    assert "<b>" not in out["els"][box]["html"]
