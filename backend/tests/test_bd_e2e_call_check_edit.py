"""Check the call 2/4: Edit (#1097, spec #1095; GLOSSARY.md "Edited by") on the contact page, in a real Chromium
against the live app on the fixture seed:

  * the check box of a waiting Recorded call has an Edit for each part: the Call summary, the suggested next step
    and the transcript. Fixing a misheard name in the transcript keeps the call waiting, shows "Edited by <name>"
    and when, and keeps the first transcript under a First transcript toggle;
  * the suggested next step changed before Accept is the one Accept puts on the contact;
  * everyone who reads the call sees "Edited by" and the first transcript, without the Edit buttons when they may
    not edit it; a BD admin's edit names the admin;
  * after Accept the call's own Edit still fixes the transcript;
  * a step with no day is reworded without picking one; Show more keeps an open step edit; a Recorded call's
    transcript is never emptied;
  * screenshots, desktop 1280 and phone 375, when TW_SHOTS names a folder (looked at by hand).

The call is filed by the Call recorder's upload and summarised by the summary worker's one step with Claude faked
at the runner boundary (test_bd_e2e_recorder's helpers). The seed (backend/bd/ops/fixture_seed.py), its day pinned
to Wed 2026-11-04: Avery Quill (salesperson, 1), Devon Hale (manager), Emery Stoll (admin). 23 Marisa Cole
(816.555.0103, no next step). Everything is made up.
"""
from __future__ import annotations

import re

from test_bd_e2e_call_check import (AVERY, DEVON, EMERY, MARISA, PHONE_375, SUMMARY, env, page_as,  # noqa: F401
                                    shoot, waiting_call)
from test_bd_e2e_recorder import add_key, expect, record_call, summarize  # noqa: F401
from _bd_browser import run_sql, toasts

HEARD = "Send me the sealer spec sheet. Call me after the 15th."
# The live app's day is pinned (BD_TODAY) and its clock is not: the edit reads "today" or names its Central day.
WHEN = r"(today|on \w{3}, \w{3} \d{1,2}(, \d{4})?) at \d{1,2}:\d{2} [AP]M\.$"


def open_call(page_as, iid, email=AVERY, viewport=None):
    pg = page_as("/bd/contact.html?id=%d" % MARISA, email, **({"viewport": viewport} if viewport else {}))
    return pg, pg.locator('[data-interaction="%d"]' % iid)


