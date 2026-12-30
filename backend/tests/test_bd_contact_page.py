"""One contact (/bd/contact.html) and Add a contact (/bd/add.html) (#808): how each page starts and what
it offers whom, in node, with the tool's shell stood in for.

Both pages read who this is from the one /api/bd/me answer the sidebar's BD group reads
(TWAuth.bdMe), and what the person may do from its `can`, never from a role name. The `can` maps
here are the real bd/auth.py can(), so the page and the server's map are tested together; what each
role should see is written out by hand:

  * a refused /api/bd/me: the server's own sentence and no data, no request;
  * the contact page, contact 21 (Dana Whitlow), whose history holds a call Avery logged (101), a
    call the phone system logged (104, nobody's) and an email Blair logged (105):
      salesperson Avery   Call, Log, a note; Edit on her own call only; no Delete
      assistant Casey     no Call; a note, Edit details and Archive; nothing to edit in History
      manager Devon       no Call, Log, note or Archive; "Edit follow-up cadence"; the priority score
      admin Emery         Edit and Delete on every entry; the priority score (can.pick_owner)
  * the company name links to its account on Contacts (?company=), and Back goes to Contacts unless the
    person came from This Week (#810: Contacts has moved; BD's own links come back);
    Back is to This Week only for a person who came from it;
  * Add a contact: a person whose can has no add_contact (the manager) is told so and gets no form;
    the others get the form, with Cancel going to /bd/;
  * every request is under /api/bd/, and every value goes in as text.

Executed by tests/js/bd/bd-page-harness.js. The pages used for real, in Chromium against the live
app, are tests/test_bd_e2e_contact.py.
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
          "admin": (5, "Emery Stoll")}


def page_scripts(page):
    srcs = re.findall(r'<script src="(/[^"]+)"', (FRONTEND / "bd" / page).read_text(encoding="utf-8"))
    return [s.lstrip("/") for s in srcs if s.startswith("/bd/")]


def me(role):
    uid, name = PEOPLE[role]
    return {"status": 200, "body": {"ok": True, "user": {"id": uid, "name": name, "role": role, "active": True,
                                                         "email": "%s@example.com" % name.lower().replace(" ", ".")},
                                    "can": bd_auth.can({"role": role}), "today": "2026-11-04",
                                    "timezone": "America/Chicago"}}


def run(tmp_path, page, ids, bd_me, search="", responses=None, name="s"):
    require_node()
    sc = {"scripts": ["js/crm-core.js"] + page_scripts(page), "token": "tok", "ready": True, "bdMe": bd_me,
          "now": MORNING, "ids": ids, "responses": responses or {}, "search": search,
          "pathname": "/bd/" + page}
    f = tmp_path / ("%s.json" % name)
    f.write_text(json.dumps(sc), encoding="utf-8")
    proc = run_node(HARNESS, FRONTEND, f)
    assert proc.returncode == 0, proc.stderr[-3000:]
    out = last_json_line(proc.stdout)
    assert out["threw"] is None, out["threw"]
    return out


def text(out, el):
    """What the element reads as, entities read (the harness keeps the text as the markup spells it)."""
    return htmlmod.unescape(out["els"][el]["text"])


def ok(body):
    return {"status": 200, "body": dict({"ok": True}, **body)}


# ── the contact page ────────────────────────────────────────────────────────────────────────────
def dana(name="Dana Whitlow"):
    return {"id": 21, "name": name, "title": "Project Manager", "company": {"id": 10, "name": "Prairie Ridge Builders LLC"},
            "city": "Overland Park", "email": "dana.whitlow@prairieridge.example.com", "phone": "913-555-0101",
            "phone_e164": "+19135550101", "category": "bd", "confirmed": True, "importance": 3,
            "owner": {"id": 1, "name": "Avery Quill"}, "co_owner": None, "industry": "General contractor",
            "lead_source": "Referral", "stage": "Bidding", "tags": [], "notes": None, "archived_at": None,
            "duplicate_of": None, "next_step": "Send the epoxy sample board", "next_step_date": "2026-11-06",
            "promised_date": "2026-11-05", "last_live_at": "2026-10-20T10:00:00-05:00", "next_due_date": "2026-11-20",
            "frequency_per_year": 12, "touches_this_year": 1, "cadence_status": "behind", "cadence": "monthly",
            "cadence_source": "global", "cadence_override": None, "cadence_override_until": None}


def entry(iid, kind, outcome, user, summary, at):
    return {"type": "interaction", "at": at, "interaction": {
        "id": iid, "contact_id": 21, "kind": kind, "direction": "out", "outcome": outcome,
        "counts_as_touch": outcome == "answered", "occurred_at": at, "duration_s": 420 if outcome == "answered" else 0,
        "summary": summary, "transcript": None, "recording_url": None, "provider": "manual", "external_id": None,
        "user": user}}


HISTORY = [
    entry(105, "email", None, {"id": 2, "name": "Blair Fenn"}, "Sent the coating options.", "2026-10-28T08:00:00-05:00"),
    entry(104, "call", "no_answer", None, "", "2026-10-25T12:00:00-05:00"),
    entry(101, "call", "answered", {"id": 1, "name": "Avery Quill"}, "Talked through the spring floor schedule.",
          "2026-10-20T10:00:00-05:00"),
]
TASK = {"id": 302, "status": "open", "kind": "followup", "score": 82, "reasons": ["Key account"]}
# Dana's company as the contact answer carries it (#1017): Avery owns the account, one person there.
ACCOUNT = {"id": 10, "name": "Prairie Ridge Builders LLC", "owner": {"id": 1, "name": "Avery Quill"}, "people": 1,
           "archived_at": None, "archived_by": None, "archive_reason": None}


def contact_responses(name="Dana Whitlow"):
    return {
        "GET /api/bd/contacts/21": ok({"contact": dana(name), "open_task": TASK, "pending_recommendation": None,
                                       "missed_call": None, "account": ACCOUNT}),
        "GET /api/bd/contacts/21/interactions": ok({"items": HISTORY}),
        "GET /api/bd/settings": ok({"settings": {"ai_enabled": False, "bd_cadence": "monthly"}}),
        "GET /api/bd/companies/10": ok({"company": {"id": 10, "name": "Prairie Ridge Builders LLC"}, "contacts": []}),
    }


def contact_page(tmp_path, role, search="?id=21", name=None, responses=None):
    out = run(tmp_path, "contact.html", ["cd-root"], me(role), search=search,
              responses=contact_responses() if responses is None else responses, name=name or role)
    return out, out["els"]["cd-root"]["html"]


def acts(html, act):
    return re.findall(r'data-act="%s" data-entry="(\d+)"' % act, html)


def test_the_contact_page_runs_the_bd_shell_then_the_call_sheet_then_the_page():
    assert page_scripts("contact.html") == ["bd/js/bd-api.js", "bd/js/bd-shared.js", "bd/js/bd-core.js",
                                            "bd/js/bd-countries.js", "bd/js/bd-call.js", "bd/js/bd-draft.js", "bd/js/bd-record.js",
                                            "bd/js/bd-whisper.js", "bd/js/bd-transcribe.js", "bd/js/bd-contact.js"]
    assert page_scripts("add.html") == ["bd/js/bd-api.js", "bd/js/bd-shared.js", "bd/js/bd-core.js",
                                        "bd/js/bd-countries.js", "bd/js/bd-add.js"]


def test_a_salesperson_calls_logs_notes_and_edits_only_her_own_entry(tmp_path):
    out, html = contact_page(tmp_path, "salesperson")
    assert 'data-act="call"' in html and 'href="tel:+19135550101"' in html
    assert 'data-act="log-menu"' in html and 'id="cd-note"' in html and 'data-act="archive"' in html
    assert acts(html, "entry-edit") == ["101"], "her own call only: not Blair's email, not the phone system's call"
    assert acts(html, "entry-delete") == []
    assert "Priority 82" not in html, "the score is the manager's"


def test_an_assistant_adds_a_note_but_has_no_way_to_log_a_call(tmp_path):
    out, html = contact_page(tmp_path, "assistant")
    assert 'data-act="call"' not in html, "no Call button"
    assert 'id="cd-note"' in html, "the note box"
    assert 'data-act="edit"' in html and "Edit details" in html
    assert 'data-act="archive"' not in html, "Archive company is the account owner's or a BD admin's (#1017)"
    assert acts(html, "entry-edit") == [] and acts(html, "entry-delete") == []
    assert "log-sent" not in html


def test_a_manager_reads_and_changes_only_the_cadence(tmp_path):
    out, html = contact_page(tmp_path, "manager")
    for hook in ('data-act="call"', 'data-act="log-menu"', 'id="cd-note"', 'data-act="archive"',
                 'data-act="step-change"', 'data-act="confirm-toggle"', "Edit details"):
        assert hook not in html, hook
    assert "Edit follow-up cadence" in html
    assert "Priority 82 this week" in html
    assert acts(html, "entry-edit") == [] and acts(html, "entry-delete") == []


def test_a_bd_admin_edits_and_deletes_any_entry(tmp_path):
    out, html = contact_page(tmp_path, "admin")
    assert sorted(acts(html, "entry-edit")) == ["101", "104", "105"]
    assert sorted(acts(html, "entry-delete")) == ["101", "104", "105"]
    assert 'aria-label="Delete: Call, Tue, Oct 20, 7 min"' in html, "each button names its entry"


@pytest.mark.parametrize("role, shown", [("salesperson", False), ("assistant", False), ("manager", True),
                                         ("admin", True)])
def test_the_priority_score_shows_to_whoever_may_pick_a_week_as_on_this_week(tmp_path, role, shown):
    """The score is This Week's (can.pick_owner, bd-week.js): the manager and a BD admin see it, the
    salesperson and the assistant do not. Not worked out from edit_contact or a role name."""
    out, html = contact_page(tmp_path, role)
    assert ("Priority 82 this week" in html) is shown, role


def test_the_company_opens_its_account_on_contacts_and_back_goes_to_contacts(tmp_path):
    """#810: Contacts has moved, so BD's links come back: the company opens its account there
    (/bd/contacts.html?company=10) and Back, for a person who did not come from This Week, is Contacts."""
    out, html = contact_page(tmp_path, "salesperson")
    assert re.search(r'<a class="cd-company" href="/bd/contacts\.html\?company=10">Prairie Ridge Builders LLC</a>', html), \
        html[:600]
    links = re.findall(r'href="([^"]+)"', html)
    assert links and all(h.startswith(("tel:", "https://mail.google.com/mail/?", "sms:", "/bd/")) for h in links), links
    assert re.search(r'<a class="back-link cd-back" href="/bd/contacts\.html">.*Contacts</a>', html), html[:400]


def test_a_maintenance_contacts_company_opens_its_account_on_the_maintenance_tab(tmp_path):
    """A company can be on both tabs (one person made maintenance on her own), so a maintenance
    person's company link names the Maintenance tab, where she is listed."""
    res = contact_responses()
    res["GET /api/bd/contacts/21"]["body"]["contact"]["category"] = "maintenance"
    out, html = contact_page(tmp_path, "salesperson", responses=res, name="maint")
    assert re.search(r'<a class="cd-company" href="/bd/contacts\.html\?company=10&amp;tab=maintenance">'
                     r'Prairie Ridge Builders LLC</a>', html), html[:600]


