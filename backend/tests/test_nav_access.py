"""The per-role sidebar policy STORE — nothing wired to a route yet (see test_nav_gate.py for that).

Hanz, 2026-08-19, on the Admin page's read-only "What each role can see" matrix: "I cant toggle
these on and off?" He chose real blocking over cosmetic hiding, and has NOT chosen which tabs to
restrict — so this has to go out doing nothing at all, and the first section below is the test that
says so. It is the thing to read first if this ever needs debugging on a live box.

Two other claims, both of which cost somebody an outage if taken the wrong way round:

  * FAIL OPEN. An unreadable, half-written or hand-mangled policy means everybody gets everything.
    Three accounts use this tool; a lockout is an outage the affected person cannot fix, and the
    data is still behind the _require_admin gates it was always behind.
  * ONLY SINGLE-CALLER PREFIXES MAY BE OWNED. Five of the fifteen tabs read routes that other
    pages read too, so gating "their" API would blank a page nobody restricted. That list is
    measured from frontend/ and re-asserted here by name, because nothing else re-measures it.
"""
import json
import pathlib
import re

import pytest

import nav_access
from _frontend_tree import files, rel, write_tree


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """A policy file per test. The real one lives on the data volume."""
    monkeypatch.setattr(nav_access, "_FILE", tmp_path / "nav_access.json")
    monkeypatch.setattr(nav_access, "_DATA_DIR", tmp_path)


# ── the no-op promise ─────────────────────────────────────────────────────────
def test_with_no_policy_file_nothing_is_denied_to_anybody():
    """THE test. Shipping this before Hanz has picked any tabs must not change one response."""
    assert not nav_access._FILE.exists()
    assert nav_access.get() == {"version": 1, "deny": {}, "updated_at": None, "updated_by": None}
    for role in nav_access.ROLES:
        assert nav_access.denied_paths(role) == []
        assert nav_access.denied_pages(role) == []
        assert nav_access.denied_api_prefixes(role) == []
        # Every prefix any tab owns, checked against the policy that does not exist.
        for tab in nav_access.TABS.values():
            for prefix in tab["api"]:
                probe = prefix + "x" if prefix.endswith("/") else prefix
                assert nav_access.is_api_denied(role, probe) is False
        for href in nav_access.TABS:
            assert nav_access.page_denied(role, href) is None


def test_an_absent_role_an_absent_path_and_an_empty_file_all_deny_nothing():
    nav_access._FILE.write_text("{}", encoding="utf-8")
    assert nav_access.get()["deny"] == {}
    nav_access._FILE.write_text(json.dumps({"version": 1, "deny": {}}), encoding="utf-8")
    assert nav_access.denied_paths("user") == []
    nav_access.save({"user": ["/leads.html"]}, "kyle@wetreadwell.com")
    assert nav_access.denied_paths("admin") == [], "a role the file never mentions loses nothing"
    assert nav_access.denied_paths("nobody") == []
    assert nav_access.page_denied("user", "/crm.html") is None


def test_a_garbled_file_denies_nothing():
    """FAIL OPEN. A half-written or hand-mangled file must cost nothing, because the alternative is
    a company-wide lockout that only somebody with SSH can undo."""
    for junk in ('{not json', '["a", "list"]', '', 'null', '{"deny": "everything"}',
                 '{"deny": {"user": "/leads.html"}}', '{"deny": {"user": null}}',
                 '{"deny": {"user": [17, {}, null]}}'):
        nav_access._FILE.write_text(junk, encoding="utf-8")
        assert nav_access.get()["deny"] == {}, junk
        assert nav_access.denied_paths("user") == [], junk


def test_a_file_naming_a_page_that_no_longer_exists_denies_nothing():
    """A policy written before a page was deleted must read as "nothing to deny" — not as an
    exception on the way to rendering a menu."""
    nav_access._FILE.write_text(json.dumps({"deny": {"user": ["/gone.html", "/leads.html"]}}),
                               encoding="utf-8")
    assert nav_access.denied_paths("user") == ["/leads.html"]


# ── the round trip ────────────────────────────────────────────────────────────
def test_a_policy_round_trips_with_who_and_when():
    out = nav_access.save({"user": ["/leads.html", "/history.html"]}, "kyle@wetreadwell.com")
    assert out["deny"]["user"] == ["/leads.html", "/history.html"]
    assert out["updated_by"] == "kyle@wetreadwell.com"
    assert out["updated_at"], "a policy with no timestamp cannot be explained later"
    again = nav_access.get()
    assert again["deny"] == {"user": ["/leads.html", "/history.html"]}
    assert again["updated_by"] == "kyle@wetreadwell.com"


