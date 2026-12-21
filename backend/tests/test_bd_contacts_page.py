"""The Contacts page (/bd/contacts.html, #810): how it starts, role by role, and what it draws from the
account list, in node with the tool's shell stood in for (tests/js/bd/bd-page-harness.js).

The page reads who this is from the one /api/bd/me answer the sidebar's BD group reads, and what the
person may do from its `can`, never from a role name. The `can` maps here are the real bd/auth.py can(),
so the page and the server's map are tested together. What each role should get, by hand from BD's
own Contacts page and the 2026-11-20 decisions on #810:

  every BD role     both tabs' accounts (GET /api/bd/contacts/accounts, BD and Maintenance)
  import            the Import button (a salesperson, the assistant, the admins); "Past imports" in its
                    menu, and the last import's day, only for someone the Admin page opens for
                    (admin_area), so a salesperson is never sent to a page that refuses them
  add_contact       Add contact, and "Add someone here" in an opened account
  admin_area        To tidy this Friday, with the unknown calls (GET /api/bd/admin/unmatched-calls)
  move_company      the "..." button on each company row (Q5: never the assistant)

No role sees a "Possible duplicate" or "Needs confirming" badge, the Possible duplicates filter, To
tidy's Duplicates card or the likely duplicate accounts (#811's "Same account?" notes), and the page
never asks GET /api/bd/contacts/accounts/duplicates (Hanz, 2026-12-02): the pairs are on BD's Admin page
now (test_bd_e2e_admin_merge.py). The Needs confirming filter stays.

The data is made up, shaped like the fixture seed's (bd/ops/fixture_seed.py), on its Wednesday,
2026-11-04: Bluestem Logistics (3 BD people; Avery and Blair, the two salespeople there, tie: Avery
shown, "+1", no live talk yet),
Prairie Ridge Builders LLC (Dana, an answered call Tue, Oct 20) and, on the Maintenance tab, Kaw Valley
Cold Storage (Hal and Nora; Hal's answered call Thu, Aug 20). The search answers are the contract's
shapes (docs/bd/api-contract.md, "GET /api/bd/contacts/search"). The page used for real, in Chromium
against the live app, is tests/test_bd_e2e_contacts.py.
"""
from __future__ import annotations

import copy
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

IDS = ["ct-note", "ct-sub", "ct-import", "ct-import-file", "ct-add", "ct-tidy", "ct-tidy-cards", "ct-unknown",
       "ct-tab-bd", "ct-tab-maintenance", "ct-tab-archived", "ct-tab-done", "ct-tools", "ct-tabs", "ct-q", "ct-sort", "ct-chips", "ct-count",
       "ct-list", "ct-pager", "bd-live"]

AVERY = {"id": 1, "name": "Avery Quill"}
BLAIR = {"id": 2, "name": "Blair Fenn"}
DEVON = {"id": 4, "name": "Devon Hale"}


def person(pid, name, owner, **kw):
    p = {"id": pid, "name": name, "title": "", "phone": None, "phone_e164": None, "email": None, "category": "bd",
         "confirmed": True, "importance": 1, "owner": owner, "duplicate_of": None, "lead_source": "Other/Misc",
         "last_live_at": None, "last_followup_at": None, "last_connection_at": None, "cadence_status": "never",
         "cadence": "quarterly", "cadence_source": "global", "cadence_override_until": None, "maintenance_due": False,
         "maintenance_due_date": None}
    p.update(kw)
    return p


BLUESTEM = {"id": 16, "name": "Bluestem Logistics", "city": "Lenexa", "industry": "Warehousing", "category": "bd",
            "people_count": 3, "owner": AVERY, "other_owners": 1, "last_live_at": None, "people": [
                person(29, "Ines Varga", DEVON, title="Purchasing", phone="913-555-0109", phone_e164="+19135550109",
                       email="ines.varga@bluestem.example.com", confirmed=False),
                person(27, "Lena Ortiz", AVERY, title="Operations Manager", importance=3, cadence="monthly",
                       cadence_source="override", cadence_override_until="2026-12-31"),
                person(28, "Sam Achebe", BLAIR, title="Facilities", phone="913-555-0108", phone_e164="+19135550108",
                       email="sam.achebe@bluestem.example.com")]}
PRAIRIE = {"id": 10, "name": "Prairie Ridge <b>Builders</b> LLC", "city": "Overland Park",
           "industry": "General contractor", "category": "bd", "people_count": 1, "owner": AVERY, "other_owners": 0,
           "last_live_at": "2026-10-20T10:00:00-05:00", "last_connection_at": "2026-10-20T10:00:00-05:00", "people": [
               person(21, "Dana Whitlow", AVERY, title="Project Manager", phone="913-555-0101",
                      phone_e164="+19135550101", email="dana.whitlow@prairieridge.example.com",
                      last_live_at="2026-10-20T10:00:00-05:00", last_connection_at="2026-10-20T10:00:00-05:00",
                      cadence_status="on_track")]}
KAW = {"id": 17, "name": "Kaw Valley Cold Storage", "city": "Lawrence", "industry": "Cold storage",
       "category": "maintenance", "people_count": 2, "owner": AVERY, "other_owners": 0,
       "last_live_at": "2026-08-20T10:00:00-05:00", "last_connection_at": "2026-08-20T10:00:00-05:00", "people": [
           person(30, "Hal Brecken", AVERY, category="maintenance", maintenance_due_date="2026-12-18",
                  last_followup_at="2026-08-20T10:00:00-05:00", last_live_at="2026-08-20T10:00:00-05:00",
                  last_connection_at="2026-08-20T10:00:00-05:00"),
           person(31, "Nora Lindqvist", AVERY, category="maintenance", maintenance_due=True)]}

CALL = {"id": 801, "from_e164": "+19135550199", "direction": "in", "occurred_at": "2026-11-03T16:42:00-06:00",
        "duration_s": 95, "summary": "Asked about a quote", "status": "open"}


def ok(body):
    return {"status": 200, "body": dict({"ok": True}, **body)}


def responses(search=None):
    r = {
        "GET /api/bd/contacts/accounts": None,        # answered by category, below
        "GET /api/bd/admin/unmatched-calls": ok({"items": [CALL], "total": 1}),
        "GET /api/bd/admin/imports": ok({"items": [{"id": 1, "file_name": "made-up.csv",
                                                      "started_at": "2026-10-01T10:00:00-05:00"}], "total": 1}),
    }
    if search is not None:
        r["GET /api/bd/contacts/search"] = ok(search)
    return r


def me(role):
    uid, name = PEOPLE[role]
    return {"status": 200, "body": {"ok": True, "user": {"id": uid, "name": name, "role": role, "active": True,
                                                         "email": "%s@example.com" % name.lower().replace(" ", ".")},
                                    "can": bd_auth.can({"role": role}), "today": "2026-11-04",
                                    "timezone": "America/Chicago"}}