def test_from_this_week_back_goes_to_this_week(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", search="?id=21&from=week", name="from-week")
    assert re.search(r'<a class="back-link cd-back" href="/bd/">.*This Week</a>', html), html[:400]
    out, html = contact_page(tmp_path, "assistant", search="?id=21&from=week", name="assistant-from-week")
    assert re.search(r'<a class="back-link cd-back" href="/bd/contacts\.html">.*Contacts</a>', html), \
        "no This Week for a role without one: her Back is Contacts, her BD home"


def test_every_request_is_under_api_bd(tmp_path):
    out, _html = contact_page(tmp_path, "salesperson")
    urls = sorted({f["url"].split("?")[0] for f in out["fetches"]})
    # me/recorder: the Call recorder's warning; gmail: whether Draft follow-up email is on (can.send only)
    assert urls == ["/api/bd/companies/10", "/api/bd/contacts/21", "/api/bd/contacts/21/interactions",
                    "/api/bd/gmail", "/api/bd/me/recorder", "/api/bd/settings"], urls
    assert ("GET", "/api/bd/me") not in [(f["method"], f["url"]) for f in out["fetches"]]
    assert [f["url"] for f in out["fetches"]].count("/api/bd/gmail") == 1, "the status is read once"


def test_a_refused_bd_login_sees_the_sentence_and_no_data(tmp_path):
    refused = {"status": 403, "body": {"ok": False, "error": "forbidden",
                                       "message": "You don't have a BD role. Ask a BD admin to add you."}}
    out = run(tmp_path, "contact.html", ["cd-root"], refused, search="?id=21", responses=contact_responses())
    assert "You don't have a BD role. Ask a BD admin to add you." in text(out, "cd-root")
    assert out["fetches"] == []


def test_a_contact_id_that_is_not_a_number_is_not_found_without_a_request(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", search="?id=21x", name="bad-id")
    assert "That contact isn" in text(out, "cd-root")
    # BD's "Back to Contacts" again (#810; #808 sent it to /bd/ while Contacts had not moved)
    assert '<a class="btn btn-primary" href="/bd/contacts.html">Back to Contacts</a>' in html
    assert [f for f in out["fetches"] if "/contacts/" in f["url"]] == []


def test_values_go_in_as_text(tmp_path):
    hostile = "<img src=x onerror=alert(1)>"
    out, html = contact_page(tmp_path, "admin", responses=contact_responses(hostile), name="hostile")
    assert "<img" not in html and "&lt;img" in html


def test_an_email_link_carries_the_address_and_nothing_after_it(tmp_path):
    """The server only length-checks an email, so one stored with a query (through the API or an
    import) must not open Gmail with a hidden copy or a written body: both Email links stop at the
    address. Both open a Gmail new-email window in a new tab (Hanz, 2026-12-09: "we all use google
    workspace"), not a mailto: link, which opened whatever mail app the computer had (Outlook)."""
    responses = contact_responses()
    c = responses["GET /api/bd/contacts/21"]["body"]["contact"]
    c["email"] = "dana.whitlow@prairieridge.example.com?bcc=someone@other.example.com&body=Hi"
    out, html = contact_page(tmp_path, "salesperson", responses=responses)
    mails = [h.replace("&amp;", "&") for h in re.findall(r'href="(https://mail\.google\.com/[^"]*)"', html)]
    assert len(mails) == 2 and len(set(mails)) == 1, mails
    assert mails[0].startswith("https://mail.google.com/mail/?view=cm&fs=1&to=dana.whitlow%40prairieridge.example.com"), mails
    assert "bcc" not in mails[0] and "body" not in mails[0], mails
    assert len(re.findall(r'href="https://mail\.google\.com/[^"]*" target="_blank" rel="noopener noreferrer"', html)) == 2
    # Both are the page's to take with Gmail connected (a blank draft in the person's own Gmail, Hanz
    # 2026-12-09): the header's envelope, which also asks "Did you send something?", and the Details one.
    acts = re.findall(r'data-act="(mail-[a-z]+)" href="https://mail\.google\.com/', html)
    assert sorted(acts) == ["mail-detail", "mail-out"], acts


def test_the_header_has_no_possible_duplicate_or_needs_confirming_pill(tmp_path):
    """Hanz, 2026-12-02: neither badge on the contact page. Dana is made a flagged, unconfirmed, ordinary
    contact: her header has no status pill. The "Possible duplicate of ..." notice stays (it carries
    the link to the other person and Not a duplicate), and so does the Still the right person? switch."""
    responses = contact_responses()
    c = responses["GET /api/bd/contacts/21"]["body"]["contact"]
    c.update(importance=1, confirmed=False,
             duplicate_of={"contact_id": 27, "name": "Lena Ortiz", "reason": "Same phone"})
    out, html = contact_page(tmp_path, "assistant", responses=responses)
    head = html[html.index('<header class="cd-head">'):html.index("</header>")]
    assert "Possible duplicate" not in head and "Needs confirming" not in head
    assert "pill-warn" not in head
    assert "Possible duplicate of Lena Ortiz (Same phone)." in htmlmod.unescape(re.sub(r"<[^>]+>", "", html))
    assert 'data-act="dup-clear"' in html and 'data-act="confirm-toggle"' in html


# ── Draft follow-up email (Gmail follow-up drafts) ──────────────────────────────────────────────────
GMAIL_ON = {"available": True, "connected": True, "email": "avery.quill@example.com",
            "connected_at": "2026-11-04T09:00:00-06:00", "message": None}
GMAIL_OFF = {"available": False, "connected": False, "email": None, "connected_at": None,
             "message": "Gmail drafts are not set up on this server yet."}
GMAIL_NOT_YET = {"available": True, "connected": False, "email": None, "connected_at": None,
                 "message": "Connect your Gmail first, so the CRM can save drafts there."}


def gmail_responses(status=GMAIL_ON, contact=None, history=None):
    res = contact_responses()
    res["GET /api/bd/gmail"] = ok({"gmail": status})
    if contact:
        res["GET /api/bd/contacts/21"]["body"]["contact"].update(contact)
    if history is not None:
        res["GET /api/bd/contacts/21/interactions"] = ok({"items": history})
    return res


def draft_buttons(html):
    """{call id: the button's opening tag} for every Draft follow-up email button."""
    return {m.group(1): m.group(0)
            for m in re.finditer(r'<button[^>]*?data-act="gmail-draft" data-entry="(\d+)"[^>]*>', html)}


def test_a_logged_call_with_words_has_draft_follow_up_email_and_nothing_else_does(tmp_path):
    """Avery's answered call (101) has words; the phone system's missed call (104) has none, and an email
    (105) is not a call: only 101 gets the button, and it is on."""
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses())
    got = draft_buttons(html)
    assert list(got) == ["101"], got
    assert "disabled" not in got["101"]
    assert 'aria-label="Draft follow-up email: Call, Tue, Oct 20, 7 min"' in got["101"]
    assert "Draft follow-up email</button>" in html


@pytest.mark.parametrize("role, shown", [("salesperson", True), ("admin", True), ("assistant", False),
                                         ("manager", False)])
def test_only_a_person_who_calls_drafts_a_follow_up_email(tmp_path, role, shown):
    """can.send (the salesperson and the admins), never a role name. The others never even ask for the
    Gmail status."""
    out, html = contact_page(tmp_path, role, responses=gmail_responses(), name="gd-" + role)
    assert bool(draft_buttons(html)) is shown, role
    assert ("/api/bd/gmail" in [f["url"] for f in out["fetches"]]) is shown


def test_a_contact_with_no_email_has_the_button_off_with_the_reason(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(contact={"email": None}), name="gd-noemail")
    tag = draft_buttons(html)["101"]
    assert " disabled" in tag and 'aria-describedby="cd-gd-why-101"' in tag
    assert '<span class="cd-tl-why" id="cd-gd-why-101">Add an email address for Dana in Details first.</span>' in html


def test_with_gmail_drafts_not_set_up_the_button_is_off_with_the_servers_words(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(GMAIL_OFF), name="gd-off")
    tag = draft_buttons(html)["101"]
    assert " disabled" in tag
    assert ">Gmail drafts are not set up on this server yet.</span>" in html


def test_gmail_not_connected_yet_leaves_the_button_on_so_it_can_offer_connect(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(GMAIL_NOT_YET), name="gd-notyet")
    assert "disabled" not in draft_buttons(html)["101"]
    assert "cd-tl-why" not in html


def test_a_gmail_status_that_did_not_load_leaves_the_button_on_for_the_server_to_answer(tmp_path):
    res = contact_responses()
    res["GET /api/bd/gmail"] = {"status": 500, "body": {"ok": False, "error": "server", "message": "Down."}}
    out, html = contact_page(tmp_path, "salesperson", responses=res, name="gd-500")
    assert "disabled" not in draft_buttons(html)["101"]


def test_an_archived_contact_has_no_draft_follow_up_email(tmp_path):
    out, html = contact_page(tmp_path, "salesperson",
                             responses=gmail_responses(contact={"archived_at": "2026-11-03T10:00:00-06:00"}), name="gd-arch")
    assert draft_buttons(html) == {}


def archived_responses():
    """Dana's company archived by Avery, with a reason that carries markup (#1017)."""
    res = contact_responses()
    body = res["GET /api/bd/contacts/21"]["body"]
    body["contact"] = dict(body["contact"], archived_at="2026-11-03T10:00:00-06:00")
    body["account"] = dict(ACCOUNT, archived_at="2026-11-03T10:00:00-06:00", archived_by={"id": 1, "name": "Avery Quill"},
                           archive_reason="Closed <b>for</b> winter")
    return res


@pytest.mark.parametrize("role, restore", [("salesperson", True), ("admin", True), ("manager", False),
                                           ("assistant", False)])
def test_an_archived_account_shows_its_notice_with_restore_for_the_owner_and_an_admin(tmp_path, role, restore):
    out, html = contact_page(tmp_path, role, responses=archived_responses(), name="arch-" + role)
    assert 'id="cd-archived"' in html
    assert ("Prairie Ridge Builders LLC is archived, by Avery Quill on Nov 3, 2026. Why: Closed &lt;b&gt;for&lt;/b&gt; "
            "winter.") in html, "who, when and why, every value escaped"
    assert ('data-act="restore"' in html) is restore
    for gone in ('data-act="archive"', 'data-act="done"', 'data-act="record"', 'data-act="gmail-draft"'):
        assert gone not in html, gone


def test_an_archived_account_offers_no_way_to_email_its_people(tmp_path):
    """#1019: no email is written To anyone at a sleeping company, so the page offers none. The header's
    envelope is gone and Details' email is text, as for an Unconfirmed email; with Gmail connected both
    would only meet "Restore <Company> first." (the server refuses the blank draft)."""
    out, html = contact_page(tmp_path, "salesperson", responses=archived_responses(), name="arch-mail")
    assert "mail.google.com" not in html
    assert 'data-act="mail-out"' not in html and 'data-act="mail-detail"' not in html
    assert "dana.whitlow@prairieridge.example.com" in html, "the address is still shown, as text"


def test_a_voicemail_has_no_draft_follow_up_email_and_a_recorded_call_waiting_on_its_summary_says_why(tmp_path):
    """A recorded call whose call summary (#848) has not come yet shows the button off, with the reason,
    so nobody hunts for it; a voicemail and a plain call with no words show nothing."""
    vm = entry(106, "voicemail", None, {"id": 1, "name": "Avery Quill"}, "Left a message about the sample board.",
               "2026-11-02T10:00:00-06:00")
    rec = entry(107, "call", None, {"id": 1, "name": "Avery Quill"}, "", "2026-11-03T10:00:00-06:00")
    rec["interaction"]["recording"] = {"url": "/api/bd/interactions/107/recording"}
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(history=HISTORY + [vm, rec]), name="gd-kinds")
    got = draft_buttons(html)
    assert sorted(got) == ["101", "107"], got
    assert "disabled" not in got["101"]
    assert " disabled" in got["107"] and 'aria-describedby="cd-gd-why-107"' in got["107"]
    assert ('<span class="cd-tl-why" id="cd-gd-why-107">No summary on this call yet, so there is nothing to write '
            "the email from.</span>") in html


