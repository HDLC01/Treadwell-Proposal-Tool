# BD CRM API contract

> Moved here from the BD CRM repo for the move into the proposal tool (#802). #805 brought the ground
> rules and the **core objects** that `backend/bd/serialize.py` builds and
> `backend/tests/test_bd_serialize.py` checks against the JSON examples below; #806 to #809 moved
> BD's routes under `/api/bd/`. Since #809 this lists **every** BD route, the unbuilt ones too:
> `backend/tests/test_bd_contract_routes.py` checks each one is registered and nothing else is,
> `backend/tests/test_bd_contract_json.py` that the BD pages call only these, and
> `backend/tests/test_bd_authz_matrix.py` that each route lets in exactly the BD roles its heading
> names.

The BD pages and the backend agree on **these shapes**. A change to this file is a change to both
sides.

Every example below is real JSON (a test parses each fenced `json` block). The names, `555-01xx`
numbers and `example.com` emails are made up.

## Ground rules

- **Base path** `/api/bd`. JSON in, JSON out, UTF-8. BD's routes sit behind the proposal tool's own
  sign-in and permission gate; BD adds its own role on top (below).
- **Dates** are ISO dates `YYYY-MM-DD`. **Timestamps** are ISO 8601 with the Central offset the moment
  had, e.g. `2026-10-30T16:00:00-05:00` (CDT) and `2026-11-04T10:00:00-06:00` (CST). The server stores
  UTC; it renders in `America/Chicago`.
- **"Today", "this week", "this year"** are always Central (`America/Chicago`), never the server clock's
  zone. A week is **Monday to Sunday**. The Friday batch runs Friday at or after 16:00 Central for the
  week that starts the next Monday.
- **Ids** are integers, except `project_id` (the proposal tool's draft uuid).
- **Lists** return `{ "ok": true, "items": [...], "total": N }`. Single objects return
  `{ "ok": true, "<name>": {...} }`. `limit` (default 100, max 500) and `offset` page a list.
- **Errors** always look like this, with an HTTP status that matches:

```json
{ "ok": false, "error": "not_found", "message": "That contact does not exist." }
```

| HTTP | `error` | When |
|---|---|---|
| 400 | `bad_request` | Malformed JSON or a field of the wrong type. FastAPI's 422 is rewrapped into this shape with `"fields": {"name": "plain sentence"}`. |
| 401 | `unauthenticated` | Not signed in to the proposal tool. The proposal tool's gate answers this one in its own shape, `{ "ok": false, "error": "<sentence>" }` with no `message`; a page shows `error`. |
| 403 | `forbidden` | Signed in but the role may not do this. |
| 404 | `not_found` | Unknown id. |
| 409 | `conflict` | The action is not possible in the current state (task already done, candidate already added, batch already built this week, send outside 8 am–6 pm Central). |
| 429 | `rate_limited` | Too many AI calls in a minute. |
| 503 | `unavailable` | The BD CRM is not turned on (`BD_ENABLED`), BD's database is not up to date or not answering, a route is not built yet, or AI or the phone provider is down. AI routes return a fallback instead of this where they can. |

### The one counting rule

A **meaningful touch** (`counts_as_touch: true`) is only:
- `kind: "call"` with `outcome: "answered"` or `"meeting_set"` (a live conversation),
- `kind: "meeting"` (lunch, coffee, job walk, site visit),
- `kind: "hosted"` (a hosted event, e.g. sim suite golf).

`email`, `sms`, `note`, `voicemail` and a call with `outcome: "no_answer"` **never** count. The server
sets `counts_as_touch`; a client cannot override it. Cadence, "last live" and analytics all
read only touches. The pace does not: it counts companies marked Done (#1013, WeekView `pace`).

### Roles

| Role | Who | May |
|---|---|---|
| `salesperson` | Troy (Greg as co-owner) | Own week and tasks, log interactions, confirm next actions, send follow-ups, add and edit contacts, import a workbook (everything it adds is theirs). |
| `assistant` | Marisol | Add, edit and import contacts, resolve duplicates (clear a duplicate flag, merge), review candidates, attach unmatched calls (her part of the Admin page: unmatched calls, import history and the likely duplicate accounts). Logs notes. **No** weekly list, **no** sending, **no** analytics, **no** batches. |
| `manager` | Will, Kyle | Read everything, analytics, see any owner's week, and change how often a contact is followed up (a BD contact's cadence override, a maintenance contact's frequency). Nothing else on a contact. |
| `admin` | Hanz | Everything, plus users, settings, run the batch, telephony. (`super_admin` is an admin who can also add and change other admins; Hanz is the super admin.) |

"any" below means any signed-in role. A route marked salesperson is also open to admin.

## Core objects

Every object is defined once here; routes refer to them by name.

### UserRef and User

`UserRef` is the compact form used inside other objects: `{ "id": 1, "name": "Troy" }`. A co-owner
named in the workbook who has no login yet has `"id": null` until an admin creates the user.

```json
{
  "id": 1,
  "name": "Troy",
  "email": "troy@example.com",
  "role": "salesperson",
  "active": true,
  "last_seen_at": "2026-11-04T08:12:00-06:00"
}
```

`role`: `salesperson` | `assistant` | `manager` | `admin` | `super_admin`.

### Company

```json
{
  "id": 10,
  "name": "Prairiefold Foods",
  "city": "Topeka, KS",
  "industry": "Food Processing",
  "contact_count": 1,
  "created_at": "2026-01-12T09:00:00-06:00"
}
```

`name` is stored trimmed (leading spaces and non-breaking spaces removed); the server also keeps a
`normalized_name` (lower case, punctuation and "inc/llc/co" dropped) for duplicate checks. It is not
sent to the browser.

### Contact

The central object. One row per person at a company. Fields marked *derived* are computed by the
server from interactions (the `contacts_summary` view) and are read-only.

```json
{
  "id": 10,
  "company": { "id": 10, "name": "Prairiefold Foods" },
  "name": "Victor Almeida",
  "title": "Sanitation Manager",
  "email": "victor.almeida@prairiefoldfoo.example.com",
  "phone": "816-555-0110",
  "phone_e164": "+18165550110",
  "city": "Topeka, KS",
  "industry": "Food Processing",
  "lead_source": "Current Account",
  "stage": "Proposal",
  "category": "bd",
  "account_type": null,
  "owner": { "id": 1, "name": "Troy" },
  "co_owner": null,
  "frequency_per_year": 12,
  "cadence": "monthly",
  "cadence_source": "override",
  "cadence_override": "monthly",
  "cadence_override_until": "2026-11-04",
  "confirmed": true,
  "importance": 3,
  "next_step": "Call back with the coving price",
  "next_step_date": "2026-11-05",
  "promised_date": "2026-11-05",
  "last_quote_date": null,
  "last_live_at": "2026-10-22T11:20:00-05:00",
  "last_attempt_at": "2026-10-22T11:20:00-05:00",
  "last_followup_at": "2026-10-22T11:20:00-05:00",
  "last_connection_at": "2026-10-29T14:05:00-05:00",
  "attempts_since_live": 0,
  "touches_this_year": 4,
  "next_due_date": "2026-11-21",
  "cadence_status": "on_track",
  "maintenance_due_date": null,
  "maintenance_due": false,
  "start_week": null,
  "cadence_from": null,
  "primary": false,
  "unconfirmed_email": null,
  "unconfirmed_phone": { "found_detail_id": 41, "source_url": "https://prairiefoldfoods.example.com/contact", "found": true },
  "results_waiting_email": false,
  "results_waiting_phone": false,
  "duplicate_of": null,
  "source": "workbook",
  "tags": ["food-safe"],
  "notes": "",
  "created_at": "2026-01-12T09:00:00-06:00"
}
```

| Field | Type | Notes |
|---|---|---|
| `company` | `{id, name}` | Required. |
| `phone` | string\|null | As typed or imported (`816.555.0110`, `913-555-0117`, `+44 20 7946 0958`). |
| `phone_e164` | string\|null | *derived*: `+1XXXXXXXXXX` for a US number (10 digits, or 11 starting with 1); `+` and 8 to 15 digits for a number typed with `+` and another country's code; else `null`. Used to match calls and dial. |
| `industry` | string\|null | One of `settings.industries`. |
| `lead_source` | string | One of `settings.lead_sources`: `Current Account` \| `DSBC Sales` \| `Website Lead` \| `Other/Misc` \| `Proposal` by default. Add to BD (#1027) always writes `Proposal`, whatever the saved list holds. Release step: a list already saved gets `Proposal` from a one-off data step, `python -m bd.ops.add_proposal_lead_source` (a dry run) then the same with `--apply`, once per database (prod, and staging if its list was saved); safe to run again. |
| `stage` | string\|null | `Meeting Set` \| `Met` \| `Proposal` \| `Won` (workbook values). |
| `category` | string | `bd` \| `maintenance`. |
| `account_type` | string\|null | Maintenance only (workbook "Account Type"). |
| `owner` / `co_owner` | UserRef / UserRef\|null | Workbook `Troy/Greg` → owner Troy, co-owner Greg. |
| `frequency_per_year` | int | Live touches needed a year. **BD: derived** from `cadence` (`weekly` 52, `monthly` 12, `quarterly` 4); it cannot be set on a BD contact (see PATCH). **Maintenance: stored**, default 3, 1 to 52. |
| `cadence` | string\|null | *derived* BD only: how often to follow up, `weekly`, `monthly` or `quarterly`. The active override, else the global `settings.bd_cadence`. `null` for maintenance. |
| `cadence_source` | string\|null | *derived* BD only: `override` (a per-contact override is active) or `global`. `null` for maintenance. |
| `cadence_override`, `cadence_override_until` | string\|null, date\|null | The per-contact override, "follow up every `weekly`\|`monthly`\|`quarterly` until this date": both set or both `null`. Shown as stored, also after the date has passed. It is **active while `cadence_override_until` is today or later** (the last day counts); after that the contact falls back to the global cadence and `cadence_source` is `global`. |
| `confirmed` | bool | Still the right person? Unconfirmed contacts stay on the list. |
| `importance` | int | 1 normal, 2 important, 3 key account. |
| `next_step`, `next_step_date` | string\|null, date\|null | The confirmed next action. |
| `promised_date` | date\|null | A date we promised the customer ("call me next month"). Cleared when a touch happens on or after it. |
| `last_quote_date` | date\|null | Latest quote from the proposal tool for this contact. |
| `last_live_at` | timestamp\|null | *derived* latest touch. |
| `last_attempt_at` | timestamp\|null | *derived* latest call or voicemail, any outcome. |
| `last_followup_at` | timestamp\|null | *derived* latest logged follow-up: a call (any outcome), voicemail, meeting, hosted event, email or text, dated today or earlier. **A note is not one.** |
| `last_connection_at` | timestamp\|null | *derived* the **Last connection** (#858, GLOSSARY.md), dated today or earlier: the latest touch (a call where someone talked, a meeting, a hosted event) **or an email or text the contact sent us** (`kind` `email` or `sms`, `direction` `in`). Emails and texts we sent, voicemails, calls nobody answered and notes never count. Shown only: `last_live_at`, the cadence fields and the score never read it. In the example, the contact emailed back a week after the last live talk. |
| `attempts_since_live` | int | *derived* calls/voicemails with no live talk since `last_live_at`, counted only from `cadence_from` on when the account was restored (#1018): misses from before the restore day no longer count. |
| `touches_this_year` | int | *derived* touches in the current Central calendar year. |
| `next_due_date` | date\|null | *derived* the clock start + `floor(365 / frequency)` days (4 a year: + 91, 12: + 30, 52: + 7), where `frequency` is the derived `frequency_per_year`; maintenance: + 120 days. The clock start is the Central date of `last_live_at`, or `cadence_from` when that is later (#1018: a restored account starts fresh). Null if never reached. |
| `cadence_status` | string | *derived* `never` (no touch ever) → `complete` (touches this year ≥ frequency; **maintenance: ≥ 3, whatever its frequency**) → `behind` (`next_due_date` is before today) → else `on_track`. Checked in that order. |
| `maintenance_due_date` | date\|null | *derived* maintenance only: the day the follow-up is (or was) due, the **latest** of the account's `start_week`, the Central date of `maintenance_clock_at` + 120 days and `cadence_from` + 120 days (#1018). `null` for BD and for a maintenance contact with no clock whose account has no start week and was never restored. |
| `maintenance_clock_at` | timestamp\|null | *derived* maintenance only (#994, migration 036, the last column of `contacts_summary`): what the person's 120 days run from, the latest of their `last_connection_at` (a Real conversation), the last saved round's email To them at their company (`no_answer_emails.saved_at`), their last own "I sent it" email that was itself the try reaching the count (`own_email`), and any follow-up (`last_followup_at`'s kinds) dated **before release day** (settings `no_answer_tries_from`; with no release day every follow-up counts, the old rule). From release day our own voicemails, calls nobody answered, emails and texts no longer move it. Nothing dated after today counts. `null` for BD. |
| `maintenance_due` | bool | *derived* `true` for a maintenance contact whose account's `start_week` has come (none, or this week's Monday or earlier) and who has no `maintenance_clock_at` or whose `maintenance_clock_at` + 120 days is today or earlier (#994; before it, `last_followup_at`), and, for a restored account, whose `cadence_from` + 120 days is today or earlier (#1018); always `false` for BD. So before its start week a contact is never due, whatever its history, and once they have a Real conversation, or the round's email goes To them, the next is due 120 days after it. From release day our own voicemails, calls nobody answered, emails and texts do not clear it; saving the email To one person clears only them. A Friday batch reads it for the week it builds: an account whose start week is that week is due on that list (scored as of Friday). |
| `start_week` | date\|null | *derived* the **Start week** of the contact's account (#866, GLOSSARY.md), a Monday, or `null`. Stored on the company and read only for maintenance contacts; set with `PUT /api/bd/contacts/accounts/{id}/start-week`. |
| `cadence_from` | date\|null | *derived* the Central day the contact's account was last restored from archive (#1017, `companies.cadence_from`), or `null` when it never was. The cadence starts fresh from it (#1018): `next_due_date`, `cadence_status`, `attempts_since_live`, the maintenance due date and the score's cadence part ("Restored 3 weeks ago; needs 4 a year") count from it when it is later than the last live talk. "Never contacted" still applies to anyone never reached. Full Contact only. |
| `primary` | bool | *derived* the contact is a **Primary contact** at their company (#1015, GLOSSARY.md): one to reach first there; an account may have several. Stored on the person (`contacts.primary_at` / `primary_by`, migration 026; the view's `is_primary`). A company change clears it; a merge keeps it. Set with `PUT /api/bd/contacts/{id}/primary`. |
| `unconfirmed_email`, `unconfirmed_phone` | object\|null | *derived* the **Unconfirmed email** / **Unconfirmed phone** (#1066, spec #1064, GLOSSARY.md): the field holds the value the Nightly search filled in, and nobody has pressed Confirmed. `{found_detail_id, source_url, found}`: the Found detail it came from (see Find email), the page (http or https, or `null`) and `found` (`true` "Found on <page>"; `false` with a page: a guess from the company website's email pattern; `false` with none: a guess from co-workers' emails). `null` when the field is normal or empty. Worked out from the Found detail, never stored on the contact: the email compared in lower case, the phone in E.164, so writing a different value anywhere (Details, Use, the Workbook import's phone update, the Unmatched call attach with `save_number`) turns it normal, saving the same value keeps it, and clearing the field ends it. While unconfirmed the value counts as empty for every match (#1070, `backend/bd/matching.py`): the possible-duplicate check (`GET /api/bd/contacts/duplicates`, Add contact, Details, Use, Add to BD), Potential BD Contacts' "already in BD" and company by email domain, the company email pattern Find email tells Claude, the hints on Likely duplicate accounts and the Workbook import's match. Free-text search (`?q=`, `/api/bd/contacts/search`) still finds it. Settled with `POST .../found-details/{detail_id}/confirm-value` (Confirmed, which then runs the possible-duplicate check) or `.../remove-value` (Wrong, remove). Not `confirmed`, which is about the contact. Carried the same way by ContactCompact, the Account person and the WeekRow person. |
| `results_waiting_email`, `results_waiting_phone` | bool | *derived* **Results waiting** (#1104, spec #1102 S1, GLOSSARY.md): the field is empty (null or only spaces; the phone is the text shown, not `phone_e164`) and the contact has at least one Found detail of that kind still `shown` (not `used`, not `not_them`, not `filled`): a result the Nightly search's fill passed over (a generic address, a company line, a co-worker's phone, a phone guess) or one left after Wrong, remove. `false` when the field holds a value (confirmed or unconfirmed), when every detail of that kind is used, Not them or filled, and when nothing was found or no search has run. Worked out from the found details on every read, never stored, like the unconfirmed marks. `false` with Find email's switch off (`BD_FIND_EMAIL_ENABLED`): there is no results box then and Use is refused, so nothing can be picked. The pages draw it in BD's caution style, in words ("Found on the web, pick one" on the contact page, linking to the results box; "Found, pick one" on the lists, linking to the contact page's results box, `#cd-find`) instead of "None", "No email" or "No phone". Still served `true` on an Archived account's people: the pages do not draw it there (nobody can Use a result until the account is restored). Picking is Use (a confirmed value), which ends it; so does typing a value in Details or Not them on the last shown one; clearing the field in Details starts it again. Also in FindEmail. Carried the same way by ContactCompact, the Account person and the WeekRow person. |
| `duplicate_of` | object\|null | `{contact_id, name, company, reason}`. A flag, not a block. Set when a contact is added, or when an edit changes its company, email or phone to match another; cleared by the assistant or an admin (`PATCH {"duplicate_of": null}`) or by a merge. |
| `source` | string | `workbook` \| `manual` \| `proposal_tool` \| `import`. |
| `tags` | string[] | Free text chips. |

### ContactCompact

Used inside tasks and lists that need just enough to act (call button, chips):

```json
{
  "id": 2,
  "name": "Marcus Ebner",
  "title": "Facilities Manager",
  "company": { "id": 2, "name": "Kestrelwood Gear Co." },
  "phone": "816.555.0102",
  "phone_e164": "+18165550102",
  "email": "marcus.ebner@kestrelwoodgea.example.com",
  "category": "bd",
  "confirmed": true,
  "lead_source": "DSBC Sales",
  "last_live_at": "2026-09-15T15:30:00-05:00",
  "cadence_status": "on_track",
  "primary": false,
  "unconfirmed_email": null,
  "unconfirmed_phone": null,
  "results_waiting_email": false,
  "results_waiting_phone": false
}
```

### Interaction

Every call, voicemail, meeting, email, text, note and hosted event. The contact timeline is these,
newest first, for everyone at the account (Company history, "Interactions" below).

Each one is stored with its **recorded company**: the company its person was at when it was saved
(migration 037). Editing it or moving the person never changes it. It is not part of the object.

```json
{
  "id": 1073,
  "contact_id": 17,
  "contact": { "id": 17, "name": "Megan Tully", "company": { "id": 17, "name": "Halvorsen & Pike Contractors" } },
  "kind": "call",
  "direction": "out",
  "counts_as_touch": true,
  "occurred_at": "2026-11-02T09:20:00-06:00",
  "duration_s": 480,
  "outcome": "answered",
  "summary": "Spring bid list is out in January. Wants us on three bids.",
  "transcript": "Troy: Hi Megan, it's Troy at Treadwell. You said to check on the spring bid list.\nMegan: Yes, thanks for calling. The list goes out in January.",
  "recording_url": "https://example.com/recordings/AC002701.mp3",
  "recording": null,
  "provider": "quo",
  "external_id": "AC002701",
  "user": { "id": 1, "name": "Troy" },
  "check": null
}
```

| Field | Values |
|---|---|
| `kind` | `call` \| `voicemail` \| `meeting` \| `email` \| `sms` \| `note` \| `hosted` |
| `direction` | `out` \| `in` \| `null` (meetings, hosted, notes). For an email or text it is who sent it (#867): `out` "I sent it" (the default when none is given), `in` "They sent it", the one that moves the contact's `last_connection_at`. A meeting, hosted event or note drops any direction it is sent |
| `outcome` | calls: `answered` \| `no_answer` \| `meeting_set`; voicemails: `voicemail`; everything else `null` |
| `counts_as_touch` | server-set, see the counting rule |
| `duration_s` | seconds or `null` |
| `transcript`, `recording_url` | from the phone provider, else `null` |
| `recording` | a call made with Record a Call (#884): `{ "url", "format", "duration_s", "size_bytes", "transcribed_at", "outcome_picked_at" }`, where `url` is its Play address (`GET /api/bd/interactions/{id}/recording`, `null` once the server copy is deleted), `format` `webm` \| `ogg` \| `mp4`, `transcribed_at` when its transcript was made (#885; `null` until then, also set for a recording with no speech), and `outcome_picked_at` when a person picked how it went (#993; `null` until then). With both `null` its outcome is not confirmed: it is no Unanswered try, and History offers "How did it go?"; `null` for every other entry |
| `provider` | `manual` (typed in) \| `workbook` (imported) \| `quo` \| `resend` \| other provider names later |
| `external_id` | the provider's id; `(provider, external_id)` is unique so replays never double-log |
| `check` | a Recorded call's check (#1096, GLOSSARY.md "Waiting for you to check"), `null` for every other entry: `{ "state", "accepted_at", "accepted_by", "edited_at", "edited_by", "first_transcript", "can_check", "held_step", "summary_coming", "redoing", "can_redo" }`. `state` is `waiting` (filed after the release and not accepted yet: Claude's step is held) or `checked`. `accepted_by` is a UserRef, `null` when nobody pressed Accept (the calls already in the CRM when 032 ran, a recording with no speech, a call whose summary a person wrote in the after-a-call box, which sets aside any step Claude held on it). `edited_by`/`edited_at`: who last edited the call's summary, held step or transcript, and when (#1097, GLOSSARY.md "Edited by"; a UserRef, a BD admin named as themselves), else `null`. `first_transcript`: the transcript as the machine made it, kept the first time a person changed the transcript and never overwritten, else `null`. Both are for everyone who can read the call. `can_check`: may the signed-in user Accept it (the person who logged it, or an admin: `PATCH`'s rule). `held_step` is Claude's step held until Accept, `{ "id", "action", "due_date", "reason", "promised" }` (`promised`: the contact asked for that day), else `null`. `summary_coming`: Claude's summary is still to be written (a transcript, no summary, the worker not done with the call). `redoing` (#1098): that summary was asked for with Redo summary, so the call says Claude is writing a new summary. `can_redo` (#1098, GLOSSARY.md "Redo summary"): may the signed-in user press Redo summary now: they may edit the call (`can_check`'s rule) and a person changed its transcript since the summary worker last finished with it (`summary_coming` is then false) |

### Task, TaskBatch

A task is one slot in a weekly 10. Since #828 a slot is a **company's**: the task is for the person
suggested first there, the company comes from that person, and This Week shows tasks as company rows
(WeekRow below). **Tasks have no due date and can never be overdue.**

```json
{
  "id": 401,
  "batch_id": 41,
  "contact": {
    "id": 2,
    "name": "Marcus Ebner",
    "title": "Facilities Manager",
    "company": { "id": 2, "name": "Kestrelwood Gear Co." },
    "phone": "816.555.0102",
    "phone_e164": "+18165550102",
    "email": "marcus.ebner@kestrelwoodgea.example.com",
    "category": "bd",
    "confirmed": true,
    "lead_source": "DSBC Sales",
    "last_live_at": "2026-09-15T15:30:00-05:00",
    "cadence_status": "on_track"
  },
  "kind": "followup",
  "reason": "Promised a call by Fri, Nov 6.",
  "reasons": ["Promised a call by Fri, Nov 6"],
  "score": 75,
  "status": "open",
  "done_at": null,
  "done_by_name": null,
  "snoozed_until": null,
  "closed_by_archive": false,
  "custom_cadence": false,
  "carried_from_week": null
}
```

- `closed_by_archive` (#1017): true on a task an Archive company took off (it is `snoozed`); a Restore
  the same week opens it again and sets it back to false. A task an archive closed on an earlier week
  keeps it.
- `custom_cadence` (#1107, migration 033): true on a task taken off with **Custom cadence** (it is
  `snoozed`, and `snoozed_until` is the Monday of its company's return week). Undo and Done set it back
  to false. A task taken off with the old "Not this week" (before #1107) is `snoozed` with it false.
- `kind`: `maintenance` (a **due** maintenance contact: `category` is `maintenance` and
  `maintenance_due` is true) | `new` (never had a live talk: `last_live_at` is null) | `followup`
  (everyone else). Whether the contact is confirmed does **not** change the kind: an unconfirmed
  contact gets +8 points and a "Needs confirming" reason instead (`BDCore.taskKind`, and the
  `unconfirmed_with_live_talk_is_followup` case in `backend/tests/test_bd_core_js.py`).
- **A maintenance task is made for a due contact.** It is put on a list only while the contact's
  follow-up is due (`maintenance_due`); it is made first in a Friday batch, sits above the
  business-development picks and is **one of the 10** (#859: a week holds at most 10 rows, up to 3 of
  them maintenance; see WeekView `done_count`/`total`/`due_count`). **Only Done closes it** (#1011):
  Done, Custom cadence and Undo work on it as on any task, also while the contact is still due, and
  nothing logged closes it (a follow-up clears the contact's `maintenance_due`, and the row stays for
  Done). Done logs nothing, so a contact still due stays due and comes up again in a later Weekly 10. When a
  contact changes hands (an edit with a new `owner_id`) the previous owner's open
  maintenance tasks for it are snoozed to the following Monday, so the pin sits on one list; the new
  owner gets it at the next Friday build (Give me another never adds one). An open one left on last
  week's list is carried to the next Friday batch (#1012) and keeps one of its 3 maintenance places,
  even when the contact is no longer due; a new one is made only for a due contact who is not carried. `not-right-person`, archiving and
  `reopen` work on it as on any task. Its `score` is the normal priority score; its `reasons` start
  with why it is due, then the scored reasons: `No follow-up logged yet` (never followed up) |
  `Follow-up due today` | `Follow-up was due Fri, Nov 6` (the `maintenance_due_date`); `reason` is
  still the top two of `reasons`.
- `reason`: the plain-English "why this one", shown as a chip on the card (top two reasons).
  `reasons` is the full list for a tooltip.
- `score`: the priority points (see the build plan's factor table; `BDCore.scoreContact` is the
  reference). Shown to managers only. The cadence part is `min(40, round(30 × days_since_live ÷ interval))`
  rounded half up, where `interval` is the **unfloored** `365 / frequency` (91.25 days for 4 a year) or
  120 for maintenance; only `next_due_date` floors it. The days count from the contact's `cadence_from` (the
  account's restore day, #1018) when that is later than the last live talk, and then the reason reads
  `Restored 4 weeks ago; needs 4 a year` in place of `Last live talk ...`.
- `done_at` / `done_by_name` (#1011): when the task was marked Done, and the name of who pressed Done
  (`tasks.done_by`, migration 022). `done_by_name` is `null` for an open or snoozed task, and for a task
  a logged call closed before #1011: nobody can say who finished it, so the CRM does not guess.
- `status`: `open` | `done` | `snoozed` | `carried` (#1012, migration 024). **Only Done takes a row off
  for good: an open row carries over.** The carry-over (`backend/bd/weekly.py build_batch`): building
  the Friday batch for the week of Monday W turns every `open` task of that salesperson in any batch of
  an earlier week (Friday or Give me another) into `carried`, and copies it into the new batch as an
  `open` task whose `carried_from_task_id` is the old task. The copies are the first tasks of the new
  batch (one per company row), and the batch is filled with `max(0, 10 - carried rows)` picks: carried
  maintenance rows use up the 3 maintenance places first, and the business-development split uses the
  rest (`pick_weekly(..., carried, carried_maintenance)`, `BDCore.pickWeekly`). A carried company is
  not picked again, and a carried row comes back even when its person was tried in the last 3 days or
  is no longer maintenance-due. `done` and `snoozed` tasks never carry.
  A task does not carry, and is closed as `snoozed` with `snoozed_until` = W as before, when its
  company was archived (#1017: an Archived account), moved to an account another salesperson owns, or was moved by a merge into
  another company since the task was made (a standing `company_merged`; an undone merge carries). With
  `force`, the open copies in the Friday batch of week W being replaced move into the new batch (same
  task ids, same marks), and its other open tasks are snoozed. It happens when the batch is built
  (Friday 16:00 for next week), not on Monday. A row's not-the-right-person marks follow it: they are
  read on a copy through `carried_from_task_id`, and the build writes no `unconfirmed` event.
  Between the build and Monday, Done on a `carried` row of last week marks it `done` (with `done_by`),
  removes its copy from next week's batch and leaves the other rows alone; Undo (reopen) restores both.
  It is 409 `"This row moved to next week."` when the copy was already done or taken off, and from
  Monday it is 409 `"This row moved to this week."` and changes nothing. Undo on a carried row is 409
  with the same words, and so is Custom cadence (snooze) on it. Undo on a last-week row that was done
  or snoozed before the build, and Give me another pressed before Monday, each carry the row to the top
  of next week's batch at once: the reopen answers `"status": "carried"`. Undo there on a row with
  nobody who qualifies (see above) is 409 `"This row can't move to next week. Nobody there is on your
  list now."` and changes nothing: a row never opens on the old week once next week's batch is built.
  The tasks a carried row leaves behind are snoozed with no `snooze_reason` and `closed_by_archive`
  false. Only a copy on a live batch counts: one a forced re-run left in the batch it replaced does not
  make weekend Done 409. Done, Undo and snooze take the owner's list lock first and then read the task
  again, so a forced re-run that moved a copy meanwhile is seen.
- `carried_from_week` (#1012): for a carried copy, the Monday of the week it was carried from
  (`YYYY-MM-DD`), else `null`. The page shows a "From last week" chip on the row and on Next up.

TaskBatch: `{ "id": 41, "kind": "friday", "owner": {"id": 1, "name": "Troy"}, "week_start": "2026-11-02", "generated_at": "2026-10-30T16:00:00-05:00" }`.
`kind`: `friday` | `ten_more`. A `ten_more` batch is the week's **Give me another** list (#1016: one
per salesperson and week, made on the week's first press; the kind keeps the name of Give Me 10 More (its old name,
when one press made a list of up to ten), and a week from before #1016 may hold several, the latest
taking new presses). From #810 until #859 (2026-12-02) a company made a maintenance account also made
one that holds **only pinned `maintenance` tasks**; a move no longer adds anything mid-week, but such
lists already made stay: one is not a Give me another list, holds no BD call, and This Week shows its
tasks under "Due now", outside the 10, never under "Extra companies".

How a batch is filled (not AI; `BDCore.rankContacts` / `pickWeekly` / `pickNext`, ported to
`backend/weekly.py`): every contact the salesperson owns and has not archived is scored; the ones
the rules leave out (archived, already on this week's list, tried in the last 3 days, **held off after
its round's email**, reason "held off after its round's email" (#995, "The BD hold-off" below), and a
**maintenance contact that is not due yet**, reason "maintenance, not due yet", checked last) are
dropped, in a Friday batch and in Give me another alike, so a maintenance contact is on a list only
when due. The rest are ranked in two tiers: first the **due maintenance** contacts, most overdue
first (a contact never followed up before anyone followed up, whatever its account's `start_week`;
then `maintenance_due_date` ascending, no date before any date; then contact id), then everyone else (business development) by score, highest first; **equal scores come in a
random order that is fixed for the week**, then by contact id. The tie key (`weekly.tie_key`,
`BDCore.tieKey`) is FNV-1a 32-bit over the UTF-8 bytes of `"<week_start>:<owner id>:co:<company id>"`
(`"...:p:<contact id>"` for a contact with no company, so company 5000 and contact 5000 never share a
key), then murmur3's final mix, compared as an unsigned integer; the week must be exactly
`YYYY-MM-DD`, never a timestamp. It is keyed on the week the
list is for and its salesperson, so the Friday batch (built the Friday before), a forced re-run and
Give me another agree all week, people tied at one company stay together (lower id first), and a new
week reshuffles. A higher score always comes first. (Hanz, 2026-12-02: ties used to go by contact id,
which filled every week from the top of an A-Z import.)

**The BD hold-off (#995, spec #988; `backend/bd/hold_off.py`, `priority.hold_off_until`,
`BDCore.holdOffUntil`).** After a BD account's round's email of any kind (a saved No-answer email, a header
Draft email, or our own "I sent it" email that reached the count), every BD person there is left out of new
picks until the email's Central day plus the emailed person's own cadence (their override as it stands now,
if it ran through the email's day, its last day included: nothing is stored, so an override changed later
changes the end), else the BD follow-up cadence (`settings.bd_cadence`), counted as `next_due_date` counts it:
weekly 7, monthly 30, quarterly 91 days. On that day the account is back. A Friday batch reads it as of the
Monday its list starts, so an account whose hold-off ends that Monday is picked; Give me another reads it as of
today. A Real conversation with anyone there after the email (a live talk, or an email or text they sent us)
ends it at once, and an email dated before the account's restore day (`cadence_from`) holds nothing off. A
Maintenance account is never held off (its 120 days restart from the email instead), and nothing is stored:
the hold-off is worked out from the round's emails and the history each time a list is built. It only stops new
picks: a row left open still carries over (a carried row is not picked), and a Return week's row still comes
back. The Done tab shows the later of the cadence date and the hold-off's end (`due_again_from`).

**The Weekly 10 is ten companies (#828; `weekly.rank_companies`, the rules in
`backend/bd/company_facts.py`).** Each BD person is scored with their **company's** tries and 3-day
rest laid over their own (a due maintenance person keeps their own, as before #828): the tries part is the company's **misses** (a voicemail or a call nobody answered,
with anyone there who is not archived, whoever owns them, dated on or before today in Central, since
the last live talk with anyone there), and "tried in the last 3 days" means anyone there was called or
left a voicemail in the last 3 days. The cadence part ("last live talk", "never had a live talk") stays
the person's own. A company where anyone is already on the list being built (the same facts as above,
per company) is left out whole. Each company then takes **one** pick: its best person, first in the
order above. Its `kind` is the company's: `new` only while nobody there has had a live talk, else
`followup`, whatever the person's own history. Its reason is worded for the company: at a `followup`
company, a best person who never talked live reads "N tries since the last live talk" (as the row's
misses line does), not "Never reached after N tries". The week's cap, its split and Give me
another's one company count these company picks. A company with a due maintenance person is a maintenance row:
every due person there gets their own `maintenance` task (the follow-up is still per person) and the
company takes no BD slot.

**A Friday batch is at most 10 rows (#859; `weekly.pick_weekly`, `BDCore.pickWeekly`).** In order:
**up to 3 due maintenance rows**
(`weekly.MAX_MAINTENANCE`), the most overdue first as ranked, each with one `maintenance` task per
due person there; the ones beyond 3 wait for a later week, still first in the same order. Then BD
companies by score for the room left (`new_count + followup_count`, always 10, minus the maintenance
rows), shared between `new` and `followup` in the settings' proportion with the new side rounded up
(`weekly.bd_split`, `BDCore.bdSplit`): with the default 5 : 5 that is as even as the room allows, new
taking the odd slot (6 due: 3 maintenance + 4 new + 3 follow-ups; 2 due: 2 + 4 + 4; 12 due: 3 + 4 +
3). When one side is short the other fills its slots (new first), and the BD picks are listed best
first. So the batch is the maintenance tasks, then the BD picks (task ids ascend in that order), never more than 10 rows and never a company twice; with too few companies the week is
simply shorter.

A company's **Primary contacts** (#1015, GLOSSARY.md; `contacts.primary_at`, several per company) change
only WHO its row is: whether the company is picked, its `kind` and its place are its best person's
exactly as without them (so a primary at a company nothing else would pick, a resting or busy one, adds
nothing), and then, when primaries are among the people the company could be picked with, the task is
the best-ranked primary's (with their own `score` and `reasons`); on a maintenance row, where every due
person has a task, the primaries' come first. With no primary there, the best-scoring person leads. A
primary the rules leave out (archived, not due, owned by someone else) leaves the best person in front.

**Accounts have no star (#1010, 2026-12-15).** The account-star routes are gone, and the
`companies.starred_by` / `starred_at` columns (migration 012) are read by nothing until a cleanup drops
them. A task an older build made for a company's old star (its `reasons` start with the old star words,
its `kind` a BD kind) is shown as an ordinary BD row. The Friday worker and an admin's run
(`POST /api/bd/admin/weekly/run`, forced or not) build the list by the rules above. "Give me another"
takes the next **BD** company of the same ranking, one a press: it **never adds a `maintenance` task**, so a
follow-up the cap held back, or one that fell due mid-week, waits for the next week's build. A batch is made
even when nobody is left
(`tasks_created: 0`). There is one Friday batch per salesperson and week; a forced re-run keeps the
old one (still listed, no longer counted in `done_count`/`total`) and adds the new one after it.

### WeekView

What the This Week page draws.

```json
{
  "week_start": "2026-11-02",
  "week_end": "2026-11-08",
  "owner": { "id": 1, "name": "Troy" },
  "batch": { "id": 41, "kind": "friday", "owner": { "id": 1, "name": "Troy" }, "week_start": "2026-11-02", "generated_at": "2026-10-30T16:00:00-05:00" },
  "batches": [
    { "id": 41, "kind": "friday", "owner": { "id": 1, "name": "Troy" }, "week_start": "2026-11-02", "generated_at": "2026-10-30T16:00:00-05:00" }
  ],
  "tasks": [],
  "rows": [],
  "done_count": 4,
  "total": 10,
  "due_count": 0,
  "pace": {
    "year": 2026,
    "as_of": "2026-12-15",
    "start": "2026-12-07",
    "annual_target": 520,
    "required_to_date": 12.8,
    "completed": 11,
    "done_before_crm": 0,
    "target_total": 35,
    "pct": 31,
    "delta": -2,
    "state": "behind",
    "label": "2026 BD Pace: 31% — 2 companies behind pace"
  },
  "weekly_meetings": { "count": 1, "goal": 5 },
  "touches_this_week": 2,
  "calls_to_check": []
}
```

- `batch` is the latest batch this week; `batches` is every batch this week (the Friday one, then each
  `ten_more`: the week's Give me another list (a week from before #1016 may hold several), or a list a
  company move made before #859 that holds only pinned maintenance follow-ups). `batch` can therefore be
  such a pin-only list; a page that wants the Friday list looks in `batches` by `kind`, and This Week
  draws every `more` row as one list ("Extra companies") whatever batch holds it. `tasks`
  holds the tasks of **all** of them in that order (the example leaves it empty to keep it short; it
  holds Task objects).
- `rows` is the week as **company rows** (#828), the WeekRow objects below, in the order of each row's
  first task: what This Week draws. `tasks` still lists every task.
- `done_count`/`total` are **every ROW of the live Friday batch** (`section` `ten`: the latest Friday
  batch of the week, its maintenance rows included since #859; one a forced re-run replaced is still
  listed but not counted): the headline "did I do my 10?", counted in companies. Only Done and Undo
  move `done_count` (#1011): nothing logged, no "Not the right person" and no Custom cadence does.
  Give me another never makes the 10 look half done; the page counts "Extra companies" from its own
  rows. A snoozed row stays in `total` (a slot is never refilled). `task_done`/
  `task_snooze` answer with the same numbers. A follow-up pinned on a list of its own (a company move
  made before #859) is not one of the 10, so `tasks` can hold more than `total`.
- `due_count` is the number of **open maintenance rows** (`kind` `maintenance`, in the 10 or not), one
  per company (the "Due now: N" line beside the headline). It drops when such a row is marked Done or
  taken off with Custom cadence (#1011: logging never closes it). It is `0` before the first batch.
- Before the first Friday batch exists, `batch` is `null`, `batches`, `tasks` and `rows` are `[]`,
  `total` is 0.
- `calls_to_check` (#1099, spec #1095; GLOSSARY.md "Calls to check") is every **Recorded call the week's owner
  logged** (`interactions.user_id`) that still **waits for its check**, from **any week** and with no time limit,
  oldest first (by `occurred_at`, then id), as **Interaction** objects with their `check` (the example leaves it
  empty; when there is none it is `[]` and This Week hides the list). It is the same whatever `week_start` is asked
  for. Each item's `check.can_check` says whether the caller may Accept or edit it (the rule for editing a logged
  call: the person who logged it, or a BD admin; a BD manager looking at someone's week gets `false`). A call leaves
  the list the moment it is accepted or deleted, and Redo summary on an accepted call puts it back (it waits
  again). An **Archived account's** calls are left out while it is archived, still waiting, and come back on Restore
  (spec #1095 open question 9, its recommended answer). It is **not a row**: nothing in it is counted in
  `done_count`, `total`, `due_count` or `pace`, and it never opens or closes a row.
- `pace` (#1013, spec #1009 P1 to P3 and P8) counts the **companies the owner marked Done**, from **that
  person's own start date** (#941, `users.pace_start`, "Pace counts from" on BD Admin) to today, against ten
  companies a week. Touches no longer count, logged or imported (Hanz, 2026-12-15: "we are not ahead"); the
  week's `touches_this_week` and `weekly_meetings` are unchanged. `start` is the effective start
  (`YYYY-MM-DD`): the stored date when it falls in today's Central year, else January 1 of today's year (no
  date, a date from an earlier or a later year, or a date that does not exist). A start later than today is
  kept: nothing is due and nothing counts until it.
  - `completed` = the owner's **rows** with status done (`task_batches.owner_id`: Friday and Give me another
    lists, whoever owns the person now, the company archived or not) whose done date is from `start` to
    today (Central), **one per company per week**: a company on the Friday list and a Give me another list of
    the same week is one, and a company Done in two weeks is two. A task's row is its company on its batch;
    a maintenance task's is its company in its week, on any batch (the "Due now" row). A row is done by the
    row rule (`company_facts.row_status`: a BD row once any task is done, a "Due now" row once none is open),
    and its done date is its latest done task's `done_at`. Undo (open again) takes a row out; "Not this
    week", an archive and a carry (snoozed, carried) never put one in. Rows closed by a logged call before
    #1011 are stored as done and count (decided 11): on prod on Dec 15, 2026 RJ shows 11 from Dec 7, not 78.
    `completed` also holds `done_before_crm`.
  - `done_before_crm` (#1014, spec #1009 P7) is how many of the person's **Done before the CRM**
    (`users.done_before_crm`, set on BD Admin) the pace added: all of it while their stored
    `pace_start` is a real date in today's Central year, else 0 (no date, or one from an earlier or a later
    year). So RJ's 20 count for 2026 and stop on Jan 1, 2027, when his pace starts the full year again. It
    moves `pct`, `delta` and `state` like Done rows do. When it is above 0, This Week's caption adds
    "includes <N> done before the CRM": "31 of 55 companies done since Nov 23 · includes 20 done before
    the CRM · 2 weeks left" (RJ read Dec 15 from Nov 23: 20 + 11, `required_to_date` 32.8, `state` `close`).
  - `annual_target` is 520: ten companies a week for a whole year. (It was the sum of the owned contacts'
    frequencies, a touch goal; that goal is gone.)
  - `target_total` is the **goal from `start`**: `520 × days(start..Dec 31) ÷ days_in_year`, **rounded
    down** (55 from Nov 23, 2026, which is 55.6; 35 from Dec 7; 520 from January 1; a leap year divides by 366).
  - `required_to_date` ("Today's pace") is `520 × days(start..today) ÷ days_in_year` (one decimal, half up,
    Central day, both ends counted; 0 when `start` is after today; never above `target_total`).
  - `pct = round(100 × completed ÷ target_total)`; `delta = floor(completed − required_to_date)`: whole
    companies over Today's pace, rounded **down**, so it is below 0 exactly when `state` is `close` or
    `behind` (4 done of 4.3 due is −1, never 0) and `label` never says "right on pace" under Today's pace.
    This Week shows Today's pace in tenths ("Today's pace: 12.8") for the same reason.
  - `state` is `ahead` (`completed ≥ required_to_date`), `close` (less than 10% under it) or `behind` (10%
    under or more: exactly 10% under is `behind`), compared in whole tenths. This Week draws the bar green,
    amber or red with the word Ahead, Close or Behind.
  - Worked example (RJ on prod, read Tue Dec 15, 2026, `start` 2026-12-07): 10 rows done the week of Dec 7
    and 1 the week of Dec 14: `target_total` 35, `required_to_date` 12.8 (520 × 9 ÷ 365), `completed` 11,
    `pct` 31, `delta` −2, `state` `behind` (11 is 14% under 12.8). This Week's caption reads "11 of 35
    companies done since Dec 7 · 2 weeks left" ("this year" when `start` is January 1, "from <date>" when it
    is later than today).
  The browser (`BDCore.pace`, `BD.paceWords`) and `backend/bd/pace.py` give the same answers from the same
  case table. On January 1 the stored date is of an earlier year, so everyone's pace is the full year again
  unless an admin gives them a later date in the new year. **Every `round` here rounds half up** (JavaScript
  `Math.round`: a half goes towards +infinity, so −14.5 becomes −14). Python must use `floor(x + 1/2)` on
  exact values (`backend/bd/pace.py` `js_round`), never `round()` (half to even) or `ROUND_HALF_UP` (which
  sends −14.5 to −15). `delta` is a floor, not a round. `label` is built by the server: `"<year> BD Pace: <pct>% — <|delta|> company/companies
  ahead of pace"`, `"… behind pace"`, or `"<year> BD Pace: <pct>% — right on pace"` when delta is 0.
- `weekly_meetings` is the workbook's top box: `count` = meetings, hosted events and calls that set a
  meeting this week, whatever the contact's lead source; `goal` = `settings.weekly_meeting_goal`. (The
  "not from DSBC or website" share and its minimum were removed on 2026-12-08; nothing sends them.)

### WeekRow

One company on This Week (#828): the tasks of the owner's week at one company (its people's company
now) in one place, which is one maintenance row for `maintenance` tasks (any batch) and the batch for
the others. A list built since #828 has one task per BD row (one per due person on a maintenance row); a
week built before it can hold two people at one company, and they are one row all the same.

```json
{
  "id": 401,
  "section": "ten",
  "batch_id": 41,
  "task_ids": [401],
  "kind": "followup",
  "status": "open",
  "done_at": null,
  "done_by_name": null,
  "snoozed_until": null,
  "carried_from_week": null,
  "taken_off": null,
  "return_week": null,
  "reason": "Never contacted. Key account.",
  "reasons": ["Never contacted", "Key account"],
  "score": 60,
  "company": { "id": 2, "name": "Kestrelwood Gear Co." },
  "misses": 2,
  "last_live_at": "2026-06-01T10:00:00-05:00",
  "last_connection_at": "2026-06-01T10:00:00-05:00",
  "account_owner": { "id": 1, "name": "Avery Quill" },
  "category": "bd",
  "tries": { "count": 1, "needed": 1 },
  "no_answer_email": { "id": 1077, "company_id": 2, "contact_id": 2, "to": { "name": "Marcus Ebner", "email": "marcus.ebner@kestrelwoodgea.example.com" }, "owner": { "id": 1, "name": "Avery Quill" }, "tries": 1, "needed": 1, "state": "due", "kind": null, "blocked": null, "shown": false, "for_me": true },
  "people": [
    {
      "id": 2,
      "name": "Marcus Ebner",
      "title": "Facilities Manager",
      "phone": "816.555.0102",
      "phone_e164": "+18165550102",
      "email": "marcus.ebner@kestrelwoodgea.example.com",
      "confirmed": true,
      "last_live_at": null,
      "attempts_since_live": 1,
      "last_connection_at": null,
      "promised_date": null,
      "next_step": null,
      "next_step_date": null,
      "task_id": 401,
      "not_right_person": false,
      "primary": true,
      "maintenance_due": false,
      "score": 48,
      "owner": { "id": 1, "name": "Avery Quill" },
      "unconfirmed_email": null,
      "unconfirmed_phone": { "found_detail_id": 41, "source_url": "https://kestrelwoodgear.example.com/team", "found": true },
      "results_waiting_email": false,
      "results_waiting_phone": false
    },
    {
      "id": 7,
      "name": "Dana Ruiz",
      "title": "Owner",
      "phone": "816.555.0107",
      "phone_e164": "+18165550107",
      "email": "dana.ruiz@kestrelwoodgea.example.com",
      "confirmed": true,
      "last_live_at": "2026-06-01T10:00:00-05:00",
      "attempts_since_live": 1,
      "last_connection_at": "2026-06-01T10:00:00-05:00",
      "promised_date": "2027-01-15",
      "next_step": "Send the floor samples",
      "next_step_date": "2027-01-20",
      "task_id": null,
      "not_right_person": false,
      "primary": false,
      "maintenance_due": false,
      "score": 61,
      "owner": { "id": 1, "name": "Avery Quill" },
      "unconfirmed_email": null,
      "unconfirmed_phone": null,
      "results_waiting_email": false,
      "results_waiting_phone": true
    }
  ]
}
```

- `id` is the row's first task: the task buttons take it (any of `task_ids` works) and act on the
  **whole row**. `task_ids` are all its tasks, in list order.
- `section`: `ten` (the live Friday batch's 10, its maintenance rows included since #859) | `due` (a
  maintenance row whose tasks are on another list: a follow-up a company move made before #859 pinned
  on a list of its own, outside the 10) | `more` (added by Give me another) | `replaced` (a Friday batch a forced re-run
  replaced). The page draws every open maintenance row (`kind` `maintenance`) at the top, under "Due
  now", whichever its section.
- `kind`, `reason`, `reasons`, `score`, `batch_id` are the first task's: the person suggested first.
  `kind` is the company's (`new` only while nobody there has had a live talk). `score` is shown to
  managers only.
- `status`: a BD row is `done` once any of its tasks is done, else `open` while any is open, else
  `carried` while any is carried, else `snoozed` (taken off); a maintenance row is `open` while any
  task is open, else `done` when any is done, else `carried` when any is carried, else `snoozed`. A
  `carried` row (#1012) was carried to next week: the page lists it under "Taken off this week" as
  "Carried to next week", with no Undo, and with Done until the week ends (Friday evening and the
  weekend, decided 9). `carried_from_week` is the first of its tasks that has one. Only Done makes a row `done` (#1011), on every task of the row at once.
  A row of several tasks comes from a week built before #828, a #810 move or a #811 merge.
  `done_at` / `snoozed_until` are the first of its tasks that has one; `done_by_name` (#1011) is who
  pressed Done on that done task, `null` when nobody is recorded (a row a logged call closed before
  #1011). The page reads "Done by <name>", or "Done" with the date alone.
- `taken_off` (#1017): `"archived"` on a `snoozed` row an Archive company took off (any of its tasks has
  `closed_by_archive`), else `"custom_cadence"` on a `snoozed` row taken off with Custom cadence (#1107: a
  snoozed task with `custom_cadence`), else `null` (an old "Not this week" row, which the page still reads
  as "Not this week"). The page lists an archived row under "Taken off this week" as "Archived", with no
  Undo (Restore the company instead), and a Custom cadence row as "Back the week of <date>" with Undo (just
  "Taken off this week" once its return week was cleared, #1108). The row stays in `total` and is never done,
  so "N of 10 done" does not move.
- `return_week` (#1107): on a row `taken_off` `"custom_cadence"`, the Monday of the week it comes back
  (`YYYY-MM-DD`, its task's `snoozed_until`, which a Change on the contact page or the Contacts list moves,
  #1108), else `null` (also after a Clear).
- `misses` and `last_live_at` are the **company's**, over everyone there, whoever
  owns them, as of today (Central): the misses since the last live talk with anyone there. The page
  words it "Never reached after N tries" when `last_live_at` is null, else "N tries since the last
  live talk".
- `last_connection_at` is the **company's** Last connection (#858): the latest of the
  `last_connection_at` of everyone there, whoever owns them. The row and the Next
  up card show it as "Last connection Mar 11, 2026", or "No connection yet" when it is null.
- `account_owner`: the account's owner (UserRef or `null`, `contacts_service.account_owner_refs`): the
  page offers "Delete <account>..." by it (`BD.mayDeleteCompany`). It is not always the week's owner: a
  row on Blair's week may be at an account Avery owns. (The `starred` / `starred_by` fields went in
  #1010.)
- `category`: the row's tab, `maintenance` for a "Due now" maintenance row, else `bd`, even when the
  row's first person moved to the maintenance tab mid-week (a mid-week move changes nothing on the
  week), and for a row an older build made for a company's old star (#1010: the page draws a row light
  green by its category, never by its reason).
- `tries` and `no_answer_email` (#990, spec #988): the company's Unanswered tries counted toward the
  No-answer email, `{ "count", "needed" }`, and its NoAnswer (below) or `null`. Both are worked out when
  the week is read, for the person reading it (`for_me`). Both are `null` on an Archived account;
  `no_answer_email` is `null` while nothing is due and nothing was saved this week. A Maintenance account
  counts too since #994 (`needed` 2 by default): while `count` is 1 or more, short of `needed`, and no email
  is due, the open row and Next up show "1 of 2 tries" and "No email until 2 tries with no answer." The page
  opens the email by itself after a call box closes (below).
- `people`: the people the row's tasks are for, and the other people **the week's owner** owns at the
  company on the row's tab (`category`) who are not archived, in the order the row leads with them,
  read live (#1015, `weekly.lead_first` / `BDCore.leadFirst`): the **Primary contacts** by `score`,
  then everyone else by `score` (equal scores: the lower id first); on a `maintenance` row, after the
  primaries come the people the row is for (holding a `task_id` here, or `maintenance_due`) and only
  then the owner's other maintenance people there, so a coworker who is not due never leads a due row
  on score alone; anyone marked not the right person on this row goes last, primary or not. A primary
  leads a maintenance row whether or not they are due. The first is the row's lead, whom its
  Call and Next up's Call dial. Marking someone primary mid-week re-leads the row at once (its `id`,
  `kind` and `reasons` stay the first task's). Each person's `last_live_at`, `attempts_since_live` and
  `last_connection_at` are their own; `task_id` is this row's task for them, or null;
  `not_right_person` is true once they were marked not the right person on this row; `primary`
  (#1015) whether they are a Primary contact (the page draws their line gold); `maintenance_due` whether
  they are a maintenance contact due now (as on a Contact); `score` their priority
  score now, scored as the Friday build scores them (`priority.score` with the company's facts, as of
  today); `owner` (UserRef or null) who owns them, for the primary star (`BD.mayMarkPrimary`).

### NoAnswer

The company's No-answer email (#990, spec #988): a short email that says we tried to reach them, saved in
its owner's Gmail drafts and never sent. Nothing stores the count or whether one is due: both are worked
out on every read from the logged entries. Only the shown mark and the save are stored
(`no_answer_emails`, migration 031).

```json
{ "id": 1077, "company_id": 2, "contact_id": 2, "to": { "name": "Marcus Ebner", "email": "marcus.ebner@kestrelwoodgea.example.com" }, "owner": { "id": 1, "name": "Avery Quill" }, "tries": 1, "needed": 1, "state": "due", "kind": null, "blocked": null, "shown": false, "for_me": true }
```

- An **Unanswered try** is a call with outcome `no_answer`, a voicemail, or an email or text logged as "I sent
  it" (#992), that we made (`direction` not `in`; a call or voicemail they made to us, or an email or text
  they sent us, is not a try). Notes never count. A call the Call recorder files counts like a logged one. A
  Record a Call recording counts only once its outcome is confirmed (#993): its `recording.transcribed_at` (the
  transcript decided it) or `recording.outcome_picked_at` (a person picked it with `PATCH`) is set. Until then its
  `no_answer` is only a placeholder. Every other entry counts as confirmed.
- The count starts after the latest of: the company's last **Real conversation** (an entry with anyone
  there that counts as a touch, or an email or text they sent us, as the Last connection reads it), the
  last **round's email** (below), the company's `cadence_from`, and **release day** (settings
  `no_answer_tries_from`, set to the day migration 031 runs, so the entries before the feature never
  count; with no such row nothing counts). After a saved email, a try counts only when it was logged
  after the save and is dated from the save on: a try logged before it, whatever time it carries, was
  answered by it. `needed` is settings `tries_before_email`: a BD account 1, a Maintenance account 2 (#994),
  each 1 to 5, read on every count, so a change applies at once. At a Maintenance account the tries can fall
  in different weeks, and a try counts only when the person tried is due at that moment: dated on or after
  the latest of their clock (`maintenance_clock_at` as it stood then) + 120 days, `cadence_from` + 120 days
  and the Start week. Open question (spec #988 does not decide it): a BD-category person at a Maintenance
  account has no due date, so for now their tries always count toward the account's number.
  The whole count is one walk in SQL (`bd_no_answer_walk`, migration 036) that both this count and the
  view's clock read.
- **The round's email** (#992) ends a round of tries, in three kinds (`kind`): a saved No-answer email
  (`no_answer`); a header Draft email (`POST /api/bd/contacts/{id}/gmail-draft`) saved by the email's owner
  while it is `due`, To anyone at the company (`header_draft`, kept in `no_answer_emails` like the save and
  claiming the week the same way); and an email logged as "I sent it" that is itself the try that reaches
  `needed` (`own_email`: no pop-up, nothing due; worked out from the entries, never stored, so changing or
  deleting that entry makes the email due again). Each starts the count again, fills the company's week and
  leaves the row open. At a BD account it also starts the BD hold-off (#995, under "How a batch is filled"):
  no new pick of the account until the emailed person's cadence comes round, or a Real conversation. After a saved `no_answer` or `header_draft`, the first email logged as "I sent it" To
  the person it went To, before any other try, is that email being sent: not a try. A later one is, and so
  is that first one once a Real conversation dated after the save, or a restore after its day, began a new round.
- `id` is the interaction id of the try that reached `needed`; more tries keep it. `to` (`{ "name",
  "email" }`) and `contact_id` are the person that try was to: the email goes To them.
- `owner` (UserRef or `null`) is that person's owner, and `for_me` is true only for them: only the owner
  may preview or save it, from their own Gmail. Everyone else sees the email as the owner's.
- `tries` is the count so far, `needed` the count it takes.
- `state`: `due` | `next_week` (the company already had its round's email this week and a later try
  reached the count: one per company a week, so it is due on Monday) | `saved` (this week's round's email
  is done and nothing has been counted since: in the owner's Gmail drafts, or, for `own_email`, sent by
  them; then `id` is that "I sent it" entry and `to` its person). The row stays open in every state: only Done
  takes it off This Week.
- `kind`: `null` unless `saved`, then `no_answer`, `header_draft` or `own_email` (the round's email above).
- `blocked` (#991): on a `due` email read by its **owner** (`for_me`), why it cannot be saved yet, or
  `null` when it can be. Everyone else reads `null`: it is about the owner's own Gmail connection, and
  nobody else gets a button for it. In the order a save meets them: `GMAIL_OFF` (Gmail drafts are not set up on this
  server), `NO_EMAIL` (the person tried has no email), `BAD_EMAIL` (one that is not a plain address),
  `UNCONFIRMED_EMAIL` (#1068: an Unconfirmed email, the Nightly search's, nobody has confirmed),
  `GMAIL_NOT_CONNECTED` (the owner never connected Gmail, or disconnected) and `GMAIL_ENDED` (Google
  ended the owner's connection: "Reconnect Gmail"). Always `null` on `saved` and `next_week`. Worked out
  on read, so connecting Gmail or fixing the address clears it at once. The email stays due whatever it
  says; the row picks its button from it: **Write the email** (`null`), **Add an email** (`NO_EMAIL`,
  `BAD_EMAIL`: the person's contact page with Edit details ready, `&add=email`; it never starts a search),
  **Confirm the email first** (`UNCONFIRMED_EMAIL`: the email's confirm box), **Connect Gmail**
  (`GMAIL_NOT_CONNECTED`), **Reconnect Gmail** (`GMAIL_ENDED`), or the words "Gmail drafts are not set up
  on this server yet." (`GMAIL_OFF`). The preview still writes it while the owner's Gmail is not
  connected (only the save needs Gmail); every other reason is the preview's own refusal.
- `shown` (#991): whether the pop-up for this email (this `id`) was ever shown: its preview was asked by
  its owner, which records `shown_at`. The page opens the pop-up by itself only for a `due`, `for_me`
  email that was never shown, once, for the first such row in list order; every later opening is by
  its button, and a reload does not open it again.

### Recommendation

The AI (or the fallback table) suggests; a person decides. Nothing changes on the contact until
it is confirmed.

```json
{
  "id": 72,
  "contact_id": 8,
  "interaction_id": 1074,
  "action": "Try Ray again",
  "due_date": "2026-11-09",
  "reason": "Voicemail, no live talk yet. Try again in a week.",
  "source": "fallback",
  "status": "pending",
  "created_at": "2026-11-02T14:35:00-06:00",
  "decided_at": null,
  "decided_by": null
}
```

`source`: `ai` | `fallback`. `status`: `pending` | `confirmed` (accepted as is) | `changed` (accepted
with an edited action or date) | `dismissed`. Fallback table: live call, meeting or hosted event → +105
days; voicemail or no answer → +7 days; "call me next month" / "in N weeks" in the summary → that date.

The call summary (#848, below) is the one writer of `source: "ai"` today. It writes its step
`confirmed` with `decided_by: null` (nobody decided: it went on the contact by itself because the
contact had no step ahead) or `pending` (a person's step is ahead), and it sets every other `pending`
Recommendation on the contact to `dismissed` with `decided_by: null` (only the newest suggestion
waits, and none is left under a step it just set). A person decides a pending one with `POST
/api/bd/recommendations/{id}/confirm` or `/dismiss` (below).

A `pending` Recommendation is answered as a page shows it (`interactions_service.shown_suggestion`): its
`due_date` is its own day, or **today** (Central) once that day has passed, so no page offers a day already
gone (the stored row keeps its day; `reason` is unchanged); and where the contact's `next_step` has the same
words on the same day (its own or the shown one), it is not answered at all (`null`): confirming it would
change nothing. This holds for `pending_recommendation` on `GET /api/bd/contacts/{id}` and `recommendation`
on `POST /api/bd/contacts/{id}/interactions`.

### FollowupDraft

The missed-call follow-up. Drafted, shown, edited, then sent by a person.

```json
{
  "id": 81,
  "contact_id": 8,
  "interaction_id": 1074,
  "channel": "email",
  "to": "ray.duchene@meridalefleets.example.com",
  "subject": "Shop floor at Meridale Fleet Services",
  "body": "Hi Ray,\n\nI tried you by phone on Monday about the shop floor. Is there a good time this week or next?\n\nThanks,\nTroy\nTreadwell",
  "source": "ai",
  "status": "draft"
}
```

`channel`: `email` | `sms` (`subject` is `null` for sms). `source`: `ai` | `fallback`.
`status`: `draft` | `sent` | `discarded`. `to` is the email address, or the number in E.164 for sms
(the page shows the contact's own `phone`, not `to`). The wording names the attempt by its own
date, never "today" for an older call: `BDCore.whenPhrase` gives "today", "yesterday", "on Monday"
(within the past week) or "on Jun 25".

### PotentialContact

One person on **Potential BD Contacts** (#1024, spec #1022; this replaced BD's per-project "Candidate"):
someone the tool sent a proposal to, on the Direct or the GC pipeline, found by their email address.
`email` is the key: trimmed and lower-cased. It is sent in a request body, never in a path or a query
string.

```json
{
  "email": "mia.thornton@switchgrass.example.com",
  "name": "Mia Thornton",
  "company": null,
  "company_source": "none",
  "company_note": null,
  "phone": "816-555-0182",
  "state": "to_review",
  "added_by": null,
  "set_aside_by": null,
  "decided_at": null,
  "contact": null,
  "archived_account": null,
  "archived_contact": null,
  "account_kind": null,
  "account_name": null,
  "added_as": null,
  "proposals": [
    { "project_id": "8a4b2c1d-5e6f-4a7b-8c9d-0e1f2a3b4c5d", "project_name": "Warehouse 2 Sealer", "scope_name": "Office", "pipeline": "direct", "bid": 42800.0, "sent_at": "2026-10-16T09:30:00-05:00", "outcome": "Won" },
    { "project_id": "0f1e2d3c-4b5a-4968-8776-655443322110", "project_name": "Shop Floor", "scope_name": null, "pipeline": "gc", "bid": 18450.0, "sent_at": "2026-09-02T10:00:00-05:00", "outcome": "Lost" }
  ]
}
```

- `name`, `phone`: as typed on the card (#1026, `POST /api/bd/review/candidates/edit`), else from the
  newest proposal that has one (only a project's own contact has a phone; a recipient who is not gets
  `null`, never a guess from the address).
- `proposals`: every proposal sent to this person inside the window, newest first: the project, the
  scope's name when the project has several scopes (else `null`), `pipeline` (`direct` | `gc`), the
  Bid, `sent_at` (the latest send) and `outcome` (`Won` | `Lost` | `Waiting`, as the board reads it).
- `state`: `to_review` | `added` | `not_a_bd_contact` (on the project drawer's list only, #1031, also
  `in_bd` and `not_a_person`: see "The project drawer's list" under Potential BD Contacts), from the person's row in
  `bd.potential_contacts`
  (migration 023, #1026): `to_review` with no row or a correction only; `added` once Add to BD made
  their BD contact (#1027, or the old per-project review's add, which 023 copied in by email);
  `not_a_bd_contact` once somebody pressed Not a BD contact (#1028, or the old review's ignore, which 023
  copied in), until Move back. `decided_at` is when a decided person was decided (else `null`); on an
  `added` person `added_by` (a UserRef, or `null` when the old review did not record who) and `contact`
  (the BD contact Add made, `{ "id", "name" }`: the page links it); on a `not_a_bd_contact` person
  `set_aside_by` (a UserRef, or `null` when the old review did not record who); `null` otherwise. Deleting an
  `added` person's BD contact for good (the contact, or its whole account) deletes their review row too,
  typed corrections and snapshot included, so nothing leads back to them: they read as never decided,
  `to_review` with those three `null` (spec decision 14).
- An `added` card's `company` and `company_source` are the ones it was added with (its snapshot's), and
  its `company_note` is `null`: their own new contact would otherwise make the next load say
  "<Account> is already in BD".
- An `added` person is listed whatever BD holds (their own BD contact matches them), in the window or
  not: when the provider has no proposal for them (out of the window, or `offline`) their card is read
  from the snapshot their add saved: the name, the company and its `company_source` and the newest five
  proposals as they were, `phone` only as typed, `company_note` `null`. A snapshot 023 copied from the
  old review saved no source (`none`) and dates its proposals by day: their `sent_at` is that day's
  start in Central, their `outcome` `null`.
- A `not_a_bd_contact` person (#1028) stays on Not added whatever is sent to them later: in the window
  their card shows their proposals live (a new one too), otherwise (or with the provider `offline`) the
  snapshot the set-aside saved, read as an `added` snapshot is. Unlike an `added` person they are matched
  against BD like anyone: one who becomes a BD contact another way is not listed at all. Shown from their
  proposals, that is their email, a phone on their proposals or the phone typed on their card; shown from
  their snapshot, only their email or the typed phone, since a snapshot keeps no phone.
- `company` and `company_source` (#1025): the first that applies. `typed`: the company typed on the card
  (#1026), whatever the email says, free mail too, shown as typed (`company_note` still looks it up).
  `intake` (#1030): the project's Company box (the intake's optional Company, `contact_company`, which
  the Lead Inbox fills from the bid platform's company and the AI autofill only when the notes name the
  company outright), for the draft's own contact (free mail too) and any other recipient of that proposal
  at the same email domain as the contact when it is no free mail domain, whether or not the contact was
  a recipient; nobody else, and never a
  recipient at another domain. Of a person's proposals, the newest whose box describes them. Shown as
  typed on the intake; `company_note` looks it up as it does a typed company. A blank box is no box.
  `bd`: the BD account
  whose people use the person's email domain (an Unconfirmed email never counts, #1070; any category, an Archived account too, a merged-away account
  leading to the one it was merged into; two accounts on one domain, the one with more people there,
  then the older); also `bd` when the name made from the email domain is a BD account's name (as
  `company_note` reads it), and then `company` is that account's name as BD spells it ("Switch Grass
  Co.", not "Switchgrass"), so adding the person by that name joins the account and never makes a second
  one. `email`: a name made from the email domain, best effort ("Acme Builders" from acmebuilders.com),
  that is no BD account's. `none`: `null`, for the person to type. A free mail domain (gmail.com,
  yahoo.com, outlook.com, hotmail.com, live.com, icloud.com, aol.com, msn.com, comcast.net, att.net,
  sbcglobal.net, the other big providers and the Kansas and Missouri internet providers, any address
  under one of them such as mo.rr.com, and the big providers abroad such as gmail.co.uk) never guesses,
  and a project's name is never the company, not even a Direct job's.
- `company_note`: `"<Account> is already in BD"` when the company, cleaned the way Likely duplicate
  accounts cleans names, is a BD account's name, a merged-away account's (naming the account it was
  merged into) or a name a merge renamed away from; else `null`. It names the account as BD has it now.
  `"<Account> is archived in BD"` when that account is an Archived account (#1029, spec decision 1).
- `archived_account` (#1029, spec decision 1; GLOSSARY.md "Archived account"): on a `to_review` or
  `not_a_bd_contact` card whose company is an Archived account, `{ "id", "name", "owner" }` (`owner` the
  account's owner as a UserRef, worked out from everyone there as Restore checks it, or `null` when nobody
  owns it); else `null`. Two people get it: a person who is a BD contact at an Archived account (every BD
  contact they match is at one; a match at a live account makes them in BD, not listed), whose `company`
  is then that account (`company_source` `bd`) whatever was typed; and a new person whose company (typed,
  the Company box, or the email's domain) is an Archived account. Neither can be added: the page shows
  "Restore <Company> first" in place of Add to BD, a link to the Contacts page's Archived tab
  (`/bd/contacts.html?tab=archived&company=<id>`) for the account's owner and BD admins, the note alone
  for everyone else. The card follows the account on every load: once it is restored the BD contact is in
  BD again (off the list) and the new person can be added.
- `archived_contact` (#1029): with `archived_account`, the BD contact the person is at that account
  (`{ "id", "name" }`), by the same rule as in BD (email, then a phone; the lowest id); `null` for a new
  person. Such a card never gets Add to BD, whatever company is typed; it keeps Edit and Not a BD contact
  (spec decision 1 replaces Add only), so anyone with review_potential can still clear it.
- `account_kind` (#1091, spec #1089): on a `to_review` or `not_a_bd_contact` card whose `company_note`
  says `"<Account> is already in BD"`, that account's kind: `"bd"` when anyone there is on the Contacts
  page's BD tab (category `bd`), else `"maintenance"` (a Maintenance account: everyone there is on the
  Maintenance tab). `null` when the company is not in BD, for an Archived account (`archived_account`
  instead), for an account with nobody at it (it is on no tab), and on an `added` card. The page then
  offers one **Add to <Company>** with a note naming the kind ("BD account" or "Maintenance account")
  instead of Add to BD and Add as maintenance: the person joins the account as it is.
- `account_name` (#1091): with `company_note`'s `"<Account> is already in BD"`, that live account's own
  name (`null` otherwise, and on an `added` card), so the one button reads **Add to <Account>**, the
  account the person joins, even when the typed or intake company is spelled another way ("Switch Grass
  Co." joining "Switchgrass").
- `added_as` (#1091): on an `added` card, what Add made the person: `"bd"` or `"maintenance"` (the
  Added card says "Added to BD by <name>" or "Added as maintenance by <name>"), from the snapshot the add
  saved, so it reads the same with the provider `offline`. An add made before #1091 (and 023's copies of
  the old review) saved no kind and reads `"bd"`: every add was a BD add then. `null` on every other card.

### Analytics

Will's metric list, for a date range and optionally one owner.

```json
{
  "from": "2026-01-01",
  "to": "2026-11-04",
  "owner": null,
  "weekly_tasks": {
    "done": 20,
    "total": 30,
    "weeks": [
      { "week_start": "2026-10-19", "done": 9, "total": 10 },
      { "week_start": "2026-10-26", "done": 7, "total": 10 },
      { "week_start": "2026-11-02", "done": 4, "total": 10 }
    ]
  },
  "live_conversations": 61,
  "call_attempts": 52,
  "live_conversation_rate": 0.77,
  "interactions_vs_target": { "completed": 61, "required_to_date": 127.4, "target_total": 151 },
  "contacts_total": 37,
  "contacts_meeting_cadence": 14,
  "contacts_behind_cadence": 15,
  "contacts_never_reached": 8,
  "contacts_needing_confirmation": 8,
  "new_contacts_added": 1,
  "contacts_added_from_quotes": 1,
  "calls": 52,
  "emails": 4,
  "texts": 1,
  "meetings": 21,
  "meetings_generated": 2,
  "quotes_from_bd": { "count": 4, "total": 138400.0 },
  "revenue_from_bd": { "won_count": 1, "total": 31175.0 }
}
```

| Metric | Definition |
|---|---|
| `weekly_tasks` | The **live Friday batch's rows** (the latest of each salesperson and week, its maintenance rows included since #859; the same "did I do my 10?" as This Week's headline; Give me another work shows in the activity counts): `done`/`total` summed over every week that overlaps the range, plus one row per such week. A range with no weekly list gives `0`/`0` and `weeks: []`. |
| `live_conversations` | Touches in the range (calls answered or meeting set + meetings + hosted). |
| `call_attempts` | Calls and voicemails in the range, any outcome. |
| `live_conversation_rate` | Calls answered or meeting set ÷ `call_attempts` (0–1, two decimals). |
| `interactions_vs_target` | Same shape as `pace`'s `completed` / `required_to_date` / `target_total`, for the range's year. Analytics does not show the pace's `start`, `annual_target` or `state` (#941 checked: only `GET /api/bd/week` builds them, on `pace`). Not built yet; when it is, it must follow #1013's count (companies marked Done), not touches. |
| `contacts_meeting_cadence` | `cadence_status` `on_track` or `complete`, today. |
| `contacts_behind_cadence` / `contacts_never_reached` | `behind` / `never`, today. |
| `contacts_needing_confirmation` | `confirmed = false`, today. |
| `new_contacts_added` / `contacts_added_from_quotes` | Contacts created in the range / of those, `source = proposal_tool`. |
| `calls`, `emails`, `texts`, `meetings` | Counts by kind (`calls` includes voicemails; `meetings` includes hosted). |
| `meetings_generated` | Calls with `outcome = meeting_set`. |
| `quotes_from_bd` | Proposal-tool quotes dated in the range to contacts on the BD list (and of `owner`, when given): count, sum of totals. |
| `revenue_from_bd` | Of those, won jobs (count, sum of `total`). |

### Settings

```json
{
  "bd_cadence": "quarterly",
  "default_frequency": { "maintenance": 3 },
  "maintenance_touch_days": 120,
  "weekly": { "new_count": 5, "followup_count": 5, "run_day": "friday", "run_hour": 16, "enabled": true },
  "weekly_meeting_goal": 5,
  "tries_before_email": { "bd": 1, "maintenance": 2 },
  "lead_sources": ["Current Account", "DSBC Sales", "Website Lead", "Other/Misc", "Proposal"],
  "industries": ["Manufacturing", "Other", "Food Processing", "GC", "Life Science", "Restaurant", "Education", "Warehouse", "Retail", "Healthcare"],
  "stages": ["Meeting Set", "Met", "Proposal", "Won"],
  "account_types": ["Utility", "Manufacturing", "Pharma", "GC"],
  "interaction_kinds": ["call", "voicemail", "meeting", "email", "sms", "note", "hosted"],
  "touch_kinds": ["call (answered or meeting set)", "meeting", "hosted"],
  "call_outcomes": ["answered", "voicemail", "no_answer", "meeting_set"],
  "ai_enabled": false,
  "timezone": "America/Chicago"
}
```

`bd_cadence` is how often every BD contact is followed up unless it has an active override:
`weekly` (52 a year), `monthly` (12) or `quarterly` (4, the default). Changing it moves every BD
contact at once (their `frequency_per_year`, `next_due_date` and `cadence_status` follow). There is
no `default_frequency.bd`: a stored one is dropped. `default_frequency.maintenance` is the number a
new maintenance contact starts with.

Every lead source is an ordinary choice an admin may remove, DSBC Sales and Website Lead included.
The retired `non_dsbc_website_min` and `system_lead_sources` keys (the "not from DSBC or website"
meeting goal, removed 2026-12-08) are no longer settings: a row an older build stored is ignored and
never served. `weekly.new_count + weekly.followup_count` is always 10.

`weekly.run_day` / `run_hour` / `enabled` drive the server's Friday worker: once the run moment of
the current Central week has passed (Friday 16:00 by default) it builds next week's batch for every
active salesperson who has none yet, and catches up on Saturday or Sunday if it was down; from
Monday a missed week is built by an admin (the admin's weekly-run route, with that Monday). The
worker runs only where the server's `BD_WEEKLY_ENABLED` is on (off unless set). `run_day` is
`friday`, `saturday` or `sunday` only: the run builds NEXT week's list and closes this week's open
tasks, so an earlier day would snooze the list while it is still being worked. Each salesperson's
batch is built and committed on its own: one that fails is logged and tried again on the next
tick, and never costs the others their list.

### Import

One workbook (or `.csv`) import, a dry run or a real one, as the import routes return it:

```json
{
  "ok": true,
  "import": {
    "id": 4,
    "file_name": "BD workbook.xlsx",
    "dry_run": true,
    "started_at": "2026-11-04T11:00:00-06:00",
    "by": { "id": 4, "name": "Hanz" },
    "rows_read": 36,
    "created": 0,
    "updated": 2,
    "skipped": 34,
    "possible_duplicates": 1,
    "errors": [{ "sheet": "Business Development Accounts", "row": 41, "message": "No company name." }]
  }
}
```

### UnmatchedCall

A call or text whose number matched no contact, as the unmatched-calls list returns it. A call the
Call recorder sent (#846) also says who recorded it (`user`) and how it went by the recorder's rule
(`outcome`); a phone-system call has `null` for both. `transcript_preview` is the first 200 characters
of its transcript, or `null`.

```json
{ "ok": true, "items": [{ "id": 61, "provider": "quo", "external_id": "AC990011", "direction": "in", "from_e164": "+19135550199", "occurred_at": "2026-11-03T16:42:00-06:00", "duration_s": 95, "summary": "Caller asked about a quote for a shop floor.", "status": "open", "user": null, "outcome": null, "transcript_preview": null }, { "id": 62, "provider": "treadwell-recorder", "external_id": "1:PC1-2026-11-04-0009", "direction": "out", "from_e164": "+19135550101", "occurred_at": "2026-11-04T10:12:00-06:00", "duration_s": 72, "summary": null, "status": "open", "user": { "id": 1, "name": "Avery Quill" }, "outcome": "voicemail", "transcript_preview": "Them: You've reached Dana. Leave a message after the tone.\nAvery: Hi Dana, Avery at Treadwell." }], "total": 2 }
```

## Routes

Every BD route, one heading each, in the one form the tests read:

    #### `METHOD /api/bd/path` (who)

`who` names the BD roles the route lets in (`any BD role`, or roles such as `salesperson, assistant`;
BD admins and super admins pass every role check), `whoever logged it` for the one route an entry's
author owns, `public` for the telephony webhook, or `recorder key` for the Call recorder's two routes.
Words after a `;` qualify the door ("an assistant logs notes only") and may let a role in for part of
the route ("a manager the cadence only"). A route that answers 503 says `not built yet`. A new BD
route gets its heading here and its line in `backend/tests/_bd_routes.py` in the same change.

Every route below answers 503 `"The BD CRM is not turned on."` while `BD_ENABLED` is off, before any
other check. Every route but the telephony webhook and the Call recorder's two routes (a recorder key
instead) needs the proposal tool's sign-in (401, the tool's shape) and an active BD login (403 `"You
don't have a BD role. Ask a BD admin to add you."`, or `"Your BD login is turned off. ..."`). A
proposal-tool admin has no BD role unless BD's people table gives them one. A database behind the code answers 503 `"The BD CRM's database is not up to date. ..."`.
Any other path under `/api/bd/` is 404 `not_found`, or 400 `"<METHOD> is not allowed on <path>."` when a
BD route serves that path with another method.

#### `GET /api/bd/me` (any BD role)

```json
{
  "ok": true,
  "user": { "id": 1, "name": "Avery Quill", "email": "avery.quill@example.com", "role": "salesperson", "active": true, "last_seen_at": "2026-11-04T08:12:00-06:00" },
  "can": { "send": true, "analytics": false, "admin": false, "admin_area": false, "import": true, "run_batch": false, "week": true, "pick_owner": false,
           "add_contact": true, "edit_contact": true, "clear_duplicate": false, "cadence": true, "manage_entries": false,
           "manage_admins": false, "move_company": true, "merge_companies": false, "delete_contact": true, "set_primary": true, "delete_company": true,
           "review_potential": true, "archive_company": true },
  "today": "2026-11-04",
  "timezone": "America/Chicago"
}
```

`can` per BD role:

| Role | send | analytics | admin | admin_area | import | run_batch | week | pick_owner | add_contact | edit_contact | clear_duplicate | cadence | manage_entries | manage_admins | move_company | merge_companies | delete_contact | set_primary | delete_company | review_potential | archive_company |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| salesperson | yes | | | | yes | | yes | | yes | yes | | yes | | | yes | | yes | yes | yes | yes | yes |
| assistant | | | | yes | yes | | | | yes | yes | yes | yes | | | | yes | | | | yes | |
| manager | | yes | | | | | yes | yes | | | | yes | | | yes | | | | | | |
| admin | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | | yes | yes | yes | yes | yes | yes | yes |
| super_admin | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes | yes |

`pick_owner`: may look at any salesperson's week (`GET /api/bd/week?owner=`); This Week shows the
"Whose week?" picker. A salesperson sees only their own week. This Week and the contact page show
this week's priority score to a person with `pick_owner`.

The contact page and Add contact (#808) read these five; each is what one route's check lets in, so a
page never offers what the server would refuse (tests/test_bd_contact_page_roles.py checks each key
against its route, person by person):

- `add_contact`: `POST /api/bd/contacts`. The sidebar's Add contact section and the contact page's
  "Add someone".
- `edit_contact`: `PATCH /api/bd/contacts/{id}` with any field, confirm, a note, "Not the right
  person". The contact page's Edit details, the note box and the "Still the right person?" switch. It is also the key for an Unconfirmed email or phone's **Confirmed** and **Wrong, remove**
  (`POST .../found-details/{detail_id}/confirm-value` and `/remove-value`: salesperson, assistant and
  admins), in the confirm box on the contact page (#1066) and, since #1067, on the Contacts page's
  person rows (its company view too) and This Week's 10. Without it (a BD manager) the box opens with
  the words and the page link and no buttons, and so does everyone on the Archived tab (#1017).
- `archive_company` (#1017): `POST /api/bd/contacts/accounts/{id}/archive`, with the owner rule: an
  admin (`admin`) archives or restores any account, a salesperson only an account they own (the
  account's owner, `contacts_service.account_owners`). The contact page's **Archive company** and the
  notice's **Restore**, and the Archived tab's **Restore**, exactly when both hold.
- `clear_duplicate`: `PATCH {"duplicate_of": null}`. Only "Not a duplicate" on the contact page; Add
  contact clears the flag it just made only for this person.
- `cadence`: how often to follow up (a manager's only edit). A person with `cadence` and no
  `edit_contact` (the manager) gets the cadence sheet alone.
- `manage_entries`: `DELETE /api/bd/interactions/{id}`, and `PATCH` of an entry somebody else logged (and, by
  the same rule, Accept and Redo summary on a Recorded call somebody else logged, #1096, #1098).
  Each logged entry's Delete, and its Edit when it is not this person's own.
- `delete_contact`: `DELETE /api/bd/contacts/{id}` (#853), with the owner rule: an admin (`admin`)
  deletes any contact, anyone else only a contact they own (`owner.id` is `user.id`). The Contacts page
  shows the trash icon beside a person's name, and the contact page shows **Delete for good** next to
  Archive, exactly when both hold (tests/test_bd_contact_delete.py checks the rule against the route,
  person by person).

BD's Admin page (#809) reads `admin` (People, the Weekly call list, goals, Dropdown choices, the phone
status), `admin_area` (the page itself, BD's page gate, and the unmatched calls), `import` (Spreadsheet
imports: the import and past imports, for whoever the page opens for), `merge_companies` (the Duplicate
companies section, below) and
one more (tests/test_bd_admin_roles.py checks each key against its route, person by person). The sidebar's Admin section is `admin`'s alone, as BD's rail had it;
the assistant opens the page from the Contacts page's "Attach to a contact" links (#810):

- `manage_admins`: `POST /api/bd/admin/users` with an admin role, and `PATCH /api/bd/admin/users/{id}`
  of an admin's login or to an admin role (Q29, the super admin alone). The People table offers the
  admin roles, and unlocks an admin's row, only to this person; a plain admin's locked row says why.
- `merge_companies`: the Duplicate companies section (#811, on Admin since 2026-12-02): the likely duplicate
  BD accounts with Merge and Not the same, and Recently merged with an Undo merge each, from
  `GET /api/bd/contacts/accounts/duplicates` and the three routes after it ("Likely duplicate BD
  accounts", below). The page asks for the pairs only for this person; its count is the pairs. Q21,
  Q36: the assistant, the BD admin, the super admin (tests/test_bd_account_merge_roles.py checks it
  against the merge route, person by person).

The Contacts page (#810) reads `import` (Import: the workbook import, BD's practice run first),
`add_contact` (Add contact, and "Add someone here" in an opened account), `admin_area` (To tidy this
Friday with the unknown calls, and "Past imports" in the Import menu, a link to the Admin page, which
opens for exactly these people), `week` without `pick_owner` (a salesperson working their own list:
BD's chips and sorts for them, with no "Last connection" sort) and one more
(tests/test_bd_accounts_roles.py checks it against its route, person by person):

- `move_company`: `POST /api/bd/contacts/accounts/{id}/move` and undoing your own move (Q5: salesperson,
  manager, admins; never the assistant). A company row's "..." menu offers **Make maintenance account**
  or **Move back to BD** only to this person.
- `set_primary`: marking a **Primary contact** (#1015, `PUT` / `DELETE /api/bd/contacts/{id}/primary`:
  salesperson and admins; it was `star_account` until #1015). It opens the primary star on This Week's
  person rows and Next up, Contacts' person rows and the contact page, to a BD admin or the contact's
  `owner` (`BD.mayMarkPrimary`: owning the account is not enough); anyone else sees a plain filled star
  on a Primary contact. The star sits left of the person's avatar and name, and a Primary contact's line
  is gold.

This Week (#904) reads `delete_contact` and one more, with the same owner rules as the routes:

- `delete_contact`: the trash icon beside each person on an opened row (and under Next up's "Also at"),
  exactly as on the Contacts page (`BD.mayDeleteContact`: a BD admin, or the person's `owner`).
- `delete_company`: `DELETE /api/bd/contacts/accounts/{id}` (#904: salesperson and admins). A row's
  "..." menu (and Next up's) ends with **Delete <account>...**, in red, for a person with this key who
  is a BD admin or the row's `account_owner` (`BD.mayDeleteCompany`), so it is there exactly when the
  route would delete (tests/test_bd_company_delete.py checks it against the route, person by person). On
  a phone, where a row has no "..." button, an opened row's foot carries the same button.

Since 2026-12-02 (Hanz) the Contacts page reads neither `clear_duplicate` nor `merge_companies`.

Potential BD Contacts (#1026, spec #1022) reads one key; every BD role reads the page itself:

- `review_potential`: the page's buttons, so a manager (who reads all three tabs) sees none. Today the
  To review card's **Edit** (`POST /api/bd/review/candidates/edit`) and **Add to BD**
  (`POST /api/bd/review/candidates/add`, #1027), both salesperson, assistant, admins, and **Add as
  maintenance** beside it (the same route with `as_maintenance: true`, #1091) for a company not in BD
  yet; for a company already in BD (`account_kind`) the two are one **Add to <Company>** with a note
  naming the account's kind ("BD account" or "Maintenance account"). An admin's and an
  assistant's card also shows the owner picker (Add to BD's `owner_id`, whichever button is pressed); a
  salesperson's never does (they own what they add). The picker starts on the first active salesperson by lowest id for an admin and an
  assistant alike (#1090); an admin's also lists "Me (<name>)" first. A To review card's **Not a BD contact**
  (`POST /api/bd/review/candidates/set-aside`) and a Not added card's **Move back**
  (`POST /api/bd/review/candidates/move-back`) read it too (#1028), and so does the project drawer's
  **Add to BD** (#1031): the head action on a sent, non-Test project's drawer on Direct Projects and GC
  Projects shows only to a person with this key, so never to a BD manager (decided 13) or to a tool user
  with no BD login. Its pop-up calls the same routes as the page. Each project box on To review has **Add
  all to BD** and **Add all as maintenance** (`POST /api/bd/review/candidates/add-all`, #1094) when someone
  in it may be added, with one Owner picker for the box on an admin's and an assistant's page (starting on
  the first active salesperson, as a card's does) and none on a salesperson's.

The page is grouped by project (#1092, spec #1089), in the browser over the one list answer: a box per
proposal (`project_id`) with the cards of the people it went to under it, so a person on two proposals has
a card under each box. Every button above acts on the person (their email), so it changes their card
under every box, and an owner pick is the same in every box. No route or role changes.

#### `GET /api/bd/settings` (any BD role)

`{ "ok": true, "settings": Settings }`.

#### `GET /api/bd/users` (any BD role)

The active BD logins, compact, for owner pickers: `{ "ok": true, "items": [{ "id", "name", "role" }], "total": N }`,
paged by `limit` / `offset`.

### This Week (#807)

The week, the task buttons and "Give me another". BD admins and super admins pass every role check
below. Every date is Central.

#### `GET /api/bd/week` (salesperson, manager)

`{ "ok": true, "week": WeekView }`. Query: `owner` (a salesperson's id; default: the caller when they
are a salesperson, else the first active salesperson) and `week_start` (a Monday, `YYYY-MM-DD`;
default: this week). It never builds anything: a week with no batch is the empty WeekView. Checks in
this order: an `owner` that is no user is 404 `"That user does not exist."`, one who is not a
salesperson 404 `"<name> has no weekly list. Only salespeople do."`; an assistant is 403
`"The weekly list is the salesperson's."`; a salesperson asking for someone else's week is 403
`"You can see only your own week."`; a `week_start` that is not a Monday is 400 (`fields.week_start`).
The answer's `calls_to_check` (#1099) lists the owner's Recorded calls still waiting for their check, any week:
This Week's Calls to check, with Accept (`POST /api/bd/interactions/{id}/accept`) and the check box in place.

#### `POST /api/bd/week/ten-more` (salesperson)

**Give me another** (#1016; the path keeps the old button's name). Body `{ "owner"? }`. Each call adds
**one** BD company, the next by the ranking (by score, ties in the week's random order; one task; never a
`maintenance` task, #859), to the week's one `ten_more` batch, made on the first call of the week (a
week from before #1016 that holds several uses the latest). Ten calls on one day add the ten companies,
in the order, that one call added before #1016. It leaves out any company with someone on this week's
lists in any state or still open on a later week's list, and any company where anyone was tried in the
last 3 days, and any BD account held off after its round's email (#995, the hold-off above). Once next
week's Friday batch is built, any company on next week's list in any state is left out too, and the new row goes straight to the top of that batch as a carried row (#1012). It never
changes `done_count`/`total`. Answers `{ "ok": true, "week": WeekView, "task_id": int }`: the week it was
built in, and the id of the task this call added (the page names that company, even when another call,
say from the same person's phone, added a row it has not drawn yet). A
salesperson asks on their own list only (403 `"You can ask for more only on your own list."`); nobody
left is 409 `"Everyone on your list is already covered this week."`.

#### `POST /api/bd/tasks/{id}/done` (salesperson, own list)

#### `POST /api/bd/tasks/{id}/snooze` (salesperson, own list)

#### `POST /api/bd/tasks/{id}/reopen` (salesperson, own list)

For all three: the task is looked up first (404 `"That task does not exist."`), then the role (403),
then the list (403 `"That task is on someone else's list."`). Each acts on the task's **whole company
row** (WeekRow, #828): done marks every task of the row done, snooze takes every open one off, reopen
opens them all, and the state checks read the row's `status`. **Only Done closes a row** (#1011): these
work on any row of the asker's week, a maintenance row included while its people are still due (the
old 409 for a due maintenance row is gone; Done logs nothing, so they stay due). Done stores who
pressed it (`done_by`, the salesperson or the BD admin acting on the week) with `done_at` on every task
of the row; reopen (Undo) clears both. `snooze` is **Custom cadence** (#1107, spec #1106; it replaced
"Not this week", see below). Done twice is 409 `"That task is already done."`; only an
open row can be skipped; reopening an open row is 409 `"That task is already open."`. The list is never
refilled. A `carried` row (#1012) is the exception: see Task `status` for Done and Undo on it
between the Friday build and Monday, and the 409s `"This row moved to next week."` /
`"This row moved to this week."`. On a row whose company is an Archived account (#1017) all three are
409 `"Restore <Company> first."` and change nothing. Each answers with the task named in the path:

- done: `{ "ok": true, "task": { "id", "batch_id", "status": "done", "done_at", "done_by_name" }, "done_count", "total" }`
- snooze: `{ "ok": true, "task": { "id", "status": "snoozed", "snoozed_until", "custom_cadence": true }, "return_week", "done_count", "total" }`
- reopen: `{ "ok": true, "task": { "id", "status": "open", "done_at": null, "snoozed_until": null, "done_by_name": null, "custom_cadence": false } }`;
  `status` is `"carried"` when the reopen carried the row to next week's batch (#1012).

**Custom cadence (`snooze`, #1107; GLOSSARY.md "Custom cadence", "Return week").** Body
`{ "return_week": "1_week" | "2_weeks" | "1_month" | "3_months" | "YYYY-MM-DD" }`, worked out on the server
in Central: `1_week` and `2_weeks` are the Mondays one and two weeks after the task's week; `1_month` and
`3_months` are today plus that many months (the same day, or the month's last day), kept as its week's
Monday; a picked day is kept as its week's Monday. Any other value, or none, is 400 with
`fields.return_week` `"Pick when it comes back: 1 week, 2 weeks, 1 month, 3 months or a date."`; a picked
day in the task's week or earlier is 400 `"Pick a day after this row's week."`; one more than a year after
today is 400 `"Pick a day within a year from today."` (a guard against a typo). The old `reason` is
ignored. The body is checked after the list and before the archive and the state, as before. It takes the
whole row off: every open task becomes `snoozed` until the return week's Monday with `custom_cadence` true
and no `snooze_reason`, and the company's **return week** on the row owner's list is set (one per company
and list owner, `bd.return_weeks`; set again it changes, with no early week, and keeps the one it replaced
for Undo). It is not Done: `done_count`,
`total` and the pace read as after any take-off. It logs a history line on the task's person
(`return_week_set`, or `return_week_changed` when one was set; detail "Custom cadence: back on This Week the
week of <day>"). When the return week's Friday batch is already built, the company's row goes on it at
once (after what is there; a return row, below) unless the company is on that week's lists already in
any state, and the return week is cleared; when nobody there is on the owner's list now, it is dropped with
a history line (`return_week_dropped`, by nobody), as the Friday batch does. Undo (`reopen`) of a Custom
cadence row puts back the return week that choice replaced, as it was (its early week too; a history line
`return_week_changed`, and its row at once when that week's Friday batch is already built), or clears the
company's return week on that list when it replaced none (`return_week_cleared`), and otherwise works
exactly as before, including the carry after the Friday batch and the `"This row can't move to next
week..."` 409. Archiving the company clears its return weeks, and a task Custom cadence took off on this
week's list or a later one becomes the archive's (`closed_by_archive` true, `custom_cadence` false: the row
reads "Archived", and Restore opens it with the rest).

**The return week's Friday batch** (`backend/bd/weekly.py` RETURN WEEKS): after the carry-over and before
it picks, the build adds one row for each company on the owner's list whose return week is the week being
built (or an earlier one a missed build left behind) and that is not on that week's live lists in any
state, right after the carried rows. It comes whatever the score, the 3-day rest or a maintenance
follow-up not being due say; it counts toward the ten like a carried row (the picks fill only what is
left; a maintenance one uses one of the 3 maintenance places), and every one comes even past ten. It leads
with the best-ranked Primary contact, else the best-ranked person; a company with due maintenance people
is a maintenance row of all of them, one whose people are maintenance and none due leads with one of them.
Its first reason is `You chose this week`. Its tasks are marked return rows (`tasks.return_row`), so a
forced re-run moves an open one to the new batch as it moves carried copies. Every return week of that
week is then deleted; a company archived or merged away, or with nobody left on the owner's list, gets no
row and a history line (`return_week_dropped`, by nobody). **Until the return week** the Friday batch and
Give me another leave the company out of that owner's picks, whatever its score or anyone's next step. The
company's return week wins (Hanz, 2026-12-28, spec #1106's open question): a next step or promised call a
person saves after the date (the contact edit `PATCH /api/bd/contacts/{id}`, a confirmed suggestion, or a
Recorded call's held step taken on Accept) is saved as usual but does not bring the company back early.
`return_weeks.early_from` and `old_steps` are left from the earlier rule and are no longer read. Another
salesperson's list is never touched.

#### `POST /api/bd/tasks/{id}/not-right-person` (salesperson, assistant; any list)

Body `{ "note"?, "contact_id"? }` (note: text, 2000 characters at most). The role is checked before
the task is looked up. `contact_id` names the person on the task's company row (WeekRow `people`; any
one else is 400 with `fields.contact_id` `"Pick someone on this row."`); without it, the task's own
person. That person becomes unconfirmed (the note is added to their notes, an `unconfirmed` event is
logged with the task id). The row **never closes here** (#1011): it stays open even when nobody on it
can be called any more (a phone number, and not marked not the right person on this row), and
`nobody_left` says so, so the page can say nobody is left to call; RJ marks it Done himself. "N of 10
done" does not move: `{ "ok": true, "task": { "id", "status", "done_at" }, "contact": { "id",
"confirmed": false, "notes" }, "nobody_left": bool }`, `task` being the task in the path.

#### `POST /api/bd/admin/weekly/run` (admin)

"Run Friday batch now". Body `{ "owner"?, "week_start"?, "force"? }`: one salesperson's Friday batch
for next week, or for `week_start` when it is this Monday or next Monday (400 otherwise). The same
build as the Friday worker (the carry-over first, #1012). A week that already has a Friday batch is 409
`"A Friday batch already exists for <name> that week."` unless `force`. Answers
`{ "ok": true, "batches": [TaskBatch], "tasks_created": N }`.

### Interactions (#807)

#### `GET /api/bd/contacts/{id}/interactions` (any BD role)

The contact's timeline, newest first: `{ "ok": true, "items": [{ "type": "interaction", "at",
"interaction": Interaction } | { "type": "event", "at", "event": { "action", "contact", "by": UserRef|null,
"detail" } }] }`. An event's `contact` is its person, the same `{ "id", "name", "company": { "id", "name" } }`
an Interaction carries in `contact` (#1174).

**Company history** (#1176): the interactions are every one recorded at the contact's company family (the
company plus every Merged account merged into it, directly or through another), with anyone there, BD and
maintenance people alike, plus the contact's own whatever company they are recorded at (a previous company, or
none after a company delete). Events are the contact's own only. Each Interaction's `contact` says whose it is,
and its `company` is that person's current company as everywhere else: the recorded company is never sent, it
only chooses which entries come back. A page that wants one person's entries filters on `contact.id`.

A workbook contact with no logged `created` event gets one at its `created_at`. An `email_drafted` event is a follow-up email saved in the person's Gmail drafts ("Gmail
follow-up drafts", below): a quiet line, never a touch. An `email_found` or `phone_found` event (#999) is
a Find email found detail a person used ("Email found on the web" / "Phone found on the web"): its
`detail` is the email or phone written onto the contact, `by` who pressed Use, and the event also carries
`source_url` (the page it came from, or `null`) and `found` (`true` when it was written on that page,
`false` for a guess). A `contact_made_primary` / `contact_primary_removed` event (#1015) is "Made a
primary contact" / "No longer a primary contact", `by` who did it (a company change that cleared it
included). The Custom cadence lines (#1107) are `return_week_set` / `return_week_changed` (`detail`
"Custom cadence: back on This Week the week of <day>", `by` who chose it), `return_week_cleared` (Undo, or Clear on
the contact page or the Contacts list, #1108: "Return week of <day> cleared", `by` who; Undo that puts back the
replaced one is a `return_week_changed`) and `return_week_dropped` (`by` null: the Friday batch could not give the
company its row, "Return week of <day> dropped: <why>"), on the person it was chosen on. The old person star's `contact_starred` / `contact_unstarred` rows are never on the timeline.
A line about an Apollo result (#1148) also carries `provider` `"apollo"` (its `source_url` is the Apollo person record, and the page reads "From Apollo"); a Claude result's line has no `provider`.
The Unconfirmed value lines (#1066) carry `source_url` and `found` the same way, and `detail` is the email
or phone: `email_search_filled` / `phone_search_filled` ("Email found by search, not confirmed", `by` null:
the Nightly search, #1069), `email_checked` / `phone_checked` ("<name> confirmed the email", a person
pressed Confirmed) and `email_wrong` / `phone_wrong` ("<name> removed the email: wrong", a person pressed
Wrong, remove). None of them is `confirmed` / `unconfirmed`, which are about the contact.

#### `POST /api/bd/contacts/{id}/interactions` (salesperson; an assistant logs notes only)

Body `{ "kind", "outcome"?, "occurred_at"?, "direction"?, "duration_s"?, "summary"?, "transcript"? }`.
`direction` is `out` (the default) or `in`; anything else is 400 `{"direction": "Use in or out."}`. An
email or text the contact sent us is logged with `in` ("They sent it", #867): it moves the contact's
`last_connection_at` (the Last live talk, the cadence and the score never read the direction).
`occurred_at` defaults to now and may not be after today (Central). **Logging never closes a task**
(#1011, spec #1009 A1), whatever the kind, BD or maintenance, on any week's list: only Done (or "Not
this week") takes a row off This Week. A follow-up still clears a maintenance contact's
`maintenance_due`. Answers `{ "ok": true, "interaction": Interaction, "contact": Contact, "task": null,
"recommendation": Recommendation | null, "missed_call": bool, "no_answer_email": NoAnswer | null }`; `task` is always `null`, kept for one
release for pages that still read it. `no_answer_email` (#990) is the contact's company's NoAnswer for the
caller, read after the entry is logged: This Week opens it when it is `due`, `for_me`, and its `id` is the
entry just logged. PATCH never closes one either. A manager is 403; an assistant logging anything but a note is 403
`"Assistants can add notes only."`.

#### `PATCH /api/bd/interactions/{id}` (whoever logged it; admin)

Any of `kind`, `outcome`, `direction`, `occurred_at`, `duration_s`, `summary`, `transcript`. Someone
else's entry is 403 `"Only the person who logged this can change it."`. `direction` (`out` | `in`, else
400 `{"direction": "Use in or out."}`) turns an email or text into "I sent it" or "They sent it" (#867),
so its Last connection follows; left out (or `null`), the direction is kept. It is for an email or text
only: sent for a call or voicemail it is left off and the call keeps its own direction. A kind change
keeps the direction (for an email or text the one sent, else the old one, else `out`) unless the new
kind has none (meeting, hosted event, note): then it is `null`. Answers `{ "ok": true, "interaction": Interaction,
"no_answer_email": NoAnswer | null, "task": { "task_id", "status", "company": { "id", "name" } } | null }` (#990: an
outcome changed to No answer can make the email due). `task` (#993) is the row the contact's company holds on the
**contact owner's** This Week list this week (an open one first), or `null` when it holds none, for a page to redraw
that row's badge from it (no page reads it yet: the contact page reloads after an edit). An edit never opens, closes or reopens a row. Changing an entry into a Real conversation sets the
Unanswered try count back to 0 and clears the email due, and the row stays open; changing a live talk to no answer
after the row was marked Done makes the email due on the Done row (its `status` stays `done` until Undo). A change of
`kind` or `outcome` on a Record a Call recording is the person's pick (`call_recordings.outcome_picked_at`): it
confirms the recording, so its no answer or voicemail now counts as an Unanswered try, and a transcript made later
never changes it. A change of anything else (`summary`, `transcript`, `occurred_at`) is no pick.

On a **Recorded call** (#1097, GLOSSARY.md "Edited by"), a change to its `summary` or `transcript` records the
caller and the time as the call's last editor (`check.edited_by`, `check.edited_at`; a BD admin is named as
themselves). The first time the transcript changes, the transcript as it was is kept as `check.first_transcript`,
once: a later edit never overwrites it. Saving what is already there is not an edit. A transcript edit never
changes the summary, never runs the opening-words rule again, so the outcome and any Unanswered try stay as they
are, and is not a person picking the outcome. Emptying the transcript of a Recorded call that has one is 400
`{"transcript": "The transcript can't be empty."}`, and saves nothing. An edited summary is the person's words: the call summary worker
never writes over it (a call with a summary is never asked about, and one typed while Claude runs wins). An edit
never accepts the call: it keeps waiting until Accept.

`held_step` (#1097) changes Claude's step held on a call that waits for its check, before Accept: `{ "id": the
check.held_step.id the page showed, "action": text, "due_date": "YYYY-MM-DD" | null, "promised"?: bool }`.
`promised` left out is kept while the date stays and dropped when the date changes or goes. Checked after who may
(403 as above): not an object with an id is 400 `{"held_step": "Send the step as {id, action, due_date}."}`; an
empty `action` 400 `{"action": "Say what's next."}`, over 500 characters `{"action": "Use at most 500
characters."}`; a `due_date` that is not a date 400 `{"due_date": "Use a date (YYYY-MM-DD)."}`, one before today
(Central) `{"due_date": "Pick today or a later day."}` unless it is the step's own day (a call left waiting past its
step's day keeps that day while its words are fixed; Accept moves it to today); a `promised` that is not true or false 400 `{"promised":
"Use true or false."}`. An entry with no check is 409 `"That call has nothing to check."`; a call already checked
is 409 `"This call is already checked. Change its next step on the contact."` (its step lives on the contact, and
the contact's step editor changes it); a call that holds no step, or another than the one named, is 409 `"Claude's
suggested next step changed after you opened this call. Look at it again."`. Any refusal saves nothing of the
body. A change is a new held step with a new `id` (the old one is set to `dismissed`, as Redo summary does), so a
page that showed the step before the change can neither accept it nor write over it: its Accept and its own edit
get the 409s above, and the page reads the call again. The step stays held (nothing reaches the contact) and is
the caller's from then (`decided_by`): Accept applies it by Option B, and the next Recorded call never replaces it.

#### `DELETE /api/bd/interactions/{id}` (admin)

`{ "ok": true, "deleted": id }`. An `interaction_deleted` audit row is logged with no contact. A Recorded
call's check goes with it, and a step held on it is set to `dismissed`, so nothing applies it later. The Unanswered
try count is worked out on read, so a deleted try lowers it (#993) and a deleted Real conversation brings back the
tries before it; the delete never moves a row.

#### `POST /api/bd/interactions/{id}/accept` (whoever logged it; admin)

**Accept** on a Recorded call that waits for its check (#1096, GLOSSARY.md "Waiting for you to check"). Body:
`{ "held_step_id": number | null }`, the `check.held_step.id` the page showed (`null` when it showed none).
Someone else's call is 403 `"Only the person who logged this can change it."` (`PATCH`'s rule: the person who
logged it, or an admin); then a body with no `held_step_id`, or one that is not an id or `null`, is 400 with
`fields.held_step_id` `"Say which suggested next step you saw (null for none)."`; an entry with no check (anything
that is not a Recorded call) is 409 `"That call has nothing to check."`; a missing one is 404. When the call now
holds another step than the one named (Claude's summary arrived, or was redone, or someone changed the step, after
the page loaded), nothing is
accepted: 409 `"Claude's suggested next step changed after you opened this call. Look at it again, then accept."`,
and the page reads the contact again so the person sees the new step. A step nobody saw never lands. While Redo
summary's new summary is still being written (`check.redoing`, #1098) nothing is accepted either: 409 `"Claude is
writing a new summary. Check it when it comes."` (a stale tab still showing the old summary, or a press before the
page hid Accept); the check box shows no Accept meanwhile. A first summary may still be accepted before it arrives.

The call is checked, by the caller, now, and Claude's held step is applied by **Option B** worked out at this
moment, not when Claude answered (see "The call summary" below): with no person's step ahead it becomes the
contact's `next_step` (a held date already past becomes today), with a person's step still ahead it becomes the
`pending_recommendation` under it, and only then is the Info bell sent (spec #967). Accepting an older call never
replaces a step a newer Recorded call set, or a suggestion a newer one left pending: its step is set aside
(`dismissed`). A step accepted unchanged stays Claude's (`decided_by: null`), so the next Recorded call can replace it;
one a person changed before Accept (`PATCH` `held_step`, #1097) is theirs. A call
already checked changes nothing and answers as it is (two tabs, a double click). Accept never changes the call's
outcome, transcript or summary, never counts or uncounts an Unanswered try, and never opens or closes a This Week
row. It logs one `call_accepted` audit row with no contact (who, which call, which contact, what happened to the
step; no word of the call). Answers `{ "ok": true, "changed": bool, "step": "confirmed" | "pending" | "set_aside" |
null, "interaction": Interaction, "contact": Contact }`; `step` is `null` when there was no held step (Claude has
not written the summary yet, or suggested none) or nothing changed. Accepted before Claude's summary arrives,
the call is checked with no summary, and the summary's step is applied by Option B as soon as it is written.

#### `POST /api/bd/interactions/{id}/redo-summary` (whoever logged it; admin)

**Redo summary** on a Recorded call (#1098, GLOSSARY.md "Redo summary"): Claude writes the Call summary and the
next step again from the transcript as it is now. No body. Someone else's call is 403 `"Only the person who logged
this can change it."` (`PATCH`'s rule: the person who logged it, or an admin); an entry with no check (anything that
is not a Recorded call) is 409 `"That call has nothing to check."`; a missing one is 404. It is allowed only once a
person changed the transcript (`PATCH` `transcript`) since the summary worker last finished with the call
(`check.can_redo`): otherwise 409 `"Fix the transcript first. Redo summary writes the summary again from the fixed
transcript."`, and nothing changes.

The route never calls Claude. It clears the call's `summary` and sets Claude's held step to `dismissed`, and resets
the call's summary run (no attempts, no retry time, not done), so the call summary worker (see "The call summary"
below) asks Claude at its next tick, with the first summary's runner, model, prompt, timeout, retry and backoff;
until the reply lands the call has `check.summary_coming` and `check.redoing` true. The call waits for its check
again, an accepted one too (`accepted_at` and `accepted_by` cleared): Claude's new words are unchecked, so its new
step is held until Accept, like the first one. A step already on the contact stays until that Accept. Pressed again
while the call is still queued (a transcript, no summary, the worker not done with it), nothing changes:
`"changed": false`. A summary a person types meanwhile (`PATCH` `summary`) wins: Claude is not asked and the run is
marked done unchanged. Redo never changes the call's outcome or transcript, never counts or uncounts an Unanswered
try and never opens or closes a This Week row. It logs one `call_summary_redone` audit row with no contact (who,
which call, which contact, whether it was checked; no word of the call). Answers `{ "ok": true, "changed": bool,
"interaction": Interaction }`.

### Contacts (#807, #808)

#807 moved one contact (get, patch, confirm) for This Week; #808 moves the rest with the contact page
and Add contact. Merge is not built yet (below). A body that is not a JSON object is 400
`{"body": "Send a JSON object."}` on every route here that takes one. The examples use the made-up
fixture seed (`bd/ops/fixture_seed.py`) on its day, Wednesday 2026-11-04.

#### `GET /api/bd/contacts` (any BD role)

Query (all optional, combined with AND): `q` (name, company, email, title or city, any case; the
company also by its cleaned name; 3 or more digits also match the phone's digits), `category`
(`bd`|`maintenance`), `owner` (user id), `industry`, `lead_source`, `stage`, `confirmed`
(`true`|`false`), `cadence` (`never`|`behind`|`on_track`|`complete`), `company` (company id),
`duplicates` (`true` = only flagged), `sort` (`name`|`company`|`last_live_at`|`next_due_date`, default
`company`; an unknown one is 400 `"Unknown sort."`), `limit`, `offset`. People at an Archived account
(#1017: the company's `archived_at`) are left out unless `archived=true`; a Contact's `archived_at` is its
company's. `q` is text, never a pattern. Answers `{ "ok": true, "total": N,
"items": [Contact] }`; a bad value is 400 with `fields` naming it.

#### `GET /api/bd/contacts/duplicates` (any BD role)

Add contact's "this person may already exist" check. Query: `company` and/or `email` and/or `phone`,
and `except` (a contact id to leave out, for the contact being edited). Every contact not at an
Archived account, at a company with the same cleaned name, else with the same email (any case), else the same
phone (any format), in id order, each once with the first reason that matches. "The same cleaned name"
follows merges (#811): it covers the account a merged-away account with that name went into, and the
survivor a merge renamed away from that name, so the people at the account Add contact would join are
named. A contact's Unconfirmed email or phone (#1070) is empty here: it never matches, so a guess the
Nightly search made never names a duplicate. The rest of that person still matches (their company, their
other field). The same check runs inside Add contact, Details, Use, Add to BD and Confirmed.

```json
{
  "ok": true,
  "items": [
    { "contact_id": 25, "name": "Priya Nandan", "company": "Cedar Creek Concrete", "city": null, "reason": "Same company name" },
    { "contact_id": 26, "name": "Owen Pratt", "company": "Cedar Crest Concrete", "city": null, "reason": "Same phone" }
  ]
}
```

That is `?company=Cedar Creek Concrete&phone=785.555.0105`. `reason`: `Same company name` |
`Same email` | `Same phone`.

#### `POST /api/bd/contacts` (salesperson, assistant)

Add contact. `company` is `{ "id" }` (an existing one; 404 `"That company does not exist."`) or
`{ "name" }` (the company with the same cleaned name, else a new one with the contact's `city` and
`industry`). An account merged away (#811) is never the one: its id, or a name only it has, leads to the
account it was merged into, and a name a live account also has finds the live one. A survivor's old
name, which a merge renamed away (`name_from`), still leads to the survivor while the merge stands, so
neither Add contact nor the import makes a new account under it; Undo ends that. The owner defaults to the caller when they are a salesperson, else the first active
salesperson. Text is trimmed; a client never sets `source` (always `manual`) or a derived field. A
possible duplicate is saved anyway (**201**) with `duplicate_of` set to the first match, and the
matches come back as `possible_duplicates`.

**An Archived account takes nobody (#1019).** A `company` that is an Archived account (by `id` or by
`name`, or a merged-away account whose survivor is archived: the merge is followed first, as above) is 409
`"Restore <Company> first."`, naming the company, with `fields.company` (the same words, so Add contact shows it under the
Company field). Nothing is written. Potential BD Contacts' Add to BD makes its contact through this same
path, so it is refused the same way.

A **BD** contact follows the BD cadence (`settings.bd_cadence`): its stored `frequency_per_year` is
the cadence's number (52 / 12 / 4) and it **cannot be sent**, even as `null` (400 `fields.frequency_per_year`
`"BD contacts follow the BD cadence. Set a follow-up override instead."`). A **maintenance** contact
takes `frequency_per_year` (kept between 1 and 52, rounded half up; 0, less or `null` takes
`settings.default_frequency.maintenance`). A new contact starts `confirmed: false` unless the request
says `"confirmed": true`. The size limits are PATCH's.

```json
{
  "company": { "name": "Juniper Hollow Dental" },
  "name": "Ari Mendel",
  "title": "Office Manager",
  "email": "ari@juniperhollow.example.com",
  "phone": "913.555.0113",
  "lead_source": "Referral",
  "notes": "Met at the dental expo."
}
```

```json
{
  "ok": true,
  "contact": {
    "id": 34,
    "company": { "id": 19, "name": "Juniper Hollow Dental" },
    "name": "Ari Mendel",
    "owner": { "id": 2, "name": "Blair Fenn" },
    "confirmed": false,
    "source": "manual",
    "frequency_per_year": 4,
    "cadence": "quarterly",
    "cadence_source": "global",
    "cadence_status": "never",
    "duplicate_of": null
  },
  "possible_duplicates": []
}
```

(`contact` is the full Contact; trimmed here.) A `created` event `"Added by hand"` is logged.

#### `GET /api/bd/contacts/{id}` (any BD role)

`{ "ok": true, "contact": Contact, "open_task": Task | null, "pending_recommendation":
Recommendation | null, "missed_call": { "interaction_id", "occurred_at", "followup_sent": false } |
null, "find_email": FindEmail | null, "account": AccountBlock, "tries": { "count", "needed" } | null,
"no_answer_email": NoAnswer | null, "return_week": ReturnWeek | null, "may_set_return_week": bool }`.
`return_week` (#1108, GLOSSARY.md "Return week") is the contact's company's return week on the **contact's
owner's** list (Custom cadence), else `null`: the page says "Back on This Week the week of <date>", with
**Change** and **Clear** when `may_set_return_week` is true (that salesperson or a BD admin, the owner is a
salesperson, the company is not archived), and the line alone for anyone else (the manager, the assistant,
another salesperson). The page's **Custom cadence** button shows while the row is open on this week's list for
whom the task routes let act on it (`/snooze`, as on This Week), and otherwise, with no return week set, while
`may_set_return_week` is true (`PUT /api/bd/contacts/accounts/{id}/return-week`, which also works with no row
this week). `tries` and `no_answer_email` (#991, spec #988) are the contact's
company's, as on its WeekRow, for the reader (`for_me` for the email's owner alone): the page says
"Email to write" while one is due, also after the row was marked Done. `account` (#1017) is the person's
company as the contact page's Archive company and its notice read it: `{ "id", "name", "owner"
(UserRef or null: the account's owner, who may archive or restore it besides a BD admin), "people" (how
many people are there: the confirm's "3 people."), "archived_at" (or null), "archived_by" (UserRef or
null), "archive_reason" (or null) }`. The Contact's own `archived_at` is the company's. `find_email`
is Find email's state and what it found (see `GET /api/bd/contacts/{id}/find-email`), or `null` while its
switch (`BD_FIND_EMAIL_ENABLED`) is off, when the contact page shows no results box. The `account` key
(the company's id and owner, added in #873 to draw the company's star) went in #1010, as nothing read it;
#1017 brought the key back, as the AccountBlock above. `open_task` is this week's latest task for the contact, in any state, from anyone's list, with one more key, `owner_id`: the salesperson whose list it is on. The task routes (`/done`, `/snooze`, `/reopen`) let only that salesperson or a BD admin act on it, so the page shows its Done and Custom cadence (the same picker as This Week, #1107) to them only, maintenance included (#1011). A `snoozed` one with `custom_cadence` reads "Taken off this week. Back the week of <its snoozed_until>." When it is `done`, its `done_by_name` is the page's done line ("Done by <name>"; "Done" with its date when `null`), with Undo for any done row of this week, wherever it was marked Done. `missed_call` is the
latest voicemail or no-answer call when nobody has talked live since, it is at most 14 Central days
old and nobody has sent a follow-up for it.

#### `PATCH /api/bd/contacts/{id}` (salesperson, assistant; a manager the cadence only)

Any editable Contact field, `company` (`{ "id" }` or `{ "name" }`), `owner_id`, `co_owner_id`,
`cadence_override` with `cadence_override_until`, and `duplicate_of: null` (the assistant clears a
flag). A manager may send only `cadence_override`, `cadence_override_until` and a maintenance
contact's `frequency_per_year` (403 `"Managers can change only how often to follow up."`). Size
limits: `notes` 20000 characters, `next_step` 500, `email` 254, the name and every other text field
200, at most 50 tags of 60 characters, and a `company` `name` 200 (400 `"Keep this to N characters or
fewer."`). Answers `{ "ok": true, "contact": Contact, "possible_duplicates": [...] }`. A `company`
that moves the person to another company clears their **Primary contact** flag (#1015) in the same
statement and, when they were one, logs `contact_primary_removed` `{ "company_id", "moved_to" }`.
A `company` that moves the person to an Archived account is 409 `"Restore <Company> first."` with `fields.company`
(#1019), and nothing in the request is saved; the edit sheet shows it under Company.

#### `POST /api/bd/contacts/{id}/confirm` (salesperson, assistant)

Body `{ "confirmed"? }` (default true). `{ "ok": true, "contact": { "id", "confirmed" } }`; a change is
logged as a `confirmed` or `unconfirmed` event.

The per-person archive route is gone (#1017): a person is never
archived alone. Archive the company instead (`POST /api/bd/contacts/accounts/{id}/archive`, under BD
accounts). Migration 028 moved each staging person's archive onto their company: a company whose every
person was archived became an Archived account; a person archived at a company that stays live was
cleared.

#### `DELETE /api/bd/contacts/{id}` (salesperson; only the contact's owner, or an admin)

**Delete for good** (#853): the contact and everything that belongs only to them go, in one
transaction: their logged calls and notes (a recorded call's transcript and its summary bookkeeping
with them), their AI and usual-rule suggestions, their tasks on any week's list, their call intents,
missed-call drafts and timeline events, and an unknown call that was attached to one of their calls.
Anyone flagged as their possible duplicate loses the flag. The company stays, even with nobody left,
and its other people are untouched; its people count and last live talk are worked out from the
people who are left. An upload's integration event stays, no longer pointing at a call (it holds no
word of the call). One audit row is logged, kind `contact_deleted`, with no contact: detail
`"<who> deleted <name> (<company>) on <Mon D, YYYY>"` (the Central date) and data
`{ "contact_id", "company_id", "call_intents" }` (`call_intents`: the ids of their Call clicks not used
yet). Nothing else about the person is kept, and nothing is logged with their name. As that line holds
their id, the audit rows that carried them only by id (`interaction_deleted`, `next_step_set_by_ai`:
any event with no contact whose `data.contact_id` is theirs) go too, and a `duplicate_cleared` line on
someone else's timeline that named them keeps its event with the detail `"Was flagged with a contact
who was later deleted"` and no `data.duplicate_of`. A recording uploaded later for one of those unused
Call clicks is dropped (`POST /api/bd/recorder/calls` answers `result` `ignored`). A company merge that
moved them can still be undone. Archive company stays the reversible choice.

A salesperson who does not own the contact (or a contact with no owner) is 403
`"You can delete only your own contacts."`; the assistant and the manager are 403 at the door. An
unknown contact, or one already deleted, is 404 `"That contact does not exist."`.

```json
{ "ok": true, "deleted": 21 }
```

#### `PUT /api/bd/contacts/{id}/primary` (salesperson; only the contact's owner, or an admin)

Marks the contact as a **Primary contact** at their company (#1015, GLOSSARY.md): one to reach first
there. An account may have several, and marking one **never unmarks another**. Whenever the company is on
This Week, its row and the Next up card lead with the best-scoring primary and its Call dials them: at
once on this week's rows (`WeekRow.people` is read live), and the Friday batch gives the company's task
to them. It puts **no company on any list**. No body (one is ignored). Stored on the person
(`contacts.primary_at` and `primary_by`, migration 026). A company change (`PATCH` with another
`company`) clears it in the same statement and logs `contact_primary_removed` with
`{ "company_id", "moved_to" }`; a merge moves people with it.

Who: the contact's owner or a BD admin (whoever owns the others there). Any other salesperson is 403
`"Only the contact's owner or a BD admin can mark a primary contact."`; the assistant and the manager are
403 at the door (`can.set_primary`). An unknown contact is 404 `"That contact does not exist."`; one
moved to another company while this ran 409 `"This person just moved to another company. Try again."`.
The company's row, then the person's, is locked while it changes.

Marking a Primary contact again changes nothing and logs nothing. One event, `contact_made_primary`, by
the caller, on the contact: `{ "company_id" }` (the timeline's "Made a primary contact").

```json
{ "ok": true, "contact": { "id": 28, "name": "Sam Achebe" }, "company": { "id": 16, "name": "Bluestem Logistics" }, "primary": true }
```

#### `DELETE /api/bd/contacts/{id}/primary` (salesperson; only the contact's owner, or an admin)

Unmarks the contact: nobody else at the company changes. Who and the refusals as for `PUT`. Someone who
is not a Primary contact changes nothing and logs nothing. One event, `contact_primary_removed`, by the
caller, on the contact: `{ "company_id" }` (the timeline's "No longer a primary contact").

```json
{ "ok": true, "contact": { "id": 28, "name": "Sam Achebe" }, "company": { "id": 16, "name": "Bluestem Logistics" }, "primary": false }
```

The old person-star routes (`/api/bd/contacts/{id}/star`, #861) are gone, and so is
`companies.starred_contact_id` as a rule: migration 026 copied each company's Starred contact who was
still there to a Primary contact, and nothing reads or writes the column since. Old `contact_starred` /
`contact_unstarred` events stay in the audit log and off the timeline.

### BD accounts (#810)

The Contacts page lists **BD accounts**: the `companies` rows, under the page's name for them (the table
keeps its name; nothing is reshaped, and every contact still has exactly one company). A person is on the
**BD** tab or the **Maintenance** tab by their own `category`, so an account is on a tab when at least one
of its people is (an account holding only maintenance people is not on the BD tab). An **Archived
account** (#1017, GLOSSARY.md) is on neither: it is on the third tab, **Archived**, until it is restored.
The fourth tab, **Done** (#1020, GLOSSARY.md "Done tab"), lists the companies whose latest This Week row is
Done, until they land on a list again.
The paths sit under `/api/bd/contacts/`, so the proposal tool's audit log records each read as a read of
people (by its path alone: a search term is `?q=` and never reaches it). The examples use the fixture
seed on its day, Wednesday 2026-11-04.

**Account** (one tab's row):

| Field | Type | Notes |
|---|---|---|
| `id`, `name`, `city`, `industry` | | the company |
| `category` | string | the tab: `bd`, `maintenance`, `archived` or `done` |
| `people_count` | int | that tab's people at the account (on the Archived tab: everyone there) |
| `owner` | UserRef or null | the **salesperson** who owns the most of those people (Q33; people owned by a manager, an admin or nobody count in `people_count` only). **A tie** goes to the tied owner who logged the most recent live talk at the account (Q41), else to the tied owner first by name. `null` when no salesperson owns any of them |
| `other_owners` | int | the "+N": how many other salespeople own someone there |
| `last_live_at` | timestamp or null | the latest live touch (the one counting rule: a call where someone talked, a meeting, a hosted event) with **anyone** at the account, BD or maintenance (Q34), dated on or before today |
| `last_connection_at` | timestamp or null | the Last connection (#858) with **anyone** at the account, BD or maintenance: the latest of their own `last_connection_at`. The page's LAST CONNECTION column |
| `start_week` | date or null | the account's **Start week** (#866): the Monday of the week its first maintenance follow-up comes up, or `null`. The Maintenance tab shows "First follow-up: week of Dec 14" while it is later than this week |
| `account_owner` | UserRef or null | the account's owner (`contacts_service.account_owner`): on the BD tab the same as `owner`; on the Maintenance tab the BD tab's owner when the account has BD people too. Account delete goes by it |
| `people` | [AccountPerson] | that tab's people, by name (any case), then id |
| `return_weeks` | [ReturnWeek] | every salesperson's **return week** at the company (#1108, Custom cadence), soonest first, then by owner id; `[]` when there is none (always on the Archived tab: archiving clears them). The page shows "Back on This Week the week of <date>" among the row's flags, naming the salesperson when it is not the row's `owner`, and offers Change and Clear in the row's menu to that salesperson or a BD admin (`PUT .../accounts/{id}/return-week`) |

**ReturnWeek** (#1107, #1108; `bd.return_weeks`): `{ "week_start": date (a Monday), "owner": UserRef (whose
list), "set_by": UserRef | null (who chose it; `null` once that login is gone), "set_at": timestamp }`.

An **Archived tab** row (`category` `archived`, #1017) is an Account with everyone there as `people`
(`owner` and `account_owner` are both the account's owner, worked out from everyone there, as on the BD
tab), and four more fields:

| Field | Type | Notes |
|---|---|---|
| `archived_at` | timestamp | when it was archived |
| `archived_by` | UserRef or null | who archived it (`null` once that login is gone) |
| `archive_reason` | string or null | the confirm's optional "Why?" |
| `tabs` | [string] | the tabs it came from and goes back to on Restore, from its people's categories: `["bd"]`, `["maintenance"]` or `["bd", "maintenance"]` |

A **Done tab** line (`category` `done`, #1020, `bd/done_tab.py`) is an Account with the people of its `tab`
(`owner`, `account_owner`, `people` as on that tab), for every company whose **latest row** on any This Week list
is done. The latest row is the row (WeekRow, #828) of the company's latest task: the latest week, then the task
made last. So a later row in any state (open, done, taken off with Custom cadence, carried; a Friday batch, a carried copy or
Give me another) takes the company off, and a company Done in two weeks is listed once, from the later week. An
archived company (`companies.archived_at`, #1017), a merged-away one and a deleted one are not
listed. Nothing on it can be edited (D4). Thirteen more fields:

| Field | Type | Notes |
|---|---|---|
| `tab` | string | the row's tab: `maintenance` for a "Due now" row, else `bd` (WeekRow `category`). A company moved after its Done, with nobody left on the row's tab and people on the other, reads from the other tab: its people, its owner and when it comes back as that tab |
| `task_id` | int | a task of the row: Undo reopens it (`POST /api/bd/tasks/{id}/reopen` with this id), with its answers unchanged |
| `week_start` | date | the row's week (a Monday) |
| `week_owner` | UserRef | whose list the row is on |
| `done_at` | timestamp | the latest Done on the row |
| `done_by`, `done_by_name` | UserRef or null, string or null | who pressed Done; `null` when nobody was recorded (a row a logged call closed before #1011), and the page reads "Done <date>" |
| `back_week` | date or null | maintenance: "Back the week of <Monday>", the Monday of its maintenance people's earliest `maintenance_due_date` (someone with none is due now), never before the week after `week_start`, never before its Start week. `null` on a BD line |
| `due_again_from` | date or null | BD: "Due again from <date>", the earliest `next_due_date` of its BD people (someone never reached has none); while the account is held off after its round's email (#995), the later of that and the day the hold-off ends. `null` on a maintenance line, and when nobody there has one and it is not held off |
| `waiting` | bool | "Due, waiting for a spot on the 10": `back_week` is this week or earlier, or `due_again_from` is before today, or a BD line has no date; never while `return_week` is set |
| `return_week` | date or null | the return week on the line's list (`week_owner`, #1108): when one is set it is when the company comes back, and the line reads "Back on This Week the week of <Monday>" in place of `back_week` / `due_again_from`. `null` when that list has none |
| `undo` | bool | the asker gets Undo: the row's week is this week (Central), and the asker may reopen it (the list's owner, or a BD admin). An earlier week's line has none; reopen on it answers as This Week's reopen does for an old week's row |
| `no_answer_email` | NoAnswer or null | the company's No-answer email (#991) for the asker: Done does not save it, so the line says "Email to write" (with whose it is, for anyone but its owner) while it is `due`, until it is saved or they answer |

**AccountPerson**: `id` (the contact page is `/bd/contact.html?id=`), `name`, `title`, `phone`,
`phone_e164`, `email`, `category`, `owner` (UserRef or null), `lead_source`, and what the status and
cadence pills read: `confirmed`, `importance`, `duplicate_of` (as on a Contact), `cadence_status`,
`cadence`, `cadence_source`, `cadence_override_until`, `maintenance_due`, `maintenance_due_date`,
`last_live_at`, `last_followup_at`, `last_connection_at` (each as on a Contact), `primary` (#1015,
as on a Contact: a Primary contact, drawn gold), `unconfirmed_email` / `unconfirmed_phone` (#1066, as
on a Contact) and `results_waiting_email` / `results_waiting_phone` (#1104, as on a Contact).

#### `GET /api/bd/contacts/accounts` (any BD role)

Query: `category` (`bd`, the default, `maintenance`, `archived` or `done`; else 400 `fields.category` `"Use bd,
maintenance, archived or done."`), `sort` (`name`, the default on the BD and Maintenance tabs; `people`, most
first; `last_live_at`, latest first and never-talked last; on the Archived tab also `archived_at`,
latest first, its default; ties by name, then id; an unknown one is 400 `"Unknown sort."`; on the Done tab
only `done_at`, newest Done first, its default, ties by company id, and `name`, with `fields.sort` `"Use
done_at or name."` for any other), `limit`, `offset`. `{ "ok": true, "category", "total": N, "items":
[Account] }`. The BD and Maintenance tabs leave out every Archived account; the Archived tab lists the
Archived accounts that were not merged away (the page asks it `sort=name`); the Done tab lists its lines
(the page asks it in its own order, and shows no sort box there).
The page's "Last connection" sort (#858) is drawn in the browser by `last_connection_at` over the rows
it has read (it reads every page); this route's `last_live_at` sort still orders by the Last live talk.

```json
{
  "ok": true,
  "category": "bd",
  "total": 8,
  "items": [
    {
      "id": 16, "name": "Bluestem Logistics", "city": "Lenexa", "industry": "Warehousing", "category": "bd",
      "people_count": 3, "owner": { "id": 1, "name": "Avery Quill" }, "other_owners": 1, "last_live_at": null,
      "last_connection_at": null, "start_week": null, "account_owner": { "id": 1, "name": "Avery Quill" },
      "people": [
        { "id": 29, "name": "Ines Varga", "title": "Purchasing", "phone": "913-555-0109", "phone_e164": "+19135550109",
          "email": "ines.varga@bluestem.example.com", "category": "bd", "confirmed": false, "importance": 1,
          "owner": { "id": 4, "name": "Devon Hale" }, "duplicate_of": null, "lead_source": "Other/Misc",
          "last_live_at": null, "last_followup_at": null, "last_connection_at": null, "cadence_status": "never", "cadence": "quarterly",
          "cadence_source": "global", "cadence_override_until": null, "maintenance_due": false,
          "maintenance_due_date": null, "primary": false, "unconfirmed_email": null, "unconfirmed_phone": null,
          "results_waiting_email": false, "results_waiting_phone": false }
      ]
    }
  ]
}
```

(Trimmed to one account and one person.) Bluestem's three people have three owners, one each, and
nobody there has had a live talk, so the tie goes to the first by name.

#### `GET /api/bd/contacts/search` (any BD role)

`q` (required, at most 200 characters; blank is 400 `fields.q` `"Type something to search for."`)
matches, among everyone (an Archived account's people too, #1017): an **account name** (any case; also by its cleaned name,
unless the term cleans to nothing), a **person's name** (any case), a **phone in any format** (a term
with 10 or more digits, on the last 10: `(913) 555-0108`, `+1 913 555 0108` and `9135550108` are one
number; fewer digits never match a phone) and an **email** (any case, any part). `q` is text, never a
pattern. One item per account and tab it is found on, in name order, BD before maintenance; `people`
are the people who matched there (by name, then id), empty when only the account's name did. The page
opens that account on that tab and highlights them. At most 100 items. Nothing is written anywhere: no
event, and the audit log keeps the path only.

```json
{ "ok": true, "total": 1, "items": [{ "tab": "bd", "account": { "id": 16, "name": "Bluestem Logistics" }, "account_match": false, "people": [{ "id": 28, "name": "Sam Achebe" }] }] }
```

That is `?q=(913) 555-0108`. A maintenance person's hit has `"tab": "maintenance"`; a person at an
Archived account has `"tab": "archived"` (one item for the account, whatever their category), and the page
opens the Archived tab. Search never answers `"tab": "done"`, so a search never opens the Done tab (#1020): one
typed there goes to the first hit's tab, or BD accounts.

#### `POST /api/bd/contacts/accounts/{id}/archive` (salesperson; only the account's owner, or an admin)

**Archive company** (#1017, GLOSSARY.md "Archived account"): the company and everyone there go to
sleep. Body `{ "archived"?: true | false, "reason"? }`: `archived` (default true) must be true or false (else 400
`fields.archived` `"Use true or false."`); `reason` is the confirm's optional "Why?", text (else 400
`fields.reason` `"Use text."`), at most 200 characters (400 `"Keep this to 200 characters or fewer."`).
Who: the account's owner (`contacts_service.account_owners`, the same owner as the Account's
`account_owner`) or a BD admin; any other salesperson is 403 `"Only the account's owner or a BD admin can
archive or restore it."`, an account nobody owns is a BD admin's only, and the assistant and the manager
are 403 at the door (`can.archive_company`). An unknown company is 404 `"That company does not exist."`;
an account merged away is 409 `"That account was merged into another one."`. The route takes the
company's lock first, then the lists' lock (`weekly.lock_lists`), so a Friday build or a task button
never sees half an archive.

- **Archive** (`true`): sets the company's `archived_at` (now), `archived_by` and `archive_reason`.
  Every open task of every person there, on this week's lists and later ones (a Friday batch already
  built for next week too), becomes `snoozed` with `closed_by_archive` true; done and earlier weeks'
  tasks stay as they were. "N of 10 done" and the total do not move: the row reads "Archived" under
  "Taken off this week" (WeekRow `taken_off`). From then on the Friday batch never picks or carries
  anyone there, Give me another never adds them, the BD and Maintenance tabs leave the account out, and
  the task buttons on its rows are 409 `"Restore <Company> first."`.
- **Restore** (`false`): clears the archive, sets the company's `cadence_from` to the Central day of
  the restore, and reopens the tasks the archive closed on this week's lists and later ones (an
  earlier week's stay closed). Once next week's Friday batch is built, a row reopened on this week
  goes to the top of that batch as a carried row instead (#1012, as Undo does).

Each logs one audit event (`company_archived` or `company_restored`, no contact; data `{ "company_id",
"people", "tasks", "reason"? }`) and, per person there, `archived` or `restored` with the detail
`"Archived <Company>"` / `"Restored <Company>"` (their timeline). Archiving an Archived account, or
restoring a live one, changes nothing and logs nothing.

```json
{ "archived": true, "reason": "Closed for the winter" }
```

```json
{ "ok": true, "account": { "id": 10, "name": "Prairie Ridge Builders LLC", "archived_at": "2026-11-04T10:30:00-06:00",
  "archived_by": { "id": 1, "name": "Avery Quill" }, "archive_reason": "Closed for the winter", "cadence_from": null },
  "people": 1, "taken_off": 1, "reopened": 0 }
```

`people` is how many people are there, `taken_off` how many tasks the archive took off, `reopened` how
many the restore opened again (`cadence_from` is set and `archived_*` are null after a restore).

#### `POST /api/bd/contacts/accounts/{id}/move` (salesperson, manager)

Body `{ "to": "maintenance" | "bd" }` (else 400 `fields.to` `"Use maintenance or bd."`). Makes the whole
company a maintenance account, or moves it back to BD (2026-11-20, Q1-Q11): every person at it in the
other category, archived people too, changes; nothing else does. An unknown company is 404 `"That company
does not exist."`; an Archived account is 409 `"Restore <Company> first."` (#1019, spec #1009 decided 16: a sleeping
company does not change tabs until it is restored), before anything else about it; nobody to move (no
person of the other category who is not archived) is 409
`"Nobody at this company is a BD contact."` or `"Nobody at this company is a maintenance contact."`. It
takes effect at once:

- **To maintenance.** Each person's open BD call (`new` or `followup`) on this week's list, or on next
  week's once the Friday run has made it, comes off as a row taken off this week does (`snoozed` until the Monday
  after its week). Nothing is added to any list mid-week (Hanz, 2026-12-02, #859): calls already
  logged still count, the list is never refilled, and the week never goes past 10 rows. A person whose
  maintenance follow-up is due (120 days or more since their last follow-up, or never followed up:
  `maintenance_due`) waits for the next Friday batch, where they join the maintenance queue within its
  3 a week, most overdue first (a company with more due than that waits a later Friday in the same
  order).
- **To BD.** Each person's open pinned maintenance follow-up comes off (`snoozed`), and nothing is added
  to any list: they wait for Friday's batch like everyone else.
- Each person's stored `frequency_per_year` becomes the new category's default, as a contact edit's
  category change sets it.
- One event, `company_moved`, by the caller, with no contact: `{ "company_id", "to", "people", "contacts":
  [[id, frequency before, frequency after]], "tasks_off": [task ids] }`. Ids and counts only, never a name, phone, email or note. "Company" in the event kinds
  and in `can.move_company` is the table's word; the page says BD account (GLOSSARY.md).
- A move takes the weekly builds' per-owner lock of every list the people may be on before it changes
  anything, so it waits for a Friday run or a Give me another of those lists that is running.

```json
{ "to": "maintenance" }
```

```json
{ "ok": true, "move": { "id": 9, "company": { "id": 16, "name": "Bluestem Logistics" }, "to": "maintenance", "people": 3, "calls_off": 0, "due": 1, "undo_until": "2026-11-04T10:32:00-06:00" } }
```

`people` counts the people who are not archived, `calls_off` the calls that came off, `due` the
people moved to maintenance whose follow-up is due now and whose owner is an active salesperson (the
only owner with a weekly list): the follow-ups that will come up on a Friday list, which the page says
("1 follow-up is due and will come up on a Friday list."). It is 0 for a move to BD. `undo_until` is
two minutes after the move.

#### `POST /api/bd/contacts/accounts/moves/{id}/undo` (salesperson, manager; your own move only)

`{id}` is the move's `id`. Puts back exactly what that one move changed: each person's category and
frequency, and each call it took off (open again). It changes no list the move did not change: a
Friday batch built since the move keeps what it took. `{ "ok": true, "undone": { "id", "company": { "id", "name" }, "to", "people" } }`, and one
`company_move_undone` event `{ "move_id", "company_id", "to", "people" }`. Refused, changing nothing:
404 `"That move does not exist."`; 403 `"Only the person who made this move can undo it."` (an admin
too); 409 `"This move is already undone."`; 409 `"It's too late to undo this move."` (more than two
minutes after it); 409 `"Something changed since this move, so it can't be undone."` (a later move of
the company, a person's category or follow-ups a year changed by hand, or a call it took off put back
or marked done); 409 `"Restore <Company> first."` when the company was archived since the move (#1019: Undo would
reopen rows at a sleeping company). A task marked Done or reopened at the same moment as the
Undo is either seen (409) or waits until the Undo is done.

#### `PUT /api/bd/contacts/accounts/{id}/start-week` (salesperson; only the account's owner, or an admin)

Sets or clears a Maintenance account's **Start week** (#866, GLOSSARY.md): the Monday-to-Sunday week
from which its first follow-up comes up on This Week. Body `{ "start_week": "YYYY-MM-DD" }` to set it,
`{ "start_week": null }` to clear it; anything else (no key, not exactly a date) is 400 `fields.start_week`
`"Use a date (YYYY-MM-DD), or null to clear it."`. A date that is not a Monday is stored as the Monday
of its week (Wed Dec 16 is the week of Mon Dec 14). Any week is taken, a past one too (it then holds
nothing back, as no start week does).

What it does, for the account's maintenance people (BD people at the same company never read it):
before that week none of them is due (`maintenance_due` false, `maintenance_due_date` the start week),
whatever their history, so the account is on no Weekly 10; from that week the normal rule (due when
never followed up, or 120 days after the last follow-up); and once a follow-up is logged the next is
due 120 days after it, or in the start week if that is later still (a start week still ahead keeps
holding the account back until that week). The Friday batch for the start week's own list
already takes it. Cleared, the account behaves as one that never had one.

Lists already made: the account is on none before its start week, so each open `maintenance` task of
its people on this week's list, or on a later list of a week before the start week (next week's once
the Friday run has made it), comes off as a row taken off this week does (`snoozed` until the Monday after its
week); `calls_off` counts them. Nothing is ever added mid-week (#859): a start week cleared, or moved
to this week or earlier, waits for a Friday list. It takes the weekly builds' lock of those lists first,
as a company move does.

Who: the account's **owner** (the salesperson the Maintenance tab names, `owner` of its Account row)
or a BD admin. Any other salesperson is 403 `"Only the account's owner or a BD admin can set its start
week."`; the assistant and the manager are 403 at the door. Refused, nothing changes. An unknown
company is 404 `"That company does not exist."`; one with no maintenance person who is not archived is
409 `"Nobody at this company is a maintenance contact."`. One event, `start_week_set`, by the caller,
with no contact: `{ "company_id", "from", "to", "tasks_off" }` (the dates before and after, or `null`,
and the ids of the tasks that came off). The week the account already has (or `null` when it has none)
changes nothing and logs no event; the answer is the same with `calls_off` 0.

The start week stays with the account when it goes back to the BD tab (a move to `bd`): made a
Maintenance account again, a start week still ahead holds it back again, and its row says so
("First follow-up: week of ..."). A past one holds nothing back.

```json
{ "start_week": "2026-12-16" }
```

```json
{ "ok": true, "company": { "id": 17, "name": "Kaw Valley Cold Storage" }, "start_week": "2026-12-14", "calls_off": 1 }
```

#### `PUT /api/bd/contacts/accounts/{id}/return-week` (salesperson; only that list's salesperson, or an admin)

Sets, changes or clears a company's **return week** on one salesperson's list (#1108, spec #1106; GLOSSARY.md
"Return week", "Custom cadence"): the contact page's Custom cadence button with no open row, its "Back on This
Week the week of <date>" line's Change and Clear, and the Contacts list row menu's Change and Clear. This
Week's button on an open row stays `POST /api/bd/tasks/{id}/snooze`. Nothing is emailed or sent.

Body `{ "return_week": "1_week" | "2_weeks" | "1_month" | "3_months" | "YYYY-MM-DD" | null, "owner"?: id,
"contact_id"?: id }`. `return_week` is worked out on the server exactly as the task route does, with **this
week** as the row's week (1 week is next Monday; a picked day is kept as its week's Monday, in a later week
than this one and within a year: 400 `fields.return_week` with the task route's words); `null` clears it, and
a missing key is 400 `"Pick when it comes back: 1 week, 2 weeks, 1 month, 3 months or a date."`. `owner` is
whose list (default the caller, when the caller is a salesperson; a BD admin names it, else 400 `fields.owner`
`"Say whose list: a salesperson's id."`; someone who is not a salesperson is 404 as their list is).
`contact_id` names whose history gets the line; it must be someone at the company on that list (else 400
`fields.contact_id` `"Pick someone at this company on that list."`). Without it the line goes on the person the return week
was chosen on, else the owner's first person there (a Primary contact first).

Who: that salesperson or a BD admin; another salesperson is 403 `"Only the list's salesperson or a BD admin
can change its return week."`, the assistant and the manager 403 at the door. An unknown company is 404
`"That company does not exist."`, one merged away 409, an archived one 409 `"Restore <Company> first."` (a
clear too). A set or change at a company where nobody is on that list is 409 `"Nobody at <Company> is on
<Owner>'s list."`. Refused, nothing changes. It takes the company's lock, then the list's (the builds' lock),
before any task or return week changes.

- **Set or change**: every **open** row of the company on that list from this week up to (not including) the
  return week comes off exactly as the task route takes one off (`snoozed` until the return week's Monday,
  `custom_cadence`; its Undo, `reopen`, works as on This Week and clears the return week); `taken_off` lists
  them, and the page says so ("<Company> is off this week's list."), a Change too. From the Friday batch to
  Monday this week's row is `carried` and its open copy on next week's list is the one that comes off, so the
  company stays off until its return week; a return week that is next week keeps the copy there. A done row, a row already taken off, or no row: only the date. A
  row Custom cadence took off there (this week or later) then names the new week (`snoozed_until`). History:
  `return_week_set`, or `return_week_changed` with the week it had. A Change that takes no row off keeps the
  return week Undo would put back, so Undo on an earlier taken-off row still clears it. The same week again
  with nothing to take off changes nothing and logs nothing.
- **Return week already built**: when that week's Friday batch exists (Friday evening to Monday), the
  company's row goes on that list at once, after what is there, unless it is there already in any state; the
  return week is used up (`return_week` `null`, `placed` true when a row was added).
- **Clear** (`null`): the return week is deleted (`return_week_cleared`, "Return week of <day> cleared"). Nothing
  reopens: a row Custom cadence took off stays off and names no week (`snoozed_until` `null`; This Week reads
  "Taken off this week"). The return week an earlier choice replaced, kept for Undo, goes too: Undo on a
  taken-off row after a Clear reopens the row and restores no return week. The company is scored normally
  again from the next Friday batch. Nothing set: nothing changes and nothing is logged.

`{ "ok": true, "company": CompanyRef, "owner": UserRef, "return_week": ReturnWeek | null, "taken_off": [task
ids], "placed": bool }`.

```json
{ "return_week": "2_weeks", "contact_id": 21 }
```

```json
{ "ok": true, "company": { "id": 10, "name": "Prairie Ridge Builders LLC" }, "owner": { "id": 1, "name": "Avery Quill" }, "return_week": { "week_start": "2026-11-16", "owner": { "id": 1, "name": "Avery Quill" }, "set_by": { "id": 1, "name": "Avery Quill" }, "set_at": "2026-11-04T09:12:00-06:00" }, "taken_off": [302], "placed": false }
```

#### `GET /api/bd/contacts/accounts/{id}/people` (salesperson; the delete's door)

Whom deleting the account would take (#904), for the dialog to name: everyone at the account and at
any account merged into it, archived and maintenance people too, whoever owns them, by name (then id),
and those merged-away accounts (`merged`, by id; they go too). `check` is 32 hex digits made from the
accounts' and the people's ids: the delete must carry it back. An unknown company is 404 `"That
company does not exist."`.

```json
{ "ok": true, "company": { "id": 11, "name": "Prairie Ridge Builders, Inc." }, "merged": [],
  "people": [{ "id": 33, "name": "D. Whitlow" }, { "id": 22, "name": "Rory Sandell" }],
  "check": "3f1c0d9e8b7a65430f1e2d3c4b5a6978" }
```

#### `DELETE /api/bd/contacts/accounts/{id}` (salesperson; only the account's owner, or an admin)

**Delete for good**, a whole account (#904, GLOSSARY.md): the account and everyone at it go, in one
transaction. Each person goes exactly as `DELETE /api/bd/contacts/{id}` erases a contact (#853: their
logged calls and notes, call transcripts, suggestions, tasks on any week's list, call intents, drafts
and timeline; a possible-duplicate flag on someone else that points at them is cleared). With them go
any account merged into this one (it has held nobody since the merge; the dialog names it), the
account's kept "not a duplicate" pairs and the audit rows with no contact that name only these
accounts by id (`data.company_id` and `data.into`: its merges and their Undo, moves, stars and start
weeks). A row that also names an account still there (a merge with it, undone) stays, as do the audit
lines of earlier deletes. The row leaves every list, This Week included, at once. Their Record a Call audio files are
removed once it has committed (#884). One account at a time: there is no route that deletes in bulk or
takes a list.

The query carries `people`, how many people the page's dialog named, and `check`, the `check` of
the `GET .../people` it named them from: each once, else 400 `{"people": "Say how many people the
dialog named."}` and/or `{"check": "Ask who is at the account before you delete it."}`. When anyone
has been added, taken off or swapped for someone else since (the count may be the same), it is 409
`"Someone was added to or taken off this account since you looked. Look again before you delete it."`
and nothing changes.

Locks, in the order the other writers take them: the account and the accounts merged into it, in id
order (as merge and Undo do), then the lists the people may be on (as `DELETE /api/bd/contacts/{id}`
does first), then the people.

Who: the account's owner (the WeekRow's and the Account's `account_owner`, the owner its Contacts row
names) or a BD admin, whoever owns its people; any other salesperson is 403 `"You can delete only your
own accounts."`, the assistant and the manager 403 at the door. An account nobody owns is the admins'.
Unknown, or deleted already: 404 `"That company does not exist."`. Merged into another: 409 `"This
account is already merged into another."`.

One audit row, kind `company_deleted`, no contact: detail `"<who> deleted <account> and <N person|people>
on <Mon D, YYYY>"` (`"<who> deleted <account> on <Mon D, YYYY>"` when nobody was there; like #853's
line it names who and the account, never a person) and data `{ "company_id", "contacts": [ids],
"merged": [ids], "call_intents": [ids] }`, ids only. A recording
uploaded later for one of those unused Call clicks is dropped (`POST /api/bd/recorder/calls` answers
`result` `ignored`).

```json
{ "ok": true, "deleted": 11, "people": 2 }
```

### Likely duplicate BD accounts (#811)

Since 2026-12-02 the Admin page calls these routes, in its Duplicate companies section (/bd/admin.html#ad-s-dupes),
for `can.merge_companies`: the pairs with Merge and Not the same, and Recently merged with an Undo merge each.
The Contacts page dropped the Possible duplicates filter and To tidy's Duplicates card that used to lead
to them, and never calls them; a merge shows on Contacts the next time it loads its accounts (Hanz).

Two BD accounts that are one company are merged into one, or kept apart for good (#802 Q21, Q33, Q36).
All four routes are the assistant's, the BD admin's and the super admin's (`can.merge_companies`);
anyone else is 403. Nothing merges on its own: no background job, startup hook or read merges, only
a person pressing Merge. The paths sit under `/api/bd/contacts/`, so the proposal tool's audit log
records each read by its path (the hints carry phone numbers). The examples use the fixture seed.

**The rule.** Two accounts are a **likely pair** when their **cleaned names** are equal. Cleaning lowers
the case, drops punctuation (and `&` or `and` between words), spells out short forms (`Const.` is
Construction, `Mfg.` Manufacturing, `Bros.` Brothers, `Mech` Mechanical, and the like), drops company
endings at the end (LLC, Inc, Co, Corp, Ltd, Company, Corporation, LLP, PC and the like; never the last
word) and joins the words, so `Kaw-Point` and `Kaw Point` are one name. A name with nothing left never
pairs. A shared phone, or a shared email domain that is not a free mail domain (gmail.com, yahoo.com,
outlook.com, comcast.net and the others the code lists), among the people at the two accounts who are
not archived, is a **hint** shown with the pair; a hint alone never makes a pair. An Unconfirmed email or
phone (#1070) is no hint. A pair is listed only
when at least one of the two has a BD person who is not archived (they are likely duplicate BD
accounts, and the BD tab shows that one): two maintenance-only accounts, or two with nobody, are never
listed. An account merged away, an Archived account (on either side, #1019), and a pair kept separate,
is never listed.

#### `GET /api/bd/contacts/accounts/duplicates` (assistant)

Query: `limit`, `offset`. `{ "ok": true, "total": N, "items": [Pair], "merges": [Merge] }`. A pair's `a` is
the account with the lower id; pairs come in cleaned-name order, then by id. An Archived account is in no
pair, on either side (#1019, spec #1009 decided 16: it cannot be merged until it is restored). `people_count` counts the
people who are not archived, BD and maintenance alike (all of them move in a merge). `merges` is the
"Recently merged" list: the latest 10 merges Undo may still take, newest first: not undone, and the
survivor neither merged on nor archived since (Undo would refuse either; a merge into an account
archived since is listed again once it is restored). A Merge here has the same shape as the
merge route's answer; `people_count` is the survivor's people now.

```json
{
  "ok": true,
  "total": 2,
  "items": [
    { "a": { "id": 12, "name": "Cottonwood & Sons Paving", "city": "Olathe", "people_count": 1 },
      "b": { "id": 13, "name": "Cottonwood Sons Paving Co.", "city": "Olathe", "people_count": 1 },
      "hints": { "phones": [], "email_domains": ["cottonwoodpaving.example.com"] } },
    { "a": { "id": 10, "name": "Prairie Ridge Builders LLC", "city": "Overland Park", "people_count": 1 },
      "b": { "id": 11, "name": "Prairie Ridge Builders, Inc.", "city": "Overland Park", "people_count": 2 },
      "hints": { "phones": [], "email_domains": ["prairieridge.example.com"] } }
  ],
  "merges": []
}
```

That is the fixture seed. Cedar Creek Concrete and Cedar Crest Concrete share a phone and an email domain
but not a cleaned name, so they are not a pair. A merge in `merges`:

```json
{ "id": 41, "account": { "id": 12, "name": "Cottonwood & Sons Paving" }, "into": { "id": 13, "name": "Cottonwood Sons Paving Co." }, "name_before": "Cottonwood Sons Paving Co.", "people": 1, "people_count": 2, "at": "2026-11-04T10:30:00-06:00", "by": { "id": 3, "name": "Casey Moret" } }
```

#### `POST /api/bd/contacts/accounts/{id}/merge` (assistant)

`{id}` is the account merged away. Body `{ "into": the surviving account's id, "name_from": the id of the
account whose name the survivor keeps }`: which account survives and which name it keeps are two
choices, both sent (`name_from` is `{id}` or `into`). Refused, changing nothing: 400 `fields.into`
`"Pick the account to merge into."` (missing, or not a whole number; `11.0` is read as `11`, as Add
contact reads a company id) or `"Pick another account."` (itself);
400 `fields.name_from` `"Pick one of the two names."`; 404 `"That company does not exist."` (either
account); 409 `"This account is already merged into another."`; 409 `"That account was merged into
another, so nothing can merge into it."`; 409 `"Restore <Company> first."` when either account is an Archived account
(#1019, spec #1009 decided 16; it names the archived one, `{id}` first when both are). Any two accounts
that are not archived may be merged, listed as a pair or not.

In one transaction, with both accounts locked first (Add contact, a contact's company change and the
import read an account with a lock that waits for a merge in flight, then follow it, so a person added
at that moment never lands on the hidden account): **every person** at `{id}` moves to `into` (BD
and maintenance, archived too, so nobody is left on a hidden account), each **keeping their own
owner** (Q33); their history, tasks and recommendations point at the person, so they follow. The
survivor takes the picked name. `{id}` is not deleted: it is marked merged into the survivor, with who
and when, and the account list, search and the type-ahead never show it again. Add contact and the
import never put a person on it: its name or id leads to the account it was merged into, and nobody
can edit it (`PATCH /api/bd/companies/{id}` is 409). When the survivor takes `{id}`'s name, its old
name still leads to it (Add contact above). One event,
`company_merged`, by the caller, with no contact: `{ "company_id", "into", "name_from", "name_before",
"name_after", "contacts": [ids moved], "people" }`. Ids and account names only, never a person's
name, phone or email.

**No star moves with the merge (#1010, #1015).** Accounts have no star; the old `companies.starred_by` /
`starred_at` / `starred_contact_id` columns are left as they are. **Primary contacts** are a flag on the
person, so the people moved keep theirs and the survivor's keep theirs (it may then have several). Undo
ignores the `"star"` and `"lead"` keys an older merge event holds.

```json
{ "into": 11, "name_from": 10 }
```

```json
{ "ok": true, "merge": { "id": 41, "account": { "id": 10, "name": "Prairie Ridge Builders LLC" }, "into": { "id": 11, "name": "Prairie Ridge Builders LLC" }, "name_before": "Prairie Ridge Builders, Inc.", "people": 1, "people_count": 3, "at": "2026-11-04T10:30:00-06:00", "by": { "id": 3, "name": "Casey Moret" } } }
```

`people` counts the people moved who are not archived; `people_count` the survivor's people now ("Merged.
Prairie Ridge Builders LLC now has 3 people.").

#### `POST /api/bd/contacts/accounts/merges/{id}/undo` (assistant)

`{id}` is the merge's `id`. Every merge can be undone, with no time limit, by anyone who may merge. It
moves back exactly the people that merge moved, restores the survivor's name if the merge changed it,
and clears the mark; anyone added to the survivor since stays there, and anyone it moved who was
deleted for good since (#853) is simply not there to move back. `{ "ok": true, "undone": { "id",
"account": { "id", "name" }, "into": { "id", "name" }, "people" } }`, and one `company_merge_undone` event
`{ "merge_id", "company_id", "into", "people" }`. Refused, changing nothing: 404 `"That merge does not
exist."`; 409 `"This merge is already undone."` (a second press, and so too once the account was merged
again after an undo); 409 `"Something changed since this merge, so it can't be undone."` (a person it
moved is no longer at the survivor, because they moved company or the survivor was merged on with them;
the survivor was renamed after the merge renamed it; or the account's mark is no longer this merge's);
409 `"Restore <Company> first."`, naming the survivor, when the survivor was archived since (#1019: Undo would put
people back on a live account straight out of a sleeping one; restore it first). The changed-since check
comes first, so a merge Undo can never take says that, not "Restore first".
The people it moves back keep their Primary contact flag as it is now (#1015). The `"star"` key (the
account's own star, before #1010) and the `"lead"` key (a Starred contact an older merge carried, before
#1015) an older merge event holds are ignored: Undo changes nothing about primaries.

#### `POST /api/bd/contacts/accounts/duplicates/keep` (assistant)

Not the same (the Admin page's button; the route keeps its old name). Body `{ "accounts": [id, id] }`, two different accounts (else 400 `fields.accounts`
`"Pick two different accounts."`; an unknown one is 404 `"That company does not exist."`; one merged
away is 409 `"This account is already merged into another."`). The pair is recorded once, lower id
first, and never listed again. Pressing it again changes nothing and answers the first decision.

```json
{ "ok": true, "kept": { "a": { "id": 10, "name": "Prairie Ridge Builders LLC" }, "b": { "id": 11, "name": "Prairie Ridge Builders, Inc." }, "decided_by": { "id": 3, "name": "Casey Moret" }, "decided_at": "2026-11-04T10:30:00-06:00" } }
```

### Companies (#808)

#### `GET /api/bd/companies` (any BD role)

Add contact's company type-ahead. Query: `q`, `limit`, `offset`. A company matches when its cleaned
name starts with the cleaned `q`, or one of its later words does (`ridge` finds Prairie Ridge, `idge`
finds nothing; a `q` that cleans to nothing lists every company). Ordered by name, any case. An account
merged away (#811) is never listed; every other company answers as it did.
`contact_count` counts the company's people; an Archived account (#1017) counts 0.

```json
{ "ok": true, "total": 1, "items": [{ "id": 16, "name": "Bluestem Logistics", "city": "Lenexa", "industry": "Warehousing", "contact_count": 3, "created_at": "2026-11-04T09:00:00-06:00" }] }
```

#### `GET /api/bd/companies/{id}` (any BD role)

The company and everyone there, in id order, as ContactCompact:
`{ "ok": true, "company": Company, "contacts": [ContactCompact] }`. An Archived account (#1017) lists its
people too: the archive is the whole company's, so they sleep together (its `contact_count` is 0, as in
the type-ahead). An unknown id is 404 `"That company does not exist."`.

#### `POST /api/bd/companies` (salesperson, assistant)

`{ "name", "city"?, "industry"? }`. Always a new company (merging accounts is a later ticket); the
people already at a company with the same cleaned name come back as `possible_duplicates`. A blank
name is 400 `"Type the company name."`. The name, `city` and `industry` stop at 200 characters, as through
Add contact (400 `"Keep this to 200 characters or fewer."`).

```json
{ "ok": true, "company": { "id": 19, "name": "Juniper Hollow Dental", "city": "Lenexa", "industry": "Healthcare", "contact_count": 0, "created_at": "2026-11-04T10:40:00-06:00" }, "possible_duplicates": [] }
```

#### `PATCH /api/bd/companies/{id}` (salesperson, assistant)

Any of `name` (blank is 400 `"A company needs a name."`), `city`, `industry` (text or `null`). A
rename moves the cleaned name with it, so the duplicate check and Add contact find the new name.
The same 200-character limits as `POST`. `{ "ok": true, "company": Company }`. An account merged away
(#811) is refused, changing nothing: 409 `"This account is already merged into another."`; it stays as
it was until Undo brings it back.

### Admin (#809)

BD's Admin page, separate from the proposal tool's own Admin page. Its People table is **BD's logins
only** (`bd.users`): adding, changing or turning off a BD login never touches the proposal tool's
profiles, roles, sidebar settings or Special permissions, and the tool's Admin page never touches a BD
login. A proposal-tool admin has no BD role until a BD admin adds them here, like anyone else.
"Run Friday batch now" (`POST /api/bd/admin/weekly/run`) is under This Week above.

#### `GET /api/bd/admin/users` (admin)

Every BD login, turned-off ones too, in id order. Paged by `limit` and `offset` like every other list.
Each item also says whether the person has connected Gmail for follow-up drafts (the People table's
"Gmail" column): `gmail` is `{ "email", "connected_at" }` while the connection is live, else `null`.
Never a token. Only this list carries `gmail`; the POST and PATCH answers below do not. Every item (and the
POST and PATCH answers) carries `pace_start`: the day that person's pace counts from, `YYYY-MM-DD`, or `null`
for January 1 (#941), and `done_before_crm`: their Done before the CRM, a whole number, 0 when unset (#1014).
Only the Admin routes carry them; `/api/bd/me`'s user does not.

```json
{ "ok": true, "items": [{ "id": 1, "name": "Avery Quill", "email": "avery.quill@example.com", "role": "salesperson", "active": true, "last_seen_at": "2026-11-04T08:12:00-06:00", "pace_start": "2026-11-23", "done_before_crm": 20, "gmail": { "email": "avery.quill@example.com", "connected_at": "2026-11-04T09:30:00-06:00" } }, { "id": 3, "name": "Casey Moret", "email": "casey.moret@example.com", "role": "assistant", "active": true, "last_seen_at": "2026-11-02T08:30:00-06:00", "pace_start": null, "done_before_crm": 0, "gmail": null }], "total": 2 }
```

#### `POST /api/bd/admin/users` (admin; a super admin to add an admin)

`{ "email", "role", "name"? }`. The email is trimmed and lower-cased and must be an address the
proposal tool's sign-in lets in (its allowed domain), else 400 `{"email": "Use a @<domain> address."}`;
one longer than 254 characters is 400 `{"email": "Use at most 254 characters."}` (#809).
`role` is one of the five BD roles (400 `"Pick a role."`). `name` is optional text of at most 120
characters; without it the name comes from the email (`nell.ash@...` is "Nell Ash"). Someone who
already has a BD login, turned off or not, is 409 `"That person already has a login."`. Only a
`super_admin` may add an `admin` or `super_admin` (403 `"Only a super admin can add an admin."`: an
admin a plain admin made could never be changed again).

```json
{ "email": "nell.ash@example.com", "name": "Nell Ash", "role": "salesperson" }
```

```json
{ "ok": true, "user": { "id": 8, "name": "Nell Ash", "email": "nell.ash@example.com", "role": "salesperson", "active": true, "last_seen_at": null, "pace_start": null, "done_before_crm": 0 } }
```

#### `PATCH /api/bd/admin/users/{id}` (admin; a super admin to change an admin)

Any of `role`, `active` (true or false; false turns the BD login off, and every BD route then answers
403 "Your BD login is turned off. ..."), `name` (1 to 120 characters), `pace_start` (#941: the day this
person's pace counts from, a real `YYYY-MM-DD` of 1900 or later, nothing around it; `null` or `""` clears it, which
means January 1; anything else is 400 `{"pace_start": "Use a real date like 2026-12-07, or leave it empty."}`
and nothing is saved; BD Admin's "Pace counts from" control), `done_before_crm` (#1014: a whole number from 0
to 10000; `5.0` is 5; `null` or `""` is 0; anything else, `true` and `"20"` included, is 400
`{"done_before_crm": "Use a whole number from 0 to 10000, or leave it empty."}` and nothing is saved; BD
Admin's "Done before the CRM" box). A change to `pace_start` or `done_before_crm` is logged on the person
(`user_changed`, `{"user_id", "changes": {"done_before_crm": {"from": 0, "to": 20}}}`) like any other field. **Nobody changes their own role
or sign-in** (403 `"You can't change your own role or sign-in."`; your own name is fine). Changing a
login that is an admin's, or making someone an admin, needs a `super_admin` (403 `"Only a super admin
can change an admin."`). An unknown id is 404 `"That user does not exist."`. A field that does not
change is not logged.

```json
{ "role": "manager", "active": true }
```

```json
{ "ok": true, "user": { "id": 4, "name": "Devon Hale", "email": "devon.hale@example.com", "role": "manager", "active": true, "last_seen_at": "2026-10-30T16:15:00-05:00", "pace_start": null, "done_before_crm": 0 } }
```

#### `PUT /api/bd/admin/settings` (admin)

Send only the keys to change. `weekly`, `default_frequency` and `tries_before_email` are **merged** into what is there (send
`{"weekly": {"new_count": 6, "followup_count": 4}}` and the run day, hour and on/off stay). The result
is checked as a whole before anything is kept; a bad PUT changes nothing and is 400 with `fields`
(one field: its own sentence as the message; several: `"Some settings need fixing."`):

- `weekly.new_count` and `weekly.followup_count` whole numbers 0 to 10 that **add up to 10**;
  `run_day` `friday`, `saturday` or `sunday` (the run builds next week's list), `run_hour` 0 to 23,
  `enabled` true or false; else "Pick Friday, Saturday or Sunday, an hour from 0 to 23, and on or off."
- `bd_cadence` `weekly`, `monthly` or `quarterly`, else "Pick weekly, monthly or quarterly.";
  `default_frequency.maintenance` 1 to 52 (a sent `default_frequency.bd` is ignored);
  `weekly_meeting_goal` 0 to 50; `ai_enabled` true or false.
- `tries_before_email.bd` and `tries_before_email.maintenance` (#994): the Unanswered tries before the
  No-answer email, each a whole number from 1 to 5, else "Use a whole number from 1 to 5." (in `fields` as
  `tries_before_email`). Other keys inside it are ignored. A stored value that is not a whole number 1 to 5
  is read as the default.
- `lead_sources`, `industries`, `stages`, `account_types`: at least one value, no blanks, no repeats
  (any case) ("Keep at least one value, each one different."). Each list holds **at most 100 values of
  120 characters or fewer**, else "Keep at most 100 values of 120 characters or fewer." (every role
  loads these on every page).
- Read-only keys (`interaction_kinds`, `touch_kinds`, `call_outcomes`, `timezone`,
  `maintenance_touch_days`) and unknown keys (the retired `non_dsbc_website_min` and
  `system_lead_sources` among them) are ignored.

The Friday worker reads the same settings, so a new `weekly.run_day` or `run_hour` moves the next
Friday batch at once (it still runs only where `BD_WEEKLY_ENABLED` is on).

```json
{ "bd_cadence": "monthly", "default_frequency": { "maintenance": 3 }, "lead_sources": ["Current Account", "DSBC Sales", "Website Lead", "Other/Misc", "Trade Show"] }
```

Response: `{ "ok": true, "settings": Settings }`.

```json
{ "ok": false, "error": "bad_request", "message": "New people and follow-ups must add up to 10.", "fields": { "weekly": "New people and follow-ups must add up to 10." } }
```

#### `GET /api/bd/admin/telephony` (admin)

Whether a phone system is connected. It reads only **whether** `BD_TELEPHONY_PROVIDER`,
`BD_QUO_API_KEY` and `BD_QUO_WEBHOOK_SECRET` are set, the time of the provider's latest integration
event, the provider's count of integration events (`events`) and the count of open unmatched calls.
It never answers a key or a secret. `provider` is
`"null"` when none is set (`"No phone system connected yet."`); `quo` is connected when both its key
and its webhook secret are set (`"Quo is connected."`, else `"Quo is picked, but its API key or webhook
secret is not set."`); any other provider is `"This phone system is not supported yet."`.

```json
{ "ok": true, "telephony": { "provider": "null", "connected": false, "last_event_at": null, "events": 0, "unmatched_open": 1, "message": "No phone system connected yet." } }
```

#### `GET /api/bd/admin/unmatched-calls` (assistant, admin)

Calls and texts whose number matched no contact, as UnmatchedCall, in id order. Query: `status`
(`open` (default) | `attached` | `dismissed` | `all`; anything else is 400), `limit`, `offset`.

#### `POST /api/bd/admin/unmatched-calls/{id}/attach` (assistant, admin)

Puts the call on a contact's timeline (and, with `"save_number": true`, stores the number on the
contact: a US number as `816-555-0110`, another country's whole, as its E.164 `+442079460958`). `contact_id` is required (400 `"Pick a contact."`; an unknown one is 404 `"That contact does
not exist."`). `outcome` (optional): how the call went, `answered` | `voicemail` | `no_answer`, as the
assistant says (400 `"Pick how the call went."` otherwise). Without it, a recorded call (#846) takes
the outcome the recorder's rule gave it, and any other call counts as `answered` only when it lasted
**60 seconds or more**, else `no_answer`: a 40-second voicemail must never count as a live
conversation. A recorded call is filed as the person whose recorder sent it (`user`); any other is
filed with no person. A text keeps no outcome. The attach closes no weekly task (only Done does,
#1011) and suggests no next step. An unknown call
is 404 `"That call does not exist."`; one already attached or dismissed is 409 `"That call was already
handled."`; one the phone system has already put on a timeline is 409 `"That call is already on a
contact's timeline."`.

```json
{ "contact_id": 32, "save_number": true, "outcome": "answered" }
```

```json
{ "ok": true, "unmatched_call": { "id": 801, "status": "attached" }, "interaction": { "id": 109, "contact_id": 32, "contact": { "id": 32, "name": "Wes Calder", "company": { "id": 18, "name": "Osage Plains Brewing" } }, "kind": "call", "direction": "in", "counts_as_touch": true, "occurred_at": "2026-11-03T16:42:00-06:00", "duration_s": 95, "outcome": "answered", "summary": "Caller asked about a quote for a shop floor.", "transcript": null, "recording_url": null, "provider": "quo", "external_id": "QX-0002", "user": null } }
```

#### `POST /api/bd/admin/unmatched-calls/{id}/dismiss` (assistant, admin)

The same 404 and 409 as attach.

```json
{ "ok": true, "unmatched_call": { "id": 801, "status": "dismissed" } }
```

#### `POST /api/bd/admin/import` (salesperson, assistant, admin)

A manager gets 403 (and `can.import` is false for them). A **salesperson's** upload gives every
contact it adds to that salesperson, whatever the Owner column says, and makes nobody a co-owner, so
a salesperson can never hand contacts to someone else. A known contact that already has an owner keeps
it (one with no owner gets the uploader), and the meetings the file logs are in the uploader's name.
An assistant's or admin's upload follows the Owner column (a blank or unknown owner goes to the first
active salesperson). The history lists everyone's imports.

`multipart/form-data`: `file` (the workbook `.xlsx` or a `.csv`) and `dry_run` (`true` first, then
`false` for "Import now"; anything but `false`, `0`, `no` or `off` is a dry run). Reads "Business
Development Accounts" and "Maintenance Accounts" (header row 5, or the first of rows 1 to 15 that
names the company and the contact), trims spaces and non-breaking spaces from company names, splits
`Avery/Greg` into owner and co-owner, and turns meeting and Maintenance touch dates into `meeting`
interactions. Idempotent on (normalized company, lower-case email), or (normalized company, name) for a
row with no email. A contact's Unconfirmed email or phone (#1070) reads as blank here: a re-import of the
row the person came from (no email) still finds them, the same row with that same address typed in finds
them too, and neither value makes a new row a "Same email" or "Same phone" possible duplicate. Re-importing keeps edits made in
the app: the server remembers what the import last wrote to each field, and a field changes only
when the file differs from the contact and either the import never wrote that field or the sheet now
holds a different value than last time. A next step that a touch on or after its date already met is
never brought back. Nobody at an **Archived account** is added or changed (#1017, #1019): a row matching a
person there, and a new row whose company (by its cleaned name, as Add contact finds it) is one, are both
counted in `skipped`, in the dry run and the real run alike, and nothing is written for them. The Admin
page's Skipped tooltip says so.

**Limits.** The file is at most **10 MB**: 413 `{"error": "bad_request", "message": "That file is too
big. The limit is 10 MB.", "fields": {"file": "Pick a smaller file."}}`, refused while the upload
streams, before it is parsed. An `.xlsx` is a zip, and its own directory is checked before it is
opened: at most 200 MB unpacked in all, at most 20 MB in any one part, and a part over 1 MB at most
100 times its packed size, else 413 `"That workbook is too big to read."`. Another file type is 400
`"Pick an .xlsx or .csv file."`; a file that cannot be read is 400 `"That file could not be read. Save
it as an .xlsx workbook or a .csv and try again."`; no file is 400 `"Pick a file to import."`. A bad
upload records nothing.

A dry run and a real run both record an Import (see Import above) and answer `{ "ok": true, "import":
Import }`; only a real run keeps the contacts and interactions it adds.

#### `GET /api/bd/admin/imports` (salesperson, assistant, admin)

`{ "ok": true, "items": [Import], "total": N }`, newest first, paged by `limit` and `offset`.

### Call recorder (#846)

A small app on a salesperson's computer (the **Call recorder**, #847) records a call they started from
the CRM's **Call** button, turns it into a transcript on that computer, deletes the audio and sends
the transcript here. Only calls started from a Call button are recorded: each Call click records a
**call intent**, and the recorder records only after one from the last **2 minutes**. Each recording
uses up exactly one intent, so clicking Call again (after a ring-out, say) makes a second recording.
A double click (the same number within 3 seconds) is one intent, and an intent made before one of the
person's recordings was filed (the first of two clicks, or one made while the recorder was busy) is
never handed out afterwards. Audio never reaches the CRM.

**One Call click, one call.** The after-a-call sheet still opens on a Call click. Whether the person
saves it before or after the recording arrives, the timeline gets one call and the weekly count one
touch: a recording that arrives second joins the call the person logged on that contact since the
click (it gains the transcript, the measured `duration_s`, `provider` and `external_id`; the person's
outcome and words stay), and a sheet saved second, within 30 minutes of the recording, changes the
recorded call to the person's outcome and words instead of adding a row (`POST
/api/bd/contacts/{id}/interactions` answers with that call). This happens once per intent. An entry
dated before the click is another call.

The recorder signs its two routes with a **recorder key** (`Authorization: Bearer <key>`), not a
Google sign-in: `main._AUTH_PUBLIC_PATHS` opens exactly `/api/bd/recorder/intent` and
`/api/bd/recorder/calls` past the proposal tool's gate, and BD checks the key itself. A key acts as its
person on those two routes only; on any other route it is a bad sign-in (the tool's 401). Without a
key, or with a malformed header, it is 401 `"Send the recorder key."`; an unknown key 401 `"That
recorder key is not valid."`; a turned-off one 401 `"That recorder key is turned off. Ask the BD admin
for a new one."`; a key whose person's BD login is off 403 `"Your BD login is turned off. ..."`. Every
good request marks the key as seen: the recorder's **heartbeat**. Nothing logs a key or a word of a
call.

**The computer's name (#852).** The recorder may name its computer on either route with
`X-Recorder-Computer: <name>` (the Windows recorder sends Windows' computer name on every request).
The CRM keeps the latest name per key when it is 1 to **64 plain printable characters** (ASCII, after
trimming); a missing, longer or unprintable name is ignored, keeps the name already kept, and never
fails the request. The name is never logged. It is what the BD header's recorder chip and BD Admin's
Call recorders list show.

RecorderKey (never the key or its hash; `hint` is its first characters, to tell keys apart):

```json
{ "id": 3, "user": { "id": 1, "name": "Avery Quill" }, "label": "Avery's office PC", "hint": "twrec_Q2xk", "active": true, "created_at": "2026-11-04T09:00:00-06:00", "last_seen_at": "2026-11-04T10:05:12-06:00", "turned_off_at": null, "status": "connected", "computer_name": "AVERY-PC" }
```

`status` (#852) is how its recorder is doing: `connected` (seen in the last 30 seconds),
`not_running` (seen before, not lately: installed, not running), `never_connected` (never seen: not
installed yet) or `turned_off` (the key is off, whenever it was last seen). `computer_name` is the
latest name its recorder reported (`X-Recorder-Computer`), or `null` when it never sent one.

CallIntent:

```json
{ "id": 41, "contact_id": 21, "contact": { "id": 21, "name": "Dana Whitlow", "company": { "id": 10, "name": "Prairie Ridge Builders LLC" } }, "phone": "913-555-0101", "created_at": "2026-11-04T10:05:00-06:00" }
```

#### `GET /api/bd/admin/recorder-keys` (admin)

Every recorder key, turned-off ones too, in id order, as RecorderKey. Paged by `limit` and `offset`.

#### `POST /api/bd/admin/recorder-keys` (admin; only the super admin makes one)

`{ "user_id", "label" }`: whose recorder, and a name for the computer (1 to 120 characters). Bad fields
are 400 for any admin (`{"user_id": "Pick a person."}`, `{"label": "Name the computer, e.g. Avery's
office PC."}`); then anyone but the super admin is 403 `"Only the super admin can make or turn off a
recorder key."`; an unknown person is 404 `"That user does not exist."` and a turned-off login 400
`{"user_id": "<Name>'s BD login is turned off."}`. The answer carries the **key itself, once**; only
its SHA-256 is stored, so it can never be shown again (make a new one and turn the old one off).

```json
{ "user_id": 1, "label": "Avery's office PC" }
```

```json
{ "ok": true, "key": "twrec_Q2xkM3VtYmVyLXRoaXMtaXMtbWFkZS11cC1rZXktdGV4dA", "recorder_key": { "id": 3, "user": { "id": 1, "name": "Avery Quill" }, "label": "Avery's office PC", "hint": "twrec_Q2xk", "active": true, "created_at": "2026-11-04T09:00:00-06:00", "last_seen_at": null, "turned_off_at": null, "status": "never_connected", "computer_name": null } }
```

#### `POST /api/bd/admin/recorder-keys/{id}/turn-off` (admin; only the super admin turns one off)

The key stops working at once (its row is kept). An unknown key is 404 `"That recorder key does not
exist."`, then anyone but the super admin 403 as above. Turning off a key that is off changes nothing.
Answers `{ "ok": true, "recorder_key": RecorderKey }`.

#### `POST /api/bd/contacts/{id}/call-intents` (salesperson)

A Call click on This Week or the contact page, sent beside the `tel:` link (which dials as before):
"the signed-in person is calling this contact now". Body `{ "phone"? }`, the number dialled (text, at
most 40 characters; without it, the contact's own). An unknown contact is 404. The answer carries the
person's recorder state too, so the page can warn at once.

```json
{ "ok": true, "call_intent": { "id": 41, "contact_id": 21, "contact": { "id": 21, "name": "Dana Whitlow", "company": { "id": 10, "name": "Prairie Ridge Builders LLC" } }, "phone": "913-555-0101", "created_at": "2026-11-04T10:05:00-06:00" }, "recorder": { "state": "off", "last_seen_at": "2026-11-04T09:12:40-06:00", "computer_names": ["AVERY-PC"] } }
```

#### `GET /api/bd/me/recorder` (any BD role)

Is the signed-in person's recorder running, and on which computer? `state` is `none` (no key that is
on: nothing to warn about), `on` (one of their keys was seen in the last 30 seconds) or `off` (the Call
button shows "Recorder is off: this call won't be recorded"; the call still dials). `last_seen_at` is
when one of their keys that is on was last seen (`null` when none ever was). `computer_names` (#852):
when `on`, the names of the computers it runs on (their keys seen in the last 30 seconds), latest
first; when `off`, the name of the newest key's computer that reported one (a key whose recorder
never sent a name is skipped); `[]` when `none` or when no recorder of theirs ever sent a name. The pages read it when they start, every 20 seconds while the tab is shown
and the person has a key (on a page with the recorder chip, also while the state is `none`, so a key
made and a recorder set up while the page is open turn the chip green), when the tab is shown again,
and in every Call click's answer.

The BD header's **recorder chip** (#852, every BD page, for a person with `can.send`) is drawn from
it: **Recorder connected** (`on`), **Recorder not connected** (`off`, with "last seen <date, time>" or
"never connected") or **Recorder not set up** (`none`). Clicking it says what to do, naming the
computer when one is known.

```json
{ "ok": true, "recorder": { "state": "on", "last_seen_at": "2026-11-04T10:05:12-06:00", "computer_names": ["AVERY-PC"] } }
```

#### `GET /api/bd/recorder/intent` (recorder key; no sign-in)

The recorder's poll and its heartbeat, every few seconds **all the time it runs**: while it is idle,
and also while it records a call and while it transcribes one. It records a new `call_intent` while it
transcribes an earlier call (calls placed back to back are each recorded), and ignores one only while
it records a call whose sound it has already heard; a new intent before any call sound ends that
recording as a no-answer with no words and records the new one. A recorder that stops polling while
busy reads as off after 30 seconds, and the Call button warns. Answers the key's person and their **latest unused call intent from the last 2 minutes** that
no later-filed recording has retired, or `null`. Another person's click is never theirs.

```json
{ "ok": true, "user": { "id": 1, "name": "Avery Quill" }, "call_intent": { "id": 41, "contact_id": 21, "contact": { "id": 21, "name": "Dana Whitlow", "company": { "id": 10, "name": "Prairie Ridge Builders LLC" } }, "phone": "913-555-0101", "created_at": "2026-11-04T10:05:00-06:00" } }
```

#### `POST /api/bd/recorder/calls` (recorder key; no sign-in)

A finished call. `recorder_call_id` (the recorder's own id for it, 1 to 200 characters; never reuse
one on that computer, a UUID is best), `intent_id` (the call intent it was recorded for, or `null`),
`started_at` and `ended_at` (ISO 8601; the end not before the start, at most a day later, and neither
more than 5 minutes ahead of the CRM's clock: 400 `"That time is in the future. Check the computer's
clock."` in `fields`, which the recorder retries rather than drops, as the same call is taken once the
clock is right), `segments` (at most 2,000: `speaker` `me` or `them`, `start` and `end` in seconds from the
start, `text` of at most 1,000 characters) and `speech_seconds` (`{ "me", "them" }`; read from the
segments when it is left out). Anything malformed is 400 with `fields` and files nothing. The body is
read only after the key is checked, and at most **3 MB** of it: a bigger one is 413 (`"That call is
too big to send. The limit is 3 MB."`); a body that is not JSON is 400 `"The request body is not
valid JSON."`.

**Idempotent** on (`treadwell-recorder`, the key's person and `recorder_call_id`) through
`integration_events` (event id `"<user id>:<recorder_call_id>"`): the same call sent again by the same
person answers what the first did, with `"duplicate": true`; another person's recorder may use the
same id. With a **usable intent** (the key's person's, not used yet) the call is filed on the intent's
contact as an Interaction: `kind` `call` (or `voicemail`), `direction` `out`, `duration_s` from the two
times, `provider` `treadwell-recorder`, `external_id` `"<user id>:<recorder_call_id>"`, `user` the
key's person, `summary` `null` (the call summary, #848, writes it), `recording_url` `null`, and
`transcript` one line per turn, in time order, labelled with first names (`"Avery: ...\nDana: ..."`).
It counts as a logged call does (and, like one, leaves this week's row open: only Done closes it,
#1011), and uses the intent up. When the person
already logged that call from the after-a-call sheet, the recording joins it instead (see "One Call
click, one call" above; `result` `interaction_updated`, `outcome` the person's). Without a usable
intent it lands in the **unmatched calls** (`provider` `treadwell-recorder`, direction `out`, the other
side labelled `Them`, `from_e164` the number of the intent it named when that intent was the person's
own, used up or too old), keeping who recorded it and its outcome so it can be attached.

How the call went is decided here from the other side's **opening** (what they said before the
salesperson first spoke, or their first turn when the salesperson said "Hello?" first; a "voicemail"
or "not available" said later in a back-and-forth is part of the talk), and a person changes it with
`PATCH /api/bd/interactions/{id}`:
- a voicemail greeting in their opening ("leave a message", "after the tone", "voicemail", "mailbox")
  while they spoke under 45 seconds: **voicemail** when the salesperson spoke after it, else
  **no_answer**;
- the network in their opening saying the call did not get through ("not available", "not in
  service"): **no_answer**;
- otherwise **answered** (a touch) when the other side spoke 3 seconds or more, else **no_answer** (a
  call that drops after a "Hello?").

```json
{ "recorder_call_id": "PC1-2026-11-04-0007", "intent_id": 41, "started_at": "2026-11-04T10:05:09-06:00", "ended_at": "2026-11-04T10:06:44-06:00", "segments": [{ "speaker": "me", "start": 0.5, "end": 3.0, "text": "Hi Dana, it's Avery at Treadwell." }, { "speaker": "them", "start": 3.2, "end": 9.0, "text": "Oh hi Avery. Call me after the 15th." }], "speech_seconds": { "me": 12.0, "them": 31.6 } }
```

```json
{ "ok": true, "result": "interaction_created", "duplicate": false, "outcome": "answered", "interaction_id": 1102, "unmatched_call_id": null }
```

`result`: `interaction_created` | `interaction_updated` (joined to the person's own log) | `unmatched` |
`ignored` (the intent was a Call click, not used yet, on a contact deleted for good since, #853: the
call is dropped, with no unknown call and no words kept; the integration event keeps its result, so a
resend answers the same).

### The call summary (#848; no route)

Claude reads a recorded call's transcript and writes the call's `summary` and its next step. Nothing
calls a route for it: a worker in the app (`backend/bd/call_summary_worker.py`, started from
`main.py`'s startup hooks, the rules in `backend/bd/call_summary.py`) picks, one at a time and oldest
first, every call with `provider` `treadwell-recorder`, a transcript and no `summary` (a person's own
words on the call are its summary, so it is never asked about), and runs the container's Claude CLI
through the tool's one Claude runner (no tools, no MCP servers, a scrubbed environment, the transcript
on stdin as data). The model is `BD_CALL_SUMMARY_MODEL` (default `sonnet`); `BD_CALL_SUMMARY_ENABLED`
(default on, and only with `BD_ENABLED`) turns the worker off. A call's summary shows within a minute
or so of its upload.

The reply is strict JSON, and anything else is a failure:

```json
{ "summary": "Marisa wants the sealer spec sheet.\nShe is busy until mid-month.", "outcome": "answered", "next_step": { "action": "Call Marisa about the sealer", "date": "2026-11-16", "contact_asked_for_date": true, "why": "She asked for a call after the 15th." } }
```

`summary` is two or three short lines (cut at 600 characters). `outcome` (`answered` | `voicemail` |
`no_answer`) is only checked against the call's own outcome: a disagreement is logged, and the call's
outcome never changes (a person changes it with `PATCH /api/bd/interactions/{id}`). `next_step` is
`null` (nothing is written for the step) or an `action` with a `date` (`YYYY-MM-DD`, Central, worked
out from the call's Central date; a day before today becomes today; `null` for no day).

What is written, in one transaction:
- the call's `summary`. The contact page shows it as the call's text, on top of its Transcript toggle;
- on a call that **waits for its check** (#1096: every Recorded call filed after migration 032), the step is
  only HELD: a Recommendation `status: "held"` on the call (the Interaction's `check.held_step`). Nothing reaches
  the contact: no `next_step`, no `promised_date`, no pending suggestion is made or set aside, and no bell. Accept
  (`POST /api/bd/interactions/{id}/accept`) applies it by Option B at that moment. A call that is checked (the
  calls already in the CRM, or one accepted before Claude answered) is written as follows, at once;
- **Option B** for the step. When the contact has no step ahead (no `next_step`, a `next_step_date`
  that is past, or one a touch already met and cleared, and no `promised_date` ahead), the step
  becomes the contact's `next_step` and `next_step_date` (and `promised_date` when
  `contact_asked_for_date`), which This Week ranks on, with a Recommendation `source: "ai"`, `status:
  "confirmed"`, `decided_by: null`. When a person set a step or a promise that is still ahead, theirs
  stays and the step is a Recommendation `status: "pending"`: `GET /api/bd/contacts/{id}`'s
  `pending_recommendation`, shown under the person's step on the contact page and among This Week's
  next steps waiting to be confirmed, with Use it and Dismiss. A step the AI set itself is not a
  person's: the contact's next recorded call replaces it. A `promised_date` already past is cleared
  when the AI sets the step (a no-answer call is not a touch, so nothing else clears it), and never
  makes the AI's own step count as a person's. Every other `pending` Recommendation on the contact is
  set to `dismissed`, `decided_by: null`. The Recommendation's `reason` is the reply's `why`, else `"From the
  recorded call on Wed, Nov 4."`.

On a failure (the CLI errors or times out, no sign-in token, a limit reached, a reply that is not the
JSON above, or writing the reply fails) nothing is written on the call or the contact: the transcript stays, and the call is tried
again later, after 2, 10, 30, 60 and 180 minutes, then every 6 hours (`call_summary_runs`, migration
008). A person's words written while Claude ran win, and a call whose run is still queued when a person writes
its summary is marked done unchanged without asking Claude (#1098). A reply to a transcript a person changed while
Claude ran is not written: the call is asked about again from the transcript as it is now (#1098). Redo summary
(`POST /api/bd/interactions/{id}/redo-summary`) puts a call back in this queue; a failure of an attempt that was
already running when Redo reset the run is not counted, so the reset run keeps no attempts and no retry time. The logs name the call by id and a failure by its
kind, and never hold a word of the call or of the reply.

### Record a Call (#884)

A salesperson records a call made on their own phone, held on speaker, through the computer's
microphone in the browser (GLOSSARY.md "Record a Call"). On Stop the page uploads the audio first; the
call is filed on the contact as a Recorded call. The audio is kept on the tool's data volume
(`BD_RECORDINGS_DIR`), named by the call's id; its details are in `call_recordings` (migration 013; when
its transcript was made, what the recording said and when a person picked the outcome, migration 021).

#### `POST /api/bd/contacts/{id}/recordings` (salesperson)

The body is the audio itself, `Content-Type` `audio/webm`, `audio/ogg` or `audio/mp4` (codecs
allowed, e.g. `audio/webm;codecs=opus`); the query carries `recording_id` (the page's own id for this
recording, 1 to 64 letters, digits, `-` or `_`), `duration_s` (the call's length in whole seconds, at
most a day) and `started_at` (ISO 8601; a computer whose clock runs more than 5 minutes ahead of the
CRM's is never refused: its call is dated the CRM's now less its length). In this order,
before a byte of the body is read: a role that may not record is 403 (an assistant, a manager); a bad
field is 400 with `fields`; any other format is 415 `"That recording's format can't be saved. Record
it in Chrome, Edge, Firefox or Safari."`; a `Content-Length` over **24 MB** is 413 `"That recording is
too big to save. The limit is 24 MB, about 2 hours."`; a contact that does not exist is 404. Then the
body is saved, counted as it streams (413 past 24 MB), and must start like its format (else 415); an
empty one is 400 `"The recording is empty."`. Nothing is filed or kept when any of these fails.

The tool's nginx sits in front with its own body limit (`client_max_body_size 25M` in
`deploy/install-vps.sh`; the staging and prod blocks on the VPS must match it, since nginx's default of
1 MB would refuse any call over about 6 minutes). Past it the answer is nginx's HTML 413, not this JSON.
The page treats any refusal that sending again cannot fix (a 4xx other than 401, 408 and 429, nginx's
included) and a recording over 24 MB, which it never sends, the same way: the recording stays on the
page with Download (the browser's own file) and Discard.

The call is filed like a logged call: `kind` `call`, `direction` `out`, `outcome` `no_answer` (until
the transcript says how it went, `POST /api/bd/interactions/{id}/transcript`: it never counts as a live
talk or moves `last_connection_at` before then), `occurred_at` `started_at`, `duration_s`, `transcript`
and `summary` `null`, `provider`
`record-a-call`, `external_id` `"<user id>:<recording_id>"`, `user` the caller, and `recording` set. Like
any call it leaves this week's company row open (only Done closes it, #1011). **Idempotent** on (`record-a-call`, the caller,
`recording_id`): the same recording sent again answers the call it was filed as, with `"duplicate":
true`, and keeps no second copy; the same `recording_id` on another contact is 409 `"That recording was
already saved on another contact."`. Nothing about the audio or the contact is logged.

```json
{ "ok": true, "duplicate": false, "interaction": { "id": 1110, "contact_id": 21, "contact": { "id": 21, "name": "Dana Whitlow", "company": { "id": 10, "name": "Prairie Ridge Builders LLC" } }, "kind": "call", "direction": "out", "counts_as_touch": false, "occurred_at": "2026-11-04T10:05:09-06:00", "duration_s": 192, "outcome": "no_answer", "summary": null, "transcript": null, "recording_url": null, "recording": { "url": "/api/bd/interactions/1110/recording", "format": "webm", "duration_s": 192, "size_bytes": 581632, "transcribed_at": null, "outcome_picked_at": null }, "provider": "record-a-call", "external_id": "1:9f2c4e1a-5b7d-4f0e-8a3c-2d6b1e9f7a40", "user": { "id": 1, "name": "Avery Quill" } } }
```

#### `GET /api/bd/interactions/{id}/recording` (any BD role)

Play: the saved audio, `Content-Type` its format's (`audio/webm`, `audio/ogg`, `audio/mp4`), never
stored by a cache, for anyone who can see the contact's history. A `Range` request is answered 206 with
that part, so the player can seek. A call with no recording (or no such call) is 404 `"That call has
no recording."`; one whose server copy was deleted, or whose file is missing, is 404 `"This recording
is no longer on the server."`.

#### `POST /api/bd/interactions/{id}/transcript` (salesperson)

The transcript of a call made with Record a Call (#885). After the upload the page turns the recording
into text in the browser (Whisper, a pinned in-browser build: see "Whisper in the browser" below) and
sends Whisper's segments, each `start` and `end` in seconds into the recording (numbers from 0 to a
day, `end` not before `start`) and its `text` (at most 2000 characters), at most 10000 segments:

```json
{ "segments": [ { "start": 3.0, "end": 3.8, "text": "Hello?" }, { "start": 5.0, "end": 9.0, "text": "Hi Dana, it's Avery at Treadwell. Do you have a minute?" }, { "start": 9.3, "end": 12.1, "text": "Sure, what's up?" } ] }
```

Who: the person who recorded the call, or a BD admin (anyone else is 403 `"Only the person who logged
this can change it."`; an assistant or a manager is 403). A bad body is 400 with `fields.segments`; an
unknown call is 404 `"That interaction does not exist."`; a call with no recording is 404 `"That call
has no recording."`.

The server keeps the transcript on the call as **one voice track** (the phone was on speaker, so who
said what is not marked): Whisper's notes on sounds (`[BLANK_AUDIO]`, `(phone ringing)`, `*beep*`) are
dropped, and each turn (speech up to a pause of 1 second or more, or a sound such as the beep) is one
line. It decides how the call went with the **Call recorder's opening-words rule** read through the one
track, a **sentence** at a time (Whisper's segments run on from each other and can hold both voices):
the other side's opening is the first sentences, up to the first that is followed by a pause of 1
second or more or a sound, asks a question ("Hello?"), or holds a voicemail greeting or the network's
words; every later sentence is the salesperson's, and all the speech counts as someone talking. So a
voicemail greeting in the opening is `voicemail` when the salesperson spoke after it (straight after
the greeting counts) and `no_answer` when they did not; the phone network's message is `no_answer`;
otherwise 3 seconds of speech or more, in more than one sentence, is a live talk (`answered`). On the
one track "voicemail" alone is a greeting only as the first thing heard ("This is Dana's voicemail");
later it may be the salesperson's ("Did you get my voicemail?"). It is a reading of one voice and can
be wrong, which is why the after-a-call box opens on it for the person to confirm. **No speech at all is `no_answer`**, with no transcript; the
audio stays. The outcome is filed as an edit (`kind` `voicemail` for a voicemail): a live talk counts
toward the week and moves `last_connection_at`, and meets a next step due on or before the call's day.
**What a person picked wins**: once someone changed the call's outcome (`PATCH
/api/bd/interactions/{id}` with `kind` or `outcome`), a transcript that arrives later keeps their pick.
The call summary (#848) then summarises the call like a Call recorder's.

`heard` is what the recording says; `interaction` the call as filed; `step_before` the contact's next
step as it was before (the after-a-call box gives it back when the person says it was not a talk after
all). The transcript is made **once**: sent again, the call is answered unchanged, with `"duplicate":
true` and `step_before` `null`. The log names the call and the caller by id, with the number of segments,
the seconds of speech and how it went; never a word of the call.

```json
{ "ok": true, "duplicate": false, "heard": "answered", "interaction": { "id": 1110, "contact_id": 21, "contact": { "id": 21, "name": "Dana Whitlow", "company": { "id": 10, "name": "Prairie Ridge Builders LLC" } }, "kind": "call", "direction": "out", "counts_as_touch": true, "occurred_at": "2026-11-04T10:05:09-06:00", "duration_s": 192, "outcome": "answered", "summary": null, "transcript": "Hello?\nHi Dana, it's Avery at Treadwell. Do you have a minute? Sure, what's up?", "recording_url": null, "recording": { "url": "/api/bd/interactions/1110/recording", "format": "webm", "duration_s": 192, "size_bytes": 581632, "transcribed_at": "2026-11-04T10:09:40-06:00", "outcome_picked_at": null }, "provider": "record-a-call", "external_id": "1:9f2c4e1a-5b7d-4f0e-8a3c-2d6b1e9f7a40", "user": { "id": 1, "name": "Avery Quill" } }, "step_before": { "next_step": "Send the epoxy sample board", "next_step_date": "2026-11-06", "promised_date": "2026-11-05" } }
```

**Whisper in the browser.** `frontend/bd/js/bd-whisper.js` (window.BDWhisper) is the one seam between the
page and Whisper; it runs `bd-whisper-worker.js`, a module worker. That worker hears every recorded call,
so no code it runs comes from outside the tool's own origin: it loads `@huggingface/transformers@3.8.1`
from `/bd/vendor/transformers-3.8.1/transformers.min.js` (byte for byte the npm package's
`dist/transformers.min.js`, its SHA-384 pinned by a test; ONNX Runtime's JavaScript is inside it), fetches
ONNX Runtime's WebAssembly
(`https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1/dist/ort-wasm-simd-threaded.jsep.wasm`,
21.6 MB) and uses it only when its SHA-384 is the pinned one, handing it to ONNX Runtime as bytes, and
loads the English Whisper model `onnx-community/whisper-base.en` (8-bit, about 80 MB, pinned to a
revision) from Hugging Face: about 100 MB once per computer (the browser keeps both). The page decodes the recording to 16 kHz mono (the browser's own
decoder: WebM/Opus from Chrome and Edge, MP4/AAC from Safari) and hands it to the worker, so the page
keeps working while Whisper reads it, in 30-second windows; a long call (up to the 2 hours bd-record.js
allows) is given to the library 10 minutes at a time, with 5 seconds of padding on each side, so the
worker never holds every window's features at once, and each stretch of speech is kept once, in the
whole recording's time.

**Its Content-Security-Policy is the worker's alone.** The staff tool's CSP lives in nginx on the VPS (a
map keyed on the host). A dedicated worker runs under the policy on ITS OWN response, not the page's, so
only the response for `/bd/js/bd-whisper-worker.js` needs more, and every other page and file keeps
today's policy unchanged (the page starts the worker under its `script-src 'self'`, which `worker-src`
falls back to). The worker's response carries exactly:

```
default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1/dist/ort-wasm-simd-threaded.jsep.wasm https://huggingface.co https://*.hf.co
```

`'self'` is the vendored library; `'wasm-unsafe-eval'` lets ONNX Runtime compile the checked
WebAssembly; `connect-src` is the engine's one URL and the model's hosts (the model files answer 307 on
`huggingface.co` and 302 to Hugging Face's CDN on `*.hf.co`; CSP checks each hop). The audio is decoded
in the page (no `media-src` needed beyond Play's `'self' blob:`), and Cache Storage needs no directive.

### Gmail follow-up drafts

From a logged call, Claude writes a short follow-up email; the person edits it and saves it in **their
own Gmail drafts**, then sends it from Gmail themselves (GLOSSARY.md "Follow-up email draft"). **The CRM
never sends an email and never changes a Gmail setting**: its Gmail client (`backend/bd/gmail.py`) may
call only Google's token and revoke endpoints, `users.settings.sendAs.list` (to READ the default
send-as signature) and `users.drafts.create`; any other Google URL raises before a request leaves.
Scopes are exactly `gmail.compose`, `gmail.settings.basic`, `openid` and `email`.

**On or off.** The feature is on only with `BD_GMAIL_CLIENT_ID`, `BD_GMAIL_CLIENT_SECRET` and a Fernet
key in `BD_GMAIL_TOKEN_KEY`. Off, `GET /api/bd/gmail` says so (`available: false` and the reason) and
every other route here is 409 `"Gmail drafts are not set up on this server yet."`, with no Google call.

**Connecting.** Each person connects their own Gmail once. Connect answers Google's consent URL (the
authorization code flow, offline, consent asked every time, PKCE); the page sends the browser there.
Google sends it back to `GET /api/bd/gmail/callback`, which answers only with a 303 to the page Connect
was asked from, with `?gmail=<result>`. Only Google's refresh token is kept, encrypted at rest
(`gmail_connections`, migration 015), and no route ever returns or logs a token. When Google later
refuses the connection (revoked, expired, a password change), it ends: the next save is 409 `"Your Gmail
connection ended. Connect Gmail again."` and the status says the same.

Every error here that is about the connection carries `"fields": { "gmail": "<the same sentence>" }`,
so a page knows to offer Connect Gmail.

**On the pages.** The contact page (`bd-contact.js`) puts "Draft follow-up email" under each logged call
that has a `summary`, for `can.send` on a contact that is not archived; it is off, with the reason beside
it, when the contact has no email or `available` is false. With no live connection it asks "Connect your
Gmail once" and sends Connect a `return_to` of the same contact page plus `&draft=<call id>`, so the email
opens by itself when Google sends the person back. A save refused with `fields.gmail` keeps the typed
words in the tab's sessionStorage until the person is back. The header also has "Draft email", beside
Record a Call, for the same people on the same contacts, and off for the same reasons: it uses the
contact routes below (the newest call with a summary, or a check-in) and comes back from Google with
`&draft=contact`. The email pop-up both open is the shared draft pop-up (`bd-draft.js`, `window.BDDraft`,
#989), which This Week loads too; the page hands it these routes, and the pop-up asks none itself.
Every BD page says the `?gmail=` result in a
toast and takes it off the address (`bd-shared.js`, `BD.gmail`). The account menu is a "Gmail" button in
the top bar, shown while connected, with "Disconnect Gmail". BD Admin's People table has a read-only
Gmail column from the list's `gmail`.

#### `GET /api/bd/gmail` (salesperson)

The signed-in person's connection. Since #956 a connection is the PERSON's, found by their sign-in
email, and shared with the Gmail button on a project's Follow-up tab (the proposal tool's
`/api/gmail`, outside `/api/bd/`: backend/project_gmail.py): a connection made on a board shows here,
and Disconnect in either place ends it in both. `available`: the feature is on. `connected`: a live
connection. `email`: the connected Gmail address (kept after it ended too, so the page can name it).
`message`: null when connected, else the plain sentence to show: `"Gmail drafts are not set up on this
server yet."`, `"Connect your Gmail first, so the CRM can save drafts there."` or `"Your Gmail
connection ended. Connect Gmail again."`. `dropped`: true when Google ended it (Reconnect).

```json
{ "ok": true, "gmail": { "available": true, "connected": true, "email": "avery.quill@example.com", "connected_at": "2026-11-04T09:30:00-06:00", "message": null, "dropped": false } }
```

#### `POST /api/bd/gmail/connect` (salesperson)

`{ "return_to"? }`: the page to come back to: a same-origin path under `/bd/` (default `/bd/`; its
fragment is dropped), or a project's Follow-up tab on a board, `/portal.html?open=<id>&sec=followup`
or `/gc-projects.html?open=<id>&sec=followup` (rebuilt with nothing else kept). Anything else is 400
`{"return_to": "Use a page of the BD CRM, or a project's Follow-up tab on Direct Projects or GC
Projects."}`. Answers the
Google consent URL. The redirect address is this request's own origin (nginx's `X-Forwarded-Proto` and
`Host`) plus `/api/bd/gmail/callback`: staging and prod are registered with Google at exactly that path.

```json
{ "return_to": "/bd/contact.html?id=21" }
```

```json
{ "ok": true, "url": "https://accounts.google.com/o/oauth2/v2/auth?client_id=example.apps.googleusercontent.com&response_type=code&access_type=offline&prompt=consent&state=..." }
```

#### `GET /api/bd/gmail/callback` (Google's redirect; a signed single-use state, no sign-in)

Google's top-level browser visit, so it carries no sign-in: the tool's gate lets it in for GET only.
Its door is `state`, signed by this server, good for 10 minutes and for one use, carrying the
person's sign-in email and the page to return to. It answers with the BD switch off too (the one BD
route that does, #956), so a Connect started from a board comes back here at its registered address.
Who may finish depends on that page: a BD page keeps BD's check (an active BD login that may send);
a board needs nothing more than the tool's sign-in that started it. Always a 303 to that page (to
`/bd/` when the state cannot be read), with
`?gmail=` one of `connected`, `denied` (the person said no), `expired` (an old, used or forged state),
`missing_permission` (a box was unticked; nothing is kept and the grant is revoked), `wrong_account`
(the Google account that said yes is not the person's own sign-in email; nothing is kept and the grant is
revoked, since the state proves who started Connect but not who finished it), `not_allowed` (the
login is turned off or may not send), `failed` (Google refused the code) or `off`.

#### `POST /api/bd/gmail/disconnect` (salesperson)

Ends the person's connection (the account menu's "Disconnect Gmail") and asks Google to forget it.
Answers the new status, like `GET /api/bd/gmail`. Fine when nothing is connected.

#### `POST /api/bd/interactions/{id}/gmail-draft/preview` (salesperson)

Claude writes the email for this logged call. Nothing is saved, and Gmail need not be connected yet.
Claude reads the call's `summary` (the call summary, or the person's own words on the call), the
contact's name and company, the notes on the contact and their last 5 logged entries, **never the
transcript**, and writes in the sender's voice: "Hi <first name>," and 3 to 6 plain sentences (thanks,
what was agreed, the next step), with no sign-off or signature (Gmail's is added on save). The model is
`BD_CALL_SUMMARY_MODEL`, run the way the call summary runs Claude. In this order: an unknown call is 404
`"That call does not exist."`; a logged entry that is not a call is 409 `"Only a logged call can have a
follow-up email."`; a contact at an **Archived account** is 409 `"Restore <Company> first."` with `fields.company`
(#1019: nothing is written To anyone at a sleeping company); a contact with no email is 409 `"This contact has no email address. Add one on the
contact first."` (one that is not a single plain address: `"This contact's email address doesn't look
right. Fix it on the contact first."`), both with `fields.to`; an **Unconfirmed email** (`unconfirmed_email`
on the Contact: the Nightly search put it in and nobody confirmed it, #1068) is 409 `"Confirm the email
first."` with `fields.to`, checked on the contact as it is at this request, before Claude is asked; a call with no summary is 409 `"This call
has no summary yet, so there is nothing to write the email from. Add what was said to the call, then
try again."`; more than 10 in a minute is 429; Claude failing is 503 `"Claude couldn't write the email
just now. Try again in a minute, or write it yourself."`.

```json
{}
```

```json
{ "ok": true, "email": { "interaction_id": 101, "contact_id": 21, "to": "dana.whitlow@prairieridge.example.com", "subject": "Spring floor schedule", "body": "Hi Dana,\n\nThanks for talking through the spring floor schedule with me. We agreed I'll send the epoxy sample board this week. I'll call you on Friday to set a date for the job walk." } }
```

#### `POST /api/bd/interactions/{id}/gmail-draft` (salesperson)

Saves the (possibly edited) email in the person's Gmail drafts: a **new** email (never a reply in a
thread) To the contact's email, From the connected address, plain text and HTML, with the sender's Gmail
signature (their default send-as address's) appended. `subject` (1 to 200 characters, one line) and
`body` (1 to 10000) are required (400 with `fields`). The call and contact checks are the preview's
(no summary needed), so an Unconfirmed email is refused here too, judged at the save: one confirmed after
the preview is allowed. Not connected is 409 `"Connect your Gmail first, so the CRM can save drafts
there."`; a connection Google refuses (`invalid_grant`, a Gmail API 401, or a 403 for a missing
scope) is 409 `"Your Gmail connection ended. Connect Gmail again."` (the connection is ended); Gmail not
answering (a network error, a 5xx, a 429, or any other 403 such as a rate limit or the Gmail API not
enabled) is 503 `"Gmail isn't answering. Try again in a minute."` and the connection is kept.

The contact's history gets one quiet event, `action: "email_drafted"`, by the person, at the save
(`GET /api/bd/contacts/{id}/interactions`). It is an event, never an interaction: it never counts as a
touch and never moves pace, cadence, the weekly list or analytics. `gmail_url` opens that account's
Gmail on the new draft ("Open in Gmail").

```json
{ "subject": "Spring floor schedule", "body": "Hi Dana,\n\nThanks for talking through the spring floor schedule with me. I'll send the epoxy sample board this week and call you Friday." }
```

```json
{ "ok": true, "draft": { "id": "r-5571290431958061542", "interaction_id": 101, "contact_id": 21, "from": "avery.quill@example.com", "to": "dana.whitlow@prairieridge.example.com", "subject": "Spring floor schedule", "gmail_url": "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=18c2f3a9b7d4e1f0" }, "event": { "action": "email_drafted", "at": "2026-11-04T10:40:00-06:00", "by": { "id": 1, "name": "Avery Quill" } } }
```

#### `POST /api/bd/contacts/{id}/gmail-draft/preview` (salesperson)

The contact page header's "Draft email" (Hanz, 2026-12-08): the same email as the call's button, asked
for the contact instead of one call. Claude writes from the contact's **newest logged call that has a
`summary`** (kind `call`, latest `occurred_at`), exactly as the per-call preview does. When the contact has
no such call, Claude writes a short **check-in** from the contact's name, company, notes and last 5 logged
entries: 3 to 6 plain sentences in the sender's voice, told plainly that there was no phone call, so it never
thanks them for one or invents a price, a date, a conversation or a promise. A logged meeting, email or
text in those entries did happen and may be mentioned, but only as it is written. `interaction_id` in the
answer is the call written from, or `null` for a check-in. Nothing is saved. In this order: an unknown
contact is 404 `"That contact does not exist."`; one at an Archived account is 409 `"Restore <Company> first."` with
`fields.company` (#1019); the email checks, the 429 and the 503s are the per-call preview's.

```json
{}
```

```json
{ "ok": true, "email": { "interaction_id": null, "contact_id": 25, "to": "priya@cedarcreek.example.com", "subject": "Checking in on the shop floor", "body": "Hi Priya,\n\nI wanted to check in about sealing the shop floor at Cedar Creek. If it would help, I can stop by and take a look. Let me know a time that works for you." } }
```

#### `POST /api/bd/contacts/{id}/gmail-draft` (salesperson)

Saves the header's email in the person's Gmail drafts: the same save as the per-call one (a new email To
the contact, the Gmail signature appended, never sent; the same 400s, 409s and 503s). `interaction_id` is
the preview's: one of this contact's logged calls, or `null` (or left out) for a check-in. An id that is no
longer one of this contact's logged calls (the call was deleted after the preview while the words were
kept) saves as `null`, so kept words can always be saved; only a value that is not an id (text, a boolean,
a fraction) is 400 `{"interaction_id": "Use one of this contact's logged calls, or none."}`. The contact
checks are the preview's above. The history's `email_drafted` event carries the `interaction_id` saved
(or `null`), and so does the answer's `draft`.

**The round's email (#992, spec #988).** When a No-answer email is `due` for the contact's company and the
saver is its owner (`for_me`), the save is also that round's email: before Google is asked, it records a
`header_draft` row in `no_answer_emails` (To this contact), claiming the company's week the same way the
No-answer save does, and a Gmail failure or any refusal gives the claim back. The email then reads `saved`
with `kind: "header_draft"`; the row stays open and "N of 10 done" does not move. Saved by anyone else, with
nothing due, or when this week's email is already saved (another tab), it changes nothing, as before. The
answer's shape does not change. A call's thank-you (`POST /api/bd/interactions/{id}/gmail-draft`) never
touches the count.

```json
{ "subject": "Checking in on the shop floor", "body": "Hi Priya,\n\nI wanted to check in about sealing the shop floor at Cedar Creek.", "interaction_id": null }
```

```json
{ "ok": true, "draft": { "id": "r-5571290431958061543", "interaction_id": null, "contact_id": 25, "from": "avery.quill@example.com", "to": "priya@cedarcreek.example.com", "subject": "Checking in on the shop floor", "gmail_url": "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=18c2f3a9b7d4e1f1" }, "event": { "action": "email_drafted", "at": "2026-11-04T10:45:00-06:00", "by": { "id": 1, "name": "Avery Quill" } } }
```

**Confirm the email first (#1068, spec #1064 decision 7).** Every route above that drafts To the contact
(both previews, both saves and `gmail-compose` below) refuses an Unconfirmed email with `"Confirm the email
first."`. The pages never ask while `unconfirmed_email` is set: the header's Draft email and each call's
Draft follow-up email read "Confirm the email first" and open the confirm box, and so does arriving with
`&draft=` (the Contacts list's link, the way back from Connect Gmail). A refused preview or save means the
page was out of date, and it reads the contact again. The No-answer email (#988) must use the same refusal
(`gmail_drafts.require_confirmed_email`) and not offer itself for such a contact. A Project's Write email
(the proposal tool's own Gmail draft route, outside BD) is not affected: its addresses are the portal's contacts.

#### `POST /api/bd/contacts/{id}/gmail-compose` (salesperson)

The envelope (the contact page's header and Details email, the Contacts list's email) for a person whose
Gmail is connected (Hanz, 2026-12-09: the full-page Gmail window "is not in my gmail"). Saves a BLANK
draft in their Gmail drafts: To the contact, From the connected address, no subject, nothing written, only
their Gmail signature. The answer's `gmail_url` opens it in their normal Gmail, the way the AI draft's Open
in Gmail does. Never sent. The person writes this email themselves, so it writes NO history line (no
`email_drafted` event, no interaction): the page's own "Did you send something?" is how it gets logged.
No body is read. A contact at an **Archived account** is 409 `"Restore <Company> first."` with `fields.company`
(#1019; it was allowed before), checked before the address; the contact page hides the envelope and shows
the email as text while the company is archived.

409 `{"gmail": ...}` when Gmail is not set up, not connected or the connection ended (the save's words);
503 when Gmail isn't answering; 404 `"That contact does not exist."`; 400 `{"to": ...}` when the contact
has no email, one that doesn't look right, or an Unconfirmed email (`"Confirm the email first."`, #1068,
settled question 8 on #1064: the pages hide the envelope and show that email as text until it is
confirmed). The page opens the full-page Gmail window
(`https://mail.google.com/mail/?view=cm&fs=1&to=...`) on any other failure, so the person always gets one.
A refusal of the address itself (a 400 with `fields.to`), or of the company (the 409 with `fields.company`),
is the exception: the page was drawn before that changed, so the new tab is closed instead, the refusal shows as a toast, and the page reads the
contact (or the Contacts list) again. It never opens a window To the address the server refused.

```json
{ "ok": true, "draft": { "id": "r-5571290431958061544", "contact_id": 21, "from": "avery.quill@example.com", "to": "dana.whitlow@prairieridge.example.com", "gmail_url": "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=18c2f3a9b7d4e1f2" } }
```

### No-answer email (#990, spec #988)

The email that follows an Unanswered try (NoAnswer above). Both routes take `{ "contact_id" }`: anyone at
the company (This Week's row, the contact page); the email is the company's, To the person tried. In this
order, after Gmail's set-up check (409 `{"gmail": ...}` when Gmail is not set up, as the other draft routes):
an unknown contact is 404 `"That contact does not exist."`; an Archived account is 409 `"Restore <Company>
first."` with `fields.company`; no email due is 409 `"There is no email to write for this company right
now."` (a save of one already saved is 409 `"This email is already saved."`); anyone but its owner is 403
`"This email is <first name>'s to write. It goes out from their Gmail."`; then the address checks of the
other draft routes (400 `{"to": ...}`: no email, one that doesn't look right, or `"Confirm the email
first."`). A `contact_id` that is not a whole number is 400 `{"contact_id": ...}`. The role check is the
Gmail drafts' (salesperson, admin); a manager, an assistant and a viewer are 403 at the door.

#### `POST /api/bd/no-answer-emails/preview` (salesperson)

Claude's words for the company's due email, from the person's name, company, notes and last 5 logged
entries and this round's tries (3 to 6 plain sentences, told the call was not answered, so it never thanks
them for one or invents a conversation, a price or a date). Nothing else is saved but the shown mark
(`shown_at`, kept from the first time). The 429 (10 previews a minute, shared with the other draft routes)
and the 503s (Claude not answering or not set up) are the per-call preview's: the page then lets the person
write it themselves.

```json
{ "contact_id": 2 }
```

```json
{ "ok": true, "email": { "id": 1077, "contact_id": 2, "to": "marcus.ebner@kestrelwoodgea.example.com", "subject": "Sorry I missed you", "body": "Hi Marcus,\n\nI tried to reach you today. Happy to talk when it suits you." } }
```

#### `POST /api/bd/no-answer-emails` (salesperson)

Saves the (possibly edited) email in the owner's Gmail drafts: a new email To the person tried, the Gmail
signature appended, **never sent**. The checks are the preview's, read again inside the save, and the
company's week is claimed before Gmail is called (one saved No-answer email per company a week): a second
tab, or a second press, is 409 `"This email is already saved."` and makes no second draft; an email
in state `next_week` is 409 `"This company already had its email this week."`. When Gmail fails (409 not
connected or ended, 503 not answering) the claim is given back, so a retry can save. A claim Gmail never
answered (the server stopped while waiting) is not a save once it is 10 minutes old with no Gmail draft:
the email reads `due` again and the next save clears the claim. The
same 400s for `subject` and `body` as the other saves. Writes a `no_answer_email_drafted` history event
(no interaction is logged). The row stays open: `row` is the owner's This Week row at the company
(`task_id`, `status`, `company`), or `null`, so the page can offer "Mark <Company> Done".

```json
{ "contact_id": 2, "subject": "Sorry I missed you", "body": "Hi Marcus,\n\nI tried to reach you today." }
```

```json
{ "ok": true, "draft": { "id": "r-5571290431958061545", "contact_id": 2, "from": "avery.quill@example.com", "to": "marcus.ebner@kestrelwoodgea.example.com", "subject": "Sorry I missed you", "gmail_url": "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=18c2f3a9b7d4e1f3" }, "event": { "action": "no_answer_email_drafted", "at": "2026-11-04T10:45:00-06:00", "by": { "id": 1, "name": "Avery Quill" } }, "row": { "task_id": 401, "status": "open", "company": { "id": 2, "name": "Kestrelwood Gear Co." } } }
```

### Find email (#998, #999)

Find email is the search that asks Claude to look on the public web for a contact's missing email or phone
(GLOSSARY.md "Find email", "Found detail"). Since #1103 (spec #1102) only the Nightly search (below) starts
one: nobody searches by hand, and the start route refuses every request. A find run waits for a worker in the
app (`backend/bd/find_email_worker.py`, started from `main.py`'s startup hooks, the rules in
`backend/bd/find_email.py`), which runs the search through the web-only Claude call (web search and web page
reading only; social sites are never read), which takes 30 to 60 seconds. The page reads the state with the
contact and does not poll it. What a search finds stays as found details: a person presses Use this email /
Use this phone (`.../use` below), which writes a normal, confirmed value; Not them hides one found detail for
good. The Nightly search may also write one Unconfirmed email or phone per empty field; Draft email stays
refused until that email is confirmed (#1068). `BD_FIND_EMAIL_ENABLED` (default off, and only with
`BD_ENABLED`) is the web search's switch; with it off the start route, the state route, use and not-them
answer 409 `"Find email is not turned on."` (`{"find_email": ...}` in `fields`) after the role check, and
`GET /api/bd/contacts/{id}` carries `"find_email": null`.

A FindEmail:

- `run`: the contact's latest find run, or `null`: `state` `queued` | `running` | `done` | `failed`,
  `failure` (a plain sentence, only on a failed run: `"The search took too long."`, `"Claude couldn't
  search the web just now."`, `"The search came back in a form the CRM can't read."`, `"The search
  stopped before it finished."`, `"The search's results couldn't be saved."`), `started_by` (UserRef:
  `null` on the Nightly search's runs; a person only on a run started before #1103), `created_at` (when it
  was queued) and `finished_at`.
- `open`: a search is queued or running. At most one per contact.
- `searched_on`: the Central date the latest finished search ended, or `null`. (The `older_than_90_days`
  mark went with Search again in #1103.)
- `details`: every found detail kept for the contact, oldest first, from every search (a value is kept
  once): `kind` `email` | `phone` | `profile` (a link to a page about the person), `value` (an email in
  lower case, a phone in E.164, or an http/https link), `source_url` (the page it was found on, http or
  https, or `null`), `found` (`true` "Found on a page"; `false` "A guess"), `reason` (at most 300
  characters), `status` (`shown` | `used` | `not_them` | `filled`; a `not_them` one is never listed;
  `filled` is the one the Nightly search put into the contact's field, #1066), `unconfirmed` (`true` when it
  is `filled` and the field still holds it: the contact's Unconfirmed email or phone, and the page marks it
  "Filled in by the nightly search, not confirmed" with Confirmed and Wrong, remove instead of Use and Not
  them) and `run_id`. An Apollo result (#1148) also has `provider` `"apollo"`, its `source_url` is the Apollo person
  record and the page reads "From Apollo"; a Claude result has no `provider`. A result Apollo found at another
  company (`moved`) is not listed, cannot be Used and is not Results waiting.
- `results_waiting_email`, `results_waiting_phone` (#1104): the contact's field of that kind is empty and at
  least one `shown` detail of that kind is listed here to pick, the same test as the Contact's fields of
  the same names. The page's empty field links to this box.
- `looks_again_email`, `looks_again_phone` (#1105, spec #1102 S3): for an empty field with nothing of that kind
  left to pick that waits, the Central date (`YYYY-MM-DD`) after which the Nightly search looks for it again: 90
  days after the latest finished automatic search that looked for that field (its `find_runs.wanted` lists it,
  or it is from before migration 034), or after a later Wrong, remove of that field, and 90 days after the last
  of every 3 failed automatic tries for that field in a row (the later of the two). Per field: a search for one
  field never moves the other's date. The search looks on a night later than this date; the date may already be
  past while the contact waits its turn. `null` for a field with a value, with results waiting, or with no wait
  (no automatic search for it has finished and fewer than 3 tries for it failed); both `null` whenever the
  Nightly search would not look at the contact (switched off, its owner not in `BD_NIGHTLY_SEARCH_OWNERS`, an
  Archived account, a Possible duplicate).
- `nothing_found_email`, `nothing_found_phone` (#1105): `true` when that field's date follows a finished
  automatic search that looked for it and no found value of that kind (from any search) is `used` or `filled`.
  `false` when the date comes from failed tries alone, for a found value a person later cleared, and whenever
  the date is `null`.

  The page's results box shows them at its foot: "Nothing found yet. The nightly search looks again after
  <Mon D>." ("Nothing found yet." only when `nothing_found_*` is `true`; "on one of the coming nights." in place
  of "after <Mon D>." once the date is before today). One line when both fields read the same, else one line per
  field starting "Email: " / "Phone: ".

Claude is given every value marked Not them on the contact, so it does not offer them again, and the
server drops them again from whatever it returns: Not them is matched by contact, kind and value, so a
later search can never bring one back. A search keeps the statuses of what earlier searches found.

The server checks each result Claude brings back before keeping it: an email must have an email's
shape, a phone must parse as the CRM parses phones, every link must be http or https (a result whose
source page is not is dropped whole), a "found" result with no page is kept as a guess, and only what
the contact is missing is kept (an email when it has none, a phone when it has none; profile links
always). A failed search changes nothing on the contact; the worker never retries it, and the Nightly search
decides whether a later night tries the contact again (below). The logs name a run by id and a failure by its
kind, never the reply.

THE NIGHTLY SEARCH (#1069, spec #1064; GLOSSARY.md "Nightly search"; `backend/bd/nightly_search.py`, started from
`main.py`'s startup hooks) has no route. Overnight it records automatic find runs (no starter: `run.started_by`
is `null`) and Find email's worker runs them like any other. Its rules:

- Switches: `BD_NIGHTLY_SEARCH_ENABLED` (default off) with `BD_FIND_EMAIL_ENABLED` and `BD_ENABLED`; and
  `BD_NIGHTLY_SEARCH_OWNERS`, `everyone` or comma-separated contact-owner sign-in emails. Empty: nothing runs.
- When: from `BD_NIGHTLY_SEARCH_START_HOUR` (1) until `BD_NIGHTLY_SEARCH_END_HOUR` (5), Central time. A missed
  night is not made up in the day. One automatic run open at a time; at most 10 created in a night, counted in
  the database.
- Who (per field, #1105): a field is due when it is blank, no found detail of its kind is `shown` (Results
  waiting waits for a person to pick), and the night is past its wait (`looks_again_*` above): 90 days after the
  latest finished automatic run that looked for that field or a later Wrong, remove of it, and after every 3
  failed automatic runs for it in a row, 90 days after the last. A field the search filled is not blank, so it is not searched
  while it holds the value. Only automatic runs count (a person's run from before #1103 starts no wait). A contact
  is picked when a field is due, its BD account is not archived, it is not a Possible duplicate, it had no
  automatic run tonight, no search is open on it, and its owner is allowed. Contacts with no finished automatic
  run first, then the ones due again; inside each, people on this week's list first, then BD before Maintenance,
  then the oldest contact first. The run records the due fields (`find_runs.wanted`, migration 034): the worker
  asks Claude only for those and fills only those.
- The fill: in the transaction that keeps the results, each field the run was queued for that is still empty gets the first result
  found on a page, else (emails only) the first guess, from this run's results in Claude's order and then the
  contact's other `shown` found details (only a run from before migration 034 meets those: a field with a
  `shown` detail of its kind is not due, so a queued run never looks for it). A generic email (info@, office@, ...), a phone a co-worker at the same
  account holds and a phone Claude calls a company line (the prompt asks it to start that reason with "Company
  line:"; a line it calls the person's own direct or cell line never is one) are passed over. Nothing is filled
  when the account was archived or the contact flagged a Possible duplicate while Claude searched. The email is
  written in lower case and the phone as Use writes it; the chosen found detail becomes `filled` (the contact's
  `unconfirmed_email` / `unconfirmed_phone`), the rest stay `shown`; the Possible duplicate flag is never set;
  the history gets `email_search_filled` / `phone_search_filled` with no person (`by: null`), the page and
  `found`.
- No press (#1103): nobody can start a search or mark an automatic run. A run a person pressed on before
  #1103 (`find_runs.pressed_at` set) still fills nothing: its results stay `shown` for a person to Use.

#### `POST /api/bd/contacts/{id}/find-email` (any BD role; refused, always)

Nobody starts a search by hand (#1103, spec #1102): the Nightly search is the only search. Every request is
refused, for every role, and no find run is recorded, so an old open page or a script cannot start one. No
body is read and the contact is not looked up, so any numeric id gets the same answer (a malformed id such
as `abc` gets the usual 404 `"That contact does not exist."`). With the switch off the
switch's own 409 `"Find email is not turned on."` comes first; otherwise 409 `"Search runs by itself
overnight now. What it finds shows in Details."` (`{"find_email": ...}` in `fields`). The per-person limits
(5 a minute, 50 a day, #1001) and their 429s are gone with the press.

```json
{ "ok": false, "error": "conflict", "message": "Search runs by itself overnight now. What it finds shows in Details.", "fields": { "find_email": "Search runs by itself overnight now. What it finds shows in Details." } }
```

#### `GET /api/bd/contacts/{id}/find-email` (any BD role)

The search's state and what it found. A BD manager reads it too (the page shows it read-only, without
Use, Not them, Confirmed or Wrong, remove). The contact page reads the same from `GET /api/bd/contacts/{id}`
and does not poll this route. 404 `"That contact does not exist."`.

```json
{ "ok": true, "find_email": { "run": { "id": 7, "state": "done", "failure": null, "started_by": { "id": 1, "name": "Avery Quill" }, "created_at": "2026-11-04T10:30:00-06:00", "finished_at": "2026-11-04T10:30:52-06:00" }, "open": false, "searched_on": "2026-11-04", "details": [ { "id": 3, "run_id": 7, "kind": "email", "value": "marisa.cole@cottonwoodpaving.example.com", "source_url": "https://cottonwoodpaving.example.com/about/team", "found": true, "reason": "Listed on the company's team page as Owner.", "status": "shown", "created_at": "2026-11-04T10:30:52-06:00", "unconfirmed": false }, { "id": 4, "run_id": 7, "kind": "profile", "value": "https://www.linkedin.com/in/marisa-cole-example", "source_url": null, "found": false, "reason": "A LinkedIn profile with her name and company.", "status": "shown", "created_at": "2026-11-04T10:30:52-06:00", "unconfirmed": false } ], "results_waiting_email": true, "results_waiting_phone": false, "looks_again_email": null, "looks_again_phone": null, "nothing_found_email": false, "nothing_found_phone": false } }
```

#### `POST /api/bd/contacts/{id}/found-details/{detail_id}/use` (salesperson, assistant)

Use this email / Use this phone: writes the found detail's value into the contact's `email` (as found, in
lower case) or `phone` (shown the way the CRM shows phones, `"913-555-0142"`), marks it `used`, and logs an
`email_found` / `phone_found` event on the contact (who, the source page; see the timeline above). The
edit-contact rule, no owner check. Body `{ "replace"?: bool }`. The possible-duplicate check Details runs
(`PATCH /api/bd/contacts/{id}`) runs on the new value: the matches come back in `possible_duplicates`, and
the contact is flagged with the first one when it has no flag yet.

When the field holds the contact's Unconfirmed email or phone (#1066), Use replaces it without asking
(settled question 12) and the found detail that filled it goes back to `shown`. When the field already
holds another value (someone typed one into Details meanwhile), it is 409 `"This
contact already has an email."` / `"This contact already has a phone."` with `{"replace": "Details already
has marisa@typed.example.com."}` in `fields`, and nothing changes; the page asks, and sends `"replace":
true` on yes. 409 `"Only a found email or phone can be used."` (a profile link); 409 `"That found detail was
already used."`; 409 `"That found detail was marked Not them."`; 409 `"That email is in Details and not
confirmed yet. Press Confirmed or Wrong, remove."` / `"That phone is ..."` (the `filled` detail an Unconfirmed
email or phone still holds, #1066: Confirmed settles it, so the history reads right); 409 `"This contact is
archived. Restore them first."`; 400 `{"replace": "Use true or false."}`; 404 `"That found detail does not exist."` (also one
of another contact's); 404 `"That contact does not exist."`.

```json
{ "ok": true, "contact": { "id": 23, "name": "Marisa Cole", "email": "marisa.cole@cottonwoodpaving.example.com", "duplicate_of": null }, "possible_duplicates": [], "find_email": { "run": { "id": 7, "state": "done", "failure": null, "started_by": { "id": 1, "name": "Avery Quill" }, "created_at": "2026-11-04T10:30:00-06:00", "finished_at": "2026-11-04T10:30:52-06:00" }, "open": false, "searched_on": "2026-11-04", "details": [ { "id": 3, "run_id": 7, "kind": "email", "value": "marisa.cole@cottonwoodpaving.example.com", "source_url": "https://cottonwoodpaving.example.com/about/team", "found": true, "reason": "Listed on the company's team page as Owner.", "status": "used", "created_at": "2026-11-04T10:30:52-06:00", "unconfirmed": false } ], "results_waiting_email": false, "results_waiting_phone": false, "looks_again_email": null, "looks_again_phone": null, "nothing_found_email": false, "nothing_found_phone": false } }
```

(The example's `contact` is cut short: it is the full Contact.)

#### `POST /api/bd/contacts/{id}/found-details/{detail_id}/not-them` (salesperson, assistant)

Not them: marks that one found detail `not_them`, so it is no longer listed and never offered again on this
contact. It never marks the contact "Not the right person" and changes nothing on the contact. No body is
read. Twice changes nothing. 409 `"That found detail was already used."`; 409 `"That email is in Details and
not confirmed yet. Press Confirmed or Wrong, remove."` / `"That phone is ..."` (the `filled` detail an
Unconfirmed email or phone still holds, #1066: hiding it would leave the wrong value reading normal; Wrong,
remove empties the field); 409 `"This contact is archived. Restore them first."`; 404 `"That found detail does not exist."`; 404 `"That contact does not exist."`.
Answers `{ "ok": true, "find_email": FindEmail }`.

#### `POST /api/bd/contacts/{id}/found-details/{detail_id}/confirm-value` (salesperson, assistant)

Confirmed, on an **Unconfirmed email** or **Unconfirmed phone** (#1066, spec #1064): the value is right.
Marks the found detail the Nightly search filled in `used` (the state a person's Use leaves), so the field
reads normal, and logs `email_checked` / `phone_checked` ("<name> confirmed the email"). The edit-contact
rule, no owner check: any salesperson, assistant or BD admin on anyone's contact; a BD manager is 403. It
never sets or clears the contact's `confirmed` ("still the right person?") and logs no `confirmed` event.
Then it runs the possible-duplicate check Use runs (#1070): while unconfirmed the value was empty for every
match, so nothing was checked when the Nightly search filled it. The first match becomes the contact's
`duplicate_of` only when it has none (an existing flag is kept); another contact's Unconfirmed value never
matches. Works with Find email's switch off too. No body is read. Answers `{ "ok": true, "contact": Contact,
"possible_duplicates": [...], "find_email": FindEmail | null }` (`null` with the switch off;
`possible_duplicates` as `GET /api/bd/contacts/duplicates` lists them, `[]` for none). The page's toast
names the first: "Email confirmed. This may be the same person as <name> at <company>."

409 `"Somebody already settled that value."` (pressed Confirmed or Wrong, remove meanwhile, another tab
included); 409 `"That value was not filled in by the nightly search."` (a found detail still `shown`); 409 `"Details no
longer holds that email."` / `"Details no longer holds that phone."` (someone wrote another value meanwhile:
the field is normal already); 409 `"This contact is archived. Restore them first."`; 404 `"That found detail
does not exist."` (also one of another contact's); 404 `"That contact does not exist."`.

#### `POST /api/bd/contacts/{id}/found-details/{detail_id}/remove-value` (salesperson, assistant)

Wrong, remove, on an Unconfirmed email or phone (#1066): empties the field (`email` or `phone` becomes
`null`) and marks the found detail `not_them`, in one step, so no later search offers that value again
(Claude is told it, and the server drops it). No search is queued, and the contact's one automatic search
stays used. Logs `email_wrong` / `phone_wrong` ("<name> removed the email: wrong"). Who may, the switch, the
answer and the refusals are Confirmed's above (with no `possible_duplicates`: an empty field matches
nobody): a value no longer in the field is refused, so a value a person typed is never emptied.

```json
{ "ok": true, "contact": { "id": 23, "name": "Marisa Cole", "email": null, "unconfirmed_email": null, "results_waiting_email": false }, "find_email": { "run": { "id": 9, "state": "done", "failure": null, "started_by": null, "created_at": "2026-11-04T01:00:00-06:00", "finished_at": "2026-11-04T01:01:40-06:00" }, "open": false, "searched_on": "2026-11-04", "details": [], "results_waiting_email": false, "results_waiting_phone": false, "looks_again_email": "2027-02-02", "looks_again_phone": null, "nothing_found_email": true, "nothing_found_phone": false } }
```

(The example's `contact` is cut short: it is the full Contact.)

### Deciding a suggested next step (#848)

A pending Recommendation (the call summary's step under a person's step, or the usual rule's after a
logged call) is decided once, by a person: Use it (confirm) or Dismiss. Both answer the full
Recommendation (the examples show the fields that change). A suggestion that is no longer `pending` is
409 `"That suggestion was already decided."`; an unknown one is 404 `"That suggestion does not exist."`.

#### `POST /api/bd/recommendations/{id}/confirm` (salesperson)

Accept as is (`{}`) or with changes. Sets the contact's `next_step` / `next_step_date`; if the customer
asked for a date, send `"promised": true` to also set `promised_date`. Without it, a promise that went
with the step being replaced (the same day) or is already past is cleared; any other promise stays.
Taken as it is, the day saved is the one the page was shown: the suggestion's own day, or today (Central)
once that day has passed. `status` is `confirmed` when taken as it is, `changed` when the action or the
date was edited. Every other suggestion still pending on the contact is set to `dismissed` with `decided_by: null`, so none is
left to show under the step just chosen. 400 with `fields` for an empty or too long `action` (at most
500 characters), a `due_date` that is not `YYYY-MM-DD`, or a `promised` that is not a boolean.

```json
{ "action": "Call about the clean room quote", "due_date": "2027-01-06", "promised": true }
```

```json
{
  "ok": true,
  "recommendation": { "id": 73, "status": "changed", "due_date": "2027-01-06", "decided_at": "2026-11-04T10:50:00-06:00", "decided_by": { "id": 1, "name": "Avery Quill" } },
  "contact": { "id": 25, "next_step": "Call about the clean room quote", "next_step_date": "2027-01-06", "promised_date": "2027-01-06" }
}
```

#### `POST /api/bd/recommendations/{id}/dismiss` (salesperson)

Sets the suggestion aside. The contact's step stays as it was.

```json
{ "ok": true, "recommendation": { "id": 74, "status": "dismissed", "decided_at": "2026-11-04T10:52:00-06:00", "decided_by": { "id": 1, "name": "Avery Quill" } } }
```

### Potential BD Contacts (#1024)

The people the tool sent a proposal to who are not in BD yet (spec #1022). Only the proposal tool can
read its drafts and the portal's sent proposals, so it hands BD a provider at startup
(`backend/bd/sent_proposals.py`) and BD calls it inside the request: no HTTP hop, no service token.
The provider answers one row per (proposal, person): project id, name and scope, pipeline, Bid, sent
date, outcome, the person's email, name and phone, the project's Company box (`company`, on every row of
the proposal, `null` when blank), the email domain of the draft's own contact (`contact_domain`, on every
row, `null` without one) and whether the row is the draft's own contact (`is_contact`). BD
decides who the Company box describes (see `company_source` `intake`); none of it is stored for an
untouched person.

#### `GET /api/bd/review/candidates` (any BD role)

Query: `state` (`to_review` | `added` | `not_a_bd_contact` | `all`, default `all`: the page reads its
three tabs in one load), `since` (a date, default 90 days ago, Central). Anything else in either is 400
with `fields`. Response: `{ "ok": true, "items": [PotentialContact], "total": N, "freshness": "live",
"since": "2026-08-06" }`, people newest proposal first. With `project_id` instead, the project drawer's
list (#1031, below).

```json
{
  "ok": true,
  "items": [
    { "email": "eli.marchetti@brightwater.example.com", "name": "Eli Marchetti", "company": "Brightwater", "company_source": "email", "company_note": null, "phone": "816-555-0181", "state": "to_review", "added_by": null, "set_aside_by": null, "decided_at": null, "contact": null, "archived_account": null, "archived_contact": null, "account_kind": null, "account_name": null, "added_as": null, "proposals": [{ "project_id": "00000000-0000-4000-8000-000000000601", "project_name": "Tasting Room Floor", "scope_name": null, "pipeline": "direct", "bid": 18450.0, "sent_at": "2026-10-09T14:05:00-05:00", "outcome": "Waiting" }] }
  ],
  "total": 1,
  "freshness": "live",
  "since": "2026-08-06"
}
```

Who is listed (`backend/bd/potential_contacts.py`):

- everyone on a proposal sent since `since` (by its latest send, cut in Central time), Direct and GC,
  Won, Lost or Waiting; one item per person, by lower-cased email. Test projects, trashed projects and
  scopes still waiting for their combined email never reach BD (the provider leaves them out);
- **not** a person already in BD: a BD contact with the same email, or failing that the same
  `phone_e164` as any phone on their proposals or the phone typed on their card, in any category, at a
  merged-away account too. A BD contact's Unconfirmed email or phone (#1070) never counts, so a guess
  never hides a person: they stay in To review;
- **but** a person whose every such BD contact is at an Archived account still shows (#1029, spec
  decision 1), marked `"<Company> is archived in BD"` with `archived_account` and `archived_contact` (see
  PotentialContact), and so does a new person whose company is an Archived account;
- **not** a relay, no-reply or Treadwell address: the domains buildingconnected.com, isqft.com,
  constructconnect.com, planhub.com, smartbidnet.com, procore.com (and their subdomains), Treadwell's own
  (wetreadwell.com) and the tool's sign-in domain; the local parts noreply, no-reply, donotreply,
  do-not-reply, mailer-daemon, notifications, notification (a `+tag` ignored); and the email of any BD
  login. A shared mailbox at a real company (estimating@, bids@) is kept.

Each person's company and its "already in BD" note are `backend/bd/potential_company.py`'s (#1025; see
PotentialContact). They are read, never stored: nothing about an untouched person is written to BD. A
person somebody corrected or decided about has one row in `bd.potential_contacts` (migration 023), by
lower-cased email; its typed name, company and phone come first on the card, and its state is the
person's. An `added` person (their own BD contact matches them, so they are not "in BD" here) shows on
Added always: in the window from their proposals, otherwise (or with the provider `offline`) from the
snapshot their add saved (#1027; see PotentialContact). A person set aside shows on Not added always,
unless they are in BD now: in the window from their proposals, otherwise from the snapshot their
set-aside saved (#1028). The old per-project `candidates` table is
read by nothing (023 copied its added and ignored rows in) and is not dropped. A snapshot 023 copied
from the old review differs from a live one in two ways whoever reads snapshots must handle: each
proposal's `sent_at` is a date (`YYYY-MM-DD`, the old quote date) and its `outcome` is `null` (the old
review never knew it). Prod held no old decided rows on 2026-12-15, so only staging has such snapshots.

`freshness` is the provider's word: `live`; `stale` (the portal could not be reached and the board's last
list answered; the page says the list may be out of date); `offline` (nothing could be read: no items,
and the page says "The proposal list can't be reached right now"). Search and the Direct / GC filter run
in the browser over this one answer: no email, name or company ever goes in a query string. Nothing
about a person is logged: a list logs its counts and the freshness word. The page groups this answer by
proposal (#1092): a box per `project_id` in the items' `proposals`, newest `sent_at` first, with everyone
whose card lists it under it (a decided card with no proposals goes in a last box, "No proposal on
record"); the filter goes by the box's `pipeline`. A box's head is the newest send of its proposal on any
card; on the same `sent_at`, a Won or Lost line over a Waiting one (a decision's snapshot taken before the
outcome came in still says Waiting). The answer itself is one item per person, as above.

**The project drawer's list: `GET /api/bd/review/candidates` with `project_id` (any BD role).** The
project drawer's **Add to BD** (#1031): everyone ONE sent proposal went to, for the pop-up on its
drawer on Direct Projects and GC Projects. `project_id` is the proposal's draft id (letters, digits, `-`
and `_`, at most 100; else 400 `project_id` `"Use a project id."`): an id, never an email, so the query
string holds nothing about a person. `state` and `since` are ignored.

```json
{
  "ok": true,
  "items": [
    { "email": "mia.thornton@switchgrass.example.com", "name": "Mia Thornton", "company": "Switchgrass Holdings", "company_source": "intake", "company_note": null, "phone": "816-555-0182", "state": "to_review", "added_by": null, "set_aside_by": null, "decided_at": null, "contact": null, "archived_account": null, "archived_contact": null, "account_kind": null, "account_name": null, "added_as": null, "proposals": [{ "project_id": "00000000-0000-4000-8000-000000000910", "project_name": "Old Mill Retrofit", "scope_name": null, "pipeline": "gc", "bid": 61200.0, "sent_at": "2026-03-02T09:00:00-06:00", "outcome": "Lost" }] },
    { "email": "dana.whitlow@prairieridge.example.com", "name": null, "company": null, "company_source": "none", "company_note": null, "phone": null, "state": "in_bd", "added_by": null, "set_aside_by": null, "decided_at": null, "contact": { "id": 21, "name": "Dana Whitlow" }, "archived_account": null, "archived_contact": null, "account_kind": null, "account_name": null, "added_as": null, "proposals": [] },
    { "email": "bids@buildingconnected.com", "name": null, "company": null, "company_source": "none", "company_note": null, "phone": null, "state": "not_a_person", "added_by": null, "set_aside_by": null, "decided_at": null, "contact": null, "archived_account": null, "archived_contact": null, "account_kind": null, "account_name": null, "added_as": null, "proposals": [] }
  ],
  "total": 3,
  "freshness": "live",
  "since": null,
  "project_id": "00000000-0000-4000-8000-000000000910"
}
```

- **Any age** (decided 8): the 90 days are the page's alone. The provider is asked for the window and,
  when the proposal is not in it, for that one proposal too; the person's other proposals in the window
  are on their card as well, so the drawer and the page agree about them.
- **Every person, in the portal's order** (the primary first), each once, each marked: `to_review`,
  `added` and `not_a_bd_contact` as the page reads them; `in_bd` for a person already in BD by the
  page's one rule (email, then a phone; any category; a person set aside who became a BD contact too; a
  person whose only BD contacts are at an Archived account is `to_review` with `archived_account`, #1029),
  with `contact` the BD contact they match (`{ "id", "name" }`, the pop-up's link to
  their page) and no `phone`, `company` guess or `proposals` (the pop-up shows none of them, and any BD
  role reads this list); `not_a_person` for a skipped address (relay, no-reply, Treadwell's own, a BD login's), of
  whom only `email` and the proposal's `name` for them are sent, and nothing is ever stored.
- A Test, trashed or unknown project lists nobody (the provider leaves it out): `items` `[]`.
  `freshness` as the page's list; two reads give the worse word.
- Logged: counts and the freshness word only.

Every POST below also takes the drawer's `project_id` in its body (`{ "email": ..., "project_id": ... }`,
the same rule, 400 `project_id` `"Use a project id."`; `null` is none): the window widens to that
proposal's send, so a person only on a proposal older than the 90 days can be added, corrected, set aside
or moved back from its drawer. The decision is the page's: an add from the drawer is on the page's Added
tab, Added by whoever pressed it (from its snapshot when the proposal is older than the window). Without
`project_id`, the 90 days hold as before.

#### `POST /api/bd/review/candidates/edit` (salesperson, assistant)

Corrects the name, company and phone on a To review card, for everyone (#1026). The person is their
email, in the body (never a path or a query string). Send any of `name`, `company`, `phone`; a field
left out is kept, and a blank one (`""` or `null`) clears what was typed, so the card shows the
proposal's again. Runs of spaces in a name or company become one.

```json
{ "email": "mia.thornton@switchgrass.example.com", "company": "Switchgrass Holdings" }
```

Response: the person's card, `{ "ok": true, "item": PotentialContact, "in_bd": false }`, with a typed
company as `company_source: "typed"`. `in_bd` is `true` when the person now matches a BD contact (a typed
phone counts, as on the list): they leave the list on the next load, and the page says why:

```json
{ "ok": true, "item": { "email": "mia.thornton@switchgrass.example.com", "name": "Mia Thornton", "company": "Switchgrass Holdings", "company_source": "typed", "company_note": null, "phone": "816-555-0182", "state": "to_review", "added_by": null, "set_aside_by": null, "decided_at": null, "contact": null, "archived_account": null, "archived_contact": null, "account_kind": null, "account_name": null, "added_as": null, "proposals": [{ "project_id": "8a4b2c1d-5e6f-4a7b-8c9d-0e1f2a3b4c5d", "project_name": "Warehouse 2 Sealer", "scope_name": "Office", "pipeline": "direct", "bid": 42800.0, "sent_at": "2026-10-16T09:30:00-05:00", "outcome": "Won" }] }, "in_bd": false }
```

- The first correction of a person makes their row in `bd.potential_contacts`, in state `to_review`; a
  person nobody corrects or decides about never has one.
- 404 `"That person is not on the review list."`: a person who is not on the list now (no proposal in
  the 90 days, or already in BD), and always a skipped address (relay, no-reply, Treadwell's own, a BD
  login's), which is never written. While the proposal list can't be reached (`offline`), a person with
  a row can still be corrected (the card comes back with no proposals) and a person with none is 404.
- 409 `"Already added to BD."` or `"Already marked as not a BD contact."` for a decided person. An
  `added` person whose BD contact is gone reads as never decided and is corrected (their row goes back to
  `to_review`).
- A person at an Archived account (#1029) can be corrected like anyone on To review. For a new person a
  typed company that is not archived takes the mark off their card. A BD contact there keeps the account
  on their card, and a typed phone that stops matching them makes them a new person again.
- 400 with `fields`: `email` `"Use one email address."` (missing, not text, a display string, a list,
  or longer than 254 characters); `name`, `company`, `phone` `"Use text."` or `"Keep this to N characters
  or fewer."` (200 for a name or a company, as Add contact takes; 40 for a phone), or `"This came from the
  proposal, so it can't be left blank. Type a new one instead."` for a blank where nothing was typed (a
  blank only clears what somebody typed). Nothing is written when any field is refused. Nothing to
  save is 400 `"Send a name, a company or a phone to save."`.
- A manager is 403: every BD role reads the page, but only `review_potential`'s roles change it.
- The log line names the fields that changed, never their values or the email.

#### `POST /api/bd/review/candidates/add` (salesperson, assistant)

Add to BD (#1027): the person on a To review card becomes a BD contact, through the same create-contact
path as `POST /api/bd/contacts` (the company found or created under its lock, the possible-duplicate
flag, the history line). The person is their email, in the body; `owner_id` is an admin's or an
assistant's pick; `as_maintenance` (#1091, optional, `true` or `false`, `null` is `false`) is the card's
**Add as maintenance**:

```json
{ "email": "mia.thornton@switchgrass.example.com", "owner_id": 2 }
```

```json
{ "email": "mia.thornton@switchgrass.example.com", "owner_id": 2, "as_maintenance": true }
```

- **The category** (#1091, spec #1089). A company NOT in BD yet: `as_maintenance: true` makes the company
  with the person under it in category `maintenance`, which is what makes it a Maintenance account (as a
  company move does; no company flag is written): their follow-up is the Maintenance default (3 a year
  unless the admins changed `default_frequency`), they show on the Contacts page's Maintenance tab, and
  account type and industry stay blank. Without it, category `bd` as before. A company ALREADY in BD (the
  account the card's `company_note` names, by cleaned name or the email's domain, following merges): the
  choice is ignored and the person joins the account as it is, taking its kind (`account_kind`: `bd` when
  anyone there is on the BD tab, else `maintenance`), so a plain add at a Maintenance account makes a
  Maintenance person. An account with nobody at it is on no tab, so it takes the choice. The kind is
  decided inside the add: for a company the card names that BD does not have, the add takes the company's
  per-name lock first and reads BD's accounts again under it, so a company someone made a moment earlier
  (or is making right now) is joined with its kind, never made twice. For an account, the add locks its
  row (the lock a company move and a merge take) before reading its kind, so two adds at an account with
  nobody at it, or an add during a company move, run one after the other and never leave the account split
  across the BD and Maintenance tabs. The response's `item.added_as` and `contact.category` say which kind
  it was.
- **The project drawer** (#1031) uses this route with no `as_maintenance`, so its Add to BD follows the
  account's kind too: at a Maintenance account it makes a Maintenance person, and the drawer's toast and
  Added line say "as maintenance" from `item.added_as`.
- `as_maintenance` anything but `true`, `false` or `null` is 400 with `fields.as_maintenance` `"Use true or
  false."`, and nothing is written.

Response 201: the card, now `added`, the new Contact and Add contact's `possible_duplicates`:

```json
{ "ok": true, "item": { "email": "mia.thornton@switchgrass.example.com", "name": "Mia Thornton", "company": "Switchgrass", "company_source": "email", "company_note": null, "phone": "816-555-0182", "state": "added", "added_by": { "id": 1, "name": "Avery Quill" }, "set_aside_by": null, "decided_at": "2026-11-04T10:12:00-06:00", "contact": { "id": 37, "name": "Mia Thornton" }, "archived_account": null, "archived_contact": null, "account_kind": null, "account_name": null, "added_as": "bd", "proposals": [{ "project_id": "8a4b2c1d-5e6f-4a7b-8c9d-0e1f2a3b4c5d", "project_name": "Warehouse 2 Sealer", "scope_name": "Office", "pipeline": "direct", "bid": 42800.0, "sent_at": "2026-10-16T09:30:00-05:00", "outcome": "Won" }] }, "contact": { "id": 37, "name": "Mia Thornton", "company": { "id": 37, "name": "Switchgrass" }, "email": "mia.thornton@switchgrass.example.com", "phone": "816-555-0182", "lead_source": "Proposal", "category": "bd", "owner": { "id": 1, "name": "Avery Quill" }, "industry": null, "account_type": null, "source": "proposal_tool", "last_quote_date": "2026-10-16", "duplicate_of": null }, "possible_duplicates": [] }
```

(`contact` is the full Contact, shortened here.)

- The new contact: the card's name, email (the lower-cased key), phone and company; category as above;
  `source` `proposal_tool`; `lead_source` `"Proposal"`, written whatever the admins' saved list holds
  (it is in the default list); `last_quote_date` the person's latest send, as a Central date; industry
  and account type blank, even when the account has an industry (spec decisions 12 and 15). The history
  line (`added_from_quote`) reads `"Added from a proposal: <project>"`, the newest proposal's project.
- The company: the BD account the card's note named (`"<Account> is already in BD"`, by its cleaned name
  or the email domain, following merges), so the person joins it; otherwise the card's company by name,
  found or created under the same per-name lock as Add contact. The possible-duplicate flag is Add
  contact's (same company name, else email, else phone).
- The owner, always sent to the create path explicitly: a salesperson owns what they add (naming anyone
  else is 400 `owner_id` `"A salesperson owns the people they add."`). An admin's or an assistant's add
  that names no owner goes to the first active salesperson by lowest id (RJ today; the next one when his
  login is off), the salesperson the page's and the project drawer's Owner picker start on (#1090, spec
  #1089; it used to be the admin themselves). An admin may name themselves or any active salesperson; an
  assistant any active salesperson. Anyone else (a turned-off login, a manager, an assistant, another
  admin, an id that is not one) is 400 `owner_id` `"Pick an active salesperson."`; an admin or an
  assistant naming no owner with no active salesperson to pick is 400 `owner_id` `"There is no active
  salesperson to own them."`. Never the create path's own default.
- The card moves to Added for everyone (`added_by` the person who pressed it, `decided_at`, `contact`),
  and the decision keeps a snapshot (name, company, newest five proposals, and `added_as`, #1091; never a
  phone or an email) for when the proposal side is down. Typed corrections stay on the row. A correction and an Add of one
  person take the same per-person lock, so Add never reads a card a correction is still changing.
- 409 `"Already added to BD."` (a second press, from anyone) or `"Already marked as not a BD contact."`;
  one lock per person makes a double press one contact and one 409. An `added` person whose BD contact
  was deleted for good reads as never decided and can be added again (spec decision 14).
- 404 `"That person is not on the review list."`: no proposal in the 90 days, already in BD (a BD
  contact with the same email, or the same phone), a skipped address, or the proposal list `offline`.
- 400 with `fields` and Add contact's words: `name` `"Type the person's name."`, `company` `"Pick or
  type a company."` (Edit the card first); `email` `"Use one email address."`.
- Existing BD contacts and accounts are never changed (spec decision 11). A person at an Archived account
  is 409 `"Restore <Company> first."` with `fields.company`, writing nothing (no contact, no account, no
  decision), and Add never restores the company (#1029, spec decision 1): a BD contact there (a card with
  `archived_contact`) by this route itself, before anything else, so a company typed on their card never
  makes them a second contact; a new person whose company is an Archived account by Add contact's own
  path (#1019). After a Restore the BD contact is in BD (404 above) and the new person's Add works.
- A manager is 403. The log line carries the new contact's id, how many possible duplicates and which
  kind (`bd` or `maintenance`): never the owner (it came in on the request; the contact id leads to it), an
  email, a phone, a name, a company or a project.

#### `POST /api/bd/review/candidates/add-all` (salesperson, assistant)

Add all to BD and Add all as maintenance (#1094, spec #1089): a project box's two buttons on Potential BD
Contacts, one request for the box. `project_id` is the box's proposal (a draft id); `emails` the people the
page shows To review in that box (1 to 50, each one address; the same address twice is one person);
`owner_id` the box's Owner pick (an admin's or an assistant's; a salesperson sends none); `as_maintenance`
the button pressed (`true` for Add all as maintenance, as on `/add`):

```json
{ "project_id": "8a4b2c1d-5e6f-4a7b-8c9d-0e1f2a3b4c5d", "emails": ["lee.tran@switchgrass.example.com", "mia.thornton@switchgrass.example.com", "ann.roe@kawriver.example.com"], "owner_id": 1, "as_maintenance": false }
```

- **Who and the owner first.** The role check, then the owner by `/add`'s rule (the first active
  salesperson by lowest id when an admin or an assistant names none; a salesperson owns what they add).
  An owner the rule refuses is 400 `fields.owner_id` with `/add`'s words, and nobody is added.
- **Each person, as one Add.** Every address that is on that proposal is added the way `/add` adds one
  person: the same checks (on the list now, not decided, not in BD, not at an Archived account, a name
  and a company), the same owner for all, `lead_source` `"Proposal"`, `source` `proposal_tool`, the
  history line `"Added from a proposal: <project>"` (the person's newest proposal), the last quote date,
  Add contact's possible-duplicate flag (same company name: flagged and added, as `/add` does), and the
  account rule: a company already in BD is joined as it is, whatever its kind; a new company is made a BD
  account, or a Maintenance account with `as_maintenance: true`. Two people at one new company make one
  account. Each person is their own transaction under their own lock, so a double press, or two people
  pressing Add all on the same box at once, adds each person once: whoever comes second finds them added
  and skips them.
- **Skipped, never the whole box.** A person who cannot be added is left as they are and listed in
  `skipped` with the reason, and the rest are still added:
  - `"No name yet. Edit their card first."` / `"No company yet. Edit their card first."`: a blank name or
    company; any other field Add contact refuses names the field and says what it said, for example
    `"Name: Keep this to 200 characters or fewer. Edit their card first."`;
  - `"Restore <Company> first."`: at an Archived account;
  - `"Already in BD."`: their email or phone is a BD contact's now (where `/add` says 404 "That person is
    not on the review list."), for example a second person on one office phone once the first is added;
  - `"Already added to BD."` / `"Already marked as not a BD contact."`: decided meanwhile, by anyone;
  - `"That person is not on the review list."`: not on that proposal, or a skipped address. A person
    still on the list through another proposal comes back in `items` as they are, so the page keeps them.
- The proposal side is read once for the box, with no BD connection held; the window widens to the
  box's proposal as the drawer's does. With the proposal list `offline` nobody is on the list, so the
  answer is 503 `"The proposal list can't be reached right now. Nobody was added."` before anyone is
  touched.

Response 200: `added` (the emails added, in the order sent), `skipped` (`{email, name, reason}`, `name`
the card's or `null`), `items` (the card of every person named that is still a card, as it is now: an
added one `added` with `added_as`, a skipped one in whatever state they are in, so the page moves people
decided meanwhile to their tab) and `possible_duplicates` (how many of the people added were flagged):

```json
{ "ok": true, "added": ["lee.tran@switchgrass.example.com", "mia.thornton@switchgrass.example.com"], "skipped": [{ "email": "ann.roe@kawriver.example.com", "name": null, "reason": "No name yet. Edit their card first." }], "items": [{ "email": "lee.tran@switchgrass.example.com", "name": "Lee Tran", "state": "added", "added_as": "bd" }, { "email": "mia.thornton@switchgrass.example.com", "name": "Mia Thornton", "state": "added", "added_as": "bd" }, { "email": "ann.roe@kawriver.example.com", "name": null, "state": "to_review" }], "possible_duplicates": 0 }
```

(each item is the full card, as `GET /api/bd/review/candidates` gives it, shortened here.)

- 400 with `fields`: `project_id` `"Use a project id."`; `emails` `"Send the people's emails, 1 to 50 of
  them."` (not a list, empty, more than 50, or an entry that is not one address); `as_maintenance` `"Use
  true or false."`. Nobody is added.
- A manager is 403. The log line carries counts only (added, as maintenance, skipped, possible
  duplicates): never an email, a phone, a name, a company, a project or its id.
- Any other failure part-way (a 500, or an answer lost after the server finished) can leave the people
  before it added, since each person is their own transaction; the page reloads the list on any error.
  The box's note of who was skipped stays on To review even when nobody is left in the box.

#### `POST /api/bd/review/candidates/set-aside` (salesperson, assistant)

Not a BD contact (#1028): the person on a To review card goes to Not added for good (GLOSSARY "Not a BD
contact"). The person is their email, in the body:

```json
{ "email": "eli.marchetti@brightwater.example.com" }
```

Response: the card, now `not_a_bd_contact`, with who set them aside and when:

```json
{ "ok": true, "item": { "email": "eli.marchetti@brightwater.example.com", "name": "Eli Marchetti", "company": "Brightwater", "company_source": "email", "company_note": null, "phone": null, "state": "not_a_bd_contact", "added_by": null, "set_aside_by": { "id": 1, "name": "Avery Quill" }, "decided_at": "2026-11-04T10:12:00-06:00", "contact": null, "archived_account": null, "archived_contact": null, "account_kind": null, "account_name": null, "added_as": null, "proposals": [{ "project_id": "00000000-0000-4000-8000-000000000601", "project_name": "Tasting Room Floor", "scope_name": null, "pipeline": "gc", "bid": 21300.0, "sent_at": "2026-10-30T10:00:00-05:00", "outcome": "Lost" }] } }
```

- Sticky: a later proposal to the same person (inside the 90 days or not) never puts them back on To
  review; their Not added card shows it among their proposals. Only Move back returns them.
- The decision keeps who and when and a snapshot of the card (name, company, newest five proposals;
  never a phone or an email), so the Not added tab reads when the proposal side is down. What was typed
  on the card stays on the row.
- A set-aside person who becomes a BD contact another way (Add contact, an import) drops off Not added:
  already in BD is checked first, from their proposals (email, a proposal's phone, the typed phone) or
  from their snapshot (email or the typed phone only: a snapshot keeps no phone).
- 409 `"Already marked as not a BD contact."` (a second press, from anyone) or `"Already added to BD."`.
  The same per-person lock as Add and a correction, so two decisions about one person never clash
  silently: the second is told what the first decided.
- 404 `"That person is not on the review list."`: no proposal in the 90 days, already in BD, a skipped
  address, or the proposal list `offline`. Nothing is written.
- A person at an Archived account can be set aside (#1029: only Add is refused). A BD contact there keeps
  the account's name on the card the decision saves.
- 400 `email` `"Use one email address."`. A manager is 403.
- The log line says a person was set aside and how many proposals their card had: never an email, a
  phone, a name, a company or a project.

#### `POST /api/bd/review/candidates/move-back` (salesperson, assistant)

Move back (#1028): a person set aside goes back to To review, as if never decided, with what was typed on
their card (name, company, phone) kept. The person is their email, in the body:

```json
{ "email": "eli.marchetti@brightwater.example.com" }
```

Response: the card, `to_review` again; `listed`: whether they are on To review now (a proposal in the
90 days and not in BD; the page's To review even when the drawer's `project_id` widened the window); `in_bd`: whether a BD contact matches them (so they never will be); and
`freshness`, the proposal side's word, as the list gives it. With the proposal list `offline`, or no
proposal in the window, `listed` is `false` and the card has no proposals: they show on To review again
once a proposal in the window lists them. The page's toast says which of the three it was from these
fields, not from its last load.

```json
{ "ok": true, "item": { "email": "eli.marchetti@brightwater.example.com", "name": "Eli Marchetti", "company": "Brightwater", "company_source": "email", "company_note": null, "phone": null, "state": "to_review", "added_by": null, "set_aside_by": null, "decided_at": null, "contact": null, "archived_account": null, "archived_contact": null, "account_kind": null, "account_name": null, "added_as": null, "proposals": [{ "project_id": "00000000-0000-4000-8000-000000000601", "project_name": "Tasting Room Floor", "scope_name": null, "pipeline": "gc", "bid": 21300.0, "sent_at": "2026-10-30T10:00:00-05:00", "outcome": "Lost" }] }, "listed": true, "in_bd": false, "freshness": "live" }
```

- The row goes back to `to_review` with no decider, date or snapshot; with nothing typed on the card the
  row is deleted, since an untouched person has none.
- 409 `"That person is already on To review."` for a person on the list who is not set aside;
  `"Already added to BD."` for an added person.
- 404 `"That person is not on the review list."`: a skipped address, or a person neither set aside nor on
  the list now. Nothing is written.
- 400 `email` `"Use one email address."`. A manager is 403.
- The log line says a person was moved back and whether they are listed: never an email or a phone.

### Not built yet (503 after the role check)

These routes come over from BD as placeholders (#802, Q1, Q32): each checks the caller's access
exactly as the finished route will (no sign-in 401, no BD login or the wrong BD role 403), then
answers 503 `"unavailable"` with `"This part is not built yet (Phase N)."` (`"(a later phase)."` for
merge). They live in `backend/bd/routers/pending.py`. The rules below are BD's, kept here for when
each route is built; a route that gets built loses "not built yet" from its heading and its line in
`pending.py` in the same change. BD's service-token route (bd-candidates, the proposal tool's "Add to
BD" button) is not carried over; Add to BD comes back as a direct in-app call (#816).

#### `POST /api/bd/contacts/{id}/merge` (assistant, admin; not built yet)

Moves interactions, tasks and tags of `{id}` onto `into_id`, archives `{id}`, logs an event.

```json
{ "into_id": 21 }
```

```json
{ "ok": true, "contact": { "id": 21, "name": "Dana Whitlow" }, "merged_id": 33 }
```

#### `POST /api/bd/interactions/{id}/recommend` (salesperson; not built yet)

AI next action. Ask (again) for a suggestion on a logged entry. Runs the AI when `ai_enabled`, else the
fallback table. Never fails just because the AI is down: it answers `source: "fallback"`.

```json
{}
```

```json
{ "ok": true, "recommendation": { "id": 73, "contact_id": 25, "interaction_id": 104, "action": "Call about the clean room quote", "due_date": "2027-01-11", "reason": "Priya said the quote is in their January budget. Call early in January.", "source": "ai", "status": "pending", "created_at": "2026-11-03T12:06:00-06:00", "decided_at": null, "decided_by": null } }
```

#### `POST /api/bd/interactions/{id}/draft-followup` (salesperson; not built yet)

The missed-call follow-up. `{id}` is the voicemail or no-answer call. Drafts from the contact, recent
history and the attempt.

```json
{ "channel": "sms" }
```

```json
{ "ok": true, "draft": { "id": 82, "contact_id": 26, "interaction_id": 108, "channel": "sms", "to": "+17855550105", "subject": null, "body": "Hi Owen, Avery at Treadwell. Just left you a voicemail about the shop floor. Is there a good time to talk this week?", "source": "fallback", "status": "draft" } }
```

#### `POST /api/bd/interactions/{id}/send-followup` (salesperson; not built yet)

Sends the (possibly edited) draft, by email or by the phone provider for a text, and logs it as an
`email`/`sms` interaction with `counts_as_touch: false`. Email sends only 8 am–6 pm Central (409
otherwise). `{"channel": "none"}` records "Nothing" and hides the card.

```json
{ "draft_id": 81, "channel": "email", "subject": "Shop floor at Cedar Creek Concrete", "body": "Hi Priya,\n\nI tried you by phone on Monday about the shop floor. Is there a good time this week or next?\n\nThanks,\nAvery\nTreadwell" }
```

```json
{
  "ok": true,
  "draft": { "id": 81, "status": "sent" },
  "interaction": { "id": 1078, "contact_id": 25, "kind": "email", "direction": "out", "counts_as_touch": false, "occurred_at": "2026-11-04T10:55:00-06:00", "duration_s": null, "outcome": null, "summary": "Shop floor at Cedar Creek Concrete", "transcript": null, "recording_url": null, "provider": "resend", "external_id": "re_7d1f2c", "user": { "id": 1, "name": "Avery Quill" } }
}
```

`{"channel": "none"}` answers with nothing sent:

```json
{ "ok": true, "draft": null, "interaction": null }
```

A second send for the same call is 409 ("A follow-up was already handled for this call."). A
follow-up never counts toward pace and never closes a weekly task (only Done does, #1011; see
`POST /api/bd/contacts/{id}/interactions`).

#### `GET /api/bd/analytics` (manager; not built yet)

Query: `from`, `to` (dates, default 1 Jan this year to today, Central), `owner` (user id, default
all). A range whose start is after its end is 400. Response: `{ "ok": true, "analytics": Analytics }`
(see the object above), counted as its metric table says.

#### `GET /api/bd/analytics/export.csv` (manager; not built yet)

Same query. Answers `text/csv`, one row per contact: company, name, owner, category, lead source,
frequency, touches this year, last live, cadence status, confirmed. Not JSON.

#### `POST /api/bd/webhooks/telephony/quo` (public: the provider's signature, once built; not built yet)

The one BD route with no sign-in, at this exact path only (`main._AUTH_PUBLIC_PATHS` lists it; nothing
else under `/api/bd/webhooks/` is public). Body is the provider's own payload (Quo first). Once built,
the server verifies the signature (a bad one is 401), stores the event once (`integration_events`,
keyed on provider + event id), matches the number (a US one by its last 10 digits, any other country's
on its whole `phone_e164`, so a UK caller never lands on a US contact sharing those digits), and creates or updates the
interaction on `(provider, external_id)`. A later transcript or summary event updates the same row.
Unknown numbers go to the unmatched calls.

```json
{ "ok": true, "event_id": "EVa1b2c3", "result": "interaction_updated", "interaction_id": 109 }
```

`result`: `interaction_created` | `interaction_updated` | `unmatched` | `duplicate` | `ignored`.
