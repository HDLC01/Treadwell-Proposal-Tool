"""Urgent cards pinned, and the pop-up (#971, spec #967 seam 2), in a real Chromium.

The page is served by the live app (tests/_bd_browser.py: sign-in faked only inside the test
process), under a strict Content-Security-Policy added to the page's own answer here: scripts from
our origin only, and no inline style attribute anywhere in the bell. /api/bell and its actions are
answered INSIDE THE TEST'S BROWSER CONTEXT by FakeBell, which records every request, so what is
checked is the page: what a person sees, hears and can reach, and what it sends. The server's half
(which cards are pinned, which may pop up, what Close and Open change) is test_bell_urgent.py.

The page's clock is Playwright's: it is stopped once the page has loaded and moved on by hand, so
"a minute later" and "5 minutes later" are exact and nothing ticks behind the test's back.

What it proves:
  * an unread Urgent card is pinned in an "Urgent" group above Today, and red; the tab title carries
    the badge;
  * ONE pop-up at a time with "N more urgent items", in ONE assertive alert live region, as plain
    text; it stays until clicked (ten minutes of checks later it is still there);
  * Open sends read for that card and goes to it; Close sends seen for that card and shows the next;
  * a Close in one tab clears the pop-up in another tab on that tab's next check;
  * Close sends the Urgent row it showed, and a newer Urgent row on a closed card pops up again;
  * a tab opened just after a Close does not get the closed pop-up back from the older answer;
  * a hidden tab with its panel open marks nothing seen until the person comes back to it;
  * two open tabs make one check, not two, and the second tab shows the first tab's answer; a tab
    finding another holding the check does not check too; a check with no answer is given up, so
    the next one still goes out;
  * a hidden tab checks at most every 5 minutes, and says it is hidden;
  * the pop-up's buttons are reached with the keyboard, and Enter works them;
  * every pop-up action is also in the panel (the card's link reads it; opening the panel is seen);
  * no inline style and no script the CSP refuses; buttons are 44px on a phone.

PUBLIC REPO: every Project and person below is made up.
"""
import copy
import json
import urllib.parse
from datetime import datetime, timezone

import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app

ME = "pat.estimator@example.com"
PAGE = "/trash.html"
RED_DARK = "rgb(158, 0, 31)"          # --tw-red-dark
RED = "rgb(200, 16, 46)"              # --tw-red
START = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)   # 9:00 AM Central, a Tuesday

# Scripts from our origin only (no inline script, no inline handler), and no inline style ATTRIBUTE:
# stricter than production's, which still allows inline styles elsewhere in the tool (.zap/rules.tsv).
CSP = ("default-src 'self'; script-src 'self' https://cdn.jsdelivr.net; style-src 'self' 'unsafe-inline'; "
       "style-src-attr 'none'; img-src 'self' data: blob:; connect-src 'self'")

# Every CSP refusal the page meets, with whether it was inside the bell; and a switch the test turns
# to make the page hidden, which a real browser only does when the person changes tab.
WATCH = r"""
(function () {
  window.__csp = [];
  document.addEventListener("securitypolicyviolation", function (e) {
    var t = e.target, inBell = false;
    while (t && t.nodeType === 1) {
      if (t.id === "tw-urgent" || t.id === "tw-notif-panel" || t.id === "tw-bell") { inBell = true; break; }
      t = t.parentNode;
    }
    window.__csp.push({ directive: e.violatedDirective, sample: e.sample || "", inBell: inBell });
  }, true);
  window.__twHidden = false;
  Object.defineProperty(Document.prototype, "hidden",
    { configurable: true, get: function () { return !!window.__twHidden; } });
  Object.defineProperty(Document.prototype, "visibilityState",
    { configurable: true, get: function () { return window.__twHidden ? "hidden" : "visible"; } });
})();
"""


def card(cid, title, body, row_id, **kw):
    out = {"id": cid, "event_id": row_id, "kind": "portal_message", "level": "urgent", "unread": True,
           "unseen": True, "pinned": True, "more": 0, "row_id": row_id, "title": title, "body": body,
           "icon": "message", "link": "/trash.html?open=" + cid.split(":")[-1], "is_test": False,
           "group": "today", "time_label": "8:40 AM", "mine": True}
    out.update(kw)
    return out