def test_the_history_says_email_drafted_quietly_with_who(tmp_path):
    """The save's history line is an event (never an interaction): "Email drafted", the day and who, no
    Live talk pill."""
    drafted = {"type": "event", "at": "2026-11-04T09:15:00-06:00",
               "event": {"action": "email_drafted", "detail": None, "by": {"id": 1, "name": "Avery Quill"}}}
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(history=[drafted] + HISTORY), name="gd-hist")
    start = html.rindex("<li", 0, html.index('data-row="0"'))
    first_row = html[start:html.index('data-row="1"')]
    assert "is-event" in first_row
    assert "Email drafted" in first_row and "Today" in first_row
    assert "Avery Quill drafted a follow-up email in Gmail." in htmlmod.unescape(first_row)
    assert "Live talk" not in first_row and "gmail-draft" not in first_row


# ── Draft email in the header (the contact, not one call) ───────────────────────────────────────────
def head_of(html):
    return html[html.index('<header class="cd-head">'):html.index("</header>")]


def header_draft(html):
    """The header's Draft email button's opening tag, or None."""
    m = re.search(r'<button[^>]*?data-act="gmail-draft" data-entry="contact"[^>]*>', head_of(html))
    return m.group(0) if m else None


def test_the_header_has_draft_email_beside_the_log_button(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(), name="hd-on")
    tag = header_draft(html)
    assert tag and "disabled" not in tag, head_of(html)
    assert 'aria-label="Draft email to Dana Whitlow"' in tag
    head = head_of(html)
    assert "<span>Draft email</span></button>" in head
    assert head.index('data-act="log-menu"') < head.index('data-entry="contact"') < head.index('data-act="mail-out"')
    assert "cd-head-why" not in head
    assert list(draft_buttons(html)) == ["101"], "the call's own button stays"