def page_scripts():
    srcs = re.findall(r'<script src="(/[^"]+)"', (FRONTEND / "bd" / "contacts.html").read_text(encoding="utf-8"))
    return [s.lstrip("/") for s in srcs if s.startswith("/bd/")]


def run(tmp_path, bd_me, search="", search_answer=None, bd=None, maint=None, name="s", dupes=None, events=(),
        ids=(), extra=None, archived=None, done=None):
    """The page, started as `bd_me`, at contacts.html`search`. The harness answers a route by its path,
    so the two tabs' answers are told apart by a stand-in that the page's own category picks. `dupes`
    is the duplicates route's whole answer ({status, body}), there only to prove the page never asks it.
    `events` are sent once the page has drawn (the harness's events); `ids` are more elements to report;
    `extra` replaces or adds routes' answers."""
    require_node()
    res = responses(search_answer)
    if dupes is not None:
        res["GET /api/bd/contacts/accounts/duplicates"] = dupes
    res.update(extra or {})
    bd_items = [PRAIRIE, BLUESTEM] if bd is None else bd
    m_items = [KAW] if maint is None else maint
    a_items = [] if archived is None else archived
    d_items = [] if done is None else done
    res.pop("GET /api/bd/contacts/accounts")
    sc = {"scripts": ["js/crm-core.js"] + page_scripts(), "token": "tok", "ready": True, "bdMe": bd_me,
          "now": MORNING, "ids": IDS + list(ids), "responses": res, "search": search, "pathname": "/bd/contacts.html",
          "events": list(events),
          "byQuery": {"GET /api/bd/contacts/accounts": {
              "category=bd": ok({"category": "bd", "total": len(bd_items), "items": bd_items}),
              "category=maintenance": ok({"category": "maintenance", "total": len(m_items), "items": m_items}),
              "category=archived": ok({"category": "archived", "total": len(a_items), "items": a_items}),
              "category=done": ok({"category": "done", "total": len(d_items), "items": d_items})}}}
    f = tmp_path / ("%s.json" % name)
    f.write_text(json.dumps(sc), encoding="utf-8")
    proc = run_node(HARNESS, FRONTEND, f)
    assert proc.returncode == 0, proc.stderr[-3000:]
    out = last_json_line(proc.stdout)
    assert out["threw"] is None, out["threw"]
    return out


def asked(out):
    return sorted("%s %s" % (f["method"], f["url"]) for f in out["fetches"])


def text(out, el):
    return " ".join(htmlmod.unescape(out["els"][el]["text"]).split())


def markup(out, el):
    return out["els"][el]["html"]


def shown(out, el):
    return not out["els"][el]["hidden"]


ACCOUNTS = ["GET /api/bd/contacts/accounts?category=archived&sort=name&limit=500&offset=0",   # #1017
            "GET /api/bd/contacts/accounts?category=bd&limit=500&offset=0",
            "GET /api/bd/contacts/accounts?category=done&limit=500&offset=0",          # #1020
            "GET /api/bd/contacts/accounts?category=maintenance&limit=500&offset=0"]
TIDY = ["GET /api/bd/admin/imports?limit=1", "GET /api/bd/admin/unmatched-calls"]
# No role asks GET /api/bd/contacts/accounts/duplicates: nothing on the page shows the pairs (2026-12-02).
# Whoever may place a call (can.send) also reads the Call recorder's state, for a row's Call (#846).
# They also read whether their Gmail is connected, so an email's click can open a blank draft in it
# (Hanz, 2026-12-09).
CAN_SEND = ["GET /api/bd/me/recorder", "GET /api/bd/gmail"]
ASKED = {
    "salesperson": sorted(ACCOUNTS + CAN_SEND),
    "assistant": sorted(ACCOUNTS + TIDY),
    "manager": ACCOUNTS,
    "admin": sorted(ACCOUNTS + TIDY + CAN_SEND),
    "super_admin": sorted(ACCOUNTS + TIDY + CAN_SEND),
}
# (Import, Add contact, To tidy, the "..." menu): by hand from BD's role checks and Q5.
CONTROLS = {
    "salesperson": (True, True, False, True),
    "assistant": (True, True, True, False),
    "manager": (False, False, False, True),
    "admin": (True, True, True, True),
    "super_admin": (True, True, True, True),
}


# ── who gets what ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("role", list(ASKED))
def test_each_role_asks_for_exactly_what_it_may_use(tmp_path, role):
    out = run(tmp_path, me(role), name=role)
    assert asked(out) == ASKED[role]


@pytest.mark.parametrize("role", list(CONTROLS))
def test_each_role_sees_exactly_its_controls(tmp_path, role):
    out = run(tmp_path, me(role), name=role)
    imp, add, tidy, menu = CONTROLS[role]
    assert (shown(out, "ct-import"), shown(out, "ct-add"), shown(out, "ct-tidy")) == (imp, add, tidy)
    # one "..." per company row on the tab (two BD accounts), or none
    assert markup(out, "ct-list").count("data-more") == (2 if menu else 0)


def test_a_person_with_no_bd_role_gets_the_servers_sentence_and_no_request(tmp_path):
    refused = {"status": 403, "body": {"ok": False, "error": "forbidden", "message": "Ask <b>Frankie</b> to add you."}}
    out = run(tmp_path, refused)
    assert out["fetches"] == []
    assert text(out, "ct-note") == "Ask <b>Frankie</b> to add you."
    assert "<b>" not in markup(out, "ct-note"), "the server's sentence goes in as text"
    assert shown(out, "ct-note") and not shown(out, "ct-tools")


# ── the BD tab ────────────────────────────────────────────────────────────────────────────────────
def inner(html, cls):
    """The words inside the first element whose class list starts with `cls` (its tags walked by depth,
    so nested spans stay inside it), or None."""
    m = re.search(r'<(\w+) class="%s[" ]' % re.escape(cls), html)
    if not m:
        return None
    tag, depth, i = m.group(1), 0, m.start()
    for t in re.finditer(r"<(/?)%s\b[^>]*>" % tag, html[i:]):
        depth += -1 if t.group(1) else 1
        if depth == 0:
            body = html[i:i + t.end()]
            return " ".join(htmlmod.unescape(re.sub(r"<[^>]+>", " ", body)).split())
    return None


def rows(out):
    """([(account id, tab)], [(name, people, owner and +N, last connection)]) for each company row, in order."""
    html = markup(out, "ct-list")
    found = re.findall(r'<div class="ct-acct[^"]*" data-acct="(\d+)" data-tab="(\w+)">', html)
    words = []
    for part in re.split(r'<div class="ct-acct[^"]*" data-acct="\d+" data-tab="\w+">', html)[1:]:
        head = part.split('class="ct-people"')[0]
        words.append((inner(head, "ct-acct-name"), inner(head, "ct-c-people"), inner(head, "ct-owner"),
                      inner(head, "ct-c-last")))
    return [(int(a), t) for a, t in found], words


