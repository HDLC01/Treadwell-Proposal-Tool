"""This Week and the after-a-call sheet in a real Chromium, against the live app (#807).

BD's test_e2e_week, moved with the page and rewritten for the live app: BD's mock data is gone, so
every test starts from the FIXTURE SEED (backend/bd/ops/fixture_seed.py), put back before each test,
on a server whose business day is pinned to the seed's Wednesday, 2026-11-04. The expected values
are worked by hand from the seed, never read back from the page's own rules:

  Avery Quill (salesperson, id 1), the week of Mon, Nov 2 - Sun, Nov 8, Friday batch 201:
    301 Hal Brecken, Kaw Valley Cold Storage  maintenance, open   -> Next up, "Maintenance . due"
                                                                     led by Nora Lindqvist, the
                                                                     better score (#1015)
    302 Dana Whitlow, Prairie Ridge Builders  follow-up, open     -> "Rest of your 10"; Key account
                                                                     (importance 3); first other
                                                                     reason "Quote out 3 weeks"
    303 Priya Nandan, Cedar Creek Concrete    new, done Nov 3     -> Done; her newest call since
                                                                     Monday is 104, no answer, Nov 3
  So: "1 of 3 done" (the maintenance row is one of the 10, #859), "Due now: 1 maintenance
  account" (one company, #828), "2 calls to go this week.", meetings "0 of 5" (settings' weekly goal).
  Pace (#1013): the companies Avery marked Done this year, Priya's Cedar Creek (Nov 3) = 1 of 520 (no
  start date: January 1); Today's pace is 438.8, so red and Behind: "438 companies short of Today's
  pace. About 55 extra companies a week catches up." (438 / 8 rounded up). Touches never move it.
  Give me another (#1016, one company a press) adds Lena Ortiz's Bluestem Logistics, then Marisa Cole's
  Cottonwood & Sons Paving (Avery's, not on the week), one row each under "Extra companies", never Nora
  Lindqvist, though she is due (it never adds a maintenance follow-up, #859); pressed a third time:
  409, "Everyone on your list is already covered this week." A test that needs Nora pinned outside the 10 builds that state directly
  (pin_on_its_own_list): a list of her own, as a company move made one before 2026-12-02.
  Blair Fenn (salesperson, id 2): Rory Sandell open, Sam Achebe taken off.

What it proves, for the ticket: the week draws and acts (done, Custom cadence, reopen, not the right
person, ten more); a call logged from the call sheet shows in that contact's history; a call's
outcome changed after a touch saves; the wrong-person fallback with no task confirms the contact;
each task's contact detail loads (the done line's outcome and the tray); a suggested step's Confirm
saves it; asking for a new suggestion and the follow-up buttons meet the 503 placeholders and say "not
built yet"; a BD admin runs the weekly
batch from This Week; a name opens the contact page (#808), and no role's view (menus included) links
to a BD page that has not moved (MOVED_PAGES, not "the server answers 200"); the assistant lands on the
Contacts-is-coming page, which links to Add contact; desktop and phone width, where a row with no phone
number keeps its More menu.

One row per company (#828): the Friday batch gives a company with two people one slot and one row;
a row opens by click, Enter or Space; a voicemail on one person leaves the row open and "N of 10
done" where it was (#1011: only Done closes a row); Custom cadence (#1107), Done and Undo act on the whole row;
"Due now" is one row per maintenance company; Give me another never adds a company already on the
list in any state; a manager opens a row but cannot act on it; a long company name fits at 390 and
320. The second person at a company (Sue Marlow, Tess Rowan) is added inside each test, so the
fixture seed's own numbers stay as they are.

BD's own tests of This Week are carried over below the ones above, renamed only where the seed's
numbers differ from BD's mock week; the few that are not (the contact page has not moved, or the
recommendation and follow-up routes are Phase 5 placeholders) are listed, one reason each, in the
#807 PR's "Not carried over" table.

Runs in the browser job of ci.yml (tests/_bd_browser.py: the live app on a seeded BD test database,
sign-in faked only inside the test process).
"""
import re
import urllib.request

import pytest

from _bd_browser import (DESKTOP, MOVED_PAGES, NOT_BUILT, PHONE, TABLET, Page, api, bd_links, browser,
                         focus_is_on_the_page, live_app_db, menu_acts, require_playwright, reseed, run_sql, sideways,
                         toasts)

AVERY = "avery.quill@example.com"
CASEY = "casey.moret@example.com"         # assistant
DEVON = "devon.hale@example.com"          # manager
EMERY = "emery.stoll@example.com"         # admin

HAL, DANA, PRIYA = 301, 302, 303          # Avery's tasks
HAL_C, DANA_C, PRIYA_C = 30, 21, 25
NORA_C = 31                               # Avery's other maintenance contact, due (never followed up)

MAINT_PILL = "Maintenance · due"
DUE_ONE = "Due now: 1 maintenance account"           # "Due now: N" counts companies (#828)
NEXT_CALL = '#wk-next .wk-next-acts [data-act="call"]'
NEXT_MORE = '#wk-next .wk-next-acts [data-act="more"]'
CAPTION_SEED = "1 of 520 companies done this year · 8 weeks left"   # #1013: the seed's pace caption


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture
def page_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(path, email, viewport=DESKTOP):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        pg = p.open_signed_in(path)
        return p, pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


@pytest.fixture(scope="module")
def expect():
    require_playwright()
    from playwright.sync_api import expect
    return expect


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────
def wait_week(pg):
    """The week is drawn and every contact detail it asked for has landed (no skeleton left)."""
    pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
    pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)


def sheet(pg):
    return pg.locator("#call-sheet")


def node(pg, task_id):
    return pg.locator('[data-task="%s"]' % task_id)


def call(nd):
    """Call the person to call first: a tel: link; its handler opens the sheet. A company row's line has
    no Call (Hanz, 2026-12-15), so the row is opened and its first person's Call is pressed."""
    toggle = nd.locator('[data-act="toggle"]')
    if toggle.count() and toggle.get_attribute("aria-expanded") != "true":
        toggle.click()
    nd.locator('[data-act="call"]:visible').first.click()


def choose(pg, nd, act):
    nd.locator('[data-act="more"]:visible').first.click()
    pg.locator('.menu [data-act="%s"]' % act).click()


# Custom cadence (#1107): the seed's Wednesday, Nov 4, is in the week of Nov 2, so "1 week" is Nov 9.
BACK_NOV_9 = "Back the week of Nov 9"


def pick_cadence(pg, choice="1_week"):
    """The Custom cadence picker (#1107) a row's button opened: choose `choice` and wait for it to close."""
    dlg = pg.locator(".cc-dialog")
    dlg.wait_for(state="visible")
    dlg.locator('[data-cc="%s"]' % choice).click()
    dlg.wait_for(state="detached")


def cadence_toast(company):
    return company + " is off this week's list. " + BACK_NOV_9 + "."


def summary(pg):
    return re.sub(r"\s+", " ", pg.inner_text("#summary")).strip()


def week_json(pg, owner=None, week_start=None):
    q = "&".join(x for x in ("owner=%s" % owner if owner else "", "week_start=%s" % week_start if week_start else "") if x)
    return api(pg, "/api/bd/week" + ("?" + q if q else ""))["week"]


def post_status(pg, path, body=None):
    """POST through the page's own BDApi and report what came back: {ok: True} or {status, message}."""
    return pg.evaluate("async ([p, b]) => { try { await BDApi.post(p, b); return {ok: true}; }"
                       " catch (e) { return {status: e.status, message: e.message}; } }", [path, body or {}])


def mark_done(pg, task_id):
    """Done on a row through the page's BDApi (#1011: only Done takes a row out of the open part)."""
    assert post_status(pg, "/api/bd/tasks/%d/done" % task_id) == {"ok": True}


def log_by_api(pg, cid, kind, outcome=None):
    """Log an interaction now through the page's BDApi (the page shows it after a reload)."""
    body = {"kind": kind}
    if outcome:
        body["outcome"] = outcome
    return pg.evaluate("([cid, b]) => BDApi.post(BDApi.path('contacts', cid, 'interactions'), b)", [cid, body])


def reload_week(pg):
    pg.reload()
    wait_week(pg)


def settled(pg):
    """A layout is measured once it has settled: the page's own fonts loaded (a fallback font, drawn
    while they load, is wider) and the tool's sidebar done opening (its column grows as it does)."""
    pg.evaluate("() => document.fonts.ready.then(() => true)")
    pg.wait_for_function("() => document.getAnimations().every(a => a.playState !== 'running')", timeout=5000)


def visible_pills(nd):
    return [re.sub(r"\s+", " ", x).strip() for x in nd.locator(".pill:visible").all_inner_texts()]


def open_more(pg, nd):
    """Open this task's More menu; return (its acts, its text). The menu is closed again."""
    nd.locator('[data-act="more"]:visible').first.click()
    acts = menu_acts(pg)
    text = pg.locator(".menu").inner_text()
    pg.keyboard.press("Escape")
    pg.locator(".menu").wait_for(state="detached")
    return acts, text


def assert_take_off(pg, nd, who):
    """A due maintenance row has Custom cadence and Done like any row (#1011: only Done closes a row,
    so nothing else would take it off): both as buttons, and Done in its More menu (Next up's menu
    leaves out the Custom cadence its button holds), beside logging a meeting and "Not the right
    person"."""
    for act in ("snooze", "done"):
        assert nd.locator('[data-act="%s"]' % act).count() >= 1, "%s: no %s button" % (who, act)
    acts, text = open_more(pg, nd)
    assert "done" in acts, "%s: no Done in the menu %r" % (who, acts)
    assert "Done" in text and "nothing to log" not in text, (who, text)
    assert "log-meeting" in acts and "nrp" in acts, (who, acts)


def dot_rows(pg):
    """Each tracker row as letters: d done, t to do, o taken off."""
    return pg.locator("#summary .dots-row").evaluate_all(
        "rs => rs.map(r => [...r.querySelectorAll('.dot')].map(d => d.classList.contains('is-done') ? 'd'"
        " : d.classList.contains('is-off') ? 'o' : 't').join(''))")


def nora_elsewhere(env):
    """Nora Lindqvist moved to Osage Plains Brewing (company 18, where Avery owns nobody else): a
    maintenance company of her own, so her pin is a "Due now" row and not part of Hal's Kaw Valley
    row (#828)."""
    run_sql(env[1], "update contacts set company_id = 18 where id = %s", (NORA_C,))


def pin_on_its_own_list(env, *cids, reasons=("No follow-up logged yet", "Never contacted")):
    """Due maintenance follow-ups pinned on a small list of their own for Avery's week (a ten_more
    batch holding only pins): outside the 10, under "Due now". Built here directly in SQL, because
    nothing in the app makes this state any more: a company made a maintenance account mid-week used
    to pin its follow-ups this way until 2026-12-02 (#859: now they wait for the next Friday batch),
    and Give Me 10 More (Give me another's old name) used to pin Nora (it never adds a maintenance
    follow-up since #859). Such
    lists already made stay, and This Week still draws them, which is what these tests check. The
    reasons are the server's words, worked by hand. Returns the batch id."""
    url = env[1]
    batch = run_sql(url, "insert into task_batches (owner_id, week_start, kind, generated_at)"
                         " values (1, '2026-11-02', 'ten_more', '2026-11-04T09:00:00-06:00') returning id")[0]["id"]
    for cid in cids:
        run_sql(url, "insert into tasks (batch_id, contact_id, kind, score, reason, reasons)"
                     " values (%s, %s, 'maintenance', 48, %s, %s)",
                (batch, cid, ". ".join(reasons[:2]) + ".", list(reasons)))
    return batch


def history(pg, cid):
    """The contact's own logged interactions, newest first, from the interactions route (which answers for
    the whole account, #1176)."""
    items = api(pg, "/api/bd/contacts/%d/interactions" % cid)["items"]
    return [x["interaction"] for x in items if x["type"] == "interaction" and x["interaction"]["contact_id"] == cid]


