"""A source that is down says so (#972, spec #967 seam 2), in a real Chromium.

The server reads the bell's sources on its own clock (backend/notification_worker.py) and, when the
portal has not answered for 15 minutes, its answer carries a plain line. This checks the page: the
line is shown above the cards in Mine and in All team, as plain text (a line holding markup is
shown as text), with no inline style under the strict CSP, and it goes when the answer no longer
carries it. The harness is test_e2e_bell_urgent.py's: /api/bell answered inside the test's browser
context, the page's clock stopped and moved by hand. The server's half is test_bell_worker.py.

PUBLIC REPO: every Project and person below is made up.
"""
import copy

from test_e2e_bell_urgent import FEED, OPENED, env, loaded, tabs  # noqa: F401

DOWN = "Can't reach the portal since 2:14 PM; items may be missing."
LINES = [{"source": "portal", "line": DOWN}]


def _panel(pg):
    pg.click("#tw-bell")
    pg.wait_for_selector("#tw-notif-panel:not([hidden]) .tw-notif-source")


def test_the_down_line_shows_above_the_cards(tabs):
    t = tabs(dict(copy.deepcopy(FEED), sources=LINES))
    pg = loaded(t)
    _panel(pg)
    first = pg.locator("#tw-notif-list > *").first
    assert "tw-notif-source" in (first.get_attribute("class") or "")
    assert pg.locator(".tw-notif-source").inner_text().strip() == DOWN
    # Not a live region: the list is redrawn on every check, and the line would be read again.
    assert pg.locator(".tw-notif-source").get_attribute("role") is None
    assert pg.locator(".tw-notif-card").count() == 3, "the cards are still there"


def test_the_line_shows_on_an_empty_bell_too(tabs):
    """An empty bell while the portal is down is not "all caught up"."""
    feed = dict(copy.deepcopy(FEED), sources=LINES, cards=[], popups=[], popup_rows={}, badge=0,
                urgent=0)
    t = tabs(feed)
    pg = t.open()
    _panel(pg)
    text = pg.inner_text("#tw-notif-list")
    assert DOWN in text and "caught up" not in text


def test_a_line_holding_markup_is_shown_as_text(tabs):
    pay = '<img src=x onerror="window.__ran=1"> & "q"'
    t = tabs(dict(copy.deepcopy(FEED), sources=[{"source": "portal", "line": pay}]))
    pg = loaded(t)
    _panel(pg)
    assert pg.locator(".tw-notif-source").inner_text().strip() == pay
    assert pg.locator("#tw-notif-panel img").count() == 0
    assert pg.evaluate("() => window.__ran") is None


def test_the_line_goes_when_the_answer_no_longer_carries_it(tabs):
    t = tabs(dict(copy.deepcopy(FEED), sources=LINES))
    pg = loaded(t)
    _panel(pg)
    t.stop_clock(pg)
    t.fake.feed["sources"] = []
    t.minutes(1)
    pg.wait_for_function("() => !document.querySelector('.tw-notif-source')", timeout=10000)


def test_all_team_shows_the_line_too(tabs):
    t = tabs(dict(copy.deepcopy(FEED), sources=LINES))
    team = {"ok": True, "set_up": True, "view": "team", "badge": 3, "sources": LINES,
            "cards": [dict(OPENED, mine=False)]}
    real = t.fake.handle

    def handle(route):
        if "view=team" in route.request.url:
            t.fake.gets.append("view=team")
            return t.fake._json(team)
        return real(route)
    t.fake.handle = handle
    pg = loaded(t)
    _panel(pg)
    pg.click(".tw-notif-view[data-view=team]")
    pg.wait_for_selector(".tw-notif-view[data-view=team].is-on")
    pg.wait_for_function("() => document.querySelectorAll('.tw-notif-card').length === 1",
                         timeout=10000)
    assert pg.locator(".tw-notif-source").inner_text().strip() == DOWN


def test_no_inline_style_and_nothing_the_csp_refuses(tabs):
    t = tabs(dict(copy.deepcopy(FEED), sources=LINES))
    pg = loaded(t)
    _panel(pg)
    styled = pg.evaluate("() => [...document.querySelectorAll('#tw-notif-panel, #tw-notif-panel *')]"
                         ".filter(e => e.hasAttribute('style') || e.hasAttribute('onclick')).length")
    assert styled == 0
    assert [v for v in pg.evaluate("() => window.__csp") if v["inBell"]] == []
