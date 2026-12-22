"""Check the call 3/4: Redo summary (#1098, spec #1095; GLOSSARY.md "Redo summary") on the contact page, in a real
Chromium against the live app on the fixture seed:

  * Redo summary shows only once the transcript was fixed since Claude wrote the summary (open question 7), and only
    to someone who may edit the call;
  * fix a misheard name in the transcript, press Redo summary: the call says Claude is writing a new summary, and
    the new summary appears on the page by itself once the summary worker writes it, waiting for Accept with its
    new step held;
  * on an accepted call, Redo summary under the call puts it back to Waiting for you to check (open question 6);
  * while Claude writes it the check box has no Accept (nothing new to check yet), and a page opened meanwhile
    watches for it too;
  * someone who may not edit the call sees no Redo summary, and reads that a new summary is coming;
  * screenshots, desktop 1280 and phone 375, when TW_SHOTS names a folder (looked at by hand).

The call is filed by the Call recorder's upload and summarised by the summary worker's one step with Claude faked
at the runner boundary (test_bd_e2e_recorder's helpers). The seed (backend/bd/ops/fixture_seed.py), its day pinned
to Wed 2026-11-04: Avery Quill (salesperson, 1), Devon Hale (manager). 23 Marisa Cole (816.555.0103, no next step).
Everything is made up.
"""
from __future__ import annotations

from test_bd_e2e_call_check import (AVERY, DEVON, MARISA, PHONE_375, SUMMARY, env, page_as,  # noqa: F401
                                    shoot, waiting_call)
from test_bd_e2e_recorder import expect, summarize  # noqa: F401
from _bd_browser import toasts

NEW_SUMMARY = "Marisa at Jayhawk wants the sealer spec sheet.\nCall her after the 15th."
NEW_REPLY = {"summary": NEW_SUMMARY, "outcome": "answered",
             "next_step": {"action": "Send Jayhawk the sealer spec sheet", "date": "2026-11-17"}}
LANDS = 25000            # ms: the page reads History again every 8 seconds while a new summary is coming


def open_call(page_as, iid, email=AVERY, viewport=None):
    pg = page_as("/bd/contact.html?id=%d" % MARISA, email, **({"viewport": viewport} if viewport else {}))
    return pg, pg.locator('[data-interaction="%d"]' % iid)


def fix_transcript_in_box(pg, box, expect):
    box.get_by_role("button", name="Edit the transcript").click()
    area = box.locator("#cd-entry-tx")
    area.fill(area.input_value().replace("the sealer spec sheet", "the Jayhawk sealer spec sheet"))
    box.get_by_role("button", name="Save").click()
    expect(toasts(pg)).to_contain_text("Transcript saved.")


def test_fix_the_transcript_redo_summary_and_the_new_summary_appears(env, page_as, expect, monkeypatch):
    base, url, _b = env
    iid = waiting_call(env, monkeypatch, "E2E-REDO-1")
    pg, item = open_call(page_as, iid)
    box = item.locator("[data-check]")
    expect(box.get_by_role("button", name="Accept")).to_be_visible()
    expect(item.locator('[data-act="redo-summary"]')).to_have_count(0)     # nothing fixed yet
    fix_transcript_in_box(pg, box, expect)
    expect(box.locator("[data-check-summary]")).to_have_text(SUMMARY)     # the summary stays until Redo
    redo = box.get_by_role("button", name="Redo summary of today's call")
    expect(redo).to_have_text("Redo summary")
    shoot(pg, "redo-desktop-ready.png", box)
    redo.click()
    expect(toasts(pg)).to_contain_text("Claude is writing a new summary.")
    expect(box.locator("[data-check-summary]")).to_have_text("Claude is writing a new summary.")
    expect(box.locator("[data-check-step]")).to_have_text("It comes with the summary.")
    expect(item.locator('[data-act="redo-summary"]')).to_have_count(0)     # pressed: no second one meanwhile
    expect(box).to_contain_text("Waiting for you to check")
    expect(box.get_by_role("button", name="Accept")).to_have_count(0)    # nothing new to check yet
    shoot(pg, "redo-desktop-writing.png", box)
    pg2, item2 = open_call(page_as, iid)                                 # another tab, opened meanwhile
    expect(item2.locator("[data-check-summary]")).to_have_text("Claude is writing a new summary.")
    done = summarize(url, NEW_REPLY, monkeypatch)
    assert done["interaction_id"] == iid and done["step"] == "held", done
    expect(box.locator("[data-check-summary]")).to_have_text(NEW_SUMMARY, timeout=LANDS)   # by itself
    expect(item2.locator("[data-check-summary]")).to_have_text(NEW_SUMMARY, timeout=LANDS)  # there too
    expect(box.get_by_role("button", name="Accept")).to_be_visible()
    expect(box.locator("[data-check-step]")).to_have_text("Send Jayhawk the sealer spec sheet, Tue, Nov 17")
    expect(toasts(pg)).to_contain_text("Claude wrote a new summary. Check it, then accept.")
    expect(pg.locator("#cd-next")).not_to_contain_text("Jayhawk")          # held until Accept
    shoot(pg, "redo-desktop-new.png", box)
    box.get_by_role("button", name="Accept").click()
    expect(pg.locator("[data-check]")).to_have_count(0)
    expect(pg.locator("#cd-next .cd-step-title")).to_have_text("Send Jayhawk the sealer spec sheet")