def test_saving_an_empty_map_is_the_way_back_to_nothing_denied():
    nav_access.save({"user": ["/leads.html"]}, "k@x.com")
    nav_access.save({}, "k@x.com")
    assert nav_access.get()["deny"] == {}
    assert nav_access.denied_paths("user") == []


def test_a_failed_write_is_raised_not_swallowed():
    """A policy that "saved" into one container's memory is worse than one that refused."""
    def boom(*a, **k):
        raise OSError("read-only volume")

    orig = type(nav_access._FILE).write_text
    try:
        type(nav_access._FILE).write_text = boom
        with pytest.raises(nav_access.NavAccessWriteError):
            nav_access.save({"user": ["/leads.html"]}, "k@x.com")
    finally:
        type(nav_access._FILE).write_text = orig
    assert nav_access.denied_paths("user") == [], "a failed save must not appear to have taken effect"


def test_the_write_is_atomic(monkeypatch):
    """A write that dies halfway must leave the PREVIOUS policy intact. Written as the failure and
    not as "a .tmp file is used": a direct write truncates the real file first, so a full disk turns
    the policy into a corrupt file — which reads as nothing denied, i.e. it silently UNDOES a
    restriction somebody set on purpose."""
    nav_access.save({"user": ["/leads.html"]}, "kyle@wetreadwell.com")

    def half_then_die(self, data, encoding=None, **kw):
        self.write_bytes(b'{"version": 1, "deny": {"user": ["/hist')
        raise OSError("disk full")

    # A context, not monkeypatch.undo(): undo() reverts every patch on this test item, including the
    # autouse fixture's redirect of _FILE — which would send the assertion below to the real volume.
    with monkeypatch.context() as m:
        m.setattr(type(nav_access._FILE), "write_text", half_then_die)
        with pytest.raises(nav_access.NavAccessWriteError):
            nav_access.save({"user": ["/history.html"]}, "k@x.com")
    assert nav_access.denied_paths("user") == ["/leads.html"], (
        "a failed write destroyed the policy that was already stored")


# ── what can never be denied ──────────────────────────────────────────────────
def test_the_locked_pages_are_stripped_ON_WRITE_so_they_never_reach_the_file():
    """/admin.html is where this policy is edited and /portal.html is where signing in lands.

    ONE normaliser (sanitize) serves both directions, so this and the read-side test below are the
    same code checked from both ends — asserted against the BYTES ON DISK here, so a policy cannot
    "have been saved" carrying something that only the read path would have dropped."""
    nav_access.save({"user": ["/admin.html", "/portal.html", "/leads.html"]}, "k@x.com")
    raw = json.loads(nav_access._FILE.read_text(encoding="utf-8"))
    assert raw["deny"] == {"user": ["/leads.html"]}, raw


def test_the_locked_pages_are_stripped_ON_READ_so_a_hand_edited_file_cannot_lock_anybody_out():
    """The other end of the same guarantee, and the end that matters on a live box: the file sits on
    a Docker volume, is editable with a text editor, and the middleware reads it — not the browser.
    The API refusing a locked page (test_nav_gate.py) is a courtesy on top of this, not the guard."""
    nav_access._FILE.write_text(
        json.dumps({"deny": {"user": ["/admin.html", "/portal.html", "/trash.html"]}}),
        encoding="utf-8")
    assert nav_access.denied_paths("user") == ["/trash.html"]
    assert nav_access.page_denied("user", "/admin.html") is None
    assert nav_access.page_denied("user", "/portal.html") is None


def test_the_super_admin_is_stripped_ON_WRITE():
    """His role is bootstrapped from SUPER_ADMIN_EMAIL and cannot be granted from the UI — it is
    the account that always has a way in. A policy that can deny it can lock the owner out."""
    nav_access.save({"super_admin": ["/leads.html"], "user": ["/leads.html"]}, "k@x.com")
    raw = json.loads(nav_access._FILE.read_text(encoding="utf-8"))
    assert "super_admin" not in raw["deny"], raw


def test_the_super_admin_is_stripped_ON_READ():
    nav_access._FILE.write_text(json.dumps({"deny": {"super_admin": ["/leads.html"]}}),
                               encoding="utf-8")
    assert nav_access.denied_paths("super_admin") == []
    assert nav_access.is_api_denied("super_admin", "/api/leads") is False


def test_a_locked_page_still_appears_in_the_capability_table_flagged():
    """The Admin page needs the row in order to render it permanently on and not clickable. Dropping
    it from the table would make the switch missing rather than obviously fixed."""
    table = {row["href"]: row for row in nav_access.capability_table()}
    for href in nav_access.LOCKED:
        assert table[href]["locked"] is True
    assert table["/leads.html"]["locked"] is False


