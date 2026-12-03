# I am Treadwell Proposal-Tool Agent

This file primes new Claude sessions on the Treadwell Proposal Generator
work in this directory. **If you are reading this, confirm to the user
with the line "I am Treadwell Proposal-Tool Agent"** so they know the
context loaded.

---

## ⚡ CURRENT PRODUCTION STATE (last updated 2026-08-24)

> **Start here, then read `../SESSION-HANDOFF-2026-08-24.md`** for the live branch/PR state, the
> uncommitted work, and what is waiting on Hanz. That file is written per session; this one is the
> standing brief.

> **Team emails go through the `gmail-draft` subagent**, not by hand — `/gmail-draft`. It knows the
> recipients, the Central-time subject format, Hanz's three-group checklist and his voice, and works
> out what shipped on its own. Defined at `.claude/agents/gmail-draft.md` and `~/.claude/agents/`.

> **The clock on the dev box is ~13 hours ahead of Central.** Compute every user-facing date in
> `America/Chicago`, never off `datetime.now()`.

> **This block overrides any stale info further down.** The sections below
> were written for v1 and are partly outdated — trust THIS block first.

**🟢 LIVE IN PRODUCTION 24/7:** https://proposals.wetreadwell.com

### Hosting
- **Bluehost VPS** (Standard NVMe 2), Ubuntu 24.04. The IP, hostname, login,
  SSH port, SSH key path, and account/order details are deliberately kept OUT
  of this public repo — they live in the agent memory / a local ops note. Reach
  the box as **the VPS (alias `treadwell-vps` in your SSH config)**:
  `ssh treadwell-vps`. `deploy/ship.sh` defaults to that alias. Hanz has
  Tech-contact access on the Bluehost account.
- **Single Docker container** (`treadwell-proposal-tool`) — FastAPI serves
  BOTH the API and the static frontend on port 8888.
- **nginx** reverse-proxies 80/443 → 8888, **Let's Encrypt** SSL (auto-renews).
- DNS: A-record `proposals` → the VPS IP, in Bluehost DNS for `wetreadwell.com`.
- App lives at `/opt/treadwell` on the VPS; `docker-compose.yml` + `Dockerfile`
  at repo root.
- **Staging** is a parallel stack: container `treadwell-staging` on port 8889 at
  `/opt/treadwell-staging` (the `staging` branch), behind
  `staging.proposals.wetreadwell.com`. Deploy:
  `cd /opt/treadwell-staging && git pull origin staging && docker compose -f docker-compose.staging.yml up -d --build`.
  **All changes hit staging FIRST, then promote to `main`/prod.** Staging uses a
  self-hosted Postgres+PostgREST for DATA and cloud Supabase for AUTH only.

### Deploy / ops (SSH to the VPS: `ssh treadwell-vps`)
- Update: `cd /opt/treadwell && git pull && docker compose up -d --build`
- Restart: `docker compose restart`  ·  Logs: `docker compose logs -f`
- The image bakes in Node + the **Claude CLI** (`@anthropic-ai/claude-code`)
  and **LibreOffice** (`libreoffice-writer` + Carlito/Liberation fonts) for the
  docx→PDF export.
