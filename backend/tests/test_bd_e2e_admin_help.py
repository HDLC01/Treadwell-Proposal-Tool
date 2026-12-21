"""BD Admin's hover descriptions (Hanz, 2026-12-08), in a real Chromium against the live app.

"Every control on the page gets a hover description", and it must also show on keyboard focus and on
a tap, not only to a mouse (a native title attribute is not enough). BD.tips (bd-shared.js) draws the
one box, #bd-tip (role="tooltip"), modelled on the Project Analytics heading labels; bd-admin.js keeps
the words in one table. Served by the live app on the fixture seed, as test_bd_e2e_mgmt.py is.

What it proves:
  * hovering a section tab shows its words, tied to it by aria-describedby, and moving away hides
    them and takes the aria-describedby back;
  * keyboard focus (Tab) shows a field's words on the field itself, after any description it already
    had, and Escape hides them, puts the old description back, and leaves the focus where it was;
  * a heading reached by Tab shows its words; Tab on to a switch inside its <label> shows the label's
    words, tied to the switch;
  * at phone width a tap on a heading shows its words inside the screen, and a tap elsewhere hides
    them; a tap on a button that opens a dialog (Merge into) leaves no words over the dialog;
  * a list's Save and Discard, off until the list changes, still show their words on hover and on
    keyboard focus, and pressing one does nothing;
  * EVERY control on the page (section tabs, headings, column headings, field labels, fields,
    switches and buttons, the attach and merge dialogs included) has words, found by what the
    control IS, so a control added without words fails;
  * the words are the approved ones (a few checked word for word here).
"""
import pytest

from _bd_browser import DESKTOP, PHONE, Page
from test_bd_e2e_mgmt import CASEY, EMERY, FRANKIE, admin, env, expect, page_as  # noqa: F401

TIP = "#bd-tip"
FRIDAY_TAB = ("When each salesperson's weekly list of 10 companies to call gets made, and what goes "
              "on it.")
NEW_NAME = "How their name shows across the BD CRM."
NEW_COUNT = ("How the list is split between new companies (no live talk yet) and follow-ups. Up to 3 due "
             "maintenance follow-ups go on first; the rest is split this way.")
FRIDAY_HEAD = ("Each salesperson gets a list of 10 companies to call every week. Set when it is made "
               "and how it is split. On This Week, Give me another adds one more company each time it is "
               "pressed, the next by score, and never changes the 10.")
LIST_SAVE = "Saves your changes to this list for everyone."
WEEKLY_ON = ("On: the list is made for every salesperson at the day and time below. Off: no list unless "
             "you make one below.")
DUPES_HEAD ="Companies that may be the same one entered twice. Merge them or mark them as different."


def described(pg, sel):
    return pg.locator(sel).first.get_attribute("aria-describedby")


def test_hovering_a_section_tab_shows_its_words_and_moving_away_hides_them(page_as, expect):
    _, pg = admin(page_as, EMERY)
    tab = '#ad-nav a[data-sec="ad-s-friday"]'
    expect(pg.locator(tab)).to_have_text("Weekly call list")
    expect(pg.locator(TIP)).to_have_count(1)
    expect(pg.locator(TIP)).to_be_hidden()
    pg.hover(tab)
    box = pg.locator(TIP)
    expect(box).to_be_visible()
    expect(box).to_have_attribute("role", "tooltip")
    expect(box).to_have_text(FRIDAY_TAB)
    assert described(pg, tab) == "bd-tip"
    # The words stay while the mouse is over them (WCAG 1.4.13).
    pg.hover(TIP)
    pg.wait_for_timeout(400)
    expect(box).to_be_visible()
    pg.hover("#ad-s-users .ad-meta")                    # plain words, no description of their own
    expect(box).to_be_hidden()
    assert described(pg, tab) is None


def test_keyboard_focus_shows_a_fields_words_and_escape_hides_them(page_as, expect):
    _, pg = admin(page_as, EMERY, wait="#ad-new-name")
    pg.locator("#ad-new-email").focus()
    pg.keyboard.press("Tab")
    expect(pg.locator("#ad-new-name")).to_be_focused()
    box = pg.locator(TIP)
    expect(box).to_be_visible()
    expect(box).to_have_text(NEW_NAME)
    assert described(pg, "#ad-new-name") == "bd-tip"
    pg.keyboard.press("Escape")
    expect(box).to_be_hidden()
    assert described(pg, "#ad-new-name") is None
    expect(pg.locator("#ad-new-name")).to_be_focused()

    # A field that already has a description keeps it: the words are added after it, and it is put back.
    assert described(pg, "#ad-new-count") == "ad-fu-count"
    pg.locator("#ad-run-hour").focus()
    pg.keyboard.press("Tab")
    expect(pg.locator("#ad-new-count")).to_be_focused()
    expect(box).to_have_text(NEW_COUNT)
    assert described(pg, "#ad-new-count") == "ad-fu-count bd-tip"
    pg.keyboard.press("Escape")
    expect(box).to_be_hidden()
    assert described(pg, "#ad-new-count") == "ad-fu-count"