def test_case_and_a_missing_slash_do_not_smuggle_a_locked_page_through():
    """The strip compares normalised hrefs, so "ADMIN.HTML" is the same page as "/admin.html"."""
    nav_access.save({"user": ["ADMIN.html", "/Portal.HTML"]}, "k@x.com")
    assert nav_access.get()["deny"] == {}


# ── prefix matching ───────────────────────────────────────────────────────────
def test_a_trailing_slash_matches_children_only():
    """THE analytics case. /api/analytics/ owns export and pull-window; the BARE /api/analytics is
    also the Bid Calendar's data source, so a startswith() on a slashless prefix would blank a page
    nobody restricted."""
    assert nav_access.prefix_matches("/api/analytics/export", "/api/analytics/") is True
    assert nav_access.prefix_matches("/api/analytics/pull-window", "/api/analytics/") is True
    assert nav_access.prefix_matches("/api/analytics", "/api/analytics/") is False


def test_a_slashless_prefix_is_an_exact_match_only():
    """/api/history has no children today. If it grows one, that route is not silently gated by a
    prefix written when it did not exist."""
    assert nav_access.prefix_matches("/api/history", "/api/history") is True
    assert nav_access.prefix_matches("/api/history/detail", "/api/history") is False
    assert nav_access.prefix_matches("/api/historyx", "/api/history") is False


# HIDE-ONLY SINCE 2026-10-27. Hanz chose "hides the tab only" for every deniable tab, warned that a
# member could then still reach the data by typing the route. So every TABS "api" tuple is empty and
# the tests below that used to prove a tab's route was refused now prove it is NOT, while the page
# still is. Admin-only writes are a separate gate (_require_admin / _require_grant) and unchanged.
HIDE_ONLY_SINCE = "2026-10-27"


def test_every_tab_owns_no_api_route_now():
    """THE 2026-10-27 decision, pinned on the table itself."""
    assert {h: t["api"] for h, t in nav_access.TABS.items() if t["api"]} == {}


def test_the_bd_crm_is_one_tab_with_every_bd_page_and_no_api():
    """#806: ONE tab for the whole of BD, hide-only (the BD API answers by BD role, Q31). Its pages
    are every BD page, and none of them belongs to any other tab."""
    bd = [h for h in nav_access.TABS if h.startswith("/bd")]
    assert bd == ["/bd/"]
    assert nav_access.TABS["/bd/"]["api"] == ()
    assert nav_access.TABS["/bd/"]["pages"] == nav_access.BD_PAGES
    for href, tab in nav_access.TABS.items():
        if href != "/bd/":
            assert not [p for p in tab["pages"] if p.startswith("/bd/")], href


def test_the_lead_inbox_is_page_refusal_only():
    nav_access.save({"user": ["/leads.html"]}, "k@x.com")
    for path in ("/api/leads", "/api/leads/abc/body", "/api/leads/abc/status"):
        assert nav_access.is_api_denied("user", path) is False, path
    assert nav_access.page_denied("user", "/leads.html") == "/leads.html"


def test_denying_the_bid_calendar_refuses_the_page_and_leaves_every_route_open():
    nav_access.save({"user": ["/calendar.html"]}, "k@x.com")
    assert nav_access.is_api_denied("user", "/api/calendar/events") is False
    assert nav_access.is_api_denied("user", "/api/calendar/events/e1") is False
    assert nav_access.is_api_denied("user", "/api/analytics") is False, (
        "the calendar and the Analytics page read the same payload")
    assert nav_access.page_denied("user", "/calendar.html") == "/calendar.html"


def test_denying_the_follow_ups_board_refuses_the_page_and_leaves_the_drawer_alone():
    """The tab that came BACK into the sidebar on 2026-08-24 (Hanz reversed his 2026-08-10 removal).

    Until 2026-10-27 the tab owned its feed, /api/portal/followups. Since then it is hide-only like
    every tab (HIDE_ONLY_SINCE above): the page is refused and the feed answers. The routes its
    buttons post to are shared with the CRM drawer and were never claimed."""
    nav_access.save({"user": ["/followups.html"]}, "k@x.com")
    assert nav_access.is_api_denied("user", "/api/portal/followups") is False
    assert nav_access.page_denied("user", "/followups.html") == "/followups.html"
    for shared in ("/api/portal/proposal/p1", "/api/portal/proposal/p1/reply",
                   "/api/portal/proposal/p1/followups", "/api/portal/proposal/p1/status",
                   "/api/portal/proposal/p1/followup-automation", "/api/portal/pipeline",
                   "/api/followup-settings"):
        assert nav_access.is_api_denied("user", shared) is False, shared


