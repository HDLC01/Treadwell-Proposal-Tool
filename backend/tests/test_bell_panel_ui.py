"""The bell panel each person sees (#969, spec #967).

EXECUTED, not read: tests/js/bell-panel-harness.js lifts auth.js's real mountNotifications by name,
mounts it on a small DOM with a real markup tokenizer, serves it cards from a stub /api/bell, and
clicks it. What is checked is what a person sees (groups, card lines, buttons, badge, tab title)
and what the panel sends (seen up to the newest row shown, read and dismiss for one card).

#971 adds the pinned Urgent group and the Urgent pop-up (one at a time, "N more urgent items", Open
is read, Close is seen for that card, plain text). The real-browser half (the CSP, two tabs, a
hidden tab, the keyboard, the clock) is test_e2e_bell_urgent.py.
"""
import json
import pathlib
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "bell-panel-harness.js"


@pytest.fixture(scope="module")
def ran():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", str(HARNESS), str(FRONTEND)],
                          capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_the_badge_and_the_tab_title_carry_the_count(ran):
    closed = ran["closed"]
    assert closed["badge"] == "2"
    assert closed["title"] == "(2) Direct Projects"
    assert closed["sent"] == ["GET /api/bell"], "nothing is marked seen until the panel opens"
    assert closed["auth"] == "Bearer tok"


def test_opening_marks_seen_up_to_the_newest_row_it_showed_and_clears_the_title(ran):
    opened = ran["opened"]
    assert opened["sent"] == [{"method": "POST", "path": "/api/bell/seen", "body": {"up_to": 14},
                               "keepalive": False, "auth": "Bearer tok"}]
    assert opened["badge"] is None
    assert opened["title"] == "Direct Projects"


def test_cards_are_grouped_today_yesterday_earlier(ran):
    """Below the pinned Urgent group (#971), which comes first whatever day its card is from."""
    opened = ran["opened"]
    assert opened["groups"] == ["Urgent", "Today", "Yesterday", "Earlier"]
    assert [c["title"] for c in opened["cards"]] == [
        "Dana · Jayhawk", "Sysco", "Nearman Creek", "Test Warehouse Test"]
    assert [c["time"] for c in opened["cards"]] == ["9:40 AM", "8:05 AM", "Yesterday 4:12 PM",
                                                    "Dec 9"]


def test_a_card_shows_its_newest_line_and_how_many_more(ran):
    jayhawk = ran["opened"]["cards"][0]
    assert jayhawk["body"] == "When can you start?"
    assert jayhawk["more"] == "and 2 more"
    assert jayhawk["unread"] is True
    assert jayhawk["href"] == "/portal.html?open=p1"


def test_every_unread_card_has_mark_read_and_every_card_has_dismiss(ran):
    buttons = {c["title"]: c["buttons"] for c in ran["opened"]["cards"]}
    assert buttons["Dana · Jayhawk"] == ["Mark read", "Dismiss"]
    assert buttons["Nearman Creek"] == ["Dismiss"], "a read card has nothing to mark"


def test_mark_read_is_for_that_card_only_and_stays_on_the_page(ran):
    read = ran["read"]
    assert read["sent"]["path"] == "/api/bell/read"
    assert read["sent"]["body"] == {"card": "project|proposal:p1"}
    assert read["navigated"] == []
    cards = {c["title"]: c for c in read["cards"]}
    assert cards["Dana · Jayhawk"]["unread"] is False
    assert cards["Dana · Jayhawk"]["more"] is None
    assert cards["Sysco"]["unread"] is True
    assert read["badge"] == "1" and read["title"] == "(1) Direct Projects", (
        "the badge comes from the server's answer")


def test_dismiss_takes_the_card_off_the_list(ran):
    dismiss = ran["dismiss"]
    assert dismiss["sent"]["path"] == "/api/bell/dismiss"
    assert dismiss["sent"]["body"] == {"card": "project|proposal:p2"}
    assert "Sysco" not in [c["title"] for c in dismiss["cards"]]
    assert len(dismiss["cards"]) == 3
    assert dismiss["navigated"] == []


