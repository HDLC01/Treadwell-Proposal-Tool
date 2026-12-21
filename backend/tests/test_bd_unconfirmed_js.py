"""The Unconfirmed email / phone helpers in frontend/bd/js/bd-shared.js (BD.unconfirmed, BD.webHref; #1066, spec
#1064), run in node as tests/test_bd_shared_helpers_js.py runs the others: a bare vm context, no document, which
is itself the proof that these helpers touch the DOM only inside the box's own functions.

What a person reads and hears: the hover words ("Found by search, not confirmed." and where it came from), the
sign's spoken label (the field, the person and the state), and the page link the box may show (http and https
only: the shared check the contact page's Find email box and History use too).
"""
from __future__ import annotations

import re

import pytest

from test_bd_shared_helpers_js import call, one

LEAD = "Found by search, not confirmed."


@pytest.mark.parametrize("mark,kind,want", [
    ({"found": True, "source_url": "https://bluestem.example.com/contact"}, "phone",
     LEAD + " Found on bluestem.example.com."),
    ({"found": True, "source_url": "https://www.cottonwood.example.com/about/team?x=1"}, "email",
     LEAD + " Found on www.cottonwood.example.com."),
    ({"found": False, "source_url": None}, "email", LEAD + " A guess from co-workers' emails."),
    # Settled question 7: a guess built from the company website's pattern names that page in the box.
    ({"found": False, "source_url": "https://cottonwood.example.com/staff"}, "email",
     LEAD + " A guess from the company website's email pattern."),
    ({"found": False, "source_url": None}, "phone", LEAD + " A guess."),
    (None, "email", ""),
], ids=["page-phone", "page-email", "coworker-guess", "website-guess", "phone-guess", "none"])
def test_the_hover_words_say_where_the_value_came_from(mark, kind, want):
    assert one("unconfirmed.words", mark, kind) == want


def test_the_spoken_label_names_the_field_the_person_and_the_state():
    got = call(("unconfirmed.label", ["Marisa Cole", "email", True]),
               ("unconfirmed.label", ["Lena Ortiz", "phone", False]))
    assert got == ["Marisa Cole's email: found by search, not confirmed. Open to confirm.",
                   "Lena Ortiz's phone: found by search, not confirmed. Open to see where it came from."]


def test_a_sign_that_opens_no_box_says_no_open_and_has_no_pop_up():
    """The after-a-call box (Part of #1064) is a modal sheet the confirm box cannot open over: its sign shows the
    words only, so its label ends at "not confirmed." and it claims no pop-up."""
    mark = {"found": True, "source_url": "https://bluestem.example.com/contact"}
    [label, html] = call(("unconfirmed.label", ["Lena Ortiz", "phone", False, True]),
                         ("unconfirmed.signHTML", [{"kind": "phone", "mark": mark, "name": "Lena Ortiz", "wordsOnly": True}]))
    assert label == "Lena Ortiz's phone: found by search, not confirmed."
    assert 'aria-label="Lena Ortiz&#39;s phone: found by search, not confirmed."' in html
    assert "aria-haspopup" not in html and "aria-expanded" not in html
    assert 'data-tip="Found by search, not confirmed. Found on bluestem.example.com."' in html


@pytest.mark.parametrize("url,want", [
    ("https://bluestem.example.com/contact", "https://bluestem.example.com/contact"),
    ("http://bluestem.example.com", "http://bluestem.example.com"),
    ("  https://bluestem.example.com/a  ", "https://bluestem.example.com/a"),
    ("javascript:alert(1)", ""), ("JAVASCRIPT:alert(1)", ""), ("data:text/html,<b>x</b>", ""),
    ("//evil.example/x", ""), ("https:///nohost", ""), ("https://a.example.com/x y", ""),
    ("https://a.example.com/\tx", ""), ("mailto:x@example.com", ""), ("", ""), (None, ""),
])
def test_a_page_link_is_only_ever_http_or_https(url, want):
    assert one("webHref", url) == want


def test_the_sign_is_a_button_carrying_its_words_escaped_and_no_inline_style_or_handler():
    mark = {"found": True, "source_url": 'https://x.example.com/"><img src=x onerror=alert(1)>'}
    [html] = call(("unconfirmed.signHTML", [{"kind": "email", "mark": mark, "name": 'Ann "<b>"', "canAct": True}]))
    assert html.startswith('<button type="button" class="unc-sign" data-unc="email" data-help="unconfirmed"')
    assert 'aria-expanded="false"' in html and 'aria-haspopup="dialog"' in html
    assert "<img" not in html and "<b>" not in html
    assert not re.search(r"\sstyle=|\son[a-z]+=", html)
    [val] = call(("unconfirmed.valueHTML", [{"kind": "phone", "mark": {"found": False}, "name": "Lena Ortiz",
                                             "canAct": False}, "913-555-0142"]))
    assert val.startswith('<span class="unc-val" data-unc-field="phone"><button') and val.endswith(
        '<span class="unc-text">913-555-0142</span></span>')


@pytest.mark.parametrize("email,want", [
    ("mcole@cottonwoodpaving.example.com", "mcole@<wbr>cottonwoodpaving<wbr>.example<wbr>.com"),
    ('a"<b>@x.example', "a&quot;&lt;b&gt;@<wbr>x<wbr>.example"),
    ("", ""), (None, ""),
], ids=["email", "escaped", "empty", "none"])
def test_a_long_email_breaks_after_the_at_sign_and_before_a_dot_never_mid_word(email, want):
    """On a phone a long email wraps at its @ and dots, never "example.co / m" (screenshot 7, #1066 review)."""
    assert one("unconfirmed.emailHTML", email) == want


def _js_keys(src, name):
    m = re.search(r"var " + name + r" = \{(.*?)\};", src, re.S)
    assert m, name
    return set(re.findall(r"(\w+):", m.group(1)))


def test_the_contact_pages_event_lists_match_the_servers():
    """bd-contact.js copies events.CARRIES_A_PAGE by hand: a kind added on the server alone would lose its page."""
    from pathlib import Path

    from bd import events
    src = (Path(__file__).resolve().parents[2] / "frontend" / "bd" / "js" / "bd-contact.js").read_text(encoding="utf-8")
    assert _js_keys(src, "PAGE_EVENT") == set(events.CARRIES_A_PAGE)
    assert _js_keys(src, "FOUND_EVENT") == set(events.FOUND_ON_THE_WEB)
    assert _js_keys(src, "SETTLED_EVENT") == set(events.CARRIES_A_PAGE) - set(events.FOUND_ON_THE_WEB)
    assert set(events.CARRIES_A_PAGE) <= set(events.TIMELINE_KINDS)