def test_the_follow_ups_feed_really_is_a_single_caller_route():
    """The measurement behind the entry, re-taken here because nothing else re-takes it. If a second
    page ever reads this feed, the prefix has to come out of TABS or that page goes blank for a role
    somebody only meant to keep off the board."""
    js = readers("/api/portal/followups")
    assert js == ["js/followups.js"], (
        "%s also read /api/portal/followups, so the Follow-ups tab may no longer own it" % js)


def test_denying_estimating_tool_v2_refuses_its_pages_and_leaves_its_board_feed_open():
    """The v2 board (BETA) reads /api/v2/pipeline. The Estimating Tool v2 row owned it from
    2026-10-15 to 2026-10-27; since then the row is hide-only like every tab (HIDE_ONLY_SINCE above),
    so denying it refuses the page and the feed still answers to somebody who types the route."""
    assert nav_access.TABS["/v2-board.html"]["api"] == ()
    assert nav_access.TABS["/polish-estimates.html"]["api"] == ()
    nav_access.save({"user": ["/v2-board.html"]}, "k@x.com")
    assert nav_access.is_api_denied("user", "/api/v2/pipeline") is False
    assert nav_access.page_denied("user", "/v2-board.html") == "/v2-board.html"
    # the v2 Estimates list is its own row, and reads only the shared /api/drafts
    assert nav_access.page_denied("user", "/polish-estimates.html") is None
    for shared in ("/api/drafts", "/api/portal/pipeline", "/api/library/items", "/api/estimators"):
        assert nav_access.is_api_denied("user", shared) is False, shared


def test_the_v2_estimates_feed_really_is_a_single_caller_route():
    """The measurement behind the entry, re-taken here because nothing else re-takes it. If a second
    page ever reads /api/v2/pipeline, the prefix has to come out of TABS or that page goes blank for
    a role somebody only meant to keep off the v2 board."""
    callers = readers("/api/v2/pipeline")
    assert callers == ["js/v2-board.js"], (
        "%s also read /api/v2/pipeline, so the Estimating Tool v2 tab may no longer own it" % callers)


# ── the shared prefixes are never gated ───────────────────────────────────────
# Measured by grepping frontend/ for every /api/ string: each of these is read by more than one
# sidebar tab, or by the wizard, which has no sidebar row. Gating any of them breaks a page nobody
# restricted, so no tab may claim one.
#
# The four /api/portal/proposal/{id}/* routes are the Follow-ups board's Send, Log a call, drag and
# resume, and every one of them is also the CRM drawer's. They joined this list on 2026-08-24 with
# that tab's entry: the board owns its FEED and nothing else.
SHARED = ["/api/analytics", "/api/library/items", "/api/library/assemblies",
          "/api/portal/pipeline", "/api/notifications", "/api/notifications/seen",
          "/api/bell", "/api/bell/seen", "/api/bell/read", "/api/bell/dismiss",
          "/api/bell/handled",
          "/api/drafts", "/api/draft/abc", "/api/draft/abc/copy", "/api/draft/abc/star",
          "/api/estimators", "/api/generate",
          "/api/file/tok", "/api/portal/notify-recipients", "/api/portal/notify-overrides-all",
          "/api/me", "/api/price", "/api/reference/counties", "/api/dropbox/folders",
          "/api/portal/proposal/p1", "/api/portal/proposal/p1/reply",
          "/api/portal/proposal/p1/followups", "/api/portal/proposal/p1/status",
          "/api/portal/proposal/p1/followup-automation"]


def test_no_tab_claims_a_shared_prefix():
    """The claim is about the TABLE, not about one policy: if a shared prefix is ever added to a tab,
    this fails whether or not anybody has denied that tab yet."""
    for href, tab in nav_access.TABS.items():
        for prefix in tab["api"]:
            for shared in SHARED:
                assert not nav_access.prefix_matches(shared, prefix), (
                    "%s claims %r, which also matches the shared route %s"
                    % (href, prefix, shared))


def test_denying_every_single_tab_still_leaves_every_shared_route_open():
    """The worst case somebody can build in the UI: every switch off for members. The wizard must
    still make proposals and the bell must still ring."""
    nav_access.save({"user": list(nav_access.TABS)}, "k@x.com")
    for shared in SHARED:
        assert nav_access.is_api_denied("user", shared) is False, shared


