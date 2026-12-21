"""The shared draft pop-up (#989, BD auto email 1/7) on This Week, in a real Chromium against the live app
on the fixture seed (Avery Quill's week, business day Wed 2026-11-04).

#989 moved the pop-up the contact header's Draft email opens out of the contact page's own code into
/bd/js/bd-draft.js (window.BDDraft), which This Week now loads too. Nothing opens it on This Week yet:
the No-answer email (#991) will. What is proven here:

  * This Week loads the part, with no console error and no BD request refused, and shows no pop-up;
  * the part stands on its own there (none of the contact page's code is on This Week): opened through
    its own interface with a stand-in preview and save (the page hands it those, so no route is asked),
    it is the same pop-up as on the contact page. Centred over a dimmed page on a computer, a bottom
    sheet on a phone; Claude's words in Subject and Email; closing it keeps the words for this tab and
    they open again without asking Claude a second time; Save ends on "Saved to your Gmail drafts" with
    Open in Gmail, and the page is told the email was saved.

That the contact page's Draft email and Draft follow-up email behave exactly as before the move is
test_bd_e2e_gmail.py, unchanged.
"""
import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app_db, reseed, toasts

AVERY = "avery.quill@example.com"
GMAIL_URL = "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=made-up"
EMAIL = {"subject": "Spring floor schedule", "body": "Hi Dana,\n\nI tried to reach you today. Happy to talk when it suits you."}

# The part opened through its own interface, as #991 will from This Week. The stand-ins record what the
# part asked for and was told; nothing reaches the server or Google.
OPEN = """(email) => {
  const rec = window.__draft = {previews: 0, saves: [], saved: [], gmail: 0, refocus: 0};
  const back = document.querySelector('#wk-greeting');
  back.setAttribute('tabindex', '-1');
  // What pressing a button does: the control it came from has focus, and gets it back on close.
  window.__open = () => { back.focus(); window.BDDraft.open({
    key: 'week-test', contact: 21, title: 'Email to Dana', from: 'avery.quill@example.com',
    to: {name: 'Dana Whitlow', email: 'dana.whitlow@prairieridge.example.com'},
    source: {k: 'After', text: '1 unanswered try'}, waitText: 'Claude is writing the email...',
    again: 'Write the email',
    preview: () => { rec.previews += 1; return Promise.resolve({ok: true, email: email}); },
    save: (w) => { rec.saves.push(w); return Promise.resolve({ok: true, draft: {from: 'avery.quill@example.com',
      gmail_url: '""" + GMAIL_URL + """'}}); },
    connectTo: '/bd/', returnFocus: () => back, refocus: () => { rec.refocus += 1; back.focus(); },
    saved: (open) => { rec.saved.push(open); return Promise.resolve(); },
    gmailRefused: () => { rec.gmail += 1; },
  }); };
  window.__open();
}"""

BOX = """() => {
  const s = document.getElementById('cd-gd-sheet'), r = s.getBoundingClientRect();
  return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height,
          vw: innerWidth, vh: innerHeight,
          scrim: !!document.querySelector('.scrim.is-open'), inert: document.querySelector('main').closest('[inert]') !== null};
}"""


@pytest.fixture(scope="module")
def env():
    with live_app_db() as (base, url), browser() as b:
        yield base, url, b


@pytest.fixture(scope="module")
def expect():
    from playwright.sync_api import expect
    return expect


@pytest.fixture
def week_as(env):
    base, url, b = env
    reseed(url)
    opened = []

    def _open(email, viewport=DESKTOP):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        pg = p.open_signed_in("/bd/")
        pg.wait_for_selector("#summary .wk-progress-in", timeout=15000)
        pg.wait_for_function("() => !document.querySelector('#main .skeleton')", timeout=15000)
        return p, pg
    yield _open
    for p in opened:
        assert p.errors == [], p.errors
        p.close()


def sheet(pg):
    return pg.locator("#cd-gd-sheet")


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_this_week_loads_the_shared_pop_up_part_with_no_console_errors(week_as, viewport):
    p, pg = week_as(AVERY, viewport)
    got = pg.evaluate("""() => ({
      part: typeof window.BDDraft === 'object' && typeof window.BDDraft.open === 'function',
      open: window.BDDraft.isOpen(),
      loaded: performance.getEntriesByType('resource').some(e => new URL(e.name).pathname === '/bd/js/bd-draft.js'),
    })""")
    assert got == {"part": True, "open": False, "loaded": True}, got
    assert sheet(pg).count() == 0, "This Week does not open it yet"
    assert p.errors == [] and p.bd_errors() == [], (p.errors, p.bd_errors())