def test_following_a_card_marks_it_read_with_a_request_that_outlives_the_page(ran):
    assert ran["follow"]["sent"]["path"] == "/api/bell/read"
    assert ran["follow"]["sent"]["body"] == {"card": "project|proposal:p1"}
    assert ran["follow"]["sent"]["keepalive"] is True


def test_with_nothing_new_opening_sends_no_seen(ran):
    assert ran["quiet"]["sent"] == ["GET /api/bell"]


def test_a_title_holding_markup_is_shown_as_text(ran):
    card = ran["markup"]["cards"][0]
    assert card["title"] == ran["markup"]["PAY"]
    assert card["body"] == ran["markup"]["PAY"]
    assert "IMG" not in card["tags"]


def test_no_inline_style_is_written(ran):
    """The CSP allows no inline styles: styling comes from the injected stylesheet's classes."""
    for scenario in ("opened", "read", "dismiss", "markup"):
        assert all(c["styled"] == 0 for c in ran[scenario]["cards"]), scenario


def test_a_question_card_offers_handled_and_no_other_card_does(ran):
    """#975, decision 20 on #967: a phone call leaves no reply row, so a Customer question's card
    (or its 4-office-hour escalation) has Handled; the feed says which (`handle`)."""
    before = {c["title"]: c["buttons"] for c in ran["handled"]["before"]}
    assert before["Jayhawk"] == ["Handled", "Mark read", "Dismiss"]
    assert before["Sysco"] == ["Mark read", "Dismiss"]


def test_handled_sends_that_one_card_then_asks_how_the_card_stands(ran):
    h = ran["handled"]
    assert h["sent"][0] == {"method": "POST", "path": "/api/bell/handled",
                            "body": {"card": "project|proposal:p1"}}
    assert {"method": "GET", "path": "/api/bell", "body": None} in h["sent"][1:], \
        "the bell did not ask the server again after Handled"
    after = {c["title"]: c for c in h["after"]}
    assert after["Jayhawk"]["unread"] is False
    assert after["Jayhawk"]["buttons"] == ["Dismiss"], "Handled stays on a handled card"
    assert after["Sysco"]["unread"] is True
    assert h["pinned"] == [False, False] and h["navigated"] == []


def test_handled_leaves_another_unread_line_on_the_card_unread(ran):
    """The server reads only the question and its escalation: a newer line on the card (the
    Customer opened it again) is still unread, so the card is not shown read."""
    [card] = ran["handledOther"]
    assert card["unread"] is True
    assert card["buttons"] == ["Mark read", "Dismiss"]


def test_handled_is_a_44px_target_on_a_phone():
    css = (FRONTEND / "auth.js").read_text(encoding="utf-8")
    phone = css[css.index("@media (max-width:767px){\n.tw-notif-view"):]
    phone = phone[:phone.index("}")]
    assert ".tw-notif-handled" in phone and "min-height:44px" in phone


def test_a_database_without_the_tables_says_the_bell_is_not_set_up(ran):
    view = ran["notSetUp"]
    assert view["empty"] == "The bell isn't set up on this server yet."
    assert view["cards"] == [] and view["badge"] is None


def test_only_an_urgent_card_the_feed_names_pops_up(ran):
    """The Proposal-opened card is unseen too, but it is Normal: only the Customer's question, the
    feed's one pop-up candidate, pops up (#971)."""
    pop = ran["popup"]["pop"]
    assert pop["on"] is True and pop["title"] == "Dana · Jayhawk"
    assert pop["kicker"] == "Urgent" and pop["body"] == "When can you start?"
    assert pop["more"] == "" and pop["actsHidden"] is False


