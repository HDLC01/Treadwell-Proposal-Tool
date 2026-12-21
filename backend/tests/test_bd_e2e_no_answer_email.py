"""The No-answer email on This Week (#990, BD auto email 2/7), in a real Chromium against the live app on the
fixture seed (Avery Quill's week, business day Wed 2026-11-04; release day pinned to Tue 2026-11-03,
after the seed's voicemail 102 to Dana, so the miss logged here is the try that reaches the count).

What is proven here, on the real server's counting (the entry POST answers `no_answer_email`, the week
reads it again):

  * a call nobody answered at a BD account (Dana Whitlow, Prairie Ridge, row 302) hides the call box's own
    "Send a follow-up?" card, and the draft pop-up opens by itself, already written, only once the call box
    has closed: the No-answer email To Dana, From Avery's Gmail;
  * Save to Gmail drafts ends on "Saved to your Gmail drafts" and leaves the row open (still "1 of 3
    done"); the Saved view's "Mark Prairie Ridge Builders LLC Done" is the row's own Done: pressed, the row
    moves to Done ("Done by Avery Quill") and the pop-up closes;
  * nobody but the owner gets a pop-up: an admin logging the same miss on Avery's week sees none;
  * the call box's "...waits in Next steps" toast is cleared when the pop-up opens (it covered Save);
  * Next steps never offers "Send a follow-up?" for the try whose email is due;
  * Mark <Company> Done is offered only while the row is open;
  * the contact page, which opens no pop-up yet, keeps the call box's own follow-up card.

The live app runs with Gmail drafts on (GMAIL_ON, a made-up client) and Avery connected by SQL, so the
week's own `blocked` is null (#991). The two No-answer routes and GET /api/bd/gmail are still answered
inside the test's browser (Playwright's page.route): the preview with fixed words and the shown mark the
real preview keeps, the save writing what the real save writes (the saved no_answer_emails row and the
no_answer_email_drafted event). Their own rules are test_bd_no_answer_email.py's, at the HTTP seam.
Google is never reached.
"""
import json
import re

import pytest

from _bd_browser import (DESKTOP, GMAIL_ON, PHONE, Page, api, browser, live_app_db, require_playwright, reseed, run_sql,
                         toasts)

AVERY = "avery.quill@example.com"         # salesperson, Dana's owner
EMERY = "emery.stoll@example.com"         # admin
DANA, DANA_C, PRAIRIE = 302, 21, 10
PRAIRIE_NAME = "Prairie Ridge Builders LLC"
GMAIL_URL = "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=made-up"
CONNECTED = {"available": True, "connected": True, "email": AVERY, "connected_at": "2026-11-04T09:00:00-06:00",
             "message": None}
WORDS = {"subject": "Sorry I missed you", "body": "Hi Dana,\n\nI tried to reach you today. Happy to talk when it suits you."}


@pytest.fixture(scope="module")
def env():
    with live_app_db(extra_env=GMAIL_ON) as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