def test_redo_on_an_accepted_call_puts_it_back_to_waiting(env, page_as, expect, monkeypatch):
    base, url, _b = env
    iid = waiting_call(env, monkeypatch, "E2E-REDO-2")
    pg, item = open_call(page_as, iid)
    item.locator("[data-check]").get_by_role("button", name="Accept").click()
    expect(pg.locator("[data-check]")).to_have_count(0)
    item.locator('[data-act="entry-edit"]').click()
    area = item.get_by_label("Transcript")
    area.fill(area.input_value().replace("the sealer spec sheet", "the Jayhawk sealer spec sheet"))
    item.get_by_role("button", name="Save").click()
    expect(toasts(pg)).to_contain_text("Transcript saved.")
    redo = item.locator('.cd-tl-acts [data-act="redo-summary"]')
    expect(redo).to_have_text("Redo summary")
    shoot(pg, "redo-desktop-accepted.png", item)
    redo.click()
    box = item.locator("[data-check]")
    expect(box).to_contain_text("Waiting for you to check")
    expect(box.locator("[data-check-summary]")).to_have_text("Claude is writing a new summary.")
    expect(pg.locator("#cd-next .cd-step-title")).to_have_text("Call Marisa about the sealer")   # stays till Accept
    summarize(url, NEW_REPLY, monkeypatch)
    expect(box.locator("[data-check-summary]")).to_have_text(NEW_SUMMARY, timeout=LANDS)
    box.get_by_role("button", name="Accept").click()
    expect(pg.locator("[data-check]")).to_have_count(0)
    expect(pg.locator("#cd-next .cd-step-title")).to_have_text("Send Jayhawk the sealer spec sheet")


def test_someone_who_may_not_edit_the_call_sees_no_redo_and_reads_a_new_summary_is_coming(env, page_as, expect,
                                                                                           monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-REDO-3")
    pg, item = open_call(page_as, iid)
    fix_transcript_in_box(pg, item.locator("[data-check]"), expect)
    pg2, item2 = open_call(page_as, iid, DEVON)
    expect(item2.locator(".cd-tl-text")).to_have_text(SUMMARY)
    expect(item2.locator('[data-act="redo-summary"]')).to_have_count(0)
    item.locator("[data-check]").get_by_role("button", name="Redo summary").click()
    expect(item.locator("[data-check-summary]")).to_have_text("Claude is writing a new summary.")
    pg3, item3 = open_call(page_as, iid, DEVON)
    expect(item3.locator("[data-redoing]")).to_have_text("Claude is writing a new summary.")
    expect(item3.locator('[data-act="redo-summary"]')).to_have_count(0)
    expect(item3.locator("[data-check]")).to_have_count(0)


def test_on_a_phone_redo_summary_is_a_full_size_control(env, page_as, expect, monkeypatch):
    iid = waiting_call(env, monkeypatch, "E2E-REDO-4")
    pg, item = open_call(page_as, iid, viewport=PHONE_375)
    box = item.locator("[data-check]")
    box.scroll_into_view_if_needed()
    fix_transcript_in_box(pg, box, expect)
    redo = box.get_by_role("button", name="Redo summary")
    for b in (redo, box.get_by_role("button", name="Accept")):
        assert b.bounding_box()["height"] >= 44
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth"), "nothing runs sideways"
    shoot(pg, "redo-phone-ready.png", redo)
    redo.click()
    expect(box.locator("[data-check-summary]")).to_have_text("Claude is writing a new summary.")
    assert pg.evaluate("() => document.documentElement.scrollWidth <= window.innerWidth")
    shoot(pg, "redo-phone-writing.png", box)