def test_the_bd_tab_lists_each_account_with_its_people_owner_and_last_connection(tmp_path):
    out = run(tmp_path, me("salesperson"))
    ids, words = rows(out)
    assert ids == [(10, "bd"), (16, "bd")], "the server's order (by name)"
    assert words == [
        ("Prairie Ridge <b>Builders</b> LLC", "1 person", "Avery Quill", "Oct 20, 2026"),
        ("Bluestem Logistics", "3 people", "Avery Quill +1", "Never"),
    ]
    assert "<b>Builders</b>" not in markup(out, "ct-list"), "a company name goes in as text"
    assert text(out, "ct-sub") == "4 people at 2 BD accounts · 2 maintenance contacts"
    assert text(out, "ct-tab-bd") == "BD accounts 2" and text(out, "ct-tab-maintenance") == "Maintenance 1"
    assert out["els"]["ct-tab-bd"]["attrs"].get("aria-selected") == "true"
    toggles = re.findall(r'class="ct-acct-toggle"[^>]*aria-expanded="(\w+)"', markup(out, "ct-list"))
    assert toggles == ["false", "false"], "both rows start shut"


def test_an_unowned_account_says_so(tmp_path):
    wes = {"id": 18, "name": "Osage Plains Brewing", "city": "", "industry": "", "category": "bd", "people_count": 1,
           "owner": None, "other_owners": 0, "last_live_at": None, "people": [person(32, "Wes Calder", None)]}
    out = run(tmp_path, me("manager"), bd=[wes])
    assert rows(out)[1] == [("Osage Plains Brewing", "1 person", "No owner", "Never")]


def test_no_account_is_open_until_asked(tmp_path):
    out = run(tmp_path, me("admin"))
    assert "/bd/contact.html?id=" not in markup(out, "ct-list"), "the people show when an account opens"


