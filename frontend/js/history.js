// Externalized from history.html (CSP: drop script-src 'unsafe-inline'). Do not add inline scripts.
    // Every verb drafts.log_event can write, spelled the way a person would say it.
    // The row reads "<who> <verb> <project>", so each value is past tense and, where
    // the project is the object of the sentence, ends with the preposition that makes
    // it scan ("changed status on Oak Grove").
    //
    // A MISSING ENTRY IS NOT HARMLESS. The fallback below is `VERB[e.action] || e.action`,
    // which prints the raw column value — so before this map was filled in, History told
    // Troy that somebody "closed_lost" and "to_dropbox" a project. Ten verbs shipped over
    // the last three weeks without labels (won, not_won, closed_lost, reactivated,
    // notify_picked, nav_access_changed, to_dropbox, info_sheet_generated and the two
    // calendar ones), so this list needs a new line whenever log_event learns a word.
    const VERB = {
      created:"created", generated:"generated", published:"sent the proposal for",
      // Born in the Lead Inbox rather than typed by hand. The two are kept apart on
      // purpose: `created_from_lead` had a person press Create estimate, and
      // `auto_created_from_lead` did not — auto-creation has been off on prod since
      // 2026-08-07, so seeing that verb in the feed at all is worth a second look.
      created_from_lead:"created from a lead", auto_created_from_lead:"auto-created from a lead",
      lead_status_changed:"changed the lead status on",
      // The notification roster, per project.
      estimator_added:"added an estimator to", estimator_removed:"removed an estimator from",
      // Won / lost. `not_won` is the undo of a by-hand won mark, and it is NOT the same
      // as closed_lost — one says "nobody has decided yet", the other says "we lost it".
      won:"marked won", not_won:"cleared the won mark on",
      closed_lost:"closed as lost", reactivated:"reopened",
      // Handing the job to operations, 2026-08-28, and it is a DIFFERENT event from winning it.
      // Winning moves the card to the Won/Approved column and leaves it on the Active board;
      // this is the press that takes it off. Spelled so the two never read as one thing that
      // happened twice — "handed off to operations", not "marked handed off".
      handed_off:"handed off to operations", not_handed_off:"brought back onto the board",
      // Scope groups (2026-10-24): one project, several separately approved proposals.
      scope_added:"added as a new scope of its project", scope_grouped:"named as one scope of its project",
      scope_renamed:"renamed its scope", split_into_scopes:"split into separate proposals",
      // On hold is NOT a loss. Two of the eight answers on the close-out list pause a bid and
      // leave it on the Active board (2026-08-20), and a feed that called that "closed as lost"
      // would report a live bid dead. `brought_back` is the one undo that clears every mark at
      // once, which is why it is not spelled "reopened" — that word is taken by the narrow one.
      on_hold:"put on hold", brought_back:"brought back into the pipeline",
      // Filing and paperwork.
      to_dropbox:"filed to Dropbox", info_sheet_generated:"generated the info sheet for",
      email:"emailed",
      // Ownership and triage.
      assigned:"assigned an estimator on", status_changed:"changed status on",
      marked_test:"filed as a test project", marked_real:"filed as a real bid",
      notify_picked:"changed who gets notified on",
      // Lifecycle. Trash is reversible, purge is not — they must not read alike.
      archived:"archived", unarchived:"un-archived",
      trashed:"moved to trash", restored:"restored from trash",
      purged_project:"permanently deleted", deleted_project:"deleted project",
      // Calendar.
      calendar_event_created:"added a calendar event", calendar_event_updated:"updated a calendar event",
      calendar_event_deleted:"deleted a calendar event",
      // Admin, about a PERSON rather than a project.
      role_changed:"changed the role on", nav_access_changed:"changed tab permissions",
      item_categories_changed:"changed the item categories",
      special_permissions_changed:"changed special permissions",
      // The bell's role lists on the Notification Sending page (#970).
      bell_role_changed:"changed a bell role list",
      bell_foreman_saved:"saved a Foreman in the Foreman directory",
      bell_foreman_removed:"removed a Foreman from the Foreman directory",
      banned:"banned", unbanned:"unbanned", deleted_user:"deleted",
      // A look at a customer's full bank numbers (#981), allowed or refused. Kept apart so the feed
      // never reads a refusal as a look. The allowed row is written BEFORE the portal answers, so it
      // says "was allowed to", not "saw"; when the portal then fails, a `bank_numbers_failed` row
      // follows it. These rows carry no project, so the row names the deposit instead (below).
      bank_numbers_revealed:"was allowed to see the full bank numbers of",
      bank_numbers_refused:"was refused the full bank numbers of",
      bank_numbers_failed:"was allowed but couldn't load the full bank numbers of",
      // Create Multiple Proposals (one estimate, a proposal per base bid).
      proposals_created:"made several proposals from", proposal_refreshed:"refreshed the estimate of",
      proposal_moved:"moved a proposal to another sheet on",
      // The board's Copy and Star (2026-10-29). `copied` is logged on the NEW project, so it reads
      // "Kyle made a copy: Acme HQ (copy)".
      copied:"made a copy:", starred:"put a star on", unstarred:"took the star off",
    };
    function esc(s){ return String(s==null?"":s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c])); }
    function money(n){ return (typeof n==="number") ? " — $"+n.toLocaleString(undefined,{maximumFractionDigits:0}) : ""; }
    const when = (iso) => TW.fmtBizDateTime(iso);   // business timezone (Central), see shared.js

    async function load(){
      await window.TWAuth.ready;
      const el = document.getElementById("feed");
      try {
        const j = await (await fetch("/api/history", { headers: TW.authHeaders() })).json();
        const ev = (j && j.events) || [];
        if(!ev.length){ el.className="empty"; el.textContent="No activity yet."; return; }
        el.className=""; el.innerHTML = ev.map(e => {
          const d = e.detail || {};
          // A bank-number look (#981) has no project; what it was about is the deposit.
          const proj = d.project_name ? `<span class="proj">${esc(d.project_name)}</span>`
            : d.deposit_id ? `<span class="proj">deposit ${esc(d.deposit_id)}</span>` : "";
          // A proposal's new name (one name = its sheet's, 2026-10-29), so the feed says what it is called now.
          const named = e.action === "scope_renamed" && d.to ? ` <span class="act">to “${esc(d.to)}”</span>` : "";
          return `<div class="row"><span class="dot ${esc(e.action)}"></span>
            <div><span class="who">${esc(e.actor_email||"someone")}</span>
            <span class="act">${esc(VERB[e.action]||e.action)}</span> ${proj}${named}
            <span class="total">${money(d.total)}</span></div>
            <span class="when">${esc(when(e.created_at))}</span></div>`;
        }).join("");
      } catch(err){ el.className="empty"; el.textContent="Couldn't load history. "+(err.message||""); }
    }
    load();
  