def test_a_heading_reached_by_tab_explains_itself(page_as, expect):
    _, pg = admin(page_as, EMERY, wait="#ad-weekly-form")
    pg.locator('#ad-add-user button[type="submit"]').focus()
    pg.keyboard.press("Tab")
    head = pg.locator("#ad-h-friday .tip")
    expect(head).to_be_focused()
    expect(head).to_have_text("Weekly call list")
    expect(pg.locator(TIP)).to_have_text(FRIDAY_HEAD)
    assert head.get_attribute("aria-describedby") == "bd-tip"
    # The focus moves on to the switch inside its <label>: the label's words now, on the switch itself.
    pg.keyboard.press("Tab")
    expect(pg.locator("#ad-weekly-on")).to_be_focused()
    expect(pg.locator(TIP)).to_have_text(WEEKLY_ON)
    assert head.get_attribute("aria-describedby") is None
    assert described(pg, "#ad-weekly-on") == "bd-tip"
    pg.keyboard.press("Escape")
    expect(pg.locator(TIP)).to_be_hidden()
    assert described(pg, "#ad-weekly-on") is None


class TouchBrowser:
    """The test's browser, opening every context with touch, so a tap is a phone's tap."""

    def __init__(self, b):
        self.b = b

    def new_context(self, **kw):
        return self.b.new_context(has_touch=True, **kw)


def test_a_tap_on_a_phone_shows_a_headings_words_inside_the_screen(env, expect):  # noqa: F811
    base, url, b = env
    from _bd_browser import reseed
    reseed(url)
    p = Page(TouchBrowser(b), base, PHONE, email=CASEY)
    try:
        pg = p.open_signed_in("/bd/admin.html#ad-s-dupes")
        head = pg.locator("#ad-h-dupes .tip")
        head.wait_for(timeout=15000)
        pg.locator("#ad-dupes .ad-pair").first.wait_for(timeout=15000)
        head.scroll_into_view_if_needed()
        head.tap()
        box = pg.locator(TIP)
        expect(box).to_be_visible()
        expect(box).to_have_text(DUPES_HEAD)
        bb = box.bounding_box()
        assert bb["x"] >= 0 and bb["x"] + bb["width"] <= PHONE["width"] + 0.5, bb
        # A tap on a button shows its words too, while the button still does its job.
        pg.locator("#ad-dupes .ad-pair-text .tip").first.tap()
        expect(box).to_have_text("Click a name to see its people on Contacts.")
        pg.locator("#ad-s-dupes .ad-sub-text").tap()      # a tap elsewhere hides them
        expect(box).to_be_hidden()
        assert p.errors == [], p.errors
    finally:
        p.close()


# What a control IS on this page, found without data-help, so a control drawn without words fails.
CONTROLS = ("#ad-nav a, main h1, main h2, main h3, main th, main dt, main label, main button,"
            " main select, main input:not([type=hidden]):not([type=file]), main [role=switch],"
            " #ad-attach label, #ad-attach button, #ad-attach select, #ad-attach input, #ad-attach [role=radiogroup],"
            " .ad-merge-dlg legend, .ad-merge-dlg button, .ad-merge-dlg input")

# Each control's words: on itself or a holder (a switch's label, a radio's group), in it (a heading's
# button), or on its label (a field); and a label's on its field. "" when it has none.
WORDS_JS = """(sel) => Array.from(document.querySelectorAll(sel)).filter((el) => !el.closest('[hidden]')
    && !el.closest('[data-retry]')).map((el) => {
  const key = (n) => n && (n.closest('[data-help]') || n.querySelector('[data-help]'));
  let k = key(el);
  if (!k && el.id) k = key(document.querySelector('label[for="' + el.id + '"]'));
  if (!k && el.htmlFor) k = key(document.getElementById(el.htmlFor));
  const words = k ? window.BD.tips.text(k.getAttribute('data-help')) : '';
  return [el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + ' ' + (el.textContent || el.getAttribute('aria-label') || '').trim().slice(0, 40), words];
})"""


def no_words(pg, sel):
    rows = pg.evaluate(WORDS_JS, sel)
    assert rows, "no controls found for %s" % sel
    return [r[0] for r in rows if not r[1]]