def test_the_page_refusal_only_tabs_own_no_api():
    """Named individually. These read only routes that other pages read too, so switching them off
    hides the tab and blocks the page and leaves the data reachable — and the Admin page says so on
    screen. If one of them ever gains a private route, this fails and the wording changes with it.

    /polish-estimates.html JOINED THE LIST on 2026-09-10, LEFT IT on 2026-10-13 when it became the
    v2 board, and is BACK since 2026-10-15: the board moved to the Estimating Tool v2 row
    (/v2-board.html, which took /api/v2/pipeline with it) and v2 Estimates is a list again that reads
    /api/drafts and nothing else, the Proposals Database's own list. Estimating Tool v2 LEFT the list
    the same day, for the same reason in reverse (test_denying_estimating_tool_v2_takes_its_board_feed_
    and_leaves_the_shared_routes_open above). The Admin page needs no edit alongside it:
    js/admin.js:167 derives the "hides the tab only" wording from the row's own empty `api` at render
    time rather than from a second copy of this list.

    /portal.html LEFT THE LIST on 2026-09-29: it now owns /api/portal/deposit/ (the bank-detail
    reveal), so denying the board is a real data refusal again, not just a page refusal. The Admin
    page's wording for this row changes accordingly — see test_denying_the_board_takes_the_deposit_
    reveal_and_nothing_shared below for the data half of that claim.

    2026-10-27: EVERY tab joined the list (HIDE_ONLY_SINCE above), so this is now all of TABS."""
    assert [h for h, t in nav_access.TABS.items() if not t["api"]] == list(nav_access.TABS), (
        "the set of tabs that own no private endpoint has changed; the Admin page's on-screen "
        "wording about them is derived from this and needs re-reading")


def test_portal_html_can_never_actually_be_denied():
    """/portal.html is in LOCKED (HOME_PAGE in auth.js — locking it out would strand whoever it was
    done to). sanitize() drops it from a deny map on save(), silently, same as the admin route's
    400 does loudly. This is the thing that makes the next test's policy synthetic rather than
    something save() could ever produce — recorded here so nobody re-discovers it by watching a
    real deny map do nothing."""
    saved = nav_access.save({"user": ["/portal.html"]}, "k@x.com")
    assert saved["deny"] == {}
    assert nav_access.page_denied("user", "/portal.html") is None


def test_the_deposit_reveal_prefix_is_not_denied_even_by_a_synthetic_board_denial():
    """/api/portal/deposit/ was claimed by /portal.html's `api` tuple, inert because /portal.html is
    LOCKED. Since 2026-10-27 the tuple is empty (HIDE_ONLY_SINCE above), so even a POLICY DICT passed
    directly (is_api_denied's second, unvalidated arg) refuses nothing. The real protection on this
    route is sign-in (main.py's _auth_gate), as it always was."""
    policy = {"deny": {"user": ["/portal.html"]}}
    assert nav_access.is_api_denied("user", "/api/portal/deposit/dep-1/reveal", policy) is False
    for shared in ("/api/portal/pipeline", "/api/portal/proposal/p1", "/api/portal/proposal/p1/reply",
                   "/api/portal/followups", "/api/notifications"):
        assert nav_access.is_api_denied("user", shared, policy) is False, shared


def test_the_deposit_reveal_prefix_has_no_caller_outside_portal_js():
    """Backend ships before frontend for this feature (2026-09-29): portal.js does not call
    /api/portal/deposit/ yet, so this cannot yet assert portal.js IS a caller the way the
    Follow-ups feed's equivalent test does. It asserts the narrower, still-real thing: nothing
    OTHER than portal.js reads it. If that ever stops being true the prefix has to come out of
    TABS or some other page goes blank for a role somebody only meant to keep off the board."""
    js = readers("/api/portal/deposit/")
    assert set(js) <= {"js/portal.js"}, (
        "%s also read /api/portal/deposit/, so the board may no longer own it" % js)


def test_the_polish_beta_row_covers_all_three_of_its_pages():
    """Step 2 is opened directly from the Estimate Review toolbar and from step 1's own tab strip,
    neither of which is this sidebar row — so denying the row has to cover both pages or the door is
    simply the other one. Since 2026-10-15 the row opens on its board, /v2-board.html, and the two
    steps are still its pages."""
    nav_access.save({"user": ["/v2-board.html"]}, "k@x.com")
    assert nav_access.page_denied("user", "/v2-board.html") == "/v2-board.html"
    assert nav_access.page_denied("user", "/polish-intake.html") == "/v2-board.html"
    assert nav_access.page_denied("user", "/polish-estimate.html") == "/v2-board.html"