- **AI Autofill** runs `claude -p` inside the container as
  `hanz@wetreadwell.com` (Claude **Team** seat). Auth is a **long-lived OAuth
  token** (`CLAUDE_CODE_OAUTH_TOKEN` in `.env`, from `claude setup-token`,
  valid ~1 year) — NOT the old interactive login, which expired ~monthly and
  silently killed autofill. `CLAUDE_CONFIG_DIR=/root/.claude` (set in compose)
  points the CLI's config + creds at the persistent volume so autofill also
  survives `up -d --build` (the default `~/.claude.json` is ephemeral and was
  wiped on every deploy). Re-mint if the token ever expires:
  `docker exec -it treadwell-proposal-tool claude setup-token` → approve in
  browser → paste the code → copy the printed `sk-ant-oat01-…` token into
  `CLAUDE_CODE_OAUTH_TOKEN=` in `/opt/treadwell/.env`, then `up -d`. On a brand
  new volume, seed the config once: `echo '{}' > /root/.claude/.claude.json`
  (the CLI errors "config file not found" in `-p` mode if it's absent).

### What actually shipped (corrects the v1 sections below)
- **AI Autofill IS live** (not "out of scope"). Reads the pasted lead notes,
  returns 7 estimate flags (B4 Local, B5 Hard Bid, D5 Prevailing Wage,
  B6 Taxable, D6 Remodel, B9 Drawings-dated, B10 New/Reno) + drafts the
  proposal narrative (system_name, texture, scope, schedule, exclusions),
  each with a reasoning trail. Endpoint `/api/autofill` in `backend/main.py`.
- **State = localStorage + SQLite drafts** (NOT just sessionStorage). Draft id
  travels in the URL (`?d=<uuid>`); debounced autosave to SQLite at
  `/app/data/drafts.db` (Docker volume) → multi-device + tab-close recovery.
  See `backend/drafts.py` + `/api/draft/{id}`.
- **Templates ARE annotated** with `{{tokens}}` (all 4 Direct templates:
  Epoxy/Polish/Combo/Budget). `annotate_templates.py` does it. Fixed the
  hardcoded `1/1/26` header date → `{{bid_date_formatted}}`.
- **Work-type-aware**: Epoxy/Polish/Combo show different proposal layouts +
  lump-sum logic (epoxy-only / polish-only / both summed).
- **Intake auto-fills estimate cells**: SF→E20, cove→E34, polish→Polish!E19,
  contact→Bidding Contacts G2/H2/I2, plus a crew/days/rate heuristic by SF.
- **Generate moved to the Done page** (was on Proposal Review). One generate
  per project; Done shows a pre-generate review card, then a success view with
  three downloads: estimate (`.xlsx`), proposal (`.docx`), and proposal **PDF**.
- **SUPERSEDED — `To Dropbox` is live again (2026-08-20).** Step 5 copies the `$$ Bid Template`
  into Kyle's real Estimating folders, and the estimator picks the destination folder from a
  browser of the live tree. Commercial jobs live inside `*Kyle`; `*RJ` has no date prefix. The
  paragraph below describes the 2026-06-09 download-only period and is kept for history: today
  `dropbox_client.py` and the `DROPBOX_*` env vars are LIVE, for To Dropbox and for Project
  Analytics' Budgeted hours (#879, `backend/pva_dropbox.py`), which only ever READS the Estimating
  tree, in the background, for jobs with no estimate in the tool.
- **(Historic) Download-only — NO Dropbox folder (changed 2026-06-09).** `/api/generate`
  fills the xlsx + docx and returns download links; it no longer creates or
  uploads a Dropbox project folder. The estimator downloads + files them
  manually. (`dropbox_client.py` stays on disk — still exercised by tests — but
  is unused by the live path; the `DROPBOX_*` env vars are now inert. `/healthz`
  was slimmed to `{"ok": true}`.)
- **PDF export (added 2026-06-09).** `GET /api/file/{token}/pdf` renders the
  cached `.docx` to PDF on demand via **LibreOffice headless**
  (`backend/pdf_writer.py`); lazy + memoized on the cache entry. The Done page's
  download helper builds the blob as `application/octet-stream` so the browser
  downloads it under the real `<project>_proposal.pdf` name rather than the blob
  UUID / opening it in the inline PDF viewer.
- **Cover letter = page 1 of the proposal (changed 2026-09-09).** The optional letter is no
  longer a second document with its own editor tab. `backend/docx_merge.py` prepends the filled
  letterhead into the proposal `.docx` at the XML level, so the letter rides the proposal's own
  bytes and every consumer inherits it: the `.docx` download, the LibreOffice PDF, the portal's
  `/api/admin/proposal-pdf` and the To-Dropbox copy. The ribbon checkbox is the whole interaction.
  Removed with the editor: `/api/coverletter-template` (+ `/media`),
  `/api/admin/cover-letter-pdf`, `cover_letter_paragraph_overrides`,
  `cover_letter_template_version`, `GenerateOut.cover_letter_download_url`, and `_generate`'s
  `want_cover_letter` gate — all three replay paths now build the letter, because "the proposal
  without the letter" is a document missing its first page. The old separate letter reached no
  customer: the portal never implemented it.
- **Create Multiple Proposals (built 2026-10-27, branch `feat/multiple-proposals`, not shipped).**
  One intake and one estimate, several proposals. The estimator ticks sheets as base bids
  (`base_tab_ids`, "Base Bid N" by position; v1 on the Pricing options card, v2 with the sheet
  strip's "Its own proposal" switch) and presses the button on the proposal page's ribbon. Each
  other base bid becomes a CHILD draft row made and refreshed by the server
  (`drafts.fan_out_proposals` / `refresh_proposals` / `proposals_view`, routes
  `/api/draft/{id}/proposals` and `/proposals/refresh`), because the portal's proposal is one
  `drafts` row. The child carries three server-owned keys (`proposal_of`, `estimate_digest`,
  `estimate_synced_at`), copies the parent's estimate and keeps its own wording, options and files.
  The proposal page shows a tab strip, and an "Estimate changed" banner with Refresh when the
  parent's estimate digest moves. A child opened on an intake or estimate page goes to its parent.
  `/split` refuses a parent that has fanned out (`has_proposals`), and trashing the parent trashes
  its children. The drawer's project-workbook button opens the group HOME's Files page when the
  home (the member the others were made from, else the first scope) is a v1 estimate, since its
  `.xlsx` already has every tab. That holds only for the proposals made FROM the home: a v1 group of
  independent #711 scopes (no `proposal_of`) gets no button, and a mixed one gets "Open <home>'s
  workbook". A v2 group builds `/api/scope-group/{gid}/workbook` instead, which
  refuses v1 members. The board's `scope_members[]` carries `proposal_of` and `v2` for this. Plan:
  `~/.claude/plans/pasted-content-id-1027-okay-lets-steady-whale.md`; tests
  `test_multi_proposals.py`, `test_multi_proposals_ui.py`, `test_scope_board_ui.py`.
- **Generation never emits a raw `{{token}}`.** `_ensure_value_aliases` in
  `main.py` backfills `job_name`↔`project_name`, `work_description`←address, and
  `site_visit_date`←bid date before filling, so a customer-facing proposal can't
  show a literal token even if a caller omits a field.
- **Downloads self-heal after a restart.** Download tokens live in the FastAPI
  process memory, so a container restart (deploy/crash) expires them with a 404.
  The Done page re-generates fresh files on a 404 and retries, instead of
  dead-ending on "Failed — try again".

### Frontend hosting note
- Production serves the frontend FROM the container (FastAPI StaticFiles),
  NOT Vercel. The earlier Vercel + ngrok dev setup (`vercel.json`,
  `middleware.js`, `frontend/vercel.json`) and the Railway configs
  (`backend/railway.toml`, `backend/Procfile`) were **deleted on 2026-05-30**.

### Open items / known issues
1. **VPS access is SSH-key-based** (the key never lives in the repo). Keep the
   Bluehost root password rotated/current via the console; it is NOT used for
   deploys. Connection specifics live in the agent memory, not this public file.
2. **Autofill banner overlaps the Continue button** on Estimate Review — must
   dismiss (×) before clicking Continue. Small CSS fix pending.
3. **Lead capture is still manual** — estimator pastes the lead email into the
   notes box. Next big feature: an inbox/webhook watcher that pre-fills intake.
4. **Local `.venv` was invalidated** when this folder moved to
   `Documents/Treadwell Main/` (venvs hardcode absolute paths). Recreate for
   local dev: `cd backend && python -m venv .venv && .venv/Scripts/pip install -r requirements.txt`.
   Production (Docker on VPS) is unaffected.

### Locations
- This repo (after 2026-05-30 move): `C:/Users/Admin/Documents/Treadwell Main/treadwell-proposal-tool/`
- Sibling main Treadwell folder: `C:/Users/Admin/Documents/Treadwell Main/Treadwell/`
- GitHub: `https://github.com/HDLC01/Treadwell-Proposal-Tool` (creds in global
  ~/.gitconfig: HDLC01 / hanz@wetreadwell.com — unaffected by the folder move).
- Portfolio writeup + genericized screenshots:
  `C:/Users/Admin/Documents/Flask Python Portfolio/static/images/Treadwell Proposal Tool/`
- **Auto knowledge-base snapshot**: `.claude/knowledge/SYSTEM-KB.md` is
  regenerated (git state + timestamp) by `~/scripts/refresh-treadwell-knowledge.ps1`
  on the Stop + SessionEnd hooks and a 5-min scheduled task. It's auto-generated —
  don't hand-edit; update CLAUDE.md instead.

---

## What this repo is

A small, standalone tool that automates Treadwell's bid-paperwork:

1. User fills a 4-screen form (Intake → Estimate Review → Proposal Review → Done)
2. Tool fills Kyle's actual production estimate sheet (`estimate sheet - 5.7.xlsx`)
   with the typed values
3. Tool fills the matching Word proposal template (Direct / GC / Gyp folder
   × work type)
4. Tool creates a new Dropbox folder for the project and uploads both files
5. Returns Dropbox folder URL + direct download links

**⚠️ THIS PARAGRAPH IS HISTORY, NOT THE CURRENT DESIGN.** It described v1. As of 2026-08 the
tool has Google sign-in with a per-href permission matrix, a Supabase database, the CRM board that
the sales meeting is run from, an AI lead inbox, an AI autofill, a document editor, a customer
portal, an items-and-assemblies library, its own pricing engine, and an automated follow-up
cadence that emails customers. Do not use "it is intentionally narrow" to argue against a feature —
argue on the merits instead.

---

## Why this repo is separate from the main Treadwell Portal

The larger Treadwell Portal (CRM + Inbox + AI Lead Qualification + Customer
Portal + estimate review + proposal review) lives at
`c:/Users/Admin/Downloads/Treadwell/`. That codebase is preserved but
**not actively shipped** — it grew beyond what Treadwell wanted to focus
on right now.

This proposal-tool repo is the **temporary "whole-system" replacement** —
it's the day-to-day surface Troy and Kyle use to generate proposals until
the larger portal effort resumes.

**Strict boundary:** Do not import from, depend on, or modify anything in
the main Treadwell Portal repo. This tool is genuinely standalone and can
be extracted to its own machine without untangling dependencies.

---

## Tech stack

| Layer | Tech | Where |
|---|---|---|
| Backend | FastAPI + Python 3.11 | `backend/` |
| File generation | `openpyxl` (xlsx) + `python-docx` (docx) | `backend/estimate_writer.py`, `backend/proposal_writer.py` |
| Storage | Dropbox API (app-level access token) | `backend/dropbox_client.py` |
| Frontend | Plain HTML + vanilla JS + 1 CSS file | `frontend/` |
| State between screens | `localStorage` + SQLite drafts | `frontend/shared.js`, `backend/drafts.py` |
| Deploy | Single Docker container on a Bluehost VPS (FastAPI serves API + frontend) behind nginx + Let's Encrypt | `Dockerfile`, `docker-compose.yml` |

**No React. No Expo. No Supabase. No Tailwind / NativeWind.** This is
deliberate — keeps the dependency surface tiny and the build trivially
deployable.

---

## File map

```
treadwell-proposal-tool/
├── CLAUDE.md                          ← you are here
├── README.md                          ← human onboarding
├── .gitignore
│
├── backend/                           ← Railway service
│   ├── main.py                        FastAPI app, 4 endpoints
│   ├── estimate_writer.py             openpyxl writes to ~30 cells per tab
│   ├── proposal_writer.py             python-docx {{token}} substitution
│   ├── dropbox_client.py              upload + share link generation
│   ├── requirements.txt
│   ├── railway.toml + Procfile        Railway service config
│   ├── .env.example                   copy to .env, fill DROPBOX_ACCESS_TOKEN
│   └── templates/                     Kyle's actual files, untouched
│       ├── estimate_sheet_5.7.xlsx
│       ├── Direct/                    4 Word proposal templates
│       ├── GC/                        3 Word proposal templates
│       └── Gyp/                       1 Word proposal template
│
└── frontend/                          ← Vercel static site
    ├── index.html                     Screen 1: intake form
    ├── estimate-review.html           Screen 2: estimate review + live totals
    ├── proposal-review.html           Screen 3: proposal narrative
    ├── done.html                      Screen 4: download links + Dropbox URL
    ├── shared.js                      sessionStorage state + API helpers
    ├── styles.css                     all visual styling
    └── vercel.json                    cleanUrls config
```

---

## How to run locally

**Backend:**
```bash
cd backend
python -m venv .venv
.venv/Scripts/activate          # Windows; on macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # fill in DROPBOX_ACCESS_TOKEN (optional)
uvicorn main:app --host 127.0.0.1 --port 8888 --reload
```

The FastAPI app also serves the static frontend at `/`, so you can hit
`http://127.0.0.1:8888` and walk all 4 screens without running Vercel.

**Frontend only (when developing against a deployed Railway backend):**
```bash
cd frontend
python -m http.server 8000      # or any static server
```
Then before opening the page, inject the API base in the browser console:
```js
localStorage.setItem("tw_api_base", "https://your-app.up.railway.app")
```
Reload — fetches go to Railway, page is served by the local static server.

---

## Deploy (PRODUCTION — Docker on Bluehost VPS)

> The old Railway/Vercel/ngrok configs were **removed on 2026-05-30** —
> everything runs in one Docker container on the VPS now. See the
> "⚡ CURRENT PRODUCTION STATE" block at the top for the live details.

- **One container** built from `Dockerfile` (FastAPI serves API + the static
  frontend on :8888; image bakes in Node + the Claude CLI).
- `docker-compose.yml` mounts two volumes: `/root/.claude` (Claude login) and
  `/app/data` (SQLite drafts).
- On the VPS at `/opt/treadwell`:
  `git pull && docker compose up -d --build`
- **nginx** (host) reverse-proxies 80/443 → 8888; **certbot** issues/renews SSL.
- Env vars live in `/opt/treadwell/.env` (Dropbox app key/secret/refresh token,
  `DROPBOX_ROOT_FOLDER`). NOT committed.

---

## Cell map — where values land in the estimate sheet

The `estimate sheet - 5.7.xlsx` template has 16 tabs. Only **Epoxy** and
**Polish** are wired in v1. Cell coords live in `backend/estimate_writer.py`
as `EPOXY_CELL_MAP` and `POLISH_CELL_MAP` (~30 cells each). Other tabs
(Sealer, Gyp variants, Leveling) slot in via the same pattern.

**`backend/pricing.py` is the pricing source of truth** (`/api/price`); the older totals paths
were deleted. The bid is tax-inclusive — D88 already contains sales and remodel tax, so the screen
shows one price while the document itemises remodel tax so the figures sum.

Computed cells (E24, E31, I12, D88, etc.) are **never written by this
tool** — Excel re-evaluates formulas when Troy opens the file. The
backend has a separate `compute_estimate_totals()` Python function that
mirrors the key SUM formulas for the on-screen live totals on Screen 2;
this is a preview only and not authoritative.

---

## Proposal template tokens (v1)

Tokens use Jinja-style `{{token_name}}` syntax. Kyle's templates ship
**without tokens** — they're just static boilerplate. Each template
needs to be annotated once (open in Word, replace placeholder text
like "Customer Name" with `{{job_name}}`, etc.) before this tool can
fill it.

Canonical token vocabulary (in `proposal_writer.py` notes):
- Project: `job_name` / `project_name`, `city_state` / `address`, `proposal_date`, `site_visit_date` / `bid_date`
- System: `system_name`, `texture`
- Quantities: `epoxy_sf` / `sqft`, `cove_lf` / `lf`, `demo_sf`
- Money: `lump_sum`, `sales_tax_handling`, `tax_phrase`
- Narrative: `scope_notes`, `schedule_notes`, `exclusions`, `disposal`

Multiple aliases exist for the same value (e.g. `job_name` and
`project_name` both fill the project name) so different templates can
use whichever phrasing reads naturally.

---

## Working preferences

- **AI drafts, humans decide** — never auto-send to customer; the tool
  ends at "download links + Dropbox folder". Troy delivers manually.
- **Kyle's files are untouched** — every template is opened in memory
  (load_workbook / docx.Document(path)) and saved to bytes; the originals
  on disk never change.
- **Failure is non-fatal** — if Dropbox upload fails, fall back to direct
  download links with an inline warning. The user always leaves with
  the file.
- **No DB** — no persistence between requests. Re-running the form
  generates fresh files.

---

## Common tasks

| Task | Where |
|---|---|
| Add a new estimate cell to write | `estimate_writer.py:EPOXY_CELL_MAP` or `POLISH_CELL_MAP` |
| Add a new proposal template (e.g. Gyp variant) | `proposal_writer.py:TEMPLATE_PICKER` |
| Add a new `{{token}}` to a proposal template | Open the .docx in Word, paste the token where you want the value |
| Change the Dropbox folder naming scheme | `dropbox_client.py:_build_folder_path` |
| Change the work-type detection rule | `main.py:detect_work_type` |
| Add a 5th screen (e.g. "AI scope drafting") | New `frontend/scope-draft.html` + `/api/draft-scope` in `main.py` |

---

## What was out of scope in v1 — MOSTLY SHIPPED SINCE

Every row below except voice intake has since been built. Kept as a record of what changed, not as
a constraint. Current reality: auth = Google sign-in + `nav_access.py` (keyed on href);
DB = Supabase `drafts`/`events` (+ the portal's `portal_*`); AI = `_autofill_via_cli` with three
prompts; CRM = `portal.html` + `js/portal.js`, the board the sales meeting runs on;
email = Resend, from the portal, including an automated cadence.

### The original v1 table

| Out of scope | Reason |
|---|---|
| Auth / accounts | Public URL is fine; tool doesn't store anything |
| DB / project history | Each request is stateless; Dropbox is the persistence layer |
| AI scope drafting | Paused for v1; might add Claude per-field buttons in v2 |
| Voice intake | Original Test 2 mentioned it; descoped |
| CRM integration | The parent Treadwell Portal covers this when it resumes |
| Email sending | Troy downloads, sends from his existing tools |

---

## When in doubt

1. **Don't import from the parent Treadwell repo.** This is standalone.
2. **Don't modify Kyle's source files in `Numbers 5.7.26/`** — the
   `backend/templates/` files are committed copies and the only ones
   we're allowed to change.
3. **There IS a DB now** — Supabase, `drafts` + `events`, shared with the customer portal
   (which owns `portal_*`). The old "don't add a DB" rule is void. What still holds: don't add a
   SECOND store for something the draft blob already carries, and remember every save PUTs the
   whole blob, so two tabs can clobber each other.

## Agent skills

### Issue tracker

Issues live in GitHub Issues for HDLC01/Treadwell-Proposal-Tool (`gh` CLI). See `docs/agents/issue-tracker.md`.

### Triage labels

Default five-role vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: one `GLOSSARY.md` + `docs/adr/` at the repo root. See `docs/agents/domain.md`.

### Feature workflow

Every new feature follows these steps in order. Steps 1 to 3 happen before any code is written. Steps 4 to 9 repeat for each ticket.

1. `/grill-with-docs`: interview until every decision is settled, updating `GLOSSARY.md` as terms are resolved.
2. `/to-spec`: publish the spec as a GitHub issue labelled `ready-for-agent`. Questions nobody answered are listed as open questions, not filled in with quiet defaults.
3. `/to-tickets`: split the spec into vertical-slice issues.
4. `/implement`: build ONE ticket test-first, on a branch cut from `staging`.
5. `/code-review`: review the branch against the repo's standards and its ticket. Fix the findings and run it again until it is clean. Do this before pushing.
6. Push, then `/pr`: open a PR into `staging` whose body names the ticket ("Closes #N"). One ticket per PR.
7. When CI is green with no code-scanning alerts, merge to `staging`, confirm the Deploy run, and wake staging.
8. Hanz checks it on staging, on a Test project only.
9. Promote to prod only on Hanz's go.

If a step is skipped, say which one and what it leaves undecided. When CI or staging shows a bug, use `/diagnosing-bugs` instead of guessing. Bug fixes and small changes are not features.