JAYHAWK = card("project|proposal:p1", "Dana · Jayhawk", "When can you start?", 14,
               group="earlier", time_label="Dec 11")
SYSCO = card("project|proposal:p2", "Lee · Sysco", "Is Monday still on?", 15)
OPENED = card("project|proposal:p3", "Nearman Creek", "Opened the proposal", 9, kind="crm_step",
              level="normal", pinned=False, icon="eye")
FEED = {"ok": True, "set_up": True, "view": "mine", "badge": 3, "urgent": 2,
        "popups": [SYSCO["id"], JAYHAWK["id"]], "popup_rows": {SYSCO["id"]: 15, JAYHAWK["id"]: 14},
        "cards": [SYSCO, JAYHAWK, OPENED]}


ERRORS = {}                 # what each tab logged, by id(page), for a failure's message


class FakeBell:
    """/api/bell and its actions, answered in the test's browser context. Seen for a card takes it
    off the pop-up candidates, read takes it off and unpins it, as the server does."""

    def __init__(self, feed=None):
        self.feed = copy.deepcopy(feed or FEED)
        self.gets = []              # the query of every GET /api/bell ("" for Mine)
        self.posts = []             # (path, body) of every action
        self.hang = 0               # the next N GET /api/bell never get an answer

    def handle(self, route):
        req = route.request
        url = urllib.parse.urlsplit(req.url)
        if req.method == "GET" and url.path == "/api/bell":
            self.gets.append(url.query)
            if self.hang > 0:
                self.hang -= 1
                return lambda route: None          # left pending: the network went quiet
            return self._json(self.feed)
        body = json.loads(req.post_data or "{}")
        self.posts.append((url.path, body))
        cid = body.get("card")
        if cid:
            self.feed["popups"] = [x for x in self.feed["popups"] if x != cid]
            for c in self.feed["cards"]:
                if c["id"] == cid:
                    c["unseen"] = False
                    if url.path == "/api/bell/read":
                        c.update(unread=False, pinned=False)
        return self._json({"ok": True, "set_up": True, "found": True, "badge": self.feed["badge"]})

    def mine_checks(self):
        return [q for q in self.gets if "view=team" not in q]

    @staticmethod
    def _json(body):
        def fulfil(route):
            route.fulfill(status=200, content_type="application/json", body=json.dumps(body))
        return fulfil


def _fulfil(route, body):
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


@pytest.fixture(scope="module")
def env():
    with live_app({ME: "admin"}) as base, browser() as b:
        yield base, b