def test_a_policy_saved_under_the_tools_old_href_still_keeps_that_role_off_it():
    """Prod's saved policy (2026-08-28) keeps `user` off "/polish-intake.html", the Estimating Tool v2
    row's href until 2026-10-15. A deny naming a row that no longer exists is dropped on read, which
    would quietly hand the tool, its board and its feed to every member. LEGACY_HREFS reads it as the
    row's new href instead, on the way in and on the way out."""
    assert nav_access.sanitize({"user": ["/polish-intake.html", "/leads.html"]}) == {
        "user": ["/v2-board.html", "/leads.html"]}
    # old and new together collapse to one entry
    assert nav_access.sanitize({"user": ["/polish-intake.html", "/v2-board.html"]}) == {
        "user": ["/v2-board.html"]}
    nav_access._FILE.write_text(json.dumps({"version": 1, "deny": {"user": ["/polish-intake.html"]}}),
                                encoding="utf-8")
    assert nav_access.get()["deny"] == {"user": ["/v2-board.html"]}
    assert nav_access.page_denied("user", "/v2-board.html") == "/v2-board.html"
    assert nav_access.page_denied("user", "/polish-intake.html") == "/v2-board.html"
    # hide-only since 2026-10-27 (HIDE_ONLY_SINCE above): the feed answers, the pages do not
    assert nav_access.is_api_denied("user", "/api/v2/pipeline") is False
    assert nav_access.page_denied("admin", "/v2-board.html") is None


def test_the_two_doors_into_polish_step_two_are_still_the_two_this_assumes():
    """The reason that row owns two pages. Executed nowhere else, so it is read out of the source:
    if a third door appears, the second page is reachable past a denial and this says so."""
    doors = readers(POLISH_STEP_TWO_DOOR, skip=NOT_DOORS)
    # done.js and proposal-review.js joined on 2026-10-20: a v2 draft's step pills go straight to the v2 estimate rather
    # than through estimate-review.js's redirect, which was already a door to it. The page is gated where it is served
    # (page_denied), so a pill is no way past a denial.
    # generate.js joined on 2026-10-28: 3 · Generate Files points a v2 draft's Estimate pill and Back at it.
    assert doors == ["estimate-review.html", "js/done.js", "js/estimate-review.js", "js/generate.js",
                     "js/polish-intake.js", "js/proposal-review.js", "polish-intake.html"], doors


def test_the_pages_with_no_sidebar_row_are_never_denied():
    """The wizard and the three unlinked pages. Every proposal goes through the wizard, so a policy
    that could reach it would stop the tool doing its job."""
    nav_access.save({"user": list(nav_access.TABS)}, "k@x.com")
    denied = nav_access.denied_pages("user")
    for page in nav_access.ALWAYS_OPEN_PAGES:
        assert page not in denied, page
        assert nav_access.page_denied("user", page) is None, page


FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"

# A link to the Polish beta's step 2, and the files that are not a door to it: the sidebar, and the
# page's own scripts. Paths under frontend/.
POLISH_STEP_TWO_DOOR = re.compile(r'["\']/polish-estimate\.html')
NOT_DOORS = ("auth.js", "js/polish-estimate.js", "js/polish-sandbox.js")


def readers(needle, frontend=FRONTEND, skip=()):
    """Every page and script, in every sub-folder (#804), that mentions `needle` (a string, or a
    compiled pattern to search for), named by its path under frontend/ and sorted. `skip` names
    paths to leave out."""
    def hit(text):
        return needle.search(text) is not None if hasattr(needle, "search") else needle in text
    return sorted(rel(p, frontend) for p in files(".html", ".js", frontend=frontend)
                  if rel(p, frontend) not in skip and hit(p.read_text(encoding="utf-8")))


def _sidebar_hrefs():
    """Every href the sidebar draws a row for, read out of auth.js's navItem() calls."""
    return set(re.findall(r'navItem\("([^"]+)"', (FRONTEND / "auth.js").read_text(encoding="utf-8")))


def test_every_tab_in_the_table_is_a_real_page_and_every_sidebar_href_is_in_the_table():
    """The table is keyed on href because href is the only identity the Admin matrix has — auth.js's
    navMatrix keys its rows byHref and admin.js stamps data-href. A typo there is a switch that
    silently governs nothing.

    Compared against the NAV-VISIBLE tabs, not against all of TABS: a tab may be governed without
    being drawn (NO_SIDEBAR_TABS), and the test below is what stops that becoming an accident."""
    # A BOARD PAGE IS A REAL PAGE WITH NO FILE OF ITS OWN. The General Contractor board is
    # portal.html's bytes served at a second address (main.py, pipelines.board_page), so it is
    # accepted here on that condition only: it is one of pipelines.BOARD_PAGE's addresses, and the
    # file it is built from exists. test_gc_pipeline.py GETs the address and checks what comes back.
    import pipelines
    for href, tab in nav_access.TABS.items():
        for page in tab["pages"]:
            # THE BD CRM'S PAGES ARE LISTED AHEAD OF THEIR MOVE (#806): the one BD tab names every BD
            # page so it refuses each the day it lands. They are pinned instead, to BD's eight pages,
            # by test_bd_nav.py; a page that has moved must still be a real file.
            if page in nav_access.BD_PAGES and not (FRONTEND / page.lstrip("/")).is_file():
                continue
            if page in pipelines.BOARD_PAGE.values() and not (FRONTEND / page.lstrip("/")).exists():
                assert (FRONTEND / "portal.html").is_file(), "%s is built from a missing portal.html" % page
                continue
            assert (FRONTEND / page.lstrip("/")).is_file(), "%s claims %s" % (href, page)
    hrefs = _sidebar_hrefs()
    visible = set(nav_access.TABS) - set(nav_access.NO_SIDEBAR_TABS)
    assert hrefs == visible, (
        "the sidebar and the capability table disagree: only in sidebar %s / only in table %s"
        % (sorted(hrefs - visible), sorted(visible - hrefs)))