def test_fixing_a_name_in_the_transcript_shows_edited_by_and_keeps_the_first_transcript(env, page_as, expect,
                                                                                        monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-EDIT-1")
    pg, item = open_call(page_as, iid)
    box = item.locator("[data-check]")
    expect(box.get_by_role("button", name="Edit the call summary")).to_be_visible()
    expect(box.get_by_role("button", name="Edit the suggested next step")).to_be_visible()
    expect(item.locator('[data-act="entry-edit"]')).to_have_count(0)     # the box's own Edits, not a second one
    box.get_by_role("button", name="Edit the transcript").click()
    area = box.locator("#cd-entry-tx")
    expect(area).to_be_focused()
    assert "the sealer spec sheet" in area.input_value()
    expect(box.get_by_role("button", name="Accept")).to_have_count(0)    # no Accept halfway through an edit
    area.fill(area.input_value().replace("the sealer spec sheet", "the Jayhawk sealer spec sheet"))
    shoot(pg, "edit-desktop-transcript.png", area)
    box.get_by_role("button", name="Save").click()
    expect(toasts(pg)).to_contain_text("Transcript saved.")
    expect(item.locator("[data-edited]")).to_have_text(re.compile(r"^Edited by Avery Quill " + WHEN))
    expect(box).to_contain_text("Waiting for you to check")              # saving an edit does not accept it
    expect(box.locator("[data-check-summary]")).to_have_text(SUMMARY)    # the summary stays as it was
    box.get_by_role("button", name="Transcript", exact=True).click()
    tx = box.locator(".cd-tl-transcript")
    expect(tx).to_contain_text("the Jayhawk sealer spec sheet")
    first = tx.get_by_role("button", name="First transcript")
    expect(first).to_be_visible()
    expect(tx.locator(".cd-tl-first")).to_be_hidden()
    first.click()
    expect(tx.locator(".cd-tl-first")).to_contain_text(HEARD)
    expect(tx.locator(".cd-tl-first")).not_to_contain_text("Jayhawk")
    shoot(pg, "edit-desktop-edited.png", box)


def test_the_step_changed_before_accept_is_the_one_accept_puts_on(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-EDIT-2")
    pg, item = open_call(page_as, iid)
    box = item.locator("[data-check]")
    box.get_by_role("button", name="Edit the suggested next step").click()
    action = box.locator('[data-field="recaction"]')
    expect(action).to_be_focused()
    expect(action).to_have_value("Call Marisa about the sealer")
    action.fill("Send Marisa the Jayhawk sealer spec sheet")
    shoot(pg, "edit-desktop-step.png", action)
    box.locator('[data-act="rec-save"]').click()
    expect(toasts(pg)).to_contain_text("Next step saved.")
    expect(box.locator("[data-check-step]")).to_have_text("Send Marisa the Jayhawk sealer spec sheet, Mon, Nov 16")
    expect(pg.locator("#cd-next")).not_to_contain_text("Jayhawk")         # still held
    expect(item.locator("[data-edited]")).to_contain_text("Edited by Avery Quill")
    box.get_by_role("button", name="Accept").click()
    expect(pg.locator("[data-check]")).to_have_count(0)
    expect(pg.locator("#cd-next .cd-step-title")).to_have_text("Send Marisa the Jayhawk sealer spec sheet")


def test_a_summary_edit_cancelled_changes_nothing(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-EDIT-3")
    pg, item = open_call(page_as, iid)
    box = item.locator("[data-check]")
    box.get_by_role("button", name="Edit the call summary").click()
    area = box.locator("#cd-entry-text")
    expect(area).to_have_value(SUMMARY)
    area.fill("Something else.")
    area.press("Escape")
    expect(box.locator("[data-check-summary]")).to_have_text(SUMMARY)
    expect(box.get_by_role("button", name="Edit the call summary")).to_be_focused()
    expect(item.locator("[data-edited]")).to_have_count(0)


def test_everyone_who_reads_the_call_sees_edited_by_and_an_admins_edit_names_the_admin(env, page_as, expect,
                                                                                         monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-EDIT-4")
    pg, item = open_call(page_as, iid, EMERY)
    box = item.locator("[data-check]")
    box.get_by_role("button", name="Edit the call summary").click()
    box.locator("#cd-entry-text").fill("Marisa at Jayhawk wants the sealer spec sheet.")
    box.get_by_role("button", name="Save").click()
    expect(toasts(pg)).to_contain_text("Call summary saved.")
    expect(item.locator("[data-edited]")).to_have_text(re.compile(r"^Edited by Emery Stoll " + WHEN))
    pg2, item2 = open_call(page_as, iid, DEVON)
    expect(item2.locator(".cd-tl-text")).to_have_text("Marisa at Jayhawk wants the sealer spec sheet.")
    expect(item2.locator("[data-edited]")).to_have_text(re.compile(r"^Edited by Emery Stoll " + WHEN))
    expect(item2.locator('[data-act="check-edit"]')).to_have_count(0)
    expect(item2.locator('[data-act="entry-edit"]')).to_have_count(0)


def test_after_accept_the_calls_own_edit_still_fixes_the_transcript(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-EDIT-5")
    pg, item = open_call(page_as, iid)
    item.locator("[data-check]").get_by_role("button", name="Accept").click()
    expect(pg.locator("[data-check]")).to_have_count(0)
    item.locator('[data-act="entry-edit"]').click()
    expect(item.get_by_label("Call summary")).to_have_value(SUMMARY)
    area = item.get_by_label("Transcript")
    area.fill(area.input_value().replace("sealer", "Jayhawk sealer"))
    item.get_by_role("button", name="Save").click()
    expect(toasts(pg)).to_contain_text("Transcript saved.")
    expect(item.locator("[data-edited]")).to_contain_text("Edited by Avery Quill")
    item.get_by_role("button", name="Transcript", exact=True).click()
    item.get_by_role("button", name="First transcript").click()
    expect(item.locator(".cd-tl-first")).to_contain_text(HEARD)


def test_on_a_phone_each_edit_is_a_full_size_control(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-EDIT-6")
    pg, item = open_call(page_as, iid, viewport=PHONE_375)
    box = item.locator("[data-check]")
    box.scroll_into_view_if_needed()
    for name in ("Edit the call summary", "Edit the suggested next step", "Edit the transcript"):
        b = box.get_by_role("button", name=name)
        assert b.bounding_box()["height"] >= 44, name
    box.get_by_role("button", name="Edit the transcript").click()
    area = box.locator("#cd-entry-tx")
    area.fill(area.input_value().replace("sealer", "Jayhawk sealer"))
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth"), "nothing runs sideways"
    shoot(pg, "edit-phone-transcript.png", area)
    box.get_by_role("button", name="Save").click()
    expect(item.locator("[data-edited]")).to_contain_text("Edited by Avery Quill")
    box.get_by_role("button", name="Transcript", exact=True).click()
    box.get_by_role("button", name="First transcript").click()
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    shoot(pg, "edit-phone-edited.png", box.locator(".cd-tl-first"))


def test_a_step_with_no_day_is_reworded_without_picking_one(env, page_as, expect, monkeypatch):
    base, url, _b = env
    add_key(url)
    iid = record_call(base, MARISA, "816.555.0103", "E2E-EDIT-7", "Send me the sealer spec sheet sometime.")
    done = summarize(url, {"summary": SUMMARY, "outcome": "answered",
                           "next_step": {"action": "Send Marisa the sealer spec sheet", "date": None}}, monkeypatch)
    assert done["step"] == "held", done
    pg, item = open_call(page_as, iid)
    box = item.locator("[data-check]")
    expect(box.locator("[data-check-step]")).to_have_text("Send Marisa the sealer spec sheet")
    box.get_by_role("button", name="Edit the suggested next step").click()
    box.locator('[data-field="recaction"]').fill("Send Marisa the Jayhawk sealer spec sheet")
    box.locator('[data-act="rec-save"]').click()
    expect(toasts(pg)).to_contain_text("Next step saved.")
    expect(box.locator("[data-check-step]")).to_have_text("Send Marisa the Jayhawk sealer spec sheet")


def test_show_more_keeps_an_open_step_edit(env, page_as, expect, monkeypatch):
    base, url, _b = env
    iid = waiting_call(env, monkeypatch, "E2E-EDIT-8")
    for n in range(25):
        run_sql(url, "insert into bd.interactions (contact_id, user_id, kind, occurred_at, summary)"
                     " values (%s, 1, 'note', %s, %s)", (MARISA, "2026-10-%02dT09:00:00-05:00" % (n + 1), "Old note."))
    pg, item = open_call(page_as, iid)
    box = item.locator("[data-check]")
    box.get_by_role("button", name="Edit the suggested next step").click()
    box.locator('[data-field="recaction"]').fill("Send Marisa the Jayhawk sealer spec sheet")
    pg.locator('[data-act="more-history"]').click()
    box = pg.locator('[data-interaction="%d"] [data-check]' % iid)
    expect(box.locator('[data-act="rec-save"]')).to_be_visible()
    expect(box.locator('[data-act="rec-cancel"]')).to_be_visible()
    box.locator('[data-act="rec-cancel"]').click()
    expect(box.get_by_role("button", name="Accept")).to_be_visible()
    expect(box.locator("[data-check-step]")).to_have_text("Call Marisa about the sealer, Mon, Nov 16")


def test_a_recorded_calls_transcript_is_never_emptied(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-EDIT-9")
    pg, item = open_call(page_as, iid)
    box = item.locator("[data-check]")
    box.get_by_role("button", name="Edit the transcript").click()
    box.locator("#cd-entry-tx").fill("   ")
    box.get_by_role("button", name="Save").click()
    expect(box.locator("#cd-entry-err")).to_have_text("The transcript can't be empty. Press Cancel to keep it as it was.")
    expect(box.locator("#cd-entry-tx")).to_be_focused()
    expect(item.locator("[data-edited]")).to_have_count(0)