def test_on_this_week_the_shared_pop_up_is_the_contact_pages_centred_pop_up(week_as, expect):
    p, pg = week_as(AVERY)
    pg.evaluate(OPEN, EMAIL)
    s = sheet(pg)
    expect(s).to_be_visible()
    expect(s.get_by_role("heading", name="Email to Dana")).to_be_visible()
    expect(s).to_contain_text("Dana Whitlow <dana.whitlow@prairieridge.example.com>")
    expect(s).to_contain_text(AVERY)
    expect(s).to_contain_text("After 1 unanswered try")
    subject, body = s.get_by_label("Subject"), s.get_by_label("Email", exact=True)
    expect(subject).to_have_value(EMAIL["subject"])
    expect(body).to_have_value(EMAIL["body"])
    expect(body).to_be_focused()
    pg.wait_for_function("""() => { const r = document.getElementById('cd-gd-sheet').getBoundingClientRect();
      return Math.abs(r.left + r.right - innerWidth) < 2 && Math.abs(r.top + r.bottom - innerHeight) < 2; }""", timeout=5000)
    box = pg.evaluate(BOX)
    assert box["width"] <= 640 and box["left"] > 0 and box["top"] > 0 and box["bottom"] < box["vh"], box
    assert box["scrim"] and box["inert"], "the week is dimmed and out of reach behind it: %r" % box


def test_on_this_week_closing_keeps_the_words_and_save_ends_on_saved(week_as, expect):
    p, pg = week_as(AVERY)
    pg.evaluate(OPEN, EMAIL)
    s = sheet(pg)
    body = s.get_by_label("Email", exact=True)
    expect(body).to_have_value(EMAIL["body"])
    body.fill("Hi Dana,\n\nMy own words.")
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    expect(pg.locator("#wk-greeting")).to_be_focused()
    kept = pg.evaluate("() => JSON.parse(sessionStorage.getItem('bd_gmail_draft'))")
    assert kept == [{"id": "week-test", "subject": EMAIL["subject"], "body": "Hi Dana,\n\nMy own words.",
                     "contact": "21"}], kept

    pg.evaluate("() => window.__open()")
    s = sheet(pg)
    expect(s.get_by_label("Email", exact=True)).to_have_value("Hi Dana,\n\nMy own words.")
    expect(s.get_by_label("Email", exact=True)).to_be_focused()
    assert pg.evaluate("() => window.__draft.previews") == 1, "Claude is not asked a second time"
    assert pg.evaluate("() => sessionStorage.getItem('bd_gmail_draft')") is None

    s.get_by_role("button", name="Save to Gmail drafts").click()
    expect(s.get_by_role("heading", name="Saved to your Gmail drafts")).to_be_visible()
    expect(s).to_contain_text("It is in %s's drafts." % AVERY)
    link = s.get_by_role("link", name="Open in Gmail")
    expect(link).to_have_attribute("href", GMAIL_URL)
    expect(link).to_be_focused()
    rec = pg.evaluate("() => window.__draft")
    assert rec["saves"] == [{"subject": EMAIL["subject"], "body": "Hi Dana,\n\nMy own words."}], rec
    assert rec["saved"] == [True], "the page is told, with the Saved view showing"
    s.get_by_role("button", name="Close").last.click()
    expect(s).to_have_count(0)


def test_on_a_phone_the_shared_pop_up_is_a_bottom_sheet_on_this_week(week_as, expect):
    p, pg = week_as(AVERY, PHONE)
    pg.evaluate(OPEN, EMAIL)
    s = sheet(pg)
    expect(s.get_by_label("Subject")).to_have_value(EMAIL["subject"])
    pg.wait_for_function("() => { const r = document.getElementById('cd-gd-sheet').getBoundingClientRect();"
                         " return Math.abs(r.bottom - innerHeight) < 2; }", timeout=5000)
    box = pg.evaluate(BOX)
    assert box["left"] == 0 and abs(box["right"] - box["vw"]) < 1, box
    for name in ("Cancel", "Save to Gmail drafts"):
        h = s.get_by_role("button", name=name).bounding_box()["height"]
        assert h >= 44, "%s is %spx tall on a phone" % (name, h)


# A caller that leaves out `again`: the save is held, the pop-up closed, then the save is refused.
OPEN_NO_AGAIN = """() => {
  const back = document.querySelector('#wk-greeting');
  back.setAttribute('tabindex', '-1');
  back.focus();
  window.BDDraft.open({
    key: 'week-no-again', contact: 21, title: 'Email to Dana', from: 'avery.quill@example.com',
    to: {name: 'Dana Whitlow', email: 'dana.whitlow@prairieridge.example.com'}, source: null,
    waitText: 'Claude is writing the email...',
    preview: () => Promise.resolve({ok: true, email: {subject: 'Spring floor schedule', body: 'Hi Dana,'}}),
    save: () => new Promise((res, rej) => { window.__refuse = rej; }),
    connectTo: '/bd/', returnFocus: () => back, refocus: () => back.focus(),
  });
}"""


def test_a_caller_that_names_no_button_still_gets_a_plain_kept_words_toast(week_as, expect):
    p, pg = week_as(AVERY)
    pg.evaluate(OPEN_NO_AGAIN)
    s = sheet(pg)
    expect(s.get_by_label("Email", exact=True)).to_have_value("Hi Dana,")
    s.get_by_role("button", name="Save to Gmail drafts").click()
    pg.wait_for_function("() => typeof window.__refuse === 'function'", timeout=5000)
    pg.keyboard.press("Escape")
    expect(s).to_have_count(0)
    pg.evaluate("() => window.__refuse({message: \"Gmail isn't answering.\"})")
    expect(toasts(pg)).to_contain_text("Gmail isn't answering. Your email is kept: press Save to Gmail drafts again.")
    expect(toasts(pg)).not_to_contain_text("undefined")