class Tabs:
    """One signed-in browser context (one person's browser) and its tabs, on a stopped clock."""

    def __init__(self, b, base, fake, viewport=DESKTOP):
        self.base, self.fake = base, fake
        self.first = Page(b, base, viewport, email=ME)
        self.ctx = self.first.ctx
        self.ctx.add_init_script(WATCH)
        self.ctx.clock.install(time=START)
        self.pages = [self.first.page]
        self._wire(self.first.page, own_router=False)

    def _wire(self, pg, own_router=True):
        base = self.base
        logged = ERRORS.setdefault(id(pg), [])
        pg.on("console", lambda m: m.type in ("error", "warning") and logged.append(m.text))
        pg.on("pageerror", lambda e: logged.append("pageerror: %s" % e))
        if own_router:                    # a second tab: outside requests aborted, as Page does
            pg.route("**/*", lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())

        def document(route):
            got = route.fetch()
            headers = dict(got.headers)
            headers["content-security-policy"] = CSP
            route.fulfill(response=got, headers=headers)
        pg.route("**/trash.html*", document)
        pg.route("**/api/trash*", lambda r: _fulfil(r, {"ok": True, "items": [], "drafts": []}))
        pg.route("**/api/bell**", lambda r: self.fake.handle(r)(r))

    def open(self, pg=None):
        pg = pg or self.first.page
        pg.goto(self.base + PAGE)
        pg.wait_for_selector("#tw-bell", state="attached", timeout=15000)
        return pg

    def new_tab(self):
        pg = self.ctx.new_page()
        self._wire(pg)
        self.pages.append(pg)
        return pg

    def stop_clock(self, pg):
        now = pg.evaluate("Date.now()")
        self.ctx.clock.pause_at(datetime.fromtimestamp(now / 1000 + 1, tz=timezone.utc))

    def seconds(self, n, step=30):
        """As minutes(), in steps of `step` seconds."""
        for _ in range(int(n // step)):
            self.ctx.clock.run_for(step * 1000)
            self.first.page.wait_for_timeout(250)

    def minutes(self, n):
        """Move every tab's clock on, a minute at a time, letting each minute's check finish (the
        clock does not wait for the network, and a check still on its way holds the lock)."""
        for _ in range(int(n)):
            self.ctx.clock.run_for(60000)
            self.first.page.wait_for_timeout(250)

    def close(self):
        self.first.close()


@pytest.fixture
def tabs(env):
    base, b = env
    made = []

    def _make(feed=None, viewport=DESKTOP):
        t = Tabs(b, base, FakeBell(feed), viewport)
        made.append(t)
        return t

    yield _make
    for t in made:
        t.close()


def pop_on(pg):
    return pg.evaluate("() => document.getElementById('tw-urgent').classList.contains('is-on')")


def wait_pop(pg, title):
    try:
        pg.wait_for_function("t => { const el = document.getElementById('tw-urgent');"
                             " return !!el && el.classList.contains('is-on') &&"
                             " document.getElementById('tw-urgent-title').textContent === t; }",
                             arg=title, polling=100, timeout=10000)
    except Exception:
        raise AssertionError("no pop-up saying %r; the page logged %r" % (title, ERRORS.get(id(pg))))


def wait_no_pop(pg):
    pg.wait_for_function("() => { const el = document.getElementById('tw-urgent');"
                         " return !!el && !el.classList.contains('is-on'); }",
                         polling=100, timeout=10000)


def loaded(t, pg=None):
    pg = t.open(pg)
    wait_pop(pg, "Lee · Sysco")
    return pg


# ── pinned and red ───────────────────────────────────────────────────────────
def test_unread_urgent_cards_are_pinned_above_today_and_red(tabs):
    t = tabs()
    pg = loaded(t)
    assert pg.title().startswith("(3) "), "the tab title carries the badge"
    pg.click("#tw-bell")
    pg.wait_for_selector("#tw-notif-panel:not([hidden]) .tw-notif-card")
    groups = pg.locator(".tw-notif-group").all_inner_texts()
    assert [g.strip().lower() for g in groups][:2] == ["urgent", "today"]
    titles = pg.locator(".tw-notif-card .tw-notif-title").all_inner_texts()
    assert titles[:2] == ["Lee · Sysco", "Dana · Jayhawk"], "an Urgent card from Dec 11 is still on top"
    pinned = pg.locator(".tw-notif-card.is-pinned")
    assert pinned.count() == 2
    first = pinned.first
    assert first.locator(".tw-notif-title").evaluate("e => getComputedStyle(e).color") == RED_DARK
    assert first.evaluate("e => getComputedStyle(e).borderLeftColor") == RED
    normal = pg.locator(".tw-notif-card:not(.is-pinned) .tw-notif-title").first
    assert normal.evaluate("e => getComputedStyle(e).color") != RED_DARK


# ── the pop-up ───────────────────────────────────────────────────────────────
def test_one_pop_up_in_one_assertive_live_region_says_how_many_more(tabs):
    t = tabs()
    pg = loaded(t)
    assert pg.locator("#tw-urgent").count() == 1
    live = pg.locator("[role=alert]")
    assert live.count() == 1, "one alert live region on the page"
    assert live.get_attribute("aria-live") == "assertive"
    assert live.get_attribute("id") == "tw-urgent-live"
    assert pg.inner_text("#tw-urgent-title") == "Lee · Sysco"
    assert pg.inner_text("#tw-urgent-body") == "Is Monday still on?"
    assert pg.inner_text("#tw-urgent-more") == "1 more urgent item"
    assert pg.is_visible("#tw-urgent-open") and pg.is_visible("#tw-urgent-close")


def test_it_stays_until_clicked(tabs):
    t = tabs()
    pg = loaded(t)
    t.stop_clock(pg)
    t.minutes(10)
    assert len(t.fake.mine_checks()) == 11, "it kept checking, once a minute"
    assert pop_on(pg) and pg.inner_text("#tw-urgent-title") == "Lee · Sysco"
    assert t.fake.posts == [], "nothing was marked seen or read without a click"


def test_close_marks_that_card_seen_and_shows_the_next_then_nothing(tabs):
    t = tabs()
    pg = loaded(t)
    pg.click("#tw-urgent-close")
    wait_pop(pg, "Dana · Jayhawk")
    assert t.fake.posts[-1] == ("/api/bell/seen", {"card": SYSCO["id"], "up_to": 15})
    assert pg.inner_text("#tw-urgent-more") == ""
    pg.click("#tw-urgent-close")
    wait_no_pop(pg)
    assert t.fake.posts[-1] == ("/api/bell/seen", {"card": JAYHAWK["id"], "up_to": 14})
    assert not pg.is_visible("#tw-urgent-open")
    assert urllib.parse.urlsplit(pg.url).path == PAGE, "Close goes nowhere"
    assert not [p for p, _ in t.fake.posts if p == "/api/bell/read"], "Close is not read"


def test_open_marks_it_read_and_goes_to_it(tabs):
    t = tabs()
    pg = loaded(t)
    with pg.expect_navigation():
        pg.click("#tw-urgent-open")
    assert ("/api/bell/read", {"card": SYSCO["id"]}) in t.fake.posts
    assert pg.url.endswith("/trash.html?open=p2")


def test_a_title_holding_markup_is_shown_as_text(tabs):
    pay = '<img src=x onerror="window.__ran=1"> & "q"'
    feed = dict(FEED, popups=[SYSCO["id"]],
                cards=[dict(SYSCO, title=pay, body=pay), JAYHAWK, OPENED])
    t = tabs(feed)
    pg = t.open()
    wait_pop(pg, pay)
    assert pg.inner_text("#tw-urgent-body") == pay
    assert pg.locator("#tw-urgent img").count() == 0
    pg.click("#tw-bell")
    pg.wait_for_selector("#tw-notif-panel:not([hidden]) .tw-notif-card")
    assert pg.locator("#tw-notif-panel img").count() == 0
    assert pg.evaluate("() => window.__ran === undefined")


def test_a_close_in_one_tab_clears_it_in_another_on_its_next_check(tabs):
    t = tabs()
    a = loaded(t)
    b = t.new_tab()
    loaded(t, b)
    t.stop_clock(a)
    a.click("#tw-urgent-close")
    wait_pop(a, "Dana · Jayhawk")
    assert b.inner_text("#tw-urgent-title") == "Lee · Sysco", "the other tab waits for its next check"

    t.minutes(1)

    wait_pop(b, "Dana · Jayhawk")


def test_a_new_urgent_message_on_a_closed_card_pops_up_again(tabs):
    """Lee's message pops up and Pat presses Close. Within the minute Lee writes again: the next
    check names the same card with a newer Urgent row, and that is a new pop-up, not the one closed."""
    t = tabs()
    pg = loaded(t)
    t.stop_clock(pg)
    pg.click("#tw-urgent-close")
    wait_pop(pg, "Dana · Jayhawk")
    pg.click("#tw-urgent-close")
    wait_no_pop(pg)
    sysco = next(c for c in t.fake.feed["cards"] if c["id"] == SYSCO["id"])
    sysco.update(body="Never mind, Tuesday works", row_id=21, event_id=21, unseen=True)
    t.fake.feed["popups"] = [SYSCO["id"]]
    t.fake.feed["popup_rows"] = {SYSCO["id"]: 21}

    t.minutes(1)

    wait_pop(pg, "Lee · Sysco")
    assert pg.inner_text("#tw-urgent-body") == "Never mind, Tuesday works"
    pg.click("#tw-urgent-close")
    wait_no_pop(pg)
    assert t.fake.posts[-1] == ("/api/bell/seen", {"card": SYSCO["id"], "up_to": 21})


def test_a_tab_opened_just_after_a_close_does_not_show_the_closed_pop_up(tabs):
    """The new tab takes the first tab's last answer instead of asking; that answer still named the
    card Pat had just closed, which must not come back in the new tab."""
    t = tabs()
    a = loaded(t)
    t.stop_clock(a)
    a.click("#tw-urgent-close")
    wait_pop(a, "Dana · Jayhawk")
    t.seconds(30)
    checks = len(t.fake.mine_checks())

    b = t.new_tab()
    t.open(b)

    wait_pop(b, "Dana · Jayhawk")
    assert len(t.fake.mine_checks()) == checks, "the new tab took the answer, it did not ask"


def test_a_hidden_tab_with_its_panel_open_marks_nothing_seen(tabs):
    """Pat opens the panel in tab A, then goes to tab B. A new question reaches tab B's check, which
    hands the answer to tab A. Tab A is hidden: nobody is looking at its panel, so it must not mark
    the new question seen (which would take the pop-up away from tab B unread). It marks it seen
    when Pat comes back to tab A."""
    t = tabs()
    a = loaded(t)
    b = t.new_tab()
    loaded(t, b)
    t.stop_clock(a)
    a.click("#tw-bell")
    a.wait_for_selector("#tw-notif-panel:not([hidden]) .tw-notif-card")
    a.evaluate("() => { window.__twHidden = true; document.dispatchEvent(new Event('visibilitychange')); }")
    marked = len(t.fake.posts)
    new = card("project|proposal:p4", "Kim · Nearman", "Can we meet Friday?", 40)
    t.fake.feed["cards"].insert(0, new)
    t.fake.feed["popups"] = [new["id"]]
    t.fake.feed["popup_rows"] = {new["id"]: 40}

    t.minutes(1)

    wait_pop(b, "Kim · Nearman")
    a.wait_for_function("() => document.querySelector('#tw-notif-list .tw-notif-title').textContent"
                        " === 'Kim · Nearman'", polling=100, timeout=10000)
    assert t.fake.posts[marked:] == [], "a hidden panel marked the new question seen"

    a.evaluate("() => { window.__twHidden = false; document.dispatchEvent(new Event('visibilitychange')); }")
    a.wait_for_timeout(250)
    assert ("/api/bell/seen", {"up_to": 40}) in t.fake.posts[marked:], "back on the tab, it is seen"


# ── one check for every tab ──────────────────────────────────────────────────
def test_two_open_tabs_make_one_check_not_two(tabs):
    """The second tab opens half a minute after the first, so their minute timers never fire
    together: only the shared time of the last check stops the second asking as well."""
    t = tabs()
    a = loaded(t)
    t.stop_clock(a)
    assert len(t.fake.mine_checks()) == 1
    t.seconds(30)
    b = t.new_tab()
    loaded(t, b)                                     # shows the first tab's answer
    assert len(t.fake.mine_checks()) == 1, "the second tab asked again on opening"

    t.fake.feed["badge"] = 4
    t.seconds(60)                                    # the first tab's minute; the second's is due

    for pg in (a, b):
        pg.wait_for_function("() => document.title.startsWith('(4) ')", polling=100, timeout=10000)
    assert len(t.fake.mine_checks()) == 2, t.fake.gets

    t.seconds(120, step=10)
    assert len(t.fake.mine_checks()) == 4, "one check a minute for both tabs: %r" % t.fake.gets


def test_a_tab_finding_another_checking_does_not_check_too(tabs):
    """Two tabs whose minutes fall together (after the computer wakes from sleep) take turns through
    one Web Lock: while another tab holds it, this one does not ask."""
    t = tabs()
    pg = loaded(t)
    t.stop_clock(pg)
    pg.evaluate("() => { navigator.locks.request('tw-bell-check',"
                " () => new Promise(r => { window.__release = r; })); }")
    n = len(t.fake.mine_checks())

    t.minutes(3)

    assert len(t.fake.mine_checks()) == n, "it checked while another tab held the check"
    pg.evaluate("() => window.__release()")
    t.minutes(1)
    assert len(t.fake.mine_checks()) == n + 1


def test_a_check_that_never_answers_does_not_stop_the_next(tabs):
    """The check holds the lock every tab shares. A request the network never answers is given up
    after 20 seconds, so the next minute's check still goes out, in this tab and every other."""
    t = tabs()
    pg = loaded(t)
    t.stop_clock(pg)
    t.fake.hang = 1
    n = len(t.fake.mine_checks())

    t.minutes(1)                                     # this check never answers
    assert len(t.fake.mine_checks()) == n + 1
    t.fake.feed["badge"] = 4
    t.minutes(1)

    assert len(t.fake.mine_checks()) == n + 2, "the stuck check held every later one back"
    pg.wait_for_function("() => document.title.startsWith('(4) ')", polling=100, timeout=10000)


def test_a_hidden_tab_checks_at_most_every_five_minutes_and_says_so(tabs):
    t = tabs()
    pg = loaded(t)
    t.stop_clock(pg)
    pg.evaluate("() => { window.__twHidden = true; }")
    before = len(t.fake.gets)

    t.minutes(10)

    hidden = t.fake.gets[before:]
    assert hidden == ["hidden=1", "hidden=1"], "ten minutes hidden: %r" % hidden
    t.minutes(3)
    assert len(t.fake.gets) == before + 2, "the next hidden check is at 15 minutes"

    pg.evaluate("() => { window.__twHidden = false; document.dispatchEvent(new Event('visibilitychange')); }")
    pg.wait_for_timeout(250)
    assert t.fake.gets[-1] == "", "coming back to the tab checks at once, as visible"
    n = len(t.fake.gets)
    t.minutes(1)
    assert t.fake.gets[n:] == [""], "and then every minute"


# ── keyboard, the panel, the CSP, the phone ──────────────────────────────────
def test_the_pop_ups_buttons_are_reached_with_the_keyboard(tabs):
    t = tabs()
    pg = loaded(t)
    pg.locator("body").focus()
    reached = []
    for _ in range(80):
        pg.keyboard.press("Tab")
        reached.append(pg.evaluate("() => document.activeElement && document.activeElement.id"))
        if "tw-urgent-close" in reached:
            break
    assert "tw-urgent-open" in reached and "tw-urgent-close" in reached
    pg.keyboard.press("Enter")
    wait_pop(pg, "Dana · Jayhawk")
    assert t.fake.posts[-1] == ("/api/bell/seen", {"card": SYSCO["id"], "up_to": 15})
    assert pg.evaluate("() => document.activeElement.id") == "tw-urgent-close", (
        "focus stays on Close for the next one")
    pg.keyboard.press("Enter")
    wait_no_pop(pg)
    assert pg.evaluate("() => document.activeElement.id") == "tw-bell", (
        "with nothing left, focus goes to the bell, not into nowhere")


def test_every_pop_up_action_is_also_in_the_panel(tabs):
    t = tabs()
    pg = loaded(t)
    pg.click("#tw-bell")
    pg.wait_for_selector("#tw-notif-panel:not([hidden]) .tw-notif-card")
    wait_no_pop(pg)
    seen = [b for p, b in t.fake.posts if p == "/api/bell/seen"]
    assert seen and seen[-1]["up_to"] >= SYSCO["row_id"], "opening the panel is Close for both"
    link = pg.locator(".tw-notif-card.is-pinned a.tw-notif-item").first
    assert link.get_attribute("href") == SYSCO["link"]
    with pg.expect_navigation():
        link.click()
    assert ("/api/bell/read", {"card": SYSCO["id"]}) in t.fake.posts, "the card's link is Open"


def test_no_inline_style_and_nothing_the_csp_refuses(tabs):
    t = tabs()
    pg = loaded(t)
    pg.click("#tw-urgent-close")
    wait_pop(pg, "Dana · Jayhawk")
    pg.click("#tw-bell")
    pg.wait_for_selector("#tw-notif-panel:not([hidden]) .tw-notif-card")
    styled = pg.evaluate("() => ['tw-urgent', 'tw-notif-panel', 'tw-bell'].map(id =>"
                         " document.getElementById(id)).flatMap(el => [el, ...el.querySelectorAll('*')])"
                         ".filter(e => e.hasAttribute('style') || e.hasAttribute('onclick')).length")
    assert styled == 0
    refused = pg.evaluate("() => window.__csp")
    assert [v for v in refused if v["inBell"]] == []
    assert [v for v in refused if v["directive"].startswith("script-src")] == []


def test_on_a_phone_the_pop_ups_buttons_are_44px(tabs):
    t = tabs(viewport=PHONE)
    pg = loaded(t)
    for sel in ("#tw-urgent-open", "#tw-urgent-close"):
        box = pg.locator(sel).bounding_box()
        assert box["height"] >= 44 and box["width"] >= 44, (sel, box)
    pop = pg.locator("#tw-urgent").bounding_box()
    assert pop["x"] >= 0 and pop["x"] + pop["width"] <= PHONE["width"]