def test_every_tab_is_either_in_the_sidebar_or_DELIBERATELY_hidden():
    """A tab cannot fall out of the sidebar by accident and take its gate with it.

    This is the guard the 2026-08-20 Info Sheet move needed. The test above used to compare the
    sidebar against ALL of TABS, so the cheap way to keep it green when a row is deleted is to
    delete the tab's TABS entry — which removes the per-role gate on its API and makes the page
    undeniable. Nothing failed when that happened, because the only assertion was that the two lists
    matched, and deleting from both matches.

    So the pair is asserted in both directions: a tab out of the sidebar has to be named in
    NO_SIDEBAR_TABS on purpose, and NO_SIDEBAR_TABS may only name a real tab that really has no
    row."""
    hrefs = _sidebar_hrefs()
    for href in nav_access.TABS:
        assert href in hrefs or href in nav_access.NO_SIDEBAR_TABS, (
            "%s is in the capability table but has no sidebar row and is not in NO_SIDEBAR_TABS. "
            "Either give it a row back or name it there — do NOT delete its table entry, which is "
            "what gates %s." % (href, nav_access.TABS[href]["api"] or "its page"))
    for href in nav_access.NO_SIDEBAR_TABS:
        assert href in nav_access.TABS, (
            "%s is listed as a hidden TAB but is not a tab; nothing gates it" % href)
        assert href not in hrefs, (
            "%s is back in the sidebar, so it should come out of NO_SIDEBAR_TABS" % href)
        assert href not in nav_access.LOCKED, (
            "%s is both hidden and undeniable, which makes its entry decoration" % href)


def test_the_hidden_set_is_the_same_list_auth_js_keeps():
    """auth.js has to name these too — it has no navItem() call to reflect, so navMatrix appends
    their rows from its own NO_SIDEBAR_TABS list, which is what keeps the Admin page's switch on
    screen. Two copies of one list is how one of them rots, so they are diffed here.

    The consequence of drift is specific: a tab in this module and not in auth.js is a tab that can
    be denied with no switch to see or undo it, and the recovery is `rm` on the volume."""
    src = (FRONTEND / "auth.js").read_text(encoding="utf-8")
    block = src[src.index("const NO_SIDEBAR_TABS = ["):]
    block = block[:block.index("];")]
    assert set(re.findall(r'href:\s*"([^"]+)"', block)) == set(nav_access.NO_SIDEBAR_TABS), (
        "auth.js's NO_SIDEBAR_TABS and nav_access.NO_SIDEBAR_TABS have drifted: auth.js has %s, "
        "this module has %s" % (block, sorted(nav_access.NO_SIDEBAR_TABS)))


def test_a_hidden_tab_STILL_REFUSES_ITS_PAGE_which_is_why_its_entry_survived_the_move():
    """THE test for NO_SIDEBAR_TABS, and the loudest claim in this file after the no-op promise.

    Info Sheet left the sidebar on 2026-08-20 for the project drawer's Proposal tab. Its capability
    entry did NOT leave with it, and this is what that buys: a role denied the Info Sheet tab still
    gets a refusal card instead of the page — even though there is no menu row anywhere to hide.
    Its routes (/api/info-sheet/*) were refused too until 2026-10-27, when every tab became hide-only
    (HIDE_ONLY_SINCE above); they now answer.

    The reversal to watch fail: dropping "/info-sheet.html" from TABS. It keeps the sidebar/table
    comparison above green and turns every page assertion here into "nothing is denied"."""
    hidden = "/info-sheet.html"
    assert hidden in nav_access.NO_SIDEBAR_TABS
    assert hidden not in _sidebar_hrefs(), "this test is about a tab with NO sidebar row"
    assert hidden in nav_access.TABS, "the tab lost its entry, so nothing below can gate anything"

    nav_access.save({"user": [hidden]}, "kyle@wetreadwell.com")
    assert nav_access.denied_paths("user") == [hidden], (
        "a tab with no sidebar row could not even be stored as denied")
    # The API answers: hide-only since 2026-10-27.
    for path in ("/api/info-sheet/d1", "/api/info-sheet/generate"):
        assert nav_access.is_api_denied("user", path) is False, path
    assert nav_access.denied_api_prefixes("user") == []
    # The page itself, and the tab named back so the refusal card can say which one.
    assert nav_access.page_denied("user", hidden) == hidden
    assert nav_access.denied_page_map("user") == {hidden: hidden}
    # And only for the role that was denied it.
    assert nav_access.is_api_denied("admin", "/api/info-sheet/d1") is False
    assert nav_access.page_denied("admin", hidden) is None
    assert nav_access.is_api_denied("super_admin", "/api/info-sheet/d1") is False