class NoAnswer:
    """The No-answer routes and the Gmail status, answered in the browser: what each answers, what was asked."""

    def __init__(self, url):
        self.url = url
        self.asked = []                     # [(path, body)]
        self.row_status = "open"            # the save's `row`, as the server would answer it

    def answer(self, route):
        req = route.request
        path = re.sub(r"^https?://[^/]+", "", req.url).split("?")[0]
        body = json.loads(req.post_data) if req.post_data else None
        self.asked.append((path, body))
        if path == "/api/bd/gmail":
            return self._json(route, 200, {"ok": True, "gmail": CONNECTED})
        if path == "/api/bd/no-answer-emails/preview":
            iid = self._try()
            mark_shown(self.url, iid)
            return self._json(route, 200, {"ok": True, "email": dict(WORDS, id=iid, contact_id=DANA_C,
                                                                     to="dana.whitlow@prairieridge.example.com")})
        if path == "/api/bd/no-answer-emails":
            iid = self._try()
            # What the real save writes once Gmail took the draft.
            rid = run_sql(self.url, "insert into no_answer_emails (company_id, contact_id, owner_id, try_interaction_id,"
                                    " week_start, shown_at, saved_at, saved_by, gmail_draft_id) values"
                                    " (%s, %s, 1, %s, '2026-11-02', bd_now(), date_trunc('second', bd_now()), 1,"
                                    " 'r-made-up') on conflict (company_id, try_interaction_id) do update set"
                                    " saved_at = excluded.saved_at, saved_by = 1, gmail_draft_id = 'r-made-up'"
                                    " returning id", (PRAIRIE, DANA_C, iid))[0]["id"]
            run_sql(self.url, "insert into events (kind, actor_id, contact_id, data) values"
                              " ('no_answer_email_drafted', 1, %s, %s::jsonb)",
                    (DANA_C, json.dumps({"no_answer_email_id": rid, "try_interaction_id": iid,
                                         "gmail_draft_id": "r-made-up"})))
            return self._json(route, 200, {"ok": True, "draft": {
                "id": "r-made-up", "contact_id": DANA_C, "from": AVERY, "to": "dana.whitlow@prairieridge.example.com",
                "subject": body["subject"], "gmail_url": GMAIL_URL},
                "event": {"action": "no_answer_email_drafted", "at": "2026-11-04T10:45:00-06:00",
                          "by": {"id": 1, "name": "Avery Quill"}},
                "row": {"task_id": DANA, "status": self.row_status, "company": {"id": PRAIRIE, "name": PRAIRIE_NAME}}})
        return route.continue_()

    def _try(self):
        return run_sql(self.url, "select max(id) as id from interactions where contact_id = %s", (DANA_C,))[0]["id"]

    @staticmethod
    def _json(route, status, body):
        route.fulfill(status=status, content_type="application/json", body=json.dumps(body))

    def paths(self, path):
        return [b for p, b in self.asked if p == path]


def mark_shown(url, iid):
    """What the real preview keeps: the email's shown mark (#991, so it never opens by itself again)."""
    run_sql(url, "insert into no_answer_emails (company_id, contact_id, owner_id, try_interaction_id, week_start,"
                 " shown_at) values (%s, %s, 1, %s, '2026-11-02', bd_now()) on conflict (company_id, try_interaction_id)"
                 " do update set shown_at = coalesce(no_answer_emails.shown_at, excluded.shown_at)", (PRAIRIE, DANA_C, iid))


def connect_gmail(url, user_id=1, email=AVERY):
    """The person's live Gmail connection, as the callback stores it (the token is made up: never used)."""
    run_sql(url, "insert into gmail_connections (user_id, email, gmail_address, refresh_token_enc)"
                 " values (%s, %s, %s, 'not-a-token')", (user_id, email, email))


@pytest.fixture
def week_as(env):
    """week_as(email, viewport, query) -> (Page, page, NoAnswer) on This Week, release day pinned."""
    base, url, b = env
    reseed(url)
    run_sql(url, "insert into settings (key, value) values ('no_answer_tries_from', to_jsonb('2026-11-03'::text))")
    connect_gmail(url)
    opened = []

    def _open(email, viewport=DESKTOP, query=""):
        na = NoAnswer(url)
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        p.page.route(re.compile(r"/api/bd/(gmail|no-answer-emails(/preview)?)(\?.*)?$"), na.answer)
        pg = p.open_signed_in("/bd/" + query)
        if query.startswith("contact.html"):
            pg.wait_for_selector("#cd-title", timeout=15000)
        else:
            pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
            pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)
        return p, pg, na
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


def call_sheet(pg):
    return pg.locator("#call-sheet")


def draft(pg):
    return pg.locator("#cd-gd-sheet")