# ── ?company= opens that account ──────────────────────────────────────────────────────────────────
def test_a_company_link_opens_that_account_with_its_people(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?company=16")
    html = markup(out, "ct-list")
    assert '<div class="ct-acct is-open" data-acct="16" data-tab="bd">' in html
    assert '<div class="ct-acct" data-acct="10" data-tab="bd">' in html, "the others stay shut"
    links = re.findall(r'href="(/bd/contact\.html\?id=\d+)"', html)
    assert links == ["/bd/contact.html?id=29", "/bd/contact.html?id=27", "/bd/contact.html?id=28"]
    people = re.findall(r'class="who-name ct-p-name"[^>]*>([^<]+)<', html)
    assert people == ["Ines Varga", "Lena Ortiz", "Sam Achebe"]
    # name, title, phone, email, status (Q19): Lena is a key account. "Needs confirming" is not
    # shown on the Contacts list (Hanz, 2026-12-02); confirming stays on the contact page.
    assert "Purchasing" in html and 'href="tel:+19135550109"' in html and "913-555-0109" in html
    assert re.search(
        r'href="https://mail\.google\.com/mail/\?view=cm&(amp;)?fs=1&(amp;)?to=ines\.varga%40bluestem\.example\.com[^"]*" target="_blank"', html), (
        "the envelope opens a Gmail new-email window in a new tab, not a mailto: link")
    assert "Key account" in html
    assert "Needs confirming" not in html and "to confirm" not in html
    assert 'href="/bd/add.html?company=16"' in html, "Add someone here, for whoever may add"


def test_a_company_link_to_a_maintenance_account_opens_the_maintenance_tab(tmp_path):
    out = run(tmp_path, me("assistant"), search="?company=17")
    assert out["els"]["ct-tab-maintenance"]["attrs"].get("aria-selected") == "true"
    html = markup(out, "ct-list")
    assert '<div class="ct-acct is-open" data-acct="17" data-tab="maintenance">' in html
    assert re.findall(r'href="(/bd/contact\.html\?id=\d+)"', html) == ["/bd/contact.html?id=30",
                                                                        "/bd/contact.html?id=31"]
    assert "Due now" in html, "Nora has never been followed up: her follow-up is due"
    assert 'data-more' not in html, "the assistant gets no move menu (Q5)"


def test_a_company_on_both_tabs_opens_on_the_tab_the_link_names(tmp_path):
    """Bluestem Logistics is on both tabs: its BD people on BD accounts, Opal Reyes (made maintenance on
    her own) on Maintenance. Opal's company link names the Maintenance tab, so it opens there with
    Opal drawn; without a tab the link opens the BD tab, the first that holds it."""
    opal = person(33, "Opal Reyes", AVERY, category="maintenance", maintenance_due_date="2027-01-15")
    bluestem_m = dict(BLUESTEM, category="maintenance", people_count=1, other_owners=0, people=[opal])
    out = run(tmp_path, me("salesperson"), search="?company=16&tab=maintenance", maint=[KAW, bluestem_m])
    assert out["els"]["ct-tab-maintenance"]["attrs"].get("aria-selected") == "true"
    assert out["els"]["ct-tab-bd"]["attrs"].get("aria-selected") == "false"
    html = markup(out, "ct-list")
    assert '<div class="ct-acct is-open" data-acct="16" data-tab="maintenance">' in html
    assert re.findall(r'href="(/bd/contact\.html\?id=\d+)"', html) == ["/bd/contact.html?id=33"]
    out = run(tmp_path, me("salesperson"), search="?company=16", maint=[KAW, bluestem_m], name="no-tab")
    assert out["els"]["ct-tab-bd"]["attrs"].get("aria-selected") == "true"
    assert '<div class="ct-acct is-open" data-acct="16" data-tab="bd">' in markup(out, "ct-list")


# ── the Archived tab (#1017) ─────────────────────────────────────────────────────────────────────
ARCHIVED_BLUESTEM = dict(BLUESTEM, category="archived", archived_at="2026-11-04T09:00:00-06:00", archived_by=AVERY,
                         archive_reason="Moved <b>out</b> of state", tabs=["bd"], account_owner=AVERY)


def test_the_archived_tab_draws_who_archived_it_when_why_and_where_restore_puts_it(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?company=16&tab=archived", bd=[PRAIRIE],
              archived=[ARCHIVED_BLUESTEM])
    assert out["els"]["ct-tab-archived"]["attrs"].get("aria-selected") == "true"
    assert text(out, "ct-tab-archived") == "Archived 1" and text(out, "ct-tab-bd") == "BD accounts 1"
    html = markup(out, "ct-list")
    assert '<div class="ct-acct is-open" data-acct="16" data-tab="archived">' in html
    assert "Archived Nov 4, 2026 by Avery Quill" in html
    assert ("Bluestem Logistics is archived, by Avery Quill on Nov 4, 2026. Why: Moved &lt;b&gt;out&lt;/b&gt; of "
            "state. It goes back to the BD tab when restored.") in html, "every value escaped"
    assert 'data-act="restore"' in html, "the account's owner restores it"
    # Asleep: nobody to call, write or star, nobody to add, no move menu.
    for gone in ('href="tel:', "ct-p-draft", 'data-act="primary-person"', 'href="/bd/add.html?company=16"',
                 "data-more"):
        assert gone not in html, gone
    assert re.findall(r'href="(/bd/contact\.html\?id=\d+)"', html) == [
        "/bd/contact.html?id=29", "/bd/contact.html?id=27", "/bd/contact.html?id=28"], "each person still opens"


@pytest.mark.parametrize("role, may", [("salesperson", True), ("admin", True), ("manager", False),
                                        ("assistant", False)])
def test_restore_on_the_archived_tab_is_for_the_owner_and_a_bd_admin(tmp_path, role, may):
    out = run(tmp_path, me(role), search="?company=16&tab=archived", archived=[ARCHIVED_BLUESTEM], name=role)
    assert ('data-act="restore"' in markup(out, "ct-list")) is may


def test_another_salesperson_gets_no_restore(tmp_path):
    blair = me("salesperson")
    blair["body"]["user"] = dict(blair["body"]["user"], id=2, name="Blair Fenn")
    out = run(tmp_path, blair, search="?company=16&tab=archived", archived=[ARCHIVED_BLUESTEM])
    assert 'data-act="restore"' not in markup(out, "ct-list")


# ── the Done tab (#1020) ──────────────────────────────────────────────────────────────────────────
# Made-up lines in the server's order (newest Done first), shaped as GET .../accounts?category=done answers.
DONE_KAW = dict(KAW, category="done", tab="maintenance", task_id=301, week_start="2026-11-02", week_owner=AVERY,
                done_at="2026-11-04T09:10:00-06:00", done_by=AVERY, done_by_name="Avery Quill", back_week="2026-11-09",
                due_again_from=None, waiting=False, undo=True, account_owner=AVERY, start_week=None)
DONE_PRAIRIE = dict(PRAIRIE, category="done", tab="bd", task_id=302, week_start="2026-11-02", week_owner=AVERY,
                    done_at="2026-11-03T16:00:00-06:00", done_by=None, done_by_name=None, back_week=None,
                    due_again_from="2027-01-19", waiting=False, undo=True, account_owner=AVERY, start_week=None)
DONE_BLUESTEM = dict(BLUESTEM, category="done", tab="bd", task_id=305, week_start="2026-10-26", week_owner=BLAIR,
                     done_at="2026-10-28T11:00:00-05:00", done_by=BLAIR, done_by_name="Blair <i>Fenn</i>",
                     back_week=None, due_again_from=None, waiting=True, undo=False, account_owner=AVERY, start_week=None)
DONE_LINES = [DONE_KAW, DONE_PRAIRIE, DONE_BLUESTEM]


def done_rows(out):
    return re.findall(r'<div class="ct-acct[^"]*" data-acct="(\d+)" data-tab="done">', markup(out, "ct-list"))


def test_the_done_tab_draws_each_lines_words_in_the_servers_order(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?tab=done", done=DONE_LINES)
    assert out["els"]["ct-tab-done"]["attrs"].get("aria-selected") == "true"
    assert text(out, "ct-tab-done") == "Done 3"
    assert done_rows(out) == ["17", "10", "16"], "newest Done first, as the server sent them"
    html = htmlmod.unescape(markup(out, "ct-list"))
    assert "Done Nov 4, 2026 by Avery Quill" in html and "Back the week of Nov 9" in html
    assert "Done Nov 3, 2026<" in html, "nobody recorded: the date alone"
    assert "Due again from Jan 19, 2027" in html
    assert "Done Oct 28, 2026 by Blair <i>Fenn</i>" in html and "Due, waiting for a spot on the 10" in html
    assert "<i>Fenn</i>" not in markup(out, "ct-list"), "every value escaped"
    assert not shown(out, "ct-chips")


def test_the_done_tab_has_undo_only_on_the_lines_the_server_allows_and_no_date_controls(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?tab=done", done=DONE_LINES)
    html = markup(out, "ct-list")
    assert re.findall(r'id="ct-undo-(\d+)" data-act="done-undo"', html) == ["17", "10"]
    assert 'aria-label="Undo Done for Kaw Valley Cold Storage"' in html
    assert html.count('class="ct-done-gap"') == 1, "Bluestem (an earlier week): a gap, no Undo"
    # Nothing to edit: no date box, no "..." menu (no Set first follow-up week), no sort box.
    for gone in ('type="date"', "data-more", "start-week", "Set first follow-up"):
        assert gone not in html, gone
    assert 'class="ct-colhead is-done"' in html


def test_the_tab_arrows_go_round_all_four_tabs(tmp_path):
    """Right from Archived is Done, right from Done is BD accounts, End is Done, left from BD is Done."""
    def after(start, key):
        out = run(tmp_path, me("salesperson"), search=start, done=DONE_LINES, name="k" + key + start[-4:],
                  events=[{"id": "ct-tabs", "type": "keydown", "key": key}])
        return [t for t in ("bd", "maintenance", "archived", "done")
                if out["els"]["ct-tab-" + t]["attrs"].get("aria-selected") == "true"], out
    assert after("?tab=archived", "ArrowRight")[0] == ["done"]
    sel, out = after("?tab=done", "ArrowRight")
    assert sel == ["bd"] and "ct-tab-bd" in out["focused"]
    assert after("", "End")[0] == ["done"]
    assert after("", "ArrowLeft")[0] == ["done"]
    sel, out = after("?tab=maintenance", "Home")
    assert sel == ["bd"]


def test_a_click_on_the_done_tab_opens_it_and_writes_the_address(tmp_path):
    """A sort picked on the BD tab (Most people) does not reorder the Done tab: newest Done first stays."""
    out = run(tmp_path, me("manager"), done=DONE_LINES,
              events=[{"id": "ct-sort", "type": "change", "value": "people"},
                      {"id": "ct-tabs", "type": "click", "attrs": {"data-tab": "done"}}])
    assert out["els"]["ct-tab-done"]["attrs"].get("aria-selected") == "true"
    assert out["addresses"][-1] == "/bd/contacts.html?tab=done"
    assert done_rows(out) == ["17", "10", "16"]


def test_a_search_never_opens_the_done_tab(tmp_path):
    """Typed on the Done tab: the page goes to the first hit's tab (here Maintenance), or BD accounts."""
    hit = {"total": 1, "items": [{"tab": "maintenance", "account": {"id": 17, "name": "Kaw Valley Cold Storage"},
                                   "account_match": True, "people": []}]}
    out = run(tmp_path, me("salesperson"), search="?tab=done", done=DONE_LINES, search_answer=hit,
              events=[{"id": "ct-q", "type": "input", "value": "kaw", "wait": 400}])
    assert out["els"]["ct-tab-maintenance"]["attrs"].get("aria-selected") == "true"
    none = {"total": 0, "items": []}
    out = run(tmp_path, me("salesperson"), search="?tab=done", done=DONE_LINES, search_answer=none, name="none",
              events=[{"id": "ct-q", "type": "input", "value": "zzz", "wait": 400}])
    assert out["els"]["ct-tab-bd"]["attrs"].get("aria-selected") == "true"
    assert out["els"]["ct-tab-done"]["attrs"].get("aria-selected") == "false"
    # A search in the link, with ?tab=done: the same.
    out = run(tmp_path, me("salesperson"), search="?tab=done&q=kaw", done=DONE_LINES, search_answer=hit, name="link")
    assert out["els"]["ct-tab-maintenance"]["attrs"].get("aria-selected") == "true"


def test_a_done_line_without_a_date_reads_done_alone(tmp_path):
    """The server sorts a line with no done_at last; its words are "Done", not "Done " with nothing after it."""
    undated = dict(DONE_PRAIRIE, done_at=None)
    out = run(tmp_path, me("salesperson"), search="?tab=done", done=[undated])
    pill = re.search(r'ct-done-pill">(.*?)</span>', markup(out, "ct-list")).group(1)
    assert re.sub(r"<svg.*?</svg>", "", pill) == "Done"


def test_an_empty_done_tab_says_so(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?tab=done")
    assert out["els"]["ct-tab-done"]["attrs"].get("aria-selected") == "true"
    assert "No companies are marked Done." in text(out, "ct-list")


def test_an_empty_archived_tab_says_so(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?tab=archived")
    assert out["els"]["ct-tab-archived"]["attrs"].get("aria-selected") == "true"
    assert "No archived accounts." in text(out, "ct-list")


def test_a_company_link_naming_the_wrong_tab_opens_the_tab_that_holds_it(tmp_path):
    """Kaw Valley Cold Storage is on Maintenance only; ?tab= never strands a link on an empty tab."""
    out = run(tmp_path, me("salesperson"), search="?company=17&tab=bd")
    assert out["els"]["ct-tab-maintenance"]["attrs"].get("aria-selected") == "true"
    assert '<div class="ct-acct is-open" data-acct="17" data-tab="maintenance">' in markup(out, "ct-list")


def test_the_manager_gets_no_add_someone_here(tmp_path):
    out = run(tmp_path, me("manager"), search="?company=16")
    assert "/bd/add.html" not in markup(out, "ct-list")


# ── search (?q=) ──────────────────────────────────────────────────────────────────────────────────
SAM = {"total": 1, "items": [{"tab": "bd", "account": {"id": 16, "name": "Bluestem Logistics"},
                               "account_match": False, "people": [{"id": 28, "name": "Sam Achebe"}]}]}
NORA = {"total": 1, "items": [{"tab": "maintenance", "account": {"id": 17, "name": "Kaw Valley Cold Storage"},
                                "account_match": False, "people": [{"id": 31, "name": "Nora Lindqvist"}]}]}
BOTH = {"total": 2, "items": [
    {"tab": "bd", "account": {"id": 16, "name": "Bluestem Logistics"}, "account_match": True, "people": []},
    {"tab": "maintenance", "account": {"id": 17, "name": "Kaw Valley Cold Storage"}, "account_match": False,
     "people": [{"id": 30, "name": "Hal Brecken"}]}]}


def matched(out):
    return [int(x) for x in re.findall(r'<div class="ct-person is-match" data-contact="(\d+)"', markup(out, "ct-list"))]


def test_a_search_opens_the_account_and_highlights_the_person(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?q=%28913%29%20555-0108", search_answer=SAM)
    assert "GET /api/bd/contacts/search?q=(913)%20555-0108" in asked(out), "the term rides ?q=, never the path"
    assert rows(out)[0] == [(16, "bd")], "only the matched account shows"
    assert '<div class="ct-acct is-open" data-acct="16" data-tab="bd">' in markup(out, "ct-list")
    assert matched(out) == [28]
    assert text(out, "ct-count").startswith("Sam Achebe at Bluestem Logistics.")


def test_a_maintenance_hit_opens_the_maintenance_tab(tmp_path):
    out = run(tmp_path, me("manager"), search="?q=nora", search_answer=NORA)
    assert rows(out)[0] == [(17, "maintenance")]
    assert matched(out) == [31]
    assert out["els"]["ct-tab-maintenance"]["attrs"].get("aria-selected") == "true"
    assert out["els"]["ct-tab-bd"]["attrs"].get("aria-selected") == "false"
    assert text(out, "ct-count").startswith("Nora Lindqvist at Kaw Valley Cold Storage.")


def test_hits_on_both_tabs_show_this_tabs_and_say_where_the_rest_are(tmp_path):
    out = run(tmp_path, me("admin"), search="?q=bluestem", search_answer=BOTH)
    assert rows(out)[0] == [(16, "bd")], "the BD tab first; an account-name hit opens with nobody highlighted"
    assert matched(out) == []
    assert text(out, "ct-count") == "1 account matches. 1 more on the Maintenance tab. Clear search"


def test_no_hit_says_so(tmp_path):
    out = run(tmp_path, me("admin"), search="?q=zzz", search_answer={"total": 0, "items": []})
    assert rows(out)[0] == []
    assert 'No account or person matches “zzz”.' in text(out, "ct-list")


def test_the_search_term_goes_in_as_text(tmp_path):
    out = run(tmp_path, me("admin"), search="?q=%3Cimg%20src%3Dx%3E", search_answer={"total": 0, "items": []})
    assert "<img" not in markup(out, "ct-list")
    assert "&lt;img src=x&gt;" in markup(out, "ct-list")


# ── To tidy this Friday (the assistant and the admins) ───────────────────────────────────────────
def test_to_tidy_counts_what_needs_doing(tmp_path):
    out = run(tmp_path, me("assistant"))
    # one unknown call. No "To confirm" card (#855) and no "Duplicates" card (Hanz, 2026-12-02): the
    # Unknown calls card is the only one.
    cards = text(out, "ct-tidy-cards")
    assert cards == "1 Unknown call"
    assert 'data-tidy="dupes"' not in markup(out, "ct-tidy-cards")
    assert shown(out, "ct-unknown") is False, "the calls open from their card"


def test_to_tidy_with_no_unknown_call_says_nothing_to_tidy(tmp_path):
    out = run(tmp_path, me("admin"), extra={"GET /api/bd/admin/unmatched-calls": ok({"items": [], "total": 0})})
    assert shown(out, "ct-tidy")
    assert text(out, "ct-tidy-cards") == "Nothing to tidy. Nice."


def test_the_unknown_calls_card_is_the_one_tidy_card_in_one_colour(tmp_path):
    """With the Duplicates card gone (Hanz, 2026-12-02) To tidy holds one card, so it has no tone to
    switch and no zero state (no unknown call says "Nothing to tidy. Nice." instead of a card)."""
    out = run(tmp_path, me("assistant"))
    cards = markup(out, "ct-tidy-cards")
    assert '<span class="ct-tidy-ico">' in cards and "data-tone" not in cards, cards
    css = (FRONTEND / "bd" / "bd.css").read_text(encoding="utf-8")
    assert "ct-tidy-ico[data-tone" not in css


def test_to_tidy_with_no_card_left_is_not_shown_as_an_empty_box(tmp_path):
    """The unknown calls not loading leaves To tidy with no card at all (the Duplicates card is gone,
    2026-12-02): the section hides rather than show an empty box or a "Nothing to tidy" it cannot know."""
    down = {"status": 503, "body": {"ok": False, "error": "db_behind", "message": "Not up to date."}}
    out = run(tmp_path, me("assistant"), extra={"GET /api/bd/admin/unmatched-calls": down})
    assert not shown(out, "ct-tidy")
    assert "Nothing to tidy" not in text(out, "ct-tidy-cards")


# ── no duplicate badge, filter or card (Hanz, 2026-12-02) ─────────────────────────────────────────
# This replaces #811's tests of the likely duplicate accounts on the Possible duplicates filter (the
# "Same account?" notes, Merge, Keep separate, Recently merged, To tidy's pairs count): that view was
# reachable only through the Possible duplicates chip and To tidy's Duplicates card, both removed. The
# view itself moved to BD's Admin page ("Same account?", test_bd_e2e_admin_merge.py, test_bd_mgmt_pages.py);
# the server's routes and its merge tests (test_bd_account_merge*.py) are unchanged.
COTTON_A = {"id": 12, "name": "Cottonwood & Sons Paving", "city": "Olathe", "industry": "Paving", "category": "bd",
            "people_count": 1, "owner": AVERY, "other_owners": 0, "last_live_at": None,
            "people": [person(23, "Marisa Cole", AVERY, title="Owner")]}
COTTON_B = {"id": 13, "name": "Cottonwood Sons Paving Co.", "city": "Olathe", "industry": "Paving", "category": "bd",
            "people_count": 1, "owner": BLAIR, "other_owners": 0, "last_live_at": None,
            "people": [person(24, "Theo Banks", BLAIR, title="Operations")]}
PRAIRIE_INC = {"id": 11, "name": "Prairie Ridge Builders, Inc.", "city": "Overland Park", "industry": "General contractor",
               "category": "bd", "people_count": 2, "owner": BLAIR, "other_owners": 0, "last_live_at": None,
               "people": [person(33, "D. Whitlow", BLAIR, duplicate_of={"contact_id": 21, "name": "Dana Whitlow"},
                                 confirmed=False),
                          person(22, "Rory Sandell", BLAIR, title="Estimator")]}
EVERY_BD = [BLUESTEM, COTTON_A, COTTON_B, PRAIRIE, PRAIRIE_INC]
# What GET /api/bd/contacts/accounts/duplicates would answer, so a request for it would be answered.
PAIRS = ok({"total": 1, "items": [{"a": {"id": 12, "name": "Cottonwood & Sons Paving", "city": "Olathe", "people_count": 1},
                                   "b": {"id": 13, "name": "Cottonwood Sons Paving Co.", "city": "Olathe", "people_count": 1},
                                   "hints": {"phones": [], "email_domains": ["cottonwoodpaving.example.com"]}}],
            "merges": []})


def words_of(fragment):
    return " ".join(htmlmod.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def chips(out):
    return re.findall(r'data-chip="(\w+)"', markup(out, "ct-chips"))


@pytest.mark.parametrize("role", list(PEOPLE))
def test_no_role_sees_a_duplicate_badge_chip_or_card(tmp_path, role):
    """D. Whitlow is flagged a possible duplicate and needs confirming; her account is opened. Her one
    status pill is none (she is no key account), the company row has no "possible duplicate" chip,
    and there is no Possible duplicates filter or Duplicates card for anyone."""
    out = run(tmp_path, me(role), search="?company=11", bd=EVERY_BD, dupes=PAIRS, name=role)
    html = markup(out, "ct-list")
    assert '<div class="ct-acct is-open" data-acct="11" data-tab="bd">' in html
    assert "D. Whitlow" in html
    assert "uplicate" not in html, "no Possible duplicate pill, no N possible duplicates chip"
    assert "Needs confirming" not in html
    assert "dupes" not in chips(out)
    assert 'data-tidy="dupes"' not in markup(out, "ct-tidy-cards")
    assert not any(a.startswith("GET /api/bd/contacts/accounts/duplicates") for a in asked(out))
    assert all("Same account?" not in e["html"] and "Recently merged" not in e["html"] for e in out["els"].values())


def test_the_needs_confirming_filter_stays(tmp_path):
    """Hanz did not ask to remove it: it still lists the accounts with someone to confirm."""
    out = run(tmp_path, me("assistant"), bd=EVERY_BD,
              events=[{"id": "ct-chips", "type": "click", "attrs": {"data-chip": "confirm"}}])
    assert chips(out) == ["all", "mine", "confirm", "never"]
    assert rows(out)[0] == [(16, "bd"), (11, "bd")], "Bluestem (Ines) and Prairie Ridge Builders, Inc. (D. Whitlow)"


@pytest.mark.parametrize("chip", ["dupes", "mine", "confirm", "never"])
def test_no_filter_is_read_from_the_address(tmp_path, chip):
    """?filter=dupes was the link to the Possible duplicates view, now gone: like any other chip in the
    address it is no filter, so every BD account shows under All."""
    out = run(tmp_path, me("assistant"), search="?filter=" + chip, bd=EVERY_BD, dupes=PAIRS, name=chip)
    assert '<button type="button" class="chip-filter" data-chip="all" aria-pressed="true">' in markup(out, "ct-chips")
    assert len(rows(out)[0]) == len(EVERY_BD)
    assert not any("duplicates" in a for a in asked(out))


# ── the move menu's words ─────────────────────────────────────────────────────────────────────────
def test_every_company_row_names_its_menu(tmp_path):
    out = run(tmp_path, me("salesperson"))
    labels = re.findall(r'data-more[^>]*aria-label="([^"]+)"', markup(out, "ct-list"))
    assert [htmlmod.unescape(x) for x in labels] == ["More for Prairie Ridge <b>Builders</b> LLC",
                                                     "More for Bluestem Logistics"]


# ── paging ────────────────────────────────────────────────────────────────────────────────────────
def test_a_tab_is_read_page_by_page_until_the_total(tmp_path):
    """The account list pages at 500: the page asks again from where the last answer stopped."""
    require_node()
    res = responses()
    res.pop("GET /api/bd/contacts/accounts")
    page1 = ok({"category": "bd", "total": 2, "items": [PRAIRIE]})
    page2 = ok({"category": "bd", "total": 2, "items": [BLUESTEM]})
    sc = {"scripts": ["js/crm-core.js"] + page_scripts(), "token": "tok", "ready": True, "bdMe": me("manager"),
          "now": MORNING, "ids": IDS, "responses": res, "search": "", "pathname": "/bd/contacts.html",
          "byQuery": {"GET /api/bd/contacts/accounts": {
              "offset=1": page2,
              "category=bd": page1,
              "category=maintenance": ok({"category": "maintenance", "total": 0, "items": []}),
              "category=archived": ok({"category": "archived", "total": 0, "items": []}),
              "category=done": ok({"category": "done", "total": 0, "items": []})}}}
    f = tmp_path / "paging.json"
    f.write_text(json.dumps(sc), encoding="utf-8")
    proc = run_node(HARNESS, FRONTEND, f)
    out = last_json_line(proc.stdout)
    assert out["threw"] is None, out["threw"]
    assert asked(out) == ["GET /api/bd/contacts/accounts?category=archived&sort=name&limit=500&offset=0",
                          "GET /api/bd/contacts/accounts?category=bd&limit=500&offset=0",
                          "GET /api/bd/contacts/accounts?category=bd&limit=500&offset=1",
                          "GET /api/bd/contacts/accounts?category=done&limit=500&offset=0",
                          "GET /api/bd/contacts/accounts?category=maintenance&limit=500&offset=0"]
    assert rows(out)[0] == [(10, "bd"), (16, "bd")]


# ── 25 account rows a page (the pager) ────────────────────────────────────────────────────────────
# A "row" is one account (company) row; the people inside an opened one do not count. The page still
# reads every account (the 500-row paging above) and splits the list itself, as Plan vs Actual does
# (#819). Made-up accounts, one person each, in the server's order (by name): Test Account 01, 02, ...
def many(n, tab="bd", start=100):
    return [{"id": start + i, "name": "Test Account %02d" % (i + 1), "city": "Lawrence", "industry": "Testing",
             "category": tab, "people_count": 1, "owner": AVERY, "other_owners": 0, "last_live_at": None,
             "people": [person(1000 + start + i, "Test Person %02d" % (i + 1), AVERY, category=tab)]}
            for i in range(n)]


def ids_of(out):
    return [a for a, _ in rows(out)[0]]


def pager(out):
    """(the range words, [(data-page, visible words, disabled, aria-current)] for each button, [gap words])."""
    html = markup(out, "ct-pager")
    m = re.search(r'<span class="ct-range"[^>]*>(.*?)</span>', html, re.S)
    btns = [(b.group(1), words_of(b.group(3)), " disabled" in b.group(2), 'aria-current="page"' in b.group(2))
            for b in re.finditer(r'<button[^>]*data-page="([^"]+)"([^>]*)>(.*?)</button>', html, re.S)]
    gaps = [words_of(g) for g in re.findall(r'<span class="ct-pg-gap[^"]*"[^>]*>(.*?)</span>', html, re.S)]
    return (words_of(m.group(1)) if m else None), btns, gaps


def phone_words(out):
    """The words a phone shows between Previous and Next."""
    m = re.search(r'<span class="ct-pg-of">(.*?)</span>', markup(out, "ct-pager"), re.S)
    return words_of(m.group(1)) if m else None


def test_26_accounts_show_25_on_the_first_page_with_the_pager_under_them(tmp_path):
    out = run(tmp_path, me("salesperson"), bd=many(26))
    assert ids_of(out) == list(range(100, 125)), "the first 25, in the server's order"
    assert shown(out, "ct-pager")
    rng, btns, gaps = pager(out)
    assert rng == "1–25 of 26"
    assert btns == [("prev", "Previous", True, False), ("1", "1", False, True), ("2", "2", False, False),
                    ("next", "Next", False, False)]
    assert gaps == []
    assert re.search(r'data-page="prev"[^>]* disabled aria-disabled="true"', markup(out, "ct-pager"))
    assert phone_words(out) == "Page 1 of 2"
    assert text(out, "ct-tab-bd") == "BD accounts 26", "the tab counts every account, not the page"


def test_the_second_page_holds_the_26th_and_next_is_off(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?page=2", bd=many(26))
    assert ids_of(out) == [125]
    rng, btns, _ = pager(out)
    assert rng == "26–26 of 26"
    assert [(b[0], b[2], b[3]) for b in btns] == [("prev", False, False), ("1", False, False), ("2", False, True),
                                                   ("next", True, False)]
    assert phone_words(out) == "Page 2 of 2"


def test_everything_on_one_page_has_no_pager(tmp_path):
    out = run(tmp_path, me("salesperson"), bd=many(25))
    assert len(ids_of(out)) == 25
    assert not shown(out, "ct-pager")


def test_many_pages_show_the_ends_and_the_pages_around_with_ellipses(tmp_path):
    out = run(tmp_path, me("manager"), search="?page=6", bd=many(256))
    assert ids_of(out) == list(range(225, 250))
    rng, btns, gaps = pager(out)
    assert rng == "126–150 of 256"
    assert [b[1] for b in btns] == ["Previous", "1", "5", "6", "7", "11", "Next"]
    assert [b[1] for b in btns if b[3]] == ["6"]
    assert gaps == ["…", "…"]
    assert re.findall(r'aria-label="(Page \d+)"', markup(out, "ct-pager")) == [
        "Page 1", "Page 5", "Page 6", "Page 7", "Page 11"]


def test_a_page_past_the_end_shows_the_last_page_and_says_so_in_the_address(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?page=9", bd=many(30))
    assert ids_of(out) == list(range(125, 130))
    assert pager(out)[0] == "26–30 of 30"
    assert out["addresses"][-1:] == ["/bd/contacts.html?page=2"]


@pytest.mark.parametrize("raw", ["0", "abc", "-1", "2.5"])
def test_a_page_that_is_not_a_page_number_is_the_first(tmp_path, raw):
    out = run(tmp_path, me("salesperson"), search="?page=" + raw, bd=many(30), name="raw")
    assert ids_of(out)[0] == 100
    assert out["addresses"][-1:] == ["/bd/contacts.html"], "page 1 leaves page= out of the address"


def test_page_1_in_the_address_is_dropped_from_it(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?page=1", bd=many(30))
    assert ids_of(out)[0] == 100
    assert out["addresses"][-1:] == ["/bd/contacts.html"]


@pytest.mark.parametrize("raw", ["abc", "0", "007", ""])
def test_a_page_that_is_not_a_page_number_leaves_the_address_keeping_the_other_keys(tmp_path, raw):
    out = run(tmp_path, me("salesperson"), search="?d=abc&page=" + raw, bd=many(30), name="raw-d")
    assert ids_of(out)[0] == 100
    assert out["addresses"][-1:] == ["/bd/contacts.html?d=abc"]


def test_a_page_in_the_address_that_is_shown_writes_nothing(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?page=2", bd=many(30))
    assert ids_of(out)[0] == 125
    assert out["addresses"] == [], "the address already says what is shown"


def test_next_shows_the_next_page_writes_it_in_the_address_focuses_its_first_row_and_says_which(tmp_path):
    out = run(tmp_path, me("salesperson"), bd=many(30), ids=["ct-a-bd-125", "ct-a-bd-100"],
              events=[{"id": "ct-pager", "type": "click", "attrs": {"data-page": "next"}, "wait": 80}])
    assert ids_of(out) == list(range(125, 130))
    assert pager(out)[0] == "26–30 of 30"
    assert out["addresses"][-1] == "/bd/contacts.html?page=2"
    assert out["focused"][-1] == "ct-a-bd-125"
    assert text(out, "bd-live") == "Page 2 of 2"


def test_previous_and_a_page_number_go_back_and_page_1_leaves_the_address_plain(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?page=3", bd=many(60), ids=["ct-a-bd-125", "ct-a-bd-100"],
              events=[{"id": "ct-pager", "type": "click", "attrs": {"data-page": "prev"}},
                      {"id": "ct-pager", "type": "click", "attrs": {"data-page": "1"}, "wait": 80}])
    assert ids_of(out)[0] == 100
    assert out["addresses"] == ["/bd/contacts.html?page=2", "/bd/contacts.html"]
    assert out["focused"][-2:] == ["ct-a-bd-125", "ct-a-bd-100"]
    assert text(out, "bd-live") == "Page 1 of 3"


def test_a_disabled_pager_button_does_nothing(tmp_path):
    out = run(tmp_path, me("salesperson"), bd=many(30),
              events=[{"id": "ct-pager", "type": "click", "attrs": {"data-page": "prev", "disabled": ""}}])
    assert ids_of(out)[0] == 100 and out["addresses"] == [] and out["focused"] == []


def test_switching_tab_goes_back_to_page_1(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?page=2", bd=many(30), maint=many(30, "maintenance", 300),
              events=[{"id": "ct-tabs", "type": "click", "attrs": {"data-tab": "maintenance"}}])
    assert rows(out)[0][0] == (300, "maintenance")
    assert out["addresses"][-1] == "/bd/contacts.html?tab=maintenance"


def test_the_maintenance_tab_is_paged_too_and_its_page_rides_with_the_tab(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?tab=maintenance&page=2", maint=many(27, "maintenance", 300),
              events=[{"id": "ct-pager", "type": "click", "attrs": {"data-page": "1"}},
                      {"id": "ct-pager", "type": "click", "attrs": {"data-page": "2"}}])
    assert rows(out)[0] == [(325, "maintenance"), (326, "maintenance")]
    assert out["addresses"][-2:] == ["/bd/contacts.html?tab=maintenance", "/bd/contacts.html?tab=maintenance&page=2"]


def hits_for(accts):
    return {"total": len(accts), "items": [{"tab": "bd", "account": {"id": a["id"], "name": a["name"]},
                                            "account_match": True, "people": []} for a in accts]}


def test_typing_a_search_goes_back_to_page_1_and_its_hits_are_paged(tmp_path):
    accts = many(40)
    out = run(tmp_path, me("salesperson"), search="?page=2", bd=accts, search_answer=hits_for(accts[:30]),
              events=[{"id": "ct-q", "type": "input", "value": "test", "wait": 400}])
    assert ids_of(out) == list(range(100, 125))
    assert pager(out)[0] == "1–25 of 30"
    assert out["addresses"][-1] == "/bd/contacts.html?q=test"


def test_a_search_in_the_address_keeps_its_page(tmp_path):
    accts = many(40)
    out = run(tmp_path, me("salesperson"), search="?q=test&page=2", bd=accts, search_answer=hits_for(accts[:30]))
    assert ids_of(out) == list(range(125, 130))
    assert pager(out)[0] == "26–30 of 30"
    assert out["addresses"][-1] == "/bd/contacts.html?q=test&page=2"


def test_a_filter_goes_back_to_page_1(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?page=2", bd=many(60),
              events=[{"id": "ct-chips", "type": "click", "attrs": {"data-chip": "mine"}}])
    assert ids_of(out)[0] == 100 and pager(out)[0] == "1–25 of 60"
    assert out["addresses"][-1] == "/bd/contacts.html"


def test_a_new_sort_goes_back_to_page_1(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?page=2", bd=many(60),
              events=[{"id": "ct-sort", "type": "change", "value": "people"}])
    assert ids_of(out)[0] == 100
    assert out["addresses"][-1] == "/bd/contacts.html"


def test_a_company_link_opens_the_page_that_holds_it(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?company=128", bd=many(30))
    assert ids_of(out) == list(range(125, 130))
    assert '<div class="ct-acct is-open" data-acct="128" data-tab="bd">' in markup(out, "ct-list")
    assert out["addresses"][-1:] == ["/bd/contacts.html?page=2"], "the page shown, and company= dropped"


def test_a_company_link_on_the_first_page_drops_company_from_the_address(tmp_path):
    out = run(tmp_path, me("salesperson"), search="?d=abc&company=17&tab=bd")
    assert '<div class="ct-acct is-open" data-acct="17" data-tab="maintenance">' in markup(out, "ct-list")
    assert out["addresses"][-1:] == ["/bd/contacts.html?d=abc&tab=maintenance"]


def test_a_page_change_keeps_the_other_keys_in_the_address(tmp_path):
    """The address can carry keys this page does not own (the tool's d=<draft id>); a page change keeps
    them as written and only rewrites its own (tab, q, filter, page, and the one-off company)."""
    out = run(tmp_path, me("salesperson"), search="?d=abc&page=2", bd=many(30),
              events=[{"id": "ct-pager", "type": "click", "attrs": {"data-page": "prev"}}])
    assert ids_of(out)[0] == 100
    assert out["addresses"][-1] == "/bd/contacts.html?d=abc"


def test_a_company_link_with_a_search_opens_the_search_page_that_holds_it(tmp_path):
    """?company= with ?q=: the page is the one of the search's hits that holds the company, not the
    one of the whole tab."""
    accts = many(60)
    out = run(tmp_path, me("salesperson"), search="?company=125&q=test", bd=accts,
              search_answer=hits_for(accts[20:60]))
    assert ids_of(out) == list(range(120, 145)), "account 125 is the 6th hit: page 1"
    assert '<div class="ct-acct is-open" data-acct="125" data-tab="bd">' in markup(out, "ct-list")
    assert out["addresses"][-1] == "/bd/contacts.html?q=test"