@pytest.mark.parametrize("email", [EMERY, FRANKIE, CASEY], ids=["admin", "super-admin", "assistant"])
def test_every_control_on_admin_has_words(page_as, expect, email):
    p, pg = admin(page_as, email, wait="#ad-s-phone .ad-call")
    pg.locator("#ad-s-dupes .ad-pair").first.wait_for(timeout=15000)
    if email != CASEY:
        pg.locator("#ad-goals-form").wait_for(timeout=15000)
        pg.locator("#ad-s-recorders .ad-rec, #ad-s-recorders .empty").first.wait_for(timeout=15000)
    assert no_words(pg, CONTROLS) == []
    # the attach dialog
    pg.locator("[data-attach]").first.click()
    expect(pg.locator("#ad-attach")).to_be_visible()
    assert no_words(pg, "#ad-attach label, #ad-attach button, #ad-attach select, #ad-attach input") == []
    pg.keyboard.press("Escape")
    expect(pg.locator("#ad-attach")).to_be_hidden()
    # the merge dialog
    pg.locator("#ad-merge-10-11").click()
    dlg = pg.locator(".ad-merge-dlg")
    expect(dlg).to_be_visible()
    assert no_words(pg, ".ad-merge-dlg legend, .ad-merge-dlg button, .ad-merge-dlg input") == []
    dlg.locator('[data-act="no"]').click()
    expect(dlg).to_have_count(0, timeout=3000)


def test_the_dsbc_box_is_gone_and_dsbc_sales_can_be_removed(page_as, expect):
    """The "Of those, not from DSBC or website" goal is gone (Hanz, 2026-12-08), so DSBC Sales is an
    ordinary lead source: no lock, an x like every other, and a save without it is kept."""
    _, pg = admin(page_as, EMERY, wait="#ad-goals-form")
    expect(pg.locator("#ad-meet-min")).to_have_count(0)
    expect(pg.locator("#ad-s-rules")).not_to_contain_text("DSBC")
    expect(pg.locator("#ad-s-rules")).not_to_contain_text("website")
    lead = pg.locator('.ad-list[data-key="lead_sources"]')
    expect(lead.locator(".ad-chip-lock, .is-locked")).to_have_count(0)
    expect(lead.locator(".ad-chip")).to_have_count(5)                 # "Proposal" joined the defaults (#1027)
    expect(lead.locator(".ad-chip-x")).to_have_count(5)
    lead.get_by_role("button", name="Remove DSBC Sales").click()
    expect(lead.locator(".ad-chip")).to_have_count(4)
    lead.locator("[data-save]").click()
    expect(pg.locator("#bd-toasts")).to_contain_text("Lead sources saved.")
    from _bd_browser import api
    assert api(pg, "/api/bd/settings")["settings"]["lead_sources"] == ["Current Account", "Website Lead", "Other/Misc",
                                                                         "Proposal"]


def test_a_tap_that_opens_a_dialog_leaves_no_words_over_it(env, expect):  # noqa: F811
    """On a phone the merge button's tap opens the dialog: the page behind it is inert, so its words do
    not show over the dialog, pointing at a covered button."""
    base, url, b = env
    from _bd_browser import reseed
    reseed(url)
    p = Page(TouchBrowser(b), base, PHONE, email=CASEY)
    try:
        pg = p.open_signed_in("/bd/admin.html#ad-s-dupes")
        btn = pg.locator("#ad-merge-10-11")
        btn.wait_for(timeout=15000)
        btn.scroll_into_view_if_needed()
        btn.tap()
        dlg = pg.locator(".ad-merge-dlg")
        expect(dlg).to_be_visible()
        pg.wait_for_timeout(300)
        expect(pg.locator(TIP)).to_be_hidden()
        assert btn.get_attribute("aria-describedby") is None
        dlg.locator('[data-act="no"]').tap()
        expect(dlg).to_have_count(0, timeout=3000)
        assert p.errors == [], p.errors
    finally:
        p.close()


def test_an_unchanged_lists_save_still_shows_its_words_and_does_nothing(page_as, expect):
    """Save and Discard are off until the list changes (aria-disabled, not disabled), so a mouse and the
    keyboard still reach their words, and a press sends nothing."""
    _, pg = admin(page_as, EMERY, wait='.ad-list[data-key="lead_sources"]')
    puts = []
    pg.on("request", lambda r: r.method == "PUT" and puts.append(r.url))
    lead = pg.locator('.ad-list[data-key="lead_sources"]')
    save = lead.locator("[data-save]")
    expect(save).to_have_text("Save lead sources")
    expect(save).to_have_attribute("aria-disabled", "true")
    expect(save).to_be_disabled()                   # to assistive tech, as aria-disabled says
    save.hover()
    box = pg.locator(TIP)
    expect(box).to_be_visible()
    expect(box).to_have_text(LIST_SAVE)
    save.click(force=True)
    pg.wait_for_timeout(300)
    assert puts == [], puts
    expect(pg.locator("#bd-toasts .toast")).to_have_count(0)
    pg.mouse.move(0, 0)
    expect(box).to_be_hidden()
    # The keyboard reaches it too: Tab from Add to list lands on Save, with its words.
    lead.locator("[data-add]").focus()
    pg.keyboard.press("Tab")
    expect(save).to_be_focused()
    expect(box).to_have_text(LIST_SAVE)
    assert save.get_attribute("aria-describedby") == "bd-tip"
    # A change turns it on.
    lead.get_by_role("button", name="Remove DSBC Sales").click()
    expect(save).not_to_have_attribute("aria-disabled", "true")