def miss_dana(pg, expect):
    """Call Dana from her row and save "No answer"; the call box stays open on the saved state."""
    row = pg.locator('[data-task="%d"]' % DANA)
    toggle = row.locator('[data-act="toggle"]')
    if toggle.count() and toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    row.locator('[data-person="%d"] [data-act="call"]' % DANA_C).click()
    call_sheet(pg).locator('[data-outcome="no_answer"]').click()
    expect(call_sheet(pg).locator("[data-saved]")).to_contain_text("Saved as No answer.")


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_a_missed_call_opens_the_no_answer_email_already_written_once_the_call_box_closes(week_as, expect, viewport):
    p, pg, na = week_as(AVERY, viewport)
    miss_dana(pg, expect)
    # One question, not two: the call box's own follow-up card is hidden while the email is due.
    expect(call_sheet(pg).locator("[data-fu]")).to_have_count(0)
    expect(call_sheet(pg).locator('[data-act="fu-pick"]')).to_have_count(0)
    # Nothing opens over the call box.
    pg.wait_for_timeout(400)
    expect(draft(pg)).to_have_count(0)
    assert na.paths("/api/bd/no-answer-emails/preview") == []
    call_sheet(pg).locator('[data-act="close"]').click()
    expect(call_sheet(pg)).to_be_hidden()
    s = draft(pg)
    expect(s).to_be_visible()
    expect(s.get_by_role("heading", name="No-answer email to Dana")).to_be_visible()
    expect(s).to_contain_text("Dana Whitlow <dana.whitlow@prairieridge.example.com>")
    expect(s).to_contain_text(AVERY)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    expect(s.get_by_label("Email", exact=True)).to_have_value(WORDS["body"])
    assert na.paths("/api/bd/no-answer-emails/preview") == [{"contact_id": DANA_C}]
    if viewport is PHONE:
        for name in ("Cancel", "Save to Gmail drafts"):
            h = s.get_by_role("button", name=name).bounding_box()["height"]
            assert h >= 44, "%s is %spx tall on a phone" % (name, h)
    # Closed without saving, it does not open again by itself on this page.
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    pg.wait_for_timeout(400)
    expect(draft(pg)).to_have_count(0)
    assert len(na.paths("/api/bd/no-answer-emails/preview")) == 1


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_save_leaves_the_row_open_and_mark_company_done_moves_it_to_done(week_as, expect, viewport):
    p, pg, na = week_as(AVERY, viewport)
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")
    miss_dana(pg, expect)
    call_sheet(pg).locator('[data-act="close"]').click()
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    s.get_by_label("Email", exact=True).fill("Hi Dana,\n\nSorry I missed you today.")
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("heading", name="Saved to your Gmail drafts")).to_be_visible()
    expect(s.get_by_role("link", name="Open in Gmail")).to_have_attribute("href", GMAIL_URL)
    assert na.paths("/api/bd/no-answer-emails") == [
        {"contact_id": DANA_C, "subject": WORDS["subject"], "body": "Hi Dana,\n\nSorry I missed you today."}]
    # The save never takes the row off: still open, still 1 of 3 done, and the email reads saved.
    expect(pg.locator('[data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")
    row = [r for r in api(pg, "/api/bd/week")["week"]["rows"] if r["company"]["id"] == PRAIRIE][0]
    assert (row["status"], row["no_answer_email"]["state"]) == ("open", "saved"), row
    mark = s.get_by_role("button", name="Mark %s Done" % PRAIRIE_NAME)
    expect(mark).to_be_visible()
    if viewport is PHONE:
        # Its own line above Close, the whole company name on screen.
        box, close = mark.bounding_box(), s.get_by_role("button", name="Close").last.bounding_box()
        assert box["height"] >= 44 and box["x"] >= 0 and box["x"] + box["width"] <= PHONE["width"], box
        assert box["y"] + box["height"] <= close["y"], (box, close)
    mark.click()
    expect(s).to_have_count(0)
    done = pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)
    expect(done).to_have_count(1)
    expect(done.locator(".wk-outcome")).to_contain_text("Done by Avery Quill")
    expect(pg.locator("#week-count")).to_have_text("2 of 3 done")
    expect(toasts(pg)).to_contain_text("%s is done." % PRAIRIE_NAME)
    # The history says so, quietly, with who.
    items = api(pg, "/api/bd/contacts/%d/interactions" % DANA_C)["items"]
    assert any(i.get("type") == "event" and i["event"]["action"] == "no_answer_email_drafted" for i in items), items


def shown_toasts(pg):
    return pg.locator("#bd-toasts .toast:not(.toast-out)")


def test_the_call_box_toast_never_covers_the_pop_up(week_as, expect):
    p, pg, na = week_as(AVERY, DESKTOP)
    miss_dana(pg, expect)
    call_sheet(pg).locator('[data-act="close"]').click()
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    expect(shown_toasts(pg)).to_have_count(0)
    expect(pg.locator("#bd-toasts").get_by_role("button", name="Show the sheet")).to_have_count(0)
    save = s.get_by_role("button", name="Save to Gmail drafts")
    box = save.bounding_box()
    hit = pg.evaluate("([x, y]) => document.elementFromPoint(x, y).closest('#cd-gd-sheet') !== null",
                      [box["x"] + box["width"] - 4, box["y"] + box["height"] / 2])
    assert hit, "something covers the end of Save to Gmail drafts"


def test_next_steps_never_asks_send_a_follow_up_for_the_try_whose_email_is_due(week_as, expect):
    p, pg, na = week_as(AVERY, DESKTOP)
    miss_dana(pg, expect)
    call_sheet(pg).locator('[data-act="close"]').click()
    expect(draft(pg).get_by_label("Subject")).to_have_value(WORDS["subject"])
    pg.keyboard.press("Escape")                         # closed unsaved: the email stays due
    expect(draft(pg)).to_have_count(0)
    # Dana's item is the call's suggested step alone (Priya's incoming miss, another account, keeps its card).
    item = pg.locator('#wk-tray .wk-tray-item[data-contact="%d"]' % DANA_C)
    expect(item).to_have_count(1)
    line = item.locator(".wk-tray-line")
    expect(line).not_to_contain_text("Send a follow-up?")
    if line.get_attribute("aria-expanded") != "true":
        line.click()
    expect(item.locator("#wk-tray-b-%d" % DANA_C)).to_contain_text("Try Dana again")
    expect(item.locator('[data-act="fu-pick"]')).to_have_count(0)
    expect(item).not_to_contain_text("Send a follow-up?")


def test_mark_done_is_offered_only_while_the_row_is_open(week_as, expect):
    p, pg, na = week_as(AVERY, DESKTOP)
    na.row_status = "done"
    miss_dana(pg, expect)
    call_sheet(pg).locator('[data-act="close"]').click()
    s = draft(pg)
    expect(s.get_by_label("Subject")).to_have_value(WORDS["subject"])
    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("heading", name="Saved to your Gmail drafts")).to_be_visible()
    expect(s.get_by_role("button", name=re.compile(r"^Mark .* Done$"))).to_have_count(0)