def test_the_header_draft_is_there_with_no_call_to_write_from(tmp_path):
    """No logged call with a summary: the button is still on (Claude writes a check-in)."""
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(history=[]), name="hd-nocall")
    assert "disabled" not in header_draft(html)


@pytest.mark.parametrize("role, shown", [("salesperson", True), ("admin", True), ("assistant", False),
                                         ("manager", False)])
def test_only_a_person_who_calls_has_the_header_draft(tmp_path, role, shown):
    out, html = contact_page(tmp_path, role, responses=gmail_responses(), name="hd-" + role)
    assert (header_draft(html) is not None) is shown, role


def test_the_header_draft_is_off_with_the_reason_for_a_contact_with_no_email(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(contact={"email": None}), name="hd-noemail")
    tag = header_draft(html)
    assert " disabled" in tag and 'aria-describedby="cd-gd-why-contact"' in tag
    assert '<span class="cd-head-why" id="cd-gd-why-contact">Add an email address for Dana in Details first.</span>' \
        in head_of(html)


def test_the_header_draft_is_off_with_the_servers_words_when_gmail_is_not_set_up(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(GMAIL_OFF), name="hd-off")
    assert " disabled" in header_draft(html)
    assert '<span class="cd-head-why" id="cd-gd-why-contact">Gmail drafts are not set up on this server yet.</span>' \
        in head_of(html)