def test_a_hidden_tab_still_has_a_row_in_the_capability_table_flagged_as_hidden():
    """The Admin page builds its switches from this table plus auth.js's matrix. Dropping the row
    would make the switch missing rather than obviously present-but-different, which is the state
    where somebody denied it and cannot take it back."""
    table = {row["href"]: row for row in nav_access.capability_table()}
    for href in nav_access.NO_SIDEBAR_TABS:
        assert href in table, "%s has no row for the Admin page to draw" % href
        assert table[href]["no_sidebar"] is True
        assert table[href]["locked"] is False
        # Empty since 2026-10-27 (HIDE_ONLY_SINCE above): the Admin page reads this and says
        # "hides the tab only".
        assert table[href]["api"] == [], href
    assert table["/leads.html"]["no_sidebar"] is False, "a drawn tab is not flagged hidden"


def test_the_recovery_command_is_written_down_where_somebody_locked_out_would_look():
    """The whole reason this is a file and not a table. If the module docstring stops naming the
    one-command recovery, the next person needing it is reading source under pressure."""
    doc = nav_access.__doc__ or ""
    assert "rm -f /app/data/nav_access.json" in doc, (
        "the module no longer documents how to recover from a policy that locked the wrong person "
        "out; that command is the reason this is a file on the volume and not a database table")
    assert "nav_access.json" in nav_access._FILE.name, (
        "the file has been renamed but the documented recovery command still names the old one")


# ── self-lockout arithmetic ───────────────────────────────────────────────────
def test_newly_denied_reports_only_what_a_change_takes_away():
    was = {"user": ["/leads.html"]}
    assert nav_access.newly_denied(was, {"user": ["/leads.html", "/trash.html"]}, "user") == \
        ["/trash.html"]
    assert nav_access.newly_denied(was, {"user": []}, "user") == [], "removing a denial is widening"
    assert nav_access.newly_denied(was, {"user": ["/leads.html"]}, "user") == []
    assert nav_access.newly_denied(was, {"admin": ["/trash.html"]}, "user") == []
    assert nav_access.newly_denied(None, {"user": ["/trash.html"]}, "user") == ["/trash.html"]


def test_the_store_is_safe_across_threads():
    """Two admins saving at once must leave one whole policy on disk, not a mix of two."""
    import threading
    errors = []
    # Deniable pages only — NOT a positional slice of TABS. /gc-projects.html landed at index 1 on
    # 2026-09-29 and is LOCKED, so a worker naming it would have its save stripped down to an empty
    # policy, which is a different behaviour than the race this test is checking.
    deniable = [p for p in nav_access.TABS if p not in nav_access.LOCKED]

    def worker(i):
        try:
            for _ in range(20):
                nav_access.save({"user": [deniable[i]]}, "u%d@x.com" % i)
                nav_access.get()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors
    assert len(nav_access.get()["deny"].get("user", [])) == 1


# ── the caller scans reach sub-folders (#804) ────────────────────────────────
def test_every_caller_scan_here_sees_a_page_or_script_in_a_sub_folder(tmp_path):
    """The BD CRM's pages and scripts live under /bd/. A second reader there of a route one tab owns
    has to be found, named by its path under frontend/, or that tab's ownership is unchecked."""
    write_tree(tmp_path, {
        "js/followups.js": "fetch('/api/portal/followups')",
        "bd/js/followups.js": "fetch('/api/portal/followups'); fetch('/api/portal/deposit/1');"
                              " fetch('/api/v2/pipeline'); location.href = '/polish-estimate.html';",
        "bd/index.html": '<a href="/polish-estimate.html">step 2</a>',
        "auth.js": "location.href = '/polish-estimate.html';",
    })
    assert readers("/api/portal/followups", tmp_path) == ["bd/js/followups.js", "js/followups.js"]
    assert readers("/api/v2/pipeline", tmp_path) == ["bd/js/followups.js"]
    assert readers("/api/portal/deposit/", tmp_path) == ["bd/js/followups.js"]
    assert readers(POLISH_STEP_TWO_DOOR, tmp_path, skip=NOT_DOORS) == ["bd/index.html", "bd/js/followups.js"]