def test_the_contact_page_keeps_the_call_box_follow_up_card(week_as, expect):
    """It opens no No-answer pop-up yet, so the card is the only follow-up offered there."""
    p, pg, na = week_as(AVERY, DESKTOP, "contact.html?id=%d" % DANA_C)
    pg.locator('#cd-next [data-act="call"]').click()
    sheet = call_sheet(pg)
    sheet.locator('[data-outcome="no_answer"]').click()
    expect(sheet.locator("[data-saved]")).to_contain_text("Saved as No answer.")
    expect(sheet.locator('[data-act="fu-pick"]').first).to_be_visible()
    sheet.locator('[data-act="close"]').click()
    expect(sheet).to_be_hidden()
    pg.wait_for_timeout(400)
    expect(draft(pg)).to_have_count(0)
    assert na.paths("/api/bd/no-answer-emails/preview") == []


def test_nobody_but_the_owner_gets_a_pop_up(week_as, expect):
    p, pg, na = week_as(EMERY, DESKTOP, "?owner=1")
    miss_dana(pg, expect)
    expect(call_sheet(pg).locator('[data-act="fu-pick"]')).to_have_count(0)
    call_sheet(pg).locator('[data-act="close"]').click()
    expect(call_sheet(pg)).to_be_hidden()
    pg.wait_for_timeout(600)
    expect(draft(pg)).to_have_count(0)
    assert na.paths("/api/bd/no-answer-emails/preview") == []
    # Avery's row still holds her email, due.
    row = [r for r in api(pg, "/api/bd/week?owner=1")["week"]["rows"] if r["company"]["id"] == PRAIRIE][0]
    assert (row["no_answer_email"]["state"], row["no_answer_email"]["for_me"]) == ("due", False), row