def test_an_unread_urgent_card_is_pinned_and_the_bell_says_how_many(ran):
    assert ran["opened"]["pinned"] == [True, False, False, False]
    assert ran["closed"]["bellLabel"] == "Notifications, 1 urgent"


# ── the Urgent pop-up (#971) ─────────────────────────────────────────────────
def test_one_pop_up_at_a_time_says_how_many_more(ran):
    first = ran["two"]["first"]
    assert first["on"] is True and first["title"] == "Dana · Sysco", "the newest first"
    assert first["more"] == "1 more urgent item"


def test_it_sits_in_one_assertive_alert_live_region(ran):
    first = ran["two"]["first"]
    assert first["role"] == "alert" and first["live"] == "assertive" and first["regions"] == 1
    assert first["styled"] == 0, "no inline style (CSP)"


def test_close_marks_that_card_seen_and_shows_the_next(ran):
    two = ran["two"]
    assert two["closeSent"]["path"] == "/api/bell/seen"
    assert two["closeSent"]["body"] == {"card": "project|proposal:p2"}
    assert two["second"]["on"] is True and two["second"]["title"] == "Dana · Jayhawk"
    assert two["second"]["more"] == ""
    assert two["third"]["on"] is False and two["third"]["title"] == ""
    assert two["third"]["actsHidden"] is True
    assert two["navigated"] == [], "Close goes nowhere"


def test_open_marks_it_read_and_goes_to_it(ran):
    two = ran["two"]
    assert two["openSent"]["path"] == "/api/bell/read"
    assert two["openSent"]["body"] == {"card": "project|proposal:p2"}
    assert two["openSent"]["keepalive"] is True, "the read outlives the page it leaves"
    assert two["openNavigated"] == ["/portal.html?open=p2"]


def test_a_pop_ups_words_are_plain_text(ran):
    pop = ran["popMarkup"]["pop"]
    assert pop["title"] == ran["popMarkup"]["PAY"] and pop["body"] == ran["popMarkup"]["PAY"]
    assert set(pop["tags"]) == {"SPAN"}, "the markup was parsed"


def test_opening_the_panel_puts_the_pop_up_away_for_good(ran):
    """Opening the panel marks seen what it showed: the pop-up's Close, from the panel."""
    assert ran["panelHidesPop"]["open"]["on"] is False
    assert ran["panelHidesPop"]["afterClose"]["on"] is False


# ── Mine / All team (#970) ───────────────────────────────────────────────────
def test_the_panel_opens_on_mine(ran):
    assert [(v["label"], v["pressed"]) for v in ran["mineFirst"]] == [
        ("Mine", "true"), ("All team", "false")]


def test_all_team_asks_for_the_team_view_and_marks_nothing_seen(ran):
    team = ran["team"]
    assert team["sent"] == ["GET /api/bell?view=team"], "no seen: All team is for looking"
    assert [(v["label"], v["pressed"]) for v in team["views"]] == [
        ("Mine", "false"), ("All team", "true")]
    assert [c["title"] for c in team["cards"]] == ["Dana · Jayhawk", "Riverside Clinic"]


def test_a_card_on_all_team_that_is_not_yours_has_nothing_to_act_on(ran):
    cards = {c["title"]: c for c in ran["team"]["cards"]}
    assert cards["Riverside Clinic"]["buttons"] == []
    assert cards["Dana · Jayhawk"]["buttons"] == ["Mark read", "Dismiss"], "your own card keeps them"
    assert ran["team"]["afterFollow"] == ["GET /api/bell?view=team"], (
        "following somebody else's card marked something read")


def test_closing_the_panel_goes_back_to_mine(ran):
    """Mine is the shared check's answer (#971), already in hand: going back asks nothing."""
    closed = ran["team"]["closed"]
    assert [(v["label"], v["pressed"]) for v in closed["views"]] == [
        ("Mine", "true"), ("All team", "false")]
    assert closed["last"] == "GET /api/bell?view=team"