# ── the week as the seed makes it ───────────────────────────────────────────────────────────────
def test_the_week_reads_like_the_fixture_seed(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    assert re.fullmatch(r"Good (morning|afternoon|evening), Avery", pg.inner_text("#wk-greeting").strip())
    assert pg.locator("#wk-eyebrow .hide-phone").text_content() == "This Week · Mon, Nov 2 - Sun, Nov 8"
    assert pg.inner_text("#week-sub") == "2 calls to go this week."
    s = summary(pg)
    for words in ("1 of 3 done", DUE_ONE, "Meetings this week: 0 of 5", "0%", "Behind",
                  "of the way to 520", "438 companies short of Today's pace. About 55 extra companies a week catches up.",
                  CAPTION_SEED):
        assert words in s, (words, s)
    assert pg.locator("[data-dot-task]").count() == 3, "the maintenance row is one of the 10 (#859)"
    # Next up: the maintenance follow-up, with Custom cadence and Done like any row (#1011).
    nxt = pg.locator("#wk-next")
    assert nxt.locator("[data-task]").get_attribute("data-task") == str(HAL)
    # Its people go by score (#1015): Nora (48) leads Hal (27), whose task it is.
    assert pg.inner_text("#wk-next-name") == "Nora Lindqvist"
    expect(nxt).to_contain_text(MAINT_PILL)
    assert nxt.locator("p.wk-next-stays").count() == 0, "no stays line: only Done closes a row"
    expect(nxt.locator('.wk-next-acts [data-act="done"]')).to_be_visible()
    expect(nxt.locator('.wk-next-acts [data-act="snooze"]')).to_be_visible()
    # The rest of the 10, and what is done: Priya's row was closed before anyone was recorded as
    # pressing Done, so it reads "Done" and its day (#1011).
    dana = pg.locator('#wk-rest [data-task="%d"]' % DANA)
    assert dana.get_attribute("data-status") == "open"
    assert re.sub(r"\s+", " ", dana.inner_text()).count("Key account") == 1
    expect(dana.locator(".wk-reason")).to_have_text("Quote out 3 weeks")
    priya = pg.locator('#wk-done [data-task="%d"][data-status="done"]' % PRIYA)
    expect(priya.locator(".wk-outcome")).to_have_text("Done · Tue, Nov 3")
    assert priya.locator('[data-act="reopen"]').count() == 0, "Undo is offered only on the day it was done"
    # Priya's missed call is waiting for a decision in the tray (her contact detail has loaded), and
    # Dana's voicemail of Nov 2 on her open row (#1011: a logged call leaves a row open, so the tray
    # reads open rows too).
    expect(pg.locator("#wk-tray .wk-tray-head .count")).to_have_text(re.compile(r"^2"))
    expect(pg.locator('#wk-tray .wk-tray-item[data-contact="%d"]' % DANA_C)).to_have_count(1)
    expect(pg.locator('#wk-tray .wk-tray-item[data-contact="%d"]' % PRIYA_C)).to_contain_text("Send a follow-up?")
    assert pg.locator("#owner-field").is_hidden(), "a salesperson has no picker"


def test_no_row_says_possible_duplicate_or_needs_confirming(env, page_as, expect):
    """Hanz, 2026-12-02: neither badge on This Week. In the seed every BD person but Dana needs
    confirming (Hal and Priya among them); Priya is flagged a possible duplicate here too. No row,
    open or shut, says either; Dana keeps Key account."""
    _base, url, _b = env
    run_sql(url, "update contacts set duplicate_of = 21, duplicate_reason = 'Same email' where id = %s", (PRIYA_C,))
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    for t in (HAL, DANA, PRIYA):
        toggle = node(pg, t).locator('[data-act="toggle"]')
        if toggle.count():
            toggle.first.click()
    html = pg.locator("#main").inner_html()
    assert "Possible duplicate" not in html and "Needs confirming" not in html
    assert "Key account" in visible_pills(pg.locator('#wk-rest [data-task="%d"]' % DANA))


def test_names_open_the_contact_page_and_so_does_the_menu(page_as, expect):
    """#808: the contact page has moved, so a name, Next up's "Open <name>" and More's "Open contact"
    go there, with from=week (its Back is to This Week). Every other link is a phone number."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    links = pg.locator("#main a[href]").evaluate_all("els => els.map(e => e.getAttribute('href'))")
    pages = sorted({h for h in links if not h.startswith("tel:")})
    assert pages == ["/bd/contact.html?id=%d&from=week" % c for c in sorted((DANA_C, PRIYA_C, HAL_C, NORA_C))], pages
    expect(pg.locator("#wk-next .wk-next-open")).to_have_text("Open Nora Lindqvist")   # she leads by score (#1015)
    pg.locator('#wk-rest [data-task="%d"] .wk-co-head [data-act="more"]' % DANA).click()
    acts = menu_acts(pg)
    # Avery owns the account, so the menu ends with its delete for good (#904).
    assert acts == ["snooze", "log-meeting", "log-message", "nrp", "done", "open", "delete-company"], acts
    assert pg.locator(".menu a").get_attribute("href") == "/bd/contact.html?id=%d&from=week" % DANA_C
    pg.locator(".menu a").click()
    pg.wait_for_url(re.compile(r".*/bd/contact\.html\?id=%d&from=week$" % DANA_C))
    pg.locator("#cd-title").wait_for()
    expect(pg.locator("#cd-title")).to_have_text("Dana Whitlow")
    expect(pg.locator(".cd-back")).to_have_attribute("href", "/bd/")


@pytest.mark.parametrize("email, path", [(AVERY, "/bd/"), (DEVON, "/bd/"), (DEVON, "/bd/?owner=1"), (EMERY, "/bd/"),
                                         (EMERY, "/bd/?owner=1"), (EMERY, "/bd/?owner=2")],
                         ids=["salesperson", "manager-asked", "manager-week", "admin-asked", "admin-week", "admin-empty"])
def test_no_link_goes_to_a_bd_page_that_has_not_moved(env, page_as, email, path):
    """Spec #802, page links: a link to a BD page that has not moved is not drawn. Checked against
    the pages that HAVE moved (MOVED_PAGES, every BD page since Contacts moved in #810), not against
    what the server happens to serve. Every role's view, the admin's empty week (the manual run), and
    the open menus too."""
    _base, url, _b = env
    if path.endswith("owner=2"):
        run_sql(url, "delete from tasks where batch_id = 202")
        run_sql(url, "delete from task_batches where id = 202")
    _, pg = page_as(path, email)
    if "owner=" in path or email == AVERY:
        pg.wait_for_selector("#summary .wk-progress-in, .wk-empty", timeout=15000)
    else:
        pg.wait_for_selector("[data-pick]", timeout=15000)
    seen = set(bd_links(pg))
    assert "/bd/" in seen, "the sidebar's BD CRM row links to This Week"
    for more in pg.locator('#main [data-act="more"]:visible').all():
        more.click()
        pg.locator(".menu").wait_for()
        seen |= set(bd_links(pg))
        pg.keyboard.press("Escape")
        pg.locator(".menu").wait_for(state="detached")
    assert seen <= MOVED_PAGES, sorted(seen - MOVED_PAGES)


# ── a call from the call sheet ──────────────────────────────────────────────────────────────────
def test_a_call_logged_from_this_week_shows_in_the_contacts_history_and_leaves_the_row_open(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    before = len(history(pg, DANA_C))
    url = pg.url
    call(node(pg, DANA))
    expect(sheet(pg)).to_be_visible()
    assert pg.url == url, "a tel: link must not navigate the page"
    assert sheet(pg).locator('[data-outcome][aria-pressed="true"]').count() == 0, "nothing is preselected"
    sheet(pg).locator('[data-outcome="answered"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as Talked.")
    expect(sheet(pg).locator("[data-saved]")).not_to_contain_text("done")
    calls = history(pg, DANA_C)
    assert len(calls) == before + 1
    assert (calls[0]["kind"], calls[0]["outcome"]) == ("call", "answered")
    assert calls[0]["occurred_at"].startswith("2026-11-04")
    # The pace counts companies marked Done (#1013), so a live talk leaves it where it was, and Dana's row
    # stays in the open part of the list with its Done (#1011: only Done closes a row): still 1 of 3 done.
    expect(pg.locator("#pace-caption")).to_have_text(CAPTION_SEED)
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    expect(pg.locator('#wk-done [data-task="%d"]' % DANA)).to_have_count(0)
    expect(node(pg, DANA).locator('.wk-co-head [data-act="done"]')).to_be_visible()
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")
    assert [r["status"] for r in week_json(pg)["rows"] if r["id"] == DANA] == ["open"]
    # The suggested step's Confirm makes it her next step (#848) and closes the sheet.
    expect(sheet(pg).locator("[data-rec]")).to_contain_text("Usual rule")
    sheet(pg).locator('.call-bar [data-act="rec-confirm"]').click()
    expect(toasts(pg)).to_contain_text("Next step saved")
    expect(sheet(pg)).to_be_hidden()
    d = api(pg, "/api/bd/contacts/%d" % DANA_C)
    assert d["pending_recommendation"] is None and d["contact"]["next_step"], d


def test_changing_a_calls_outcome_after_a_touch_saves(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    kept = api(pg, "/api/bd/contacts/%d" % DANA_C)["contact"]
    assert (kept["next_step"], kept["next_step_date"]) == ("Send the epoxy sample board", "2026-11-06")
    call(node(pg, DANA))
    sheet(pg).locator('[data-outcome="answered"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Talked")
    expect(pg.locator("#pace-caption")).to_have_text(CAPTION_SEED)        # a touch never moves the pace
    sheet(pg).locator('[data-act="change-outcome"]').click()
    sheet(pg).locator('[data-outcome="no_answer"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as No answer.")
    # Saved: the same call, now no answer; no longer a touch; the contact's step is as it was.
    calls = history(pg, DANA_C)
    assert (calls[0]["kind"], calls[0]["outcome"]) == ("call", "no_answer")
    back = api(pg, "/api/bd/contacts/%d" % DANA_C)["contact"]
    assert (back["next_step"], back["next_step_date"], back["promised_date"]) == \
        ("Send the epoxy sample board", "2026-11-06", "2026-11-05")
    expect(pg.locator("#pace-caption")).to_have_text(CAPTION_SEED)
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    # Swapping the suggested step is the part not built yet: said, and the outcome stays saved.
    expect(sheet(pg).locator(".call-bar-err")).to_have_text(NOT_BUILT)


def test_changing_a_saved_call_offers_no_email_or_text(page_as, expect):
    """A saved call changes into another call outcome or a meeting, never an email or text (#867
    review): a PATCH never opens or closes the row, and a logged email or text leaves it open."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    call(node(pg, DANA))
    sh = sheet(pg)
    expect(sh.locator('[data-act="msg-mode"]')).to_have_text("It was an email or text")
    sh.locator('[data-outcome="answered"]').click()
    expect(sh.locator("[data-saved]")).to_contain_text("Talked")
    sh.locator('[data-act="change-outcome"]').click()
    expect(sh.locator('[data-act="meeting-mode"]')).to_have_text("It was a meeting")
    assert sh.locator('[data-act="msg-mode"]').count() == 0
    sh.locator('[data-act="meeting-mode"]').click()
    expect(sh.locator('[data-act="meeting-mode"]')).to_have_text("Back to call outcomes")
    assert sh.locator('[data-act="msg-mode"]').count() == 0


def test_a_voicemail_offers_a_follow_up_whose_draft_is_not_built_yet(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    call(node(pg, DANA))
    sheet(pg).locator('[data-outcome="voicemail"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as Voicemail.")
    sms = sheet(pg).locator('[data-act="fu-pick"][data-ch="sms"]')
    expect(sms).to_be_visible()
    sms.click()
    expect(sheet(pg).locator("[data-fu] .field-error")).to_have_text(NOT_BUILT)
    expect(pg.locator("#pace-caption")).to_have_text(CAPTION_SEED)
    calls = history(pg, DANA_C)
    assert (calls[0]["kind"], calls[0]["outcome"]) == ("voicemail", "voicemail"), "a voicemail is its own kind"


def test_not_now_before_a_tap_saves_nothing(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    before = len(history(pg, HAL_C))
    call(pg.locator("#wk-next"))
    expect(sheet(pg)).to_be_visible()
    sheet(pg).locator('[data-act="not-now"]').click()
    expect(toasts(pg)).to_contain_text("Nothing saved.")
    expect(sheet(pg)).to_be_hidden()
    assert len(history(pg, HAL_C)) == before
    assert node(pg, HAL).get_attribute("data-status") == "open"


def test_the_sheet_keeps_focus_inside_and_gives_it_back(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    link = pg.locator(NEXT_CALL)
    link.focus()
    call(pg.locator("#wk-next"))
    expect(sheet(pg)).to_be_visible()
    for _ in range(8):
        pg.keyboard.press("Tab")
        assert pg.evaluate("() => !!document.activeElement.closest('#call-sheet')"), "focus left the sheet"
    pg.keyboard.press("Escape")
    expect(sheet(pg)).to_be_hidden()
    assert pg.evaluate("() => document.activeElement === document.querySelector('#wk-next .wk-next-acts [data-act=\"call\"]')")


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_after_a_saved_call_focus_lands_on_the_page_not_the_body(page_as, expect, viewport):
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    call(pg.locator("#wk-next"))
    expect(sheet(pg)).to_be_visible()
    sheet(pg).locator('[data-outcome="voicemail"]').click()
    expect(sheet(pg).locator('[data-act="change-outcome"]')).to_be_visible()
    pg.keyboard.press("Escape")
    expect(sheet(pg)).to_be_hidden()
    wait_week(pg)
    pg.wait_for_timeout(300)
    assert focus_is_on_the_page(pg), "focus fell to <body> at %d wide" % viewport["width"]


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_with_reduced_motion_the_call_sheet_takes_focus(page_as, expect, viewport):
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    pg.emulate_media(reduced_motion="reduce")
    pg.locator(NEXT_CALL).focus()
    pg.keyboard.press("Enter")
    expect(sheet(pg)).to_be_visible()
    assert pg.evaluate("() => !!document.activeElement.closest('#call-sheet')"), "focus is on <body>"


def test_a_menu_item_shows_a_real_focus_ring(page_as):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    pg.locator(NEXT_MORE).click()
    pg.locator(".menu").wait_for()
    pg.keyboard.press("ArrowDown")
    style = pg.evaluate("() => { const e = document.activeElement; const c = getComputedStyle(e);"
                        " return {item: e.classList.contains('menu-item'), style: c.outlineStyle, width: c.outlineWidth}; }")
    assert style["item"] and style["style"] == "solid" and style["width"] == "2px", style


# ── the task buttons ─────────────────────────────────────────────────────────────────────────────
def test_done_then_undo(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    choose(pg, node(pg, DANA), "done")
    done = pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)
    expect(done).to_be_visible()
    expect(toasts(pg)).to_contain_text("Done. Nothing logged.")
    expect(pg.locator("#week-count")).to_have_text("2 of 3 done")
    assert pg.locator('[data-task="%d"]' % DANA).count() == 1, "one node per task"
    done.locator('[data-act="reopen"]').click()                 # shown: it was done today
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_be_visible()
    expect(pg.locator("#summary")).to_contain_text("1 of 3 done")
    w = api(pg, "/api/bd/week")["week"]
    assert [t["status"] for t in w["tasks"] if t["id"] == DANA] == ["open"]


# ── the one-click Done on a row (Hanz, 2026-12-14: "a manual Done button ... quick access on the weekly
# list and on the individual contact") ────────────────────────────────────────────────────────────
# RJ logs a call, an email or a text, the row stays open by design (#1011: only Done closes a row), and he
# clears it with Done: one click on the row itself, the same as More > "Done" (POST /tasks/{id}/done,
# Undo through /reopen). A maintenance row has it too.
QUICK_DONE = '.wk-co-head [data-act="done"]'
QUICK_DONE_TITLE = "Mark this row done for this week. Nothing is logged."
PRAIRIE_NAME = "Prairie Ridge Builders LLC"


def test_a_row_has_a_one_click_done_beside_call_that_acts_as_the_menus(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    row = node(pg, DANA)
    btn = row.locator(QUICK_DONE)
    expect(btn).to_be_visible()
    expect(btn).to_have_attribute("aria-label", "Done for " + PRAIRIE_NAME)
    expect(btn).to_have_attribute("title", QUICK_DONE_TITLE)
    expect(btn).to_contain_text("Done")
    assert btn.evaluate("b => b.tagName") == "BUTTON" and btn.get_attribute("type") == "button"
    acts, text = open_more(pg, row)
    assert "done" in acts and "nothing to log" not in text, "the More menu keeps Done: %r %r" % (acts, text)
    logged = len(history(pg, DANA_C))
    btn.focus()
    pg.keyboard.press("Enter")                                   # a keyboard presses it too
    done = pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)
    expect(done).to_be_visible()
    expect(toasts(pg)).to_contain_text("Done. Nothing logged.")
    expect(done.locator(".wk-outcome")).to_have_text("Done by Avery Quill · Wed, Nov 4")
    expect(pg.locator("#week-count")).to_have_text("2 of 3 done")
    assert focus_is_on_the_page(pg), "focus fell to <body> after the row's Done"
    assert [r["status"] for r in week_json(pg)["rows"] if r["id"] == DANA] == ["done"]
    assert len(history(pg, DANA_C)) == logged, "nothing is logged"
    done.locator('[data-act="reopen"]').click()
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_be_visible()
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")
    expect(node(pg, DANA).locator(QUICK_DONE)).to_be_visible()


def test_done_names_who_pressed_it_from_its_own_answer_before_the_refresh(page_as, expect):
    """#1011: the done line reads "Done by Avery Quill" from the Done answer itself (applyRow), not only
    once the week's refresh lands. The refresh's GET /api/bd/week is held until the line is checked."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    held, week_get = [], re.compile(r".*/api/bd/week(\?.*)?$")
    def hold(route):
        held.append(route)
    pg.route(week_get, hold)
    node(pg, DANA).locator(QUICK_DONE).click()
    done = pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)
    expect(done.locator(".wk-outcome")).to_have_text("Done by Avery Quill · Wed, Nov 4")
    for _ in range(50):
        if held:
            break
        pg.wait_for_timeout(100)
    assert held, "the refresh's week GET was held while the line was read"
    expect(done.locator(".wk-outcome")).to_have_text("Done by Avery Quill · Wed, Nov 4")
    pg.unroute(week_get)
    for r in held:
        r.continue_()
    expect(done.locator(".wk-outcome")).to_have_text("Done by Avery Quill · Wed, Nov 4")


def test_next_up_has_the_one_click_done_too_maintenance_included(page_as, expect):
    """Hal's maintenance row is Next up and has Done (#1011); an email to him leaves it Next up, and
    its Done takes it off. Then Dana is Next up: her card has Done beside Custom cadence."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    log_by_api(pg, HAL_C, "email")
    reload_week(pg)
    hal = pg.locator('#wk-next [data-task="%d"] .wk-next-acts [data-act="done"]' % HAL)
    expect(hal).to_be_visible()
    expect(hal).to_have_attribute("aria-label", "Done for Kaw Valley Cold Storage")
    hal.click()
    expect(pg.locator('#wk-done [data-task="%d"][data-status="done"]' % HAL)).to_have_count(1)
    expect(pg.locator("#week-count")).to_have_text("2 of 3 done")
    btn = pg.locator('#wk-next [data-task="%d"] .wk-next-acts [data-act="done"]' % DANA)
    expect(btn).to_be_visible()
    expect(btn).to_have_attribute("aria-label", "Done for " + PRAIRIE_NAME)
    btn.click()
    expect(toasts(pg)).to_contain_text("Done. Nothing logged.")
    expect(pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)).to_have_count(1)
    expect(pg.locator("#week-count")).to_have_text("All 3 done")


def test_a_due_maintenance_row_has_the_one_click_done(env, page_as, expect):
    """Nora (due, never followed up) at a company of her own: a "Due now" row. It and Hal's maintenance
    Next up both have Done and Custom cadence (#1011: only Done closes a row; the 409 is gone). Nora's
    Done takes the row off while she is still due, names who pressed it, and Undo puts it back."""
    nora_elsewhere(env)
    pin_on_its_own_list(env, NORA_C)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    nora_row = pg.locator('#wk-due [data-task]').filter(has=pg.locator('[data-person="%d"]' % NORA_C))
    expect(nora_row).to_have_count(1)
    expect(nora_row.locator(QUICK_DONE)).to_be_visible()
    expect(nora_row.locator(QUICK_DONE)).to_have_attribute("aria-label", "Done for Osage Plains Brewing")
    expect(nora_row.locator(LINE_OFF)).to_be_visible()
    assert nora_row.locator('.wk-co-head [data-act="call"]').count() == 0, "no Call on the company line"
    expect(pg.locator('#wk-next .wk-next-acts [data-act="done"]')).to_be_visible()
    expect(node(pg, DANA).locator(QUICK_DONE)).to_be_visible()
    tid = int(nora_row.get_attribute("data-task"))
    nora_row.locator(QUICK_DONE).click()
    expect(toasts(pg)).to_contain_text("Done. Nothing logged.")
    done = pg.locator('#wk-done [data-task="%d"][data-status="done"]' % tid)
    expect(done.locator(".wk-outcome")).to_have_text("Done by Avery Quill · Wed, Nov 4")
    assert api(pg, "/api/bd/contacts/%d" % NORA_C)["contact"]["maintenance_due"] is True, "she is still due"
    done.locator('[data-act="reopen"]').click()
    expect(pg.locator('#wk-due [data-task="%d"][data-status="open"]' % tid)).to_have_count(1)


@pytest.mark.parametrize("email", [DEVON, EMERY], ids=["manager", "admin"])
def test_only_who_may_act_on_the_row_sees_the_one_click_done(page_as, expect, email):
    """The manager reads Avery's week and has no Done; the BD admin acts on it and has one."""
    _, pg = page_as("/bd/?owner=1", email)
    wait_week(pg)
    btn = node(pg, DANA).locator(QUICK_DONE)
    if email == DEVON:
        assert pg.locator('#main [data-act="done"]').count() == 0, "a read-only viewer has no Done"
    else:
        expect(btn).to_be_visible()
        btn.click()
        expect(pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)).to_have_count(1)


@pytest.mark.parametrize("viewport", [PHONE, {"width": 375, "height": 812}, {"width": 320, "height": 700}],
                         ids=["390", "375", "320"])
def test_on_a_phone_the_one_click_done_shows_as_an_icon_and_the_row_fits(env, page_as, expect, viewport):
    """Not hidden on a phone (the row's More is): a 44px check icon, named for the company, inside the
    row; nothing scrolls sideways, even with a long company name; one tap closes the row."""
    add_sue(env, long_name=True)
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    settled(pg)
    row = node(pg, DANA)
    btn = row.locator(QUICK_DONE)
    expect(btn).to_be_visible()
    expect(btn).to_have_attribute("aria-label", "Done for " + LONG_NAME)
    assert btn.inner_text().strip() == "", "icon only on a phone"
    b = btn.bounding_box()
    assert b["width"] >= 44 - 0.5 and b["height"] >= 44 - 0.5, b
    card = pg.locator("#wk-rest .card").bounding_box()
    assert b["x"] + b["width"] <= card["x"] + card["width"] + 0.5, (b, card)
    def apart(p, q):
        return (p["x"] + p["width"] <= q["x"] + 0.5 or q["x"] + q["width"] <= p["x"] + 0.5 or
                p["y"] + p["height"] <= q["y"] + 0.5 or q["y"] + q["height"] <= p["y"] + 0.5)
    off = row.locator('.wk-co-head [data-act="snooze"]').bounding_box()
    assert apart(b, off), ("Done and Custom cadence overlap", b, off)
    for sel in (".wk-co-name", ".wk-co-first", ".wk-pill .pill", ".wk-reason"):
        for x in row.locator(".wk-co-head " + sel).all():
            if x.is_visible():
                assert apart(b, x.bounding_box()), ("Done covers " + sel, b)
    assert sideways(pg) <= 1, "scrolls sideways at %d" % viewport["width"]
    btn.click()
    expect(toasts(pg)).to_contain_text("Done. Nothing logged.")
    pg.wait_for_selector('[data-task="%d"][data-status="done"]' % DANA, state="attached", timeout=10000)
    pg.wait_for_timeout(300)
    assert focus_is_on_the_page(pg), "focus fell to <body> at %d" % viewport["width"]


# ── the company line (Hanz, 2026-12-15: "remove the call icon on the company container. So the call icon
# would be for the contacts only"; "quick access buttons for the weekly list ... make these containers
# wider so we could fit the buttons") ───────────────────────────────────────────────────────────────
# The line holds Custom cadence (#1107; it replaced Not this week), Done and More; pressing it opens its people, and each person keeps a
# Call. The lists run the page's full width, under the "Next steps to confirm" panel, which sits beside
# Next up, so both buttons keep their words from 1280 up. Next up keeps its Call: it dials one person.
WIDE = {"width": 1600, "height": 1000}
LINE_OFF = '.wk-co-head [data-act="snooze"]'


@pytest.mark.parametrize("viewport", [DESKTOP, WIDE], ids=["1280", "1600"])
def test_the_company_line_has_custom_cadence_and_done_in_words_and_no_call(env, page_as, expect, viewport):
    sue = add_sue(env)
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    settled(pg)
    expect(pg.locator("#wk-tray")).to_be_visible()               # the Next steps to confirm panel is open
    row = node(pg, DANA)
    head = row.locator(".wk-co-head")
    assert head.locator('[data-act="call"], a[href^="tel:"]').count() == 0, "no Call on the company line"
    off, done, more = (head.locator('[data-act="%s"]' % a) for a in ("snooze", "done", "more"))
    for b in (off, done, more):
        expect(b).to_be_visible()
    expect(off).to_have_attribute("aria-label", "Custom cadence for " + PRAIRIE_NAME)
    expect(done).to_have_attribute("aria-label", "Done for " + PRAIRIE_NAME)
    assert (off.inner_text().strip(), done.inner_text().strip()) == ("Custom cadence", "Done"), "with their words"
    assert pg.get_by_text("Not this week").count() == 0, "the old button is gone"
    # Coloured (Hanz, 2026-12-15): Done in ledger green, Custom cadence in caution bronze (bd.css .btn-ok, .btn-warn).
    colour = lambda b: b.evaluate("el => getComputedStyle(el).color")
    assert (colour(off), colour(done)) == ("rgb(122, 92, 0)", "rgb(15, 123, 52)"), "bronze Custom cadence, green Done"
    for b in (off, done):
        assert b.evaluate("el => el.scrollWidth <= el.clientWidth"), "a button's words are cut"
    o, d, m = (b.bounding_box() for b in (off, done, more))
    mid = lambda x: x["y"] + x["height"] / 2
    assert o["x"] + o["width"] <= d["x"] and d["x"] + d["width"] <= m["x"], "Custom cadence, Done, More"
    assert abs(mid(o) - mid(d)) <= 2 and abs(mid(d) - mid(m)) <= 2, "on one line"
    expect(pg.locator(NEXT_CALL)).to_be_visible()                # Next up dials its named person
    # Pressing the line still opens its people; each person's line keeps its own Call and More.
    row.locator(".wk-co-head .wk-co-name").click()
    for pid, tel in ((DANA_C, "tel:+19135550101"), (sue, "tel:+19135550107")):
        person = row.locator('[data-person="%d"]' % pid)
        expect(person.locator('[data-act="call"]')).to_have_attribute("href", tel)
        expect(person.locator('[data-act="more"]')).to_be_visible()
    assert row.locator('.wk-co-body [data-act="snooze"], .wk-co-body [data-act="done"]').count() == 0, \
        "the opened row does not repeat the line's buttons"


@pytest.mark.parametrize("viewport", [DESKTOP, WIDE], ids=["1280", "1600"])
def test_the_company_list_uses_the_full_width_with_the_panel_beside_next_up(page_as, viewport):
    """The list used to stop at the panel's column, leaving the space under the panel empty: now it runs
    to the content's right edge (the progress card's), and the panel sits beside Next up, above it."""
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    settled(pg)
    content = pg.locator("#summary").bounding_box()
    for sel in ("#wk-rest .card:visible", "#wk-done .card:visible"):
        box = pg.locator(sel).first.bounding_box()
        assert abs(box["x"] - content["x"]) <= 2, (sel, box, content)
        assert abs(box["x"] + box["width"] - (content["x"] + content["width"])) <= 2, (sel, box, content)
    tray, nxt = pg.locator("#wk-tray").bounding_box(), pg.locator("#wk-next").bounding_box()
    rest = pg.locator("#wk-rest").bounding_box()
    assert tray["x"] >= nxt["x"] + nxt["width"] - 1, "the panel sits beside Next up"
    assert tray["y"] + tray["height"] <= rest["y"] + 1, "and above the list"
    assert sideways(pg) <= 1


@pytest.mark.parametrize("viewport", [DESKTOP, WIDE], ids=["1280", "1600"])
def test_a_done_rows_company_sits_beside_its_icon_on_a_full_width_list(page_as, viewport):
    """Priya's row in Done this week: the company and its people start just right of the row's icon (the
    16px gap), never centred in the middle of a full-width list."""
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    settled(pg)
    row = pg.locator('#wk-done [data-task="%d"]' % PRIYA)
    av = row.locator(".avatar").bounding_box()
    for sel in (".who-name", ".who-sub"):
        b = row.locator(sel).bounding_box()
        assert b["x"] - (av["x"] + av["width"]) <= 16 + 1, (sel, b, av)


@pytest.mark.parametrize("state", ["next-up", "end-of-week"])
def test_the_panel_beside_next_up_never_pushes_the_lists_down(page_as, expect, state):
    """At 1280 the "Next steps to confirm" panel sits beside the first card (Next up, or the end-of-week
    card once all 3 are done) and is never taller than it: the list under them starts right under the
    card, with no empty block, and opening a step in the panel does not move the list. A longer panel
    scrolls inside its own box."""
    _, pg = page_as("/bd/", AVERY, DESKTOP)
    wait_week(pg)
    if state == "end-of-week":
        mark_done(pg, HAL)
        assert post_status(pg, "/api/bd/tasks/%d/done" % DANA) == {"ok": True}
        reload_week(pg)
        expect(pg.locator("#week-count")).to_have_text("All 3 done")
    settled(pg)
    under = "#wk-rest" if state == "next-up" else "#wk-done"
    expect(pg.locator("#wk-tray .wk-tray-line").first).to_be_visible()

    def check():
        first, nxt = pg.locator("#wk-next").bounding_box(), pg.locator(under).bounding_box()
        tray = pg.locator("#wk-tray").bounding_box()
        assert nxt["y"] - (first["y"] + first["height"]) <= 16, ("an empty block under the first card", first, nxt)
        # (+4: the panel's box reaches 3px past its cell, so focus rings at its edge are not clipped)
        assert tray["y"] + tray["height"] <= first["y"] + first["height"] + 4, ("the panel runs past the card", tray, first)
        return nxt["y"]
    y0 = check()
    pg.locator("#wk-tray .wk-tray-line").first.click()
    expect(pg.locator("#wk-tray .wk-tray-body")).to_be_visible()
    pg.wait_for_timeout(400)
    settled(pg)
    assert abs(check() - y0) <= 1, "opening a step moved the list"
    body = pg.locator("#wk-tray .wk-tray-body")
    expect(body.locator("button").first).to_be_visible()
    assert sideways(pg) <= 1


def test_the_lines_custom_cadence_keeps_focus_by_the_list_when_next_up_has_no_phone(env, page_as, expect):
    """Next up (Hal, and Nora under him) has no phone number, so it has no Call to take focus, and every
    row is closed. The line's Custom cadence, by keyboard alone (#1107: Enter opens the picker with focus
    on its first choice, Enter takes it), leaves focus on that row's Undo in "Taken off this week", by
    the list, never on the page's heading at the top."""
    run_sql(env[1], "update contacts set phone = null where id in (%s, %s)", (HAL_C, NORA_C))
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator('#wk-next [data-act="call"]')).to_have_count(0)
    node(pg, DANA).locator(LINE_OFF).focus()
    pg.keyboard.press("Enter")
    expect(pg.locator(".cc-dialog")).to_be_visible()
    pg.wait_for_function("() => document.activeElement && document.activeElement.dataset.cc === '1_week'")
    pg.keyboard.press("Enter")
    expect(toasts(pg)).to_contain_text(cadence_toast(PRAIRIE_NAME))
    pg.wait_for_timeout(300)
    assert pg.evaluate("() => document.activeElement.tagName") != "H1", "focus went to the page heading"
    assert pg.evaluate("() => { const a = document.activeElement; return a.dataset.act + ' ' +"
                       " a.closest('[data-task]').dataset.task; }") == "reopen %d" % DANA


@pytest.mark.parametrize("viewport", [PHONE, {"width": 375, "height": 812}, {"width": 320, "height": 700}],
                         ids=["390", "375", "320"])
def test_on_a_phone_next_ups_call_shows_its_whole_number_beside_done(page_as, expect, viewport):
    """Dana is Next up (Hal's row marked Done): her card's Call keeps its whole label and phone number,
    even at 320 beside the Done icon and More; every button is a 44px target inside the card, none on
    another."""
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    mark_done(pg, HAL)
    reload_week(pg)
    settled(pg)
    call_btn = pg.locator(NEXT_CALL)
    expect(call_btn).to_contain_text("913-555-0101")
    assert call_btn.evaluate("el => el.scrollWidth <= el.clientWidth"), "Call's label is cut"
    card = pg.locator("#wk-next .wk-next").bounding_box()
    boxes = []
    for sel in (NEXT_CALL, '#wk-next .wk-next-acts [data-act="done"]', NEXT_MORE):
        b = pg.locator(sel).bounding_box()
        assert b["width"] >= 44 - 0.5 and b["height"] >= 44 - 0.5, (sel, b)
        assert b["x"] + b["width"] <= card["x"] + card["width"] + 0.5, (sel, b, card)
        boxes.append(b)
    for i, p in enumerate(boxes):
        for q in boxes[i + 1:]:
            assert (p["x"] + p["width"] <= q["x"] + 0.5 or q["x"] + q["width"] <= p["x"] + 0.5 or
                    p["y"] + p["height"] <= q["y"] + 0.5 or q["y"] + q["height"] <= p["y"] + 0.5), (p, q)
    assert sideways(pg) <= 1


def test_custom_cadence_on_the_company_line_takes_the_row_off_with_undo(env, page_as, expect):
    """The line's Custom cadence (#1107): the row comes off (not done) and reads "Back the week of Nov 9",
    the list does not refill, and the toast's Undo puts it back."""
    add_sue(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    total = pg.locator("[data-task]").count()
    node(pg, DANA).locator(LINE_OFF).click()
    pick_cadence(pg)
    expect(toasts(pg)).to_contain_text(cadence_toast(PRAIRIE_NAME))
    expect(pg.locator('#wk-done [data-task="%d"][data-status="snoozed"]' % DANA)).to_contain_text(BACK_NOV_9)
    assert focus_is_on_the_page(pg), "focus fell to <body> after the line's Custom cadence"
    assert [r["status"] for r in week_json(pg)["rows"] if r["id"] == DANA] == ["snoozed"]
    assert pg.locator("[data-task]").count() == total and "1 of 3 done" in summary(pg)
    toasts(pg).get_by_role("button", name="Undo").click()
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_be_visible()
    expect(node(pg, DANA).locator(LINE_OFF)).to_be_visible()


@pytest.mark.parametrize("viewport", [{"width": 375, "height": 812}, {"width": 320, "height": 700}], ids=["375", "320"])
def test_on_a_phone_the_company_lines_buttons_are_named_icons(env, page_as, expect, viewport):
    """Only a phone draws them as icons: 48px targets named for the company, inside the card, nothing
    scrolling sideways; still no Call on the line, and the people inside keep theirs."""
    add_sue(env, long_name=True)
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    settled(pg)
    row = node(pg, DANA)
    head = row.locator(".wk-co-head")
    assert head.locator('[data-act="call"], a[href^="tel:"]').count() == 0
    card = pg.locator("#wk-rest .card").bounding_box()
    for act, name in (("snooze", "Custom cadence for "), ("done", "Done for ")):
        b = head.locator('[data-act="%s"]' % act)
        expect(b).to_be_visible()
        expect(b).to_have_attribute("aria-label", name + LONG_NAME)
        assert b.inner_text().strip() == "", "icon only on a phone"
        box = b.bounding_box()
        assert box["width"] >= 44 - 0.5 and box["height"] >= 44 - 0.5, box
        assert box["x"] + box["width"] <= card["x"] + card["width"] + 0.5, (act, box, card)
    assert sideways(pg) <= 1
    row.locator('[data-act="toggle"]').click()
    expect(row.locator('[data-person] [data-act="call"]')).to_have_count(2)


def test_custom_cadence_from_the_menu_takes_one_off_and_the_list_never_refills(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    total = pg.locator("[data-task]").count()
    choose(pg, node(pg, DANA), "snooze")
    pick_cadence(pg)
    expect(toasts(pg)).to_contain_text(cadence_toast(PRAIRIE_NAME))
    expect(pg.locator('#wk-done [data-task="%d"][data-status="snoozed"]' % DANA)).to_contain_text(BACK_NOV_9)
    expect(pg.locator(".dot.is-off")).to_have_count(1)
    pg.wait_for_timeout(400)
    assert pg.locator("[data-task]").count() == total, "taking one off must not pull in a new one"
    assert "1 of 3 done" in summary(pg), "taking one off is not done"
    pg.locator('#wk-done [data-task="%d"] [data-act="reopen"]' % DANA).click()
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_be_visible()


def test_not_the_right_person_from_the_menu_flags_the_contact_and_leaves_the_row_open(page_as, expect):
    """Dana is the only person at Prairie Ridge: marked not the right person, she needs confirming, the
    toast says nobody is left to call there, and the row stays open until Done (#1011)."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    assert api(pg, "/api/bd/contacts/%d" % DANA_C)["contact"]["confirmed"] is True
    choose(pg, node(pg, DANA), "nrp")
    expect(sheet(pg).locator('[data-field="nrp"]')).to_be_visible()
    expect(sheet(pg).locator(".call-nrp-note")).to_have_text("An assistant will check.")
    sheet(pg).locator('[data-field="nrp"]').fill("Ask for the estimator, Jo Pell.")
    expect(sheet(pg).locator('[data-act="rec-confirm"]')).to_have_text("Save")
    sheet(pg).locator('[data-act="rec-confirm"]').click()
    expect(toasts(pg)).to_contain_text("Marked as needs confirming. Nobody is left to call there.")
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    assert "1 of 3 done" in summary(pg)
    c = api(pg, "/api/bd/contacts/%d" % DANA_C)["contact"]
    assert c["confirmed"] is False
    assert "Ask for the estimator, Jo Pell." in (c["notes"] or "")


def test_the_wrong_person_fallback_with_no_task_confirms_the_contact(page_as, expect):
    """The call sheet opened with no task (Dana Whitlow, the seed's one confirmed contact): Wrong
    person marks her as needs confirming through the confirm route, keeps the note as a note, and
    leaves her task alone (the task route is not used)."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    assert api(pg, "/api/bd/contacts/%d" % DANA_C)["contact"]["confirmed"] is True
    pg.evaluate("() => BDCall.open({contact: {id: %d, name: 'Dana Whitlow', phone: '913-555-0101'}, mode: 'nrp'})" % DANA_C)
    expect(sheet(pg).locator('[data-field="nrp"]')).to_be_visible()
    expect(sheet(pg)).to_contain_text("An assistant will check.")
    sheet(pg).locator('[data-field="nrp"]').fill("She moved to the Lenexa office.")
    sheet(pg).locator('[data-act="rec-confirm"]').click()
    expect(toasts(pg)).to_contain_text("Marked as needs confirming.")
    assert api(pg, "/api/bd/contacts/%d" % DANA_C)["contact"]["confirmed"] is False
    notes = [i for i in history(pg, DANA_C) if i["kind"] == "note"]
    assert [n["summary"] for n in notes] == ["She moved to the Lenexa office."]
    w = api(pg, "/api/bd/week")["week"]
    assert [t["status"] for t in w["tasks"] if t["id"] == DANA] == ["open"], "no task, so no task closed"


def press_another(pg, expect, company):
    """Press Give me another and wait for its toast naming `company` (#1016: one company a press)."""
    btn = pg.locator("#ten-more-btn")
    expect(btn).to_have_text("Give me another")
    btn.click()
    expect(toasts(pg)).to_contain_text(company + " added below.")
    expect(btn).not_to_have_attribute("aria-busy", "true")
    # Focus stays on the button, so pressing again needs no Tab or scroll back to it.
    expect(btn).to_be_focused()


def test_give_me_another_names_the_company_this_press_added(page_as, expect):
    """#1016: the toast names the company the press added, read off the answer's task_id, not the first
    row the page had not drawn. Another press (Avery on her phone) adds Bluestem Logistics behind this
    page's back; pressing here adds Cottonwood & Sons Paving, and the toast says so."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    assert post_status(pg, "/api/bd/week/ten-more") == {"ok": True}
    press_another(pg, expect, "Cottonwood & Sons Paving")
    expect(toasts(pg)).not_to_contain_text("Bluestem Logistics added below.")
    expect(pg.locator(".wk-extra .wk-co-name")).to_have_text(["Bluestem Logistics", "Cottonwood & Sons Paving"])


def test_give_me_another_adds_one_company_a_press_and_never_moves_the_10(page_as, expect):
    """#1016: the button reads "Give me another"; each press adds ONE row, the next by score (Lena's
    Bluestem Logistics, 68, then Marisa's Cottonwood & Sons Paving, 58), to one "Extra companies" list;
    "1 of 3 done" never moves; a third press says everyone is covered. Nora is due, but Give me another
    never adds a maintenance follow-up (#859)."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator(".wk-extra")).to_have_count(0)
    press_another(pg, expect, "Bluestem Logistics")
    extra = pg.locator(".wk-extra")
    expect(extra).to_have_count(1)
    expect(extra.locator(".section-title")).to_have_text("Extra companies")
    expect(extra.locator(".wk-co-name")).to_have_text(["Bluestem Logistics"])
    expect(extra.locator(".section-meta")).to_have_text("0 of 1 extra done")
    assert "1 of 3 done" in summary(pg)
    press_another(pg, expect, "Cottonwood & Sons Paving")
    # Each press closes the last press's toast, so a phone's stack never covers the button.
    # (counted now: an expect would wait out the first toast's own 4 seconds)
    assert pg.locator("#bd-toasts .toast:not(.toast-out)", has_text="added below").count() == 1
    expect(extra).to_have_count(1)
    expect(extra.locator(".wk-co-name")).to_have_text(["Bluestem Logistics", "Cottonwood & Sons Paving"])
    firsts = [t.strip() for t in extra.locator(".wk-co-first").all_inner_texts()]
    assert firsts == ["Lena Ortiz · Facilities Director", "Marisa Cole · Owner"], firsts
    expect(extra.locator(".section-meta")).to_have_text("0 of 2 extra done")
    assert "to get ahead" not in pg.inner_text("#main")
    w = week_json(pg)
    assert len([b for b in w["batches"] if b["kind"] == "ten_more"]) == 1, "every press joins one list"
    assert [t for t in w["tasks"] if t["kind"] == "maintenance"] == [t for t in w["tasks"] if t["id"] == HAL]
    assert NORA_C not in [t["contact"]["id"] for t in w["tasks"]]
    assert pg.locator("#wk-due").count() == 0 and pg.locator(".wk-extra .wk-maint").count() == 0
    s = summary(pg)
    assert "1 of 3 done" in s and DUE_ONE in s, s
    pg.locator("#ten-more-btn").click()
    expect(pg.locator(".wk-ten-msg")).to_have_text("Everyone on your list is already covered this week.")
    # The last press's toast is closed, so on a phone it never sits over the sentence under the button.
    assert pg.locator("#bd-toasts .toast:not(.toast-out)", has_text="added below").count() == 0
    expect(pg.locator("#ten-more-btn")).to_be_focused()
    expect(extra.locator(".wk-co-name")).to_have_count(2)
    assert "1 of 3 done" in summary(pg)


# ── the pace bar (#1013): companies marked Done, coloured and worded by its state ──────────────────
PACE_FILL = {"ahead": "rgb(15, 123, 52)", "close": "rgb(245, 158, 11)", "behind": "rgb(186, 26, 26)"}
PACE_WORD = {"ahead": "Ahead", "close": "Close", "behind": "Behind"}


def pace_is(pg, expect, state, caption):
    """The bar wears `state` (its class, its fill colour, its pill's word) and the caption reads `caption`."""
    expect(pg.locator("#pace-caption")).to_have_text(caption)
    expect(pg.locator("#pace-state")).to_have_text(PACE_WORD[state])
    expect(pg.locator(".wk-bar")).to_have_class(re.compile(r"\bis-%s\b" % state))
    fill = pg.locator(".wk-bar .progress-fill").evaluate("el => getComputedStyle(el).backgroundColor")
    assert fill == PACE_FILL[state], (state, fill)


def test_the_pace_bar_counts_companies_done_and_turns_red_amber_green(env, page_as, expect):
    """Avery counts from Mon Nov 2 (read Wed Nov 4): the goal is 520 x 60 / 365 = 85.5, so 85, and Today's
    pace is 4.3. Priya's row (Done Nov 3) is 1: red, Behind. Done on Hal and Dana is 3, still Behind (30%
    under). Give me another adds Lena and Marisa: Done on one is 4, less than 10% under: amber, Close. The
    other is 5: green, Ahead. Undo takes one back out: Close again. A call logged between never moves it."""
    _base, url, _b = env
    run_sql(url, "update users set pace_start = '2026-11-02' where id = 1")
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    pace_is(pg, expect, "behind", "1 of 85 companies done since Nov 2 · 8 weeks left")
    expect(pg.locator(".progress-mark-label")).to_have_text("Today's pace: 4.3")
    for t in (HAL, DANA):
        mark_done(pg, t)
    log_by_api(pg, DANA_C, "meeting")
    reload_week(pg)
    pace_is(pg, expect, "behind", "3 of 85 companies done since Nov 2 · 8 weeks left")
    press_another(pg, expect, "Bluestem Logistics")
    press_another(pg, expect, "Cottonwood & Sons Paving")
    extra = [t["id"] for t in week_json(pg)["tasks"] if t["id"] not in (HAL, DANA, PRIYA)]
    assert len(extra) == 2, extra
    mark_done(pg, extra[0])
    reload_week(pg)
    pace_is(pg, expect, "close", "4 of 85 companies done since Nov 2 · 8 weeks left")
    expect(pg.locator("#pace-words")).to_have_text("1 company short of Today's pace.")
    mark_done(pg, extra[1])
    reload_week(pg)
    pace_is(pg, expect, "ahead", "5 of 85 companies done since Nov 2 · 8 weeks left")
    expect(pg.locator("#week-count")).to_have_text("All 3 done")      # Give me another never moves N of 10
    assert post_status(pg, "/api/bd/tasks/%d/reopen" % extra[1]) == {"ok": True}
    reload_week(pg)
    pace_is(pg, expect, "close", "4 of 85 companies done since Nov 2 · 8 weeks left")


def test_the_caption_says_what_was_done_before_the_crm(env, page_as, expect):
    """#1014 (P7): Avery counts from Nov 2 with 20 done before the CRM: 1 Done row plus 20 is 21 of 85, well
    over Today's pace of 4.3 (green), and the caption says where the 20 come from. At 0 it says nothing of it."""
    _base, url, _b = env
    run_sql(url, "update users set pace_start = '2026-11-02', done_before_crm = 20 where id = 1")
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    pace_is(pg, expect, "ahead", "21 of 85 companies done since Nov 2 · includes 20 done before the CRM · 8 weeks left")
    assert week_json(pg)["pace"]["done_before_crm"] == 20
    run_sql(url, "update users set done_before_crm = 0 where id = 1")
    reload_week(pg)
    pace_is(pg, expect, "behind", "1 of 85 companies done since Nov 2 · 8 weeks left")


def test_the_pace_word_shows_on_a_phone(env, page_as, expect):
    _, pg = page_as("/bd/", AVERY, viewport=PHONE)
    wait_week(pg)
    expect(pg.locator("#pace-state")).to_be_visible()
    expect(pg.locator("#pace-state")).to_have_text("Behind")
    box = pg.locator("#pace-state").bounding_box()
    assert box and box["x"] + box["width"] <= PHONE["width"], box


def test_the_tray_follow_up_meets_not_built_yet(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    item = pg.locator('#wk-tray .wk-tray-item[data-contact="%d"]' % PRIYA_C)
    item.locator('[data-act="tray-open"]').click()
    body = item.locator(".wk-tray-body")
    expect(body).to_contain_text("Send a follow-up?")
    body.locator('[data-act="fu-pick"][data-ch="email"]').click()
    expect(body.locator(".field-error")).to_have_text(NOT_BUILT)
    assert pg.locator("#call-sheet").count() == 0 or pg.locator("#call-sheet").is_hidden()


# ── who sees what ────────────────────────────────────────────────────────────────────────────────
def test_a_manager_is_asked_whose_week_then_sees_it_read_only(page_as, expect):
    _, pg = page_as("/bd/", DEVON)
    expect(pg.locator("#week-sub")).to_have_text("Choose whose week to look at.")
    assert re.fullmatch(r"Good (morning|afternoon|evening), Devon", pg.inner_text("#wk-greeting").strip())
    expect(pg.locator("[data-pick]")).to_have_count(2)
    assert pg.locator("[data-pick]").all_inner_texts() == ["Avery Quill", "Blair Fenn"], "the active salespeople"
    assert pg.locator("#summary").is_hidden() and pg.locator("[data-task]").count() == 0
    pg.locator("[data-pick]", has_text="Avery Quill").click()
    expect(pg.locator("#wk-greeting")).to_have_text("Avery's week")
    wait_week(pg)
    assert "owner=1" in pg.url
    for sel in ['[data-act="call"]', '[data-act="more"]', '[data-act="snooze"]', '[data-act="done"]',
                '[data-act="reopen"]', "#ten-more-btn", '[data-act="tray-confirm"]', '[data-act="run-weekly"]']:
        assert pg.locator(sel).count() == 0, sel
    assert pg.locator('#main a[href^="tel:"]').count() == 0, "no call links for a manager"
    expect(pg.locator('#wk-rest [data-task="%d"]' % DANA)).to_contain_text("Priority 82")
    assert pg.locator("#owner-pick").input_value() == "1"


def test_the_admin_runs_the_weekly_batch_from_this_week(env, page_as, expect):
    """Blair's week emptied first, so This Week shows the admin its manual run (POST
    /api/bd/admin/weekly/run). The batch it builds is Blair's own people: in the seed she owns Rory
    Sandell, Theo Banks, Owen Pratt, Sam Achebe and D. Whitlow (a flagged duplicate)."""
    _base, url, _b = env
    run_sql(url, "delete from tasks where batch_id = 202")
    run_sql(url, "delete from task_batches where id = 202")
    _, pg = page_as("/bd/?owner=2", EMERY)
    run = pg.locator('[data-act="run-weekly"]')
    expect(run).to_have_text("Make this week's list now")
    expect(pg.locator(".wk-empty")).to_contain_text("Nothing on the list this week.")
    run.click()
    expect(toasts(pg)).to_contain_text("This week's list is ready.")
    wait_week(pg)
    pg.wait_for_selector("[data-task]")
    shown = {t.strip() for t in pg.locator("[data-task] [data-person] .wk-p-name").evaluate_all("els => els.map(e => e.textContent)")}
    if pg.locator("#wk-next-name").count():
        shown.add(pg.inner_text("#wk-next-name").strip())
    blairs = {"Rory Sandell", "Theo Banks", "Owen Pratt", "Sam Achebe", "D. Whitlow"}
    assert shown and shown <= blairs, shown
    w = api(pg, "/api/bd/week?owner=2")["week"]
    assert [b["kind"] for b in w["batches"]] == ["friday"]
    assert w["week_start"] == "2026-11-02"


def test_a_manager_never_sees_the_manual_run(env, page_as, expect):
    _base, url, _b = env
    run_sql(url, "delete from tasks where batch_id = 202")
    run_sql(url, "delete from task_batches where id = 202")
    _, pg = page_as("/bd/?owner=2", DEVON)
    expect(pg.locator(".wk-empty")).to_contain_text("Nothing on the list this week.")
    assert pg.locator('[data-act="run-weekly"]').count() == 0


def test_the_assistant_lands_on_contacts(page_as, expect):
    """Her BD home (#810: the Contacts page itself, no longer a page saying it is coming)."""
    p, pg = page_as("/bd/", CASEY)
    pg.wait_for_url(re.compile(r".*/bd/contacts\.html(\?.*)?$"), timeout=10000)
    pg.locator("#ct-list .ct-acct").first.wait_for(timeout=15000)
    expect(pg.locator("main h1")).to_have_text("Contacts")
    assert "The Contacts page is coming." not in pg.locator("#main").inner_text()
    # This Week was replaced in the history, so Back goes to where the tab was before (here the
    # browser's blank page), never back to /bd/ and its redirect.
    pg.go_back()
    assert "/bd/" not in pg.url, pg.url
    # When the redirect lands while /bd/ is still loading, the browser cancels the rest of that load:
    # the one request that may be reported as failed, and it is the redirect itself, not an error.
    p.errors[:] = [e for e in p.errors if e != "failed /bd/"]


# ── widths ───────────────────────────────────────────────────────────────────────────────────────
def test_on_a_phone_the_week_fits_and_the_call_sheet_is_a_bottom_sheet(page_as, expect):
    _, pg = page_as("/bd/", AVERY, PHONE)
    wait_week(pg)
    over = sideways(pg)
    assert over <= 1, "scrolls sideways by %dpx" % over
    assert pg.locator("#wk-tray").is_hidden(), "on a phone the tray is a banner"
    # Priya's missed call, and Dana's on her open row (#1011: a logged call leaves a row open, so the
    # tray reads open rows too).
    expect(pg.locator("#wk-tray-banner")).to_contain_text("2 next steps to confirm")
    pg.locator("#wk-next .wk-call").click()
    expect(sheet(pg)).to_be_visible()
    pg.wait_for_timeout(400)                                    # the slide in
    box = sheet(pg).bounding_box()
    assert abs(box["y"] + box["height"] - PHONE["height"]) <= 2, "a bottom sheet sits on the bottom edge"
    assert box["width"] >= PHONE["width"] - 1
    for k in ("answered", "voicemail", "no_answer", "wrong"):
        b = sheet(pg).locator('[data-outcome="%s"]' % k).bounding_box()
        assert b["y"] >= 0 and b["y"] + b["height"] <= PHONE["height"], "%s is off screen" % k


@pytest.mark.parametrize("viewport", [TABLET, DESKTOP], ids=["820", "1280"])
def test_nothing_scrolls_sideways(page_as, viewport):
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    over = sideways(pg)
    assert over <= 1, "scrolls sideways by %dpx at %d wide" % (over, viewport["width"])
    if viewport is DESKTOP:
        assert pg.locator("#wk-tray").is_visible(), "at 1280 the tray sits beside Next up"
        tray, nxt = pg.locator("#wk-tray").bounding_box(), pg.locator("#wk-next").bounding_box()
        assert tray["x"] >= nxt["x"] + nxt["width"] - 1


# ── carried over from BD's test_e2e_week, on the fixture seed ───────────────────────────────────
# BD's fictional week pinned two maintenance contacts and held ten BD tasks; the seed's week pins one
# (Hal) and holds two (Dana open, Priya done), and a second (Nora) is pinned on a list of her own. The rules are
# BD's; the numbers are the seed's, worked by hand.

def _add_tasks(url, *rows):
    """Extra tasks on Avery's Friday batch 201: (contact id, kind, status)."""
    for cid, kind, status in rows:
        run_sql(url, "insert into tasks (batch_id, contact_id, kind, score, reason, reasons, status, snoozed_until,"
                     " done_at) values (201, %s, %s, 10, 'Seeded for a test.', %s, %s, %s, %s)",
                (cid, kind, ["Seeded for a test"], status, "2026-11-09" if status == "snoozed" else None,
                 "2026-11-03T18:00:00+00:00" if status == "done" else None))


@pytest.mark.parametrize("email, path", [(AVERY, "/bd/"), (EMERY, "/bd/?owner=1")], ids=["salesperson", "admin"])
def test_the_tracker_fills_from_the_left(env, page_as, email, path):
    """Done dots first, then to do, then taken off, whatever order the server lists the tasks in.
    The Maintenance row is Hal (to do); the New row is Priya (done, task 303), then Marisa (taken off)
    and Lena (to do) added after her: the server's order is d, o, t and the row must read d, t, o."""
    _base, url, _b = env
    _add_tasks(url, (23, "new", "snoozed"), (27, "new", "open"))
    _, pg = page_as(path, email)
    wait_week(pg)
    assert dot_rows(pg) == ["t", "dto", "t"], dot_rows(pg)


def test_the_tracker_counts_every_row_of_the_10(page_as, expect):
    """"N of 10 done", the dots and their label count every row of the 10, the maintenance row
    included (#859), its dot first; "Due now: N maintenance account(s)" under the headline counts the
    open maintenance rows and goes when none is left."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    w = week_json(pg)
    assert (w["done_count"], w["total"], w["due_count"]) == (1, 3, 1)
    dots = pg.locator("[data-dot-task]").evaluate_all("els => els.map(e => e.dataset.dotTask)")
    assert dots == [str(HAL), str(PRIYA), str(DANA)], "Maintenance, then New, then Follow-ups"
    assert pg.locator(".wk-dots").get_attribute("aria-label") == \
        "1 of 3 done: 0 of 1 maintenance, 1 of 1 new, 0 of 1 follow-ups"
    expect(pg.locator(".dots-legend").first).to_have_text("Maintenance: 0 of 1")
    line = pg.locator("#summary #wk-due-line")
    expect(line).to_have_text(DUE_ONE)
    assert line.bounding_box()["y"] >= pg.locator("#week-count").bounding_box()["y"], "under the headline"
    # A voicemail on Next up (Hal) leaves his row open (#1011): the line stays, still 1 of 3. Its Done
    # takes it off: the line goes, 2 of 3.
    call(pg.locator("#wk-next"))
    sheet(pg).locator('[data-outcome="voicemail"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as Voicemail")
    sheet(pg).locator('[data-act="close"]').click()
    expect(sheet(pg)).to_be_hidden()
    expect(line).to_have_text(DUE_ONE)
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")
    pg.locator('#wk-next [data-task="%d"] .wk-next-acts [data-act="done"]' % HAL).click()
    expect(pg.locator("#wk-due-line")).to_have_count(0)
    expect(pg.locator("#week-count")).to_have_text("2 of 3 done")
    assert pg.locator("[data-dot-task]").count() == 3
    nxt = pg.locator("#wk-next [data-task]")
    expect(nxt).to_have_attribute("data-task", str(DANA))
    assert nxt.locator("p.wk-next-stays").count() == 0, "the stays line belongs to a pinned task only"
    expect(nxt.locator('[data-act="snooze"]')).to_be_visible()
    nxt.locator('[data-act="more"]:visible').first.click()
    pg.locator('.menu [data-act="done"]').click()
    expect(pg.locator("#week-count")).to_have_text("All 3 done")


def test_the_due_line_follows_done_without_waiting_for_the_server(page_as, expect):
    """"Due now" follows from what Done returned, even when every later read of the week fails; a
    logged call before it moves nothing (#1011: only Done closes a row)."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    pg.evaluate("() => { const get = BDApi.get; BDApi.get = (p, ...a) => p.indexOf('/api/bd/week') === 0"
                " ? Promise.reject(new Error('offline')) : get.call(BDApi, p, ...a); }")
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    call(pg.locator("#wk-next"))
    sheet(pg).locator('[data-outcome="no_answer"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as No answer")
    sheet(pg).locator('[data-act="close"]').click()
    expect(sheet(pg)).to_be_hidden()
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")
    pg.locator('#wk-next .wk-next-acts [data-act="done"]').click()
    expect(pg.locator("#wk-due-line")).to_have_count(0)
    expect(pg.locator("#week-count")).to_have_text("2 of 3 done")


def test_the_tray_count_sits_beside_its_heading(page_as):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    title = pg.locator("#wk-tray-h").bounding_box()
    count = pg.locator("#wk-tray .wk-tray-head .count").bounding_box()
    assert 0 <= count["x"] - (title["x"] + title["width"]) <= 24, "the count follows the title"


def test_the_admin_sees_priority_numbers_and_can_act(page_as):
    """Next up is the pinned maintenance follow-up (Hal): no "Priority N" on it. Dana's row shows
    the seed's score, 82. A salesperson never sees a score."""
    _, pg = page_as("/bd/?owner=1", EMERY)
    wait_week(pg)
    assert pg.locator(NEXT_CALL).count() == 1
    assert "Maintenance" in pg.inner_text("#wk-next")
    assert not re.search(r"Priority \d+", pg.inner_text("#wk-next")), "a pinned follow-up shows no priority"
    assert "Priority 82" in pg.inner_text("#wk-rest")
    _, pg2 = page_as("/bd/", AVERY)
    wait_week(pg2)
    assert pg2.locator(".wk-score").count() == 0, "a salesperson never sees the score"


def test_a_due_maintenance_contact_is_next_up_with_its_take_off(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    card = pg.locator("#wk-next [data-task]")
    expect(card).to_have_attribute("data-task", str(HAL))
    pills = visible_pills(card)
    assert MAINT_PILL in pills and "Maintenance" not in pills, pills
    assert card.locator("p.wk-next-stays").count() == 0
    assert_take_off(pg, card, "Next up")
    acts, _ = open_more(pg, node(pg, DANA))
    assert "snooze" in acts and "done" in acts, "a BD task keeps both: %r" % acts


def test_maintenance_accounts_are_light_green_and_bd_accounts_are_not(env, page_as, expect):
    """Hanz (2026-12-02): maintenance accounts on This Week wear a light green ground (and a green
    "Maintenance · due" pill), so they stand apart from the BD accounts."""
    nora_elsewhere(env)
    pin_on_its_own_list(env, NORA_C)                                  # Nora's Osage row, under Due now
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    green = "rgb(232, 244, 236)"                                      # --bd-ok-bg
    card = pg.locator("#wk-next .wk-next")                            # Hal, a due maintenance contact
    expect(card).to_have_class(re.compile(r"\bwk-maint\b"))
    assert card.evaluate("e => getComputedStyle(e).backgroundColor") == green
    due = pg.locator("#wk-due [data-task]").first
    expect(due).to_have_class(re.compile(r"\bwk-maint\b"))
    assert due.evaluate("e => getComputedStyle(e).backgroundColor") == green
    pill = due.locator(".pill", has_text="Maintenance · due")
    expect(pill).to_have_class(re.compile(r"\bpill-ok\b"))
    bd = node(pg, DANA)                                               # a BD row: no green
    expect(bd).not_to_have_class(re.compile(r"\bwk-maint\b"))
    assert bd.evaluate("e => getComputedStyle(e).backgroundColor") != green


def test_a_maintenance_task_whose_person_is_due_takes_done_custom_cadence_and_undo(env, page_as, expect):
    """#1011: the 409 is gone. Nora, pinned on a list of her own, has never been followed up (due); her
    task takes Custom cadence and Done like any task, Undo puts it back each time, and she stays due."""
    pin_on_its_own_list(env, NORA_C)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator('#wk-next [data-person="%d"]' % HAL_C)).to_have_count(1)    # Kaw Valley's row, led by her (#828, #1015)
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    nora = [t["id"] for t in week_json(pg)["tasks"] if t["contact"]["id"] == NORA_C]
    assert len(nora) == 1
    for act, status in (("snooze", "snoozed"), ("done", "done")):
        body = {"return_week": "1_week"} if act == "snooze" else None
        assert post_status(pg, "/api/bd/tasks/%d/%s" % (nora[0], act), body) == {"ok": True}, act
        assert [t["status"] for t in week_json(pg)["tasks"] if t["id"] == nora[0]] == [status]
        assert api(pg, "/api/bd/contacts/%d" % NORA_C)["contact"]["maintenance_due"] is True, act
        assert post_status(pg, "/api/bd/tasks/%d/reopen" % nora[0]) == {"ok": True}, act
    w = week_json(pg)
    assert [t["status"] for t in w["tasks"] if t["id"] == nora[0]] == ["open"]
    assert (w["due_count"], w["done_count"]) == (1, 1)        # one company: Kaw Valley (#828)
    reload_week(pg)
    expect(pg.locator('#wk-next [data-task="%d"][data-status="open"] [data-person="%d"]' % (HAL, HAL_C))).to_have_count(1)


def test_logging_a_note_or_an_email_on_a_maintenance_contact_leaves_the_row_open_until_done(page_as, expect):
    """Through the real contact page (#808): a NOTE added in the History box and an EMAIL (the Email
    button, then "Did you send something?") both leave Hal's maintenance row (task 301) open as Next up
    (#1011: only Done closes a row). Its Done takes it off: "Done by Avery Quill", with Undo, and "Due
    now" goes."""
    p, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator("#wk-next [data-task]")).to_have_attribute("data-task", str(HAL))
    # a note first: nothing moves
    pg = p.open("/bd/contact.html?id=%d" % HAL_C)
    pg.locator("#cd-title").wait_for(timeout=15000)
    pg.locator("#cd-note").click()
    pg.locator("#cd-note-text").fill("Looked up their last invoice.")
    pg.locator('[data-act="note-save"]').click()
    expect(pg.locator("#cd-history .cd-tl-item", has_text="Looked up their last invoice.")).to_have_count(1)
    pg = p.open("/bd/")
    wait_week(pg)
    expect(pg.locator("#wk-next [data-task]")).to_have_attribute("data-task", str(HAL))
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    assert node(pg, HAL).first.get_attribute("data-status") == "open", "a note is not a follow-up"
    # then the email, from the page's Email button (the mail app itself is not opened in the test)
    pg = p.open("/bd/contact.html?id=%d" % HAL_C)
    pg.locator("#cd-title").wait_for(timeout=15000)
    pg.evaluate("() => document.querySelector('[data-act=\"mail-out\"]').addEventListener('click', e => e.preventDefault())")
    pg.locator('.cd-head [data-act="mail-out"]').click()
    pg.locator('.cd-ask [data-act="log-sent"]').click()
    expect(pg.locator(".cd-ask")).to_have_count(0)
    # Both are logged at the server's pinned "now", so which comes first is not the point.
    assert sorted(i["kind"] for i in history(pg, HAL_C)[:2]) == ["email", "note"], "the note and the email, on top"
    pg = p.open("/bd/")
    wait_week(pg)
    expect(pg.locator("#wk-next [data-task]")).to_have_attribute("data-task", str(HAL))
    assert node(pg, HAL).first.get_attribute("data-status") == "open", "an email leaves the row open"
    assert "1 of 3 done" in summary(pg)
    pg.locator('#wk-next .wk-next-acts [data-act="done"]').click()
    row = pg.locator('#wk-done [data-task="%d"][data-status="done"]' % HAL)
    expect(row.locator(".wk-outcome")).to_have_text("Done by Avery Quill · Wed, Nov 4")
    expect(row.locator('[data-act="reopen"]')).to_have_count(1)
    expect(pg.locator("#wk-next [data-task]")).to_have_attribute("data-task", str(DANA))
    assert pg.locator("#wk-due-line").count() == 0 and pg.locator("#wk-due").count() == 0
    assert "2 of 3 done" in summary(pg), "the headline is the 10, Hal's row in it"


@pytest.mark.parametrize("kind, outcome", [
    ("email", None), ("sms", None), ("call", "answered"), ("call", "voicemail"), ("meeting", None), ("hosted", None),
])
def test_a_follow_up_of_any_kind_leaves_the_maintenance_row_open(page_as, expect, kind, outcome):
    """#1011: whatever is logged with Hal, his maintenance row stays Next up, open, with its Done."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    log_by_api(pg, HAL_C, kind, outcome)
    reload_week(pg)
    expect(pg.locator('#wk-next [data-task="%d"][data-status="open"]' % HAL)).to_have_count(1)
    expect(pg.locator('#wk-next .wk-next-acts [data-act="done"]')).to_be_visible()
    assert pg.locator('#wk-done [data-task="%d"]' % HAL).count() == 0
    assert "1 of 3 done" in summary(pg)


@pytest.mark.parametrize("email", [DEVON, EMERY], ids=["manager", "admin"])
def test_a_manager_and_the_admin_see_the_pin_on_a_salespersons_week(page_as, expect, email):
    _, pg = page_as("/bd/?owner=1", email)
    wait_week(pg)
    card = pg.locator("#wk-next [data-task]")
    expect(card).to_have_attribute("data-task", str(HAL))
    pills = visible_pills(card)
    assert MAINT_PILL in pills and "Maintenance" not in pills, pills
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    assert "1 of 3 done" in summary(pg) and pg.locator("[data-dot-task]").count() == 3
    if email == DEVON:
        for sel in ['[data-act="call"]', '[data-act="more"]', '[data-act="snooze"]', '[data-act="done"]',
                    '[data-act="reopen"]', "#ten-more-btn"]:
            assert pg.locator(sel).count() == 0, sel
    else:
        expect(card.locator('.wk-next-acts [data-act="call"]')).to_be_visible()
        assert_take_off(pg, card, "Next up (admin)")


def test_the_week_with_every_bd_task_done_is_not_all_done_while_a_maintenance_row_is_due(page_as, expect):
    """Every BD row done: 2 of 3, since Hal's maintenance row is one of the 10 (#859). Once his row is
    marked Done, all 3 are done (#1011: a logged follow-up leaves it open)."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    assert post_status(pg, "/api/bd/tasks/%d/done" % DANA) == {"ok": True}
    reload_week(pg)
    assert pg.inner_text("#week-count").strip() == "2 of 3 done"
    expect(pg.locator("#wk-next [data-task]")).to_have_attribute("data-task", str(HAL))
    assert pg.locator(".wk-end.is-all").count() == 0
    assert pg.locator("#wk-rest").count() == 0, "no empty Rest of your 10"
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    log_by_api(pg, HAL_C, "sms")
    reload_week(pg)
    assert pg.inner_text("#week-count").strip() == "2 of 3 done", "a text leaves the row open"
    mark_done(pg, HAL)
    reload_week(pg)
    expect(pg.locator(".wk-end.is-all")).to_have_count(1)
    assert pg.inner_text("#week-count").strip() == "All 3 done"
    assert pg.locator("#wk-due-line").count() == 0 and pg.locator("#wk-due").count() == 0


def test_due_now_group_sits_above_the_rest_of_the_10(env, page_as, expect):
    """Nora pinned on a list of her own is listed under "Due now", between Next up (Hal) and "Rest of
    your 10" (Dana only), with Custom cadence and Done (#1011); once her row is Done the group is gone. Nora is moved
    to a company of her own first (Osage Plains Brewing): at Kaw Valley she would be on Hal's row."""
    nora_elsewhere(env)
    pin_on_its_own_list(env, NORA_C)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator("#wk-due")).to_contain_text("Nora Lindqvist")
    assert pg.locator("#wk-due-h").text_content().strip() == "Due now"
    order = pg.evaluate("() => ['wk-next', 'wk-due', 'wk-rest'].map(id => document.getElementById(id))"
                        ".map((e, i, all) => i === 0 || !!(all[i - 1].compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING))")
    assert order == [True, True, True], "Next up, then Due now, then Rest of your 10"
    assert pg.locator("#wk-rest [data-task]").evaluate_all("els => els.map(e => e.dataset.task)") == [str(DANA)]
    nora = pg.locator("#wk-due [data-task]")
    expect(nora).to_have_count(1)
    assert_take_off(pg, nora, "Due now row")
    log_by_api(pg, NORA_C, "call", "no_answer")
    reload_week(pg)
    expect(pg.locator("#wk-due [data-task]")).to_have_count(1)
    mark_done(pg, int(pg.locator("#wk-due [data-task]").get_attribute("data-task")))
    reload_week(pg)
    assert pg.locator("#wk-due").count() == 0 and pg.locator("#wk-due-h").count() == 0


def test_give_me_another_never_adds_a_maintenance_follow_up(env, page_as, expect):
    """Nora (at Osage Plains, a company of her own) is due, but Give me another adds only BD
    companies (#859): no maintenance task on its list, nothing under "Due now", and "Due now"
    still counts Kaw Valley alone. Her follow-up waits for the next week's build."""
    nora_elsewhere(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    pg.locator("#ten-more-btn").click()
    expect(pg.locator(".wk-extra")).to_have_count(1)
    w = week_json(pg)
    extra = [b for b in w["batches"] if b["kind"] == "ten_more"][-1]["id"]
    assert [t["kind"] for t in w["tasks"] if t["batch_id"] == extra] and \
        "maintenance" not in [t["kind"] for t in w["tasks"] if t["batch_id"] == extra]
    assert NORA_C not in [t["contact"]["id"] for t in w["tasks"]]
    assert pg.locator("#wk-due").count() == 0 and pg.locator(".wk-extra .wk-maint").count() == 0
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    assert w["due_count"] == 1 and (w["done_count"], w["total"]) == (1, 3)


def test_a_pinned_row_keeps_its_key_account_pill_beside_the_due_pill(env, page_as):
    """Only the neutral "Maintenance" pill gives way to "Maintenance · due"; Key account stays. Nora
    is made a confirmed key account."""
    _base, url, _b = env
    run_sql(url, "update contacts set importance = 3, confirmed = true where id = %s", (NORA_C,))
    nora_elsewhere(env)
    pin_on_its_own_list(env, NORA_C, reasons=("No follow-up logged yet", "Never contacted", "Key account"))
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    row = pg.locator("#wk-due [data-task]")
    row.wait_for()
    pills = visible_pills(row)
    assert MAINT_PILL in pills and "Key account" in pills and "Maintenance" not in pills, pills


@pytest.mark.parametrize("viewport", [PHONE, DESKTOP], ids=["390", "1280"])
def test_a_date_in_a_due_reason_does_not_break_across_lines(env, page_as, viewport):
    """"Follow-up was due <day>, <month> <date>" may wrap, never inside the date. Nora's last
    follow-up is put on Mar 2 so her reason has a date (a contact never followed up says so instead):
    Mar 2 + 120 days is Tue, Jun 30."""
    _base, url, _b = env
    run_sql(url, "insert into interactions (contact_id, kind, occurred_at, summary, user_id)"
                 " values (%s, 'email', '2026-03-02 15:00:00+00', 'Sent the care sheet.', 1)", (NORA_C,))
    nora_elsewhere(env)
    pin_on_its_own_list(env, NORA_C, reasons=("Follow-up was due Tue, Jun 30", "Never contacted"))
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    reason = pg.locator("#wk-due [data-task] .wk-reason").first
    reason.wait_for()
    date = reason.locator(".wk-nowrap")
    assert re.match(r"^[A-Z][a-z]{2}, [A-Z][a-z]{2} \d{1,2}$", date.text_content().strip()), date.text_content()
    assert date.evaluate("el => el.getClientRects().length") == 1, "the date is split across lines"
    assert reason.inner_text().strip().startswith("Follow-up was due "), reason.inner_text()


def test_next_weeks_preview_marks_a_pinned_task(page_as, expect):
    """The admin builds Avery's next list (the Friday run closes what is left of this week), so the
    week reads as finished and offers "See next week's 10"; a pinned task there wears the due pill."""
    _, pg = page_as("/bd/?owner=1", EMERY)
    wait_week(pg)
    assert post_status(pg, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    reload_week(pg)
    btn = pg.locator('[data-act="next-week"]')
    expect(btn).to_be_visible()
    btn.click()
    rows = pg.locator("#wk-preview [data-preview-task]")
    expect(rows.first).to_be_visible()
    kinds = [t["kind"] for t in week_json(pg, owner=1, week_start="2026-11-09")["tasks"]]
    assert kinds.count("maintenance") >= 1, "next week's list pins the due contacts first"
    assert rows.count() == len(kinds)
    for i, k in enumerate(kinds):
        pills = visible_pills(rows.nth(i))
        if k == "maintenance":
            assert MAINT_PILL in pills and "Maintenance" not in pills, pills
        else:
            assert MAINT_PILL not in pills, pills


# ── closing the sheet after a tap ───────────────────────────────────────────────────────────────
def test_closing_after_a_tap_keeps_the_call_and_the_step_waits(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    call(node(pg, DANA))
    sheet(pg).locator('[data-outcome="answered"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_be_visible()
    sheet(pg).locator('[data-act="close"]').click()
    expect(toasts(pg)).to_contain_text("The next step waits in Next steps to confirm.")
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")             # #1011: the row stays open
    assert api(pg, "/api/bd/contacts/%d" % DANA_C)["pending_recommendation"] is not None
    more = pg.locator('#wk-tray [data-act="tray-more"]')
    if more.count():
        more.click()
    expect(pg.locator('#wk-tray .wk-tray-item[data-contact="%d"]' % DANA_C)).to_be_visible()
    pg.locator("#bd-toasts .toast-act", has_text="Show the sheet").click()
    expect(sheet(pg)).to_be_visible()
    assert sheet(pg).locator("[data-outcome]").count() == 0, "decide mode has no tiles"
    expect(sheet(pg).locator("[data-rec]")).to_contain_text("Suggested next step")
    expect(sheet(pg)).to_contain_text("Talked on")


def test_picking_wrong_person_then_closing_marks_needs_confirming(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    assert api(pg, "/api/bd/contacts/%d" % DANA_C)["contact"]["confirmed"] is True
    call(node(pg, DANA))
    sheet(pg).locator('[data-outcome="wrong"]').click()
    expect(sheet(pg).locator('[data-field="nrp"]')).to_be_visible()
    expect(sheet(pg).locator('[data-act="rec-confirm"]')).to_have_text("Save")
    sheet(pg).locator('[data-act="close"]').click()
    expect(toasts(pg)).to_contain_text("Marked as needs confirming.")
    pg.wait_for_function("c => BDApi.get(BDApi.path('contacts', c)).then(r => r.contact.confirmed === false)", arg=DANA_C)


def test_a_new_date_in_the_step_editor_is_read_out(page_as, expect):
    """The editor redraws on a chip, so its preview line is new each time and a live region drawn
    with its words is often not read out: the words go to BD's one live region (#bd-live)."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    call(node(pg, DANA))
    sheet(pg).locator('[data-outcome="answered"]').click()
    sheet(pg).locator('[data-act="rec-change"]').first.click()
    sheet(pg).locator('[data-chip="week"]').click()
    expect(sheet(pg).locator(".call-editor-preview")).to_have_text("New date: Wed, Nov 11")
    expect(pg.locator("#bd-live")).to_have_text("New date: Wed, Nov 11")
    assert sheet(pg).locator(".call-editor-preview").get_attribute("aria-live") is None


# ── whose week ──────────────────────────────────────────────────────────────────────────────────
def test_the_admin_is_greeted_and_asked_whose_week(page_as, expect):
    _, pg = page_as("/bd/", EMERY)
    expect(pg.locator("#week-sub")).to_have_text("Choose whose week to look at.")
    assert re.fullmatch(r"Good (morning|afternoon|evening), Emery", pg.inner_text("#wk-greeting").strip())
    expect(pg.locator("#owner-pick")).to_be_visible()
    assert pg.locator("#owner-pick").input_value() == "", "nobody is preselected"
    assert pg.locator("[data-pick]").all_inner_texts() == ["Avery Quill", "Blair Fenn"]
    assert pg.locator("[data-task]").count() == 0 and pg.locator("#summary").is_hidden()
    assert pg.locator("#wk-tray").is_hidden()


def test_tapping_a_salesperson_opens_their_week_with_the_pace_card(page_as, expect):
    _, pg = page_as("/bd/", EMERY)
    pg.locator("[data-pick]", has_text="Avery Quill").click()
    expect(pg.locator("#wk-greeting")).to_have_text("Avery's week")
    wait_week(pg)
    expect(pg.locator("#summary")).to_be_visible()
    assert pg.locator("[data-task]").count() == 3 and pg.locator("[data-pick]").count() == 0
    expect(pg.locator("#owner-pick")).to_have_value("1")


def test_choosing_someone_shows_their_week_and_the_page_remembers_it(page_as, expect):
    _, pg = page_as("/bd/", EMERY)
    expect(pg.locator("#owner-pick")).to_be_visible()
    pg.select_option("#owner-pick", label="Blair Fenn")
    expect(pg.locator("#wk-greeting")).to_have_text("Blair's week")
    wait_week(pg)
    assert "owner=2" in pg.url
    assert pg.locator("[data-task]").count() == 2, "Rory open, Sam taken off"
    pg.reload()
    expect(pg.locator("#wk-greeting")).to_have_text("Blair's week")
    expect(pg.locator("#owner-pick")).to_have_value("2")


def test_a_link_with_an_owner_goes_straight_to_that_list(page_as, expect):
    _, pg = page_as("/bd/?owner=1", DEVON)
    expect(pg.locator("#wk-greeting")).to_have_text("Avery's week")
    expect(pg.locator("#owner-pick")).to_have_value("1")


# ── widths, carried over ────────────────────────────────────────────────────────────────────────
LINES = "el => { const r = document.createRange(); r.selectNodeContents(el); return r.getClientRects().length; }"


def test_at_1600_the_rows_stay_two_lines_with_the_buttons_words(page_as):
    """The 1280 test below, at 1600 (the four-column row): in DejaVu Sans, no row grows past two lines'
    height, the company's name keeps one line and both buttons their words."""
    _, pg = page_as("/bd/", AVERY, WIDE)
    wait_week(pg)
    pg.add_style_tag(content='#main, #main * { font-family: "DejaVu Sans", sans-serif !important; }')
    settled(pg)
    heights = pg.locator("#wk-rest .wk-row").evaluate_all("rs => rs.map(r => r.getBoundingClientRect().height)")
    assert heights and max(heights) <= 96, heights
    assert node(pg, DANA).locator(".wk-co-name").evaluate(LINES) == 1
    for act, word in (("snooze", "Custom cadence"), ("done", "Done")):
        b = node(pg, DANA).locator('.wk-co-head [data-act="%s"]' % act)
        assert b.inner_text().strip() == word and b.evaluate("el => el.scrollWidth <= el.clientWidth"), act


def test_at_1280_beside_the_tray_rows_stay_two_lines(page_as):
    """Beside the tray a row is name over company on the left and the pill over the reason on the
    right: never the four-line stack. BD put Not this week (Custom cadence since #1107) beside Call on Next up; beside the tool's
    sidebar and the tray the card is narrower, so Call has its own line and Custom cadence, Done and
    More share the next (two lines, never three: a deviation from BD noted for Hanz in the PR). The
    maintenance Next up (Hal) has the same buttons since #1011, so it is measured the same way. Measured in DejaVu Sans, the font CI's
    Linux falls back to and wider than Windows' or a Mac's: a company name that fits there fits
    everywhere (#838: "Prairie Ridge Builders LLC" wrapped on CI and passed on Windows)."""
    _, pg = page_as("/bd/", AVERY, DESKTOP)
    wait_week(pg)
    pg.add_style_tag(content='#main, #main * { font-family: "DejaVu Sans", sans-serif !important; }')
    settled(pg)
    heights = pg.locator("#wk-rest .wk-row").evaluate_all("rs => rs.map(r => r.getBoundingClientRect().height)")
    assert heights and max(heights) <= 96, heights
    assert node(pg, DANA).locator(".wk-co-name").evaluate(LINES) == 1, "the company's name stays on one line"
    for act, word in (("snooze", "Custom cadence"), ("done", "Done")):
        b = node(pg, DANA).locator('.wk-co-head [data-act="%s"]' % act)
        assert b.inner_text().strip() == word and b.evaluate("el => el.scrollWidth <= el.clientWidth"), act
    def next_up_two_lines():
        call_box = pg.locator(NEXT_CALL).bounding_box()
        snooze = pg.locator('#wk-next [data-act="snooze"]').bounding_box()
        more = pg.locator(NEXT_MORE).bounding_box()
        assert abs(more["y"] - snooze["y"]) <= 4, "Custom cadence and More share a line"
        assert snooze["y"] - call_box["y"] <= call_box["height"] + 16, "the buttons take two lines at most"
        card = pg.locator("#wk-next .wk-next").bounding_box()
        assert more["x"] + more["width"] <= card["x"] + card["width"], "nothing runs out of the card"
    assert node(pg, HAL).first.evaluate("el => !!el.closest('#wk-next')")
    next_up_two_lines()
    mark_done(pg, HAL)
    reload_week(pg)
    pg.add_style_tag(content='#main, #main * { font-family: "DejaVu Sans", sans-serif !important; }')
    settled(pg)
    assert node(pg, DANA).evaluate("el => !!el.closest('#wk-next')")
    next_up_two_lines()


def test_on_a_phone_the_pin_fits_and_its_buttons_stay_tappable(page_as, expect):
    _, pg = page_as("/bd/", AVERY, PHONE)
    wait_week(pg)
    card = pg.locator("#wk-next [data-task]")
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    assert card.locator("p.wk-next-stays").count() == 0
    assert MAINT_PILL in visible_pills(card)
    for name, sel in (("Call", NEXT_CALL), ("More", NEXT_MORE + ":visible")):
        b = pg.locator(sel).first.bounding_box()
        assert b["height"] >= 44 - 0.5 and b["width"] >= 44 - 0.5, "%s is %sx%s" % (name, b["width"], b["height"])
    for name, sel in (("Done", '#wk-next .wk-next-acts [data-act="done"]'), ("due line", "#wk-due-line")):
        b = pg.locator(sel).first.bounding_box()
        assert b["x"] >= -0.5 and b["x"] + b["width"] <= PHONE["width"] + 0.5, "%s is off screen: %r" % (name, b)
    acts, text = open_more(pg, card)
    assert "snooze" in acts and "done" in acts, (acts, text)


def test_on_a_phone_a_row_with_no_phone_number_can_still_be_taken_off(env, page_as, expect):
    """A row's More menu is hidden on a phone. The line's own Custom cadence takes a row off whether or
    not anyone there has a phone number (it no longer stands in for a Call), and a keyboard reaches it:
    the picker is a bottom sheet there, its choices 44px or more inside the screen."""
    _base, url, _b = env
    run_sql(url, "update contacts set phone = null where id = %s", (DANA_C,))
    _, pg = page_as("/bd/", AVERY, PHONE)
    wait_week(pg)
    off = node(pg, DANA).locator(LINE_OFF)
    expect(off).to_be_visible()
    b = off.bounding_box()
    assert b["x"] + b["width"] <= PHONE["width"] + 0.5 and b["height"] >= 44 - 0.5, b
    off.focus()
    pg.keyboard.press("Enter")
    dlg = pg.locator(".cc-dialog")
    expect(dlg).to_be_visible()
    for c in dlg.locator("[data-cc], button").all():
        cb = c.bounding_box()
        assert cb["height"] >= 44 - 0.5 and cb["x"] >= -0.5 and cb["x"] + cb["width"] <= PHONE["width"] + 0.5, cb
    pg.wait_for_function("() => document.activeElement && document.activeElement.dataset.cc === '1_week'")
    pg.keyboard.press("Enter")
    expect(toasts(pg)).to_contain_text(cadence_toast(PRAIRIE_NAME))
    expect(pg.locator('#wk-done [data-task="%d"][data-status="snoozed"]' % DANA)).to_have_count(1)


# ── one row per company (#828) ───────────────────────────────────────────────────────────────────
# Sue Marlow, a second BD person of Avery's at Prairie Ridge Builders LLC (Dana's company), added for
# these tests only: Dana's row (task 302) then holds Dana (to call first) and Sue.
LONG_NAME = "Prairie Ridge Builders and Industrial Flooring Contractors of Greater Kansas City LLC"


def add_sue(env, long_name=False):
    url = env[1]
    if long_name:
        run_sql(url, "update companies set name = %s where id = 10", (LONG_NAME,))
    return run_sql(url, "insert into contacts (company_id, name, title, phone, email, category, owner_id, source,"
                        " confirmed) values (10, 'Sue Marlow', 'Estimator', '913-555-0107', 'sue.marlow@example.com',"
                        " 'bd', 1, 'manual', true) returning id")[0]["id"]


def test_a_company_row_opens_with_a_click_enter_or_space_and_says_so(env, page_as, expect):
    sue = add_sue(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    row = node(pg, DANA)
    toggle = row.locator('[data-act="toggle"]')
    people = row.locator(".wk-co-body")
    assert row.locator(".wk-co-name").inner_text().strip() == "Prairie Ridge Builders LLC"
    assert row.locator(".wk-co-first").inner_text().strip() == "Dana Whitlow · Project Manager · +1 more"
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(people).to_be_hidden()
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(row.locator('[data-person="%d"]' % sue)).to_be_visible()
    assert row.locator("[data-person]").evaluate_all("els => els.map(e => +e.dataset.person)") == [DANA_C, sue]
    expect(row.locator('[data-person="%d"]' % sue)).to_contain_text("Estimator · 913-555-0107")
    expect(row.locator('[data-person="%d"]' % sue)).to_contain_text("No live talk yet")
    pg.keyboard.press("Enter")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(people).to_be_hidden()
    pg.keyboard.press("Space")
    expect(toggle).to_have_attribute("aria-expanded", "true")
    assert toggle.evaluate("el => el === document.activeElement"), "the toggle keeps focus"
    # a click on the head's reason opens and closes it too
    row.locator(".wk-co-head .wk-reason").click()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    assert pg.locator("[data-task]").count() == 3, "Hal's Kaw Valley row, Dana's company row and Priya's done row"


def test_calling_someone_else_there_logs_on_them_and_leaves_the_row_open(env, page_as, expect):
    """The call sheet logs on the person called (Sue), not the person to call first (Dana); the row
    stays open (#1011: only Done closes a row), still 1 of the 3 done."""
    sue = add_sue(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    dana_before = len(history(pg, DANA_C))
    node(pg, DANA).locator('[data-act="toggle"]').click()
    node(pg, DANA).locator('[data-person="%d"] [data-act="call"]' % sue).click()
    expect(sheet(pg)).to_be_visible()
    sheet(pg).locator('[data-outcome="voicemail"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as Voicemail")
    calls = history(pg, sue)
    assert [(c["kind"], c["outcome"]) for c in calls] == [("voicemail", "voicemail")], calls
    assert len(history(pg, DANA_C)) == dana_before, "nothing logged on Dana"
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    expect(pg.locator("#week-count")).to_have_text("1 of 3 done")
    w = week_json(pg)
    assert (w["done_count"], w["total"]) == (1, 3)


def test_not_the_right_person_flags_that_person_and_the_row_stays_open(env, page_as, expect):
    """Sue is marked not the right person from her own menu inside the row: she needs confirming,
    Dana does not, and the row stays open because Dana can still be called."""
    sue = add_sue(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    row = node(pg, DANA)
    row.locator('[data-act="toggle"]').click()
    row.locator('[data-person="%d"] [data-act="more"]' % sue).click()
    acts = menu_acts(pg)
    assert acts == ["log-meeting", "log-message", "nrp", "open"], acts
    pg.locator('.menu [data-act="nrp"]').click()
    expect(sheet(pg).locator('[data-field="nrp"]')).to_be_visible()
    sheet(pg).locator('[data-act="rec-confirm"]').click()
    expect(toasts(pg)).to_contain_text("Marked as needs confirming.")
    assert api(pg, "/api/bd/contacts/%d" % sue)["contact"]["confirmed"] is False
    assert api(pg, "/api/bd/contacts/%d" % DANA_C)["contact"]["confirmed"] is True
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    reload_week(pg)
    row = node(pg, DANA)
    row.locator('[data-act="toggle"]').click()
    expect(row.locator('[data-person="%d"]' % sue)).to_contain_text("Not the right person")
    assert "1 of 3 done" in summary(pg)


def test_after_not_the_right_person_the_row_leads_with_someone_else_there(env, page_as, expect):
    """Dana is marked not the right person on her own row: the row stays open (Sue can be called),
    and Sue (913-555-0107) is now the person to call first, on the line and at the top of the row."""
    sue = add_sue(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    row = node(pg, DANA)
    row.locator('[data-act="toggle"]').click()
    expect(row.locator('.wk-person [data-act="call"]').first).to_have_attribute("href", "tel:+19135550101")
    row.locator('[data-person="%d"] [data-act="more"]' % DANA_C).click()
    pg.locator('.menu [data-act="nrp"]').click()
    expect(sheet(pg).locator('[data-field="nrp"]')).to_be_visible()
    sheet(pg).locator('[data-act="rec-confirm"]').click()
    expect(toasts(pg)).to_contain_text("Marked as needs confirming.")
    row = pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)
    expect(row.locator('.wk-person [data-act="call"]').first).to_have_attribute("href", "tel:+19135550107")
    expect(row.locator(".wk-co-first")).to_have_text("Sue Marlow · Estimator · +1 more")
    assert row.locator("[data-person]").evaluate_all("els => els.map(e => +e.dataset.person)") == [sue, DANA_C]


@pytest.mark.parametrize("act", ["done", "snooze"])
def test_on_a_phone_a_row_button_leaves_focus_on_the_page(env, page_as, act):
    """On a phone the Done section starts closed, so the row's Undo is hidden after the line's Done:
    focus goes to the next thing on show (the Done toggle), never to <body>. The same for its Custom
    cadence (#1107, through its picker), with the row opened."""
    add_sue(env)
    _, pg = page_as("/bd/", AVERY, PHONE)
    wait_week(pg)
    settled(pg)
    row = node(pg, DANA)
    row.locator('[data-act="toggle"]').click()
    row.locator('.wk-co-head [data-act="%s"]' % act).click()
    if act == "snooze":
        pick_cadence(pg)
    pg.wait_for_selector('[data-task="%d"]:not([data-status="open"])' % DANA, state="attached", timeout=10000)
    pg.wait_for_timeout(300)
    assert focus_is_on_the_page(pg), "focus fell to <body> after %s at 390" % act


def test_done_on_the_opened_row_closes_the_whole_company(env, page_as, expect):
    add_sue(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    row = node(pg, DANA)
    row.locator('[data-act="toggle"]').click()
    row.locator('.wk-co-head [data-act="done"]').click()
    expect(toasts(pg)).to_contain_text("Done. Nothing logged.")
    expect(pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)).to_have_count(1)
    expect(pg.locator("#week-count")).to_have_text("2 of 3 done")
    w = week_json(pg)
    assert [r["status"] for r in w["rows"] if r["id"] == DANA] == ["done"]


@pytest.mark.parametrize("viewport", [PHONE, {"width": 320, "height": 700}], ids=["390", "320"])
def test_company_rows_fit_a_phone_with_a_long_name(env, page_as, expect, viewport):
    """Long labels wrap (a long company name, a title, a next step); nothing scrolls sideways, open or
    closed, and the toggle and every Call stay big enough to tap."""
    sue = add_sue(env, long_name=True)
    run_sql(env[1], "update contacts set next_step = 'Send the epoxy sample board and the cove base detail',"
                    " next_step_date = '2026-11-06' where id = %s", (DANA_C,))
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    settled(pg)
    assert sideways(pg) <= 1, "closed rows scroll sideways at %d" % viewport["width"]
    row = node(pg, DANA)
    toggle = row.locator('[data-act="toggle"]')
    toggle.click()
    expect(row.locator('[data-person="%d"]' % sue)).to_be_visible()
    assert sideways(pg) <= 1, "an opened row scrolls sideways at %d" % viewport["width"]
    for el in [toggle] + [row.locator('[data-person] [data-act="call"]').nth(i) for i in range(2)]:
        b = el.bounding_box()
        assert b["height"] >= 44 - 0.5 and b["x"] + b["width"] <= viewport["width"] + 0.5, b
    card = pg.locator("#wk-rest .card").bounding_box()
    for sel in (".wk-co-name", ".wk-p-facts", ".wk-p-who"):
        for b in [x.bounding_box() for x in row.locator(sel).all() if x.is_visible()]:
            assert b["x"] + b["width"] <= card["x"] + card["width"] + 0.5, (sel, b)



ONE_WORD = "Northwesternconstructionmanagementservices"   # one 42-letter word: nothing to break at


@pytest.mark.parametrize("viewport", [PHONE, {"width": 320, "height": 700}], ids=["390", "320"])
def test_the_next_up_card_fits_a_phone_with_a_one_word_company_name(env, page_as, expect, viewport):
    """The Next up card names its company twice on a phone: under the person, and as "Also at <company>"
    over the others there. A company name that is one long word must wrap inside the card: every line
    of text in it ends at or before the card's right edge, and nothing scrolls sideways."""
    run_sql(env[1], "update companies set name = %s where id = %s", (ONE_WORD, KAW))
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    pg.locator("#ten-more-btn").click()
    expect(toasts(pg)).to_contain_text("added below.")
    expect(pg.locator('#wk-next [data-person="%d"]' % HAL_C)).to_have_count(1)     # under "Also at"
    expect(pg.locator("#wk-next .wk-meta-narrow")).to_contain_text(ONE_WORD)
    expect(pg.locator("#wk-next .wk-next-also .wk-next-label2")).to_contain_text(ONE_WORD)
    settled(pg)
    assert sideways(pg) <= 1, "the page scrolls sideways at %d" % viewport["width"]
    over = pg.evaluate("""() => {
      const card = document.querySelector('#wk-next .wk-next').getBoundingClientRect();
      const walk = document.createTreeWalker(document.getElementById('wk-next'), NodeFilter.SHOW_TEXT);
      const out = [];
      for (let n = walk.nextNode(); n; n = walk.nextNode()) {
        if (!n.textContent.trim() || !n.parentElement.offsetParent) continue;
        const r = document.createRange();
        r.selectNodeContents(n);
        for (const b of r.getClientRects()) {
          if (b.width && b.right > card.right + 0.5) out.push([n.parentElement.className, n.textContent.trim(), b.right, card.right]);
        }
      }
      return out;
    }""")
    assert not over, "text runs past the Next up card at %d: %r" % (viewport["width"], over)

# ── the Weekly 10 is ten companies (#828, the browser half) ─────────────────────────────────────
# Worked from the seed by hand. Prairie Ridge Builders LLC (company 10): Dana's live talk Oct 20 (101,
# answered), then her voicemail Nov 2 (102): 1 miss since the last live talk, and a try two days
# before the seed's Wednesday, so the company rests (3 days) unless a test moves 102 back.
PRAIRIE, BLUESTEM, KAW, OSAGE = 10, 16, 17, 18


def rest_over(env):
    """Dana's voicemail (102) moved back to Sat, Oct 25: still Prairie Ridge's one miss since the
    Oct 20 live talk, but no longer inside the company's 3-day rest."""
    run_sql(env[1], "update interactions set occurred_at = '2026-10-25 16:00:00+00' where id = 102")


def add_tess(env):
    """Tess Rowan, a made-up maintenance person of Avery's at Osage Plains Brewing (company 18), never
    followed up: due, like Nora."""
    return run_sql(env[1], "insert into contacts (company_id, name, title, phone, email, category, owner_id, source)"
                           " values (18, 'Tess Rowan', 'Facilities Lead', '785-555-0115',"
                           " 'tess.rowan@osageplains.example.com', 'maintenance', 1, 'manual') returning id")[0]["id"]


def people_in(nd):
    return nd.locator("[data-person]").evaluate_all("els => els.map(e => +e.dataset.person)")


def row_status(w, company_id):
    return [r["status"] for r in w["rows"] if r["company"]["id"] == company_id]


def test_the_friday_batch_gives_a_company_with_two_people_one_row(env, page_as, expect):
    """Avery's week emptied, Sue added beside Dana and the rest moved off Prairie Ridge: both would
    make the 10 on their own (Avery owns five BD people, fewer than the 5 + 5), yet the batch the
    admin runs gives Prairie Ridge one task and the page one row, holding Dana and Sue. Of Kaw
    Valley's people only Nora is due on a fresh list (never followed up; Hal's live talk of Aug 20 is
    inside his 3-a-year cycle), so "Due now" counts one account."""
    sue = add_sue(env)
    rest_over(env)
    run_sql(env[1], "delete from tasks where batch_id = 201")
    run_sql(env[1], "delete from task_batches where id = 201")
    _, pg = page_as("/bd/?owner=1", EMERY)
    pg.locator('[data-act="run-weekly"]').click()
    expect(toasts(pg)).to_contain_text("This week's list is ready.")
    wait_week(pg)
    w = week_json(pg, owner=1)
    at_prairie = [t["contact"]["id"] for t in w["tasks"] if t["contact"]["id"] in (DANA_C, sue)]
    assert len(at_prairie) == 1, "Prairie Ridge took %d slots" % len(at_prairie)
    assert [t["contact"]["id"] for t in w["tasks"] if t["kind"] == "maintenance"] == [NORA_C]
    shown = pg.locator("[data-task][data-company]").evaluate_all("els => els.map(e => +e.dataset.company)")
    assert len(shown) == len(set(shown)), "two rows for one company: %r" % shown
    prairie = pg.locator('[data-task][data-company="%d"]' % PRAIRIE)
    expect(prairie).to_have_count(1)
    assert sorted(people_in(prairie)) == sorted([DANA_C, sue])
    assert people_in(prairie)[0] == at_prairie[0], "the person suggested first leads the row"
    expect(pg.locator('[data-task][data-company="%d"]' % KAW)).to_have_count(1)
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)


def test_a_week_with_seven_maintenance_accounts_due_holds_ten_rows_three_of_them_maintenance(env, page_as, expect):
    """#859, in the browser. Avery's week emptied, six made-up maintenance accounts added (one due
    person each, never followed up) beside Nora (due) and six made-up BD companies: seven maintenance
    accounts are due. The admin's run makes a week of 10 rows: the 3 most overdue maintenance
    accounts (never followed up: the lower contact id first), light green, at the top, then 7 BD
    (Dana and Priya rest, tried in the last 3 days). "0 of 10 done" counts them all, the dots show
    all 10 (Maintenance first), and Give me another adds BD companies only."""
    url = env[1]
    run_sql(url, "delete from tasks where batch_id = 201")
    run_sql(url, "delete from task_batches where id = 201")
    upkeep = []
    for k in range(6):
        co = run_sql(url, "insert into companies (name, normalized_name) values (%s, %s) returning id",
                     ("Upkeep Test Co %d" % k, "upkeep test co %d" % k))[0]["id"]
        upkeep.append(run_sql(url, "insert into contacts (company_id, name, phone, category, owner_id, source)"
                                   " values (%s, %s, %s, 'maintenance', 1, 'manual') returning id",
                              (co, "Upkeep Person %d" % k, "785-555-01%02d" % (50 + k)))[0]["id"])
        co = run_sql(url, "insert into companies (name, normalized_name) values (%s, %s) returning id",
                     ("Prospect Test Co %d" % k, "prospect test co %d" % k))[0]["id"]
        run_sql(url, "insert into contacts (company_id, name, phone, category, owner_id, source)"
                     " values (%s, %s, %s, 'bd', 1, 'manual')", (co, "Prospect Person %d" % k, "913-555-01%02d" % (60 + k)))
    due = sorted([NORA_C] + upkeep)                     # all never followed up: by contact id
    _, pg = page_as("/bd/?owner=1", EMERY)
    pg.locator('[data-act="run-weekly"]').click()
    expect(toasts(pg)).to_contain_text("This week's list is ready.")
    wait_week(pg)
    w = week_json(pg, owner=1)
    assert len(w["rows"]) == 10 and all(r["section"] == "ten" for r in w["rows"])
    maint = [r for r in w["rows"] if r["kind"] == "maintenance"]
    assert [r["people"][0]["id"] for r in maint] == due[:3], "the three most overdue; the other four wait"
    assert w["rows"][:3] == maint, "maintenance first"
    # The page: 10 rows, the 3 maintenance ones green under Next up and "Due now", BD under "Rest of the 10".
    expect(pg.locator("[data-task]")).to_have_count(10)
    expect(pg.locator("#main .wk-maint[data-task]")).to_have_count(3)
    expect(pg.locator("#wk-due [data-task]")).to_have_count(2)
    expect(pg.locator("#wk-rest [data-task]")).to_have_count(7)
    assert pg.locator("#wk-rest .wk-maint").count() == 0
    expect(pg.locator("#week-count")).to_have_text("0 of 10 done")
    expect(pg.locator("[data-dot-task]")).to_have_count(10)
    expect(pg.locator(".dots-legend").first).to_have_text("Maintenance: 0 of 3")
    expect(pg.locator("#wk-due-line")).to_have_text("Due now: 3 maintenance accounts")
    # Give me another: BD companies only, never the four maintenance accounts that wait.
    pg.locator("#ten-more-btn").click()
    expect(pg.locator(".wk-extra")).to_have_count(1)
    assert pg.locator(".wk-extra .wk-maint").count() == 0
    w = week_json(pg, owner=1)
    assert not set(due[3:]) & {t["contact"]["id"] for t in w["tasks"]}
    expect(pg.locator("#week-count")).to_have_text("0 of 10 done")


def test_a_voicemail_on_one_person_leaves_the_row_open(env, page_as, expect):
    """Lena (Bluestem) is added to the 10: 1 of 4 done (Priya; Hal's maintenance row is one of the 10).
    A voicemail on Dana from Prairie Ridge's row (opened: its line has no Call) leaves the row open:
    still 1 of 4 (#1011). A call to Sue the same week (logged on her contact, as the Contacts page
    would) changes nothing either; Done on the row makes it 2 of 4."""
    sue = add_sue(env)
    _add_tasks(env[1], (27, "new", "open"))
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    assert "1 of 4 done" in summary(pg), summary(pg)
    row = node(pg, DANA)
    expect(row.locator(".wk-co-misses")).to_have_text("1 try since the last live talk")
    call(row)
    sheet(pg).locator('[data-outcome="voicemail"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as Voicemail")
    sheet(pg).locator('[data-act="close"]').click()
    expect(sheet(pg)).to_be_hidden()
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_have_count(1)
    expect(pg.locator("#summary")).to_contain_text("1 of 4 done")
    assert [(c["kind"], c["outcome"]) for c in history(pg, DANA_C)][0] == ("voicemail", "voicemail")
    log_by_api(pg, sue, "call", "no_answer")
    reload_week(pg)
    assert "1 of 4 done" in summary(pg), summary(pg)
    w = week_json(pg)
    assert (w["done_count"], w["total"]) == (1, 4)
    assert row_status(w, PRAIRIE) == ["open"] and row_status(w, BLUESTEM) == ["open"]
    mark_done(pg, DANA)
    reload_week(pg)
    assert "2 of 4 done" in summary(pg), summary(pg)
    expect(pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)).to_have_count(1)


def test_custom_cadence_and_undo_act_on_the_company_row(env, page_as, expect):
    """Custom cadence (#1107) on the opened row's line takes Prairie Ridge off as one row (Dana and Sue
    under it); the list does not refill and nothing counts as done. Undo puts the whole row back."""
    add_sue(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    total = pg.locator("[data-task]").count()
    row = node(pg, DANA)
    row.locator('[data-act="toggle"]').click()
    row.locator(LINE_OFF).click()
    pick_cadence(pg, "2_weeks")
    expect(toasts(pg)).to_contain_text(PRAIRIE_NAME + " is off this week's list. Back the week of Nov 16.")
    off = pg.locator('#wk-done [data-task="%d"][data-status="snoozed"]' % DANA)
    expect(off.locator(".who-name")).to_have_text("Prairie Ridge Builders LLC")
    expect(off.locator(".who-sub")).to_have_text("Dana Whitlow, Sue Marlow")
    expect(pg.locator(".dot.is-off")).to_have_count(1)
    pg.wait_for_timeout(400)
    assert pg.locator("[data-task]").count() == total, "taking a row off must not pull in a new one"
    assert "1 of 3 done" in summary(pg)
    assert row_status(week_json(pg), PRAIRIE) == ["snoozed"]
    off.locator('[data-act="reopen"]').click()
    back = pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)
    expect(back).to_have_count(1)
    expect(back.locator(".wk-co-first")).to_have_text("Dana Whitlow · Project Manager · +1 more")
    assert "1 of 3 done" in summary(pg)
    assert row_status(week_json(pg), PRAIRIE) == ["open"]


def test_due_now_is_one_row_per_maintenance_company(env, page_as, expect):
    """Nora moved to Osage Plains and Tess added there, both pinned on a list of their own: ONE Osage
    row under "Due now" ("Due now: 2 maintenance accounts": Kaw Valley and Osage). Following both up
    leaves the row (#1011: only Done closes a row); its Done clears it."""
    nora_elsewhere(env)
    tess = add_tess(env)
    pin_on_its_own_list(env, NORA_C, tess)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator("#wk-due-line")).to_have_text("Due now: 2 maintenance accounts")
    due = pg.locator("#wk-due [data-task]")
    expect(due).to_have_count(1)
    assert due.get_attribute("data-company") == str(OSAGE)
    assert sorted(people_in(due)) == sorted([NORA_C, tess])
    assert "1 of 3 done" in summary(pg), "a pin on its own list is not part of the 10"
    assert pg.locator("[data-dot-task]").count() == 3
    log_by_api(pg, NORA_C, "call", "answered")
    reload_week(pg)
    expect(pg.locator("#wk-due [data-task]")).to_have_count(1)
    expect(pg.locator("#wk-due-line")).to_have_text("Due now: 2 maintenance accounts")
    log_by_api(pg, tess, "meeting")
    reload_week(pg)
    expect(pg.locator("#wk-due [data-task]")).to_have_count(1)
    mark_done(pg, int(due.get_attribute("data-task")))
    reload_week(pg)
    assert pg.locator("#wk-due").count() == 0
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)


@pytest.mark.parametrize("state", ["open", "snoozed"])
def test_give_me_another_never_adds_a_company_already_on_the_list(env, page_as, expect, state):
    """Sue is at Prairie Ridge, on the 10 through Dana's row (open, or taken off: "in any state"), and
    the rest is moved off Prairie Ridge so only the list keeps her out. Two Give me another presses add
    Bluestem and Cottonwood, never Sue, and "1 of 3 done" does not move."""
    sue = add_sue(env)
    rest_over(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    if state == "snoozed":
        assert post_status(pg, "/api/bd/tasks/%d/snooze" % DANA, {"return_week": "1_week"}) == {"ok": True}
        reload_week(pg)
    press_another(pg, expect, "Bluestem Logistics")
    press_another(pg, expect, "Cottonwood & Sons Paving")
    extra = pg.locator(".wk-extra")
    expect(extra.locator(".section-title")).to_have_text("Extra companies")
    names = sorted(t.strip() for t in extra.locator(".wk-co-name").all_inner_texts())
    assert names == ["Bluestem Logistics", "Cottonwood & Sons Paving"], names
    w = week_json(pg)
    assert sue not in [t["contact"]["id"] for t in w["tasks"]], "Sue was added for Prairie Ridge again"
    assert [r["company"]["id"] for r in w["rows"]].count(PRAIRIE) == 1
    assert "1 of 3 done" in summary(pg)
    assert (w["done_count"], w["total"]) == (1, 3)



def test_a_menu_choice_made_while_the_week_refreshes_still_acts(page_as, expect):
    """The cause of a flaky run: after a save, This Week refreshes in the background and redraws its
    rows. A More menu opened before that redraw (it sits on <body>) used to send its choice from the
    old, removed button, so its Done did nothing. The week read that closing the call sheet starts
    is held back here until the menu is open. Dana is made Next up first (Hal's row Done)."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    mark_done(pg, HAL)
    reload_week(pg)
    pg.evaluate("() => { window.__hold = false; window.__gate = new Promise(r => { window.__open = r; });"
                " const get = BDApi.get; BDApi.get = (p, ...a) => window.__hold && p.indexOf('/api/bd/week') === 0"
                " ? window.__gate.then(() => get.call(BDApi, p, ...a)) : get.call(BDApi, p, ...a); }")
    call(pg.locator("#wk-next"))
    sheet(pg).locator('[data-outcome="voicemail"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as Voicemail")
    pg.evaluate("() => { window.__hold = true; }")
    sheet(pg).locator('[data-act="close"]').click()
    expect(sheet(pg)).to_be_hidden()
    nxt = pg.locator("#wk-next [data-task]")
    expect(nxt).to_have_attribute("data-task", str(DANA))
    nxt.locator('[data-act="more"]:visible').first.click()
    expect(pg.locator(".menu")).to_be_visible()
    pg.evaluate("() => { window.__anchor = document.querySelector('#wk-next [data-act=\"more\"][aria-expanded=\"true\"]');"
                " window.__open(); }")
    pg.wait_for_function("() => window.__anchor && !window.__anchor.isConnected", timeout=10000)
    pg.locator('.menu [data-act="done"]').click()
    expect(pg.locator("#week-count")).to_have_text("All 3 done")
    assert [r["status"] for r in week_json(pg)["rows"] if r["id"] == DANA] == ["done"]

def test_a_manager_opens_a_company_row_but_cannot_act_on_it(env, page_as, expect):
    """Devon (manager) looks at Avery's week: Prairie Ridge's row opens to Dana and Sue with their
    titles and phones, beside the company score, and has no Call, More, Custom cadence or Done. The
    server refuses him the row's buttons (403) and the row stays open."""
    sue = add_sue(env)
    _, pg = page_as("/bd/?owner=1", DEVON)
    wait_week(pg)
    row = node(pg, DANA)
    expect(row).to_contain_text("Priority 82")
    row.locator('[data-act="toggle"]').click()
    expect(row.locator('[data-person="%d"]' % sue)).to_contain_text("Estimator · 913-555-0107")
    expect(row.locator('[data-person="%d"]' % DANA_C)).to_contain_text("Project Manager · 913-555-0101")
    for sel in ('[data-act="call"]', '[data-act="more"]', '[data-act="snooze"]', '[data-act="done"]', 'a[href^="tel:"]'):
        assert row.locator(sel).count() == 0, sel
    for act in ("snooze", "done"):
        got = post_status(pg, "/api/bd/tasks/%d/%s" % (DANA, act))
        assert got.get("status") == 403, (act, got)
    assert row_status(week_json(pg, owner=1), PRAIRIE) == ["open"]


# ── the maintenance banner at the top of This Week ───────────────────────────────────────────────
# Hanz: "could we have a banner for maintenance accounts", at the top of This Week. The seed's week has
# one maintenance company due (Kaw Valley: Hal), so the banner says "1 maintenance account due this
# week"; Nora pinned on a list of her own (moved to Osage Plains first: a company of her own) makes 2.
BANNER = "#wk-due-banner"
BANNER_ONE = "1 maintenance account due this week"
DEJAVU = '#main, #main * { font-family: "DejaVu Sans", sans-serif !important; }'


def active_id(pg):
    return pg.evaluate("() => document.activeElement && document.activeElement.id")


def test_the_banner_shows_the_seeds_due_count_above_the_progress_card(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    banner = pg.locator(BANNER)
    expect(banner).to_be_visible()
    expect(banner.locator("#wk-due-banner-h")).to_have_text(BANNER_ONE)
    expect(banner).not_to_contain_text("stay on the list")      # #1011: only Done closes a row
    assert banner.get_attribute("aria-labelledby") == "wk-due-banner-h"
    assert banner.evaluate("el => el.tagName") == "SECTION"
    assert banner.locator("svg").count() == 1, "one icon"
    # Measured once the sidebar has finished sliding in: the week can land inside its 200ms
    # margin-left transition, and the banner and the card are read a few ms apart while it moves.
    settled(pg)
    head, box, card = (pg.locator(".wk-head").bounding_box(), banner.bounding_box(), pg.locator("#summary").bounding_box())
    assert head["y"] + head["height"] <= box["y"] + 1, "under the page header"
    assert box["y"] + box["height"] <= card["y"] + 1, "above the progress card"
    assert abs(box["x"] - card["x"]) <= 1 and abs(box["width"] - card["width"]) <= 1, "as wide as the progress card"
    expect(pg.locator("#summary #wk-due-line")).to_have_text(DUE_ONE)       # the card's own line stays


def test_the_banner_is_calm_blue_not_the_caution_yellow_of_the_due_pill(page_as, expect):
    """Hanz: "could we have a different color for the maintenance banner" -> Calm blue (2026-11-24)."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    banner = pg.locator(BANNER)
    expect(banner).to_be_visible()
    look = banner.evaluate("el => { const s = getComputedStyle(el); return [s.backgroundColor, s.color]; }")
    assert look == ["rgb(237, 242, 247)", "rgb(74, 107, 138)"], look      # --bd-info-bg, --bd-info


def test_show_moves_focus_to_next_up_and_changes_nothing(page_as, expect):
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    before = week_json(pg)
    pg.locator(BANNER + ' [data-act="show-due"]').click()
    pg.wait_for_function("() => document.activeElement && document.activeElement.id === 'wk-next'", timeout=5000)
    assert focus_is_on_the_page(pg)
    expect(pg.locator("#wk-next [data-task]")).to_have_attribute("data-task", str(HAL))
    expect(pg.locator("#wk-next")).to_be_in_viewport()
    # By keyboard as well: Tab to Show, Enter.
    pg.locator(BANNER + ' [data-act="show-due"]').focus()
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => document.activeElement && document.activeElement.id === 'wk-next'", timeout=5000)
    after = week_json(pg)
    assert [(r["id"], r["status"]) for r in after["rows"]] == [(r["id"], r["status"]) for r in before["rows"]]
    assert after["due_count"] == before["due_count"] == 1


def test_a_redraw_keeps_focus_on_show(page_as, expect):
    """A background refresh (here the one a saved call on Dana starts, held until focus is on Show)
    redraws the banner: focus stays on Show, it does not drop to <body>."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    pg.evaluate("() => { window.__hold = false; window.__gate = new Promise(r => { window.__open = r; });"
                " const get = BDApi.get; BDApi.get = (p, ...a) => window.__hold && p.indexOf('/api/bd/week') === 0"
                " ? window.__gate.then(() => get.call(BDApi, p, ...a)) : get.call(BDApi, p, ...a); }")
    pg.evaluate("() => { window.__hold = true; }")
    call(node(pg, DANA))
    sheet(pg).locator('[data-outcome="voicemail"]').click()
    sheet(pg).locator('[data-act="close"]').click()
    expect(sheet(pg)).to_be_hidden()
    pg.locator(BANNER + ' [data-act="show-due"]').focus()
    pg.evaluate("() => { window.__shown = document.activeElement; window.__open(); }")
    pg.wait_for_function("() => !window.__shown.isConnected", timeout=10000)
    expect(pg.locator(BANNER + ' [data-act="show-due"]')).to_be_focused()


def test_when_a_refresh_takes_the_banner_away_from_under_show_focus_stays_on_the_page(page_as, expect):
    """Focus is on Show while a held refresh (the one Done on Dana starts) comes back with nothing due:
    Hal's row was marked Done elsewhere meanwhile, so Next up's Call (his) goes with the repaint. Focus lands on a control on show after the repaint, never on <body>."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    pg.evaluate("() => { window.__hold = false; window.__gate = new Promise(r => { window.__open = r; });"
                " const get = BDApi.get; BDApi.get = (p, ...a) => window.__hold && p.indexOf('/api/bd/week') === 0"
                " ? window.__gate.then(() => get.call(BDApi, p, ...a)) : get.call(BDApi, p, ...a); }")
    pg.evaluate("() => { window.__hold = true; }")
    choose(pg, node(pg, DANA), "done")
    expect(pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)).to_be_visible()
    mark_done(pg, HAL)                              # Hal's row Done elsewhere: the week now has 0 due
    pg.locator(BANNER + ' [data-act="show-due"]').focus()
    pg.evaluate("() => { window.__open(); }")
    expect(pg.locator(BANNER)).to_be_hidden()
    expect(node(pg, HAL)).to_have_attribute("data-status", "done")
    settled(pg)
    assert focus_is_on_the_page(pg), pg.evaluate("() => document.activeElement && document.activeElement.outerHTML.slice(0, 120)")
    assert pg.evaluate("() => document.activeElement.getClientRects().length > 0"), "focus is on a control on show"


def test_the_banner_goes_at_once_when_the_last_due_row_is_done(page_as, expect):
    """A voicemail on Hal leaves Kaw Valley's row open (#1011), so the banner stays; its Done takes it
    off: the banner goes from what Done returned, even when every later read of the week fails, and
    the change is said in the page's live region."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator(BANNER)).to_be_visible()
    assert "maintenance" not in pg.locator("#live").text_content(), "the first paint announces nothing"
    pg.evaluate("() => { const get = BDApi.get; BDApi.get = (p, ...a) => p.indexOf('/api/bd/week') === 0"
                " ? Promise.reject(new Error('offline')) : get.call(BDApi, p, ...a); }")
    call(pg.locator("#wk-next"))
    sheet(pg).locator('[data-outcome="voicemail"]').click()
    expect(sheet(pg).locator("[data-saved]")).to_contain_text("Saved as Voicemail")
    sheet(pg).locator('[data-act="close"]').click()
    expect(sheet(pg)).to_be_hidden()
    expect(pg.locator(BANNER)).to_be_visible()
    pg.locator('#wk-next .wk-next-acts [data-act="done"]').click()
    expect(pg.locator(BANNER)).to_be_hidden()
    expect(pg.locator("#live")).to_have_text("No maintenance accounts due this week.")
    assert pg.locator(BANNER + " *").count() == 0


def test_the_banner_counts_a_second_pin_and_says_so(env, page_as, expect):
    """Nora is pinned on a list of her own after the page has drawn (as a company move elsewhere
    would); the next refresh of the week (the one Give me another's answer brings) shows 2 and says so."""
    nora_elsewhere(env)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator("#wk-due-banner-h")).to_have_text(BANNER_ONE)
    pin_on_its_own_list(env, NORA_C)
    pg.locator("#ten-more-btn").click()
    expect(pg.locator("#wk-due-banner-h")).to_have_text("2 maintenance accounts due this week")
    expect(pg.locator("#live")).to_have_text("2 maintenance accounts due this week.")
    pg.locator(BANNER + ' [data-act="show-due"]').click()
    pg.wait_for_function("() => document.activeElement && document.activeElement.id === 'wk-next'", timeout=5000)


def test_switching_whose_list_redraws_the_banner_for_that_list(page_as, expect):
    """Devon (manager) on Avery's week sees her banner; Blair's list has nothing due, so none; back on
    Avery's it shows again. A switch is said as "Showing <name>'s list.", not as a count change."""
    _, pg = page_as("/bd/?owner=1", DEVON)
    wait_week(pg)
    expect(pg.locator("#wk-due-banner-h")).to_have_text(BANNER_ONE)
    pg.select_option("#owner-pick", "2")
    expect(pg.locator("#wk-greeting")).to_have_text("Blair's week")
    wait_week(pg)
    expect(pg.locator(BANNER)).to_be_hidden()
    expect(pg.locator("#live")).to_have_text("Showing Blair Fenn's list.")
    pg.select_option("#owner-pick", "1")
    expect(pg.locator("#wk-greeting")).to_have_text("Avery's week")
    wait_week(pg)
    expect(pg.locator("#wk-due-banner-h")).to_have_text(BANNER_ONE)
    expect(pg.locator("#live")).to_have_text("Showing Avery Quill's list.")
    pg.locator(BANNER + ' [data-act="show-due"]').click()
    pg.wait_for_function("() => document.activeElement && document.activeElement.id === 'wk-next'", timeout=5000)


@pytest.mark.parametrize("viewport", [PHONE, {"width": 320, "height": 700}], ids=["390", "320"])
def test_on_a_phone_the_banner_wraps_and_show_is_reachable(page_as, expect, viewport):
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    pg.add_style_tag(content=DEJAVU)
    settled(pg)
    banner = pg.locator(BANNER)
    expect(banner).to_be_visible()
    over = sideways(pg)
    assert over <= 1, "scrolls sideways by %dpx at %d wide" % (over, viewport["width"])
    box = banner.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"] + 0.5, box
    assert banner.locator(".wk-due-banner-sub").count() == 0, "#1011: no stays line"
    for sel in ("#wk-due-banner-h", '[data-act="show-due"]'):
        b = banner.locator(sel).bounding_box()
        assert b["x"] >= box["x"] - 0.5 and b["x"] + b["width"] <= box["x"] + box["width"] + 0.5, (sel, b, box)
    ico, h = banner.locator(".wk-due-banner-ico").bounding_box(), banner.locator("#wk-due-banner-h").bounding_box()
    assert ico["x"] + ico["width"] <= h["x"] and ico["y"] < h["y"] + h["height"], ("the icon sits beside the heading", ico, h)
    show = banner.locator('[data-act="show-due"]')
    assert show.bounding_box()["height"] >= 44, "a thumb-sized button"
    show.click()
    pg.wait_for_function("() => document.activeElement && document.activeElement.id === 'wk-next'", timeout=5000)
    assert sideways(pg) <= 1


def test_the_banner_is_absent_while_the_next_list_loads_and_on_its_load_error(page_as, expect):
    """Spec point 1: no banner while a list loads or after it fails to. A manager on Avery's list (one
    company due) switches to Blair's with the week fetch held: the banner is gone while it loads and
    stays gone on Blair's list (nothing due). Switching back to Avery's with the fetch failing keeps
    it gone. (Found by the independent verifier: removing hideBanner() from showLoading passed every
    other banner test.)"""
    banner = "#wk-due-banner"
    _, pg = page_as("/bd/?owner=1", DEVON)
    wait_week(pg)
    expect(pg.locator(banner)).to_be_visible()
    pg.evaluate("() => { window.__hold = false; window.__gate = new Promise(r => { window.__open = r; });"
                " const get = BDApi.get; BDApi.get = (p, ...a) => window.__hold && p.indexOf('/api/bd/week') === 0"
                " ? window.__gate.then(() => get.call(BDApi, p, ...a)) : get.call(BDApi, p, ...a); }")
    pg.evaluate("() => { window.__hold = true; }")
    pg.select_option("#owner-pick", "2")
    expect(pg.locator(banner)).to_be_hidden()
    pg.evaluate("() => { window.__open(); }")
    expect(pg.locator("#wk-greeting")).to_have_text("Blair's week")
    expect(pg.locator(banner)).to_be_hidden()
    pg.evaluate("() => { const get = BDApi.get; BDApi.get = (p, ...a) => p.indexOf('/api/bd/week') === 0"
                " ? Promise.reject(Object.assign(new Error('The BD database is not answering.'), {status: 503}))"
                " : get.call(BDApi, p, ...a); }")
    pg.select_option("#owner-pick", "1")
    expect(pg.locator("#lists")).to_contain_text("not answering", timeout=15000)
    expect(pg.locator(banner)).to_be_hidden()


# ── Last connection (#858) ───────────────────────────────────────────────────────────────────────
# The company's latest live talk, meeting or hosted event, or email or text someone there sent us, as
# an exact date. On the seed: Kaw Valley (Next up) Hal's answered call Thu Aug 20; Prairie Ridge LLC
# Dana's answered call Tue Oct 20; Give me another's Bluestem Logistics only an email WE sent (Lena),
# so nothing; Cottonwood & Sons Paving Marisa's meeting Mon Jun 15.
def log_at(pg, cid, kind, direction, at="2026-11-03T09:15:00-06:00"):
    """Log a made-up entry with a direction and a time, through the page's own BDApi."""
    body = {"kind": kind, "direction": direction, "occurred_at": at, "summary": "Made-up test entry."}
    return pg.evaluate("([cid, b]) => BDApi.post(BDApi.path('contacts', cid, 'interactions'), b)", [cid, body])


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_next_up_and_every_row_show_the_companys_last_connection(page_as, expect, viewport):
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    expect(pg.locator("#wk-next .wk-next-conn")).to_have_text("Last connection Aug 20, 2026")
    expect(pg.locator("#wk-next .wk-next-conn")).to_be_visible()
    dana = node(pg, DANA).locator(".wk-co-conn")
    expect(dana).to_have_text("Last connection Oct 20, 2026")
    expect(dana).to_be_visible()
    settled(pg)
    assert sideways(pg) <= 1
    card = pg.locator("#wk-rest .card").bounding_box()
    b = dana.bounding_box()
    assert b["x"] + b["width"] <= card["x"] + card["width"] + 0.5, b
    if viewport is DESKTOP:
        press_another(pg, expect, "Bluestem Logistics")
        press_another(pg, expect, "Cottonwood & Sons Paving")
        extra = pg.locator(".wk-extra")
        expect(extra.locator('[data-company="16"] .wk-co-conn')).to_have_text("No connection yet")
        expect(extra.locator('[data-company="12"] .wk-co-conn')).to_have_text("Last connection Jun 15, 2026")


def test_a_text_from_anyone_at_the_company_moves_its_last_connection_and_one_we_sent_does_not(env, page_as,
                                                                                               expect):
    """Nora (Kaw Valley, never talked live, a Primary contact so she leads Next up whether or not she is
    still due, #1015) texts us on Tue Nov 3: Next up reads Nov 3. A text we send Dana on Nov 3 leaves
    Prairie Ridge on her Oct 20 call; the score's Last live talk beside Next up is Nora's own, and a
    text is not one: none yet."""
    make_primary(env[1], NORA_C)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    log_at(pg, NORA_C, "sms", "in")
    log_at(pg, DANA_C, "sms", "out")
    reload_week(pg)
    expect(pg.locator("#wk-next .wk-next-conn")).to_have_text("Last connection Nov 3, 2026")
    expect(pg.locator("#wk-next .wk-next-side")).to_contain_text("No live talk yet.")
    expect(node(pg, DANA).locator(".wk-co-conn")).to_have_text("Last connection Oct 20, 2026")


# ── They sent it (#867): logging an email or text from a row ─────────────────────────────────────
@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_a_reply_logged_from_a_row_as_they_sent_it_moves_the_rows_last_connection(page_as, expect, viewport):
    """Dana's row (last connection her Oct 20 call). Avery logs the text she sent Dana today from the
    row's More menu, "I sent it" (the default): "Saved as Text to Dana.", the row still reads Oct 20.
    Then Dana's email reply, "They sent it": the row reads today, and stays open (an email or text is
    not a call, so the row is not done)."""
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    if viewport is PHONE:
        node(pg, DANA).locator('[data-act="toggle"]').click()       # a phone's row opens for its menu
    choose(pg, node(pg, DANA), "log-message")
    sh = sheet(pg)
    expect(sh.locator("#call-title")).to_have_text("Email or text")
    expect(sh.locator('[data-act="msg-dir"][data-dir="out"]')).to_have_attribute("aria-pressed", "true")
    sh.locator('[data-outcome="sms"]').click()
    expect(sh.locator("[data-saved]")).to_contain_text("Saved as Text to Dana.")
    sh.locator('[data-act="rec-confirm"]').click()
    expect(sh).to_be_hidden()
    expect(node(pg, DANA).locator(".wk-co-conn")).to_have_text("Last connection Oct 20, 2026")

    choose(pg, node(pg, DANA), "log-message")
    sh.locator('[data-act="msg-dir"][data-dir="in"]').click()
    sh.locator('[data-outcome="email"]').click()
    expect(sh.locator("[data-saved]")).to_contain_text("Saved as Email from Dana.")
    sh.locator('[data-act="rec-confirm"]').click()
    expect(sh).to_be_hidden()
    expect(node(pg, DANA).locator(".wk-co-conn")).to_have_text("Last connection Nov 4, 2026")
    assert [r["status"] for r in week_json(pg)["rows"] if r["id"] == DANA] == ["open"]
    assert focus_is_on_the_page(pg)
    settled(pg)
    assert sideways(pg) <= 1


def test_back_to_call_outcomes_from_the_email_or_text_tiles(page_as, expect):
    """The call sheet offers "It was an email or text" beside "It was a meeting"; Back to call outcomes
    gives the call tiles back, and nothing is saved until a tile is picked."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    call(node(pg, DANA))
    sh = sheet(pg)
    sh.locator('[data-act="msg-mode"]').click()
    assert sh.locator("[data-outcome]").evaluate_all("els => els.map(e => e.dataset.outcome)") == ["email", "sms"]
    expect(sh.locator('[data-act="msg-mode"]')).to_have_text("Back to call outcomes")
    sh.locator('[data-act="msg-mode"]').click()
    assert sh.locator("[data-outcome]").evaluate_all("els => els.map(e => e.dataset.outcome)") == [
        "answered", "voicemail", "no_answer", "wrong"]
    expect(sh.locator('[data-act="msg-mode"]')).to_be_focused()
    sh.locator('[data-act="close"]').click()
    expect(toasts(pg)).to_contain_text("Nothing saved.")


# ── the start week (#866) ─────────────────────────────────────────────────────────────────────────
def set_start_week(pg, week):
    return pg.evaluate("w => BDApi.put('/api/bd/contacts/accounts/17/start-week', {start_week: w})", week)


def test_an_account_is_not_on_this_week_before_its_start_week(page_as, expect):
    """Kaw Valley Cold Storage's start week set to Mon, Nov 16, through the page's BDApi, as Avery owns
    it: Hal's due row comes off this week's list at once ("Due now" is gone, "N of 10 done" keeps the
    slot), and the admin's run of next week's list (Nov 9) leaves the account out, though Nora was never
    followed up. Nothing else on the week moves."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(node(pg, HAL)).to_be_visible()
    expect(pg.locator("#wk-due-line")).to_have_text(DUE_ONE)
    assert set_start_week(pg, "2026-11-16")["calls_off"] == 1
    reload_week(pg)
    expect(pg.locator("#main .wk-maint[data-task]")).to_have_count(0)
    expect(pg.locator("#wk-due-line")).to_have_count(0)
    _, admin = page_as("/bd/?owner=1", EMERY)
    wait_week(admin)
    assert post_status(admin, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    nxt = week_json(admin, owner=1, week_start="2026-11-09")["tasks"]
    assert nxt and not {t["contact"]["id"] for t in nxt} & {HAL_C, NORA_C}
    assert "maintenance" not in [t["kind"] for t in nxt]


def test_the_start_weeks_own_list_has_it(page_as, expect):
    """Start week Mon, Nov 9 (next week): this week's row comes off, and next week's list, built by the
    admin's run on Wednesday, pins Nora's follow-up first, light green in the next week's preview. Dana's
    row is marked Done first: left open it would carry over to the top of next week (#1012)."""
    _, pg = page_as("/bd/?owner=1", EMERY)
    wait_week(pg)
    assert set_start_week(pg, "2026-11-09")["calls_off"] == 1
    mark_done(pg, DANA)
    assert post_status(pg, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    nxt = week_json(pg, owner=1, week_start="2026-11-09")["tasks"]
    assert [(t["contact"]["id"], t["kind"]) for t in nxt][:1] == [(NORA_C, "maintenance")]
    reload_week(pg)
    pg.locator('[data-act="next-week"]').click()
    rows = pg.locator("#wk-preview [data-preview-task]")
    expect(rows.first).to_be_visible()
    assert MAINT_PILL in visible_pills(rows.first)


def reopen_sam(url):
    """Sam's Bluestem task (305, Blair's, taken off in the seed) back on Blair's list, open."""
    run_sql(url, "update tasks set status = 'open', snoozed_until = null, snooze_reason = null where id = 305")


# ── No account stars (#1010) ──────────────────────────────────────────────────────────────────────
# Accounts have no star since 2026-12-15. A list built before that still holds rows whose reason reads
# "Starred account"; the page draws them as ordinary rows, green by their category only.
OLD_REASON = "Starred account"


def old_star_rows(url):
    """This week as a Friday build before #1010 left it: Kaw Valley's row (Hal, 301) an old star pick (a BD
    kind on a maintenance account, first reason "Starred account"), Prairie Ridge's (Dana, 302) too, and
    both companies still holding the old, inert starred_by."""
    run_sql(url, "update companies set starred_by = 1, starred_at = bd_now() where id = any(%s)", ([10, 17],))
    run_sql(url, "update tasks set kind = 'followup', reason = %s, reasons = %s where id = %s",
            (OLD_REASON + " · Key account", [OLD_REASON, "Key account"], HAL))
    run_sql(url, "update tasks set reason = %s, reasons = %s where id = %s", (OLD_REASON, [OLD_REASON], DANA))


def test_an_old_starred_row_is_drawn_as_an_ordinary_row(env, page_as, expect):
    old_star_rows(env[1])
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    rows = {r["id"]: r for r in week_json(pg)["rows"]}
    assert rows[HAL]["category"] == "bd" and rows[DANA]["category"] == "bd"
    assert all("starred" not in r for r in rows.values())
    expect(pg.locator("#wk-starred")).to_have_count(0)
    expect(pg.locator("#wk-starred-h")).to_have_count(0)
    assert "Starred" not in summary(pg), "no Starred group in the dots"
    expect(pg.locator("#wk-due-line")).to_have_count(0)
    for tid in (HAL, DANA):
        expect(pg.locator('#main [data-task="%d"]' % tid).first).not_to_have_class(re.compile(r"\bwk-maint\b"))
    expect(pg.locator('#main [data-act="star"]')).to_have_count(0)
    expect(pg.locator("#main .wk-star-gap, #main .wk-next-star")).to_have_count(0)
    assert OLD_REASON not in pg.inner_text("#main"), "the page ignores the old star reason"


def test_a_due_maintenance_row_is_still_green(page_as, expect):
    """The seed's Kaw Valley row (Hal, 301) is a due maintenance row: green, under Next up, by its category."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    assert [r["category"] for r in week_json(pg)["rows"] if r["id"] == HAL] == ["maintenance"]
    expect(pg.locator('#main [data-task="%d"]' % HAL).first).to_have_class(re.compile(r"\bwk-maint\b"))


@pytest.mark.parametrize("viewport", [PHONE, DESKTOP, WIDE], ids=["390", "1280", "1600"])
def test_the_row_head_has_no_star_column(page_as, viewport):
    """Every company row's head starts with the company's toggle: no star and no empty gap before it, so
    the toggle starts at the head's own padding. Nothing scrolls sideways, and on a phone every button on
    the line is a 44px target."""
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    settled(pg)
    got = pg.evaluate("""() => [...document.querySelectorAll('#main .wk-co-head')].map(h => {
      const who = h.querySelector('.wk-who'), first = who && who.firstElementChild;
      const hb = h.getBoundingClientRect(), fb = first ? first.getBoundingClientRect() : null;
      const pad = parseFloat(getComputedStyle(h).paddingLeft);
      return {first: first ? first.className : null, stars: h.querySelectorAll('.bd-star, .wk-star-gap').length,
              lead: fb ? fb.left - hb.left - pad : null,
              acts: [...h.querySelectorAll('.wk-row-acts > *')].filter(b => b.offsetParent)
                      .map(b => { const r = b.getBoundingClientRect(); return [r.width, r.height]; })};
    })""")
    assert got, "the week has rows"
    for g in got:
        assert "wk-co-toggle" in (g["first"] or ""), g
        assert g["stars"] == 0, g
        assert abs(g["lead"]) <= 1, "the toggle starts at the head's padding: %r" % g
        if viewport == PHONE:
            assert g["acts"] and all(w >= 44 - 0.5 and h >= 44 - 0.5 for w, h in g["acts"]), g
    assert sideways(pg) <= 1


# ── Primary contacts (#1015) ─────────────────────────────────────────────────────────────────────
# Next up is Kaw Valley Cold Storage's row (Hal's task 301). Its people are ordered as the build orders
# them: primaries first, best score first, then the rest by score. Unmarked, Nora (48) leads Hal (27).
KAW = 17
HAL_TEL, NORA_TEL = "tel:+17855550110", "tel:+17855550111"
NEXT_NAME = "#wk-next-name"
GOLD = "rgb(253, 246, 227)"          # --bd-warn-bg
BRONZE = "rgb(122, 92, 0)"           # --bd-warn
GREEN = "rgb(232, 244, 236)"         # --bd-ok-bg


def pstar(pg, scope, cid):
    """The primary star of contact `cid` inside `scope` (a button, or a plain star)."""
    return pg.locator('%s [data-contact-primary="%d"]' % (scope, cid))


def make_primary(url, *cids):
    run_sql(url, "update contacts set primary_at = bd_now(), primary_by = 1 where id = any(%s)", (list(cids),))


def primaries_of(url, company):
    return [r["id"] for r in run_sql(url, "select id from contacts where company_id = %s and primary_at is not null"
                                          " order by id", (company,))]


def test_marking_a_primary_on_next_up_makes_them_lead_and_call_dials_them(env, page_as, expect):
    """Avery marks Hal under "Also at Kaw Valley Cold Storage": Next up leads with him at once, its Call
    dials him, his line is gold and his star pressed and focused; Nora moves under "Also at". The row is
    the same row (task 301). She then marks Nora too: Hal stays primary (an account may have several),
    and Nora, the better score, leads. The server keeps both."""
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    expect(pg.locator(NEXT_NAME)).to_have_text("Nora Lindqvist")
    expect(pg.locator(NEXT_CALL)).to_have_attribute("href", NORA_TEL)
    expect(pg.locator("#wk-next .wk-next-who")).not_to_have_class(re.compile(r"\bis-primary\b"))
    btn = pstar(pg, "#wk-next .wk-next-also", HAL_C)
    expect(btn).to_have_attribute("aria-pressed", "false")
    expect(btn).to_have_accessible_name("Primary contact: Hal Brecken")
    btn.click()
    expect(pg.locator(NEXT_NAME)).to_have_text("Hal Brecken")
    expect(pg.locator(NEXT_CALL)).to_have_attribute("href", HAL_TEL)
    expect(pg.locator("#wk-next .wk-next")).to_have_attribute("data-task", str(HAL))
    lead = pstar(pg, "#wk-next .wk-next-namerow", HAL_C)
    expect(lead).to_have_attribute("aria-pressed", "true")
    expect(lead).to_be_focused()
    expect(pg.locator("#wk-next .wk-next-who")).to_have_class(re.compile(r"\bis-primary\b"))
    expect(pstar(pg, "#wk-next .wk-next-also", NORA_C)).to_have_attribute("aria-pressed", "false")
    expect(toasts(pg)).to_contain_text("Hal Brecken is now a primary contact at Kaw Valley Cold Storage.")
    assert primaries_of(env[1], KAW) == [HAL_C]
    wait_week(pg)
    pstar(pg, "#wk-next .wk-next-also", NORA_C).click()
    expect(pg.locator(NEXT_NAME)).to_have_text("Nora Lindqvist")
    expect(pg.locator(NEXT_CALL)).to_have_attribute("href", NORA_TEL)
    expect(pstar(pg, "#wk-next .wk-next-namerow", NORA_C)).to_have_attribute("aria-pressed", "true")
    expect(pstar(pg, "#wk-next .wk-next-also", HAL_C)).to_have_attribute("aria-pressed", "true")
    hal_also = pg.locator('#wk-next .wk-next-also .wk-person[data-person="%d"]' % HAL_C)
    expect(hal_also).to_have_class(re.compile(r"\bis-primary\b"))
    expect(hal_also).to_have_css("background-color", GOLD)  # Hal stays gold under Also at; retries past a redraw
    expect(toasts(pg)).to_contain_text("Nora Lindqvist is now a primary contact at Kaw Valley Cold Storage.")
    assert primaries_of(env[1], KAW) == [HAL_C, NORA_C]
    wait_week(pg)
    reload_week(pg)
    expect(pg.locator(NEXT_NAME)).to_have_text("Nora Lindqvist")
    expect(pstar(pg, "#wk-next .wk-next-also", HAL_C)).to_have_attribute("aria-pressed", "true")
    pstar(pg, "#wk-next .wk-next-namerow", NORA_C).click()
    expect(pg.locator(NEXT_NAME)).to_have_text("Hal Brecken")
    expect(toasts(pg)).to_contain_text("Nora Lindqvist is no longer a primary contact.")
    expect(pstar(pg, "#wk-next .wk-next-also", NORA_C)).to_be_focused()
    assert primaries_of(env[1], KAW) == [HAL_C]


def test_a_primary_line_is_gold_inside_a_green_maintenance_row(env, page_as, expect):
    """Hal is primary at Kaw Valley Cold Storage (maintenance): Next up stays light green and Hal's line
    on it is gold with its bronze edge. Nora, moved to Osage and pinned on a list of her own, is primary
    there: her opened Due now row stays green and her person line inside it is gold."""
    make_primary(env[1], HAL_C)
    nora_elsewhere(env)
    pin_on_its_own_list(env, NORA_C)
    make_primary(env[1], NORA_C)
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    look = """el => { const s = getComputedStyle(el); return {cls: el.className, bg: s.backgroundColor, edge: s.boxShadow}; }"""
    card = pg.locator("#wk-next .wk-next")
    expect(pg.locator(NEXT_NAME)).to_have_text("Hal Brecken")
    assert card.evaluate("e => getComputedStyle(e).backgroundColor") == GREEN
    who = pg.locator("#wk-next .wk-next-who").evaluate(look)
    assert "is-primary" in who["cls"] and who["bg"] == GOLD and BRONZE in who["edge"], who
    due = pg.locator("#wk-due [data-task]").first
    expect(due).to_have_class(re.compile(r"\bwk-maint\b"))
    due.locator('[data-act="toggle"]').first.click()
    line = due.locator('.wk-person[data-person="%d"]' % NORA_C)
    line.wait_for(timeout=10000)
    assert due.evaluate("e => getComputedStyle(e).backgroundColor") == GREEN, "the row stays green"
    got = line.evaluate(look)
    assert "is-primary" in got["cls"] and got["bg"] == GOLD and BRONZE in got["edge"], got


def test_marking_a_closed_rows_person_re_leads_the_row_and_its_call(env, page_as, expect):
    """Sue Marlow (made up) joins Prairie Ridge as Avery's; Dana's row (302) leads with Dana. Avery opens
    the row and marks Sue primary: at once, before the week is read again (held here), the row's first
    line, its first person and that person's Call are Sue's; and still once the read comes back."""
    sue = run_sql(env[1], "insert into contacts (company_id, name, title, phone, category, owner_id, source)"
                  " values (10, 'Sue Marlow', 'Office Manager', '913-555-0141', 'bd', 1, 'manual') returning id")[0]["id"]
    _, pg = page_as("/bd/", AVERY)
    wait_week(pg)
    row = pg.locator('#wk-rest [data-task="%d"]' % DANA)
    expect(row.locator(".wk-co-first")).to_contain_text("Dana Whitlow")
    pg.locator("#wk-t-%d" % DANA).click()
    pg.evaluate("() => { window.__gate = new Promise(r => { window.__open = r; }); window.__asked = 0;"
                " const get = BDApi.get; BDApi.get = (p, ...a) => p.indexOf('/api/bd/week') === 0"
                " ? (window.__asked++, window.__gate.then(() => get.call(BDApi, p, ...a))) : get.call(BDApi, p, ...a); }")
    pstar(pg, '#wk-rest [data-task="%d"] .wk-person' % DANA, sue).click()
    pg.wait_for_function("() => window.__asked > 0", timeout=10000)
    for held in (True, False):
        expect(row.locator(".wk-co-first")).to_contain_text("Sue Marlow")
        expect(row.locator('.wk-person [data-act="call"]').first).to_have_attribute("href", "tel:+19135550141")
        expect(row.locator(".wk-person").first).to_have_attribute("data-person", str(sue))
        expect(row.locator(".wk-person").first).to_have_class(re.compile(r"\bis-primary\b"))
        expect(pstar(pg, '#wk-rest [data-task="%d"]' % DANA, sue)).to_be_focused()
        if held:
            pg.evaluate("() => window.__open()")
    expect(toasts(pg)).to_contain_text("Sue Marlow is now a primary contact at Prairie Ridge Builders LLC.")


def test_a_manager_sees_the_primary_star_but_cannot_press_it(env, page_as, expect):
    make_primary(env[1], HAL_C)
    _, pg = page_as("/bd/?owner=1", DEVON)
    wait_week(pg)
    expect(pg.locator(NEXT_NAME)).to_have_text("Hal Brecken")
    expect(pstar(pg, "#wk-next .wk-next-namerow", HAL_C)).to_have_class(re.compile(r"\bis-static\b"))
    expect(pg.locator("#wk-next .wk-next-who")).to_have_class(re.compile(r"\bis-primary\b"))
    expect(pg.locator('#main [data-act="primary-person"]')).to_have_count(0)


def test_the_primary_star_follows_the_contacts_owner_not_the_accounts(env, page_as, expect):
    """Sam (28) is Blair's, at Bluestem, Avery's account: on Blair's week Blair gets no company star on
    Sam's row (305) but does get Sam's primary star, and pressing it marks Sam."""
    reopen_sam(env[1])
    _, pg = page_as("/bd/", "blair.fenn@example.com")
    wait_week(pg)
    expect(pg.locator('#main [data-task="305"] [data-act="star"]')).to_have_count(0)
    pg.locator("#wk-t-305").click()
    btn = pstar(pg, '#main [data-task="305"] .wk-person', 28)
    expect(btn).to_have_attribute("aria-pressed", "false")
    btn.click()
    expect(pstar(pg, '#main [data-task="305"] .wk-person', 28)).to_have_attribute("aria-pressed", "true")
    expect(toasts(pg)).to_contain_text("Sam Achebe is now a primary contact at Bluestem Logistics.")
    assert primaries_of(env[1], 16) == [28]


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_a_persons_star_sits_left_of_their_avatar_and_name_full_size(page_as, viewport):
    """On an opened row the person's primary star comes before their avatar and name, level with the
    avatar, its icon drawn 18 x 18, as the company's star sits left of the company's icon and name (#900)."""
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    pg.locator("#wk-t-%d" % DANA).click()
    got = pg.evaluate("""id => {
      const p = document.querySelector('#wk-rest [data-task="' + id + '"] .wk-person');
      const b = el => { const r = el.getBoundingClientRect(); return {x: r.left, y: r.top, width: r.width, height: r.height}; };
      const star = p.querySelector('[data-contact-primary]');
      return {star: b(star), av: b(p.querySelector('.avatar')), name: b(p.querySelector('.wk-p-name')),
              svg: b(star.querySelector('svg'))};
    }""", DANA)
    star, av, name, svg = got["star"], got["av"], got["name"], got["svg"]
    assert star["x"] + star["width"] <= av["x"] < name["x"], "star, then the avatar, then the name"
    assert abs((star["y"] + star["height"] / 2) - (av["y"] + av["height"] / 2)) <= 2, "level with the avatar"
    assert (round(svg["width"]), round(svg["height"])) == (18, 18)
    assert star["width"] >= 24 and star["height"] >= 24
    assert not sideways(pg)


# ── Carry-over (#1012) ────────────────────────────────────────────────────────────────────────────
# The Friday batch moves every row left open to the top of next week's 10 (GLOSSARY.md "Carried-over
# row"). On the new week the copy wears "From last week" (WeekRow carried_from_week); on the old week
# the row reads "Carried to next week" under "Taken off this week", with no Undo. The page only ever
# shows the current week, so a copy on THIS week is arranged in SQL (a Friday list of Oct 26 whose rows
# carried into batch 201), and the old row's line comes from the admin's run of next week (Nov 9).
FROM_LAST_WEEK = "From last week"


def carried_into_this_week(url, *task_ids):
    """Each of `task_ids` (on this week's batch 201) made a copy of a row of last week's Friday list
    (Mon, Oct 26), as the Friday batch of Oct 30 would have left them."""
    batch = run_sql(url, "insert into task_batches (owner_id, week_start, kind, generated_at)"
                         " values (1, '2026-10-26', 'friday', '2026-10-23T16:00:00-05:00') returning id")[0]["id"]
    for t in task_ids:
        old = run_sql(url, "insert into tasks (batch_id, contact_id, kind, score, reason, reasons, status)"
                           " select %s, contact_id, kind, score, reason, reasons, 'carried' from tasks where id = %s"
                           " returning id", (batch, t))[0]["id"]
        run_sql(url, "update tasks set carried_from_task_id = %s where id = %s", (old, t))


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_a_carried_row_says_from_last_week_and_is_next_up_when_first(env, page_as, expect, viewport):
    """Dana's row came from last week: its line wears "From last week" (Hal's, not carried, does not).
    Once Hal's maintenance row is Done, Dana's is the first open row, so it is Next up, chip and all."""
    carried_into_this_week(env[1], DANA)
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    w = week_json(pg)
    assert {r["id"]: r["carried_from_week"] for r in w["rows"]} == {HAL: None, DANA: "2026-10-26", PRIYA: None}
    dana = pg.locator('#wk-rest [data-task="%d"]' % DANA)
    expect(dana).to_be_visible()
    assert FROM_LAST_WEEK in visible_pills(dana)
    assert FROM_LAST_WEEK not in visible_pills(pg.locator("#wk-next"))
    expect(pg.locator('#wk-next [data-task="%d"]' % HAL)).to_be_visible()
    mark_done(pg, HAL)
    reload_week(pg)
    expect(pg.locator('#wk-next [data-task="%d"]' % DANA)).to_be_visible()
    assert FROM_LAST_WEEK in visible_pills(pg.locator("#wk-next"))
    assert pg.locator('#wk-rest [data-task="%d"]' % DANA).count() == 0
    assert not sideways(pg)


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_the_friday_run_carries_the_open_rows_and_the_old_week_says_so(page_as, expect, viewport):
    """The admin builds Avery's next list on Wednesday: Hal's and Dana's open rows carry over. This
    week then reads "Carried to next week" for both under "Taken off this week", with no Undo, their
    dots taken off, and the end card counts them; next week's preview puts them first with "From last
    week"."""
    _, pg = page_as("/bd/?owner=1", EMERY, viewport)
    wait_week(pg)
    assert post_status(pg, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    reload_week(pg)
    expect(pg.locator(".wk-end-title")).to_have_text("This week is finished: 1 of 3 done, 2 carried to next week.")
    if pg.locator('[data-act="toggle-done"][aria-expanded="false"]').count():
        pg.locator('[data-act="toggle-done"]:visible').first.click()
    for t in (HAL, DANA):
        row = pg.locator('#wk-done [data-task="%d"][data-status="carried"]' % t)
        expect(row).to_be_visible()
        expect(row.locator(".wk-outcome")).to_have_text("Carried to next week")
        assert row.locator('[data-act="reopen"]').count() == 0, "no Undo on a carried row"
        assert pg.locator('[data-dot-task="%d"].is-off' % t).count() == 1
    expect(pg.locator("#wk-done .wk-sublabel")).to_have_text("Taken off this week")
    assert "Not this week" not in pg.locator("#wk-done").inner_text()
    nxt = week_json(pg, owner=1, week_start="2026-11-09")
    assert [r["carried_from_week"] for r in nxt["rows"]][:2] == ["2026-11-02", "2026-11-02"]
    assert {r["company"]["id"] for r in nxt["rows"][:2]} == {10, 17}
    pg.locator('[data-act="next-week"]').click()
    rows = pg.locator("#wk-preview [data-preview-task]")
    expect(rows.first).to_be_visible()
    for i in (0, 1):
        assert FROM_LAST_WEEK in visible_pills(rows.nth(i))
    assert FROM_LAST_WEEK not in visible_pills(rows.nth(2))
    assert not sideways(pg)


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_done_on_a_carried_row_before_the_week_ends_counts_for_this_week(page_as, expect, viewport):
    """Decided 9: after the Friday run, and until the week ends, a row carried to next week has Done.
    Pressing it counts the row for this week (it moves to the done part) and takes its copy off next
    week's list."""
    _, pg = page_as("/bd/?owner=1", EMERY, viewport)
    wait_week(pg)
    assert post_status(pg, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    reload_week(pg)
    if pg.locator('[data-act="toggle-done"][aria-expanded="false"]').count():
        pg.locator('[data-act="toggle-done"]:visible').first.click()
    row = pg.locator('#wk-done [data-task="%d"][data-status="carried"]' % DANA)
    done = row.locator('[data-act="done"]')
    expect(done).to_be_visible()
    box = done.bounding_box()
    assert box["width"] >= 44 and box["height"] >= 44
    assert not sideways(pg)
    done.click()
    expect(pg.locator('#wk-done [data-task="%d"][data-status="done"]' % DANA)).to_be_visible()
    expect(pg.locator(".wk-end-title")).to_have_text("This week is finished: 2 of 3 done, 1 carried to next week.")
    nxt = week_json(pg, owner=1, week_start="2026-11-09")
    assert 10 not in {r["company"]["id"] for r in nxt["rows"]}, "its copy is off next week's list"
    assert [r["carried_from_week"] for r in nxt["rows"]][:1] == ["2026-11-02"]


def test_give_me_another_after_the_friday_run_says_the_row_went_to_next_week(env, page_as, expect):
    """Decided 9: every row of the week is done and next week's list is built; Give me another puts the
    new company straight on next week's list, and the page says so instead of "added below" (no empty
    "Extra companies" list is drawn on this week)."""
    _, pg = page_as("/bd/?owner=1", EMERY)
    wait_week(pg)
    mark_done(pg, HAL)
    mark_done(pg, DANA)
    assert post_status(pg, "/api/bd/admin/weekly/run", {"owner": 1}) == {"ok": True}
    co = run_sql(env[1], "insert into companies (name, normalized_name) values ('Test Mill', 'test mill') returning id")
    run_sql(env[1], "insert into contacts (company_id, name, phone, category, owner_id)"
            " values (%s, 'Kit Test', '913-555-0150', 'bd', 1)", (co[0]["id"],))
    reload_week(pg)
    pg.locator("#ten-more-btn").click()
    expect(toasts(pg)).to_contain_text("Test Mill added to next week's list.")
    assert pg.locator(".wk-extra").count() == 0
    nxt = week_json(pg, owner=1, week_start="2026-11-09")
    assert "Test Mill" in [r["company"]["name"] for r in nxt["rows"] if r["carried_from_week"] == "2026-11-02"]


# ── Custom cadence (#1107, spec #1106): the picker, the taken-off line and Undo, on a computer and a phone ──
# The seed's Wednesday, Nov 4, 2026, in the week of Nov 2. Worked by hand (bd/return_weeks.py parse):
#   1 week   -> Mon, Nov 9       (the Monday after the row's week)
#   2 weeks  -> Mon, Nov 16
#   1 month  -> Fri, Dec 4  -> its Monday, Nov 30
#   3 months -> Thu, Feb 4, 2027 -> its Monday, Feb 1, 2027
#   a picked Thu, Nov 19 -> Mon, Nov 16; a picked Fri, Nov 6 is in the row's own week: refused
CADENCE_LABELS = ["1 week: %s back the week of Nov 9", "2 weeks: %s back the week of Nov 16",
                  "1 month: %s back the week of Nov 30", "3 months: %s back the week of Feb 1, 2027"]


def return_weeks_of(url, company, owner=1):
    return [str(r["week_start"]) for r in run_sql(
        url, "select week_start from return_weeks where company_id = %s and owner_id = %s", (company, owner))]


@pytest.mark.parametrize("viewport", [DESKTOP, {"width": 375, "height": 812}], ids=["1280", "375"])
def test_the_custom_cadence_picker_names_the_company_refuses_a_bad_date_and_undo_clears_it(env, page_as, expect, viewport):
    """#1107: the line's Custom cadence opens a picker named for the company whose four choices each say
    the week they mean (C1). Escape changes nothing. A picked day in the row's own week is refused in the
    picker's own words and nothing is sent; a day two weeks on takes the row off: the toast and the
    taken-off line say "Back the week of Nov 16", the return week is saved, nothing counts as done. The
    row's Undo puts it back and clears the return week. Every control is 44px or more on the phone."""
    _base, url, _b = env
    _, pg = page_as("/bd/", AVERY, viewport)
    wait_week(pg)
    settled(pg)
    off = node(pg, DANA).locator(LINE_OFF)
    off.click()
    dlg = pg.locator(".cc-dialog")
    expect(dlg).to_be_visible()
    expect(dlg).to_have_attribute("role", "dialog")
    expect(dlg).to_have_attribute("aria-modal", "true")
    expect(dlg.locator(".dialog-title")).to_have_text("Custom cadence for " + PRAIRIE_NAME)
    assert dlg.locator("[data-cc]").evaluate_all("bs => bs.map(b => b.getAttribute('aria-label'))") == \
        [x % PRAIRIE_NAME for x in CADENCE_LABELS]
    assert [re.sub(r"\s+", " ", t).strip() for t in dlg.locator("[data-cc]").all_inner_texts()] == \
        ["1 week Week of Nov 9", "2 weeks Week of Nov 16", "1 month Week of Nov 30", "3 months Week of Feb 1, 2027"]
    expect(dlg.get_by_label("Or pick a date")).to_be_visible()
    if viewport is not DESKTOP:
        for c in dlg.locator("button, input").all():
            b = c.bounding_box()
            assert b["height"] >= 44 - 0.5 and b["x"] >= -0.5 and b["x"] + b["width"] <= 375 + 0.5, b
    pg.keyboard.press("Escape")
    expect(dlg).to_have_count(0)
    assert row_status(week_json(pg), PRAIRIE) == ["open"] and return_weeks_of(url, PRAIRIE) == []
    expect(off).to_be_focused()                                     # focus goes back to the button

    off.click()
    dlg.get_by_label("Or pick a date").fill("2026-11-06")
    dlg.locator('[data-act="date"]').click()
    expect(dlg.locator(".cc-err")).to_have_text("Pick a day after this row's week.")
    expect(dlg.get_by_label("Or pick a date")).to_have_attribute("aria-invalid", "true")
    assert row_status(week_json(pg), PRAIRIE) == ["open"], "nothing was sent"
    dlg.get_by_label("Or pick a date").fill("2026-11-19")
    expect(dlg.locator(".cc-err")).to_be_hidden()
    dlg.locator('[data-act="date"]').click()
    expect(toasts(pg)).to_contain_text(PRAIRIE_NAME + " is off this week's list. Back the week of Nov 16.")
    expect(pg.locator("#bd-live")).to_contain_text("Back the week of Nov 16")      # said out loud too
    assert row_status(week_json(pg), PRAIRIE) == ["snoozed"]
    assert return_weeks_of(url, PRAIRIE) == ["2026-11-16"]
    assert "1 of 3 done" in summary(pg), "Custom cadence is not Done"
    if pg.locator('[data-act="toggle-done"][aria-expanded="false"]').count():
        pg.locator('[data-act="toggle-done"]:visible').first.click()
    line = pg.locator('#wk-done [data-task="%d"][data-status="snoozed"]' % DANA)
    expect(line.locator(".wk-outcome")).to_have_text("Back the week of Nov 16")
    line.locator('[data-act="reopen"]').click()
    expect(pg.locator('#wk-rest [data-task="%d"][data-status="open"]' % DANA)).to_be_visible()
    assert row_status(week_json(pg), PRAIRIE) == ["open"] and return_weeks_of(url, PRAIRIE) == []
    assert sideways(pg) <= 1


def test_a_row_an_old_not_this_week_took_off_still_reads_not_this_week(page_as, expect):
    """#1107: rows already snoozed keep their snooze until it ends. Sam's Bluestem row (305) was taken
    off Blair's list the old way in the seed: it still reads "Not this week", with no Custom cadence on it."""
    _, pg = page_as("/bd/", "blair.fenn@example.com")
    wait_week(pg)
    if pg.locator('[data-act="toggle-done"][aria-expanded="false"]').count():
        pg.locator('[data-act="toggle-done"]:visible').first.click()
    row = pg.locator('#wk-done [data-task="305"][data-status="snoozed"]')
    expect(row.locator(".wk-outcome")).to_have_text("Not this week")