def actions_of(html):
    head = head_of(html)
    return head[head.index('<div class="cd-head-actions">'):]


@pytest.mark.parametrize("contact, links", [({}, ["mail-out", "sms-out"]), ({"email": None}, ["sms-out"])],
                         ids=["gmail_off", "no_email"])
def test_the_reason_the_header_draft_is_off_wraps_under_the_whole_row(tmp_path, contact, links):
    """The reason is the last thing in the action row, after the Email and Text links, so it wraps under
    every action instead of leaving the icon links alone on a line of their own."""
    out, html = contact_page(tmp_path, "salesperson", name="hd-why-" + "-".join(links),
                             responses=gmail_responses(GMAIL_OFF if not contact else GMAIL_ON, contact=contact))
    row = actions_of(html)
    why = row.index('class="cd-head-why"')
    assert row.index('data-entry="contact"') < why
    for link in links:
        assert row.index('data-act="%s"' % link) < why, link
    assert re.search(r'<span class="cd-head-why"[^>]*>[^<]*</span></div>$', row), row


def test_the_header_draft_stays_on_when_gmail_is_not_connected_yet(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", responses=gmail_responses(GMAIL_NOT_YET), name="hd-notyet")
    assert "disabled" not in header_draft(html) and "cd-head-why" not in head_of(html)


def test_an_archived_contact_has_no_header_draft(tmp_path):
    out, html = contact_page(tmp_path, "salesperson",
                             responses=gmail_responses(contact={"archived_at": "2026-11-03T10:00:00-06:00"}), name="hd-arch")
    assert header_draft(html) is None


# ── Find email: no button, no search line, no Search again (#1103, spec #1102) ───────────────────────
FIND_ON = {"run": None, "open": False, "searched_on": None, "details": []}
FIND_OPEN = dict(FIND_ON, run={"id": 9, "state": "queued", "failure": None}, open=True)
FIND_FAILED = dict(FIND_ON, run={"id": 9, "state": "failed", "failure": "The search took too long."},
                   searched_on=None)
FIND_DONE = dict(FIND_ON, run={"id": 9, "state": "done", "failure": None}, searched_on="2026-07-01",
                 details=[{"id": 1, "run_id": 9, "kind": "email", "value": "dana@example.com", "source_url": None,
                           "found": False, "reason": "", "status": "shown", "created_at": "2026-07-01T10:00:00-05:00",
                           "unconfirmed": False}])
# An old server's answer still carrying the mark: the page shows nothing of it.
FIND_OLD = dict(FIND_DONE, older_than_90_days=True)
NO_FIND = ('data-act="find-email"', "cd-find-btn", "cd-find-say", "cd-find-again", "Search again", "Searching",
           "Find email", "Find phone", "older than 90 days", "cd-find-old", "cd-find-wait", "find-see")


def find_responses(find, contact=None, status=GMAIL_ON):
    res = gmail_responses(status, contact=contact)
    res["GET /api/bd/contacts/21"]["body"]["find_email"] = find
    return res


def details_of(html):
    return html[html.index('<section id="cd-details"'):html.index("</section>", html.index('<section id="cd-details"'))]


@pytest.mark.parametrize("role", ["salesperson", "assistant", "admin", "manager"])
@pytest.mark.parametrize("find", [FIND_ON, FIND_OPEN, FIND_FAILED, FIND_OLD], ids=["none-yet", "open", "failed", "old"])
@pytest.mark.parametrize("missing", [{"email": None}, {"phone": None, "phone_e164": None},
                                     {"email": None, "phone": None, "phone_e164": None, "category": "maintenance"}],
                         ids=["email", "phone", "both-maintenance"])
def test_no_find_button_no_search_line_and_no_search_again_for_any_role(tmp_path, role, find, missing):
    out, html = contact_page(tmp_path, role, responses=find_responses(find, missing),
                             name="nf-%s-%s-%d" % (role, find["run"] and find["run"]["state"], len(missing)))
    for words in NO_FIND:
        assert words not in html, words


def test_details_show_none_and_nothing_else_beside_a_missing_email(tmp_path):
    for i, find in enumerate((FIND_ON, FIND_OPEN)):
        out, html = contact_page(tmp_path, "salesperson", responses=find_responses(find, {"email": None}), name="hf-dt%d" % i)
        det = details_of(html)
        assert '<dt>Email</dt><dd><span class="cd-none-val">None</span></dd>' in det
        assert "Searching" not in det and "cd-find-busy" not in det
        assert 'id="cd-find"' not in det, "an open search with nothing found yet shows no box"


@pytest.mark.parametrize("find", [FIND_ON, FIND_OPEN, FIND_DONE, None], ids=["none-yet", "open", "results", "off"])
def test_with_no_email_the_draft_reason_never_mentions_find(tmp_path, find):
    out, html = contact_page(tmp_path, "salesperson", responses=find_responses(find, {"email": None}),
                             name="hf-why-%s" % (find and find["run"] and find["run"]["state"]))
    assert '<span class="cd-head-why" id="cd-gd-why-contact">Add an email address for Dana in Details first.</span>' \
        in head_of(html)
    assert "Find" not in htmlmod.unescape(head_of(html))


def test_the_found_box_is_a_named_group_under_email_with_its_searched_on_date_and_no_old_mark(tmp_path):
    out, html = contact_page(tmp_path, "salesperson", responses=find_responses(FIND_OLD, {"email": None}), name="hf-box")
    det = details_of(html)
    assert '<div id="cd-find" class="cd-find" role="group" aria-labelledby="cd-find-h">' in det
    assert det.index("<dt>Email</dt>") < det.index('id="cd-find"')
    assert '<div class="cd-find-foot"><p class="cd-find-when">Searched on Jul 1</p></div>' in det
    assert 'data-act="find-use"' in det and 'data-act="find-not-them"' in det


FIND_NOTHING = dict(FIND_ON, run={"id": 9, "state": "done", "failure": None}, searched_on="2026-11-04")
NOTHING_YET = "Nothing found yet. "
AGAIN = NOTHING_YET + "The nightly search looks again after "
LATER = "The nightly search looks again after "
SOON = "The nightly search looks again on one of the coming nights."


@pytest.mark.parametrize("email, phone, nothing, lines", [
    ("2027-02-02", None, (True, False), [AGAIN + "Feb 2, 2027."]),
    (None, "2026-12-30", (False, True), [AGAIN + "Dec 30."]),
    ("2027-02-02", "2027-02-02", (True, True), [AGAIN + "Feb 2, 2027."]),   # one line for one date
    ("2027-01-18", "2026-12-30", (True, True), ["Email: " + AGAIN + "Jan 18, 2027.", "Phone: " + AGAIN + "Dec 30."]),
    (None, None, (False, False), []),
    # Failed tries alone, or a found value a person cleared: a date, but nothing says nothing was found.
    ("2027-02-02", None, (False, False), [LATER + "Feb 2, 2027."]),
    ("2027-02-02", "2027-02-02", (True, False), ["Email: " + AGAIN + "Feb 2, 2027.", "Phone: " + LATER + "Feb 2, 2027."]),
    # The date has passed while the contact waits its turn (the page's today is Nov 4); today itself still reads.
    ("2026-11-03", None, (True, False), [NOTHING_YET + SOON]),
    ("2026-11-04", None, (True, False), [AGAIN + "Nov 4."]),
    ("2026-11-03", "2026-10-01", (True, True), [NOTHING_YET + SOON]),         # the same words: one line
    ("2026-11-03", "2026-10-01", (True, False), ["Email: " + NOTHING_YET + SOON, "Phone: " + SOON]),
], ids=["email", "phone", "same-date", "two-dates", "none", "not-nothing", "same-date-mixed", "passed", "today",
        "both-passed", "both-passed-mixed"])
def test_the_foot_says_when_the_nightly_search_looks_again(tmp_path, email, phone, nothing, lines):
    """#1105: FindEmail's looks_again_email / _phone and nothing_found_email / _phone, under "Searched on", in the
    foot's own small words: one line when both fields would read the same, else one line each."""
    find = dict(FIND_NOTHING, looks_again_email=email, looks_again_phone=phone, nothing_found_email=nothing[0],
                nothing_found_phone=nothing[1])
    out, html = contact_page(tmp_path, "salesperson", responses=find_responses(find, {"email": None}),
                             name="hf-again-%s-%s-%s-%s" % (email, phone, nothing[0], nothing[1]))
    det = details_of(html)
    foot = det[det.index('<div class="cd-find-foot">'):]
    got = re.findall(r'<p class="cd-find-when cd-find-next">([^<]*)</p>', foot)
    assert got == lines
    assert '<p class="cd-find-when">Searched on Nov 4</p>' in foot


def test_a_bd_manager_reads_the_box_with_no_buttons(tmp_path):
    out, html = contact_page(tmp_path, "manager", responses=find_responses(FIND_DONE, {"email": None}), name="hf-mgr")
    det = details_of(html)
    assert 'id="cd-find"' in det and det.count('class="cd-find-item"') == 1
    box = det[det.index('id="cd-find"'):det.index('<dl class="cd-kv">', det.index('id="cd-find"'))]
    assert "cd-find-foot" in box and "<button" not in box


# ── Add a contact ───────────────────────────────────────────────────────────────────────────────
ADD_IDS = ["add-root", "add-form", "add-company", "add-company-list", "add-company-check", "add-phone", "add-email",
           "add-pills", "add-confirm", "add-name"]


def add_responses():
    users = [{"id": 1, "name": "Avery Quill", "role": "salesperson"}, {"id": 2, "name": "Blair Fenn", "role": "salesperson"},
             {"id": 3, "name": "Casey Moret", "role": "assistant"}]
    return {"GET /api/bd/settings": ok({"settings": {"bd_cadence": "quarterly"}}),
            "GET /api/bd/users": ok({"total": 3, "items": users})}


def test_a_manager_is_told_adding_is_not_part_of_the_role_and_gets_no_form(tmp_path):
    out = run(tmp_path, "add.html", ADD_IDS, me("manager"), responses=add_responses(), name="add-manager")
    root = out["els"]["add-root"]
    assert "Adding contacts isn't part of your BD role." in text(out, "add-root")
    assert 'id="add-form"' not in root["html"]
    assert out["fetches"] == []


def test_a_refused_bd_login_gets_the_sentence_on_add(tmp_path):
    refused = {"status": 503, "body": {"ok": False, "error": "unavailable", "message": "The BD CRM is not turned on."}}
    out = run(tmp_path, "add.html", ADD_IDS, refused, responses=add_responses(), name="add-refused")
    assert "The BD CRM is not turned on." in text(out, "add-root")
    assert out["fetches"] == []


def test_the_assistant_and_the_salesperson_get_the_form(tmp_path):
    for role in ("assistant", "salesperson"):
        out = run(tmp_path, "add.html", ADD_IDS, me(role), responses=add_responses(), name="add-" + role)
        html = out["els"]["add-root"]["html"]
        assert 'id="add-form"' in html, role
        assert sorted({f["url"].split("?")[0] for f in out["fetches"]}) == ["/api/bd/settings", "/api/bd/users"]
        # #810: BD's own links come back now that Contacts has moved: "Contacts" above, Cancel to it.
        assert '<a class="btn btn-tertiary" href="/bd/contacts.html">Cancel</a>' in html
        assert '<a class="back-link add-back" href="/bd/contacts.html">' in html and "<span>Contacts</span></a>" in html, \
            html[:300]
    # The owner list starts on the salesperson adding (Blair, the second listed), not on the first one.
    blair = me("salesperson")
    blair["body"]["user"].update({"id": 2, "name": "Blair Fenn"})
    out = run(tmp_path, "add.html", ADD_IDS, blair, responses=add_responses(), name="add-owner")
    html = out["els"]["add-root"]["html"]
    assert '<option value="2" selected>Blair Fenn</option>' in html
    out = run(tmp_path, "add.html", ADD_IDS, me("assistant"), responses=add_responses(), name="add-owner-2")
    assert '<option value="1" selected>Avery Quill</option>' in out["els"]["add-root"]["html"], \
        "an assistant starts on the first salesperson"


# ── an entry of someone else at the account (#1174, spec #1140) ─────────────────────────────────
LENA = {"id": 27, "name": "Lena Ortiz", "company": {"id": 10, "name": "Prairie Ridge Builders LLC"}}


def someone_elses_history():
    """Lena's entries on Dana's page: an email, a text she sent, and a Recorded call waiting for its
    check with a held step and no transcript yet."""
    avery = {"id": 1, "name": "Avery Quill"}
    mail = entry(201, "email", None, avery, "Sent the options.", "2026-11-03T09:00:00-06:00")
    sms = entry(202, "sms", None, avery, "Running late.", "2026-11-02T09:00:00-06:00")
    sms["interaction"]["direction"] = "in"
    call = entry(203, "call", "answered", avery, "Wants a quote.", "2026-11-01T09:00:00-06:00")
    call["interaction"]["recording"] = {"url": "/api/bd/interactions/203/recording"}
    call["interaction"]["check"] = {
        "state": "waiting", "can_check": True, "can_redo": False, "redoing": False, "edited": None,
        "held_step": {"id": 9, "action": "Call back", "due_date": "2026-11-10", "promised": True, "reason": None}}
    items = [mail, sms, call]
    for it in items:
        it["interaction"].update(contact_id=LENA["id"], contact=LENA)
    return items


def lena_page(tmp_path, name, events=()):
    require_node()
    res = contact_responses()
    res["GET /api/bd/contacts/21/interactions"] = ok({"items": someone_elses_history() + HISTORY})
    spy = "../backend/tests/js/bd/bd-contact-spy.js"
    sc = {"scripts": ["js/crm-core.js"] + page_scripts("contact.html") + [spy], "token": "tok", "ready": True,
          "bdMe": me("admin"), "now": MORNING, "ids": ["cd-root", "spy", "editor"], "responses": res,
          "search": "?id=21", "pathname": "/bd/contact.html",
          "inside": {"data-check-step-editor": "editor"},
          "events": [{"id": "cd-root", "type": "click", "attrs": a} for a in events]}
    f = tmp_path / ("%s.json" % name)
    f.write_text(json.dumps(sc), encoding="utf-8")
    proc = run_node(HARNESS, FRONTEND, f)
    assert proc.returncode == 0, proc.stderr[-3000:]
    out = last_json_line(proc.stdout)
    assert out["threw"] is None, out["threw"]
    said = json.loads(htmlmod.unescape(out["els"]["spy"]["text"]) or "[]")
    return htmlmod.unescape(out["els"]["cd-root"]["html"]), said


def test_an_email_or_text_names_the_entrys_own_person(tmp_path):
    html, _said = lena_page(tmp_path, "lena-words")
    rows = {i: row for row, i in re.findall(r'(<li class="tl-item[^>]*?data-interaction="(\d+)".*?</li>)', html)}
    assert "Email to Lena" in rows["201"] and "Dana" not in rows["201"]
    assert "Text from Lena" in rows["202"] and "Dana" not in rows["202"]
    assert "Email to Dana" in rows["105"], "the page person's own email, as before"


def test_the_delete_confirm_names_the_entrys_own_person(tmp_path):
    _html, said = lena_page(tmp_path, "lena-delete", [{"data-act": "entry-delete", "data-entry": "201"},
                                                      {"data-act": "entry-delete", "data-entry": "101"}])
    assert [s["dialog"] for s in said] == [
        "It comes off Lena's history for good. This can't be undone.",
        "It comes off Dana's history for good. This can't be undone."]


def test_the_held_step_editor_names_the_entrys_own_person(tmp_path):
    _html, said = lena_page(tmp_path, "lena-held",
                            [{"data-act": "check-edit", "data-entry": "203", "data-part": "step"}])
    assert said == [{"editor": "Lena asked for this date"}]


def test_make_transcript_takes_the_voice_name_of_the_entrys_own_person(tmp_path):
    _html, said = lena_page(tmp_path, "lena-tx", [{"data-act": "make-transcript", "data-entry": "203"}])
    assert said == [{"transcribe": "Lena Ortiz"}]


def test_draft_follow_up_email_shows_only_on_the_page_persons_own_call(tmp_path):
    html, _said = lena_page(tmp_path, "lena-draft")
    assert 'data-interaction="203"' in html
    assert list(draft_buttons(html)) == ["101"], "Lena's call with words has none; Dana's own keeps it"
