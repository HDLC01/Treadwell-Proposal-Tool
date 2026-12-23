"""
Treadwell Proposal Generator — standalone FastAPI app.

Single-purpose: take a project's intake + estimate + proposal narrative
fields, produce a filled .xlsx estimate sheet and .docx proposal, optionally
push both to a new Dropbox folder, return links.

No auth, no DB. Each request is stateless.

Run locally:
    cd proposal-tool/backend
    pip install -r requirements.txt
    uvicorn main:app --host 127.0.0.1 --port 8888 --reload

Then open http://127.0.0.1:8888 in a browser.
"""
from __future__ import annotations

import base64
import calendar
import copy
import hashlib
import io
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import cachetools

# Auto-load .env from this folder so the user doesn't have to source it
# before running uvicorn. In production (Railway), the platform sets
# the env vars directly — load_dotenv is a no-op if .env doesn't exist.
# override=True so .env values win over any empty shell env vars that
# Windows might have pre-set during PowerShell startup.
try:
    from dotenv import load_dotenv
    _env_path = Path(__file__).parent / ".env"
    _loaded = load_dotenv(_env_path, override=True)
    print(f"[main] load_dotenv({_env_path}) = {_loaded}")
    print(f"[main] DROPBOX_APP_KEY set: {bool(os.environ.get('DROPBOX_APP_KEY'))}")
    print(f"[main] DROPBOX_REFRESH_TOKEN set: {bool(os.environ.get('DROPBOX_REFRESH_TOKEN'))}")
except ImportError:
    pass

import docx
from docx.text.paragraph import Paragraph
import pypdf
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

import acceptance_signature
import address_suggest
import analytics_export
import audit
import basisboard_client
import calendar_events
import certificate_writer
import condition_defaults
import cover_letter_writer
import docx_merge
import digest_worker
import distance
import drafts
import dropbox_client
import estimate_writer
import info_sheet_writer
import invoice_writer
import leads
import leads_worker
import bell
import bell_timers
import notification_worker
import library
import item_categories
import markup
import nav_access
import notification_store
import pdf_writer
import pipelines
import project_facts
import special_permissions
import v2_pipeline
import price_rules
import pricing
import profiles
import project_calendar
import plan_vs_actual
import plan_vs_actual_xlsx
import pva_budget
import pva_claude
import pva_settings
import pva_refresh_worker
import pva_alerts
import proposal_fonts
import raken
import raken_actuals
import raken_mcp
import proposal_writer
import pull_window
import project_gmail
import reference_tax
import sent_proposal_people
import supabase_client
import template_versions
from bd import api as bd_api
from bd import call_summary_worker as bd_call_summary_worker
from bd import find_email_worker as bd_find_email_worker
from bd import nightly_search as bd_nightly_search
from bd import sent_proposals as bd_sent_proposals
import claude_web_runner
from bd import web as bd_web
from bd import weekly_worker as bd_weekly_worker
from bd.routers import gmail as bd_gmail
from bd.routers import pending as bd_pending
from bd.routers import recorder as bd_recorder
import verbal_intake

_SUPER_ADMIN_EMAIL = (os.environ.get("SUPER_ADMIN_EMAIL") or "").strip().lower()


# ─── Logging ──────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("proposal_tool")


# ─── App + middleware ─────────────────────────────────────────────────
# Expose interactive API docs only in dev; disable in prod to avoid leaking
# the full endpoint surface + schemas to anonymous visitors.
_docs = os.environ.get("ENVIRONMENT", "production").lower() in {"development", "dev", "local"}
app = FastAPI(
    title="Treadwell Proposal Generator",
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

# gzip every response over ~500 bytes. The estimate-sheet grid JSON is the
# heavy hitter (~2.1 MB raw for the Epoxy tab); gzip takes it to ~90 KB
# (-95%), turning a ~14 s first paint into ~1-2 s. Cheap and global.
app.add_middleware(GZipMiddleware, minimum_size=500)

app.add_middleware(
    CORSMiddleware,
    # Same-origin in production (frontend served by us); permissive for dev.
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─── Conditional-GET helper (ETag / 304) ──────────────────────────────
def _json_fallback(o: Any) -> Any:
    """What `json.dumps` should do with a value it has no encoder for.

    `json.dumps` only reaches this for a LEAF it cannot serialize, so the whole
    payload is never walked — which is the entire point of it replacing the
    eager `jsonable_encoder` pass below.

    Two layers, deliberately:

      1. `jsonable_encoder` on the single offending value. It is FastAPI's own
         table, so anything it used to convert on the way out still converts to
         exactly the same JSON — a `datetime.timedelta`, the one openpyxl type
         that can genuinely reach here, still becomes `total_seconds()` and not
         a string. openpyxl hands back a timedelta for a duration-formatted
         cell ([h]:mm), and no cell in today's template carries that format —
         but Kyle edits the template, and a number format changed in Excel must
         not be able to turn a rendered sheet into a 500.

      2. `str(o)` if even that raises. This is STRICTLY safer than what shipped
         before: the old eager encoder raised out of the handler, so an
         unconvertible value anywhere in a grid took the whole sheet down. Now
         the worst case is one cell rendering as its repr.

    THE ONE PLACE THIS IS NOT A SUPERSET OF THE OLD BEHAVIOUR: dict KEYS.
    `json.dumps` calls `default=` for values only; a key that is not
    str/int/float/bool/None is a TypeError it never offers to anybody, while the
    eager encoder used to stringify it on the way past. No payload served
    through `_versioned_json` has such a key today — `row_heights` and
    `col_widths` are keyed by row and column NUMBER, which `json.dumps` writes
    as decimal strings exactly as the old path did, and all six endpoints are
    asserted byte-identical in test_versioned_json_encoding.py. Worth knowing
    before adding a payload keyed by anything stranger.
    """
    try:
        return jsonable_encoder(o)
    except Exception:  # noqa: BLE001 — a weird cell is never worth a 500
        return str(o)


class _CompactJSONResponse(JSONResponse):
    """Starlette's JSONResponse plus `default=_json_fallback`.

    Starlette's `render` hardcodes its `json.dumps` call, so the only way to add
    a `default=` is to override it. Every other argument is copied verbatim from
    the base class — same separators, same `ensure_ascii=False`, same
    `allow_nan=False` — so the bytes are identical to what JSONResponse
    produced, for every value that has an encoder.
    """

    def render(self, content: Any) -> bytes:
        return json.dumps(
            content,
            ensure_ascii=False,
            allow_nan=False,
            indent=None,
            separators=(",", ":"),
            default=_json_fallback,
        ).encode("utf-8")


def _versioned_json(request: Request, payload: Any, *, version: str) -> Response:
    """Serve `payload` as JSON with an ETag derived from `version`, honoring
    `If-None-Match` so the browser revalidates cheaply (304, no body) instead
    of re-downloading static-ish data (sheet grids, named ranges, system list).

    `Cache-Control: no-cache` = the browser MAY cache but must revalidate every
    time. Because `version` embeds the source file's mtime, a deploy that
    changes the template/recipes changes the ETag and busts the cache safely.

    NO `jsonable_encoder` HERE, AND THAT IS THE POINT. It used to wrap `payload`
    on the way into the response, and on this payload it was a pure no-op that
    cost more than the serialization it preceded: it rebuilt every dict and list
    in a 1.2 MB Epoxy grid to hand `json.dumps` a structure that was already
    JSON-native, because `_normalize_cell_value` in estimate_writer.py has
    already turned openpyxl's dates into strings by the time a grid gets here.
    Measured 2026-09-17 through the real ASGI stack, grids already cached: a
    16-tab estimate-review load spent 385 ms of its 634 ms inside
    `jsonable_encoder` — 61% of the request time, for byte-identical output
    (asserted on all 16 tabs in test_versioned_json_encoding.py).

    The safety it was providing is not lost, it is just paid lazily: see
    `_json_fallback`, which is now the only thing that ever calls it.

    THE WIN IS ON COLD LOADS ONLY. An `If-None-Match` hit returns two lines
    above this, so the warm steady state — a browser revalidating tabs it
    already holds — never reached the encoder in the first place. What got
    faster is the first estimate-review after a deploy, and any tab a browser
    has not cached yet.

    NOT DONE ON PURPOSE: this does not gzip the body itself and cache the
    result. gzip is not the expensive part (70 ms for all 16 tabs at level 9,
    measured), so pre-compressing only wins anything if the compressed bytes are
    cached — and a body cache needs a key. The obvious key, the ETag, is NOT
    safe today: `/api/sheets` and `/api/named-expressions` both pass
    `version=_template_version()`, so they already share an ETag. That is
    harmless for HTTP, where an ETag means nothing outside its own URL, but a
    server-side cache keyed on it would serve one endpoint's body from the
    other. A cache here has to be keyed on (path, query, version), and that is
    a bigger change than the measured ~170 ms it would buy.
    """
    etag = 'W/"' + hashlib.md5(version.encode()).hexdigest()[:16] + '"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return _CompactJSONResponse(content=payload, headers=headers)


def _template_version() -> str:
    """Cache version token for template-derived endpoints — the .xlsx mtime
    (changes on deploy when the committed template changes)."""
    return str(estimate_writer.TEMPLATE_PATH.stat().st_mtime_ns)


# ─── Auth gate (Supabase Google login, @wetreadwell.com only) ──────────
# One middleware gates EVERY /api/* route so no endpoint can be forgotten.
# Public exceptions: /healthz (monitoring), /api/public-config (frontend needs
# it to init the login client), and OPTIONS (CORS preflight). Static frontend
# pages are served freely — they hold no data and gate themselves client-side;
# the protection is this API check. NOTE: /api/file/* downloads are NO LONGER
# public — the Done page holds a Supabase session and now sends the bearer on
# downloads, so a leaked capability-token URL alone can't fetch a file.
_AUTH_PUBLIC_PATHS = {"/healthz", "/api/public-config",
                      # server-to-server (the customer portal renders the proposal
                      # PDF on demand); gated by SERVICE_TOKEN inside the handler.
                      "/api/admin/proposal-pdf",
                      # same deal for the deposit invoice — the portal owns deposits
                      # but has no LibreOffice, so it renders here.
                      "/api/admin/deposit-invoice",
                      # and for the signed contract: the portal holds the signature
                      # facts, this repo holds the document generator.
                      "/api/admin/signed-contract",
                      # The BD CRM's telephony webhook (#806): the provider will prove itself with
                      # its signature. ONE exact path; not built yet, so it answers 503.
                      bd_pending.WEBHOOK_PATH,
                      # The BD Call recorder's two routes (#846): the recorder on a salesperson's
                      # computer signs in with its recorder key, checked by BD itself, never with a
                      # Google sign-in. Exact paths; a key opens nothing else.
                      *bd_recorder.RECORDER_PATHS}


# Public for GET only. Raken sends the browser back to /api/raken/callback with no Authorization
# header (this app has no cookies), so that GET cannot know who is calling. It does nothing but bounce
# the code and state to the Project Analytics page, which hands them to the admin-only POST on the
# same path. See backend/raken.py.
# BD's Gmail callback is the same kind of visit: Google sends the browser back with ?code&state and no
# sign-in header. Its door is the signed, single-use, 10-minute state (backend/bd/gmail_drafts.py), and
# it answers only with a redirect to a /bd/ page of this origin or a project board's Follow-up tab.
_AUTH_PUBLIC_GET_PATHS = {"/api/raken/callback", bd_gmail.CALLBACK_PATH}


def _auth_is_public(path: str, method: str) -> bool:
    if method == "OPTIONS":
        return True
    if not path.startswith("/api/"):
        return True
    if path in _AUTH_PUBLIC_PATHS:
        return True
    if method in ("GET", "HEAD") and path in _AUTH_PUBLIC_GET_PATHS:
        return True
    return False


# ─── Audit middleware (who did what) ──────────────────────────────────
# Records authenticated state-changing actions + sensitive-data reads so a later
# "who deleted this / who viewed these contacts" question is answerable. Runs
# INSIDE _auth_gate (registered BEFORE it → Starlette LIFO makes auth the outer
# layer), so reading request.state.user_email AFTER call_next sees what the auth
# gate set. Entire step is try/except — it can never alter a response or throw.
_AUDIT_SENSITIVE = ("/admin", "/contacts", "/export", "/file", "/download")
_AUDIT_STATE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _audit_path(path: str) -> str:
    """Redact the capability token from /api/file/<token>[/pdf] before logging."""
    if path.startswith("/api/file/"):
        rest = path[len("/api/file/"):]
        return "/api/file/<redacted>" + ("/pdf" if rest.endswith("/pdf") else "")
    return path


def _client_ip(request: Request) -> Optional[str]:
    """Client IP, honoring the first hop of X-Forwarded-For (nginx sits in front)."""
    xff = request.headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else None


async def _audit_log(request: Request, call_next):
    response = await call_next(request)
    try:
        method = request.method
        path = request.url.path
        if method != "OPTIONS" and path != "/healthz" and (
            method in _AUDIT_STATE_METHODS
            or any(s in path for s in _AUDIT_SENSITIVE)
        ):
            audit.audit_log({
                "ts": datetime.now(timezone.utc).isoformat(),
                "evt": "audit",
                "user": getattr(request.state, "user_email", None) or "anon",
                "method": method,
                "path": _audit_path(path),
                "status": response.status_code,
                "ip": _client_ip(request),
            })
    except Exception:  # noqa: BLE001 — audit must never break the request
        pass
    return response


# ─── Nav gate (which sidebar tabs a role may reach) ────────────────────
# Hanz, 2026-08-19, on the Admin page's role matrix: "I cant toggle these on and off?" Asked whether
# hiding the tab was enough, he chose REAL BLOCKING — so a denied role's own API prefixes refuse
# rather than merely vanish from the menu. backend/nav_access.py holds the policy, the capability
# table, and the reasons it ships denying nothing at all.
#
# ONE MIDDLEWARE, NOT PER-ROUTE DECORATORS. api_history, api_list_trash and api_followup_settings
# take no `request` parameter at all, so decorators would mean editing every signature — and a route
# added later under a prefix a tab already owns would be ungated until somebody remembered. This
# edits no handler and covers the new route on its own.
#
# THE .html IS NOT GATED HERE, and that is accepted rather than a gap left open. There is no cookie
# anywhere in this app — the Supabase session lives in localStorage and the only credential is the
# Authorization header — so a browser NAVIGATING to /leads.html carries no identity to judge. What
# makes it harmless: nothing is server-side templated, every page is an inert shell served by
# NoCacheStaticFiles, and 100% of its content arrives over /api/*. A denied member gets a page that
# paints a refusal card and whose data calls 403. Session cookies were the alternative and were
# rejected: they need an interstitial plus a token refresh on every navigation, which turns a
# 30-second Supabase blip into everybody bounced to sign-in.
async def _nav_gate(request: Request, call_next):
    # Public paths carry no identity — _auth_gate waved them through without setting one — so there
    # is no role to read and nothing to decide. Reusing its own predicate keeps ONE answer to
    # "is this request identified" rather than a second list that drifts from the first.
    if _auth_is_public(request.url.path, request.method):
        return await call_next(request)
    try:
        prof = _caller_profile(request) or {}
        role = prof.get("role") or "user"
        # A PAUSED OR BANNED ACCOUNT IS STOPPED ON ITS NEXT REQUEST (security audit, 2026-09-28).
        # Pausing someone on the Admin page used to change a label only: their open session kept
        # working until its token expired, and a ban only blocked their NEXT sign-in. /api/me stays
        # open so the page can still say who is signed in. The profile cache lives 30 s and is
        # cleared on every status change, so this takes effect within seconds.
        if (prof.get("status") or "active") in ("paused", "banned") and request.url.path != "/api/me":
            return JSONResponse(status_code=403, content={
                "ok": False, "account_paused": True,
                "error": "Your account is paused. Ask an admin to turn it back on."})
        # A tab given to this person on the Special permissions card is open to them whatever their
        # role says, so the gate asks about THEIR policy (the role's, minus their granted tabs).
        denied = nav_access.is_api_denied(role, request.url.path,
                                          _nav_policy_for(role, prof.get("email") or _user_email(request)))
    except Exception as exc:  # noqa: BLE001
        # FAIL OPEN. This is an internal tool with three accounts where a lockout is an outage the
        # affected person cannot fix, and the data behind these routes is still behind the existing
        # _require_admin gates. Failing closed would turn a database blip into a company-wide outage
        # to save nothing.
        log.warning("nav gate open (policy could not be evaluated for %s): %s",
                    request.url.path, exc)
        return await call_next(request)
    if denied:
        return JSONResponse(status_code=403, content={
            "ok": False, "nav_denied": True,
            "error": "That isn't available on your account. An admin can turn it on from the "
                     "Admin page."})
    return await call_next(request)


# Registered BEFORE _auth_gate so it ends up INSIDE it. Starlette wraps the most recently added
# middleware OUTERMOST (add_middleware inserts at index 0, and the stack is built by walking that
# list in reverse) — the same mechanic that makes _audit_log, registered last, the outer layer that
# sees even 401s. Inside is the only correct place for this one: it reads the caller's ROLE, which
# needs the identity _auth_gate puts on request.state.
app.middleware("http")(_nav_gate)


@app.middleware("http")
async def _auth_gate(request: Request, call_next):
    if _auth_is_public(request.url.path, request.method):
        return await call_next(request)
    try:
        identity = supabase_client.verify_identity(request.headers.get("authorization"))
    except supabase_client.AuthError as exc:
        return JSONResponse(status_code=exc.status, content={"ok": False, "error": exc.detail})
    # The verified identity stays on the request: the email for the tool's own readers, and the
    # whole of it (email, subject id, display name) for the BD CRM, which trusts this gate (#806).
    request.state.user_email = identity["email"]
    request.state.auth_identity = identity
    return await call_next(request)


# Register the audit middleware LAST so it is the OUTERMOST layer: it wraps
# _auth_gate and therefore records even unauthenticated / 401 attempts too
# (consistent with the News Feed + Roadmap audit). It still reads
# request.state.user_email (set by _auth_gate) after call_next returns.
app.middleware("http")(_audit_log)


def _user_email(request: Request) -> Optional[str]:
    return getattr(request.state, "user_email", None)


@app.get("/api/public-config")
def api_public_config() -> Dict[str, Any]:
    """Publishable config the static frontend needs to init Supabase Auth.
    The anon key is safe to expose; the service-role key never leaves the server."""
    return {
        "supabase_url": supabase_client.supabase_url(),
        "supabase_anon_key": supabase_client.anon_key(),
        "allowed_domain": supabase_client.ALLOWED_DOMAIN,
    }


# ─── Schemas ──────────────────────────────────────────────────────────
class DetectWorkTypeIn(BaseModel):
    """Inputs for work-type auto-detection (Screen 1 → Screen 2 hop)."""

    system_1_sf: float = 0
    system_2_sf: float = 0
    polish_sf:   float = 0


class DetectWorkTypeOut(BaseModel):
    work_type: str  # "epoxy" | "polish" | "combo"


class GenerateIn(BaseModel):
    """Final payload from Screen 3's Generate button."""

    work_type: str = "epoxy"
    audience:  str = "Direct"  # "Direct" | "GC" | (other)
    # All intake + estimate + proposal fields flattened
    values: Dict[str, Any] = Field(default_factory=dict)
    # Direct cell-for-cell writes (Estimate Review verbatim mode):
    #   { "Epoxy!E20": 18000, "Polish!C20": 0.07, ... }
    cell_values: Dict[str, Any] = Field(default_factory=dict)
    # Custom material lines -> Epoxy spare "=B*C" rows:
    #   [{"label": "Super Stick", "qty": 2, "unit_price": 50}, ...]
    extras: list = Field(default_factory=list)
    # Authoritative bid from the 5.7-recipe engine (computed on Screen 2).
    # Echoed back in the response `totals` so nothing shows a stale number.
    computed_bid: Dict[str, Any] | None = None
    # Structured proposal price lines (options / unit prices): [{"label","amount"}].
    # Rendered as repeatable {{#price_line}} rows under PRICE; NOT priced into the bid.
    price_lines: list = Field(default_factory=list)
    # Combo per-option price breakout (pre-formatted): [{"amount_formatted","label"}]
    # e.g. "$28,400" / "Option 1: Epoxy flooring as described above (…INCLUDED)",
    # "$1,200" / "Kansas Remodel Tax", "$29,600" / "Total", then Option 2 (Polish).
    # When present, these render FIRST under PRICE and the combined single-bid line
    # is suppressed (the two option totals ARE the price).
    combo_options: list = Field(default_factory=list)
    # Recommended ALTERNATE system bid (the full /api/price response with an
    # `alternate_full_bid` + `alternate`), and its proposal label.
    alternate_computed_bid: Dict[str, Any] | None = None
    alternate_label: str = ""
    # Conditional {{#remodel}} line: [{"amount_formatted": "$x"}] when a remodel
    # tax applies, [] (the default) when the remodel toggle is off.
    remodel: list = Field(default_factory=list)
    # Per-room priced options (per-room jobs). Each: {id, name, role, bid:{total,
    # sales_tax, remodel}, notes_auto:[...], notes_manual:[...]}. Derived from the
    # epoxy-layout estimate tabs; drives the proposal {{#room}} options block.
    rooms: list = Field(default_factory=list)
    # Worksheets the user duplicated in the editor: [{id, source, role}]. The
    # backend clones `source` into a sheet titled `id` so the copy's
    # "<id>!<addr>" cell_values land.
    tab_copies: list = Field(default_factory=list)
    # Display labels for renamed tabs: {internal_id: label}. Applied to the .xlsx
    # worksheet titles (with cross-sheet formula refs rewritten) at the very end.
    tab_labels: Dict[str, Any] = Field(default_factory=dict)
    # Drag-to-reorder worksheet order, by internal id. Applied to the .xlsx tab order.
    tab_order: list = Field(default_factory=list)
    # Structural edits (insert/delete rows & columns), in the order made:
    # [{sheet, kind: insert_rows|delete_rows|insert_cols|delete_cols, at, count}].
    # Replayed onto the workbook with formula/merge/lock-map translation.
    tab_structs: list = Field(default_factory=list)
    # Per-sheet cell-lock overrides from the grid's "Lock cell" toolbar button:
    # {sheetId: {"lock": [addr...], "unlock": [addr...]}}, addresses in CURRENT
    # grid coordinates. Merged over the default rate/markup/tax locks in the
    # generated .xlsx (estimate_writer._resolve_ws_layouts). Normalized there
    # (_norm_lock_overrides) — never trusted raw.
    lock_overrides: Dict[str, Any] = Field(default_factory=dict)
    # Editable proposal NOTES (one string per bullet). Empty -> standard per-work-type
    # boilerplate is used (so the notes never vanish).
    notes: list = Field(default_factory=list)
    # Proposal Review's document editor: free-text edits to template paragraphs
    # OUTSIDE the priced/repeatable regions (see /api/proposal-template).
    # [{"id": <int, from that endpoint>, "text": "<resolved plain text>"}].
    # Sanitized in api_generate (cap 500, coerce id->int/text->str) before
    # reaching proposal_writer.fill_proposal — see _sanitize_paragraph_overrides.
    paragraph_overrides: list = Field(default_factory=list)
    # Proposal Review's document editor: boxes the estimator dragged or resized.
    # {"<box id from /api/proposal-template geometry>":
    #     {"h_pt": <float>, "w_pt": <float>, "x_pt": <float>, "y_pt": <float>}}.
    # All four fields optional and independent: a box can be moved without being resized. x/y are
    # the box's top-left corner in PAGE POINTS, the same coordinate system the geometry payload
    # reports, so the number the handle showed is the number the writer receives.
    # A DICT keyed by id, not a list — a list's positions shift, and a stale draft would then
    # resize a different box than the one that was dragged. Rides the SAME template_version
    # guard as paragraph_overrides below (the ids are positions in the same template file), and
    # is re-validated independently by proposal_writer._sanitize_box_overrides.
    box_overrides: dict = Field(default_factory=dict)
    # The proposal template version the paragraph_overrides ids were captured
    # against (echoed from /api/proposal-template). Since annotation shifts the
    # editable-block ids, api_generate DROPS paragraph_overrides when this is
    # non-empty AND doesn't match the current template's version (fail-safe so a
    # stale draft can't misapply ids). Empty = legacy caller = apply unchanged.
    template_version: str = ""
    # Proposal Review doc editor: per-option DISPLAY overrides for the WORK
    # {{#system}} rows — [{name_line?, texture_line?, area_line?, name?, texture?,
    # sqft?, prefix?, texture_label?, area_label?}] positionally aligned with
    # _build_epoxy_systems() output (index i -> systems[i]). The three `*_line`
    # keys are the WHOLE row as the estimator rewrote it (the only channel that
    # reaches the static words around a token); the rest are the older per-field
    # keys, still read so a draft saved under the island editor keeps its text.
    # These edit only the
    # proposal's displayed text; they are NEVER written back to cell_values and
    # NEVER affect pricing. Applied for epoxy only (other work types pass
    # systems=None). Sanitized index-preserving — see _sanitize_system_overrides.
    system_overrides: list = Field(default_factory=list)
    # Proposal Review doc editor: per-line DISPLAY overrides for the PRICE
    # section — {"options": {<option id>: {label?, amount?}}, "manual":
    # [{label?, amount?}...] (index-aligned with `price_lines`), "single_bid":
    # {amount?, tax_phrase?}}. DISPLAY-ONLY: these override the shown label/amount
    # text on the proposal's PRICE lines; they NEVER touch cell_values, the .xlsx,
    # or GenerateOut totals. Sanitized in api_generate — see _sanitize_price_overrides.
    price_overrides: Dict[str, Any] = Field(default_factory=dict)
    # Proposal Review: the WORK {{#system}} picks resolved from the BASE tab's
    # sheet cells (name + SF + cove LF per system) so the docx Area matches the
    # on-screen preview even when the base is a copy tab. [{name?, sf, lf}].
    # Empty -> _build_epoxy_systems keeps its legacy Epoxy!-cell reads (stale
    # drafts / the To-Dropbox reconstruction path). Sanitized in api_generate.
    sheet_systems: list = Field(default_factory=list)
    # ── Cover Letter (optional, shown to the customer BEFORE the proposal) ──
    #
    # OFF by default, and that default is what makes every existing draft safe:
    # `GenerateIn(**proposal_payload)` is how the portal PDF, the revision replay
    # and the To-Dropbox re-upload rebuild a frozen payload, and a payload saved
    # before this feature simply carries none of these three keys.
    #
    # They also need NO new persistence. `proposal_payload` is the whole
    # GenerateIn body, stored on the draft and copied verbatim into a revision
    # when a proposal is sent — so the letter a customer sees is pinned to the
    # revision exactly as the proposal is, for free. (Which is the point: a
    # letter that quietly re-rendered from the live draft would contradict the
    # pinned prices on the page below it.)
    #
    cover_letter_enabled: bool = False
    # The cover-letter document editor's free-text paragraph edits, restored
    # 2026-09-11 — Hanz wanted the wording editable again, on the same Proposal
    # Review canvas as the proposal itself rather than a separate tab this time.
    #   {"<block id from /api/coverletter-template>": {text?, runs?, para?}}
    #
    # Its own channel rather than a bucket inside `paragraph_overrides`: those
    # ids are positions in a walk over the PROPOSAL template, and mixing two
    # documents' ids in one list is how an edit lands on the wrong paragraph.
    #
    # A DICT KEYED BY ID, like `box_overrides` and unlike the proposal's list of
    # {id, text} — the entry cannot exist without its id, so there is no shape in
    # which an override travels with no idea which paragraph it belongs to.
    # Normalized back to the writer's list form (and validated entry by entry by
    # the SAME sanitizer the proposal uses) in _sanitize_cover_letter_overrides.
    cover_letter_paragraph_overrides: dict = Field(default_factory=dict)
    # The cover-letter template version those ids were captured against, echoed
    # from /api/coverletter-template. Same fail-safe as `template_version` above:
    # non-empty and stale -> the overrides are DROPPED, because a regenerated
    # template shifts every id after the changed paragraph.
    #
    # It is "<work_type>:<audience>@<mtime>", not a bare mtime, and that carries
    # the frontend's per-template override keying (proposal-review.js's
    # `overrideKey(wt, audience)`) onto the server. The seven cover-letter files
    # are written by ONE generator run and can share an mtime, so mtime alone
    # would let a Direct/Combo edit replay onto GC/Epoxy. See
    # `_cover_letter_template_version`.
    cover_letter_template_version: str = ""


class VerbalIntakeIn(BaseModel):
    """One spoken or typed account of a job, on its way to becoming intake fields."""

    transcript: str | None = None


class AutofillIn(BaseModel):
    """Inputs we send to Claude for the 'Autofill with AI' button."""

    project_name: str | None = None
    address:      str | None = None
    city_state:   str | None = None
    notes:        str | None = None


class GenerateOut(BaseModel):
    work_type: str
    audience: str
    xlsx_download_url: str
    docx_download_url: str
    pdf_download_url: str       # on-demand LibreOffice render of the .docx
    totals: Dict[str, Any]     # Python-computed preview totals
    # Set only by the one render (/api/draft/{id}/documents, `_documents_out`); empty on
    # /api/generate. `render_id` is `_render_key` — which payload, templates and code built these
    # files — and Send carries it back as `document_render_id`. `document_total` is the Total the
    # rendered payload was filled with, for the Files page's card.
    render_id: str = ""
    document_total: str = ""
    # NO cover_letter_placeholders HERE, DELIBERATELY. It lived on this model for
    # one day and broke five different ways, every one of them the same sentence:
    # the warning's input was not the input the document is built from.
    # `generate_result` is persisted on the draft, never cleared, and Continue
    # does not regenerate -- so this field could predate the estimator ticking
    # the box, could describe the epoxy/Direct letter while a GC letter was about
    # to be pinned (1 instruction shown, 4 sent), or could arrive in a shape that
    # could not be told apart from "scanned and clean". Every one of those failed
    # in the UNDER-reporting direction, which is the one that reaches a customer.
    #
    # The list is a pure function of (work_type, audience), so the page asks for
    # it live -- GET /api/cover-letter/placeholders, with the variant it is
    # actually about to send -- and holds no copy that can go stale.


# ─── In-memory file cache for downloads ───────────────────────────────
# Generate fills the xlsx + docx in memory and stashes the bytes here under a
# random token; the Done screen's download buttons hit /api/file/{token}.
# The docx entry also memoizes its rendered PDF (entry["_pdf"]) on first
# /api/file/{token}/pdf request. Cache lives for the process lifetime
# (single uvicorn worker), so a container restart invalidates old tokens.
# Bounded TTL cache (dict-like) caps memory + auto-expires stale tokens.
_FILE_CACHE = cachetools.TTLCache(maxsize=256, ttl=3600)

# Cap concurrent LibreOffice PDF renders (each spawns a heavy headless soffice
# process); without this, public /api/file/{token}/pdf hits can fork-bomb the box.
_PDF_RENDER_SEM = threading.Semaphore(2)


# The media type of every .xlsx the tool hands out.
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _cache_file(content: bytes, filename: str, content_type: str) -> str:
    token = uuid.uuid4().hex
    _FILE_CACHE[token] = {
        "content": content,
        "filename": filename,
        "content_type": content_type,
    }
    return token


def _entry_pdf(entry: Dict[str, Any]) -> bytes:
    """The PDF of a cached .docx entry, rendered once and then the SAME bytes for every reader.

    LibreOffice stamps a creation time into every PDF, so two renders of one .docx are never
    byte-equal. The Files page's PDF button, Send and the customer's PDF all read through here, so
    whichever renders first decides the bytes and the others reuse them. `setdefault` rather than a
    plain write: when two requests render the same entry at once, the second keeps the first one's
    bytes instead of replacing them after the first has already been handed out."""
    pdf = entry.get("_pdf")
    if pdf is None:
        with _PDF_RENDER_SEM:   # cap concurrent LibreOffice renders
            rendered = pdf_writer.docx_to_pdf(entry["content"])
        pdf = entry.setdefault("_pdf", rendered)
    return pdf


# ─── Work-type detection rule ─────────────────────────────────────────
def detect_work_type(epoxy_sf: float, polish_sf: float) -> str:
    """Deterministic rule. Troy can override on Screen 2 if needed."""
    e = (epoxy_sf or 0) > 0
    p = (polish_sf or 0) > 0
    if e and p:
        return "combo"
    if p:
        return "polish"
    return "epoxy"  # default; covers (e and not p) AND (neither, sane fallback)


# ─── Endpoints ────────────────────────────────────────────────────────
@app.get("/healthz")
async def healthz() -> Dict[str, Any]:
    """ASYNC on purpose, and it matters more than it looks.

    FastAPI runs a `def` handler in the shared threadpool; an `async def` one runs on the
    event loop and needs no thread at all. This used to be sync, so when a Basisboard
    rate-limit spell filled the pool with sleeping retries, the healthcheck starved along
    with every page — and the container sat there reporting "unhealthy" for eleven hours
    while nobody noticed. A liveness probe that can be blocked by application load is a
    probe that lies exactly when you need it.

    Deliberately does no I/O: it answers "is this process serving requests at all". The
    dependency detail lives on /api/admin/health."""
    return {"ok": True}


# ─── Basisboard read-only pipeline (CRM view) ─────────────────────────
# Surfaces the bids/projects that already live in Basisboard. READ-ONLY — the
# API key stays server-side (never sent to the browser), so the frontend hits
# these JWT-gated proxy routes instead of Basisboard directly. Inert (configured
# = false) when BASISBOARD_API_KEY isn't set, so the app behaves exactly as
# before on a deploy without the key.
@app.get("/api/basisboard/status")
def api_basisboard_status() -> Dict[str, Any]:
    return {"ok": True, "configured": basisboard_client.is_configured()}


@app.get("/api/basisboard/projects")
def api_basisboard_projects() -> Dict[str, Any]:
    return basisboard_client.get_pipeline()


@app.get("/api/analytics")
def api_analytics() -> Dict[str, Any]:
    """The whole (capped) bid history as flat rows, plus the filter vocabularies.

    Deliberately one payload rather than a query-per-chart: the browser holds the
    rows and re-totals them locally, so combining trades with estimators with a
    date range is instant and costs nothing. Always HTTP 200 — a Basisboard
    outage degrades to ok:false and the page keeps its cached numbers."""
    return basisboard_client.get_analytics()


class PullWindowIn(BaseModel):
    """How far back we pull BasisBoard data, for the whole company.

    `extra="forbid"` so a typo'd key is a 422 rather than a silently ignored save: the caller
    would otherwise be told the window changed while the old one stayed in force."""
    model_config = {"extra": "forbid"}
    frm: Optional[str] = Field(default=None, alias="from")
    to: Optional[str] = None


@app.put("/api/analytics/pull-window")
def api_set_pull_window(payload: PullWindowIn, request: Request) -> Dict[str, Any]:
    """Set the org's BasisBoard pull window and rebuild the dataset for it.

    Hanz, 2026-08-12: "we need a date pciker like the custom date in the analytics for when it
    pulls data" — one window for everybody, not per viewer, so two people cannot read different
    win rates off the same dashboard.

    There is no matching GET: the window rides along on `/api/analytics`, which the page fetches
    anyway, so the control cannot show a window the numbers beside it weren't built from.

    A failed WRITE is a 500 and invalidates nothing. An org setting that saved into one container's
    memory and nowhere else is worse than one that refused, because nobody can tell."""
    try:
        win = pull_window.set(payload.frm, payload.to, _user_email(request) or "")
    except pull_window.PullWindowError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except pull_window.PullWindowWriteError as exc:
        log.error("analytics pull window save failed: %s", exc)
        raise HTTPException(status_code=500, detail="Couldn't save the date range") from exc
    basisboard_client.on_pull_window_changed()
    return {"ok": True, "pull_window": win}


# ─── Analytics: the page as a workbook ────────────────────────────────────────
# THE BROWSER SENDS THE NUMBERS, and that is deliberate. Every figure on the Analytics page is
# computed by frontend/js/analytics-core.js from one payload the page already holds, and the server
# has no idea what the viewer has filtered. Re-deriving the totals here would put two engines on
# the same question — they agree until somebody fixes a definition in one of them. So the browser
# computes and the server formats.
#
# Which makes this route's real job VALIDATION: it takes a staff-supplied blob and hands it to
# openpyxl, so every bound is stated here and anything malformed is a 422, never a 500.
_EXPORT_MAX_TABS = 6
_EXPORT_MAX_TABLES = 12
_EXPORT_MAX_COLS = 12
_EXPORT_MAX_ROWS = 2000
_EXPORT_MAX_TEXT = 300
_EXPORT_CELL_TYPES = ("money", "money2", "int", "pct")


class ExportCell(BaseModel):
    """A numeric cell: the value, and how to format it. `None` prints blank, matching the "—" the
    page shows — a 0 would read as a real answer."""
    model_config = {"extra": "forbid"}
    v: Optional[float] = None
    t: str = "int"

    @field_validator("t")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in _EXPORT_CELL_TYPES:
            raise ValueError("unknown cell type %r" % v)
        return v


class ExportColumn(BaseModel):
    model_config = {"extra": "forbid"}
    label: str = ""


class ExportTable(BaseModel):
    model_config = {"extra": "forbid"}
    title: str = ""
    columns: List[ExportColumn] = Field(default_factory=list, max_length=_EXPORT_MAX_COLS)
    rows: List[List[Union[str, ExportCell, None]]] = Field(default_factory=list,
                                                           max_length=_EXPORT_MAX_ROWS)


class ExportTab(BaseModel):
    model_config = {"extra": "forbid"}
    name: str = "Sheet"
    tables: List[ExportTable] = Field(default_factory=list, max_length=_EXPORT_MAX_TABLES)


class ExportT12Column(BaseModel):
    """Kyle's six raw sums per trade. NO ratios: every derived cell in his sheet is a live formula,
    so shipping our own percentages would put two answers in one workbook."""
    model_config = {"extra": "forbid"}
    label: str = ""
    won_amount: float = 0.0
    submitted_amount: float = 0.0
    sub90_amount: float = 0.0
    n_awarded: float = 0.0
    n_submitted: float = 0.0
    n_sub90: float = 0.0


class ExportT12(BaseModel):
    model_config = {"extra": "forbid"}
    as_of: str = ""
    w15_from: str = ""
    w90_from: str = ""
    # All Bids + Kyle's three trades.
    columns: List[ExportT12Column] = Field(default_factory=list, max_length=4)


class ExportWindow(BaseModel):
    model_config = {"extra": "forbid"}
    frm: Optional[str] = Field(default=None, alias="from")
    to: Optional[str] = None


class AnalyticsExportIn(BaseModel):
    model_config = {"extra": "forbid", "populate_by_name": True}
    generated_at: str = ""
    filters: str = ""
    pull_window: Optional[ExportWindow] = None
    truncated: bool = False
    tabs: List[ExportTab] = Field(default_factory=list, max_length=_EXPORT_MAX_TABS)
    trailing12: Optional[ExportT12] = None


@app.post("/api/analytics/export")
def api_analytics_export(payload: AnalyticsExportIn) -> Dict[str, Any]:
    """Build the workbook and hand back a one-hour download link.

    Two calls rather than streaming the bytes straight back, because /api/file/* is bearer-gated
    like every other route: the browser fetches the link with its token and saves a blob. Same
    shape the estimate and info-sheet downloads use."""
    def _text(s: str) -> str:
        return str(s or "")[:_EXPORT_MAX_TEXT]

    def _num(x: Optional[float], where: str) -> Optional[float]:
        """Reject NaN/Infinity here rather than in a field validator.

        Pydantic treats them as perfectly good floats, so the only way to refuse one is after
        parsing — and it has to be refused, because openpyxl writes the cell happily and Excel then
        declines to open the whole workbook. Doing it in a validator looked tidier and was worse:
        FastAPI's 422 body echoes the offending `input` back, and encoding a NaN into JSON throws,
        so the caller got a broken response instead of an error. The message names the field and
        never the value."""
        if x is not None and not math.isfinite(x):
            raise HTTPException(status_code=422,
                                detail=f"{where} must be a finite number")
        return x

    blob: Dict[str, Any] = {
        "generated_at": _text(payload.generated_at),
        "filters": _text(payload.filters),
        "truncated": bool(payload.truncated),
        "tabs": [
            {"name": _text(t.name),
             "tables": [
                 {"title": _text(tb.title),
                  "columns": [{"label": _text(c.label)} for c in tb.columns],
                  "rows": [[({"v": _num(cell.v, "a table cell"), "t": cell.t}
                             if isinstance(cell, ExportCell)
                             else (_text(cell) if cell is not None else None))
                            for cell in row[:_EXPORT_MAX_COLS]]
                           for row in tb.rows]}
                 for tb in t.tables],
             } for t in payload.tabs],
    }
    if payload.trailing12:
        t12 = payload.trailing12
        blob["trailing12"] = {
            "as_of": _text(t12.as_of), "w15_from": _text(t12.w15_from),
            "w90_from": _text(t12.w90_from),
            "columns": [
                {"label": _text(c.label),
                 "won_amount": _num(c.won_amount, "a trailing-12 sum"),
                 "submitted_amount": _num(c.submitted_amount, "a trailing-12 sum"),
                 "sub90_amount": _num(c.sub90_amount, "a trailing-12 sum"),
                 "n_awarded": _num(c.n_awarded, "a trailing-12 count"),
                 "n_submitted": _num(c.n_submitted, "a trailing-12 count"),
                 "n_sub90": _num(c.n_sub90, "a trailing-12 count")}
                for c in t12.columns],
        }

    content = analytics_export.build_workbook(blob)
    stamp = (payload.trailing12.as_of if payload.trailing12 else "") or "export"
    token = _cache_file(content, f"Treadwell Analytics {stamp}.xlsx",
                        XLSX_MEDIA_TYPE)
    return {"ok": True, "xlsx_download_url": f"/api/file/{token}"}


# ─── Bid Calendar: Treadwell's own entries ─────────────────────────────────────
# The calendar draws two sources on one grid. Basisboard bids arrive via /api/analytics
# and are READ-ONLY — our Basisboard integration never writes, so an edit there could not
# be pushed upstream and would silently revert on the next sync. These endpoints own the
# other half: entries created in this tool, fully editable, and the only ones that remain
# once Treadwell is off Basisboard.
#
# There is deliberately no endpoint that edits a Basisboard bid. The refusal lives in the
# absence of a route rather than in a check that could be bypassed.
class CalendarEventIn(BaseModel):
    """Loose on purpose — calendar_events.validate() is the single authority on what is
    acceptable, so the rules can't drift between a Pydantic model and the writer."""
    title: Optional[str] = None
    deadline_at: Optional[str] = None
    kind: Optional[str] = None
    customer: Optional[str] = None
    location: Optional[str] = None
    value: Optional[Any] = None
    estimator_email: Optional[str] = None
    stage: Optional[str] = None
    notes: Optional[str] = None
    project_id: Optional[str] = None


@app.get("/api/calendar/events")
def api_calendar_events() -> Dict[str, Any]:
    """Treadwell's own calendar entries. Always 200 with a list — the calendar's
    Basisboard half has to keep rendering even if this table is unreachable."""
    return {"ok": True, "events": calendar_events.list_events()}


@app.post("/api/calendar/events")
def api_calendar_create(payload: CalendarEventIn, request: Request) -> Dict[str, Any]:
    email = _user_email(request)
    try:
        row = calendar_events.create_event(payload.model_dump(exclude_unset=True), email)
    except calendar_events.ValidationError as exc:
        raise HTTPException(400, str(exc))
    drafts.log_event(row.get("project_id") or None, email, "calendar_event_created",
                     {"title": row.get("name"), "deadline_at": row.get("bid_deadline_at")})
    return {"ok": True, "event": row}


@app.patch("/api/calendar/events/{event_id}")
def api_calendar_update(event_id: str, payload: CalendarEventIn,
                        request: Request) -> Dict[str, Any]:
    email = _user_email(request)
    try:
        row = calendar_events.update_event(event_id, payload.model_dump(exclude_unset=True))
    except calendar_events.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if row is None:
        # 404 rather than a cheerful 200: the entry may have been deleted in another tab,
        # and reporting a successful write to nothing is how two people overwrite silently.
        raise HTTPException(404, "That calendar entry no longer exists.")
    drafts.log_event(row.get("project_id") or None, email, "calendar_event_updated",
                     {"title": row.get("name"), "deadline_at": row.get("bid_deadline_at")})
    return {"ok": True, "event": row}


@app.delete("/api/calendar/events/{event_id}")
def api_calendar_delete(event_id: str, request: Request) -> Dict[str, Any]:
    email = _user_email(request)
    existing = calendar_events.get_event(event_id)
    if not calendar_events.delete_event(event_id):
        raise HTTPException(404, "That calendar entry no longer exists.")
    drafts.log_event((existing or {}).get("project_id") or None, email,
                     "calendar_event_deleted", {"title": (existing or {}).get("name")})
    # Soft delete — a calendar is a work queue, and a destroyed bid deadline could cost a
    # job. The row keeps its deleted_at and can be brought back by hand.
    return {"ok": True, "deleted": event_id}


# ── Project Calendar ──────────────────────────────────────────────────────────
# The crews' job schedule, read from ONE Google calendar (PROJECT_CALENDAR_ID) and never written.
# Separate from the Bid Calendar above, which is BasisBoard's. Everything lives in
# backend/project_calendar.py; this route only turns a bad range into a 400. A Google failure is
# a 200 with stale:true or an error message, never a 500 (see that module's docstring).
@app.get("/api/project-calendar")
def api_project_calendar(start: str = "", end: str = "") -> Dict[str, Any]:
    try:
        return project_calendar.fetch(start, end)
    except project_calendar.RangeError as exc:
        raise HTTPException(400, str(exc))


# Plan vs Actual, the calendar side (#780): one row per Project, built in backend/plan_vs_actual.py
# from a year of the same calendar read through the same cache. Takes no parameters; like the route
# above it answers a Google failure with a 200 and a plain message, never a 500.
@app.get("/api/project-analytics")
def api_project_analytics() -> Dict[str, Any]:
    return plan_vs_actual.fetch()


# The Excel download (#785): the Plan vs Actual list as it is filtered on screen, its pressed count
# (`status`), search text (`q`) and Work type and Foreman filters (`work_type`, `foreman`, #819)
# applied by the page's own rule, built in backend/plan_vs_actual_xlsx.py from the same response the
# GET above sends. Every matching job: the page's pager never reaches the server. Each text is cut
# to SEARCH_MAX, as the page cuts it. A GET, never a write; "/export" in the path puts it in the
# audit log with the other exports. Never a 500: any fault downloads a workbook carrying a plain
# message instead of rows.
@app.get("/api/project-analytics/export.xlsx")
def api_project_analytics_xlsx(q: str = "", status: str = "", work_type: str = "",
                               foreman: str = "") -> Response:
    cap = plan_vs_actual.SEARCH_MAX
    q, status, work_type, foreman = q[:cap], status[:40], work_type[:cap], foreman[:cap]
    today = project_calendar.today_central()
    try:
        data = plan_vs_actual.fetch()
        today = plan_vs_actual_xlsx.made_on(data, today)
        content = plan_vs_actual_xlsx.build(data, q, status, today, work_type=work_type,
                                            foreman=foreman)
    except Exception as exc:  # noqa: BLE001 - the download must never 500
        log.warning("plan vs actual: workbook not built (%s)", type(exc).__name__)
        content = plan_vs_actual_xlsx.message_workbook(plan_vs_actual_xlsx.ERR_BUILD, today)
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={"Content-Disposition":
                 'attachment; filename="%s"' % plan_vs_actual_xlsx.file_name(today),
                 "Cache-Control": "no-store"})


# "Refresh now" (#782): reads Raken's time cards and keeps the result (backend/raken_actuals.py),
# then answers as the GET does. Any signed-in staff member may press it, like every tab's routes
# (hide-only since 2026-10-27); one refresh runs at a time, a press while one runs answers at once
# with refreshing: true, and a press soon after a good read answers from it. Raken failing is a 200
# with a plain message, never a 500. The same step runs by itself at 7:30 AM Central (#784,
# backend/pva_refresh_worker.py), and every good run keeps a snapshot (backend/pva_snapshots.py).
@app.post("/api/project-analytics/refresh")
def api_project_analytics_refresh() -> Dict[str, Any]:
    return plan_vs_actual.refresh()


# Budgeted hours (#877): each job's budget is its estimate's man-hours, found by Job number, else by
# name (backend/pva_budget.py), else in the job's Dropbox estimate workbook (#879,
# backend/pva_dropbox.py: only ever read). An admin confirms a suggested estimate, or picks another,
# and that link is kept and wins from then on. Both routes are admin-only; a failure is a plain
# sentence. The picker's `work_type` (the job's) says which sheet a Dropbox workbook is read on, and
# its `pending` says Dropbox reads for the search are under way, so the page asks again.
class BudgetLinkIn(BaseModel):
    key: str = ""
    draft_id: str = ""


@app.get("/api/project-analytics/estimates")
def api_project_analytics_estimates(request: Request, name: str = "", q: str = "",
                                    work_type: str = "") -> Dict[str, Any]:
    _require_admin(request)
    try:
        got = pva_budget.picker(name, q, work_type)
        return {"ok": True, "estimates": got.estimates, "pending": got.pending}
    except pva_budget.BudgetError as exc:
        raise HTTPException(exc.status, exc.message)


@app.post("/api/project-analytics/budget-link")
def api_project_analytics_budget_link(request: Request, body: BudgetLinkIn) -> Dict[str, Any]:
    prof = _require_admin(request)
    try:
        pva_budget.confirm(body.key, body.draft_id, str(prof.get("email") or _user_email(request) or ""))
    except pva_budget.BudgetError as exc:
        raise HTTPException(exc.status, exc.message)
    return plan_vs_actual.fetch()


# "Use the automatic match": the job's confirmed link is removed, so its Job number, then its name,
# find its budget again (how a Change on a budget adding up several proposals is undone).
@app.delete("/api/project-analytics/budget-link")
def api_project_analytics_budget_unlink(request: Request, key: str = "") -> Dict[str, Any]:
    _require_admin(request)
    try:
        pva_budget.unlink(key)
    except pva_budget.BudgetError as exc:
        raise HTTPException(exc.status, exc.message)
    return plan_vs_actual.fetch()


# The hours a day (#878): how many hours a crew member's Workday counts for in Budgeted hours so
# far and Projected total hours, 8 until an admin changes it (pva_settings.py). Admin-only; answers
# the whole list worked out with the new number, as the budget-link routes do. Everyone reads the
# number in the GET's "hours_per_workday". The value is taken as sent (Any), so a wrong type gets
# the same plain sentence as a wrong number, never a validation error's wording.
class PvaSettingsIn(BaseModel):
    hours_per_workday: Any = None


@app.put("/api/project-analytics/settings")
def api_project_analytics_settings(request: Request, body: PvaSettingsIn) -> Dict[str, Any]:
    prof = _require_admin(request)
    try:
        pva_settings.save_hours_per_workday(
            body.hours_per_workday, str(prof.get("email") or _user_email(request) or ""))
    except pva_settings.SettingsError as exc:
        raise HTTPException(exc.status, exc.message)
    return plan_vs_actual.fetch()


# ── Connect Raken (#781) ──────────────────────────────────────────────────────
# An admin signs the tool in to Raken once; backend/raken.py keeps that sign-in encrypted on the
# data volume and renews it. Start, finish and status are admin-only. The GET callback is the one
# public step: Raken's redirect carries no identity, so it only bounces the code and state to the
# page, which hands them to the admin-only POST. Raken's MCP sign-in (#876, backend/raken_mcp.py)
# shares the callback address and both routes: ?via=mcp starts it, and its state says it is one.
class RakenCallbackIn(BaseModel):
    code: str = ""
    state: str = ""


def _raken_admin_email(request: Request) -> str:
    prof = _require_admin(request)
    return str(prof.get("email") or _user_email(request) or "")


@app.get("/api/raken/connect")
def api_raken_connect(request: Request, via: str = "") -> Dict[str, Any]:
    email = _raken_admin_email(request)
    try:
        if via == "mcp":
            return {"ok": True, "url": raken_mcp.start_url(email)}
        return {"ok": True, "url": raken.start_url(email)}
    except raken.RakenError as exc:
        raise HTTPException(exc.status, exc.message)


@app.get("/api/raken/callback")
def api_raken_callback_bounce(request: Request) -> Response:
    return RedirectResponse(raken.landing_for(dict(request.query_params)), status_code=303)


@app.post("/api/raken/callback")
def api_raken_callback(request: Request, body: RakenCallbackIn) -> Dict[str, Any]:
    email = _raken_admin_email(request)
    try:
        # A state that is no one's goes to whichever sign-in is set up here, to be refused plainly.
        if raken.state_kind(body.state) == "mcp" or not raken.is_configured():
            raken_mcp.finish_sign_in(body.code, body.state, email)
        else:
            raken.finish_sign_in(body.code, body.state, email)
    except raken.RakenError as exc:
        raise HTTPException(exc.status, exc.message)
    return {"ok": True, "state": raken.STATE_CONNECTED}


@app.get("/api/raken/status")
def api_raken_status(request: Request) -> Dict[str, Any]:
    """The Public API sign-in (raken.status), the MCP sign-in (who connected it and when; never a
    call to Raken) and the last read of Raken (when, and through which)."""
    _require_admin(request)
    return dict(raken.status(), mcp=raken_mcp.status(), last_read=raken_actuals.last_read())


@app.post("/api/raken/disconnect")
def api_raken_disconnect(request: Request) -> Dict[str, Any]:
    """Disconnect Raken (#927, admin-only): end the Public API sign-in at Raken, then forget it.
    The MCP sign-in is not touched."""
    _raken_admin_email(request)
    try:
        return raken.disconnect()
    except raken.RakenError as exc:
        raise HTTPException(exc.status, exc.message)


# ── Item Library ──────────────────────────────────────────────────────────────
# Materials Treadwell buys, and the assemblies built out of them. Read by ONE page: the Polish
# Estimate BETA prices its takeoff rows from these assemblies (2026-08-18). Nothing on the live
# intake / estimate / proposal path reads them, and the beta only edits test projects, so the
# shape of an assembly is still free to change. See backend/library.py.
class LibraryItemIn(BaseModel):
    """Loose on purpose — library.validate_item() is the single authority on what is
    acceptable, so the rules can't drift between a Pydantic model and the writer."""
    name: Optional[str] = None
    category: Optional[str] = None
    divisions: Optional[Any] = None
    unit: Optional[str] = None
    # `Any`, because these arrive pasted from a spreadsheet as "$85.38" and "2,875".
    unit_cost: Optional[Any] = None
    coverage: Optional[Any] = None
    # STILL ACCEPTED, NEVER STORED AS SENT (2026-11-04): every material is bought by the single
    # unit, so library.validate_item writes 1 whatever arrives. Declared so a page loaded before
    # that change, which still sends its Order Quantity box, saves rather than tripping anything.
    buy_qty: Optional[Any] = None
    sku: Optional[str] = None
    vendor: Optional[str] = None
    notes: Optional[str] = None
    # The Items tab's Cost Comment, a free-text note on the price. Declared or Pydantic drops it.
    cost_comment: Optional[str] = None
    # Shared/team-wide, not per-user -- see library.validate_item's note.
    favorite: Optional[bool] = None
    # Whether this default STARTS ON in a new bid (the Defaults tab slider). Undeclared = dropped.
    default_on: Optional[bool] = None
    # THE TWO NUMBERS THAT MOVED OFF THE ASSEMBLY LINE on 2026-09-22, alongside `coverage` above.
    # Declared here or they do not exist as far as the API is concerned: Pydantic's default
    # `extra` is `ignore`, so an undeclared field is dropped in silence, validate_item returns
    # {}, update_item takes its "nothing changed" early return and the route answers 200 with the
    # row untouched. That is not hypothetical -- it is exactly how default_work_types was
    # unwritable for as long as the column existed, and it was proven again for these two before
    # this line was added: PATCH {"waste_pct": 12.5} answered 200 and did not even move
    # updated_at. `Any`, like unit_cost and buy_qty, because both arrive as text from an input.
    waste_pct: Optional[Any] = None
    roundup: Optional[bool] = None
    # PHASE 11: price breaks (a list of {min_qty, unit_cost}), a bulk cost, and what the coverage
    # is quoted per (sf / lf / each). `Any` because library.validate_item is the one authority and
    # answers a 400 with a plain message; declared here or the API drops them without a word.
    price_breaks: Optional[Any] = None
    bulk_cost: Optional[Any] = None
    coverage_basis: Optional[Any] = None
    # The Material step's heading per work type ({"epoxy": "epoxy-patch"}, ids from
    # item_categories.py). Declared or Pydantic drops it in silence, as the note below explains.
    material_categories: Optional[Any] = None
    # WHICH WORK TYPES THIS DEFAULT IS OFFERED FOR. `Any`, like the fields above, because
    # library._coerce_work_types accepts a list, a JSON string or a bare name and is the
    # single authority on the answer.
    #
    # NAMED HERE OR IT IS SILENTLY DISCARDED, which is the whole reason this line exists.
    # The docstring above says the model is "loose on purpose" so validate_* can be the
    # only authority -- but Pydantic DROPS a field a model does not declare, and drops it
    # without a word. So library.py accepted, coerced and stored default_work_types from
    # the day the column landed, ITEM_WRITABLE listed it, validate_item passed it through,
    # and the API could still never write it: the PATCH arrived, model_dump returned {},
    # validate_item returned {}, update_item early-returned the unchanged row, and the
    # route answered 200. Every row in the library therefore read [] -- "applies to every
    # work type" -- and the five work-type chips over the Defaults tab filtered nothing.
    # Hanz, 2026-09-21: "the filters in items in assemblies on the default items in
    # assemblies. Is not working."
    default_work_types: Optional[Any] = None


class LibraryAssemblyIn(BaseModel):
    name: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    unit: Optional[str] = None
    lines: Optional[Any] = None
    favorite: Optional[bool] = None
    default_on: Optional[bool] = None
    # The version the editor believes it is changing. A line edit rewrites the WHOLE lines array,
    # so without this two people with the same assembly open silently overwrite each other.
    expected_updated_at: Optional[str] = None
    # See the note on LibraryItemIn.default_work_types: undeclared means silently discarded.
    default_work_types: Optional[Any] = None


@app.get("/api/library/items")
def api_library_items() -> Dict[str, Any]:
    # The category lists ride along: both pages that read the items (Items and Assemblies, and the
    # v2 estimate's Material step) need them to name an item's category, and this saves each a
    # second request. A store that cannot be read never costs the page its materials.
    try:
        cats = _item_categories_body(item_categories.load())
    except Exception as exc:  # noqa: BLE001
        log.warning("item categories unreadable for /api/library/items: %s", exc)
        cats = None
    items, columns = library.list_items_and_columns()
    # False until backend/ops/item_categories.sql has run: the Items tab then offers no Category select.
    # cost_comment_writable: false until backend/ops/library_cost_comment.sql has run, and the Items
    # tab then shows the Cost Comment read-only instead of offering a box whose save would fail.
    return {"ok": True, "items": items, "item_categories": cats,
            "categories_writable": columns["material_categories"],
            "cost_comment_writable": columns["cost_comment"]}


# ─── Item categories: the Material step's headings, per work type ─────
# Hanz, 2026-10-27. Edited on the Admin page; read by every signed-in page that shows materials.
# WRITES are the Items and Assemblies tab's admin-only edits (the same gate as its vendor, division
# and unit lists), READS are open to anyone signed in.
class ItemCategoriesIn(BaseModel):
    model_config = {"extra": "forbid"}
    work_types: Dict[str, List[Any]] = Field(default_factory=dict)


def _item_categories_body(store: Dict[str, Any]) -> Dict[str, Any]:
    return {"ok": True,
            "order": list(item_categories.WORK_TYPES),
            "labels": dict(item_categories.LABELS),
            "work_types": store.get("work_types") or {},
            "seeded": bool(store.get("seeded")),
            "updated_at": store.get("updated_at"), "updated_by": store.get("updated_by")}


@app.get("/api/item-categories")
def api_item_categories() -> Dict[str, Any]:
    return _item_categories_body(item_categories.load())


@app.put("/api/item-categories")
def api_set_item_categories(payload: ItemCategoriesIn, request: Request) -> Dict[str, Any]:
    """Replace the whole set of lists. An entry keeps its id across a rename, which is how every
    material filed under it follows the new name; an entry left out is removed, and its materials
    read as uncategorised from then on."""
    actor = _require_grant(request, special_permissions.LIBRARY)
    try:
        store = item_categories.save(payload.work_types,
                                     actor.get("email") or _user_email(request) or "")
    except item_categories.ItemCategoriesWriteError as exc:
        log.error("item categories save failed: %s", exc)
        raise HTTPException(500, "Couldn't save the item categories") from exc
    drafts.log_event(None, actor.get("email"), "item_categories_changed",
                     {"work_types": store["work_types"]})
    return _item_categories_body(store)


@app.post("/api/library/items")
def api_library_item_create(payload: LibraryItemIn, request: Request) -> Dict[str, Any]:
    body = payload.model_dump(exclude_unset=True)
    if any(k in body for k in library.ITEM_ADMIN_ONLY):
        _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.create_item(body, _user_email(request))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "item": row}


@app.patch("/api/library/items/{item_id}")
def api_library_item_update(item_id: str, payload: LibraryItemIn,
                            request: Request) -> Dict[str, Any]:
    body = payload.model_dump(exclude_unset=True)
    # Price breaks, a bulk cost and a coverage basis are an admin's to set (Phase 11).
    if any(k in body for k in library.ITEM_ADMIN_ONLY):
        _require_grant(request, special_permissions.LIBRARY)
    try:
        # The caller's identity is the ONLY source of "who edited it" — the payload model has no
        # such field and validate_item would drop it, so a client cannot sign somebody else's name.
        row = library.update_item(item_id, body, _user_email(request))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if row is None:
        # 404 rather than a cheerful 200: the material may have been deleted in another tab,
        # and reporting a successful write to nothing is how two people overwrite silently.
        raise HTTPException(404, "That material no longer exists.")
    return {"ok": True, "item": row}


@app.delete("/api/library/items/{item_id}")
def api_library_item_delete(item_id: str) -> Dict[str, Any]:
    try:
        # ValidationError here means the id is RESERVED (dye / joint-filler-kit /
        # remove-existing-jf), not that the request was malformed — 400 still reads right, and
        # it matches the same exception every other write on this route already turns into one.
        deleted = library.delete_item(item_id)
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if not deleted:
        raise HTTPException(404, "That material no longer exists.")
    # Assemblies pointing at it are left untouched on purpose: rewriting somebody else's
    # assembly as a side effect of a delete is worse than a visible line they can repoint.
    return {"ok": True, "deleted": item_id}


@app.get("/api/library/assemblies")
def api_library_assemblies() -> Dict[str, Any]:
    return {"ok": True, "assemblies": library.list_assemblies()}


@app.post("/api/library/assemblies")
def api_library_assembly_create(payload: LibraryAssemblyIn, request: Request) -> Dict[str, Any]:
    try:
        row = library.create_assembly(payload.model_dump(exclude_unset=True),
                                      _user_email(request))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "assembly": row}


@app.patch("/api/library/assemblies/{asm_id}")
def api_library_assembly_update(asm_id: str, payload: LibraryAssemblyIn,
                                request: Request) -> Dict[str, Any]:
    try:
        row = library.update_assembly(asm_id, payload.model_dump(exclude_unset=True),
                                      _user_email(request))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    except library.StaleWrite as exc:
        # 409 with the CURRENT state attached, so the page can show what it would have destroyed
        # instead of just refusing. Losing a few typed characters beats losing somebody's lines.
        return JSONResponse(status_code=409, content={
            "ok": False,
            "error": "Somebody else changed this assembly while you had it open. "
                     "Your screen has been refreshed with their version - re-apply your change.",
            "assembly": exc.current,
        })
    if row is None:
        raise HTTPException(404, "That assembly no longer exists.")
    return {"ok": True, "assembly": row}


@app.delete("/api/library/assemblies/{asm_id}")
def api_library_assembly_delete(asm_id: str) -> Dict[str, Any]:
    if not library.delete_assembly(asm_id):
        raise HTTPException(404, "That assembly no longer exists.")
    return {"ok": True, "deleted": asm_id}


class LibraryVendorIn(BaseModel):
    name: Optional[str] = None
    notes: Optional[str] = None


class LibraryRefIn(BaseModel):
    name: Optional[str] = None
    notes: Optional[str] = None


# Vendors: READING is open to every signed-in user, because the Items tab's dropdown needs it and
# an estimator has to be able to say who a material came from. WRITING is admin-only (Hanz,
# 2026-08-15) — the list is the thing that keeps one supplier from having three spellings, so who
# may add to it is the whole control.
@app.get("/api/library/vendors")
def api_library_vendors() -> Dict[str, Any]:
    return {"ok": True, "vendors": library.list_vendors(), "usage": library.vendor_usage()}


@app.post("/api/library/vendors")
def api_library_vendor_create(payload: LibraryVendorIn, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.create_vendor(payload.model_dump(exclude_unset=True), _user_email(request))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "vendor": row}


@app.patch("/api/library/vendors/{vendor_id}")
def api_library_vendor_update(vendor_id: str, payload: LibraryVendorIn,
                              request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.update_vendor(vendor_id, payload.model_dump(exclude_unset=True))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if row is None:
        raise HTTPException(404, "That vendor is no longer on the list.")
    return {"ok": True, "vendor": row}


@app.delete("/api/library/vendors/{vendor_id}")
def api_library_vendor_delete(vendor_id: str, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    if not library.delete_vendor(vendor_id):
        raise HTTPException(404, "That vendor is no longer on the list.")
    # Items naming it keep saying so — they store the name, and a delete here must not rewrite what
    # a past purchase recorded. The dropdown simply stops offering it.
    return {"ok": True, "deleted": vendor_id}


def _ref_payload(kind: str) -> tuple[str, str, str, Any, Any]:
    if kind == "divisions":
        return (library.DIVISION_REFS, "division", "divisions",
                library.list_divisions, library.division_usage)
    if kind == "units":
        return (library.UNIT_REFS, "unit", "units",
                library.list_units, library.unit_usage)
    raise HTTPException(404, "Unknown library list.")


@app.get("/api/library/divisions")
def api_library_divisions() -> Dict[str, Any]:
    return {"ok": True, "divisions": library.list_divisions(),
            "usage": library.division_usage()}


@app.post("/api/library/divisions")
def api_library_division_create(payload: LibraryRefIn, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.create_ref(library.DIVISION_REFS, payload.model_dump(exclude_unset=True),
                                 _user_email(request), label="division")
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "division": row}


@app.patch("/api/library/divisions/{division_id}")
def api_library_division_update(division_id: str, payload: LibraryRefIn,
                                request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.update_ref(library.DIVISION_REFS, division_id,
                                 payload.model_dump(exclude_unset=True), label="division")
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if row is None:
        raise HTTPException(404, "That division is no longer on the list.")
    return {"ok": True, "division": row}


@app.delete("/api/library/divisions/{division_id}")
def api_library_division_delete(division_id: str, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    if not library.delete_ref(library.DIVISION_REFS, division_id):
        raise HTTPException(404, "That division is no longer on the list.")
    return {"ok": True, "deleted": division_id}


@app.get("/api/library/units")
def api_library_units() -> Dict[str, Any]:
    return {"ok": True, "units": library.list_units(), "usage": library.unit_usage()}


@app.post("/api/library/units")
def api_library_unit_create(payload: LibraryRefIn, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.create_ref(library.UNIT_REFS, payload.model_dump(exclude_unset=True),
                                 _user_email(request), label="unit")
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "unit": row}


@app.patch("/api/library/units/{unit_id}")
def api_library_unit_update(unit_id: str, payload: LibraryRefIn,
                            request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.update_ref(library.UNIT_REFS, unit_id,
                                 payload.model_dump(exclude_unset=True), label="unit")
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if row is None:
        raise HTTPException(404, "That unit is no longer on the list.")
    return {"ok": True, "unit": row}


@app.delete("/api/library/units/{unit_id}")
def api_library_unit_delete(unit_id: str, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    if not library.delete_ref(library.UNIT_REFS, unit_id):
        raise HTTPException(404, "That unit is no longer on the list.")
    return {"ok": True, "deleted": unit_id}


class LibraryLaborIn(BaseModel):
    """Loose on purpose — library.validate_labor() is the single authority on what is
    acceptable, so the rules can't drift between a Pydantic model and the writer."""
    name: Optional[str] = None
    # `Any`, because a rate is typed into a text box and arrives as "33" or "$33.00"; and `sort`
    # arrives as a string from a drag handle. Coercion belongs to validate_labor, not here.
    rate: Optional[Any] = None
    unit: Optional[str] = None
    guys_auto: Optional[bool] = None
    sort: Optional[Any] = None
    notes: Optional[str] = None
    # Shared/team-wide, not per-user -- see library.validate_labor's note. Undeclared here means
    # silently discarded, the same trap LibraryItemIn.default_work_types' own comment records.
    favorite: Optional[bool] = None
    default_on: Optional[bool] = None
    # See the note on LibraryItemIn.default_work_types: undeclared means silently discarded.
    default_work_types: Optional[Any] = None


# Default labor lines — the rows an estimator can add to a bid beside the built-in ones.
#
# GATED LIKE VENDORS AND MARKUP, NOT LIKE ITEMS. WRITING is admin-only: these rows carry a rate,
# and a rate is what a job sells for. READING is open to every signed-in user, because the estimate
# has to offer the lines mid-bid — a gate on the read would stop a bid halfway through, silently,
# which is the same reasoning the empty `api` tuple for /library.html records in nav_access.py.
@app.get("/api/library/labor")
def api_library_labor() -> Dict[str, Any]:
    # ANSWERS 200 WITH AN EMPTY LIST WHEN THE TABLE DOES NOT EXIST. `library_labor` was applied to
    # staging on 2026-09-17 and production does not have it yet, so on prod today this route is
    # the difference between the Library page loading and the Library page 500ing. list_labor()
    # never raises; see its docstring.
    return {"ok": True, "labor": library.list_labor()}


@app.post("/api/library/labor")
def api_library_labor_create(payload: LibraryLaborIn, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.create_labor(payload.model_dump(exclude_unset=True), _user_email(request))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "row": row}


@app.patch("/api/library/labor/{labor_id}")
def api_library_labor_update(labor_id: str, payload: LibraryLaborIn,
                             request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.update_labor(labor_id, payload.model_dump(exclude_unset=True))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if row is None:
        # 404 rather than a cheerful 200: the line may have been removed in another tab, and
        # reporting a successful write to nothing is how two people overwrite silently.
        raise HTTPException(404, "That labor line is no longer on the list.")
    return {"ok": True, "row": row}


@app.delete("/api/library/labor/{labor_id}")
def api_library_labor_delete(labor_id: str, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    # 400, NOT 404: `travel` is very much still on the list, and 404 would read as "already gone"
    # to whatever called this — a caller that retried on a 404 would find nothing to retry against.
    # library.delete_labor raises before it even asks the store whether the row exists.
    try:
        deleted = library.delete_labor(labor_id)
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if not deleted:
        raise HTTPException(404, "That labor line is no longer on the list.")
    # Soft, like every other library delete. An estimate built with this line carries its own copy
    # of the rate, so removing it from the list does not reach back into a bid.
    return {"ok": True}


class LibraryLaborCalcIn(BaseModel):
    """Loose on purpose: library.validate_labor_calc() is the one authority on what is acceptable."""
    mode: Optional[str] = None
    crew: Optional[Any] = None
    sf_per_day: Optional[Any] = None
    hours_per_day: Optional[Any] = None
    guys: Optional[Any] = None
    days: Optional[Any] = None
    rate: Optional[Any] = None


# The Labor Calculator's per-line modes (Kyle's notes B7b). READ is open to every signed-in user --
# a new estimate fills its default labor from these -- and answers [] when the table is absent.
# WRITING is admin-only, like the rates it carries.
@app.get("/api/library/labor-calc")
def api_library_labor_calc() -> Dict[str, Any]:
    return {"ok": True, "calc": library.list_labor_calc()}


@app.put("/api/library/labor-calc/{line_id}")
def api_library_labor_calc_save(line_id: str, payload: LibraryLaborCalcIn,
                                request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = library.save_labor_calc(line_id, payload.model_dump(exclude_unset=True))
    except library.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "row": row}


# ── Markup rules ──────────────────────────────────────────────────────────────
# The markup chain's rates as editable expressions, per sheet layout. See backend/markup.py for
# why the key is the TAB, why `applies=false` is not the same as a zero formula, and why the four
# lines that are the same rule on every sheet have ONE home (`global`) rather than a default a tab
# may override.
#
# GATED LIKE VENDORS, NOT LIKE ITEMS. WRITING is admin-only: these rows decide what a bid sells
# for. READING is open to every signed-in user, because the page shows a non-admin the formulas
# read-only and the pricing path has to read them — a gate on the read would stop a bid halfway
# through, which is the same reasoning the empty `api` tuple for /library.html records in
# nav_access.py.
class MarkupRuleIn(BaseModel):
    """Loose on purpose — markup.validate_rule() is the single authority on what is acceptable,
    so the rules can't drift between a Pydantic model and the writer.

    `applies` is `Any` rather than `bool` for the same reason: a checkbox posts the STRING
    "false", and Pydantic coercing that to a bool here would hide it from _boolean(), which is
    the one place that knows `bool("false")` is True."""
    layout: Optional[str] = None
    line_key: Optional[str] = None
    formula: Optional[str] = None
    applies: Optional[Any] = None
    notes: Optional[str] = None
    sort: Optional[Any] = None


@app.get("/api/markup/rules")
def api_markup_rules(layout: Optional[str] = None) -> Dict[str, Any]:
    try:
        rows = markup.list_rules(layout)
    except markup.ValidationError as exc:
        # A 400, not an empty list: day one has no rows and the caller falls back to its
        # constants on [], so a typo'd layout answered with [] would look like "nothing
        # configured" and quietly price off the hardcoded numbers this table replaces.
        raise HTTPException(400, str(exc))
    # The vocabularies ride along so the editor doesn't keep a second copy of them to drift.
    #
    # BOTH HALVES OF THE SPLIT, not just the union. `line_keys` is every markup line; which HOME
    # each one has — per tab, or once on `global` — is what decides whether a row gets a box or
    # reads "Set on the Global tab", and a page that derived that from a list of its own would be
    # one deploy away from offering a box the API refuses.
    return {"ok": True, "rules": rows,
            "layouts": list(markup.LAYOUTS), "line_keys": list(markup.LINE_KEYS),
            "global_line_keys": list(markup.GLOBAL_LINE_KEYS),
            "tab_line_keys": list(markup.TAB_LINE_KEYS)}


@app.put("/api/markup/rules")
def api_markup_rule_upsert(payload: MarkupRuleIn, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.MARKUP)
    try:
        row = markup.upsert_rule(payload.model_dump(exclude_unset=True), _user_email(request))
    except markup.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "rule": row}


@app.delete("/api/markup/rules/{rule_id}")
def api_markup_rule_delete(rule_id: str, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.MARKUP)
    if not markup.delete_rule(rule_id):
        # 404 rather than a cheerful 200: the rule may have gone in another tab, and reporting a
        # successful delete of nothing is how somebody believes a rate was removed when it wasn't.
        raise HTTPException(404, "That markup rule no longer exists.")
    # Soft — the chain falls back to its hardcoded constant for a line with no rule, so this is
    # "stop overriding" rather than "charge nothing", and it has to be recoverable.
    return {"ok": True, "deleted": rule_id}


# ── Takeoff condition defaults ────────────────────────────────────────────────
# What a NEW Polish estimate opens ANSWERED for the three Yes/No questions the Takeoff step
# carries — joint filler, remove existing joint filler, dye. See backend/condition_defaults.py for
# why the key vocabulary is closed, why a row is an OVERRIDE of the literal in
# frontend/js/bid-model.js rather than a copy of it, and why the workbook CELL each answer
# writes is not editable.
#
# GATED LIKE MARKUP AND VENDORS, NOT LIKE ITEMS. WRITING is admin-only: this decides what every
# new bid in the company opens holding. READING is open to every signed-in user, because the
# ESTIMATE reads it to seed a blank bid — a gate on the read would stop an estimator halfway
# through, silently, which is the reasoning nav_access.py records for the empty `api` tuple.
class ConditionDefaultIn(BaseModel):
    """Loose on purpose, the same call MarkupRuleIn makes: condition_defaults._boolean() is the
    single authority on what "yes" means, so the answer cannot drift between a Pydantic coercion
    and the writer. `on` is `Any` rather than `bool` because a checkbox posts the STRING "false",
    and Pydantic reading that as True would hide it from the one function that knows better."""
    on: Optional[Any] = None
    # Whether a new estimate shows the card at all (the Defaults tab's Edit/Remove). Either field
    # may come alone; set_default writes only what was sent.
    listed: Optional[Any] = None


@app.get("/api/condition-defaults")
def api_condition_defaults() -> Dict[str, Any]:
    # ANSWERS 200 WITH AN EMPTY LIST WHEN THE TABLE DOES NOT EXIST, which as of this commit is
    # both databases. list_defaults() never raises; see its docstring. An empty list is not a
    # failure here — it means "nobody has overridden anything", and the caller falls back to the
    # shipped literals, which is exactly what every estimate does today.
    #
    # The vocabulary rides along so the page does not keep a second copy of it to drift.
    return {"ok": True, "conditions": condition_defaults.list_defaults(),
            "keys": list(condition_defaults.KEYS)}


@app.put("/api/condition-defaults/{condition_key}")
def api_condition_default_set(condition_key: str, payload: ConditionDefaultIn,
                              request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.LIBRARY)
    try:
        row = condition_defaults.set_default(condition_key,
                                             payload.model_dump(exclude_unset=True),
                                             _user_email(request))
    except condition_defaults.ValidationError as exc:
        # A 400 carrying the words, not a bare 422: an off-vocabulary key is a caller naming a
        # condition nothing reads, and the message says which three there are.
        raise HTTPException(400, str(exc))
    return {"ok": True, "condition": row}


# ─── Customer Portal integration (server-side proxy to the portal admin API) ───
# The portal owns the portal_* tables; here we just call its SERVICE_TOKEN-gated
# admin API. PORTAL_ADMIN_URL + SERVICE_TOKEN live in the env (not committed).

# The last pipeline the portal successfully gave us, and when. In-process only, exactly like the
# download-token cache: two different services, two different uptimes, and the Active Projects
# board is THIS app's page. Hanz, 2026-08-28, after staging's portal container auto-slept and the
# board came up blank with every tab reading 0: "portal and proposal are two different services so
# if portal is down it should still show the projects... if that happens live then we are cooked."
#
# Not persisted on purpose. A snapshot that survives a restart would also survive being wrong for
# days; this one dies with the process, and the cold-start case degrades to local drafts instead
# (see _sent_unknown_rows). `rows` stays None until the first success, which is how
# api_portal_pipeline tells "stale" from "never had it".
_PIPELINE_CACHE: Dict[str, Any] = {"rows": None, "fetched_at": None}


def _portal(path: str, method: str = "GET", body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    import httpx
    base = (os.environ.get("PORTAL_ADMIN_URL") or "").rstrip("/")
    token = (os.environ.get("SERVICE_TOKEN") or "").strip()
    if not base or not token:
        raise HTTPException(503, "Customer portal isn't configured (PORTAL_ADMIN_URL / SERVICE_TOKEN).")
    try:
        with httpx.Client(timeout=20.0, headers={"X-Service-Token": token}) as c:
            resp = c.request(method, base + path, json=body)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Could not reach the customer portal.") from exc
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("error")
        except Exception:  # noqa: BLE001
            detail = None
        raise HTTPException(resp.status_code if resp.status_code < 500 else 502, detail or "Portal error.")
    return resp.json()


def _pipeline_snapshot() -> Tuple[List[Dict[str, Any]], str]:
    """Fetch /api/admin/pipeline, falling back to the shared cache on failure (_pipeline_read, without
    the failure's type)."""
    rows, status, _error_type = _pipeline_read()
    return rows, status


def _pipeline_read(quiet: bool = False,
                   strict: bool = False) -> Tuple[List[Dict[str, Any]], str, Optional[str]]:
    """Fetch /api/admin/pipeline, falling back to the shared cache on failure.

    Shared by every reader of the pipeline — the Active Projects board, Follow-ups, and the
    digest preview — so a portal outage degrades exactly one way instead of three different
    ways depending which page you had open. Returns (rows, portal_status, error_type): status one
    of "live" / "stale" / "offline" (see _PIPELINE_CACHE above for why the cache isn't persisted),
    error_type the failure's exception TYPE, None when live.

    `quiet` skips this function's own warning, which carries the error's TEXT. The sent-proposal
    people provider (#1023) reads quietly and logs one line of its own with the type and the
    freshness word only: BD's rule is that an error's text can quote a row, and its calls must put
    no customer's email or phone in a log.

    The try is deliberately tight — the portal call and nothing else. Widen it and a genuine
    bug in a caller's own decoration starts reporting itself as "the portal is offline".

    `Exception`, not just HTTPException: HTTPException is what _portal raises today (503
    unconfigured, 502 unreachable), but a json decode on a half-written response or an httpx
    surprise must not blank a page either. The point is that NOTHING about the other
    service's health reaches the estimator as a broken page.

    `strict` (the bell's read, #972): an answer without its `proposals` list is a failed read, not
    "nothing is sent". The bell's Project scan reads every unsent Project with a past bid date as
    overdue, so for it "no rows" read off a malformed answer would raise an Urgent alert on every
    sent job. The board keeps its old reading (an empty board), unchanged.
    """
    try:
        data = _portal("/api/admin/pipeline", "GET") or {}
        if strict and not isinstance(data.get("proposals"), list):
            raise ValueError("the pipeline came back without its proposals")
        rows = data.get("proposals") or []
        _PIPELINE_CACHE["rows"] = rows
        _PIPELINE_CACHE["fetched_at"] = time.time()
        return rows, "live", None
    except Exception as exc:  # noqa: BLE001 (the page matters more than the portal)
        # Type AND message: "refused" on its own costs an SSH session to find out what refused.
        if not quiet:
            log.warning("portal pipeline unreachable, degrading: %s: %s",
                        type(exc).__name__, getattr(exc, "detail", None) or exc)
        if _PIPELINE_CACHE["rows"] is not None:
            # Tier 1. Full fidelity — real stages, real deposit and approval timestamps — just
            # as of a few minutes ago. This is the common case: a blip, a redeploy, an auto-sleep.
            return _PIPELINE_CACHE["rows"], "stale", type(exc).__name__
        # Tier 2. Nothing cached — a fresh container that has never had a good answer.
        return [], "offline", type(exc).__name__


# WHAT THE PORTAL ON THE OTHER END CAN DO, asked before anything that only a portal with scope groups
# handles safely (review findings 0, 4, 9, 23, 31). The tool deploys itself on a push and the portal
# ships by hand, so for a while either can be newer. A portal without scope groups publishes each
# scope of a project as an ordinary proposal: it emails the customer once per scope and starts one
# follow-up cadence per scope, while the tool's Files page says nobody was emailed. So a grouped
# publish and the combined send ask first, and an old (or silent) portal is refused before a revision
# or a portal row exists. Ungrouped publishes never ask.
#
# Remembered for a minute either way, so a burst of scope publishes asks once, and a portal deployed
# a minute ago is believed a minute later. A portal that could not be reached is not remembered.
_CAPS_TTL_S = 60.0
_CAPS_CACHE: Dict[str, Any] = {"caps": None, "at": 0.0}
_PORTAL_NOT_READY = ("The customer portal has not been updated for projects with several proposals "
                     "yet, so nothing was sent and nothing was saved as sent. Ask Hanz to update "
                     "the portal, then send again.")
_PORTAL_FOLLOWUPS_NOT_READY = ("The portal's follow-up update has not been applied yet. Nothing was "
                               "sent.")


def _portal_capabilities() -> Dict[str, Any]:
    """The portal's GET /api/admin/capabilities, {} for a portal that has no such route (an older
    one answers 404). RAISES HTTPException (502/503) when the portal cannot be asked at all."""
    now = time.time()
    if _CAPS_CACHE["caps"] is not None and now - _CAPS_CACHE["at"] < _CAPS_TTL_S:
        return _CAPS_CACHE["caps"]
    try:
        got = _portal("/api/admin/capabilities", "GET")
        caps = got if isinstance(got, dict) else {}
    except HTTPException as exc:
        if exc.status_code not in (404, 405):
            raise
        caps = {}
    except ValueError:          # a 200 that is not JSON (a page, not the route) is not a "yes"
        caps = {}
    _CAPS_CACHE.update(caps=caps, at=now)
    return caps


def _scope_groups_refusal() -> Optional[JSONResponse]:
    """None when the portal handles scope groups AND their per-project follow-ups (capabilities
    `scope_groups` and `group_followups` both true), else the flat refusal a grouped publish or the
    combined send answers: 409 portal_not_ready for a portal without them (its own sentence when
    only the follow-up update is missing), 502 portal_unreachable for one that could not be asked
    (nothing can be confirmed, so nothing is sent)."""
    try:
        caps = _portal_capabilities()
    except HTTPException as exc:
        log.warning("portal capabilities unknown (%s): a scope-group send is refused",
                    exc.status_code)
        return JSONResponse(status_code=502, content={
            "ok": False, "code": "portal_unreachable",
            "error": "Nothing was sent. The customer portal is not answering, so the tool cannot "
                     "check it is ready for projects with several proposals. Try again in a minute."})
    if caps.get("scope_groups") is True and caps.get("group_followups") is True:
        return None
    if caps.get("scope_groups") is True:
        # Scope groups without the per-project follow-ups (round 3): the portal would chase each
        # scope of the project on its own, one reminder per scope, so it is not ready either.
        log.warning("portal has scope groups but not group follow-ups (capabilities %r): a "
                    "scope-group send is refused", caps)
        return JSONResponse(status_code=409, content={"ok": False, "code": "portal_not_ready",
                                                      "error": _PORTAL_FOLLOWUPS_NOT_READY})
    log.warning("portal has no scope groups (capabilities %r): a scope-group send is refused", caps)
    return JSONResponse(status_code=409, content={"ok": False, "code": "portal_not_ready",
                                                  "error": _PORTAL_NOT_READY})


async def _portal_raw(path: str, method: str, blob: bytes, ctype: str) -> Response:
    """The same proxy as `_portal`, for calls whose body is BYTES rather than JSON.

    Separate rather than a flag on `_portal`, because almost everything about the two differs:
    the request carries a raw body and a content type instead of a dict, and the RESPONSE is
    handed back whole — its own status, its own content type, its own Content-Disposition — where
    `_portal` returns parsed JSON and raises on anything over 400. An error is passed through here
    too, so an "that kind of file cannot be attached" written by the portal is the sentence the
    estimator reads, rather than a generic 502 invented on the way past.
    """
    import httpx
    base = (os.environ.get("PORTAL_ADMIN_URL") or "").rstrip("/")
    token = (os.environ.get("SERVICE_TOKEN") or "").strip()
    if not base or not token:
        raise HTTPException(503, "Customer portal isn't configured (PORTAL_ADMIN_URL / SERVICE_TOKEN).")
    headers = {"X-Service-Token": token}
    if ctype:
        headers["Content-Type"] = ctype
    try:
        # Generous, and deliberately so: this can be a 15 MB photograph over a VPS link, where the
        # 20 seconds the JSON proxy allows would time out a perfectly good upload.
        with httpx.Client(timeout=120.0, headers=headers) as c:
            resp = c.request(method, base + path, content=blob or None)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Could not reach the customer portal.") from exc
    keep = {k: v for k, v in resp.headers.items()
            if k.lower() in ("content-type", "content-disposition", "content-length")}
    return Response(content=resp.content, status_code=resp.status_code, headers=keep)


_SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _safe_id(value: str) -> str:
    """Constrain an id that's interpolated into an outbound URL path to a safe
    charset (no slashes / dots / query chars) — prevents the proxy request from
    being redirected to another path or host (partial SSRF) via a crafted id."""
    if not value or not _SAFE_ID.match(value):
        raise HTTPException(400, "Invalid id.")
    return value


def _portal_visibility(draft_id: str, action: str, actor: Optional[str]) -> bool:
    """Hide the portal's copy of a project, or put it back. True when there was a row to change.

    THE PROJECT LIVES IN TWO STORES AND THE BOARD READS THE PORTAL ONE. `drafts` is ours;
    `portal_proposals` is the customer's, and /api/portal/pipeline builds the board from the
    portal's rows with ours only decorating them. So trashing the draft alone leaves the card on
    the board for good — and strips its is_test flag, its bid total and its won mark on the way,
    because the enrichment reads drafts.list_drafts(), which skips trashed rows. Both halves or
    neither, which is what the two callers below use this for.

    A 404 IS A NORMAL ANSWER, not a failure: it is what a bid nobody ever sent looks like from
    here, and that project's card comes off the board through the draft half alone. 503 is the
    portal being unconfigured on this box, which means the same thing — there cannot be a portal
    row to hide. Every other status is re-raised, so a delete never half-happens quietly.

    The id is the SAME id in both stores (a portal row's proposal_id IS the draft id), which is
    the invariant /api/portal/pipeline already relies on to stamp the test flag onto a card.
    """
    try:
        _portal("/api/admin/proposal/%s/%s" % (_safe_id(draft_id), action), "POST",
                {"by": actor or ""})
        return True
    except HTTPException as exc:
        if exc.status_code in (404, 503):
            log.info("no portal row to %s for %s (portal said %s)",
                     action, draft_id, exc.status_code)
            return False
        raise


# Linear-time email shape check: dot-separated domain labels that exclude '.',
# so there is no overlap between the label class and the '.' separator (the old
# [^@\s]+\.[^@\s]+ form backtracked polynomially — a ReDoS). The portal
# re-validates on its side; this is a cheap first-line guard.
_PORTAL_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+$")
_MAX_PORTAL_EMAILS = 10


class PortalPublishIn(BaseModel):
    """Optional body for /api/portal/publish — extra portal recipients typed on
    the Files screen (the intake contact is always included by the portal), plus an
    optional custom `message` the estimator types on the Done page (shown in the
    customer's proposal-ready email).

    `require_deposit` is the Files-page checkbox: True → the portal collects the
    25% deposit on approval (today's behaviour), False → no deposit at all. It is
    deliberately Optional/None so a caller that omits it forwards nothing and the
    portal keeps whatever it already had — that also preserves the exact legacy
    request body when no options are sent.

    `assigned_estimator` is REQUIRED (Hanz: always explicit). Whoever is named owns
    the follow-up — they get the "not viewed" and "make it personal" notes and the
    morning digest — so a proposal sent without an owner is a proposal nobody chases."""
    emails: list[str] = Field(default_factory=list)
    message: str = ""
    require_deposit: Optional[bool] = None
    # Does this project have a Cover Letter for the portal to show FIRST, ahead
    # of the proposal? Deliberately Optional/None on the SAME contract as
    # `require_deposit` above: omitting it forwards nothing, so the portal keeps
    # whatever it already had and a legacy caller's request body is unchanged
    # byte for byte. Since 2026-09-09 the letter IS page 1 of the proposal
    # document, so this tells the portal nothing it must act on — it stays as a
    # true statement about the paperwork, and because a portal row that already
    # has it should not silently lose it.
    has_cover_letter: Optional[bool] = None
    assigned_estimator: str = ""
    # Which of those contacts should NOT receive the automated follow-ups — the per-contact
    # checkbox on the Files screen. An opt-OUT list rather than an opt-in one, so the default
    # (chase everybody, as it has always worked) needs no entry and a caller that omits the field
    # forwards nothing.
    no_followups: list[str] = Field(default_factory=list)
    # Files attached to the proposal EMAIL, chosen on the Files screen. `[{name, mime, b64}]`.
    #
    # They ride in this body rather than being uploaded first, for the same reason the notify
    # picks do: on a first send the portal proposal row does not exist until this request creates
    # it, so there is nothing for an upload to hang off. Forwarded to the portal without being
    # decoded here — the portal owns the allow-list, the size caps and the storage, and a second
    # weaker copy of those rules on this side is how the two drift apart.
    attachments: list[dict] = Field(default_factory=list)
    # Which STAFF hear about this send, chosen on the Files screen before pressing Send (Hanz,
    # 2026-08-19: "we need that notifcation sending selection in the Files. so we can select who
    # receives it first"). Deviations from the global Notification Sending roster, not the whole
    # list: `notify_add` is somebody who is globally off but should hear about this job,
    # `notify_mute` somebody globally on who should not. Anybody in neither follows the roster.
    #
    # They ride ALONG WITH the publish rather than being written first by the browser, because
    # portal_notify_overrides has a foreign key onto portal_proposals — on a first send that row
    # does not exist yet, so a pre-publish write is refused. The portal applies them after it
    # creates the row and before it resolves who to notify.
    notify_add: list[str] = Field(default_factory=list)
    notify_mute: list[str] = Field(default_factory=list)
    # The `render_id` of the document the estimator last DOWNLOADED on the Files page, or None
    # when they downloaded nothing there. When present, the send is refused unless the document
    # it is about to freeze has that same key — same saved payload, same templates, same code —
    # so the customer is never frozen a document other than the one that was checked. Optional on
    # the same contract as the fields above: an older page sends nothing and sends as before.
    document_render_id: Optional[str] = None
    # When the server last stored the draft, as the Files page read it for Send's checks (the
    # draft row's `updated_at`, from GET /api/draft/{id}). When present, the send is refused unless
    # the draft being frozen is still that save: the page checks one copy, then waits (encoding
    # attachments, the network), and a colleague's save landing in between was what the customer
    # got. Optional on the same contract: an older page sends nothing and sends as before.
    draft_version: Optional[str] = None


def _clean_estimator(raw: str) -> str:
    """The assigned estimator's address, or a 400.

    Shape check only — the portal re-validates, and a round-trip to `profiles` on the
    publish path would add a network hop to the one action that must not be slow."""
    email = str(raw or "").strip().lower()
    if not email:
        raise HTTPException(400, "missing_estimator")
    if not _PORTAL_EMAIL_RE.match(email):
        raise HTTPException(400, "invalid_estimator")
    return email


@app.get("/api/estimators")
def api_estimators(request: Request) -> Dict[str, Any]:
    """Who can be assigned a proposal. Bearer-gated but deliberately NOT admin-only —
    every estimator publishes, so every estimator needs to fill this picker.

    Sourced from `profiles`, which SSO populates on first sign-in, so the list is
    complete by construction. Only active accounts, and only the two fields the
    picker renders."""
    try:
        users = profiles.list_estimators()
    except Exception as exc:  # noqa: BLE001 — never break the Files page over this
        log.warning("estimator list unavailable: %s", exc)
        return {"ok": True, "estimators": []}
    out = [{"email": u["email"], "name": u.get("full_name") or u["email"]} for u in users]
    out.sort(key=lambda u: (u["name"] or "").lower())
    return {"ok": True, "estimators": out}


def _clean_portal_emails(raw: list) -> list:
    """Trim / validate / case-insensitively dedupe (keep first casing) / cap.
    Raises HTTPException(400) on a malformed address. Empty list is fine (the
    portal falls back to the draft's contact_email)."""
    out, seen = [], set()
    for e in raw or []:
        e = (e or "").strip()
        if not e:
            continue
        if len(e) > 254 or not _PORTAL_EMAIL_RE.match(e):
            raise HTTPException(400, "invalid_email")
        key = e.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append(e)
    if len(out) > _MAX_PORTAL_EMAILS:
        raise HTTPException(400, "too_many_emails")
    return out


def _guard_notify_picks(request: Request, prior: Any,
                        add: list, mute: list) -> None:
    """403 unless the caller is an admin, or every address they CHANGED is their own.

    Admin may set anyone's; anybody else may only change their own, which is the rule
    `api_portal_notify_overrides_set` has always enforced. It belongs on every door into that
    override table, because an `add` is not cosmetic: the portal then emails that address the
    proposal-sent and approval notifications, project name and customer detail included. Without
    this, any signed-in staff member can route a customer's proposal activity to an arbitrary
    outside address.

    ONE HELPER, TWO CALLERS, and that is the point. The first version of this check lived inline in
    `api_draft_notify` only — and the picks' PRIMARY path is the publish body, because
    `portal_notify_overrides.proposal_id` has a foreign key onto a row that does not exist until the
    first send. So the gate went on the secondary door and the live one stayed open. Anything that
    forwards `notify_add`/`notify_mute` calls this.

    Compared as a DELTA, not as "every address must be mine". Both controls submit the WHOLE set of
    deviations, so a flat rule would refuse a non-admin on any project where an admin had already
    muted somebody — the legitimate case, and the one that would make the control useless rather
    than safe. Carrying an existing entry through is fine; dropping somebody else's is a change, or
    un-muting by omission would be a free bypass.
    """
    # An admin, or a member given the Direct Projects tab (the drawer's home): the Special
    # permissions card promises that tab's every admin-only edit, and setting somebody else's
    # notifications on a project is one.
    if _may_set_others_notify(request, special_permissions.PROJECTS):
        return
    me = (_user_email(request) or "").strip().lower()
    picks = prior if isinstance(prior, dict) else {}

    def _low(xs) -> set:
        return {str(e).strip().lower() for e in (xs or []) if str(e).strip()}

    changed = (_low(add) ^ _low(picks.get("add"))) | (_low(mute) ^ _low(picks.get("mute")))
    # `e and` is defence in depth rather than load-bearing: _clean_portal_emails and _low both drop
    # empty entries, so `changed` cannot hold "". Mutation testing says removing it changes nothing,
    # and this says so rather than taking credit — it stays so an empty `me` can never match an empty
    # entry if that ever becomes reachable.
    if any(e and e != me for e in changed):
        raise HTTPException(403, "You can only change your own notifications for a project.")


@app.post("/api/portal/publish")
def api_portal_publish(draft_id: str, request: Request,
                       payload: Optional[PortalPublishIn] = None) -> Dict[str, Any]:
    """Send a proposal (draft) to the customer portal — mints a link + emails it.

    Backward compatible: the currently-deployed frontend sends no body → `payload`
    is None → we forward exactly `{draft_id, by}` (legacy). The new Files-screen
    modal sends `{emails: [...]}` (intake contact + extras); we validate + forward
    them so the portal emails/authorizes every recipient. Malformed JSON or a
    wrong-typed `emails` yields FastAPI's 422 — never a 500 — keeping the sync
    handler (threadpool) so the proxy's blocking httpx call doesn't stall the loop.

    TWO HALVES (2026-10-27), so the project's "Send all proposals in one email" publishes each
    proposal through exactly this code: _prepare_publish runs every check and builds the document
    and writes NOTHING; _commit_publish mints the revision and posts it. The send-all prepares every
    proposal before it commits any, so one that cannot go stops them all."""
    prep = _prepare_publish(draft_id, request, payload)
    if isinstance(prep, Response):
        return prep
    return _commit_publish(prep)


def _prepare_publish(draft_id: str, request: Request, payload: Optional[PortalPublishIn],
                     row: Optional[Dict[str, Any]] = None) -> Any:
    """Every check of a publish, and the document it would freeze, with NOTHING written: a refusal
    (a JSONResponse, or an HTTPException raised) or the prepared send _commit_publish completes.
    `row` is the stored draft when the caller has just read it."""
    draft_id = _safe_id(draft_id)
    if row is None:
        row = drafts.load_draft(draft_id)
    if not row:
        raise HTTPException(404, "Draft not found")
    # A SCOPE OF A PROJECT IS SENT AS ONE (drafts' scope-group block). The portal reads
    # `scope_group` straight out of this draft at publish and refuses a malformed one with a bare
    # 400 invalid_scope_group, which the proxy would hand the Files page as "Portal error." with
    # nothing to act on. Refused here instead, first and before anything is minted, in words. Flat
    # body with `error` for the reason the stale-document refusal below gives.
    _scope_problem = drafts.scope_group_problem((row.get("data") or {}).get("scope_group"))
    if _scope_problem:
        log.warning("publish refused for draft %s: %s", _log_safe(draft_id), _scope_problem)
        return JSONResponse(status_code=400, content={
            "ok": False, "code": "invalid_scope_group",
            "error": "Not sent — this proposal's link to the other scopes of its project is "
                     "damaged (%s). Open the project from the board and rename the scope, then "
                     "send." % _scope_problem})
    _gid = drafts._scope_of(row.get("data") or {})[0]
    if _gid:
        # A TEST PROJECT AND A REAL ONE ARE NEVER ONE PROJECT (finding 29), read off the STORED
        # drafts: a test scope published into a real customer's group would ride their email.
        _mixed = drafts.scope_test_mix(draft_id, row.get("data") or {}, _gid)
        if _mixed:
            log.warning("publish refused for draft %s: test and real scopes in one group",
                        _log_safe(draft_id))
            return JSONResponse(status_code=409, content={
                "ok": False, "code": "test_mix", "error": "Not sent. " + _mixed})
        # AND ONLY TO A PORTAL THAT KNOWS WHAT A SCOPE IS (_portal_capabilities), before anything is
        # minted: an older portal would email this scope on its own.
        _not_ready = _scope_groups_refusal()
        if _not_ready is not None:
            return _not_ready
    by = _user_email(request)
    body: Dict[str, Any] = {"draft_id": draft_id, "by": by}
    # WHO BUILT THIS, which is not always who is sending it or who will chase it.
    #
    # Will, via Hanz on 2026-08-13: "There are set members for the global notification. And this
    # estimator or treadwell employee created an estimate, by default this estimator should be
    # included." So the draft's owner rides along and the portal records them as one of this
    # project's notification recipients. Taken from the STORED owner, never from the caller: the
    # person pressing Send is often somebody else, and it is the estimate's author Will is after.
    #
    # Absent on drafts created before owners were stamped, in which case nothing is claimed.
    creator = (row.get("owner_email") or "").strip()
    if creator:
        body["created_by"] = creator
    emails = _clean_portal_emails(payload.emails if payload else [])
    if emails:
        body["emails"] = emails
    # Optional custom message for the customer's proposal-ready email (capped).
    msg = (payload.message if payload else "").strip()
    if msg:
        body["message"] = msg[:2000]
    # Only forwarded when the caller actually expressed a choice — omitting it tells
    # the portal "leave it as it is", which is what a re-send from an older page or
    # a legacy caller should do.
    if payload is not None and payload.require_deposit is not None:
        body["require_deposit"] = bool(payload.require_deposit)
    # Same rule, same reason (see the field's note on PortalPublishIn): only
    # forwarded when the caller expressed a choice, so a re-send from an older
    # page cannot switch a customer's cover letter off behind their back.
    if payload is not None and payload.has_cover_letter is not None:
        body["has_cover_letter"] = bool(payload.has_cover_letter)
    # Cleaned with the SAME helper as `emails`, so a malformed entry is refused rather than
    # dropped: silently ignoring one means somebody un-ticked a box and the contact is chased
    # anyway, which nobody would notice until a customer complained.
    no_fu = _clean_portal_emails(payload.no_followups if payload else [])
    if no_fu:
        body["no_followups"] = no_fu
    # Who on the team hears about this send. Same cleaning helper again, and forwarded only when
    # the estimator actually changed something, so a send with the roster left alone carries the
    # byte-for-byte legacy body.
    #
    # THIS IS THE LIVE PATH FOR THE PICKS, and it needs the same permission check as the drawer's
    # route. The Files screen sends its choices HERE rather than to /api/draft/{id}/notify, because
    # portal_notify_overrides.proposal_id has a foreign key onto a row that does not exist until this
    # very request creates it — so a gate on that route alone would have left the door people
    # actually use wide open. Compared against the draft's stored picks, which is what the Files
    # chips were seeded from, so an untouched send is a no-op change and needs no permission.
    # Forwarded whole, and only when there are any, so a send with nothing attached carries the
    # byte-for-byte legacy body.
    if payload and payload.attachments:
        body["attachments"] = payload.attachments[:10]

    _picked = {}
    for field in ("notify_add", "notify_mute"):
        picked = _clean_portal_emails(getattr(payload, field) if payload else [])
        if picked:
            body[field] = picked
        _picked[field] = picked
    if _picked["notify_add"] or _picked["notify_mute"]:
        _guard_notify_picks(request, (row.get("data") or {}).get("notify_picks"),
                            _picked["notify_add"], _picked["notify_mute"])
    # Checked after the recipients (their errors are more specific and predate this)
    # but still BEFORE the snapshot below — a 400 must never mint a revision.
    body["assigned_estimator"] = _clean_estimator(payload.assigned_estimator if payload else "")

    # THE DRAFT THE PAGE CHECKED, OR NOTHING. The Files page compares its copy with the server's,
    # then waits (encoding attachments, the network) before this request arrives, and `row` above
    # is read only now. A colleague's Continue landing in that gap was frozen and emailed while the
    # page showed its own version and said Sent (review of fix 4, round 2). The page hands back the
    # `updated_at` of the save it checked; a draft stored again since is refused, before anything
    # is rendered or written. Server-side marks that are not saves (an assignment, Won, the files
    # being built) do not move `updated_at`, and none of them changes the document.
    _version = (payload.draft_version or "").strip() if payload else ""
    if _version and _version != str(row.get("updated_at") or ""):
        log.warning("publish refused for draft %s: it was saved again after the page checked it "
                    "(checked %s, now %s)", draft_id, _version, row.get("updated_at"))
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "document_changed",
            "error": "Not sent — this proposal was saved again after this page checked it (from "
                     "another page or computer). Reload this page, check the files, then send."})

    # THE LAST VALIDATION, and the only one about the SNAPSHOT rather than the request — so it
    # runs after the recipient/permission errors (they are more specific and they predate this)
    # and before the first byte is written.
    #
    # WHY THIS IS A REFUSAL AND NOT A WARNING. Until 2026-08-27 this exact disagreement was
    # detected here, reported in `sent_snapshot`, and the publish went through anyway: the
    # revision was minted, the portal row written, the email sent, and the page printed an
    # apology afterwards. A teammate, 23:47: "I revised a proposal and am getting the error
    # message in yellow below. I think it's sending an outdated proposal." He was right. The
    # customer's PDF said $29,104 where his screen said $27,721, and offered two options where
    # his screen offered none. The estimator read "Sent" and the customer had the wrong price.
    #
    # That is the shape of the attachment bug: the system knows, commits, and reports success.
    # Validate BEFORE anything the estimator will read as success. `_publish_digest` already
    # knows both halves, so the only thing that was ever missing was the nerve to say no.
    digest = _publish_digest(row.get("data") or {})
    refusal = _stale_document_refusal(digest)
    if refusal:
        # Both figures, on one line, with the reason. A "refused" that does not say why costs
        # an SSH session and a container probe to answer "refused WHAT?".
        log.warning(
            "publish refused for draft %s: %s — page base=%r lump=%r options=%r / "
            "document base=%r lump=%r options=%r",
            draft_id, "; ".join(refusal["differences"]),
            digest.get("base_label"), digest.get("lump_sum"), digest.get("option_count"),
            digest.get("doc_base_label"), digest.get("doc_lump_sum"),
            digest.get("doc_option_count"))
        # Flat body, not HTTPException's `{"detail": ...}` nesting, and `error` carries the whole
        # sentence: the CURRENTLY DEPLOYED Files page pulls `"error":"…"` out of the raw response
        # text with a regex, so an estimator on a stale page still reads the real reason instead
        # of a JSON dump. `code` + `page` + `document` are for the new page to act on.
        return JSONResponse(status_code=409, content=refusal)

    # THE DOCUMENT THIS SEND WILL FREEZE, built BEFORE anything is written. From the same saved
    # `proposal_payload` the snapshot below pins, through the same `_render_documents` the Files
    # page's Download buttons use, under the same key. A snapshot with no payload has no document
    # at all; it is sent exactly as before, and the customer's PDF route answers "not generated
    # yet" for it.
    #
    # A document that will not build refuses the send rather than going out without one: the
    # customer would open a link to a PDF that fails, and the estimator would have read "Sent".
    _pp = (row.get("data") or {}).get("proposal_payload")
    sent_docs: Optional[Dict[str, Any]] = None
    sent_pdf = b""
    if isinstance(_pp, dict) and _pp.get("values"):
        try:
            sent_docs = _render_documents(_pp, request, want_estimate=False)
            sent_pdf = _entry_pdf(sent_docs["docx"])
        except HTTPException as exc:
            log.warning("publish refused for draft %s: its document did not build: %s",
                        draft_id, exc.detail)
            raise HTTPException(exc.status_code, "Not sent — the proposal document could not be "
                                                 "built: %s" % exc.detail) from exc
        except Exception as exc:  # noqa: BLE001 — re-raised as a named refusal
            log.exception("publish refused for draft %s: its PDF did not render", draft_id)
            raise HTTPException(500, "Not sent — the proposal PDF could not be built. "
                                     "Please try again.") from exc

    # AND IT MUST BE THE DOCUMENT THE ESTIMATOR DOWNLOADED, when they downloaded one. The Files
    # page hands back the `render_id` of its last Download; the send is refused unless the document
    # it is about to freeze has that same key. It differs when the saved payload changed after the
    # download (a colleague's Continue from another computer, or an older copy of the page written
    # back over it), or a template or the code did (a deploy in between). Each of those used to
    # freeze a document nobody had looked at, silently. Checked after the render so the refusal
    # costs nothing to act on: the download it asks for is already cached.
    _checked = (payload.document_render_id or "").strip() if payload else ""
    if _checked and (sent_docs is None or sent_docs.get("render_id") != _checked):
        log.warning("publish refused for draft %s: the document changed after it was downloaded "
                    "(downloaded %s, would send %s)", draft_id, _checked[:12],
                    ((sent_docs or {}).get("render_id") or "no document")[:12])
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "document_changed",
            "error": "Not sent — this proposal changed after you downloaded it (a change was "
                     "saved from another page or computer, or the tool was updated). Download it "
                     "again, check it, then send."})
    return {"draft_id": draft_id, "row": row, "by": by, "body": body, "emails": emails,
            "digest": digest, "sent_docs": sent_docs, "sent_pdf": sent_pdf}


def _commit_publish(prep: Dict[str, Any]) -> Dict[str, Any]:
    """The writing half of a publish (_prepare_publish made every check): mint the revision, keep
    its document, post it to the portal, and take both back when the portal refuses."""
    draft_id, row, by, body = prep["draft_id"], prep["row"], prep["by"], prep["body"]
    emails, digest = prep["emails"], prep["digest"]
    sent_docs, sent_pdf = prep["sent_docs"], prep["sent_pdf"]
    # THE NAME THE CUSTOMER READS (Hanz, 2026-10-28; 2026-10-29). The portal reads the stored name
    # at this publish, so a proposal whose stored name is not its sheet's (an old "Base Bid N", or a
    # sheet renamed on the estimate since) is given its sheet's name first, with every other
    # proposal of its estimate (drafts.adopt_sheet_label, the one-name rule), here, after every
    # check, so a refused send renames nothing. The snapshot below carries the new name too. A
    # failure is only logged: the old name is no reason to stop a send.
    _sg_id, _sg_label = drafts._scope_of(row.get("data") or {})
    if _sg_id:
        try:
            _named = drafts.adopt_sheet_label(draft_id, by)
        except Exception as exc:  # noqa: BLE001 — a name never stops a send
            log.warning("publish: could not name %s after its sheet: %s", _log_safe(draft_id), exc)
            _named = None
        if _named:
            row["data"]["scope_group"] = dict(row["data"]["scope_group"], label=_named)
    # Snapshot what we are about to send, AFTER every validation above — a 400 must
    # never mint a revision. The portal pins the customer's view to this exact
    # snapshot, so from here on editing the draft cannot change a proposal that has
    # already gone out, and the previous version stays readable.
    rev_no = drafts.create_revision(draft_id, row.get("data") or {}, by)
    body["revision_no"] = rev_no
    if sent_docs is not None:
        # AND THE FILES THE CUSTOMER WILL OPEN, stored against that revision, so their PDF never
        # changes again whatever later code or template changes land. A revision that cannot keep
        # its document is not sent: it would fall back to a re-render, which is exactly what this
        # table exists to end.
        #
        # EXCEPT ON A DATABASE WITHOUT THE TABLE. Until its DDL is applied there, every revision
        # on it is re-rendered anyway (`_stored_revision_documents` reads a missing table as "none
        # stored"), so refusing would only stop every send with a "try again" no retry can fix,
        # and a code-before-DDL deploy would take sending down. It goes out exactly as it did
        # before this table existed, logged as an error; the backfill freezes it once the table
        # exists, because it is then that customer's pinned revision with no stored row.
        try:
            drafts.store_revision_documents(draft_id, rev_no,
                                            payload_sha256=sent_docs["payload_sha256"],
                                            docx=sent_docs["docx"]["content"], pdf=sent_pdf,
                                            created_by=by)
        except Exception as exc:  # noqa: BLE001 — re-raised as a named refusal
            if supabase_client.table_missing(exc):
                log.error("draft_revision_documents is MISSING on this database: revision %s of "
                          "%s is sent without a frozen PDF. Apply its DDL (supabase_schema.sql 6b "
                          "/ staging/schema_pg.sql), then run backfill_revision_documents.py. %s",
                          rev_no, draft_id, exc)
                sent_docs = None     # nothing stored, so nothing for a portal failure to undo
            else:
                log.exception("publish refused for draft %s: revision %s's document could not "
                              "be stored", draft_id, rev_no)
                try:
                    drafts.delete_revision(draft_id, rev_no)
                except Exception as exc2:  # noqa: BLE001 — a stranded snapshot is cosmetic
                    log.warning("could not roll back revision %s of %s: %s", rev_no, draft_id,
                                exc2)
                raise HTTPException(503, "Not sent — the proposal PDF could not be saved, so "
                                         "nothing went to the customer. Please try again.") from exc
    try:
        out = _portal("/api/admin/publish", "POST", body)
    except Exception:
        # The send failed, so this snapshot represents nothing that was sent. Drop
        # it: the portal pins by explicit number, so an orphan would never be shown
        # to anyone, but leaving one would still misreport the history to staff.
        # Its stored document goes with it, the same way and for the same reason; a row left behind
        # is replaced by the next send that reuses the number (store_revision_documents).
        if sent_docs is not None:
            try:
                drafts.delete_revision_documents(draft_id, rev_no)
            except Exception as exc:  # noqa: BLE001 — replaced on the next send of this number
                log.warning("could not roll back revision %s of %s's document: %s",
                            rev_no, draft_id, exc)
        try:
            drafts.delete_revision(draft_id, rev_no)
        except Exception as exc:  # noqa: BLE001 — a stranded snapshot is cosmetic
            log.warning("could not roll back revision %s of %s: %s", rev_no, draft_id, exc)
        raise
    drafts.log_event(draft_id, by, "published", {"revision_no": rev_no,
                                                 "recipients": len(emails) or None})
    # The draft's own copy of who owns the follow-up, which pre-fills the Files page's picker on the
    # next send. The page used to record it with the save it makes after a send, but a browser's
    # save no longer changes a server-owned key (api_save_draft), so it is written here, where the
    # choice was made. A failure is only logged: the proposal has already gone to the customer.
    _prev_est = str((row.get("data") or {}).get("assigned_estimator") or "").strip().lower()
    if body["assigned_estimator"] != _prev_est:
        try:
            drafts.set_assigned_estimator(draft_id, body["assigned_estimator"], by)
        except Exception as exc:  # noqa: BLE001 — the send itself succeeded
            log.warning("publish: could not record %s's estimator on the draft: %s",
                        draft_id, exc)
    # SENT AFTER A WON MARK OR A HAND-OFF: the portal has just enrolled this proposal in the
    # automatic emails, about a job already won (_followups_off_after_publish). Every publish goes
    # through here, the send-all's included.
    _fu_off = _followups_off_after_publish(draft_id, row.get("data") or {}, by)
    if isinstance(out, dict):
        out.update(_fu_off)
        out.setdefault("revision_no", rev_no)
        # A scope's publish emails NOBODY (the portal holds it for the project's one combined email),
        # so the Files page must not say "sent to the customer". It reads this to say what did happen.
        _sg = drafts._scope_of(row.get("data") or {})
        if _sg[0]:
            out.setdefault("scope_group", _sg[0])
            out.setdefault("scope_label", _sg[1])
        # What the customer will actually see, echoed back so the sending page can check it
        # against what IT is showing. The flush before publishing closes the same-tab race;
        # this catches every other source of staleness — a second tab, another device, an
        # estimator editing while a colleague sends — where no amount of waiting helps.
        #
        # A stale send is invisible and expensive: on 2026-08-13 a resend pinned the portal
        # to a base bid the estimator had already changed, and nothing on any screen said so.
        #
        # THE SAME `digest` the refusal above was decided from, not a fresh computation — so what
        # the page cross-checks is provably the thing that passed the gate.
        out.setdefault("sent_snapshot", digest)
    return out


# Keys where the SAVED DRAFT outranks a /api/generate body's `values` echo.
#
# `values` is a spread of the page state as of the moment the generate payload was BUILT, so a
# re-generate from a stored payload replays that moment. These are the keys where replaying it
# would revert real work: the pricing the portal page renders, the engine totals its base-only
# fallback reads, the estimator's typed notes, and the document payload itself (which nests the
# previous generation's copy of all of the above). The payload may still SEED any of them on a
# draft that has never been saved — that is the belt-and-suspenders case the write-back exists for.
_GENERATE_WRITEBACK_DRAFT_AUTHORITY = (
    "rooms", "base_tab_id", "tab_opts", "priced_tabs",
    "proposal_lump_sum", "proposal_sales_tax", "proposal_remodel_tax", "sheet_area",
    "price_lines", "price_overrides", "computed_bid", "alternate_computed_bid",
    "tab_notes", "proposal_payload", "generate_result",
)


def _publish_digest(data: Dict[str, Any]) -> Dict[str, Any]:
    """The few fields that decide what a customer is quoted, from the snapshot just sent.

    Deliberately not a hash: the page shows the estimator WHICH pricing went out, so a
    mismatch is actionable ("it sent Epoxy as the base, you're looking at Room 1") rather
    than merely alarming. Kept to primitives so it can never leak a blob into a response.

    BOTH HALVES OF THE SNAPSHOT, since 2026-08-13. One revision carries two descriptions of the
    same pricing: the top-level fields the portal PAGE renders, and `proposal_payload`, which the
    customer's PDF is rebuilt from on demand. They can drift apart — a base flip in the Pricing
    sidebar updated the first and left the second frozen, so the page showed Epoxy as the base and
    the PDF showed Polish, on the same pinned revision, with nothing anywhere saying so. Comparing
    the two halves is pure server-side truth: it fires no matter which page, tab or device caused
    the drift, which is what makes it the tripwire for the whole class rather than for one bug."""
    def _rooms(v: Any) -> list:
        return v if isinstance(v, list) else []

    def _base(rooms: list) -> Dict[str, Any]:
        return next((r for r in rooms if isinstance(r, dict) and r.get("is_base")), None) or {}

    def _options(rooms: list) -> int:
        # Only the options a customer can actually pick — the same `show` rule the portal
        # and the document use, so the count cannot disagree with the proposal.
        return sum(1 for r in rooms
                   if isinstance(r, dict) and not r.get("is_base") and r.get("show") is not False)

    def _num(v: Any) -> Any:
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    rooms = _rooms(data.get("rooms"))
    base = _base(rooms)

    payload = data.get("proposal_payload")
    payload = payload if isinstance(payload, dict) else {}
    pvalues = payload.get("values")
    pvalues = pvalues if isinstance(pvalues, dict) else {}
    prooms = _rooms(payload.get("rooms"))
    pbase = _base(prooms)
    # The base room's own total, falling back to the payload's mirror of the lump sum — a
    # base-only proposal carries `rooms: []` (rooms exist only once there is an option to show).
    doc_lump = _num((pbase.get("bid") or {}).get("total") if isinstance(pbase.get("bid"), dict) else None)
    if doc_lump is None:
        doc_lump = _num(pvalues.get("proposal_lump_sum"))

    return {
        "base_tab_id": data.get("base_tab_id") or None,
        "base_label": base.get("name") or None,
        "lump_sum": data.get("proposal_lump_sum"),
        "option_count": _options(rooms),
        # The DOCUMENT half. `has_document` is False on a snapshot taken before this project was
        # ever generated, so the page stays silent on legacy sends instead of crying drift at
        # something nobody can fix.
        "has_document": bool(pvalues),
        "doc_base_label": pbase.get("name") or None,
        "doc_lump_sum": doc_lump,
        "doc_option_count": _options(prooms) if prooms else (0 if pvalues else None),
    }


# The machine-readable name of this refusal. One constant, referenced by the route, the tests and
# the Files page, so nobody has to keep three spellings of a magic string in step.
STALE_DOCUMENT_CODE = "stale_document"


def _usd(v: Any) -> str:
    """Whole dollars with thousands separators — the same shape as the page's `TW.fmtUsd`.

    The refusal sentence is shown to an estimator verbatim, so it has to read like the figures
    on the screen it contradicts ("$29,104"), not like a float ("29104.0")."""
    try:
        return "${:,.0f}".format(float(v))
    except (TypeError, ValueError):
        return "$—"


def _comparable_num(v: Any) -> Optional[float]:
    """A value we are willing to REFUSE A SEND over, or None.

    Deliberately strict. A refusal blocks a customer's proposal, so anything we cannot read as a
    plain finite number — a string, a dict, a bool, a NaN out of some browser's JSON — means
    "we don't know", and not knowing must never block a send. The digest's `lump_sum` is the raw
    blob value, so this is the only thing standing between a malformed draft and an estimator who
    cannot send at all."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _stale_document_refusal(digest: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Refuse a publish whose DOCUMENT half disagrees with its PORTAL half. None means send it.

    One revision carries two descriptions of the same pricing — the top-level fields the portal
    PAGE renders, and `proposal_payload`, which the customer's PDF is rebuilt from. Only the
    Proposal step's Continue writes the second one, so an estimator who re-prices and then sends
    straight from the Files page ships a page and a PDF that quote different money.

    THE COMPARISON IS SERVER TRUTH AGAINST SERVER TRUTH — both halves of one snapshot — so it
    fires whichever tab, device or colleague caused the drift, and no local state can talk it out
    of firing. It is also EXACTLY the rule `publishDrift` uses in the browser, on purpose: two
    rules would mean a screen that says fine while the server says no, or worse.

    Every branch below is a reason to STAY SILENT unless we are sure:

      * no document at all (`has_document` false) — nothing has been generated, so nothing can be
        stale. Refusing here would block every project that has never seen the Proposal step;
      * a null label on either side — a base-only proposal has no base ROOM, so `doc_base_label`
        is None. Comparing that against a real name would refuse the most common shape this tool
        produces;
      * money we cannot read as a number, or a difference under a cent — floating point must
        never block a send: 15801.004 and 15801 are the same money;
      * an option count missing on either side (a pre-2026-08-13 snapshot has none).

    A re-send of a revision that has not drifted therefore passes untouched, which is the whole
    ordinary case."""
    if not digest.get("has_document"):
        return None

    page_base, doc_base = digest.get("base_label"), digest.get("doc_base_label")
    page_lump, doc_lump = digest.get("lump_sum"), digest.get("doc_lump_sum")
    page_opts, doc_opts = digest.get("option_count"), digest.get("doc_option_count")

    # Phrased FROM THE DOCUMENT'S POINT OF VIEW ("its price is X, not Y") — the same substance,
    # and the same word order, as the warning this replaces. The estimator who saw the yellow
    # apology should recognise the sentence that now stops the send.
    diffs = []
    if doc_base and page_base and doc_base != page_base:
        diffs.append("its base bid is %s, not %s" % (doc_base, page_base))
    d_lump, p_lump = _comparable_num(doc_lump), _comparable_num(page_lump)
    if d_lump is not None and p_lump is not None and abs(d_lump - p_lump) >= 0.01:
        diffs.append("its price is %s, not %s" % (_usd(d_lump), _usd(p_lump)))
    if (isinstance(doc_opts, int) and not isinstance(doc_opts, bool)
            and isinstance(page_opts, int) and not isinstance(page_opts, bool)
            and doc_opts != page_opts):
        diffs.append("it shows %d option%s, not %d"
                    % (doc_opts, "" if doc_opts == 1 else "s", page_opts))
    if not diffs:
        return None

    # No quotes and no newlines anywhere in this sentence: the deployed Files page recovers it
    # from the raw response body with /"error"\s*:\s*"([^"]+)"/, and a quote would truncate it.
    message = ("Not sent — the proposal document is out of date: " + " and ".join(diffs)
               + ". Open the Proposal step and press Continue to rebuild the document, "
                 "then send again.")
    return {
        "ok": False,
        "error": message,
        "code": STALE_DOCUMENT_CODE,
        # The pieces, so the page can offer a one-click way out instead of parsing the prose.
        "differences": diffs,
        "page": {"base_label": page_base, "lump_sum": page_lump, "option_count": page_opts},
        "document": {"base_label": doc_base, "lump_sum": doc_lump, "option_count": doc_opts},
        # The whole digest, same shape as a successful send's `sent_snapshot`, so a caller that
        # already understands one understands the other.
        "snapshot": digest,
    }


@app.get("/api/draft/{draft_id}/revisions")
def api_draft_revisions(draft_id: str) -> Dict[str, Any]:
    """Every version of this project that has been sent to the customer, newest
    first — the Files-page history. No blobs, just what the table renders."""
    draft_id = _safe_id(draft_id)
    return {"ok": True, "revisions": drafts.list_revisions(draft_id)}


@app.post("/api/draft/{draft_id}/revisions/{revision_no}/files")
def api_draft_revision_files(draft_id: str, revision_no: int, request: Request) -> GenerateOut:
    """The estimate + proposal for an OLD revision.

    The proposal .docx and PDF are the ones the customer was SENT, when that revision stored them
    (every send since draft_revision_documents existed): the same bytes the portal serves them.
    The workbook is never stored, so it is rebuilt from the snapshot's `proposal_payload`, and so
    are all three files for a revision sent before the table existed — the same in-memory path a
    fresh generate takes, returning the same short-lived download tokens. This is what makes "what
    did we send them in March" answerable with a real file rather than a number in a list."""
    draft_id = _safe_id(draft_id)
    rev = drafts.get_revision(draft_id, revision_no)
    if not rev:
        raise HTTPException(404, "Revision not found")
    payload = (rev.get("data") or {}).get("proposal_payload")
    if not payload:
        # Sent before the estimator ever generated documents — there is nothing to
        # replay, and inventing defaults would produce a file we never sent.
        raise HTTPException(422, "That revision has no generated documents to rebuild.")
    stored = _stored_revision_documents(draft_id, revision_no)
    # persist=False: this replays a payload frozen at revision `revision_no`. Writing it back
    # would push an old revision's pricing over the live draft.
    #
    # THE LETTER IS NO LONGER OPTIONAL TO BUILD. It used to be skipped here on the grounds that
    # nothing served it; now it is page 1 of the .docx this route returns, so skipping it would
    # hand back a historic document with its first page missing and no sign of it. That does
    # widen the blast radius exactly as the old comment warned — a letter template Kyle has since
    # regenerated can raise before the xlsx and docx are cached (see _generate) and 500 the whole
    # revision download — and it is the right trade: a refusal is reportable, a silently
    # incomplete contract is not.
    out = _documents_out(_render_documents(payload, request, want_estimate=True))
    if stored is None:
        return out
    # The sent files replace the rebuilt ones. The PDF is memoised on the entry, so the PDF link
    # hands back the stored bytes and never re-renders them.
    old = _FILE_CACHE.get(out.docx_download_url.rsplit("/", 1)[-1]) or {}
    tok = _cache_file(stored["docx"],
                      old.get("filename") or "proposal.docx",
                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    _FILE_CACHE[tok]["_pdf"] = stored["pdf"]
    return out.model_copy(update={"docx_download_url": f"/api/file/{tok}",
                                  "pdf_download_url": f"/api/file/{tok}/pdf"})


@app.get("/api/portal/pipeline")
def api_portal_pipeline() -> Dict[str, Any]:
    """Both project boards (Direct Projects and General Contractor): the portal's pipeline, stamped
    with OUR test flag and with each project's audience, which decides the board it is drawn on.

    The portal has no notion of a test project: `is_test` lives in this app's `drafts` blob,
    filed by hand on the Proposals Database. The board grew an Active / Test split on
    2026-08-10 and the two pages have to agree about which projects are somebody's scratch
    work, so the flag is looked up here rather than guessed in the browser from the name.

    The ids line up: a portal row's `proposal_id` IS the draft id, the same identity
    `_deposit_requested` relies on above.

    ONE list read for the whole board (and normally off the 60s summary cache), never a query
    per row. Best-effort in both directions:

      * an unreadable drafts list must not take the board down, it degrades to the name
        heuristic in the browser, which is what a legacy project gets anyway;
      * a proposal we cannot find is left ALONE rather than stamped False. Absent means
        "nobody has said" and keeps that heuristic in charge; writing False would claim every
        row we failed to look up had been confirmed a real bid.
    """
    rows, portal_status = _pipeline_snapshot()
    data: Dict[str, Any] = {}
    summaries: List[Dict[str, Any]] = []
    try:
        summaries = drafts.list_drafts()
    except Exception as exc:  # noqa: BLE001 (the board matters more than the split)
        log.warning("pipeline test flags unavailable: %s", exc)
    flags = {s["id"]: s.get("is_test") for s in summaries}   # tri-state: True / False / None
    # The bid, for a proposal the customer HAS. The portal row carries `approved_total`, which is
    # null until somebody approves, so a sent-but-not-yet-approved card had no money on it at all —
    # the other half of Kyle's "why not all containers have the dollar amount?" and of Hanz's "every
    # project should show the basebid total lump sum". Fixing _bid_total (2026-08-19) only reached
    # the synthesised not-sent rows; a browser walk on staging found these two still blank.
    #
    # Sent as `bid_total`, NOT as approved_total, and that distinction is the whole point:
    # cardTotal() prefers the approved figure because it is what the customer was actually given,
    # and falls back to this one. Writing the draft's working number into `approved_total` would put
    # the word "approved" on a bid nobody has agreed to — and would overwrite the real approved
    # figure on the rows that have one.
    totals = {s["id"]: s.get("total") for s in summaries}
    # The by-hand Won mark, for a proposal the customer HAS. Same shape of problem as the bid above:
    # it lives on OUR draft blob (see drafts.set_won — there is no portal column for it and adding
    # one would mean DDL on a CHECK-constrained status), so a SENT project's row arrives without it
    # and isWon would answer "no" about a job somebody marked won on the phone this morning.
    #
    # And this is the half that matters most: Hanz's case is a verbal yes, which almost always
    # lands on a project that HAS been sent. Carrying it only onto the synthesised not-sent rows
    # would ship the feature to the column it is least needed in.
    wons = {s["id"]: s.get("won_at") for s in summaries}
    # The hand-off, carried for the same reason and with more riding on it. The won mark decides a
    # COLUMN; this one decides a TAB, so a sent project whose stamp never reached the row would keep
    # appearing on the Active board after somebody had already handed it to operations, and the
    # sales meeting would keep discussing a job nobody there still owns.
    hands = {s["id"]: s.get("handed_off_at") for s in summaries}
    # Direct or GC — which of the two boards this card belongs on. Hanz, 2026-09-29: "we actually
    # have two pipelines now". The portal row has no such column; the choice is the New Project
    # form's radio, saved on OUR draft, so a SENT project would reach the board without it and sit
    # on Direct for ever. Stamped whenever the draft is known, INCLUDING a None — unlike the won and
    # hand-off marks below, None here is the draft's own answer ("never chose"), and the rule reads
    # it as Direct, which is where that project has always been. A row the drafts list has never
    # heard of is left without the key; the board reads that as Direct too.
    audiences = {s["id"]: s.get("audience") for s in summaries}
    # The star (drafts.set_starred), carried for the reason the won mark is: it lives on OUR draft,
    # so a sent project's row arrives without it, and a starred sent card would not rise to the top
    # of its column. Written whenever the draft is known, None included: on a portal outage these
    # rows are the CACHE's own objects (_pipeline_snapshot "stale"), and a star stamped on one by an
    # earlier read would otherwise survive the star being taken off.
    stars = {s["id"]: s.get("starred_at") for s in summaries}
    for row in rows:
        pid = row.get("proposal_id")
        if pid in flags:
            row["is_test"] = flags[pid]
        if pid in audiences:
            row["audience"] = audiences[pid]
        # Never clobber a figure the portal already has, and never write a null over nothing.
        if row.get("bid_total") is None and totals.get(pid) is not None:
            row["bid_total"] = totals[pid]
        # Only when there IS a mark: a null `won_at` on every sent row would be a value where the
        # honest answer is "no such field", and isWon reads the stamp's truthiness either way.
        if wons.get(pid):
            row["won_at"] = wons[pid]
        if hands.get(pid):
            row["handed_off_at"] = hands[pid]
        if pid in stars:
            row["starred_at"] = stars[pid]
    if portal_status == "offline":
        # Only with a cold cache. With a warm one the real rows are right there, and inventing
        # a second card for a project already on the board would double it.
        rows = rows + _sent_unknown_rows(summaries, rows)
    groups = _scope_groups(summaries)
    data["proposals"] = rows + _not_sent_rows(summaries, rows,
                                              scope_pending=_scope_pending(groups, rows))
    _stamp_scopes(data["proposals"], summaries, groups)
    # The board each card is on, in the server's own words — pipelines.pipeline_of over the audience
    # just stamped, for every row including the synthesised ones and the ones with no draft behind
    # them. portal.js derives the same answer from `audience` with crm-core's pipelineOf, the same
    # rule in JavaScript; test_gc_pipeline.py feeds this payload to that function and holds the two
    # equal card for card. Any other reader of this payload (notifications.js is one) can take the
    # answer from here rather than re-deriving it.
    for row in data["proposals"]:
        row["pipeline"] = pipelines.pipeline_of(row.get("audience"))
    # What the browser needs to say WHY the board looks the way it does. "live" is the normal
    # answer; the banner only appears for the other two. fetched_at is the cache's stamp, so on
    # "offline" it is null — there is nothing to date.
    data["portal_status"] = portal_status
    data["portal_fetched_at"] = _PIPELINE_CACHE["fetched_at"]
    return data


def _scope_groups(summaries: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """{group id: the summaries of its scopes, oldest first}, from the drafts list alone.

    THE DRAFTS DECIDE WHO IS IN A GROUP, as they do for the portal's combined email: a scope taken
    out of its group keeps a stale scope_group on its portal row, and is an ordinary proposal again.
    Who counts is drafts.live_scope_members, the ONE rule the label checks and the portal use too:
    not archived, and never a Test scope in a real project (or the reverse). The rule lives in
    project_facts.scope_groups so the bell's Project key (#967) groups exactly as the board does."""
    return project_facts.scope_groups(summaries)


def _scope_pending(groups: Dict[str, List[Dict[str, Any]]],
                   sent: List[Dict[str, Any]]) -> set:
    """The scopes that belong on the board although nothing has built their files yet.

    A project's scopes are one project, so once ANY of them is on the board (files built, or sent)
    every other scope is drawn beside it, as "files not built yet", rather than vanishing because
    its own Generate has not run. That is a freshly split scope's case by construction: the split
    clears the old combined files (drafts.SPLIT_CLEARS). A group none of whose scopes has reached
    the board stays off it, like any project nobody has generated."""
    have = {r.get("proposal_id") for r in sent}
    out: set = set()
    for members in groups.values():
        # A split does not take a project off the board: a scope whose files the split cleared
        # (`split_had_files`) still counts as on it, so a "Created but not sent" bid that is split
        # stays in that column as its scopes, each "files not built yet", instead of vanishing until
        # somebody re-generates one.
        if any(s.get("has_files") or s.get("split_had_files") or s["id"] in have
               for s in members):
            out.update(s["id"] for s in members if not s.get("has_files") and s["id"] not in have)
    return out


def _stamp_scopes(rows: List[Dict[str, Any]], summaries: List[Dict[str, Any]],
                  groups: Dict[str, List[Dict[str, Any]]]) -> None:
    """Put each card's place in its project on the card: `scope_group`, `scope_label`,
    `scope_index` (1-based, by when the scope was made), `scope_count` and `scope_members`
    ([{id, label, on_board}], every scope of the group in that order). IN PLACE.

    From the drafts, which decide membership (see _scope_groups). A sent row whose draft says it is in
    no group has its portal copy's stale `scope_group` cleared; a row whose draft is unknown here is
    left exactly as the portal sent it. An ungrouped project gains no key.

    Each member also says whether the customer already has it (`sent`: a real portal row, so a
    project sent BEFORE it gained scopes is a sent member, never "publish it first"), and each row
    gets `scope_send` (_scope_send_view), the project's one email as the portal reports it."""
    on_board = {r.get("proposal_id") for r in rows}
    by_id = {s["id"]: s for s in summaries}
    portal_rows = {r.get("proposal_id"): r for r in rows if not r.get("not_sent")}
    views = {gid: _scope_send_view(members, portal_rows) for gid, members in groups.items()}
    for row in rows:
        s = by_id.get(row.get("proposal_id"))
        if s is None:
            continue
        gid = s.get("scope_group_id")
        members = groups.get(gid) if gid else None
        # The live-member rule judges THIS row too: an archived scope, or a Test scope in a real
        # project, is in no group, never "Scope 0 of N" beside the members that count.
        if members and not any(m["id"] == s["id"] for m in members):
            members = None
        if not members:
            if row.get("scope_group"):
                row["scope_group"] = None
                row["scope_label"] = None
                row["scope_send_pending"] = False
            continue
        row["scope_group"] = gid
        row["scope_label"] = s.get("scope_label")
        row["scope_count"] = len(members)
        row["scope_index"] = next((i + 1 for i, m in enumerate(members) if m["id"] == s["id"]), 0)
        view = views.get(gid)
        pending = set(view["pending"]) if view else set()
        row["scope_members"] = [{"id": m["id"], "label": m.get("scope_label") or "",
                                 # A proposal made from another member's base bid (Create
                                 # Multiple Proposals): the drawer opens it on its proposal page.
                                 "proposal_of": m.get("proposal_of") or None,
                                 # An Estimating Tool v2 estimate (polish_estimate.version 2): the
                                 # drawer's project-workbook button builds a v2 group's workbook
                                 # (/api/scope-group/{gid}/workbook), and sends a v1 group to its
                                 # home's Files page, whose .xlsx already has every tab.
                                 "v2": bool(m.get("polish_beta")),
                                 "on_board": m["id"] in on_board,
                                 "sent": m["id"] in portal_rows,
                                 "pending": m["id"] in pending} for m in members]
        if view is not None:
            # A scope whose last send lost its result carries its own chip: it is neither waiting
            # for its first email nor known to have gone out (findings 9 and 16).
            lost = s["id"] in (view.get("unknown") or [])
            row["scope_send"] = dict(view, mine=s["id"] in pending or lost,
                                     chip="Email result lost" if lost else view["chip"])


def _scope_send_view(members: List[Dict[str, Any]],
                     portal_rows: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """THE PROJECT'S ONE EMAIL, AS THE PORTAL REPORTS IT: what the card's chip and the drawer's button
    say. From the portal's `scope_send_state` on the members' rows ({announced, pending_scope_ids,
    not_included, unknown_scope_ids, kinds, first, inflight_scope_ids}); `announced` in the answer
    is the GROUP's "emailed before" (the portal's `first` is false); None when no member row carries one, which is an older portal (the card and the
    drawer then fall back to its `scope_send_pending`, and the send itself is refused as
    portal_not_ready).

    `pending` are the live members the portal has not emailed at their current version: a scope
    added or revised after the first email is emailable again (findings 1-3, 7, 11, 14). Which of
    them is NEW and which REVISED is the portal's own answer, `kinds` ({proposal_id: "new" |
    "revised"}, finding 22): the board rows carry no last_sent_at to guess it from. A portal that
    does not report `kinds` gets a button that counts the scopes without naming them ("Email again:
    2 scopes"), never one that calls a revision new. `label` is the button's words, None when there
    is nothing to email.

    `unknown` are the members whose last send LOST ITS RESULT (the portal's `unknown_scope_ids`,
    findings 9 and 16): the emails may or may not have gone out. The portal never re-sends them on
    its own and never counts them as pending, so without this the drawer said "the customer has
    every scope" and nobody could send them again. `unknown_text` says so, and the drawer offers a
    separate, explicit "send them again" (the send's `resend_unknown`).

    `inflight` are the members whose send is IN FLIGHT (the portal's `inflight_scope_ids`, round
    3): claimed by a send whose result has not been recorded yet. Neither pending nor lost, so the
    drawer says an email for them is on its way instead of "the customer has every scope"."""
    states = [portal_rows[m["id"]].get("scope_send_state") for m in members
              if m["id"] in portal_rows]
    states = [st for st in states if isinstance(st, dict)]
    if not states:
        return None
    ids = [m["id"] for m in members]
    want: set = set()
    left_out: set = set()
    lost: set = set()
    flying: set = set()
    kinds: Dict[str, str] = {}
    told_kinds = False
    for st in states:
        want.update(x for x in (st.get("pending_scope_ids") or []) if isinstance(x, str))
        left_out.update(x for x in (st.get("not_included") or []) if isinstance(x, str))
        lost.update(x for x in (st.get("unknown_scope_ids") or []) if isinstance(x, str))
        flying.update(x for x in (st.get("inflight_scope_ids") or []) if isinstance(x, str))
        if isinstance(st.get("kinds"), dict):
            told_kinds = True
            kinds.update({str(k): str(v) for k, v in st["kinds"].items()})
    # EMAILED BEFORE is a GROUP fact (round 3). The portal's `announced` is per row: whether THAT
    # scope's current revision reached the customer, so every pending row says false, and a project
    # whose every scope was revised looked never emailed ("Send every scope in one email"). The
    # portal's `first` is the planner's own answer: true only while nothing of the project has ever
    # been announced. An older portal without it: any announced row, or any scope it calls revised
    # (a revision is only ever of something the customer already had).
    firsts = [st["first"] for st in states if isinstance(st.get("first"), bool)]
    if firsts:
        announced = any(f is False for f in firsts)
    else:
        announced = (any(bool(st.get("announced")) for st in states)
                     or any(v == "revised" for v in kinds.values()))
    pending = [i for i in ids if i in want]
    unknown = [i for i in ids if i in lost and i not in want]
    inflight = [i for i in ids if i in flying and i not in want and i not in lost]
    revised = [i for i in pending if kinds.get(i) == "revised"]
    new = [i for i in pending if i not in revised]
    if not pending:
        label = None
    elif not announced:
        label = "Send every scope in one email"
    elif not told_kinds:
        label = "Email again: %d scope%s" % (len(pending), "" if len(pending) == 1 else "s")
    else:
        parts = (["%d new" % len(new)] if new else []) + (["%d revised" % len(revised)] if revised else [])
        label = "Email again: " + ", ".join(parts)
    return {"announced": announced, "pending": pending,
            "new": len(new) if told_kinds else None,
            "revised": len(revised) if told_kinds else None,
            "not_included": [i for i in ids if i in left_out], "label": label,
            "chip": (None if not pending else ("Email not sent" if not announced else label)),
            "unknown": unknown,
            "inflight": inflight,
            "unknown_text": ("The result of the last send was lost. Check the thread, then send "
                             "again." if unknown else None)}


def _not_sent_rows(summaries: List[Dict[str, Any]],
                   sent: List[Dict[str, Any]],
                   scope_pending: Optional[set] = None) -> List[Dict[str, Any]]:
    """Synthesise the board's first column: finished paperwork nobody has sent yet.

    Hanz, 2026-08-11: "Under the Active Proposals we need to create a new category before
    sent 'Created but not Sent'." A bid that's been priced and generated but never published
    was invisible on this board — it existed only as a row on the Proposals Database, which
    is a filing cabinet, not a pipeline. That's exactly the bid worth chasing.

    Qualifying is deliberately narrow: Generate has run (`has_files`) AND the portal has no
    row for the id. A started-and-abandoned intake form is not a proposal, and the portal's
    own row always wins — once a project is sent it has real dates and belongs downstream.

    The rows are SHAPED like portal rows so nothing downstream has to know they're different:
    `not_sent` is the only new field, and `stage()` reads it before every portal state
    precisely because a synthesised row has none of them. `drafted_at` dates the card and
    `last_activity_at` sorts it, both off the draft's own updated_at, so these sort against
    real proposals by when someone last touched them rather than piling up dateless.
    """
    have = {r.get("proposal_id") for r in sent}
    pending = scope_pending or set()
    out: List[Dict[str, Any]] = []
    for s in summaries:
        if s["id"] in have or s.get("archived"):
            continue
        # A scope of a project already on the board is drawn even before its files are built
        # (_scope_pending), and says so (`files_pending`) instead of claiming paperwork exists.
        # So is a COPY of a project (drafts.copy_project), from the moment it is made. Hanz,
        # 2026-10-29: "When we copy a project, the copied project should live under Created but not
        # sent." A copy has no files (they were the original's), so it says "files not built yet".
        files_pending = not s.get("has_files") and (s["id"] in pending or bool(s.get("copied_from")))
        if not s.get("has_files") and not files_pending:
            continue
        out.append({
            "proposal_id": s["id"],
            "not_sent": True,
            "project_name": s.get("project_name"),
            "customer_email": s.get("contact_email") or "",
            "is_test": s.get("is_test"),
            "assigned_estimator": s.get("assigned_estimator"),
            # estimatorOf falls back to this, which reads right here: with nobody assigned,
            # the person who priced it is the person to ask about it. project_facts holds the
            # order (assigned, creator, publisher); an unsent Project has no publisher yet.
            "estimator_email": project_facts.fallback_estimator(s.get("owner_email")) or None,
            "drafted_at": s.get("updated_at"),
            "last_activity_at": s.get("updated_at"),
            # NOT approved_total: nobody has approved this. cardTotal() reads both.
            "bid_total": s.get("total"),
            "work_type": s.get("work_type"),
            # Direct or GC: which board the card is on. Unconditional, like the fields around it —
            # this row is ours from nothing, so None is the draft's whole answer (and reads Direct).
            "audience": s.get("audience"),
            # Marked won by hand — see drafts.set_won. Carried the same way `bid_total` is, and
            # unconditionally for the same reason: this row is SYNTHESISED, so a null here is the
            # complete truth about the project rather than a key invented over a portal field.
            # isWon reads the stamp's truthiness, so None simply means nobody has said so.
            "won_at": s.get("won_at"),
            # Handed to operations by hand — see drafts.set_handed_off. Unconditional for the same
            # reason as won_at directly above: this row is ours from nothing, so None here is the
            # whole truth rather than a key invented over a portal field. Unsent AND handed off is a
            # rare pair but a real one: a job won on the phone, priced, and passed straight to
            # operations without the customer ever being sent the paperwork.
            "handed_off_at": s.get("handed_off_at"),
            # Starred (drafts.set_starred): the card sits at the top of its column. Unconditional,
            # for the reason won_at gives.
            "starred_at": s.get("starred_at"),
        })
        if files_pending:
            out[-1]["files_pending"] = True
        # Dead before it was ever sent. Hanz, 2026-08-19: "Allow to mark a proposal as lost tho in
        # the Created not sent category" — the commonest dead bid there is, priced and generated
        # and then the GC went elsewhere before we sent it.
        #
        # Shaped as the portal's OWN closed-lost state rather than a new field, which is the same
        # discipline as `not_sent` being the only thing new about these rows: isLost() reads
        # proposal_status and lostReason() reads followup_state.closed_lost_reason, so the board,
        # the Lost tab's reason columns, the chip and the counts all work with nothing added. And
        # stage() checks isLost BEFORE not_sent, so the card leaves the Created column on its own.
        if s.get("closed_lost_reason"):
            out[-1]["proposal_status"] = "closed_lost"
            # closed_at as well as the reason: stageTs() looks for it first and falls back to last
            # activity, so without it the Lost tab would date the bid by whenever somebody last
            # touched the estimate rather than by the day it was closed.
            out[-1]["followup_state"] = {"closed_lost_reason": s["closed_lost_reason"],
                                         "closed_at": s.get("closed_lost_at"),
                                         # The sentence somebody had to write. Carried so the
                                         # DRAWER can show it: requiring a comment and then never
                                         # printing it would cost the estimator a sentence and give
                                         # the next reader nothing. The card never draws it (224px,
                                         # and this is a paragraph); the sent half of the feature
                                         # shows its copy in the customer thread instead.
                                         "closed_lost_note": s.get("closed_lost_note")}
        # ON HOLD, which is the opposite instruction to the branch above. Hanz, 2026-08-20: two of
        # the eight answers on Kyle's close-out list pause a bid instead of killing it, and the card
        # STAYS on the Active board. So this writes no proposal_status: stage() still reads
        # `not_sent` and still returns "Created but not sent", and the only visible change is the
        # "Paused to ..." chip, which chipsHtml already draws off followup_state.paused_until.
        #
        # `elif`, because a bid that was held and then genuinely lost must read as lost — the same
        # isLost-wins ordering every other reader uses — and because these two branches write the
        # SAME key. An `if` here would let the hold overwrite the closed-lost state and put a dead
        # bid back on the live board with no reason column to file it under.
        elif s.get("on_hold_reason"):
            out[-1]["followup_state"] = {"paused_until": s.get("on_hold_until"),
                                         "on_hold_reason": s["on_hold_reason"],
                                         "on_hold_note": s.get("on_hold_note")}
    return out


def _sent_unknown_rows(summaries: List[Dict[str, Any]],
                       sent: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The other half of a cold-start outage: bids we KNOW went out, and nothing more.

    Only ever called when `portal_status == "offline"` — no live rows and nothing cached, so the
    board is being rebuilt from this app's own drafts alone. Without these rows, `_not_sent_rows`
    below would sweep up every generated project (its `have` set is the portal's rows, and there
    are none) and file six months of sent work under "Created but not sent". That is not a blank
    board, it is a WRONG board, which is worse — a rep would start re-sending proposals customers
    already have.

    `sent_revision` is the local answer to the one question the portal is not here to answer.
    `create_revision` runs on publish and is deleted again if the send fails (see api_publish), so
    a project with a revision is a project the customer was given something. `has_files` is NOT
    that question — it only means Generate has run, which is exactly why `_not_sent_rows` exists.

    And that is where this stops. We know it left the door; we cannot know whether it was opened,
    approved, or paid, so NOTHING sets `proposal_status` except a lost mark somebody typed here.
    `stage()` falls back to "Sent" with none of the portal fields present, which is the honest
    bucket. Inventing "viewed" to make the board look complete would be a lie with a timestamp on
    it. `portal_unknown` is the only new field — the same discipline `not_sent` follows — so the
    card can wear a muted "status unknown" chip and nobody mistakes it for a confirmed step.

    On the full-blob fallback in `_build_summaries` there is no `sent_revision` at all, so this
    returns nothing and the board degrades to exactly what it did before this function existed.
    A missing field must not invent a send.
    """
    have = {r.get("proposal_id") for r in sent}
    out: List[Dict[str, Any]] = []
    for s in summaries:
        if s["id"] in have or s.get("archived"):
            continue
        if not s.get("has_files") or int(s.get("sent_revision") or 0) <= 0:
            continue
        out.append({
            "proposal_id": s["id"],
            # NOT `not_sent`: this one was. The board reads it to draw the unknown-status chip.
            "portal_unknown": True,
            "project_name": s.get("project_name"),
            "customer_email": s.get("contact_email") or "",
            "is_test": s.get("is_test"),
            "assigned_estimator": s.get("assigned_estimator"),
            # Same fallback as the not-sent rows: with nobody assigned, the person who priced it
            # is the person to ask about it.
            "estimator_email": project_facts.fallback_estimator(s.get("owner_email")) or None,
            # No `drafted_at` — that dates the "Created but not sent" column and would be a claim
            # about a bid that HAS been sent. `last_activity_at` only sorts the card, so these
            # land among real proposals by when somebody last touched them instead of piling up
            # dateless at the bottom of whatever column they fall into.
            "last_activity_at": s.get("updated_at"),
            # NOT approved_total: nobody can tell us anybody approved this. cardTotal() reads both.
            "bid_total": s.get("total"),
            "work_type": s.get("work_type"),
            # Direct or GC. Ours, so it survives the outage — without it every GC project would move
            # onto the Direct board for as long as the portal was down.
            "audience": s.get("audience"),
            # Marked won by hand — see drafts.set_won. Ours, so it survives the outage; carried
            # unconditionally because a null here is the complete truth rather than a key invented
            # over a portal field, and isWon reads the stamp's truthiness.
            "won_at": s.get("won_at"),
            # Starred — ours too, so a starred card stays on top through the outage.
            "starred_at": s.get("starred_at"),
        })
        # The one status we can still state, because somebody in this app typed it. Shaped as the
        # portal's own closed_lost state for the same reason `_not_sent_rows` does it: isLost()
        # reads proposal_status and lostReason() reads followup_state.closed_lost_reason, so the
        # Lost tab, its reason columns, the chip and the counts all keep working with nothing new.
        if s.get("closed_lost_reason"):
            out[-1]["proposal_status"] = "closed_lost"
            out[-1]["followup_state"] = {"closed_lost_reason": s["closed_lost_reason"],
                                         "closed_at": s.get("closed_lost_at"),
                                         "closed_lost_note": s.get("closed_lost_note")}
        # Paused, not dead — Kyle's close-out list has two answers that keep the card on the live
        # board. Writes no proposal_status, so the card still stages as "Sent" with a
        # "Paused to ..." chip. `elif` for the same reason the sibling uses one: both branches
        # write followup_state, and a hold must never overwrite a closed-lost mark.
        elif s.get("on_hold_reason"):
            out[-1]["followup_state"] = {"paused_until": s.get("on_hold_until"),
                                         "on_hold_reason": s["on_hold_reason"],
                                         "on_hold_note": s.get("on_hold_note")}
    return out


@app.get("/api/portal/followups")
def api_portal_followups() -> Dict[str, Any]:
    """The Follow-ups page: every proposal ever sent, with where its chase stands.

    Server-side rather than shaped in the browser, because the ranking and the "why it's
    here" sentence come from `digest_worker` — the same code that writes the 6 AM email.
    Computing them twice, in two languages, is how a page ends up disagreeing with the
    email it is supposed to explain.

    Deliberately uses the TEMPLATED reason, not the Claude one: this endpoint is hit on
    every page load and a poll, and an AI call per row per refresh would be absurd. The
    written-out sentence stays in the digest, where it is worth the spend.

    Same portal-outage guard as api_portal_pipeline, and off the SAME cache — a portal blip
    degrades the board and this page identically, because they're reading the same upstream
    call. Unlike the board there is nothing here to rebuild offline: this page is entirely
    ABOUT portal-side send/view history, so a cold cache is an honest empty list rather than
    a synthesised one. Serving "stale" is the real win — a rep mid-review keeps their list
    instead of it vanishing under them."""
    rows, portal_status = _pipeline_snapshot()
    # Same stamp as api_portal_pipeline: the portal has no notion of a test project, `is_test`
    # lives in this app's `drafts` blob. Without it the Follow-ups page has no way to keep a
    # scratch project out of In play / Paused / Approved / Closed lost / All.
    try:
        summaries = drafts.list_drafts()
        flags = {s["id"]: s.get("is_test") for s in summaries}
        for row in rows:
            pid = row.get("proposal_id")
            if pid in flags:
                row["is_test"] = flags[pid]
    except Exception as exc:  # noqa: BLE001 (the follow-up list matters more than the split)
        log.warning("followups test flags unavailable: %s", exc)
    now = digest_worker.now_utc()
    out = []
    for p in rows:
        score, facts = digest_worker.score(p, now)
        item = dict(p)
        item["followup_score"] = score
        item["followup_facts"] = facts
        # Why it is worth a call, in one line. `eligible` is the digest's own filter, so
        # a paused or already-chased proposal reads as such instead of being nagged about.
        item["eligible"] = digest_worker.eligible(p, now)
        item["reason"] = (digest_worker.fallback_reason(
            {"unread": p.get("unread") or 0, "facts": facts}) if item["eligible"] else "")
        out.append(item)
    # Actionable first, THEN worst-first within that.
    #
    # Sorting on the score alone looked right and was wrong, which only showed up against
    # real data: `score()` exists for the digest, which filters by `eligible()` before
    # ranking ever matters, so it happily awards age and silence points to a proposal that
    # was approved months ago. On staging that put four approved jobs — scoring 100, 94, 90
    # and 87, none of them actionable — above the two live ones a human could actually ring.
    # A column headed "needs attention" has to lead with what needs attention.
    out.sort(key=lambda x: (not x["eligible"], -x["followup_score"],
                            (x.get("project_name") or "").lower()))
    return {"ok": True, "proposals": out,
            "portal_status": portal_status,
            "portal_fetched_at": _PIPELINE_CACHE["fetched_at"]}


@app.get("/api/portal/proposal/{proposal_id}")
def api_portal_proposal(proposal_id: str) -> Dict[str, Any]:
    return _portal(f"/api/admin/proposal/{_safe_id(proposal_id)}", "GET")


# ── follow-up cadence settings ────────────────────────────────────────────────
# The portal owns the storage (it owns portal_*), so these are proxies. Any signed-in user may
# edit, which is Hanz's call: the sign-in on THIS side is the gate, and the portal only ever sees
# the service token.
@app.get("/api/followup-settings")
def api_followup_settings() -> Dict[str, Any]:
    return _portal("/api/admin/settings/followups", "GET")


@app.put("/api/followup-settings")
async def api_save_followup_settings(request: Request) -> JSONResponse:
    body = await request.json()
    payload = dict(body or {})
    # Stamp who changed it. These settings send email to CUSTOMERS, so "who and when" has to be
    # answerable later, and the browser must not be the thing that decides whose name goes on it.
    payload["by"] = _user_email(request)
    # PASSED THROUGH, refusal and all (2026-10-28). The portal refuses a day outside 1 to 90 with
    # 400 {ok: false, error: <sentence>, field}, and the page shows that sentence under the box
    # `field` names. `_portal` would raise it as a bare {"detail": sentence} and lose the field.
    return _portal_pass("/api/admin/settings/followups", "PUT", payload)


@app.post("/api/followup-settings/preview")
async def api_preview_followup_settings(request: Request) -> Dict[str, Any]:
    body = await request.json()
    return _portal("/api/admin/settings/followups/preview", "POST", body or {})


@app.post("/api/portal/proposal/{proposal_id}/reply")
async def api_portal_reply(proposal_id: str, request: Request) -> Dict[str, Any]:
    proposal_id = _safe_id(proposal_id)
    body = await request.json()
    return _portal(f"/api/admin/proposal/{proposal_id}/reply", "POST",
                   {"body": (body or {}).get("body") or "", "by": _user_email(request),
                    # Passed through UNVALIDATED on purpose: the portal owns these files and
                    # rebuilds every field of every record in uploads.sanitize before storing it.
                    # A second, weaker copy of that rule here is how the two drift apart.
                    "attachments": (body or {}).get("attachments") or []})


@app.post("/api/portal/proposal/{proposal_id}/upload")
async def api_portal_upload(proposal_id: str, request: Request) -> Response:
    """Hand one file straight through to the portal, bytes untouched.

    The portal owns attachments — it owns the thread they hang off, the volume they live on and
    the access rule that serves them back. This route exists only because the staff browser is on
    a different origin and holds no portal admin token.
    """
    proposal_id = _safe_id(proposal_id)
    blob = await request.body()
    name = request.query_params.get("name") or "attachment"
    ctype = request.headers.get("content-type") or "application/octet-stream"
    return await _portal_raw(
        f"/api/admin/proposal/{proposal_id}/upload?name={quote(str(name))}",
        "POST", blob, ctype)


@app.get("/api/portal/proposal/{proposal_id}/file/{file_id}")
async def api_portal_file(proposal_id: str, file_id: str, request: Request) -> Response:
    """The attachment itself, streamed back through this origin.

    Linking the drawer straight at the portal would not work: the customer routes need a customer
    session and the admin routes need the service token, which cannot be put in an <img src>.
    """
    proposal_id = _safe_id(proposal_id)
    return await _portal_raw(
        f"/api/admin/proposal/{proposal_id}/file/{_safe_id(file_id)}", "GET", b"", "")


@app.post("/api/portal/proposal/{proposal_id}/deposit-request")
async def api_portal_deposit_request(proposal_id: str, request: Request) -> Dict[str, Any]:
    """Staff-triggered: push a deposit request into the customer chat + email.
    Optional {amount} override; otherwise the portal uses its 25% auto-calc."""
    proposal_id = _safe_id(proposal_id)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — empty/malformed body is fine (amount optional)
        body = {}
    payload: Dict[str, Any] = {"by": _user_email(request)}
    if isinstance(body, dict) and body.get("amount") is not None:
        payload["amount"] = body["amount"]
    # Whatever staff edited on the review form, forwarded verbatim — the portal
    # layers it over the derived invoice fields so the document says what they saw.
    if isinstance(body, dict) and isinstance(body.get("invoice"), dict):
        payload["invoice"] = body["invoice"]
    return _portal(f"/api/admin/proposal/{proposal_id}/deposit-request", "POST", payload)


@app.get("/api/dropbox/folders")
def api_dropbox_folders() -> Dict[str, Any]:
    """The Estimating destinations + Commercial owner sub-folders, read live from
    Dropbox so adding or deleting a folder there shows up without a deploy.

    Falls back to the built-in constants when Dropbox is unreachable — step 5 must
    never dead-end on a bad minute."""
    try:
        data = dropbox_client.list_estimating_folders()
        if data.get("destinations"):
            return {"ok": True, "live": True, **data}
    except Exception as exc:  # noqa: BLE001
        log.warning("dropbox folder listing failed, using fallback: %s", exc)
    return {
        "ok": True, "live": False,
        "destinations": [{"key": k, "label": dropbox_client.DESTINATION_LABELS.get(k, k),
                          "path": p}
                         for k, p in dropbox_client.ESTIMATING_DESTINATIONS.items()],
        "commercial_key": "commercial",
        "owners": [{"key": k, "label": v.lstrip("*"), "folder": v}
                   for k, v in dropbox_client.COMMERCIAL_OWNER_SUBFOLDERS.items()],
    }


@app.post("/api/portal/proposal/{proposal_id}/invoice-preview")
async def api_portal_invoice_preview(proposal_id: str, request: Request) -> Response:
    """Render the deposit invoice from the staff review form WITHOUT sending it.
    Same fields, same renderer as the real thing, so what staff approve on screen
    is exactly what the customer receives. Nothing is written or emailed."""
    proposal_id = _safe_id(proposal_id)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    inv = body.get("invoice") if isinstance(body, dict) else None
    payload: Dict[str, Any] = dict(inv) if isinstance(inv, dict) else {}
    amount = (body or {}).get("amount")
    if amount is not None:
        payload.setdefault("deposit_amount", amount)
        payload.setdefault("total_due", amount)
    # Fill the gaps the form doesn't collect (contract value, %) from the portal.
    try:
        detail = _portal(f"/api/admin/proposal/{proposal_id}")
        p = (detail or {}).get("proposal") or {}
        payload.setdefault("contract_value", p.get("approved_total"))
        payload.setdefault("job_name", p.get("project_name") or "")
        payload.setdefault("customer_name", p.get("customer_name") or p.get("customer_email") or "")
    except Exception as exc:  # noqa: BLE001 — a preview must still render
        log.info("invoice preview: portal lookup failed for %s: %s", proposal_id, exc)

    template = proposal_writer.TEMPLATES_ROOT / invoice_writer.TEMPLATE_NAME
    if not template.is_file():
        raise HTTPException(500, f"{invoice_writer.TEMPLATE_NAME} is missing from templates/.")
    try:
        with _PDF_RENDER_SEM:
            pdf = invoice_writer.build_invoice_pdf(payload, template)
    except Exception as exc:  # noqa: BLE001
        log.exception("Invoice preview render failed")
        raise HTTPException(500, "Failed to render the invoice preview.") from exc
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="invoice-preview.pdf"'})


@app.post("/api/portal/proposal/{proposal_id}/deposit-received")
def api_portal_deposit_received(proposal_id: str, request: Request) -> Dict[str, Any]:
    # `by` names who marked it, for the portal's staff-event outbox (#974: the bell's line says so).
    return _portal(f"/api/admin/proposal/{_safe_id(proposal_id)}/deposit-received", "POST",
                   {"by": _user_email(request)})


@app.post("/api/portal/deposit/{deposit_id}/reveal")
def api_portal_deposit_reveal(deposit_id: str, request: Request, response: Response) -> Dict[str, Any]:
    """The drawer's Show button for a bank number (bank_crypto.py, portal repo, 2026-09-29). The
    drawer's own /api/portal/proposal/{id} no longer carries routing_number/account_number at all
    — this is the only route that can still get them, one deposit at a time, and it exists so that
    can happen without the numbers sitting in the drawer's JSON on every load.

    Gated the same way every other private tab route is: nav_access.py denies this prefix to a role
    denied /portal.html (see TABS entry there), and _auth_gate above already refused an unsigned-in
    caller before this function runs — so `_user_email` is trusted rather than re-checked. The
    portal's own endpoint requires SERVICE_TOKEN (carried by `_portal`) AND a staff_email in the
    body; it is the acting user's email that goes in that field, never one the caller supplies, so
    a member cannot claim to be somebody else's reveal in the audit log on the other side.

    ONLY THE ADMIN AND "See full bank numbers" (#981). The 2026-12-14 privacy check found every
    signed-in account could reveal, and the only record of who looked was a log line each deploy
    throws away. Now _require_grant decides (the admin, or a person given special_permissions.
    BANK_NUMBERS on the Special permissions card), and EVERY attempt writes one row to the events
    table, the History feed: who, when, which deposit, allowed or refused. Never a digit.

    The allowed row is written FIRST and STRICTLY: a look that cannot be recorded does not happen,
    so a failed write keeps the numbers hidden (503) and the portal is never asked. The refused row
    is best-effort, because the refusal stands whether or not it is written. Because the allowed row
    goes in before the portal answers, a portal failure adds a best-effort bank_numbers_failed row
    after it, so History reads that attempt as one that showed nothing.

    `Cache-Control: no-store` because this response carries the plaintext numbers — the drawer
    fetches it fresh on every click, never from the browser's HTTP cache."""
    response.headers["Cache-Control"] = "no-store"
    dep = _safe_id(deposit_id)
    who = _user_email(request)
    try:
        _require_grant(request, special_permissions.BANK_NUMBERS)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        drafts.log_event(None, who, "bank_numbers_refused", {"deposit_id": dep, "allowed": False})
        raise HTTPException(403, "Only billing and the admin can see full bank numbers.") from exc
    try:
        drafts.log_event(None, who, "bank_numbers_revealed", {"deposit_id": dep, "allowed": True},
                         strict=True)
    except Exception as exc:  # noqa: BLE001 - no row, no look
        # The deposit id stays out of the log line (CodeQL py/log-injection); the error type is enough.
        log.error("bank numbers kept hidden: the audit row was not written (%s)", type(exc).__name__)
        raise HTTPException(503, "Couldn't record this look, so the bank numbers stay hidden. "
                                 "Try again.") from exc
    try:
        return _portal(f"/api/admin/deposit/{dep}/reveal", "POST", {"staff_email": who})
    except Exception:
        # The allowed row is already in, and the person saw nothing (unknown deposit, portal down
        # or not configured). A second, best-effort row says so, so History never counts this as
        # a look; the drawer still gets the portal's own failure.
        drafts.log_event(None, who, "bank_numbers_failed", {"deposit_id": dep, "allowed": True})
        raise


# The /scheduled proxy was removed on 2026-08-11 with the rest of scheduling. Nothing calls it:
# the drawer's Mark scheduled button and the customer's Schedule tile went at the same time, and
# Treadwell books the date on the phone. The portal's own endpoint went too, so re-adding this
# alone would proxy to a 404.


# ── follow-up automation (drawer actions) ─────────────────────────────────────
class AssignIn(BaseModel):
    estimator_email: str = ""


class AutomationIn(BaseModel):
    enabled: bool = True


class LogFollowupIn(BaseModel):
    kind: str = ""
    note: str = ""


class StatusIn(BaseModel):
    status: str = ""
    months: Optional[int] = None
    reason: str = ""
    # Why. Required alongside a reason, refused empty — see NOTE_REQUIRED. Optional only for the
    # bare "Mark delayed" control on the Follow-up tab, which picks a number of months and no
    # reason at all and predates this by three weeks.
    note: str = ""


@app.post("/api/portal/proposal/{proposal_id}/assign")
def api_portal_assign(proposal_id: str, request: Request,
                      payload: Optional[AssignIn] = None) -> Dict[str, Any]:
    """Hand a proposal to a different estimator. They inherit the follow-up notes and
    the morning digest entry, which is the point of reassigning."""
    email = _clean_estimator(payload.estimator_email if payload else "")
    out = _portal(f"/api/admin/proposal/{_safe_id(proposal_id)}/assign", "POST",
                  {"estimator_email": email, "by": _user_email(request)})
    # A sent Project's assignment lands on the portal's row only, so nothing is written to our
    # events log: tell the bell here, the moment it happened (#970). Best-effort, like every
    # tool event: the bell never fails the assignment.
    if email:
        bell.on_tool_event(proposal_id, _user_email(request), "assigned", {"to": email},
                           project_facts.now_utc().isoformat())
    return out


@app.post("/api/portal/proposal/{proposal_id}/followup-automation")
def api_portal_followup_automation(proposal_id: str, request: Request,
                                   payload: Optional[AutomationIn] = None) -> Dict[str, Any]:
    return _portal(f"/api/admin/proposal/{_safe_id(proposal_id)}/followup-automation", "POST",
                   {"enabled": bool(payload.enabled) if payload else True,
                    "by": _user_email(request)})


class FollowupRecipientIn(BaseModel):
    """One contact's follow-up setting, from the drawer's Follow-up tab.

    `enabled` defaults True so the Add flow (which posts no setting) adds somebody who IS chased —
    adding a contact and silently excluding them is not what "add" means. `add` is separate from
    `enabled` because toggling an existing contact must never create one: a typo in the toggle
    path would otherwise add a stranger to the proposal and email them the link."""
    email: str = ""
    enabled: bool = True
    add: bool = False


@app.post("/api/portal/proposal/{proposal_id}/followup-recipient")
def api_portal_followup_recipient(proposal_id: str, request: Request,
                                  payload: Optional[FollowupRecipientIn] = None
                                  ) -> Dict[str, Any]:
    """Turn automated follow-ups on or off for one contact, or add a contact.

    Shape-checks the address here so an obvious typo costs no round trip; the portal re-validates,
    because this decides who gets sent a link to a customer's proposal."""
    email = str((payload.email if payload else "") or "").strip().lower()
    if not email or not _PORTAL_EMAIL_RE.match(email) or len(email) > 254:
        raise HTTPException(400, "That doesn't look like an email address.")
    return _portal(f"/api/admin/proposal/{_safe_id(proposal_id)}/followup-recipient", "POST",
                   {"email": email,
                    "enabled": bool(payload.enabled) if payload else True,
                    "add": bool(payload.add) if payload else False,
                    "by": _user_email(request)})


@app.post("/api/portal/proposal/{proposal_id}/followups")
def api_portal_log_followup(proposal_id: str, request: Request,
                            payload: Optional[LogFollowupIn] = None) -> Dict[str, Any]:
    """Log that someone chased this personally — a call, an email, a text, a note.

    The digest reads these: a logged follow-up stops the recommendation repeating, and
    their absence is what "no follow-up logged in nine days" measures."""
    kind = str((payload.kind if payload else "") or "").strip().lower()
    if kind not in ("call", "email", "text", "note"):
        raise HTTPException(400, "invalid_kind")
    note = str((payload.note if payload else "") or "").strip()[:2000]
    return _portal(f"/api/admin/proposal/{_safe_id(proposal_id)}/followups", "POST",
                   {"kind": kind, "note": note or None, "by": _user_email(request)})


@app.post("/api/portal/proposal/{proposal_id}/status")
def api_portal_set_status(proposal_id: str, request: Request,
                          payload: Optional[StatusIn] = None) -> Dict[str, Any]:
    """Pause, close-lost or reactivate on the customer's behalf — for when they tell
    an estimator by phone rather than clicking the link in the email.

    VALIDATES THE REASON, which it did not until 2026-08-20. This proxy passed `reason` straight
    through and the portal only checked it `if reason`, so a SENT project could be closed lost with
    no reason at all or with a made-up one — while the DRAFT route beside it 422s both. The board's
    Lost tab has no column for a reason nobody recognises, so that asymmetry filed dead bids under
    "Not recorded" from one drawer and never from the other. Both ends now refuse.

    THE HOLD ANSWERS ARRIVE HERE AS `delayed`. Kyle's list has two that pause a bid rather than
    killing it, and Hanz's instruction was to route them through the status the portal already has
    rather than invent a mechanism: the card stays on the Active board and the cadence pauses,
    which is exactly what `delayed` does. `reason` and `note` ride along so the pause says WHY in
    the thread instead of appearing as an unexplained gap in the chasing."""
    status = str((payload.status if payload else "") or "").strip().lower()
    if status not in ("delayed", "closed_lost", "active"):
        raise HTTPException(400, "invalid_status")
    body: Dict[str, Any] = {"status": status, "by": _user_email(request)}
    reason = str((payload.reason if payload else "") or "").strip().lower()
    note = str((payload.note if payload else "") or "").strip()[:_NOTE_MAX]
    if status == "delayed":
        months = (payload.months if payload else None) or 0
        if int(months) not in (1, 2, 3, 4):
            raise HTTPException(400, "invalid_months")
        body["months"] = int(months)
        # A pause with a reason on it is one of Kyle's two hold answers, and those come from the
        # close-out dialog, which requires the comment. A pause with NO reason is the older
        # "Mark delayed" control, which asks for nothing and must keep working.
        if reason:
            if reason not in HOLD_REASONS:
                raise HTTPException(400, "invalid_reason")
            if not note:
                raise HTTPException(400, NOTE_REQUIRED)
    elif status == "closed_lost":
        if reason not in LOST_REASONS:
            raise HTTPException(400, "invalid_reason")
        if not note:
            raise HTTPException(400, NOTE_REQUIRED)
    if reason:
        body["reason"] = reason
    if note:
        body["note"] = note
    return _portal(f"/api/admin/proposal/{_safe_id(proposal_id)}/status", "POST", body)


# ── follow-up TASKS: the reminder an estimator acts on (remind mode, v1) ──────────
# The portal decides WHEN a follow-up is due and parks it as a task for the ASSIGNED ESTIMATOR (one
# person, with the portal's own roster fallback when nobody is assigned). Nothing reaches the
# customer until a human here presses Send. That estimator is NOT the "Tell the team" chips on the
# Files page: those are a one-time send-confirmation list and have nothing to do with these.
#
# THESE PROXIES PASS THE PORTAL'S ANSWER THROUGH, status and body both. `_portal` raises on
# anything over 400 and keeps only the `error` string, which is right for the controls that only
# need "it failed", and wrong here: a 409 out_of_scope ("this proposal moved on, nothing was sent")
# and a 502 send_failed ("nothing was sent, try again") are different sentences on screen, and the
# drawer can only say the right one if it is handed the right status. Same transport as `_portal`
# (service token header, 20s), so the two cannot disagree about how the portal is reached.
def _portal_call(path: str, method: str = "GET",
                 body: Optional[Dict[str, Any]] = None) -> Tuple[int, Dict[str, Any]]:
    """The portal's status and JSON body, without raising on a 4xx.

    A 5xx comes back as 502, exactly as `_portal` reports one. Unconfigured is still a 503 and
    unreachable still a 502, raised, because there is no portal answer to pass through."""
    import httpx
    base = (os.environ.get("PORTAL_ADMIN_URL") or "").rstrip("/")
    token = (os.environ.get("SERVICE_TOKEN") or "").strip()
    if not base or not token:
        raise HTTPException(503, "Customer portal isn't configured (PORTAL_ADMIN_URL / SERVICE_TOKEN).")
    try:
        with httpx.Client(timeout=20.0, headers={"X-Service-Token": token}) as c:
            resp = c.request(method, base + path, json=body)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Could not reach the customer portal.") from exc
    try:
        data = resp.json()
    except Exception:  # noqa: BLE001
        data = None
    if not isinstance(data, dict):
        data = {"error": "Portal error."} if resp.status_code >= 400 else {}
    return (resp.status_code if resp.status_code < 500 else 502), data


def _portal_answer(status: int, data: Dict[str, Any]) -> JSONResponse:
    """A portal answer as this app's response. An error keeps every field the portal sent (error,
    reason, status, message) and gains `ok: false` and a `detail`, which is the key every other
    error in this app carries, so the browser's `j.error || j.detail` reads both kinds."""
    out = dict(data)
    if status >= 400:
        out.setdefault("ok", False)
        out.setdefault("detail", out.get("error") or "Portal error.")
    return JSONResponse(status_code=status, content=jsonable_encoder(out))


def _portal_pass(path: str, method: str = "GET",
                 body: Optional[Dict[str, Any]] = None) -> JSONResponse:
    return _portal_answer(*_portal_call(path, method, body))


@app.get("/api/portal/followup-tasks")
def api_portal_followup_tasks(estimator: str = "") -> JSONResponse:
    """Every follow-up waiting on a human, oldest first. `?estimator=` narrows it to one person."""
    path = "/api/admin/followup-tasks"
    who = (estimator or "").strip().lower()
    if who:
        if not _PORTAL_EMAIL_RE.match(who) or len(who) > 254:
            raise HTTPException(400, "That doesn't look like an email address.")
        path += "?estimator=" + quote(who)
    return _portal_pass(path)


@app.get("/api/portal/followup-task/{task_id}")
def api_portal_followup_task(task_id: str) -> JSONResponse:
    return _portal_pass(f"/api/admin/followup-task/{_safe_id(task_id)}")


# An AI draft per TASK, for an hour. The CLI call is ~20s and paid, and the drawer asks once per
# open per page load, so without this a task three people glance at costs three runs for the same
# words. Only a draft the portal accepted as `ai` is kept: a fallback is cheap to ask for again and
# caching one would pin the default wording for an hour after a passing CLI failure. Bounded,
# because task ids never repeat and nothing else would ever evict them.
_FU_AI_DRAFTS: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_FU_AI_TTL_S = 3600
_FU_AI_MAX = 200


def _fu_ai_cached(task_id: str) -> Optional[Dict[str, Any]]:
    hit = _FU_AI_DRAFTS.get(task_id)
    if hit and time.time() - hit[0] < _FU_AI_TTL_S:
        return hit[1]
    _FU_AI_DRAFTS.pop(task_id, None)
    return None


def _fu_ai_remember(task_id: str, answer: Dict[str, Any]) -> None:
    if len(_FU_AI_DRAFTS) >= _FU_AI_MAX:
        oldest = min(_FU_AI_DRAFTS, key=lambda k: _FU_AI_DRAFTS[k][0])
        _FU_AI_DRAFTS.pop(oldest, None)
    _FU_AI_DRAFTS[task_id] = (time.time(), answer)


# THE COST CAP. The cache above only keeps a draft the portal accepted, so a task whose CLI run
# keeps failing is re-run on every page load, by every estimator, and by anything that POSTs here
# in a loop. Two budgets, both counted only when the CLI actually runs: per TASK (a failing task
# stops costing money after a few tries) and per PERSON (one signed-in user cannot walk every task
# on the board on repeat). Wider than autofill's 3 per 5 min because working the morning's
# reminders is one draft per project, back to back; a cache hit costs nothing against either.
# Over a cap the answer is the portal's default, as for any AI failure, never a 429: the compose
# box always opens with something to send. Single uvicorn worker, so in-memory is shared; the lock
# makes check-then-record one step under the threadpool that runs these sync routes.
_FU_AI_RATE_WINDOW = 600      # seconds (10 minutes)
_FU_AI_RATE_PER_TASK = 3
_FU_AI_RATE_PER_USER = 10
_FU_AI_HITS: Dict[str, List[float]] = {}
_FU_AI_HITS_LOCK = threading.Lock()


def _fu_ai_take_slot(task_id: str, email: Optional[str]) -> bool:
    """Spend one CLI run against both budgets, or spend nothing and say no."""
    now = time.time()
    keys = ((f"task|{task_id}", _FU_AI_RATE_PER_TASK),
            (f"user|{(email or 'anon').strip().lower()}", _FU_AI_RATE_PER_USER))
    with _FU_AI_HITS_LOCK:
        for key, _cap in keys:
            hits = [t for t in _FU_AI_HITS.get(key, []) if now - t < _FU_AI_RATE_WINDOW]
            if hits:
                _FU_AI_HITS[key] = hits
            else:
                _FU_AI_HITS.pop(key, None)    # task ids never repeat; do not keep empty keys
        if any(len(_FU_AI_HITS.get(key, [])) >= cap for key, cap in keys):
            return False
        for key, _cap in keys:
            _FU_AI_HITS.setdefault(key, []).append(now)
    return True


@app.post("/api/portal/followup-task/{task_id}/ai-draft")
def api_portal_followup_ai_draft(task_id: str, request: Request) -> Any:
    """The compose box's first draft, in ONE call: ask the portal for its safe default and the
    prompt that would do better, run that prompt through the CLI, and hand the model's answer back
    to the portal to be checked. The portal cannot run the model (it has no CLI); this app cannot
    be trusted to judge what is safe to put in front of a customer (the portal owns that rule:
    plain text, one {link}, no URLs, known tokens only). So the work is split along those lines.

    ALWAYS A DRAFT, NEVER A 500 FROM THE AI HALF. A CLI that is missing, slow, refuses, or answers
    with something that is not `{title, body}` costs the estimator the better wording and nothing
    else: the portal's own default comes back instead, flagged `fallback`. The only errors that
    reach the browser are the portal's own (the task is gone, or the portal is down), passed
    through with their status, because there is no draft to show for a task that does not exist.

    The thread inside `ai_request.input` is customer-written text. It goes to the CLI on stdin as
    DATA, never into the system prompt, and the CLI runs with no tools and no credentials (see
    `_autofill_via_cli`). The system prompt is the portal's, which is the trusted half."""
    tid = _safe_id(task_id)
    cached = _fu_ai_cached(tid)
    if cached is not None:
        return cached
    status, got = _portal_call(f"/api/admin/followup-task/{tid}/draft", "GET")
    if status >= 400:
        return _portal_answer(status, got)
    default = got.get("draft") if isinstance(got.get("draft"), dict) else None
    fallback: Dict[str, Any] = {"ok": True, "draft": default, "fallback": True, "ai": False}
    # The portal already holds a checked AI draft for this task: nothing to improve on.
    if default and default.get("source") == "ai":
        answer = {"ok": True, "draft": default, "fallback": False, "ai": True}
        _fu_ai_remember(tid, answer)
        return answer
    req = got.get("ai_request") if isinstance(got.get("ai_request"), dict) else {}
    system, user_input = req.get("system"), req.get("input")
    if not (isinstance(system, str) and system.strip()
            and isinstance(user_input, str) and user_input.strip()):
        return fallback
    if not _fu_ai_take_slot(tid, _user_email(request)):
        log.info("Follow-up draft for %s: AI budget spent; using the portal's default", _log_safe(tid))
        return {**fallback, "rate_limited": True}
    try:
        ai = _autofill_via_cli(user_input, system)
    except FileNotFoundError:
        log.warning("Follow-up draft: the claude CLI is not on PATH; using the portal's default")
        return fallback
    except Exception as exc:  # noqa: BLE001 (an AI failure never reaches the estimator as an error)
        log.warning("Follow-up draft AI failed: %s: %s", type(exc).__name__, exc)
        return fallback
    if not isinstance(ai, dict):
        return fallback
    # Strings only. Anything else the model sent is dropped here rather than str()'d into the body
    # of a customer email; the portal then refuses the empty field and answers with its default.
    output = {k: (ai.get(k) if isinstance(ai.get(k), str) else "") for k in ("title", "body")}
    try:
        st2, checked = _portal_call(f"/api/admin/followup-task/{tid}/draft", "POST",
                                    {"model_output": output})
    except HTTPException as exc:
        log.warning("Follow-up draft: the portal could not check the AI draft: %s", exc.detail)
        return fallback
    draft = checked.get("draft") if isinstance(checked.get("draft"), dict) else None
    if st2 >= 400 or not draft:
        return fallback
    answer = {"ok": True, "draft": draft, "fallback": bool(checked.get("fallback")),
              "ai": draft.get("source") == "ai"}
    if answer["ai"]:
        _fu_ai_remember(tid, answer)
    return answer


class FollowupSendIn(BaseModel):
    title: str = ""
    body: str = ""
    cta: Optional[str] = None


class FollowupSkipIn(BaseModel):
    note: str = ""


class FollowupCalledIn(BaseModel):
    kind: str = "call"
    note: str = ""


class FollowupSnoozeIn(BaseModel):
    until: str = ""


class FollowupPlanIn(BaseModel):
    """The one thing a project's schedule still takes: `next_at`, the day the next follow-up email
    is due. Absent leaves it alone, null puts it back on the global schedule; forwarded with
    exclude_unset. "Then every" (interval_days) and "Stop after" (stop_after) went on 2026-10-28:
    the cadence is two emails per step and nothing repeats, so they are not forwarded at all."""
    next_at: Optional[str] = None


@app.post("/api/portal/followup-task/{task_id}/send")
def api_portal_followup_send(task_id: str, request: Request,
                             payload: Optional[FollowupSendIn] = None) -> JSONResponse:
    """Send the (possibly edited) email. The portal re-checks the draft and owns the send; `by` is
    the signed-in user, never a name the browser supplies."""
    p = payload or FollowupSendIn()
    body: Dict[str, Any] = {"title": p.title, "body": p.body, "by": _user_email(request)}
    if p.cta:
        body["cta"] = p.cta
    return _portal_pass(f"/api/admin/followup-task/{_safe_id(task_id)}/send", "POST", body)


@app.post("/api/portal/followup-task/{task_id}/skip")
def api_portal_followup_skip(task_id: str, request: Request,
                             payload: Optional[FollowupSkipIn] = None) -> JSONResponse:
    note = str((payload.note if payload else "") or "").strip()[:_NOTE_MAX]
    body: Dict[str, Any] = {"by": _user_email(request)}
    if note:
        body["note"] = note
    return _portal_pass(f"/api/admin/followup-task/{_safe_id(task_id)}/skip", "POST", body)


@app.post("/api/portal/followup-task/{task_id}/called")
def api_portal_followup_called(task_id: str, request: Request,
                               payload: Optional[FollowupCalledIn] = None) -> JSONResponse:
    """The estimator reached them some other way. Same four kinds as Log a call, refused here
    before a round trip, exactly as that route refuses them."""
    kind = str((payload.kind if payload else "call") or "call").strip().lower()
    if kind not in ("call", "email", "text", "note"):
        raise HTTPException(400, "invalid_kind")
    note = str((payload.note if payload else "") or "").strip()[:_NOTE_MAX]
    body: Dict[str, Any] = {"kind": kind, "by": _user_email(request)}
    if note:
        body["note"] = note
    return _portal_pass(f"/api/admin/followup-task/{_safe_id(task_id)}/called", "POST", body)


@app.post("/api/portal/followup-task/{task_id}/snooze")
def api_portal_followup_snooze(task_id: str, request: Request,
                               payload: Optional[FollowupSnoozeIn] = None) -> JSONResponse:
    """Put it off to a date. The portal judges the date (past, too far, unreadable), so its own
    400 is the one the estimator reads."""
    until = str((payload.until if payload else "") or "").strip()[:64]
    return _portal_pass(f"/api/admin/followup-task/{_safe_id(task_id)}/snooze", "POST",
                        {"until": until, "by": _user_email(request)})


class FollowupScopeDecisionIn(BaseModel):
    """The answer to a "Decide the other scopes" task (a scope group's sibling was approved)."""
    action: str = ""
    scope_ids: List[str] = []
    reason: Optional[str] = None
    note: Optional[str] = None


_SCOPE_DECISIONS = ("keep", "close", "leave")


@app.post("/api/portal/followup-task/{task_id}/scope-decision")
def api_portal_followup_scope_decision(task_id: str, request: Request,
                                       payload: Optional[FollowupScopeDecisionIn] = None
                                       ) -> JSONResponse:
    """Close the ticked scopes as lost, leave them as they are, or keep chasing them.

    `scope_ids` is ALWAYS forwarded as a list, empty when nothing was ticked: the portal reads a
    MISSING list as "every scope the task names", and nothing may ever be closed that nobody ticked.
    Reason and note are judged by the portal (its 400 invalid_reason / note_required and its 409
    scope_not_open come back whole, so the drawer can say which). `by` is the signed-in user."""
    tid = _safe_id(task_id)
    p = payload or FollowupScopeDecisionIn()
    action = str(p.action or "").strip().lower()
    if action not in _SCOPE_DECISIONS:
        raise HTTPException(400, "invalid_action")
    ids = [_safe_id(str(x or "").strip()) for x in (p.scope_ids or [])][:50]
    body: Dict[str, Any] = {"action": action, "scope_ids": ids, "by": _user_email(request)}
    reason = str(p.reason or "").strip().lower()[:64]
    note = str(p.note or "").strip()[:_NOTE_MAX]
    if reason:
        body["reason"] = reason
    if note:
        body["note"] = note
    return _portal_pass(f"/api/admin/followup-task/{tid}/scope-decision", "POST", body)


@app.post("/api/portal/proposal/{proposal_id}/followup-plan")
def api_portal_followup_plan(proposal_id: str, request: Request,
                             payload: Optional[FollowupPlanIn] = None) -> JSONResponse:
    """This proposal's follow-up schedule: the day its next automatic email to the customer is due.
    There is no mode field to forward."""
    body: Dict[str, Any] = payload.model_dump(exclude_unset=True) if payload else {}
    body["by"] = _user_email(request)
    return _portal_pass(f"/api/admin/proposal/{_safe_id(proposal_id)}/followup-plan", "POST", body)


@app.get("/api/admin/health")
def api_admin_health(request: Request) -> Dict[str, Any]:
    """Are we currently skipping any upstream, and why.

    Exists because the last outage was invisible: Basisboard rate-limited us, the retries
    ate the request threadpool, and the only symptom anyone could have seen was the whole
    site being slow. The breaker now sheds that load — but shedding it silently would
    just make the Lead Inbox quietly wrong instead, so its state is readable here."""
    _require_admin(request)
    bb = basisboard_client.breaker_state()
    return {
        "ok": True,
        "basisboard": dict(bb, configured=basisboard_client.is_configured(),
                           # Plain English, because the person reading this at 7am is
                           # deciding whether to worry, not debugging a state machine.
                           note=("Skipping Basisboard for now — it rate-limited us. The Lead "
                                 "Inbox, Bid Pipeline and Analytics show the last good copy; "
                                 "everything else is unaffected."
                                 if bb.get("open") else "Basisboard is answering normally.")),
    }


@app.post("/api/admin/digest/run")
def api_run_digest(request: Request) -> Dict[str, Any]:
    """Send the morning digest now. Admin-only, and the only way to see it before
    6 AM — which is how it gets QA'd on staging without waiting a day.

    Deliberately NOT idempotent-guarded: an admin asking for it again means they
    want another copy. The 6 AM thread stays guarded by `last_run`, and running this
    stamps today, so a manual send before six replaces the scheduled one rather than
    doubling it."""
    _require_admin(request)
    digest_worker.set_hooks(portal=_portal, run_claude=_autofill_via_cli)
    try:
        return digest_worker.run_once()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — report it, don't 500 the page
        log.warning("Manual digest run failed: %s", exc)
        raise HTTPException(502, "Digest failed. The server log has the reason.") from exc


@app.get("/api/admin/digest/preview")
def api_preview_digest(request: Request) -> Dict[str, Any]:
    """What the digest WOULD say, without emailing anyone or stamping the day.

    The scoring is arithmetic, so "why is this one first?" has an answer — this is
    where you read it. Returns each estimator's list with the score and the facts
    behind it, so a weight that ranks something wrongly is visible before a customer
    ever gets phoned about it.

    Same portal-outage guard, off the same cache as the board and Follow-ups: this is an
    admin preview, not a daily surface, so "stale" is fine (it's a preview of what WOULD send,
    a few minutes old costs nothing) and "offline" is an honest empty rather than a 502."""
    _require_admin(request)
    digest_worker.set_hooks(portal=_portal, run_claude=_autofill_via_cli)
    rows, portal_status = _pipeline_snapshot()
    by = digest_worker.build(rows, state=digest_worker.load_state())
    return {"ok": True, "estimators": by,
            "considered": len(rows),
            "would_send": sorted(by.keys()),
            "portal_status": portal_status,
            "portal_fetched_at": _PIPELINE_CACHE["fetched_at"]}


# ─── Notification Sending: roster + per-project overrides (proxied to the portal) ─
# Access (Hanz: "admins edit, staff self-serve"): the GLOBAL roster (add / remove /
# toggle) is ADMIN-only, enforced here server-side (not just hidden buttons); the
# per-project overrides allow ANY signed-in staff to toggle THEMSELVES for a project,
# and admins (or a member given the tab on Special permissions) to toggle anyone. All routes are already bearer-gated by _auth_gate.
def _caller_is_admin(request: Request) -> bool:
    # Through _require_admin, so it reads the same cached profile as every other role decision in
    # the app. A local profiles.get_by_email() here would be a third role reader and would miss both
    # the SUPER_ADMIN_EMAIL fallback and the cache the nav gate depends on.
    try:
        _require_admin(request)
        return True
    except HTTPException:
        return False


def _may_set_others_notify(request: Request, tab: str) -> bool:
    """May this caller change SOMEBODY ELSE's per-project notifications: an admin, or a member
    given `tab` on the Admin page's Special permissions card. Through _caller_is_admin first, so
    the tests that stub it keep meaning what they did; the grant half is _require_grant's own
    lookup, never anything the browser sends. CLOSED on any failure to read the profile or the
    grants: a grant widens access, so an unreadable store must not."""
    if _caller_is_admin(request):
        return True
    if not (_user_email(request) or "").strip():
        return False  # nobody signed in holds no grant, whatever the profile cache has under ""
    try:
        _require_grant(request, tab)
        return True
    except Exception:  # noqa: BLE001 - HTTPException (no grant) or an unreachable profile store
        return False


@app.get("/api/portal/notify-recipients")
def api_portal_notify_list() -> Dict[str, Any]:
    return _portal("/api/admin/notify-recipients", "GET")


@app.post("/api/portal/notify-recipients")
async def api_portal_notify_add(request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.NOTIFICATIONS)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(400, "Invalid body.")
    email = (body.get("email") or "").strip().lower()
    kind = (body.get("kind") or "general").strip().lower()
    if kind not in ("general", "deposit"):
        raise HTTPException(400, "Choose a general or deposit recipient.")
    if len(email) > 254 or not _PORTAL_EMAIL_RE.match(email):
        raise HTTPException(400, "Enter a valid email address.")
    return _portal("/api/admin/notify-recipients", "POST",
                   {"email": email, "kind": kind, "by": _user_email(request)})


@app.patch("/api/portal/notify-recipients/{rid}")
async def api_portal_notify_toggle(rid: int, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.NOTIFICATIONS)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    enabled = bool(isinstance(body, dict) and body.get("enabled"))
    return _portal("/api/admin/notify-recipients/" + _safe_id(str(rid)), "PATCH", {"enabled": enabled})


@app.delete("/api/portal/notify-recipients/{rid}")
def api_portal_notify_delete(rid: int, request: Request) -> Dict[str, Any]:
    _require_grant(request, special_permissions.NOTIFICATIONS)
    # rid is int-typed, but route it through the same id guard as every other
    # proxied path segment so the outbound URL is provably constrained.
    return _portal("/api/admin/notify-recipients/" + _safe_id(str(rid)), "DELETE")


@app.put("/api/portal/notify-recipients/step")
async def api_portal_notify_step(request: Request) -> Dict[str, Any]:
    """One cell of the person x step matrix on the Notification Sending page.

    `state` is three-valued because a cell has three meanings, and collapsing them to a boolean
    is what would make the grid lie: "on" and "off" are both explicit rows somebody set, and
    "inherit" is the absence of one, which hands the decision back to the team list. An off cell
    and an untouched cell resolve differently, so they cannot share a representation.

    ADMIN ONLY, unlike the per-project chips below, which let anyone silence their own address on
    one job. This is the org-wide roster: who hears about a whole class of moment on every project
    is not a personal preference, and one estimator quietly taking the team off "proposal
    approved" is the sort of change nobody would notice until a deal went cold.

    The STEP vocabulary is not repeated here. The portal owns it (email_sender.NOTIFY_STEPS),
    serves it to this page through the roster GET, and validates it on the way back in — so the
    only thing checked here is the SHAPE, and a step this tool has never heard of still works the
    day the portal learns it."""
    _require_grant(request, special_permissions.NOTIFICATIONS)
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(400, "Invalid body.")
    email = (body.get("email") or "").strip().lower()
    step = (body.get("step") or "").strip().lower()
    state = (body.get("state") or "").strip().lower()
    if len(email) > 254 or not _PORTAL_EMAIL_RE.match(email):
        raise HTTPException(400, "Enter a valid email address.")
    # Shape only: a slug, because it goes into a text column and a JSON body. The portal decides
    # whether this particular slug is a step it knows.
    if not step or len(step) > 32 or not re.fullmatch(r"[a-z][a-z_]*", step):
        raise HTTPException(400, "Invalid step.")
    if state not in ("on", "off", "inherit"):
        raise HTTPException(400, "Invalid state.")
    return _portal("/api/admin/notify-recipients/step", "PUT",
                   {"email": email, "step": step, "state": state,
                    "by": _user_email(request)})


@app.get("/api/portal/notify-overrides-all")
def api_portal_notify_overrides_all() -> Dict[str, Any]:
    # Every per-project override at once, for the Notification Sending page's
    # per-project view. Read-only (bearer-gated by _auth_gate; not admin-gated,
    # same as the roster + single-project GETs).
    return _portal("/api/admin/notify-overrides", "GET")


@app.get("/api/portal/proposal/{pid}/notify-overrides")
def api_portal_notify_overrides_get(pid: str) -> Dict[str, Any]:
    return _portal("/api/admin/proposal/" + _safe_id(pid) + "/notify-overrides", "GET")


@app.put("/api/portal/proposal/{pid}/notify-overrides")
async def api_portal_notify_overrides_set(pid: str, request: Request) -> Dict[str, Any]:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    if not isinstance(body, dict):
        raise HTTPException(400, "Invalid body.")
    email = (body.get("email") or "").strip().lower()
    mode = (body.get("mode") or "").strip().lower()
    if len(email) > 254 or not _PORTAL_EMAIL_RE.match(email):
        raise HTTPException(400, "Enter a valid email address.")
    if mode not in ("add", "mute", "clear"):
        raise HTTPException(400, "Invalid mode.")
    # An admin, or a member given the Notification Sending tab, may toggle anyone (the Special
    # permissions card promises the tab's every admin-only edit, and this is one); anybody else may
    # only toggle THEIR OWN address.
    me = (_user_email(request) or "").strip().lower()
    if email != me and not _may_set_others_notify(request, special_permissions.NOTIFICATIONS):
        raise HTTPException(403, "You can only change your own notifications for a project.")
    return _portal("/api/admin/proposal/" + _safe_id(pid) + "/notify-overrides", "PUT",
                   {"email": email, "mode": mode})


# ── Throttle on the three service-token routes ────────────────────────
# proposal-pdf, deposit-invoice and signed-contract skip the Google gate (_AUTH_PUBLIC_PATHS),
# so anyone who can reach the host can call them as fast as they like — guessing SERVICE_TOKEN,
# or queueing work on a single worker. A sliding window per PEER ADDRESS: request.client.host is
# the socket's own peer, which no header can forge. The portal calls us over the Docker network
# (PROPOSAL_TOOL_URL is the container hostname), so it has a key of its own; everything that
# comes through nginx shares nginx's key, and nothing legitimate comes that way.
# The portal's heaviest real use is one customer approving — proposal-pdf, signed-contract and
# deposit-invoice, three calls — and it caches the proposal PDF. Each call is a LibreOffice render
# of 1-3 s on one worker, so a few dozen a minute is the most it can ever be served. 120 a minute
# is well past that; every call counts, a good token or a bad one.
_SERVICE_RATE_MAX = 120
_SERVICE_RATE_WINDOW = 60.0            # seconds
_SERVICE_RATE_KEYS_MAX = 1024          # a bound on the table itself; stale keys are dropped first
_SERVICE_HITS: Dict[str, List[float]] = {}
_SERVICE_HITS_LOCK = threading.Lock()


def _service_rate_check(request: Request) -> None:
    """Record this call; raise 429 (with Retry-After) when its peer is over the window."""
    key = (request.client.host if request.client else "") or "unknown"
    now = time.monotonic()
    with _SERVICE_HITS_LOCK:
        if key not in _SERVICE_HITS and len(_SERVICE_HITS) >= _SERVICE_RATE_KEYS_MAX:
            for k in [k for k, v in _SERVICE_HITS.items()
                      if not v or now - v[-1] >= _SERVICE_RATE_WINDOW]:
                del _SERVICE_HITS[k]
            if len(_SERVICE_HITS) >= _SERVICE_RATE_KEYS_MAX:
                _SERVICE_HITS.clear()
        hits = [t for t in _SERVICE_HITS.get(key, ()) if now - t < _SERVICE_RATE_WINDOW]
        if len(hits) >= _SERVICE_RATE_MAX:
            _SERVICE_HITS[key] = hits
            retry = max(1, math.ceil(_SERVICE_RATE_WINDOW - (now - hits[0])))
        else:
            hits.append(now)
            _SERVICE_HITS[key] = hits
            return
    log.warning("service route %s throttled for peer %s", request.url.path, _log_safe(key))
    raise HTTPException(429, "Too many requests.", headers={"Retry-After": str(retry)})


@app.get("/api/admin/proposal-pdf")
def api_admin_proposal_pdf(draft_id: str, request: Request,
                           revision_no: Optional[int] = None) -> Response:
    """Render a draft's proposal to its real Treadwell PDF, on demand. Called
    server-to-server by the customer portal (SERVICE_TOKEN-gated; this path is in
    _AUTH_PUBLIC_PATHS so it skips the Google gate). Reuses the full /api/generate
    pipeline + LibreOffice render, so the customer sees the exact branded document.

    `revision_no` renders the snapshot that was SENT rather than the live draft.
    The portal passes the revision it pinned, so the PDF a customer downloads can
    never disagree with the prices on the page above it — which is what happened
    while both were rendered from whatever the estimator had most recently saved.

    AND A REVISION SENT WITH STORED FILES IS NOT RENDERED AT ALL. Its PDF is the one frozen at
    send time (draft_revision_documents), so no later code or template change can alter what that
    customer was sent. Only a revision sent before the table existed is re-rendered, as before."""
    import hmac
    _service_rate_check(request)          # before the token: a guess counts too
    presented = request.headers.get("x-service-token") or ""
    token_env = (os.environ.get("SERVICE_TOKEN") or "").strip()
    if not token_env or not hmac.compare_digest(presented, token_env):
        raise HTTPException(401, "unauthorized")
    stored = None
    if revision_no is not None:
        rev = drafts.get_revision(draft_id, revision_no)
        if not rev:
            raise HTTPException(404, "Revision not found")
        row = {"data": rev.get("data") or {}}
        stored = _stored_revision_documents(draft_id, revision_no)
    else:
        row = drafts.load_draft(draft_id)
    if not row:
        raise HTTPException(404, "Draft not found")
    if stored is not None:
        pdf_bytes = stored["pdf"]
    else:
        pp = (row.get("data") or {}).get("proposal_payload")
        if not (isinstance(pp, dict) and pp.get("values")):
            raise HTTPException(422, "This proposal hasn't been generated yet.")
        # Through the ONE render (persist=False inside it) — this is the CUSTOMER'S on-demand PDF.
        # It re-runs the payload frozen in the (possibly pinned, possibly superseded) revision; a
        # customer opening an old link must never rewrite the estimator's draft.
        # THE LETTER IS PART OF THIS PDF. It used to be skipped so a cover-letter fill failure
        # could not 500 the render the portal waits on; now the letter is page 1 of the proposal,
        # and a customer whose PDF quietly lost the page the estimator approved is the worse of
        # the two failures. Builds it, and refuses loudly if it cannot.
        # want_estimate=False — this handler reads the .docx and never touches the workbook.
        # Building one cost the customer ~3.2s of the ~3.5s they spent on a spinner, to produce a
        # file cached under a token that was never requested and expired unread.
        docs = _render_documents(pp, request, want_estimate=False)
        try:
            pdf_bytes = _entry_pdf(docs["docx"])
        except Exception as exc:  # noqa: BLE001
            log.exception("Portal PDF render failed")
            raise HTTPException(500, "Failed to render the proposal PDF.") from exc
    proj = re.sub(r"[^\x20-\x7e]", "_", str((row.get("data") or {}).get("project_name") or "Treadwell Proposal"))
    return Response(content=pdf_bytes, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{proj} - Proposal.pdf"'})


@app.post("/api/admin/deposit-invoice")
async def api_admin_deposit_invoice(request: Request) -> Response:
    """Render the deposit invoice from Kyle's Invoice_Deposit.docx template.

    Server-to-server (SERVICE_TOKEN-gated, in _AUTH_PUBLIC_PATHS): the portal owns
    deposits but ships without python-docx or LibreOffice, so the document is built
    here — the same split as the proposal PDF.

    The body is the field set; whatever the staff typed on the review screen wins
    over the derived defaults, which is the whole point of editing before sending.
    Set `format: "docx"` to get the Word file instead of a PDF."""
    import hmac
    _service_rate_check(request)          # before the token: a guess counts too
    presented = request.headers.get("x-service-token") or ""
    token_env = (os.environ.get("SERVICE_TOKEN") or "").strip()
    if not token_env or not hmac.compare_digest(presented, token_env):
        raise HTTPException(401, "unauthorized")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Invalid JSON body.")
    if not isinstance(body, dict):
        raise HTTPException(400, "Invalid body.")

    template = proposal_writer.TEMPLATES_ROOT / invoice_writer.TEMPLATE_NAME
    if not template.is_file():
        raise HTTPException(500, f"{invoice_writer.TEMPLATE_NAME} is missing from templates/.")
    want_docx = str(body.get("format") or "").lower() == "docx"
    try:
        if want_docx:
            blob = invoice_writer.build_invoice_docx(body, template)
            media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ext = "docx"
        else:
            with _PDF_RENDER_SEM:
                blob = invoice_writer.build_invoice_pdf(body, template)
            media, ext = "application/pdf", "pdf"
    except Exception as exc:  # noqa: BLE001
        log.exception("Deposit invoice render failed")
        raise HTTPException(500, "Failed to render the deposit invoice.") from exc

    no = re.sub(r"[^A-Za-z0-9._-]", "", str(body.get("invoice_no") or "deposit")) or "deposit"
    return Response(content=blob, media_type=media,
                    headers={"Content-Disposition": f'inline; filename="Treadwell Invoice {no}.{ext}"'})


# ─── Signed contract (the proposal, signed on its own acceptance block) ──
# The portal owns the SIGNATURE: it shows the consent sentence, takes the typed
# name, and records the address, browser and timestamps. It does not own
# DOCUMENTS — it ships without python-docx, LibreOffice or pypdf — so the paper
# is made here, the same split as the proposal PDF and the deposit invoice.
#
# NO CERTIFICATE PAGE ANY MORE (2026-09-19). This used to append an Electronic
# Signature Certificate carrying the signer, both timestamps, the IP address, the
# browser string, the consent paragraph and two SHA-256 digests. Hanz read one:
# "we dont need another page for the signatory", "I think the signature goes
# here?" — pointing at the ACCEPTANCE / SIGNATURE / DATE / PRINTED NAME / TOTAL
# row Kyle already prints on the form — and "this is too much information... Just
# the basic information is what we need". So four values go onto the row that was
# always there and the page is gone. NONE of the evidence is lost: every field is
# still required and still validated by `certificate_writer.field_problems`, and
# the portal still stores the whole record on its approval row. It is only no
# longer printed.
#
# WHY THE PROPOSAL IS UPLOADED RATHER THAN RE-RENDERED, which is still the whole
# point of the endpoint: the customer signed one specific PDF, and the portal
# stores that PDF's SHA-256 against the approval. If this handler rebuilt those
# pages from the draft it could produce a document that does not hash to the
# value recorded beside it, and the record would then be evidence against us
# rather than for us. The uploaded bytes are the source of truth; pypdf copies
# their pages across object-for-object, and the one page that is written on keeps
# its own content stream byte-for-byte with the four values appended after it
# (see `acceptance_signature`).
#
# NOT THE LAST PAGE. A Direct Epoxy proposal is four pages: the FORM is page 1
# and pages 2-4 are Terms & Conditions on blank letterhead. Signing "the last
# page" would put the customer's name on the back of the Terms, on blank paper,
# and every naive test would still pass. The index is not fixed either — the
# cover letter is prepended into the proposal's own bytes — so it is derived from
# the draft this PDF was rendered from and then CHECKED against the document
# itself before anything is drawn.

# A proposal PDF is a few hundred KB; the largest seen with photo attachments is
# under 8 MB. The ceiling is a guard against a runaway upload filling memory, not
# a product limit — it refuses by name rather than dying on an OOM.
_SIGNED_CONTRACT_MAX_BYTES = 40 * 1024 * 1024


def _log_safe(value: object, limit: int = 200) -> str:
    """A caller-controlled value, made safe to interpolate into a log line.

    The certificate body is arbitrary JSON off an authenticated but still external
    POST -- printing a field like proposal_id straight into a %s log format string
    lets whoever holds SERVICE_TOKEN forge fake log lines with embedded newlines,
    which is how a real event gets buried under a fabricated one in an incident
    review.

    repr(), not a hand-rolled character replace: a regex substitution reads as
    safe to a person but is not a barrier a static analyzer can verify neutralizes
    every control character, and it wasn't -- CodeQL kept flagging the call sites
    after the first version of this function shipped. repr() renders \\r and \\n as
    the two-character escape sequence rather than the byte, is a sanitizer CodeQL
    recognizes for this exact query, and is exactly as readable in a log line.
    """
    text = "" if value is None else str(value)
    if len(text) > limit:
        text = text[:limit] + "…"
    return repr(text)


def _contract_error(status: int, message: str) -> JSONResponse:
    """The refusal shape the portal codes against: {"ok": false, "error": "..."}.

    A refusal names the thing refused in a sentence the portal can put in front of
    a human as-is. The customer is sitting on an "approving…" spinner when this
    fires, and "400 Bad Request" tells whoever is paged exactly nothing.
    """
    return JSONResponse(status_code=status, content={"ok": False, "error": message})


@app.post("/api/admin/signed-contract")
async def api_admin_signed_contract(request: Request) -> Response:
    """The proposal, signed on its own acceptance block. Same pages in and out.

    multipart/form-data, SERVICE_TOKEN-gated (in `_AUTH_PUBLIC_PATHS`, so it skips
    the Google gate). THE WIRE FORMAT IS UNCHANGED — the portal is deployed
    against it:
      * `proposal_pdf` — the exact bytes of the PDF the customer opened. Its
        Terms & Conditions are already in it; nothing is added to the proposal.
      * `certificate`  — JSON, the signing facts. See
        `certificate_writer.REQUIRED_FIELDS`. Every field is still required and
        still validated; four of them are printed.

    200 → application/pdf: every page of `proposal_pdf`, with SIGNATURE, DATE,
    PRINTED NAME and TOTAL written onto the acceptance row of the form page.
    401 unauthorized · 400 a named fault in the request, including a proposal
    whose form has no acceptance block · 502 with a sentence when we could not
    produce the document.

    ONLY THE DIRECT FORM CAN BE SIGNED. Kyle's GC and Gyp forms have no
    acceptance row, so those proposals approve exactly as they always did and no
    signed contract is produced — the same treatment Budget Pricing already gets
    for having no Terms and Conditions. The portal decides this before it calls
    (`signing.signing_blocked_reason`); the check here is the guard that stops a
    stale portal from getting a signature drawn on blank letterhead.

    EVERYTHING IS VALIDATED BEFORE ANYTHING IS BUILT. A publish here once wrote
    the row, refused the attachment afterwards and still returned 200 — the
    estimator read "Sent" and the customer got an empty email. The portal will
    write "signed" against a 200 from this route, so a 200 has to mean the whole
    document exists.
    """
    import hmac
    _service_rate_check(request)          # before the token: a guess counts too
    presented = request.headers.get("x-service-token") or ""
    token_env = (os.environ.get("SERVICE_TOKEN") or "").strip()
    if not token_env or not hmac.compare_digest(presented, token_env):
        raise HTTPException(401, "unauthorized")

    try:
        form = await request.form()
    except Exception as exc:  # noqa: BLE001
        log.warning("signed-contract: unreadable body (%s: %s)", type(exc).__name__, exc)
        return _contract_error(400, "the request body is not readable multipart/form-data")

    part = form.get("proposal_pdf")
    if part is None:
        return _contract_error(400, "proposal_pdf is required (the PDF the customer signed)")
    try:
        proposal_bytes = await part.read() if hasattr(part, "read") else str(part).encode()
    except Exception as exc:  # noqa: BLE001
        log.warning("signed-contract: proposal_pdf unreadable (%s: %s)", type(exc).__name__, exc)
        return _contract_error(400, "proposal_pdf could not be read from the request")
    if not proposal_bytes:
        return _contract_error(400, "proposal_pdf is empty")
    if len(proposal_bytes) > _SIGNED_CONTRACT_MAX_BYTES:
        return _contract_error(
            400, "proposal_pdf is " + str(len(proposal_bytes)) + " bytes, over the "
            + str(_SIGNED_CONTRACT_MAX_BYTES) + "-byte limit")

    raw_cert = form.get("certificate")
    if raw_cert is None:
        return _contract_error(400, "certificate is required (the signing facts, as JSON)")
    if hasattr(raw_cert, "read"):                 # sent as a file part rather than a field
        raw_cert = (await raw_cert.read()).decode("utf-8", "replace")
    try:
        cert = json.loads(raw_cert)
    except Exception as exc:  # noqa: BLE001
        log.warning("signed-contract: certificate JSON (%s: %s)", type(exc).__name__, exc)
        return _contract_error(400, "certificate is not valid JSON")

    problems = certificate_writer.field_problems(cert)
    if problems:
        log.warning("signed-contract: refused — %s", "; ".join(problems))
        return _contract_error(400, "; ".join(problems))

    # Read the uploaded PDF BEFORE rendering anything: a corrupt upload is the
    # caller's fault (400), not a render failure (502), and the two get paged
    # very differently.
    try:
        reader = pypdf.PdfReader(io.BytesIO(proposal_bytes))
        proposal_pages = list(reader.pages)
    except Exception as exc:  # noqa: BLE001
        log.warning("signed-contract: proposal_pdf is not a readable PDF (%s: %s)",
                    type(exc).__name__, exc)
        return _contract_error(400, "proposal_pdf is not a readable PDF")
    if not proposal_pages:
        return _contract_error(400, "proposal_pdf has no pages")

    # WHICH PAGE CARRIES THE BLOCK IS A PROPERTY OF THE DRAFT, NOT OF THE UPLOAD.
    # `proposal_id` IS the draft id — the portal passes the same string to
    # /api/admin/proposal-pdf?draft_id= — so the payload that BUILT this PDF is
    # readable here, and it is the only thing that knows both which template was
    # filled and whether a cover letter was prepended in front of it. Read at the
    # same revision the PDF was rendered at, for the same reason that endpoint
    # takes one: the live draft may have moved on since the customer opened it.
    draft_id = str(cert.get("proposal_id") or "")
    rev_no = cert.get("revision_no")
    try:
        row = (drafts.get_revision(draft_id, int(rev_no)) if rev_no
               else drafts.load_draft(draft_id))
    except Exception as exc:  # noqa: BLE001
        log.exception("signed-contract: could not read proposal %s (%s: %s)",
                      _log_safe(draft_id), type(exc).__name__, exc)
        return _contract_error(
            502, "We could not look up the proposal this signature belongs to. "
                 "Nothing was signed; please try again shortly.")
    if not row:
        log.warning("signed-contract: no draft/revision on file for proposal %s revision %s",
                    _log_safe(draft_id), _log_safe(rev_no))
        return _contract_error(
            400, "We have no proposal on file under that id, so there is no form to sign.")

    payload = (row.get("data") or {}).get("proposal_payload")
    if not (isinstance(payload, dict) and payload.get("values")):
        log.error("signed-contract: proposal %s has no generated proposal_payload — "
                  "cannot tell which template was filled", _log_safe(draft_id))
        return _contract_error(
            502, "This proposal has no generated document on file, so we cannot tell which "
                 "form was signed. Nothing was signed.")

    work_type = payload.get("work_type")
    audience = payload.get("audience")
    try:
        signable = acceptance_signature.template_has_acceptance_block(work_type, audience)
    except acceptance_signature.AcceptanceError as exc:
        log.warning("signed-contract: refused proposal %s — %s", _log_safe(draft_id), exc)
        return _contract_error(400, str(exc))
    if not signable:
        # NAMED, not a code. The customer is on an "approving…" spinner and the
        # portal renders this sentence unchanged.
        log.info("signed-contract: %s/%s has no acceptance block — refusing proposal %s",
                 _log_safe(work_type), _log_safe(audience), _log_safe(draft_id))
        return _contract_error(
            400, "This proposal form has no signature line on it — only Treadwell's "
                 "direct-to-owner proposals carry one — so it cannot be signed as a contract. "
                 "Send us a message in this project's thread and we will get you a signable copy.")

    # The cover letter is page 1 of the proposal's own bytes when it is on, so the
    # form is index 1 rather than 0. `verify_acceptance_page` re-derives this from
    # the document and refuses if the two disagree.
    page_index = 1 if payload.get("cover_letter_enabled") else 0

    # The SAME field shaping the certificate used: one cleaner, one money format.
    # A second one here is how the total on the contract comes to disagree with
    # the total on the approval row.
    fields = certificate_writer.certificate_fields(cert)
    try:
        signed = acceptance_signature.sign_acceptance_page(
            proposal_bytes, page_index,
            signer_name=fields["signer_name"],
            date_text=acceptance_signature.acceptance_date(fields["signed_at_central"]),
            total_text=fields["total"])
    except acceptance_signature.AcceptanceError as exc:
        # OUR sentence, written for a person — not library text. It names the page
        # it would not sign, which is the one fact an on-call needs.
        log.warning("signed-contract: refused to sign proposal %s at page %d (%s: %s)",
                    _log_safe(draft_id), page_index + 1, type(exc).__name__, exc)
        return _contract_error(502, str(exc))
    except Exception as exc:  # noqa: BLE001
        # Type AND message: "refused" on its own has cost an SSH session and a
        # container probe before.
        log.exception("signed-contract: signing failed for proposal %s (%s: %s)",
                      _log_safe(draft_id), type(exc).__name__, exc)
        return _contract_error(502, "render_failed")

    # CHECKED BEFORE A 200, not asserted in a test and hoped for in production.
    # The portal writes "signed" against a 200 from this route.
    signed_pages = len(pypdf.PdfReader(io.BytesIO(signed)).pages)
    if signed_pages != len(proposal_pages):
        log.error("signed-contract: signing proposal %s turned %d pages into %d",
                  _log_safe(draft_id), len(proposal_pages), signed_pages)
        return _contract_error(
            502, "The signed contract came back with a different number of pages than the "
                 "proposal it was made from. Nothing was signed.")

    name = re.sub(r"[^\x20-\x7e]", "_", str(cert.get("project_name") or "Treadwell"))
    return Response(content=signed, media_type="application/pdf",
                    headers={"Content-Disposition":
                             'inline; filename="' + name + ' - Signed Contract.pdf"'})


@app.post("/api/detect-work-type", response_model=DetectWorkTypeOut)
def api_detect_work_type(payload: DetectWorkTypeIn) -> DetectWorkTypeOut:
    """Called between Screen 1 and Screen 2 to pick the right tab."""
    epoxy_sf = (payload.system_1_sf or 0) + (payload.system_2_sf or 0)
    return DetectWorkTypeOut(
        work_type=detect_work_type(epoxy_sf, payload.polish_sf),
    )


class PriceIn(BaseModel):
    """Selections + quantities to price via the extracted 5.7 recipes.

    systems: [{"name": "<epoxy system>", "sf": 12000}, ...]   (1..N systems)
    polish_sf + polish flags (reno/grout/dye/joint_filler)
    coves:   [{"option": "Epoxy 4\"", "lf": 250, "quartz": false}, ...]
    """
    systems: list = Field(default_factory=list)
    polish_sf: float = 0
    polish: Dict[str, Any] = Field(default_factory=dict)
    coves: list = Field(default_factory=list)
    extras: list = Field(default_factory=list)   # custom material lines: [{"label","qty","unit_price"}] or [{"label","amount"}]
    bulk_discount: bool = False   # Kyle's D41 toggle — swaps 6 materials to bulk rates
    sales_tax_rate: float = 0.09475   # combined sales-tax rate (on material) if taxable
    remodel_rate: float = 0       # KS remodel rate on labor/service — caller-supplied full combined
                                   # rate for the job site (state+county+city+special district; see
                                   # backend/reference_tax.py). Confirmed unreached by any live
                                   # frontend caller as of 2026-09 — the sheet-formula path is what's
                                   # actually live for Epoxy/Polish/Gyp/Combo.
    taxable: bool = True
    remodel: bool = False
    full_bid: bool = False        # also compute labor+markup+bond -> Total Base Bid
    labor: Dict[str, Any] = Field(default_factory=dict)   # crews/rate/markup overrides (manual)
    # Optional ALTERNATE (recommended) system — priced as a second, independent
    # bid with the SAME tax/labor params. Empty alternate_systems => no alternate.
    alternate_systems: list = Field(default_factory=list)
    alternate_coves: list = Field(default_factory=list)
    alternate_polish_sf: float = 0
    alternate_polish: Dict[str, Any] = Field(default_factory=dict)
    alternate_label: str = ""


def _price_bundle(payload: PriceIn, systems_in: list, coves_in: list,
                  polish_sf: float, polish_flags: Dict[str, Any]) -> Dict[str, Any]:
    """Price one bundle of selections (systems + polish + coves + extras) into the
    sheet's Material Total and (optionally) a Total Base Bid. Shared by the base
    bid and the alternate-system bid so both use identical tax/labor params."""
    material = 0.0
    systems = []
    for s in (systems_in or []):
        r = pricing.compute_system(s.get("name"), s.get("sf") or 0,
                                   bulk_discount=payload.bulk_discount)
        systems.append(r)
        material += r["material"]

    polish = None
    if polish_sf:
        pf = polish_flags or {}
        polish = pricing.compute_polish(
            polish_sf,
            reno=bool(pf.get("reno")), grout=bool(pf.get("grout")),
            dye=bool(pf.get("dye")), joint_filler=bool(pf.get("joint_filler")),
        )
        material += polish["material"]

    coves = []
    for c in (coves_in or []):
        r = pricing.compute_cove(c.get("option"), c.get("lf") or 0,
                                 quartz_system=bool(c.get("quartz")))
        coves.append(r)

    # Roll up to the sheet's Material Total (D40 sub -> +D42 shipping -> D43),
    # including the per-system patch line (epoxy SF * 0.10).
    patch_sf = sum((s.get("sf") or 0) for s in (systems_in or []))
    cove_total = sum(c["material"] for c in coves)
    polish_total = polish["material"] if polish else 0.0

    # Custom material lines ("Super Stick", "Floor Graphic", + edge-case adds):
    # amount = qty * unit_price (the sheet's =B*C spare rows), or a direct amount.
    extras = []
    extras_total = 0.0
    for e in (payload.extras or []):
        try:
            if e.get("amount") is not None:
                amt = float(e.get("amount") or 0)
                qty = e.get("qty"); up = e.get("unit_price")
            else:
                qty = float(e.get("qty") or 0)
                up = float(e.get("unit_price") or 0)
                amt = qty * up
        except (TypeError, ValueError):
            continue
        amt = round(amt, 2)
        if not amt:
            continue
        extras.append({"label": (e.get("label") or "").strip() or "Material",
                       "qty": qty, "unit_price": up, "amount": amt})
        extras_total += amt

    roll = pricing.roll_up(systems, cove_total=cove_total,
                           polish_total=polish_total, patch_sf=patch_sf,
                           extras_total=extras_total)
    mt = roll["material_total"]

    sales_tax = math.ceil(mt * payload.sales_tax_rate) if (payload.taxable and payload.sales_tax_rate) else 0

    resp = {
        "systems": systems, "polish": polish, "coves": coves,
        "extras": extras, "extras_total": round(extras_total, 2),
        "patch": round(patch_sf * pricing.EPOXY_PATCH_RATE, 2),
        **roll,
        "sales_tax": sales_tax,
    }

    if payload.full_bid:
        lb = payload.labor or {}
        crews = lb.get("crews")
        crews = [tuple(c) for c in crews] if crews else None
        resp["full_bid"] = pricing.compute_full_bid(
            mt, patch_sf,
            crews=crews, labor_rate=lb.get("labor_rate", 33.0),
            day_hours=lb.get("day_hours", 8), travel_hours=lb.get("travel_hours", 0),
            prevailing_wage=lb.get("prevailing_wage", False), demo_sf=lb.get("demo_sf", 0),
            local=lb.get("local", True), super_pct=lb.get("super_pct", 0.03),
            soft_pct=lb.get("soft_pct", 0.13), contingency=lb.get("contingency", 0),
            # No hard_bid since 2026-10-03: a caller still sending labor.hard_bid is ignored.
            taxable=payload.taxable,
            sales_tax_rate=payload.sales_tax_rate, remodel=payload.remodel,
            remodel_rate=payload.remodel_rate or 0.0,
            fees=lb.get("fees", 0), bond_pct=lb.get("bond_pct", 0),
        )
    else:
        resp["grand_total"] = round(mt + sales_tax, 2)
    return resp


class DistanceIn(BaseModel):
    address: str = ""
    city: str = ""
    state: str = ""
    zip: str = ""
    # The intake's county ("Sedgwick County, KS", or a tax-picker city row "Overland Park, KS"). Only
    # /api/distance reads it, as the last way to place a job with no street (distance.approx_point);
    # /api/county ignores it. Optional, so a body without it means what it always did.
    county: str = ""


@app.post("/api/distance")
def api_distance(payload: DistanceIn, request: Request) -> Dict[str, Any]:
    """Driving miles from the Olathe office to the job address (server-side; US Census geocoder +
    OSRM by default, Google Routes first when GOOGLE_MAPS_API_KEY is set).

    ALWAYS 200. Every case that cannot produce a real figure -- address not found, a service slow
    or down, address too thin, rate limit -- answers `{ok: false, miles: null,
    reason}` and the Labor step asks the estimator to type the miles. Nothing here is a guess.

    NO STREET (Hanz, 2026-10-22): a zip, a city + state or a county is enough. The job is measured
    to that one's centre (Census Gazetteer, bundled), still by road, and `precision` (street | zip |
    city | county) and `measured_to` say so, so the page can call the figure approximate.

    PERMISSION. Any signed-in user (the auth gate above); no tab owns this route and it is NOT in
    nav_access.TABS on purpose: the estimate step that calls it is read by every estimator
    mid-bid, and a per-tab gate would silently blank the distance halfway through a bid (the same
    reasoning nav_access records for /api/library/items). A sync handler, so FastAPI runs it in
    the threadpool and a slow Google answer never holds the event loop."""
    bucket = getattr(request.state, "user_email", None) or "anon"
    if distance.rate_limited(bucket):
        return {"ok": False, "miles": None, "reason": "busy", "office": distance.OFFICE_LABEL}
    return distance.lookup(payload.address, payload.city, payload.state, payload.zip, payload.county)


@app.post("/api/county")
def api_county(payload: DistanceIn, request: Request) -> Dict[str, Any]:
    """The county (and incorporated city) a job address sits in, from the US Census geocoder, so the
    intake's County remodel tax box can fill itself (Hanz, 2026-10-13).

    ALWAYS 200, never raises: every case that cannot produce a real answer -- address too thin, no
    match, a service slow or down, rate limit -- is `{ok: false, reason}` and the page leaves the box
    as it was. Same permission rule as /api/distance: any signed-in user (the auth gate above), no
    tab owns it, and it is deliberately not in nav_access.TABS, because the intake that calls it is
    open to every estimator. Its own rate counter (bucket "county:<user>") so a burst of county
    lookups can never use up the distance lookup's allowance. A sync handler, so the threadpool
    carries a slow Census answer."""
    who = getattr(request.state, "user_email", None) or "anon"
    if distance.rate_limited("county:" + who):
        return {"ok": False, "county": "", "state": "", "fips": "", "place": "", "place_sure": True,
                "reason": "busy"}
    return distance.county_lookup(payload.address, payload.city, payload.state, payload.zip)


class AddressSuggestIn(BaseModel):
    # Any, not str: whatever arrives is turned into text by address_suggest.clean, so a body with a
    # number or a null in it is answered like any other and never a 422.
    q: Any = ""


@app.post("/api/address-suggest")
def api_address_suggest(payload: AddressSuggestIn, request: Request) -> Dict[str, Any]:
    """House-numbered suggestions for the intake's Address box from the US Census geocoder, for the
    numbers OpenStreetMap lacks (Hanz, 2026-11-05: "there are some addresses that are missing").
    js/address-lookup.js asks only when the text starts with a house number and a street and Photon
    had no row with that number. See backend/address_suggest.py.

    ALWAYS 200, never raises: `{ok, rows, reason}`, rows [] whenever there is nothing to show (thin,
    not_found, error, busy). Same permission rule as /api/county: any signed-in user (the auth gate
    above), no tab owns it and it is deliberately not in nav_access.TABS, because the intake that
    calls it is open to every estimator. A cached answer is returned BEFORE the rate limit, so a
    repeat costs nothing; a new question spends its own bucket ("addr:<user>"), never the distance
    or county allowance. A sync handler, so the threadpool carries the Census wait."""
    try:
        hit = address_suggest.cached(payload.q)
        if hit is not None:
            return hit
        who = getattr(request.state, "user_email", None) or "anon"
        if distance.rate_limited("addr:" + who):
            return {"ok": False, "rows": [], "reason": "busy"}
        return address_suggest.suggest(payload.q)
    except Exception as exc:  # noqa: BLE001 -- a convenience: never a 500
        log.warning("address suggest route failed: %s", type(exc).__name__)
        return {"ok": False, "rows": [], "reason": "error"}


@app.post("/api/price")
def api_price(payload: PriceIn) -> Dict[str, Any]:
    """Compute MATERIAL pricing from selections — the tool's own pricing
    engine (replaces the estimate sheet's named-range formulas the browser
    can't evaluate, which is what shows #NAME? in the live preview).

    When `alternate_systems` is supplied, a SECOND independent bid is computed
    (Kyle's recommended alternate) using the same tax/labor params, and returned
    under `alternate_full_bid` + `alternate`. Omitting it leaves the response
    byte-for-byte the same as before (back-compat)."""
    resp = _price_bundle(payload, payload.systems, payload.coves,
                         payload.polish_sf, payload.polish)

    if payload.alternate_systems:
        alt = _price_bundle(payload, payload.alternate_systems, payload.alternate_coves,
                           payload.alternate_polish_sf, payload.alternate_polish)
        resp["alternate_full_bid"] = alt.get("full_bid")
        alt_sf = sum((s.get("sf") or 0) for s in payload.alternate_systems)
        resp["alternate"] = {
            "systems": alt["systems"], "coves": alt["coves"], "polish": alt["polish"],
            "material_total": alt["material_total"],
            "material_sub": alt["material_sub"],   # pre-shipping; injected into the alt xlsx tab
            "sales_tax": alt["sales_tax"],
            "label": (payload.alternate_label or "").strip()
                     or (payload.alternate_systems[0].get("name") if payload.alternate_systems else ""),
            "sf": alt_sf,
        }
    return resp


@app.get("/api/pricing/systems")
def api_pricing_systems(request: Request) -> Response:
    """The epoxy systems + cove options the tool can price (for the UI)."""
    payload = {"systems": pricing.list_systems(), "coves": pricing.list_cove_options()}
    return _versioned_json(request, payload, version=pricing.recipes_version())


@app.get("/api/sheets")
def api_list_sheets(request: Request) -> Response:
    """List every tab in the estimate template (powers Screen 2's tab bar)."""
    return _versioned_json(request, {"sheets": estimate_writer.list_sheet_names()},
                           version=_template_version())


@app.get("/api/named-expressions")
def api_named_expressions(request: Request) -> Response:
    """Workbook-wide defined names that HyperFormula needs registered
    so formulas referencing them (e.g. =AT_Clear_Satin_w_Grit) resolve."""
    return _versioned_json(request, {"names": estimate_writer.read_named_expressions()},
                           version=_template_version())


@app.get("/api/reference/tax-rate")
def api_tax_rate(city_state: str = "") -> Dict[str, Any]:
    """Server-side reference lookup for sales-tax rates. NOT exposed
    as one of the visible 16 sheets — pure reference data."""
    return reference_tax.lookup(city_state)


@app.get("/api/reference/counties")
def api_counties(state: str = "") -> Dict[str, Any]:
    """Searchable city + county list for the Remodel-Tax dropdown.
    Optional ?state=MO|KS filter. Cities come first and carry the FULL
    combined local rate (state+county+city+special district) — the one
    that's actually correct for a job inside that city's limits, per
    KDOR's destination-sourcing rule. Counties are the county-only floor
    rate, correct only for unincorporated land (see reference_tax.py).
    Key stays "counties" for backward compatibility with existing
    frontend callers; each row now carries a `kind` ("city"|"county").

    `ks_state_rate` rides along so the pickers can say the fallback rate
    out loud ("no county picked, so this falls back to the Kansas state
    rate of 6.5%") without a third copy of the number. It already lives
    in reference_tax.KS_STATE_RATE and in bid-model.js RATES.KS_STATE;
    serving it here is what let js/county-picker.js quote it while adding
    no table of its own."""
    return {"counties": reference_tax.list_tax_areas(state),
            "ks_state_rate": reference_tax.KS_STATE_RATE}


@app.get("/api/sheet/{sheet_name}")
def api_get_sheet(sheet_name: str, request: Request) -> Response:
    """Return every used cell on `sheet_name` so the UI can render it
    cell-for-cell (values, formulas, fills, fonts, merges, dropdowns).

    This is the heaviest endpoint (~2.1 MB raw for Epoxy). gzip middleware
    shrinks it ~95% and the ETag lets repeat loads revalidate as a 304.
    """
    try:
        payload = estimate_writer.read_sheet_grid(sheet_name)
    except KeyError:
        raise HTTPException(404, f"Sheet {sheet_name!r} not found")
    return _versioned_json(request, payload, version=f"{sheet_name}:{_template_version()}")


# ─── Project Info Sheet (the ops hand-off workbook) ────────────────────
def _deposit_requested(draft_id: str) -> Optional[bool]:
    """Has the customer been invoiced a deposit on this job?

    Deposits live in the portal's tables, not ours, so this is a proxy call —
    and a best-effort one. The estimator can flip B59 in the grid, so an
    unreachable portal must not stop the sheet from rendering.

    Returns None when we genuinely don't know (portal unreachable, or no portal
    row yet). That is NOT the same as "no deposit": returning False there wrote a
    hard "N" into B59, so a portal blip between opening the sheet and downloading
    it silently flipped a Y the estimator had seen. Unknown → leave B59 alone.
    """
    try:
        rows = (_portal("/api/admin/pipeline", "GET") or {}).get("proposals") or []
    except Exception as exc:  # noqa: BLE001
        log.info("info sheet: deposit lookup skipped (%s)", exc)
        return None
    for row in rows:
        if row.get("proposal_id") == draft_id:
            return bool(row.get("deposit_requested_at")
                        or (row.get("deposit_status") or "").lower() in
                        ("requested", "invoiced", "submitted", "received", "paid"))
    return None      # never published to the portal — no deposit answer to give


def _info_sheet_prefill(draft_id: str) -> Dict[str, Any]:
    draft = drafts.load_draft(draft_id)
    if not draft:
        raise HTTPException(404, "Draft not found")
    return info_sheet_writer.build_prefill(
        draft, deposit_requested=_deposit_requested(draft_id))


@app.get("/api/info-sheet/{draft_id}")
def api_info_sheet(draft_id: str, request: Request) -> Dict[str, Any]:
    """The hand-off workbook for one project: every visible tab, with the cells
    we can answer from the estimate already merged in.

    All five tabs ship in one response rather than a tab at a time. They are
    ~630 cells in total, and the grid has to register them all with its formula
    engine before first paint anyway — the Invoice alone holds twenty
    references into SOV and six into the Info Sheet, so a lazily-fetched tab
    would compute wrong until its neighbours arrived.

    No ETag: the payload mixes a template-derived grid with a per-draft prefill,
    so a whole-response ETag would be wrong. If it ever needs one, the split is
    a cacheable /template endpoint plus a small per-draft prefill.
    """
    draft_id = _safe_id(draft_id)
    return info_sheet_writer.read_workbook(_info_sheet_prefill(draft_id))


class InfoSheetIn(BaseModel):
    draft_id: str
    # What the estimator has on screen RIGHT NOW. The page also autosaves these
    # onto the draft, but that PUT is debounced 2.5 s and every keystroke restarts
    # the timer — so a download one second after the last edit would rebuild from
    # a draft that has not caught up, and hand over a workbook missing the market
    # segment and job number just typed. Sending them with the request removes the
    # race; `None` (an older page build) falls back to the saved draft.
    info_cell_values: Optional[Dict[str, Any]] = None
    # The estimator's insert/delete row and column edits, same three-state
    # contract: None means an older page build sent nothing, so fall back.
    info_tab_structs: Optional[list] = None


@app.post("/api/info-sheet/generate")
def api_info_sheet_generate(payload: InfoSheetIn, request: Request) -> Dict[str, Any]:
    """Build the .xlsx: prefill, then whatever the estimator typed over it."""
    draft_id = _safe_id(payload.draft_id)
    draft = drafts.load_draft(draft_id)
    if not draft:
        raise HTTPException(404, "Draft not found")
    data = draft.get("data") or {}

    prefill = info_sheet_writer.build_prefill(
        draft, deposit_requested=_deposit_requested(draft_id))
    overrides = payload.info_cell_values
    if not isinstance(overrides, dict):
        saved = data.get("info_cell_values")
        overrides = saved if isinstance(saved, dict) else {}
    structs = payload.info_tab_structs
    if not isinstance(structs, list):
        saved_ops = data.get("info_tab_structs")
        structs = saved_ops if isinstance(saved_ops, list) else []
    content = info_sheet_writer.fill_info_sheet(prefill, overrides, tab_structs=structs)

    name = str(data.get("project_name") or "project").replace(" ", "_")[:80]
    token = _cache_file(
        content, f"{name}_info_sheet.xlsx",
        XLSX_MEDIA_TYPE)

    # The job number is typed here for the first time in the whole tool, but the
    # deposit invoice already reads `job_number` off the draft. Mirror it back so
    # accounting's two documents agree without anyone re-typing it.
    #
    # Persist the cells alongside it. `save_draft` replaces the whole `data` blob,
    # so writing job_number on its own would be undone moments later by the page's
    # own debounced PUT of a localStorage copy that predates this call — and the
    # returned `job_number` lets the page adopt it so its next PUT carries it too.
    #
    # B14 only means "job number" in the pristine template. Insert a row above
    # it and the estimator's entry lives at B15, so a hardcoded lookup misses,
    # `job_number` never reaches the draft, and the deposit invoice ships blank
    # while the button still says "Downloaded".
    b14 = info_sheet_writer.resolve_addr("B14", structs)
    typed = overrides.get(f"Info Sheet!{b14}") if b14 else None
    job_no = str(typed or prefill.get("B14") or "").strip()
    merged = {**data}
    if isinstance(payload.info_cell_values, dict):
        merged["info_cell_values"] = payload.info_cell_values
    if isinstance(payload.info_tab_structs, list):
        merged["info_tab_structs"] = payload.info_tab_structs
    if job_no:
        merged["job_number"] = job_no
    if merged != data:
        try:
            drafts.save_draft(draft_id, merged, owner_email=_user_email(request))
        except Exception as exc:  # noqa: BLE001 — never block the download
            log.warning("info sheet: draft write-back failed: %s", exc)

    drafts.log_event(draft_id, _user_email(request), "info_sheet_generated",
                     {"job_number": job_no})
    return {"xlsx_download_url": f"/api/file/{token}", "job_number": job_no}


_AUTOFILL_SYSTEM_PROMPT = (
    "You're an assistant for Treadwell, a Kansas City commercial epoxy/"
    "polish flooring contractor. Given a project's intake summary + lead "
    "notes, fill in EVERYTHING you can reasonably infer to save the "
    "estimator time. The estimator can override any value.\n\n"
    "Return STRICT JSON only (no markdown fences). Top-level shape:\n"
    "{\n"
    '  // ─── Estimate-sheet cells (Yes/No flags) ───────────\n'
    '  "Epoxy!B4":  "Yes|No",   // Local? Address within ~70mi of KC, MO\n'
    '  "Epoxy!D5":  "Yes|No",   // Prevailing Wage? (public funding)\n'
    '  "Epoxy!B6":  "Yes|No",   // Taxable? (default Yes unless exempt cert mentioned)\n'
    '  "Epoxy!D6":  "Yes|No",   // Remodel tax (often Yes if user has remodel exemption)\n'
    '  "Epoxy!B9":  "<date M/D/YY>", // Drawings dated — ONLY if a drawing/spec date is in the notes\n'
    '  "Epoxy!B10": "New|Reno", // New construction vs renovation\n'
    "\n"
    '  // ─── Proposal narrative fields (free text for the docx) ───\n'
    '  "system_name":     "<one-line Treadwell system name>",   // e.g. "Treadwell Macro Flake Single Broadcast"\n'
    '  "texture":         "<one or two words>",                 // e.g. "Orange Peel"  or  "Smooth"\n'
    '  "scope_notes":     "<one paragraph, 2-4 sentences>",     // Demo plan + prep + install\n'
    '  "schedule_notes":  "<one short sentence>",               // "Assumes all areas available at one time, approx. N weeks to complete full scope"\n'
    '  "exclusions":      "<comma-separated list of standard exclusions>", // multi-layer demo, FF&E moving, etc.\n'
    "\n"
    '  // ─── Intake: the contact\'s company (the Company box) ───\n'
    '  "contact_company": "<company name as the notes spell it>", // ONLY if named outright, else OMIT\n'
    "\n"
    '  // ─── Reasoning trail (auditability) ─────────────────\n'
    '  "reasoning": {"<key>": "<short why-this-value>", ...}\n'
    "}\n"
    "\n"
    "Rules:\n"
    "- ALWAYS fill all 6 flag cells (B4, D5, B6, D6, B9, B10) unless\n"
    "  the value is truly indeterminate from BOTH the notes AND the\n"
    "  defaults below. For a flag, you should NEVER return null/empty\n"
    "  if the notes contain any signal at all.\n"
    "- Triggers for each flag — fill if you see ANY of these signals:\n"
    "    Epoxy!D5 (Prevailing Wage) = Yes if notes mention: 'prevailing\n"
    "      wage', 'public funded', 'state-funded', 'bond-funded',\n"
    "      'federal funds', 'school district', 'municipality', 'gov't'.\n"
    "    Epoxy!B6 (Taxable) = No if notes mention: 'tax exempt',\n"
    "      'sales tax exemption', 'exempt cert', 'nonprofit', 'school\n"
    "      district + exemption'. Else default Yes.\n"
    "    Epoxy!D6 (Remodel tax) = Yes if notes mention: 'remodel\n"
    "      exemption', 'capital improvement exempt'. Else No.\n"
    "    Epoxy!B9 (Drawings dated) = the M/D/YY date if notes mention\n"
    "      'drawings dated X', 'spec X', 'plans dated X'. Else OMIT.\n"
    "    Epoxy!B10 (New/Reno) = Reno if notes mention: 'renovation',\n"
    "      'redo', 'replace existing', 'remodel', 'demo existing',\n"
    "      'refurbish'. Else New.\n"
    "- Conservative DEFAULTS for when notes are silent on a flag:\n"
    "  Taxable=Yes, Prevailing Wage=No, Remodel=No, B10=New.\n"
    "- Do NOT return Epoxy!B5 (Hard Bid?). Treadwell no longer applies a\n"
    "  hard-bid discount, so a competitive bid sets no cell.\n"
    "- DO NOT touch SF/LF quantities — the estimator types those in intake "
    "and those are authoritative.\n"
    "- For system_name + texture, infer from product mentions ('Macro "
    "Flake', 'Polish', 'Decorative Quartz', etc.). If the project is "
    "Polish, use 'Standard Sheen with Salt & Pepper Aggregate Exposure'.\n"
    "- scope_notes should reuse Treadwell's standard phrasing: "
    "'Demo (one layer of) existing flooring and place in dumpster provided "
    "by owner. Prepare substrate via mechanical means (grinding or shot "
    "blasting). Prep minor cracks and non-moving joints. Install <System>.'\n"
    "- exclusions should be the standard Treadwell list: 'Multiple layers "
    "of floor to be removed (change order required), Moving of "
    "Furniture/Fixtures, Touch-Up Paint, Excessive Patching (skim coating "
    "& more than 1 bag per 1,000 sf), Demo of Existing Floor/Glue/Etc., "
    "Weekend or night work, Credit for Unused mobilizations'.\n"
    "- schedule_notes: estimate duration from SF — ≤5k SF: 1 week, ≤15k: "
    "2 weeks, ≤30k: 3 weeks, >30k: 4+ weeks.\n"
    "- contact_company: ONLY when the notes name the company the contact\n"
    "  works for outright (a signature line, 'Pat Owner, Acme Builders',\n"
    "  'from Acme Builders'), copied as the notes spell it. Never guess it:\n"
    "  not from an email address or its domain, not from the project's\n"
    "  name, a city or a product. If the notes do not name it, OMIT the key.\n"
    "- reasoning: one short phrase per filled key citing the source in notes."
)


# --- The environment the untrusted subprocess is allowed to see -------------
#
# Layer 2 of the autofill hardening (layer 1 is `--tools ""`; see the SECURITY
# block in `_autofill_via_cli`). A child process inherits our whole environment
# by default, and ours is where every credential in this app lives — there is no
# `.env` file inside the image (`.dockerignore` excludes it), so `env` IS the
# secret store. Most valuable of them is SUPABASE_SERVICE_ROLE_KEY, which
# bypasses RLS on the production database the customer portal shares.
#
# Layer 1 already means nothing in that session can read an environment
# variable. This exists so that if layer 1 is ever removed — a flag dropped in a
# refactor, a CLI default changing under us — the blast radius is one Claude
# token rather than Dropbox, the portal's SERVICE_TOKEN and the database.
#
# Scrub by NAME PATTERN rather than an explicit denylist so a credential added
# later is covered without anyone remembering this list exists. Verified
# complete against every secret the backend reads today, and pinned by
# `test_autofill_tool_isolation.py::test_no_app_credential_reaches_the_subprocess`.
_CLI_ENV_SECRET_HINTS = ("TOKEN", "SECRET", "KEY", "PASSWORD", "PASSWD",
                         "CREDENTIAL", "DATABASE_URL", "DSN")

# Kept despite matching a hint above: these are how the CLI authenticates. Drop
# CLAUDE_CODE_OAUTH_TOKEN and autofill stops working on prod (see the `--bare`
# warning below — same failure, different cause). ANTHROPIC_* are kept so the
# child's auth resolution is byte-identical to today's, rather than changing
# which credential wins as a side effect of a security fix.
_CLI_ENV_KEEP = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY",
                 "ANTHROPIC_AUTH_TOKEN")


def _cli_env() -> Dict[str, str]:
    """Our environment minus anything named like a credential.

    A subtraction, not an allowlist: PATH, HOME, SystemRoot, TMPDIR, the proxy
    vars and everything else node needs pass through untouched. An allowlist
    would be tighter but would break the CLI on the first host with an
    environment we didn't predict, and this runs on the 60-second Autofill
    button in production.
    """
    return {
        k: v for k, v in os.environ.items()
        if k in _CLI_ENV_KEEP
        or not any(hint in k.upper() for hint in _CLI_ENV_SECRET_HINTS)
    }


def _claude_ran(returncode: int, out: str, err: str) -> None:
    """The Claude sign-in's System alert for the admin (#977, system_alerts.claude_ran): a refused
    sign-in raises it, a run that worked ends it. Never raises."""
    try:
        import system_alerts
        system_alerts.claude_ran(returncode, out, err)
    except Exception as exc:  # noqa: BLE001 - the alert is not worth the request
        log.warning("system alert claude not noted (%s)", type(exc).__name__)


def _autofill_via_cli(user_input: str,
                      system_prompt: str = _AUTOFILL_SYSTEM_PROMPT, *,
                      model: Optional[str] = None, timeout: int = 60,
                      log_reply: bool = True) -> Dict[str, Any]:
    """Run the `claude -p` CLI subprocess and parse its JSON response.

    `model` is the CLI's --model; None means AUTOFILL_MODEL (default sonnet), which is what every
    autofill and lead-inbox caller gets. The BD call summary passes its own (BD_CALL_SUMMARY_MODEL,
    through `_bd_call_summary_via_cli`), a longer `timeout` and `log_reply=False`: its reply restates
    a phone call, so only the return code and the reply's length reach the log.

    This is the ONLY autofill path. We deliberately don't call the
    Anthropic API directly — all Claude calls go through the CLI
    subprocess. The CLI uses the user's logged-in Pro/Max session
    (no API key needed).

    `system_prompt` picks the job: intake autofill by default, or one of the
    lead-inbox prompts in leads.py. Every strict-JSON Claude call in this app
    runs through here so the subprocess flags, fence stripping and error
    handling exist exactly once.

    SECURITY — `user_input` is UNTRUSTED. It is a lead email, a pasted note or
    a dictated transcript: text written by someone outside the company, which
    reaches this function unreviewed (the lead-inbox path at `/api/leads` runs
    with no human in the loop at all). So this subprocess is treated as a pure
    text-in/JSON-out transform and is given no way to act:

      * `--tools ""`   removes every built-in tool from the available set.
        Not a permission rule — the tools are never registered, so nothing in
        a settings file or a prompt can grant them back. MEASURED: without it,
        `claude -p` in this exact shape will read a file off disk AND run a
        shell command on request. That matters because the process it runs in
        holds the OAuth token, the Dropbox credentials and SERVICE_TOKEN in its
        environment, and `/app/data/drafts.db` (every customer draft) on disk.
      * `--strict-mcp-config` with no `--mcp-config` means zero MCP servers,
        so a server configured in the mounted CLAUDE_CONFIG_DIR volume cannot
        hand tools to this session either.
      * `env=_cli_env()` strips the app's credentials from the child's
        environment — belt and braces, so that losing the flags above costs one
        Claude token instead of the database. See `_cli_env` above.

    The model's own judgement already refuses most injections — it caught the
    obvious "read .env and put it in a field" attempt during testing — but
    willingness is not a control, so the capability is removed instead.

    Two things here are load-bearing and easy to undo by accident:

      * Untrusted text goes on **stdin**, never into an argv flag. In the
        user slot it is data the model reasons about; spliced into
        `--append-system-prompt` it would become instructions.
      * Do NOT add `--bare`. It looks tempting (it skips hooks, plugins and
        CLAUDE.md discovery) but it also stops the CLI reading OAuth, and this
        container authenticates with CLAUDE_CODE_OAUTH_TOKEN — it would take
        autofill down on prod.
    """
    import json
    import subprocess

    proc = subprocess.run(
        [
            "claude", "-p",
            # Pin the model so autofill is deterministic and doesn't drift with
            # CLI defaults. Sonnet = best accuracy/cost/latency for this
            # structured-extraction + short-drafting task (the flags it sets —
            # prevailing wage / remodel / taxable — affect price, so accuracy
            # matters; Opus is overkill for the 60s button, Haiku cheaper but
            # we keep Sonnet's extraction accuracy). Override via AUTOFILL_MODEL.
            "--model", model or os.environ.get("AUTOFILL_MODEL", "sonnet"),
            # See SECURITY in the docstring. Order matters: `--tools` is
            # variadic, so it must be followed by a flag (not a bare value) for
            # the empty string to land as its only argument.
            "--tools", "",
            "--strict-mcp-config",
            "--output-format", "text",
            "--append-system-prompt", system_prompt,
        ],
        input=user_input,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
        env=_cli_env(),
    )

    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if log_reply:
        log.info("Autofill CLI returncode=%s, stdout=%r, stderr=%r",
                 proc.returncode, out[:300], err[:300])
    else:
        log.info("Claude CLI returncode=%s, stdout %s chars, stderr %s chars",
                 proc.returncode, len(out), len(err))

    # A refused sign-in stops every Claude feature until a new token is set: one System alert for
    # the admin per outage (#977); a run that worked ends it.
    _claude_ran(proc.returncode, out, err)
    if proc.returncode != 0:
        raise RuntimeError(
            f"claude CLI exited with code {proc.returncode}. "
            f"stderr: {err[:200] if log_reply else '(not shown)'}"
        )
    if not out:
        raise ValueError("claude CLI returned empty stdout. "
                         f"stderr: {err[:200] if log_reply else '(not shown)'}")

    # Strip ```json fences
    if out.startswith("```"):
        out = out.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    # Sometimes Claude prefixes prose before the JSON; jump to first {
    brace = out.find("{")
    if brace > 0:
        out = out[brace:]
    return json.loads(out)


# ─── Autofill rate limit (per project) ────────────────────────────────
# `/api/autofill` runs the PAID Claude CLI (~20-30s). Cap it at N runs per
# window, counted per project (the client sends `X-Project-Id: <draftId>`).
# The button-disable on the client already stops ordinary double-clicks; this
# is the cost backstop. Single uvicorn worker (Dockerfile: --workers 1) → the
# in-memory dict is shared across requests, so no external store is needed.
_AUTOFILL_RATE_MAX    = 3
_AUTOFILL_RATE_WINDOW = 300   # seconds (5 minutes)
_AUTOFILL_HITS: Dict[str, list] = {}   # bucket(project id) -> [timestamps]


def _autofill_bucket(request: Request) -> str:
    """Rate bucket = authenticated email (+ project id). Keying on the email
    from the verified token (not just the client-controlled X-Project-Id header)
    stops a user from bypassing the cap by spoofing project ids, while still
    giving each project its own budget."""
    email = getattr(request.state, "user_email", None) or "anon"
    pid = (request.headers.get("x-project-id") or "").strip()
    return f"{email}|{pid}" if pid else email


def _autofill_rate_retry(bucket: str) -> int | None:
    """If `bucket` is at its limit, seconds until a slot frees up; else None."""
    now = time.time()
    hits = [t for t in _AUTOFILL_HITS.get(bucket, []) if now - t < _AUTOFILL_RATE_WINDOW]
    _AUTOFILL_HITS[bucket] = hits
    if len(hits) >= _AUTOFILL_RATE_MAX:
        return max(1, int(_AUTOFILL_RATE_WINDOW - (now - min(hits))))
    return None


def _autofill_rate_record(bucket: str) -> None:
    _AUTOFILL_HITS.setdefault(bucket, []).append(time.time())


def _autofill_rate_refund(bucket: str) -> None:
    """Give back the most recent slot — used when a run fails, so errors don't
    burn the project's budget."""
    if _AUTOFILL_HITS.get(bucket):
        _AUTOFILL_HITS[bucket].pop()


def _ai_rate_limited(retry: int, what: str) -> JSONResponse:
    """The 429 body for the other AI-backed buttons (lead prequalify). Same
    limiter and constants as autofill; `what` names the button the estimator
    actually pressed so the message isn't about a feature they didn't use."""
    return JSONResponse(
        status_code=429,
        headers={"Retry-After": str(retry)},
        content={
            "ok": False, "rate_limited": True, "retry_after_seconds": retry,
            "error": f"{what} limit reached (max {_AUTOFILL_RATE_MAX} per "
                     f"{_AUTOFILL_RATE_WINDOW // 60} min). "
                     f"Try again in ~{math.ceil(retry / 60)} min.",
        },
    )


def _without_hard_bid_flags(data: Any) -> Any:
    """The AI's answer minus any Hard Bid? cell (estimate_writer.HARD_BID_FLAG_CELLS) and its
    reasoning line. The prompt no longer asks for one; this is for a model that answers anyway,
    so the banner never reports a switch the tool has removed (Hanz, 2026-10-03). The workbook
    and the screen both refuse the cell on their own -- this keeps it out of the reply too."""
    if not isinstance(data, dict):
        return data

    def is_flag(key: Any) -> bool:
        sheet, _, addr = str(key).partition("!")
        return (bool(addr) and estimate_writer.HARD_BID_FLAG_CELLS.get(sheet)
                == estimate_writer.canonical_cell_addr(addr))

    out = {k: v for k, v in data.items() if not is_flag(k)}
    if isinstance(out.get("reasoning"), dict):
        out["reasoning"] = {k: v for k, v in out["reasoning"].items() if not is_flag(k)}
    return out


def _words(text: Any) -> str:
    """Text as its lower-case words between single spaces, padded, so one name can be looked for in
    another text word for word: "Acme" is not in "acmebuilders.example.com"."""
    return " " + " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower())) + " "


# Email and web addresses in lead notes: a domain is not the company named outright, so they are taken
# out before the company is looked for ("Brightwater" off jo@brightwater.com is the domain guess).
# Word by word, with no regular expression: the notes are pasted text, and a pattern like \S+@\S+ runs
# in quadratic time on a long run of punctuation (CodeQL py/polynomial-redos).
_ADDRESS_TLDS = frozenset(("com", "net", "org", "us", "co", "io", "biz", "info", "edu", "gov",
                           "construction", "build"))
_DOMAIN_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789.-")


def _is_domain(piece: str) -> bool:
    """brightwater.com, mail.acme.build: labels joined by dots, ending in a known top-level name."""
    labels = piece.strip(".-").split(".")
    return len(labels) > 1 and labels[-1] in _ADDRESS_TLDS and all(labels)


def _without_addresses(notes: Any) -> str:
    """The notes with every email address, web address and bare domain left out: a word holding "@",
    "://" or "www." goes whole, and any run of domain characters inside a word that reads as a domain
    goes too ("(brightwater.com)." keeps nothing of the domain)."""
    kept = []
    for word in str(notes or "").split():
        low = word.lower()
        if "@" in low or "://" in low or "www." in low:
            continue
        piece, pieces = [], []
        for ch in low + " ":
            if ch in _DOMAIN_CHARS:
                piece.append(ch)
                continue
            run = "".join(piece)
            pieces.append(" " if _is_domain(run) else run)
            pieces.append(ch)
            piece = []
        kept.append("".join(pieces))
    return " ".join(kept)


def _company_named_in(data: Any, notes: Any) -> Any:
    """The AI's answer with its `contact_company` (the intake's Company box, #1030) kept only when the
    notes name that company outright, word for word (case, spacing and punctuation aside), outside any
    email or web address. The prompt asks for exactly that; this is for a model that guesses anyway
    from an email domain, so that guess never reaches the page and the box stays blank (decided 9). A
    company dropped takes its reasoning line with it.

    It cannot tell a company from other words the notes do contain: a model that answers with the
    project's name, when the notes repeat it, gets through. Only the prompt stands against that, and a
    project named after its customer ("Project name / company") would make a guard here drop real
    answers."""
    if not isinstance(data, dict) or "contact_company" not in data:
        return data
    out = dict(data)
    raw = out.pop("contact_company")
    company = " ".join(raw.split()) if isinstance(raw, str) else ""
    named = _words(_without_addresses(notes))
    if company and _words(company).strip() and _words(company) in named:
        out["contact_company"] = company
    elif isinstance(out.get("reasoning"), dict):
        out["reasoning"] = {k: v for k, v in out["reasoning"].items() if k != "contact_company"}
    return out


@app.post("/api/autofill")
def api_autofill(payload: AutofillIn, request: Request) -> Any:
    """Infer Yes/No flags + system selections from lead notes via the
    local `claude -p` CLI. No Anthropic API key is used — the CLI
    handles auth via the user's logged-in Claude session.

    Guarded by a per-project rate limit (see `_autofill_*` helpers above)."""
    bucket = _autofill_bucket(request)

    # Rate limit — at most N runs per window for this project.
    retry = _autofill_rate_retry(bucket)
    if retry is not None:
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(retry)},
            content={
                "ok": False, "rate_limited": True, "retry_after_seconds": retry,
                "error": f"Autofill limit reached (max {_AUTOFILL_RATE_MAX} per "
                         f"{_AUTOFILL_RATE_WINDOW // 60} min for this project). "
                         f"Try again in ~{math.ceil(retry / 60)} min.",
            },
        )

    # Reserve a slot up front so concurrent calls can't overshoot the cap.
    _autofill_rate_record(bucket)

    user_input = (
        f"Project name: {payload.project_name or '(none)'}\n"
        f"Address: {payload.address or '(none)'}\n"
        f"City/State: {payload.city_state or '(none)'}\n"
        f"Notes: {payload.notes or '(none)'}\n"
    )

    try:
        data = _company_named_in(_without_hard_bid_flags(_autofill_via_cli(user_input)), payload.notes)
        return {"ok": True, "cell_values": data, "via": "cli"}
    except FileNotFoundError:
        _autofill_rate_refund(bucket)   # error → don't consume the project's budget
        return {
            "ok": False,
            "error": "`claude` CLI not on PATH. Install it from "
                     "https://claude.com/cli to enable Autofill.",
        }
    except Exception as exc:  # noqa: BLE001
        _autofill_rate_refund(bucket)
        log.warning("Autofill failed: %s", exc)        # detail to server log, not the client
        return {"ok": False, "error": "Autofill failed. Please try again."}


# The most a spoken account of one job can be worth reading. Matches leads._TEXT_CAP: nothing past
# this point makes the extraction better, it just makes the paid CLI call longer and gives an
# unbounded request body a way to cost real money.
_VERBAL_TRANSCRIPT_CAP = 15_000


@app.post("/api/polish/verbal-intake")
def api_verbal_intake(payload: VerbalIntakeIn, request: Request) -> Any:
    """Turn what an estimator just said about a job into intake fields.

    THE FOURTH PROMPT ON THE ONE AI PATH. Every strict-JSON Claude call in this app goes through
    `_autofill_via_cli`, so the subprocess flags, the fence stripping and the error handling exist
    once. This adds a prompt and a route and nothing else — a second subprocess or a direct API
    call would be the first break in that pattern.

    IT RETURNS, IT DOES NOT WRITE. The extraction comes back to the page, which fills the form the
    estimator is looking at and saves through the path that already owns the draft. A route that
    wrote straight into `polish_estimate` would be a second writer for an object the intake screen
    is mid-edit on, and the whole blob is PUT on every save.

    The rate limit is the same three-per-five-minutes as every other AI button here, and it is
    tight for this feature on purpose-of-design grounds worth stating: a first pass plus one
    re-ask already spends two of the three. That is the budget the "ask ONCE" rule is built
    around, not an accident to be worked round with retries."""
    transcript = (payload.transcript or "").strip()
    if len(transcript) < 20:
        # Not an error worth a 4xx — the estimator has simply not said enough yet, and the page
        # shows this as a prompt rather than a failure.
        return {"ok": False, "too_short": True,
                "error": "Say a bit more first — a name, a place, and when it is due."}

    # Bounded BEFORE anything reads it, and the gate below runs on this same capped string — the
    # one the model was actually sent — so a quote can only be supported by words the model saw.
    # Same two lines as leads._cap, which is module-private on purpose; the shape of what gets
    # truncated differs per caller and a shared helper would invite one caller's suffix into
    # another's prompt.
    if len(transcript) > _VERBAL_TRANSCRIPT_CAP:
        transcript = transcript[:_VERBAL_TRANSCRIPT_CAP].rstrip() + "\n\n[truncated]"

    # EMAIL ONLY — deliberately not `_autofill_bucket`, which mixes in the client-supplied
    # `X-Project-Id` header. A caller who wants a fresh budget only has to send a new project id,
    # so on this route the cap is keyed on the verified token's email and nothing else. Own
    # prefix, like prequalify and leadest: this button's three runs are its own, not shared with
    # whatever autofill spent on the same project.
    bucket = "verbal|%s" % (_user_email(request) or "anon")
    retry = _autofill_rate_retry(bucket)
    if retry is not None:
        return _ai_rate_limited(retry, "Verbal intake")
    _autofill_rate_record(bucket)

    # The date is GIVEN, never inferred. This box runs ~13 hours ahead of Central, so a model left
    # to work out "next Thursday" from its own clock would put a bid date a day out.
    today = datetime.now(leads._biz_tz()).date().isoformat()
    user_input = (
        f"Today's date is {today} (America/Chicago).\n\n"
        f"TRANSCRIPT:\n{transcript}\n"
    )

    try:
        ai = _autofill_via_cli(user_input, verbal_intake.SYSTEM_PROMPT)
        # INSIDE the try, with the refund, exactly as the lead path keeps apply_ai_overlay inside
        # its own. `clean()` is written not to raise, but "written not to raise" is not a
        # mechanism: `{"missing": 3}` used to reach a TypeError here and the estimator got a 500
        # with one of their three runs already spent. A cleaning step that fails now costs them a
        # readable message and nothing else.
        result = verbal_intake.clean(ai, transcript)
    except FileNotFoundError:
        _autofill_rate_refund(bucket)
        return {"ok": False,
                "error": "`claude` CLI not on PATH. Install it from "
                         "https://claude.com/cli to enable verbal intake."}
    except Exception as exc:  # noqa: BLE001
        _autofill_rate_refund(bucket)
        # Type AND message: "Verbal intake failed" on its own has cost an SSH session and a
        # container probe before now.
        log.warning("Verbal intake failed: %s: %s", type(exc).__name__, exc)
        return {"ok": False, "error": "That didn't come back. Please try again."}

    # The evidence gate ran on the SERVER's copy of the transcript — the one it actually sent — so
    # a model cannot supply both the claim and the proof of it.
    result["ok"] = True
    return result


def _fmt_usd(n, parens: bool = False) -> str:
    """Currency for proposal price lines: "$4,200" (drop trailing .00), "$4,200.50".
    Matches the frontend fmtUSD style so price-line/alternate text reads consistently.
    parens=True wraps the magnitude as a deduct/credit, e.g. "($4,200)" — Treadwell's
    "($x) – Deduct VE …" convention."""
    try:
        v = float(n)
    except (TypeError, ValueError):
        return ""
    s = f"${abs(v):,.2f}" if parens else f"${v:,.2f}"
    s = s[:-3] if s.endswith(".00") else s
    return f"({s})" if parens else s


# The inverse of _fmt_usd, for reading back a figure the document is about to print.
_USD_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def _parse_usd(s) -> Optional[float]:
    """The number inside a formatted price string: "$6,307" -> 6307.0, "($500)" ->
    -500.0, "" / "n/a" -> None.

    None means UNREADABLE, and every caller has to treat it differently from 0.0 —
    reading a missing Total as zero is how a $0 bid gets printed under a real one."""
    txt = str(s if s is not None else "")
    m = _USD_RE.search(txt)
    if not m:
        return None
    try:
        v = float(m.group(0).replace(",", ""))
    except ValueError:
        return None
    return -v if txt.lstrip().startswith("(") else v


def _base_bid_less_printed_tax(total_formatted, printed_tax) -> Optional[str]:
    """THE PRICE-BLOCK RULE: the Base Bid line equals the printed Total minus the tax
    rows that actually print. Returns the formatted base bid, or None to leave it
    alone.

    Kyle, 2026-09-08 — a GC Polish proposal printed:

        $6,307.00 – Polished Concrete & Joint Filler … (material sales tax INCLUDED)
          $125.00 – Material Sales Tax
            $0.00 – Remodel Tax
        $6,307.00 – Total

    6,307 + 125 + 0 = 6,432. The Total was right and the itemisation could not be
    reconciled, because the base line carried the whole tax-inclusive bid AND the tax
    rows printed underneath it. Computed here from the FORMATTED figures rather than
    from raw floats on purpose: the invariant a customer can check with a calculator
    is about the strings on the page, so the arithmetic is done at the cent precision
    the page prints at.

    A figure it cannot read is named in the log, with what that costs — a
    "refused"-style warning that does not say which figure buys an SSH session and a
    container probe. It never raises: half a price block is still a sendable proposal,
    and `_generate` has already been told the total by two other routes."""
    total = _parse_usd(total_formatted)
    if total is None:
        log.warning("PRICE block: cannot read the Total %r, so the Base Bid is left as the "
                    "caller sent it and may not equal Total minus the printed tax rows",
                    total_formatted)
        return None
    out = total
    for s in printed_tax:
        v = _parse_usd(s)
        if v is None:
            log.warning("PRICE block: cannot read the printed tax row %r (Total %r) — the "
                        "Base Bid, the tax rows and the Total will not sum", s, total_formatted)
            continue
        out -= v
    if out < 0:
        # Clamped, and said out loud: the frontend clamps at zero too, so screen and
        # document still agree — but the four rows now cannot sum, and the cause is a
        # tax snapshot larger than the bid it came from.
        log.warning("PRICE block: the printed tax rows %r exceed the Total %r; clamping the "
                    "Base Bid to $0 — the price block will NOT sum", printed_tax, total_formatted)
        out = 0.0
    # IN THE TOTAL'S OWN MONEY STYLE. `_fmt_usd` drops a trailing ".00" (Kyle: "we always round
    # everything to the nearest dollar"), which is what the page sends today — but a draft frozen
    # before that change replays "$36,763.00" strings, and those are re-rendered for the
    # customer's PDF and every revision's files. Formatting the base bid one way while the
    # Material Sales Tax and Total rows beside it keep their cents puts two money styles in one
    # price block, which is exactly the thing that change was undoing.
    if re.search(r"\.\d\d\s*$", str(total_formatted or "")):
        return f"${out:,.2f}"
    return _fmt_usd(out)


def _ensure_state_name(values: Dict[str, Any]) -> None:
    """Default a blank state_name to "Kansas" in-place.

    The Direct-Epoxy proposal template has a "{{state_name}} Remodel Tax"
    line; a blank value would render "– Remodel Tax". The KS remodel tax is
    Kansas-specific and Treadwell is KC-based, so Kansas is the safe default.
    The frontend already resolves the real state from city_state/state; this
    is the server-side belt-and-suspenders.
    """
    if not str(values.get("state_name") or "").strip():
        values["state_name"] = "Kansas"


# Token aliases that mean the same value (see CLAUDE.md "Proposal template
# tokens"). Generation must NOT depend on the frontend having mapped these — a
# literal "{{job_name}}" in a customer-facing proposal is worse than anything
# this guards against. For each (target, source) pair, a blank/missing target
# is backfilled from a non-empty source, in-place. The real flow already sets
# both, so this is a no-op there; it only rescues callers/older payloads that
# sent just one side (e.g. project_name without job_name).
_VALUE_ALIASES = (
    ("job_name", "project_name"),
    ("project_name", "job_name"),
)

# A blank target is backfilled from the first non-empty source in the list; if
# none are present it's set to "" so the token renders empty rather than as a
# literal "{{token}}" in a customer-facing proposal. Mirrors the frontend's
# fallbacks (work_description -> address; site_visit_date -> bid date) so any
# caller / older payload still produces a clean doc.
#
# work_description does NOT fall back to city_state: the Epoxy Direct header prints
# {{work_description}} on the line directly above {{city_state}}, so that fallback
# printed the city twice. It was unreachable while the browser sent "0" for a blank
# field; now that a blank stays blank, a blank address prints a blank line.
_VALUE_FALLBACKS = (
    ("work_description", ("address",)),
)


def _blank(v: Any) -> bool:
    return not str(v or "").strip()


def _build_epoxy_systems(cells: Dict[str, Any], values: Dict[str, Any],
                         sheet_systems: list | None = None) -> list:
    """WORK-section system list for an epoxy proposal. Preferred source is
    `sheet_systems` — the picks the frontend resolved from the BASE tab's sheet
    cells (name + SF + cove LF per system), so a copy-base's SF flows through.
    Falls back to the legacy Epoxy!A22/E20/E34 + A26/E24/E37 cell reads (stale
    drafts / the To-Dropbox reconstruction path) then to the flat values, so the
    {{#system}} block always has ≥1 row. One system → "System:   <name>";
    2+ → "Option 1: …" / "Option 2: …"."""
    def num(x) -> float:
        try:
            return float(str(x).replace(",", "").replace("$", "").strip() or 0)
        except (TypeError, ValueError):
            return 0.0
    def fmt(n: float) -> str:
        return f"{int(round(n)):,}"

    picks = []
    if sheet_systems:                              # frontend-resolved base-tab picks
        for s in sheet_systems:
            nm = str((s or {}).get("name") or "").strip()
            if not nm or "Options" in nm:
                nm = str(values.get("system_name") or "").strip() or "Epoxy System"
            picks.append({"name": nm, "sf": num((s or {}).get("sf")), "lf": num((s or {}).get("lf"))})
    if not picks:
        for na, sa, la in (("Epoxy!A22", "Epoxy!E20", "Epoxy!E34"),
                           ("Epoxy!A26", "Epoxy!E24", "Epoxy!E37")):
            name = str(cells.get(na) or "").strip()
            if name and "Options" not in name:     # skip the dropdown header placeholders
                picks.append({"name": name, "sf": num(cells.get(sa)), "lf": num(cells.get(la))})
    if not picks:                                  # no grid pick → single system from flat values
        picks = [{
            "name": str(values.get("system_name") or "").strip() or "Epoxy System",
            "sf": num(values.get("epoxy_sf") if values.get("epoxy_sf") is not None else cells.get("Epoxy!E20")),
            "lf": num(values.get("cove_lf") if values.get("cove_lf") is not None else cells.get("Epoxy!E34")),
        }]
    texture = str(values.get("texture") or "").strip()
    multi = len(picks) > 1
    # Cove base height (Kyle: note the cove height) — default 6", configurable per job.
    # A v2 bid's own cove height (bid-model coveHeightOf) when nobody typed one on the Proposal step.
    cove_h = str(values.get("cove_height") or values.get("cove_height_v2") or "6").strip() or "6"
    # The template keeps the bold "System:"/"Option N:" label and a separate
    # regular value run, so we emit them as distinct tokens (prefix + name)
    # rather than one combined string — preserving the sheet's column alignment.
    out = []
    for i, s in enumerate(picks, 1):
        prefix = f"Option {i}:" if multi else "System:"
        lf_clause = f" and {fmt(s['lf'])} LF of {cove_h}\" epoxy cove base" if s["lf"] > 0 else ""
        out.append({"prefix": prefix, "name": s["name"], "texture": texture,
                    "sqft": fmt(s["sf"]), "lf_clause": lf_clause})
    return out


def _flooring_noun(work_type: str) -> str:
    """The generic flooring phrase for an option's PRICE line, by work type."""
    return {
        "epoxy":  "Epoxy flooring",
        "combo":  "Epoxy flooring",
        "polish": "Polished Concrete Flooring",
        "sealer": "Sealed Concrete",
        "gyp":    "Gypsum Underlayment System",
    }.get(str(work_type or "").lower(), "Flooring")


# The longest an option's own description may run. The Proposal step's textarea stops at the same
# number (maxlength) and its mkRoom cuts there too; this is the document's own guard, for a
# payload that did not come from that page.
OPTION_DESC_MAX = 400
_OPTION_DESC_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _option_custom_desc(raw: Any) -> str:
    """The estimator's own words for one option (rooms[].custom_desc, typed in its sidebar row),
    made one tidy line: control characters and every run of whitespace (a newline included) become
    one space, and it stops at OPTION_DESC_MAX. "" when there are none."""
    s = _OPTION_DESC_ILLEGAL.sub(" ", str(raw or ""))
    return " ".join(s.split())[:OPTION_DESC_MAX].strip()


def _build_options(rooms_in: list, values: Dict[str, Any], work_type: str = "epoxy") -> list:
    """NON-base priced options for the proposal PRICE section ({{#room}} block).

    The base bid is rendered by {{#single_bid}}, so it is EXCLUDED here. Each input
    option (from the estimate/proposal side) is
    {name, is_base, base_total, deduct_amount, price_mode, show, option_desc,
     base_desc, system_desc, custom_desc?, bid:{total, sales_tax, remodel, taxable?, remodel_on?},
     notes_auto, notes_manual}.

    `custom_desc` is the option's OWN long description (the Proposal step's sidebar Description).
    When it is set it IS the option line -- Kyle's own style, "$4,200 – Add for onsite mockup, if
    required." -- in place of the system name, and WITHOUT the "as described above" the
    system-name fallback carries (that phrase only means something after a system name). It
    replaces the option's name in the Add line the same way, and IS the whole Deduct line ("Deduct
    ($3,200) – <desc>"): the estimator types the full phrase, so the "VE for ..., in lieu of <base>."
    wrapper is not put round it. Unset, every line below is exactly what it has always been.

    AN OPTION IS ALWAYS ONE LINE. Hanz, 2026-09-28: "Options should only be total amount, cannot
    be broken out. Only the base bid would be broken out or one line." (He had picked an itemised
    shape from previews on 2026-09-25; it printed for three days.) The TAX control's Broken out
    is the base bid's alone, so nothing here ever returns a tax row, and no layout reaches here.

    A shown option (show != False, positive total) renders in one of two modes:
      • total      → the option's OWN tab decides its tax wording (price_rules.tax_rule, the
                     same rule as the base, asked for one line): "$8,310 – <system> as described
                     above (<tax>)" — its whole tax-inclusive total, and "(tax exempt)" when its
                     own tab's Taxable? and Remodel Tax? both say No. Never a backed-out figure.
      • add/deduct → diff = option_total − base_total (both tax-inclusive), and the
                     line SELF-LABELS by the sign (Will's spec):
                       diff < 0  → "Deduct ($3,200)" + "VE for <option>, in lieu of <base>."
                       diff ≥ 0  → "Add $2,232" + "<option>" (a costlier option is an ADD,
                                   not a silent fall-back to its own total as before)
                     A difference of two tax-inclusive totals has no tax of its own to show,
                     so this line carries no tax wording.
    Each option also reports `amount` and `tax_phrase` — the parts an edited line's markers are
    resolved against — and `candidates`, the other figures an old-shape line could have frozen in
    (its tax-inclusive total; the editor offers migrateLine the same list). Returns [] when there
    are no shown options (the block then strips)."""
    def num(x) -> float:
        try:
            return float(str(x).replace(",", "").replace("$", "").strip() or 0)
        except (TypeError, ValueError):
            return 0.0

    noun = _flooring_noun(work_type)
    out = []
    for r in (rooms_in or []):
        if not isinstance(r, dict) or r.get("is_base"):
            continue                                  # base is rendered by single_bid
        if not r.get("show", True):
            continue                                  # estimator hid this option
        bid = r.get("bid") or {}
        total = num(bid.get("total"))
        if total <= 0:                                # un-snapshotted / empty sheet
            continue
        option_desc = str(r.get("option_desc") or r.get("system_desc") or r.get("name") or "").strip()
        custom = _option_custom_desc(r.get("custom_desc"))
        if custom:
            option_desc = custom
        rule = price_rules.tax_rule(total, bid.get("sales_tax"), bid.get("remodel"),
                                    taxable=bid.get("taxable"),
                                    remodel_on=bid.get("remodel_on"), layout=price_rules.ONE_LINE)
        diff = total - num(r.get("base_total"))       # option − base (Will's formula)

        tax_phrase = ""
        candidates: list = []
        if str(r.get("price_mode")) == "deduct":
            # Auto add/deduct by sign; the Add/Deduct word rides INSIDE the amount
            # island so the docx row reads "Add $2,232 – <label>" / "Deduct ($3,200) – <label>".
            if diff < 0:
                base_desc = str(r.get("base_desc") or "").strip() or "the base bid"
                price_formatted = "Deduct " + _fmt_usd(diff, parens=True)   # parens = abs magnitude
                # The estimator's own words are the whole phrase: no "VE for ..., in lieu of ..."
                # wrapper round them. Without any, the line is what it has always been.
                price_desc = custom or f"VE for {option_desc or noun}, in lieu of {base_desc}."
            else:
                price_formatted = "Add " + _fmt_usd(diff)
                price_desc = option_desc or noun
        else:                                         # total mode: the option's own price
            tax_phrase = rule["phrase"]
            price_formatted = _fmt_usd(rule["base_cents"] / 100)
            price_desc = (custom or f"{option_desc or noun} as described above") + (
                f" {tax_phrase}" if tax_phrase else "")
            candidates = [_fmt_usd(rule["total_cents"] / 100)]

        lines = [str(n).strip()
                 for n in (list(r.get("notes_auto") or []) + list(r.get("notes_manual") or []))
                 if str(n).strip()]
        out.append({
            # Inert passthrough of the source room/tab id — lets api_generate map
            # a per-option price_overrides entry back to this line. Never affects
            # pricing or the option's rendered content on its own.
            "id": str(r.get("id") or ""),
            "heading": "",
            "price_formatted": price_formatted,
            "price_desc": price_desc,
            "notes_joined": "\n".join(lines),
            # What an edited line's ⟦amount⟧ / ⟦tax⟧ resolve to today.
            "amount": price_formatted,
            "tax_phrase": tax_phrase,
            # The other figures a line re-worded before the markers could have frozen in: the
            # option's tax-inclusive total, which on one line IS the amount. Empty for an
            # Add/Deduct line — the editor offers migrateLine the same list.
            "candidates": candidates,
        })
    return out


# Standard exclusions list — the boilerplate that used to be hardcoded in the
# template (now {{exclusions}}). Backfilled when the caller sends none so the
# token never renders literally and never prints blank.
try:
    _DEFAULT_NOTES = json.loads((Path(__file__).parent / "default_notes.json").read_text(encoding="utf-8"))
except Exception:  # noqa: BLE001 — missing/garbled file shouldn't crash startup
    _DEFAULT_NOTES = {}


def _phase_price_or_default(v) -> float:
    """Coerce the estimate's 'additional phase' price to a positive dollar amount;
    fall back to $4,500 on blank/garbage/out-of-range. Never raises."""
    try:
        n = float(str(v).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return 4500.0
    return n if 0 < n < 10_000_000 else 4500.0


def _phase_price_override_amount(v) -> Optional[str]:
    """The GC additional-phase amount to force into the proposal — but ONLY when
    the estimator actually CHANGED the cell. Returns a bare comma-grouped number
    string ("5,200"), or None to leave each GC template's own native default
    ($5,000 Resinous / $2,300 Polish/Sealer) in place.

    The estimate cell defaults to $4,500, so a value of exactly 4,500 (or
    blank/garbage/out-of-range) counts as 'unedited' → None. This encodes the
    product rule: a GC proposal keeps its native default until the cell changes,
    then follows the cell (Direct proposals already track the cell via the
    {{#notes}} bullet, independent of this). Never raises."""
    try:
        n = float(str(v).replace("$", "").replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    if not (0 < n < 10_000_000) or round(n) == 4500:
        return None
    return f"{int(round(n)):,}"


def _notes_for(work_type: str, notes_in: list, phase_price=None) -> list:
    """{{#notes}} items: the estimator's edited notes, else the standard
    per-work-type boilerplate (so the proposal's notes section never vanishes).

    Backstop for the "Add $xxxx for each additional phase…" bullet: substitute
    the literal ``$xxxx`` placeholder with the estimate's phase price (default
    $4,500). This covers the done.js "View files" fallback path (which ships no
    notes → the boilerplate default is used) and any legacy draft whose saved
    notes still carry the raw placeholder. A hand-typed numeric amount is left
    untouched — only the literal ``$xxxx`` anchor is replaced (the frontend
    handles live re-sync of numeric amounts against the cell).

    Blank lines are PRESERVED (Word-style spacing the estimator added in the
    editor) — each blank becomes a `{"text": ""}` item, which proposal_writer
    renders as a bullet-less blank line. Defaults kick in only when the caller
    sent NOTHING but blanks (so an all-empty notes box still gets boilerplate)."""
    lines = [str(n).rstrip() for n in (notes_in or [])]
    if not any(l.strip() for l in lines):
        wt = str(work_type or "epoxy").lower()
        lines = _DEFAULT_NOTES.get(wt) or _DEFAULT_NOTES.get("epoxy") or []
    amt = _fmt_usd(_phase_price_or_default(phase_price))
    lines = [ln.replace("$xxxx", amt) for ln in lines]   # list comp: never mutates _DEFAULT_NOTES
    return [{"text": ln} for ln in lines]


# Cap + coerce the document editor's paragraph_overrides before they reach
# proposal_writer.fill_proposal. Mirrors the combo_options sanitization above
# (str()-coerce before validating, cap the list) — a stale draft or hand-built
# request can send anything here, and this must never 500 /api/generate.
# proposal_writer._apply_paragraph_overrides re-validates independently (it's
# called directly by tests, bypassing this layer), so this is defense in depth,
# not the only guard.
_PARAGRAPH_OVERRIDES_MAX = 500
# Runs per paragraph. A formatted paragraph has a handful; 200 is far above any real edit and
# bounds the work a hand-built request can ask the writer to do.
_PARAGRAPH_RUNS_MAX = 200


def _sanitize_paragraph_overrides(overrides_in: list) -> list:
    out = []
    for o in (overrides_in or [])[:_PARAGRAPH_OVERRIDES_MAX]:
        if not isinstance(o, dict):
            continue
        pid = o.get("id")
        if isinstance(pid, bool):   # bool is an int subclass — True would target id 1
            continue
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            continue
        # A REMOVED LINE travels as nothing but its id and the flag (proposal_writer
        # `paragraph_removable` decides whether it may go). Strictly True: an entry saved before the
        # key existed, `text: ""` included, keeps meaning "print this paragraph empty".
        if o.get("removed") is True:
            out.append({"id": pid, "removed": True})
            continue
        # PARAGRAPH properties — the bullet toggle and the indent controls. Delegated to
        # proposal_writer.sanitize_para_props rather than re-validated here: unlike `runs`
        # (whose duplication is deliberate, see above), the meaning of a paragraph property is
        # arithmetic against the template's own numbering definitions, and two copies of that
        # would drift. The writer's copy still runs on the way in — this layer only decides
        # whether the field travels at all.
        #
        # AND IT MUST TRAVEL. See the warning above _SYSTEM_OVERRIDE_FIELDS: this sanitizer
        # dropping a field the editor already shows and the draft already remembers is not a
        # no-op, it is positive confirmation of an edit the customer's .docx never got. Kyle's
        # own words are why this exists: "I cant dletet the bullet points" / "There is
        # indentation in this but I cant remove tat".
        para = proposal_writer.sanitize_para_props(o.get("para"))
        # RUNS FIRST — the formatted shape. `proposal_writer._apply_paragraph_overrides` has always
        # accepted [{text, bold, italic, underline, size_pt}] and rebuilt the real w:r runs from it
        # (see its own validation), but this sanitizer only ever emitted {id, text}. So the format
        # bar's B / I / U / size showed on screen, travelled in the payload, and was thrown away one
        # function before the writer could use it — including the SIZE the template itself defines.
        # Hanz, 2026-08-13: "also can you follow the font size from the proposal templates?"
        #
        # Validation is deliberately duplicated rather than delegated: this runs on untrusted request
        # bodies, and the writer's copy is its own last line of defence.
        runs = o.get("runs")
        if isinstance(runs, list) and runs:
            clean = []
            for r in runs[:_PARAGRAPH_RUNS_MAX]:
                if not isinstance(r, dict):
                    continue
                t = r.get("text")
                if not isinstance(t, str):
                    continue
                one: Dict[str, Any] = {"text": t}
                for k in ("bold", "italic", "underline"):
                    v = r.get(k)
                    if isinstance(v, bool):
                        one[k] = v
                sz = r.get("size_pt")
                # A bool is an int subclass: True would become 1pt, an invisible paragraph.
                if isinstance(sz, (int, float)) and not isinstance(sz, bool) and 1 <= float(sz) <= 200:
                    one["size_pt"] = float(sz)
                    # `size_set`: the ribbon's size box put this size here, so it is the estimator's
                    # even when the template's own line uses it (see _set_paragraph_runs).
                    if r.get("size_set") is True:
                        one["size_set"] = True
                clean.append(one)
            if clean:
                # `text` rides along as the plain-text fallback for any consumer that ignores runs.
                entry: Dict[str, Any] = {"id": pid, "runs": clean,
                                         "text": "".join(r["text"] for r in clean)}
                if para:
                    entry["para"] = para
                out.append(entry)
                continue
            # Runs present but every one of them malformed: fall through to `text` below rather
            # than emitting an entry that would blank the paragraph.
        text = o.get("text")
        if text is None:
            # A bullet switched off is not an edit to the words, so the editor sends `para`
            # with NO text on a paragraph whose text it has not touched — and it must not send
            # text there, because a text override collapses the template's own runs (bold
            # lead-in, sizes) into one plain run. The entry has to survive without it.
            if para:
                out.append({"id": pid, "para": para})
            continue
        entry_t: Dict[str, Any] = {"id": pid, "text": str(text)}
        if para:
            entry_t["para"] = para
        # A LINE HE EMPTIED AND KEPT (proposal-review.js lineKeptEmpty): the writer prints it as
        # his own empty line and never folds it into the blank lines above the Options heading.
        # Strictly True, so a `text: ""` saved before the key existed means what it meant.
        if o.get("kept") is True:
            entry_t["kept"] = True
        out.append(entry_t)
    return out


def _sanitize_cover_letter_overrides(overrides_in) -> list:
    """`{"<block id>": {text?, runs?, para?}}` → the writer's list form.

    The id-keyed dict is folded back into an `id` field and the ENTRY ITSELF is
    then validated by `_sanitize_paragraph_overrides` — the very same rules the
    proposal's overrides pass through. That delegation is the point: the two
    documents are edited in one UI, and a second, subtly different idea of what a
    legal override looks like is how the cover letter would start accepting a
    3000-run paragraph the proposal refuses.

    Defensive like its delegate — a non-dict, a key that isn't an integer, or a
    malformed entry is skipped, never raised. A hand-built request body cannot
    500 /api/generate."""
    if not isinstance(overrides_in, dict):
        return []
    staged = []
    for raw_id, entry in list(overrides_in.items())[:_PARAGRAPH_OVERRIDES_MAX]:
        if not isinstance(entry, dict):
            continue
        try:
            pid = int(raw_id)
        except (TypeError, ValueError):
            continue
        one = dict(entry)
        one["id"] = pid          # the key is authoritative; an `id` inside loses
        staged.append(one)
    # Stable by id so the applied order can't depend on dict insertion order (a
    # re-serialized draft round-trips its keys in whatever order it was stored).
    staged.sort(key=lambda o: o["id"])
    return _sanitize_paragraph_overrides(staged)


# Cap + coerce the doc editor's per-option system_overrides. UNLIKE
# _sanitize_paragraph_overrides, this is INDEX-PRESERVING: a malformed entry
# coerces to {} in place rather than being dropped, because the list is
# positional (index i -> _build_epoxy_systems()[i]) and dropping an entry would
# shift every later override onto the wrong system. Values are str()-coerced,
# blanks dropped (a blank field = "revert this field to the computed value"),
# and length-capped. Never raises — a stale draft or hand-built request
# must not 500 /api/generate.
_SYSTEM_OVERRIDES_MAX = 12
# The three WHOLE-LINE fields lead this tuple, and the whitelist is the only thing
# that lets them through. Kyle, three times, most recently 2026-08-24: "every line
# in the proposal must be editable AS ONE LINE, the way the base bid is ... I cannot
# delete 'SF of epoxy flooring'." The Direct/epoxy WORK rows live inside the
# template's {{#system}} region, so nothing in them — not the label, not the static
# words around the token — can be reached by the paragraph-override channel
# (_apply_paragraph_overrides skips any id whose in_block is not None). The whole
# line rides the per-index system_overrides channel instead
# (proposal_writer._apply_system_row_line).
#
# The per-field keys after them are the older, narrower channels. Nothing writes
# them any more; they stay because a draft saved under the island editor still
# carries them, and dropping them here would throw away text the estimator typed.
#
# LEAVING A FIELD OUT OF THIS TUPLE IS NOT A NO-OP, IT IS A LIE. The editor persists
# an edited line to the draft and shows it back after a reload, so a field the
# sanitizer drops here means Kyle sees his own sentence on screen, the draft
# remembers it, and the .docx the customer receives still says "Area: ~2,305 SF of
# epoxy flooring" — positive confirmation of an edit that never happened. Add the
# field here in the SAME commit as the line that edits it.
_SYSTEM_OVERRIDE_FIELDS = ("name_line", "texture_line", "area_line",
                           "name", "texture", "sqft",
                           "prefix", "texture_label", "area_label")
_SYSTEM_OVERRIDE_FIELD_MAXLEN = 300


def _sanitize_system_overrides(overrides_in: list) -> list:
    """SPACES ARE PRESERVED, exactly as _sanitize_price_overrides preserves them.

    This used to `.strip()` every field. Commit 140a3d8 ("what the estimator types is what
    the customer gets") took the strip out of the price sanitizer and out of all three browser
    write paths, and this one was missed — so a space typed at the start or end of a WORK row
    was stored in the draft, shown back after a reload, and then thrown away server-side on the
    way to the document. Kyle, 2026-08-20: "everything in the Proposals when editing should
    refelect 1 to 1 in the customer side." A whole-line override makes that leak much easier to
    hit, because the estimator is now typing at both ends of the line.

    Whitespace-only still drops the field (= revert to the computed value), which is the one
    thing the strip was genuinely needed for; `s.strip()` as a TEST keeps that without mangling
    what gets stored.
    """
    out = []
    for o in (overrides_in or [])[:_SYSTEM_OVERRIDES_MAX]:
        entry: Dict[str, str] = {}
        if isinstance(o, dict):
            for k in _SYSTEM_OVERRIDE_FIELDS:
                v = o.get(k)
                if v is None or isinstance(v, (dict, list, bool)):
                    continue
                s = str(v)
                if s.strip():
                    entry[k] = s[:_SYSTEM_OVERRIDE_FIELD_MAXLEN]
        out.append(entry)
    return out


# Cap + coerce the frontend-resolved sheet_systems ([{name?, sf, lf}]) — the WORK
# picks sourced from the BASE tab's sheet cells. name is str()-coerced + capped;
# sf/lf coerced to a float >= 0; non-dict entries dropped. Never raises.
_SHEET_SYSTEMS_MAX = 4


def _sanitize_sheet_systems(systems_in: list) -> list:
    out = []
    for s in (systems_in or [])[:_SHEET_SYSTEMS_MAX]:
        if not isinstance(s, dict):
            continue
        def _f(x):
            try:
                return max(0.0, float(str(x).replace(",", "").replace("$", "").strip() or 0))
            except (TypeError, ValueError):
                return 0.0
        out.append({"name": str(s.get("name") or "").strip()[:_SYSTEM_OVERRIDE_FIELD_MAXLEN],
                    "sf": _f(s.get("sf")), "lf": _f(s.get("lf"))})
    return out


# Cap + coerce the doc editor's price_overrides. DISPLAY-ONLY: these override the
# TEXT shown on the proposal's PRICE lines (base bid, priced options, manual price
# lines, the Material Sales Tax / Remodel / Total tax rows, and the ALTERNATE
# SYSTEM block) — they NEVER touch cell_values, the .xlsx, or GenerateOut totals.
# Mirrors _sanitize_system_overrides (str()-coerce, keep the spaces, drop a
# whitespace-only field = "revert to computed", per-field maxlen, never raises).
# Normalized shape:
#   {"options":    {<option id>: {label?, amount?}},
#    "manual":     [{label?, amount?}, ...],   # index-preserving, {} placeholders
#    "single_bid": {amount?, tax_phrase?, desc?},
#    "rows":       {sales_tax?: {amount?, label?}, remodel?: {...}, total?: {...}},
#    "alternate":  {name?, flooring_amount?, flooring_label?, remodel_amount?,
#                   remodel_label?, total_amount?, total_label?}}
# `manual` is index-preserving (a malformed/blank entry -> {} in place) so a
# filtered-out price line can't shift a later override onto the wrong row — same
# rationale as _sanitize_system_overrides. An option/row entry that cleans to {} is
# dropped (a blank override = revert). The combo per-option breakout's overrides do
# NOT live here — they travel PRE-APPLIED inside payload.combo_options (sanitized
# separately in api_generate), so the on-screen combo preview and the docx match by
# construction. Never raises: a stale draft or hand-built request must not 500
# /api/generate.
_PRICE_OVERRIDES_MAX = 100
_PRICE_OVERRIDE_FIELD_MAXLEN = 500


def _sanitize_price_overrides(pov_in) -> dict:
    out: Dict[str, Any] = {"options": {}, "manual": [], "single_bid": {}, "rows": {}, "alternate": {},
                           "lines": {}, "lines2": {}, "before": {}, "after": {},
                           "line_props": {}, "before_props": {}, "after_props": {}}
    if not isinstance(pov_in, dict):
        return out

    def clean(o, fields) -> Dict[str, str]:
        """SPACES ARE PRESERVED, exactly as the whole-line map below preserves them.

        Kyle, 2026-08-20: "added a sp[ace and when generatred the files still did not
        appear as spaced out" ... "everything in the Proposals when editing should
        refelect 1 to 1 in the customer side."

        This used to `.strip()` every field, so a space typed at the START or END of an
        Options / manual / single-bid / row / alternate field was thrown away here —
        server-side, after the browser had already shown it. An option line reads as
        `<amount> - <desc> <tax_phrase>`, so the seam between two of these fields is
        exactly where a person adds a space, and exactly what got eaten. The whole-line
        `lines` map three blocks down already had the right rule and said so; these
        fields simply never got it.

        Whitespace-only still drops the override (= revert to the computed value),
        which is the same test `lines` uses. That is the one thing `.strip()` was
        genuinely needed for, and `s.strip()` as a TEST keeps it without mangling the
        stored value."""
        entry: Dict[str, str] = {}
        if isinstance(o, dict):
            for k in fields:
                v = o.get(k)
                if v is None or isinstance(v, (dict, list, bool)):
                    continue
                s = str(v)
                if s.strip():
                    entry[k] = s[:_PRICE_OVERRIDE_FIELD_MAXLEN]
        return entry

    opts_in = pov_in.get("options")
    if isinstance(opts_in, dict):
        for oid, ov in list(opts_in.items())[:_PRICE_OVERRIDES_MAX]:
            entry = clean(ov, ("label", "amount"))
            if entry:                                 # blank/garbage entry = revert -> drop
                out["options"][str(oid)] = entry

    manual_in = pov_in.get("manual")
    if isinstance(manual_in, list):
        for m in manual_in[:_PRICE_OVERRIDES_MAX]:
            out["manual"].append(clean(m, ("label", "amount")))   # keep {} holes in place

    out["single_bid"] = clean(pov_in.get("single_bid"), ("amount", "tax_phrase", "desc"))

    # Tax rows (Material Sales Tax / Remodel / Total): amount + label per row. Only
    # the three fixed keys; a blank/garbage row cleans to {} and is dropped (revert).
    rows_in = pov_in.get("rows")
    if isinstance(rows_in, dict):
        for rk in ("sales_tax", "remodel", "total"):
            entry = clean(rows_in.get(rk), ("amount", "label"))
            if entry:
                out["rows"][rk] = entry

    # ALTERNATE SYSTEM block: name + each row's amount/label.
    out["alternate"] = clean(
        pov_in.get("alternate"),
        ("name", "flooring_amount", "flooring_label",
         "remodel_amount", "remodel_label", "total_amount", "total_label"),
    )

    # WHOLE-LINE overrides: {<line key>: <full line text>}. Keys are stable line
    # ids (base, sales_tax, remodel, total, heading_base, heading_options,
    # combo:<k>, option:<id>, manual:<idx>, alt_name, alt_flooring, alt_remodel,
    # alt_total). Spaces are PRESERVED (no .strip()) so the estimator's exact line
    # — leading/trailing/interior spaces and all — reaches the docx; only a
    # whitespace-only line is dropped (= revert to computed).
    lines_in = pov_in.get("lines")
    if isinstance(lines_in, dict):
        for k, v in list(lines_in.items())[:_PRICE_OVERRIDES_MAX]:
            if v is None or isinstance(v, (dict, list, bool)):
                continue
            s = str(v)
            if s.strip():
                out["lines"][str(k)[:120]] = s[:_PRICE_OVERRIDE_FIELD_MAXLEN]

    # How many blank lines sit directly above the Options heading: a real count the editor draws as
    # real lines and the writer prints as real paragraphs (proposal_writer._apply_options_gap).
    # Kept only when the draft states one, so a payload saved before the key existed stays exactly
    # as it was and prints the writer's default of 2 -- the gap the editor has always shown.
    if "options_gap" in pov_in and pov_in.get("options_gap") is not None:
        v = pov_in.get("options_gap")
        if not isinstance(v, (dict, list)):
            out["options_gap"] = proposal_writer.options_gap_count(v)

    # THE LIVE SHAPE (2026-09-25). `lines2` holds the same whole-line text, but with today's amount
    # and tax wording stored as price_rules.AMOUNT_MARK / TAX_MARK wherever the estimator left them
    # untouched, so the document puts TODAY's figures back (price_rules.resolve_line) instead of
    # printing the ones that were on screen the day he typed. A key here wins over the same key in
    # `lines`, which is only ever a line saved before this shape existed and still prints verbatim.
    lines2_in = pov_in.get("lines2")
    if isinstance(lines2_in, dict):
        for k, v in list(lines2_in.items())[:_PRICE_OVERRIDES_MAX]:
            if v is None or isinstance(v, (dict, list, bool)):
                continue
            s = str(v)
            if s.strip():
                out["lines2"][str(k)[:120]] = s[:_PRICE_OVERRIDE_FIELD_MAXLEN]

    # THE LINES TYPED ABOVE AND BELOW A PRICE LINE, each its own paragraph: {<line key>: [text]}.
    # Blank strings are KEPT — a blank line he added is a blank line he wants printed.
    for bucket in ("before", "after"):
        b_in = pov_in.get(bucket)
        if not isinstance(b_in, dict):
            continue
        for k, v in list(b_in.items())[:_PRICE_OVERRIDES_MAX]:
            if not isinstance(v, list):
                continue
            rows = [str(x)[:_PRICE_OVERRIDE_FIELD_MAXLEN] for x in v[:_PRICE_EXTRA_LINES_MAX]
                    if x is not None and not isinstance(x, (dict, list, bool))]
            if rows:
                out[bucket][str(k)[:120]] = rows

    # THE BULLET, LEVEL AND INDENT the estimator set on a price line with the ribbon (2026-09-26,
    # Hanz: "fix the indents and the bullets now"): `line_props[key]` for the line itself, and
    # `before_props[key]` / `after_props[key]` — one entry per line in `before[key]` / `after[key]`,
    # in the same order, null where he set nothing. Each is price_rules.clean_line_props'd; what
    # the line prints is price_rules.resolve_line_props (the REBID default under his override). A
    # draft saved before these keys existed has none of them and prints the default.
    lp_in = pov_in.get("line_props")
    if isinstance(lp_in, dict):
        for k, v in list(lp_in.items())[:_PRICE_OVERRIDES_MAX]:
            c = price_rules.clean_line_props(v)
            if c:
                out["line_props"][str(k)[:120]] = c
    for bucket in ("before_props", "after_props"):
        b_in = pov_in.get(bucket)
        if not isinstance(b_in, dict):
            continue
        for k, v in list(b_in.items())[:_PRICE_OVERRIDES_MAX]:
            if not isinstance(v, list):
                continue
            rows = [price_rules.clean_line_props(x) or None for x in v[:_PRICE_EXTRA_LINES_MAX]]
            if any(rows):
                out[bucket][str(k)[:120]] = rows
    return out


# How many lines may be typed above or below one price line. Generous — a price box is a fixed
# frame on the printed page and runs out of room long before this — but bounded, because every
# entry is a cloned paragraph in the customer's document.
_PRICE_EXTRA_LINES_MAX = 20


_DEFAULT_EXCLUSIONS = (
    "Multiple layers of floor to be removed (change order is necessary), Moving of "
    "Furniture/Fixtures, Touch-Up Paint, Excessive Patching (i.e., skim coating & more "
    "than 1 bag of patch material per 1,000 sf, see notes below), Demo of Existing "
    "Floor/Glue/Etc., Weekend or night work, Credit for Unused mobilizations"
)

# Standard narrative fallbacks — mirror the frontend's PROPOSAL_DEFAULTS
# (frontend/js/proposal-review.js). Backfilled ONLY when the caller sends a blank
# value so the proposal never renders a raw {{scope_notes}}/{{schedule_notes}}
# token (e.g. the "View files" rebuild path that posts raw state). The frontend
# normally fills these, so this is purely defensive.
_DEFAULT_SCHEDULE = "Assumes all areas available at one time, approx. 1 week to complete full scope"
_DEFAULT_SCOPE_EPOXY = (
    "Demo (one layer of) existing flooring and place in a dumpster provided by the owner. "
    "Prepare substrate surface profile utilizing mechanical means (grinding or shot blasting). "
    "Prep substrate cracks and non-moving joints (includes minor floor prep, patching of minor "
    "substrate defects, spalls and divots). Install Epoxy System. Assumes installation over: "
    "clean, sound & solid concrete substrate."
)
_DEFAULT_SCOPE_POLISH = (
    "Demo existing flooring and place in a dumpster. Fill concrete joints with backer rod and "
    "polyurea caulking. Patch minor divots. Grind and polish concrete with successive passes "
    "using finer grit pads for each pass. Apply hardener/densifier & topical sealer. Perform "
    "high-speed burnish. Assumes polish over: clean, sound & solid concrete substrate."
)
# Gyp underlayment (the {{scope_notes}} token isn't in the gyp template, so this is
# defensive/sidebar-coherence only; {{exclusions}} IS a gyp token — its default is
# the underlayment template's verbatim Exclusions line).
_DEFAULT_SCOPE_GYP = (
    "Pour USG Levelrock 2500 Gypsum Floor Topping at 2,500 psi over plywood subfloor / sound "
    "mat as described above, at a uniform thickness & finished to a smooth surface."
)
_DEFAULT_EXCLUSIONS_GYP = (
    "Sealer, Removal of ISO after pour, Credit for unused Mobs, water hook-up, form work, work "
    "on podium level or below, pour stops, pre-pours of tubs/showers or party walls, metal lath "
    "or mesh reinforcements, gyp under any thresholds, stair treads, lightweight conc., "
    "mechanical ventilation, any caulking, any leveling, P&P Bonds, traffic control (provided by "
    "others)."
)

# GC audience narrative fallbacks — the GC templates historically shipped their
# Scope/Schedule/Exclusions as STATIC text (no token), so sidebar edits never
# reached them. annotate_templates.py now tokenizes them ({{scope_notes}},
# {{schedule_notes}}, {{exclusions}}); these constants reproduce the templates'
# ORIGINAL wording verbatim so a blank sidebar re-seeds the exact GC boilerplate.
# Scope steps stack under the bold "Scope:" label via "\n" -> <w:br/>
# (_set_t_multiline in proposal_writer). GC combo has no dedicated template — it
# uses the GC Resinous doc (see proposal_writer.TEMPLATE_PICKER), so epoxy + combo
# both map to the Resinous defaults below.
#
# ⚠ BYTE-IDENTICAL to the frontend catalog in frontend/js/proposal-review.js
# (GC_NARRATIVE_DEFAULTS). Edit BOTH sides together or the mid-draft audience
# re-seed (which matches a field against the other audience's default) breaks.
_DEFAULT_SCOPE_GC_RESINOUS = (
    "Perform relative humidity test on concrete slab prior to installation (if required)\n"
    "Prepare substrate surface profile utilizing mechanical means (grinding or shot blasting)\n"
    "Prep substrate (includes patch of minor substrate defects i.e., cracks, non-moving joints, divots, & spalls*)\n"
    "Install Resinous System  ^Patch material included:  xx gallons/kits.\n"
    "Assumes installation over: clean, sound & solid concrete substrate"
)
_DEFAULT_SCOPE_GC_POLISH = (
    "Prep substrate (includes patching of minor substrate defects i.e., cracks, divots, & spalls*)\n"
    "Grind and polish concrete with successive passes using finer grit pads for each pass\n"
    "Apply hardener/densifier & topical sealer\n"
    "Apply joint filler\n"
    "Assumes polish over: clean, sound & solid NEW concrete substrate"
)
_DEFAULT_SCOPE_GC_SEALER = (
    "Prep substrate (includes patching of minor substrate defects i.e., cracks, divots, & spalls*)\n"
    "Clean Concrete; -or- Perform 1-2 passes with planetary grinder -or- auto scrubber\n"
    "Apply [1 coat -or- up to 2 coats of clear concrete sealer\n"
    "Assumes sealer over: clean, sound & solid concrete substrate"
)
_DEFAULT_SCHEDULE_GC = (
    "[ 1 mob/phase ] Assumes all areas available at one time, approx. 1week to complete full scope"
)
_DEFAULT_EXCLUSIONS_GC_RESINOUS = (
    "Epoxy Paint Walls, Wall Patching (as may be reqr’d for new base), Demo of Existing "
    "Floor/Glue/Etc. (new slab), Excessive Patching (see exclusion detail below*), Nights & Weekends"
)
_DEFAULT_EXCLUSIONS_GC_POLISH = (
    "Cove Base, Dye, Demo of Existing Floor/Glue/Etc. (new slab), Excessive Patching (no more than "
    "1 bag per 1,000 sf, see exclusion detail below*), Removal of Existing Joint Filler (if any), "
    "Nights & Weekends"
)
_DEFAULT_EXCLUSIONS_GC_SEALER = (
    "Patching, Grinding, Joint Filler (see option), Polishing of Concrete, Cove Base, Dye, Demo of "
    "Existing Floor/Glue/Etc. (new slab), Excessive Patching / Grinding (no more than 1 bag per "
    "1,000 sf, see exclusion detail below*), Mock-Up, Nights & Weekends, Removal of Existing Joint "
    "Filler (if any)"
)


def _ensure_value_aliases(values: Dict[str, Any], audience=None) -> None:
    """Backfill blank token aliases / fallbacks in-place so the proposal never
    emits a raw {{token}} (e.g. job_name <- project_name, work_description <-
    address, site_visit_date <- bid date)."""
    for target, source in _VALUE_ALIASES:
        if _blank(values.get(target)) and not _blank(values.get(source)):
            values[target] = values[source]
    for target, sources in _VALUE_FALLBACKS:
        if _blank(values.get(target)):
            values[target] = next(
                (values[s] for s in sources if not _blank(values.get(s))), ""
            )
    # A blank site-visit date falls back to the BID date, and only when there is one. The
    # formatted header date is not evidence of a visit: the editor defaults it to TODAY when the
    # bid date is blank, so falling back to it printed "per site visit on <today>" while the
    # screen said "per plans and specifications provided". Unreachable while the browser sent
    # "0" for a blank field.
    if _blank(values.get("site_visit_date")):
        values["site_visit_date"] = (
            (values.get("bid_date_formatted") or values.get("bid_date") or "")
            if not _blank(values.get("bid_date")) else "")
    # Audience-aware narrative fallbacks. GC jobs get the GC templates' verbatim
    # Scope/Schedule/Exclusions (keyed by work_type, mirroring pick_template:
    # polish -> GC Polish, sealer -> GC Sealer, epoxy/combo/anything else -> GC
    # Resinous). Non-GC keeps today's Direct wording BYTE-IDENTICAL.
    is_gc = str(audience or values.get("audience") or "").strip().upper() == "GC"
    _wt = str(values.get("work_type") or "epoxy").lower()
    if _wt == "gyp":
        # Gyp uses ONE underlayment template regardless of audience.
        _scope_def, _excl_def, _sched_def = _DEFAULT_SCOPE_GYP, _DEFAULT_EXCLUSIONS_GYP, _DEFAULT_SCHEDULE
        # Gyp-only template tokens — backfill so generate never leaks a raw token
        # (frontend computeTokenValues normally supplies the SFs; these are the
        # defensive fallbacks + the fields the frontend doesn't compute).
        def _sf(v):
            s = str(v if v is not None else "").replace(",", "").strip()
            try:
                return f"{int(round(float(s))):,}" if s else "0"
            except (TypeError, ValueError):
                return s or "0"
        for _t in ("gyp_soft_sf", "gyp_hard_sf", "gyp_corridor_sf"):
            if _blank(values.get(_t)):
                values[_t] = _sf(values.get(_t))
        _thk = {"gyp_soft_thickness": '3/4"', "gyp_hard_thickness": '1"', "gyp_corridor_thickness": '3/4"'}
        for _t, _d in _thk.items():
            if _blank(values.get(_t)):
                values[_t] = _d
        if _blank(values.get("mobilizations_line")):
            values["mobilizations_line"] = "1 Mobilization to Site."
        # Gyp has no work_description input, so the generic address-alias (set
        # above) would leak the address into the spec line — force the gyp default
        # (the estimator refines the actual spec/drawings line in the doc editor).
        values["work_description"] = "per plans & specifications provided"
    elif is_gc:
        if _wt == "polish":
            _scope_def, _excl_def = _DEFAULT_SCOPE_GC_POLISH, _DEFAULT_EXCLUSIONS_GC_POLISH
        elif _wt == "sealer":
            _scope_def, _excl_def = _DEFAULT_SCOPE_GC_SEALER, _DEFAULT_EXCLUSIONS_GC_SEALER
        else:  # epoxy / combo / fallback -> GC Resinous (mirrors pick_template)
            _scope_def, _excl_def = _DEFAULT_SCOPE_GC_RESINOUS, _DEFAULT_EXCLUSIONS_GC_RESINOUS
        _sched_def = _DEFAULT_SCHEDULE_GC
    else:
        _scope_def = _DEFAULT_SCOPE_POLISH if _wt == "polish" else _DEFAULT_SCOPE_EPOXY
        _excl_def = _DEFAULT_EXCLUSIONS
        _sched_def = _DEFAULT_SCHEDULE
    if _blank(values.get("exclusions")):
        values["exclusions"] = _excl_def
    if _blank(values.get("schedule_notes")):
        values["schedule_notes"] = _sched_def
    if _blank(values.get("scope_notes")):
        values["scope_notes"] = _scope_def
    # WORK "Notes:" line ({{work_notes}} in the Direct epoxy/polish + gyp WORK
    # sections) — an editable per-job note (e.g. VCT "ghosting" warnings). Always
    # coerce to a string so the line renders "Notes:" with NO raw token even when
    # the estimator left it blank; they fill it from the fields sidebar.
    values["work_notes"] = str(values.get("work_notes") or "")
    # Header date token: M/D/YY from the ISO bid_date — backfilled so a caller that
    # omits the pre-formatted value (e.g. the "View files" rebuild path) can't leak
    # a raw {{bid_date_formatted}} into the customer-facing proposal.
    if _blank(values.get("bid_date_formatted")):
        _bd = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(values.get("bid_date") or "").strip())
        if _bd:
            _y, _mo, _d = _bd.groups()
            values["bid_date_formatted"] = f"{int(_mo)}/{int(_d)}/{_y[2:]}"
    # The GC spec line's "Drawings ... dated" (intake `drawings_dated`, an ISO date), M/D/YY like
    # the header date. The browser sends it (computeTokenValues); this is the same rule for a
    # replayed payload that holds only the date. Something typed that is not an ISO date prints as
    # typed. A blank stays blank: the GC file then prints Kyle's own date in its place
    # (proposal_writer.TEMPLATE_TOKEN_DEFAULTS), and nothing invents one here.
    if _blank(values.get("drawings_dated_formatted")) and not _blank(values.get("drawings_dated")):
        _dd = str(values.get("drawings_dated")).strip()
        _dm = re.match(r"^(\d{4})-(\d{2})-(\d{2})", _dd)
        values["drawings_dated_formatted"] = (
            f"{int(_dm.group(2))}/{int(_dm.group(3))}/{_dm.group(1)[2:]}" if _dm else _dd)
    # Polish's Area and Total rows are WHOLE-LINE tokens -- "{{area_description}}"
    # and "{{total_label}}", not an amount token beside static words -- so the
    # base_bid/material_tax backfills above never reach them and a payload without
    # them prints the LITERAL "{{total_label}}" where the customer's Total belongs.
    # The live browser always sends both (proposal-review.js computeTokenValues), so
    # the hole only opens on a REPLAY of a frozen payload -- /api/admin/proposal-pdf,
    # a revision's file links, the To-Dropbox re-file. Both formats below are
    # byte-identical to what that browser sends, so a replay reproduces the original
    # document rather than a differently-worded one.
    if _blank(values.get("area_description")) and not _blank(values.get("sqft")):
        _noun = ("polished concrete flooring" if _wt == "polish"
                 else "gypsum underlayment" if _wt == "gyp"
                 else "epoxy flooring")
        _area_sf = str(values.get("sqft")).strip()
        values["area_description"] = "~" + _area_sf + " sf of " + _noun
    # Mirrors the price-label override path, which composes this same string when
    # the estimator retitles the Total row (main: values["total_label"] =
    # f"{_t_amt} – {_t_lbl}"). En dash, spaced, per Kyle's template wording.
    if _blank(values.get("total_label")) and not _blank(values.get("total_formatted")):
        _tot_amt = str(values.get("total_formatted")).strip()
        values["total_label"] = _tot_amt + " – Total"


@app.get("/api/cover-letter/placeholders")
def api_cover_letter_placeholders(work_type: str = "epoxy",
                                  audience: str = "Direct") -> Dict[str, Any]:
    """What is still unfinished on the cover letter for this variant, and whether
    this variant has a letter at all.

    WHY A LIVE READ AND NOT A FIELD ON THE GENERATE RESPONSE. It was a field for
    one day and broke five ways, each the same sentence: the warning's input was
    not the input the document is built from. `generate_result` is persisted on
    the draft, never cleared, and `continueToDone` does not regenerate — so the
    Done page's copy could predate the estimator ticking the box, could describe
    the epoxy/Direct letter while a GC letter was about to be pinned (1
    instruction shown, 4 sent), or could arrive in a shape indistinguishable from
    "scanned and clean". Every one of those failed in the UNDER-reporting
    direction, which is the one that reaches a customer.

    The list is a pure function of `(work_type, audience)` — it is read off the
    TEMPLATE, so no estimator input is in it (see
    `cover_letter_writer.template_placeholders`). So the page asks for it with
    the variant it is actually about to send, and holds no copy to go stale.

    `has_letter` is here for the same reason: `/api/generate` REFUSES a work type
    with no letter of its own rather than sending the epoxy fallback, and a
    screen that can see that before pressing Generate beats discovering it as a
    400. Never 404s — an unmapped variant answers `has_letter: false` with an
    empty list, which is a true statement and not an error."""
    aud = (audience or "").strip() or None
    has = cover_letter_writer.has_template(work_type, aud)
    # AN EMPTY LIST WHEN THERE IS NO LETTER, not the fallback's. `pick_template`
    # resolves an unmapped work type to (epoxy, Direct), so asking it about a
    # sealer bid would answer with the EPOXY letter's instructions -- a list of
    # things wrong with a page that is never going to be built, since
    # /api/generate refuses that combination outright. "No letter" and "nothing
    # on page 1" are the same answer here, and this keeps the two fields from
    # contradicting each other.
    return {
        "work_type": str(work_type or "epoxy").strip().lower(),
        "audience": audience,
        "has_letter": has,
        "placeholders": (cover_letter_writer.template_placeholders(work_type, aud)
                         if has else []),
    }


@app.get("/api/default-notes")
def api_default_notes(work_type: str = "epoxy") -> Dict[str, Any]:
    """Standard proposal NOTES for a work type — the frontend pre-fills the
    editable Notes box with these so the estimator can tweak them per job."""
    wt = str(work_type or "epoxy").lower()
    return {"work_type": wt, "notes": _DEFAULT_NOTES.get(wt) or _DEFAULT_NOTES.get("epoxy") or []}


@app.get("/api/proposal-template")
def api_proposal_template(request: Request, work_type: str = "epoxy", audience: str = "Direct") -> Response:
    """The REAL proposal template, as an ordered list of editable blocks, for
    Proposal Review's document editor (replaces the old hand-built HTML
    approximation — the estimator now edits the actual .docx text/layout).

    `id` is that paragraph's index in `proposal_writer.iter_editable_blocks` —
    the SAME walk `/api/generate` uses (via `_apply_paragraph_overrides`) to
    resolve `paragraph_overrides` back onto the pristine template, so an id
    from this response always lands on the exact right paragraph as long as
    the template file itself hasn't changed (see `_template_version`, echoed
    here as `template_version` so the frontend can detect a stale cached id
    set after a deploy).

    `in_block` marks paragraphs inside a repeatable/priced region
    (price_line, single_bid, remodel, tax_breakout, has_options, system,
    room, alternate, notes) — the frontend renders those read-only (driven by
    the pricing sidebar + engine), never as freely-editable text.

    Fidelity metadata (so the editor looks like the Word file, not an
    approximation): per-block `align`/`list` flags + `runs` (formatted
    segments — bold lead-ins, Zetta Serif sizes/colors; tokens isolated per
    segment, see proposal_writer._block_runs), per-block `txbx` (which
    floating text box it lives in), and a top-level `geometry` payload (page
    size/margins, each box's page position, and the anchored letterhead
    artwork — served by /api/proposal-template/media).
    """
    template_path = proposal_writer.pick_template(work_type, audience or None)
    if not template_path.exists():
        raise HTTPException(404, f"Proposal template not found: {template_path.name}")

    # ── Cache/ETag key ────────────────────────────────────────────────────
    # This string is the ONE input to both the ETag and the block cache, so the
    # two can never disagree about what "unchanged" means. That matters more
    # than the speed: `_apply_paragraph_overrides` resolves an override back
    # onto the template BY POSITION (the id is `iter_editable_blocks`'s walk
    # index), so serving blocks from a stale template would land an
    # estimator's edits on the wrong paragraphs or drop them silently.
    #   * `_template_proposal_version` hashes the .docx content — a re-annotated
    #     template changes it and the cache misses; a redeploy of identical bytes
    #     does not (it used to be the mtime, which every deploy moved).
    #   * `_BLOCK_SCHEMA_VERSION` covers a change to the block SHAPE in code.
    #   * work_type/audience are included even though they only select the
    #     file, because the payload echoes them back.
    # Read once, not twice: two `stat()` calls could straddle a template
    # rewrite and produce a payload whose `template_version` disagrees with
    # its own ETag — exactly the mismatch the frontend uses to decide an id
    # set is stale.
    tver = _template_proposal_version(template_path)
    version = f"{work_type}:{audience}:{tver}:s{_BLOCK_SCHEMA_VERSION}:c{_BLOCK_CODE_VERSION}"
    etag = _etag_of(version)
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    # Answer the revalidation BEFORE opening the .docx. This endpoint used to
    # re-parse the template and rebuild all ~172 blocks and then send no body:
    # 109 ms of CPU per 304 on a warm process, 84-99 ms on the other Direct
    # templates (measured at the handler, medians of 4 alternating A/B rounds).
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)

    with _PROPOSAL_TEMPLATE_LOCK:
        cached = _PROPOSAL_TEMPLATE_CACHE.get(version)
    if cached is not None:
        return Response(content=cached, media_type="application/json", headers=headers)

    d = docx.Document(str(template_path))
    # Original templates differ on whether the value after a WORK label colon
    # inherits bold. Normalize preview metadata to the generated DOCX.
    proposal_writer._normalize_work_label_formatting(d)
    # The PRICE rows Kyle tucked into the margin print their square in the column (the REBID
    # layout); the render does this to the pristine template before anything else, so the editor
    # reads the same paragraph properties — the same `para` its bullet / indent presses are
    # measured against and the writer applies them to. No paragraph is added or removed.
    proposal_writer._untuck_price_bullets(d)
    # The same tag fill_proposal puts on the Options heading before Phase 0, so
    # `paragraph_removable` answers here exactly as it will at generate time.
    proposal_writer._mark_options_headings(d)
    # The Options heading(s) the writer spaces from above. Only a FREE one (the GC files, where the
    # heading is a plain paragraph) is a block the editor renders itself; a {{#has_options}}
    # heading is the editor's own #options-heading. Held as a set so the walk below keeps the
    # same element proxies alive and membership is by element identity.
    _options_heads = set(proposal_writer.options_heading_paragraphs(d))
    # A template with no {{#price_line}} region (the GC files) prints its option / manual / combo
    # lines under that free heading, cloned from the first of Kyle's money rows there. The editor
    # mounts its price-line island after the heading and draws it with the model row's paragraph
    # properties, so both are named here, held (so the walk's element proxies are the same ones)
    # and found by identity. None when the template prints them through a region.
    _anchor = proposal_writer.price_lines_anchor(d)
    anchor_ids: dict = {}
    options_heading_ids = []
    blocks = []
    for idx, kind, p_elem, in_block, text, txbx_idx in proposal_writer.iter_editable_blocks(d):
        if in_block is None and p_elem in _options_heads:
            options_heading_ids.append(idx)
        if _anchor is not None:
            if p_elem is _anchor[0]:
                anchor_ids["heading_id"] = idx
            if p_elem is _anchor[1]:
                anchor_ids["model_id"] = idx
        p = Paragraph(p_elem, d)
        style_name = None
        try:
            style_name = p.style.name if p.style is not None else None
        except Exception:  # noqa: BLE001 — a style lookup failure is cosmetic only
            style_name = None
        bold = any(r.bold for r in p.runs if r.bold is not None)
        blocks.append({
            "id": idx,
            "kind": kind,
            "text": text,
            "style": {"name": style_name, "bold": bold},
            "in_block": in_block,
            # Floating-text-box membership: True/False kept for callers that
            # only care front-page-vs-body; `txbx` pairs the block with its
            # box's geometry. Display placement only — ids are unaffected.
            "in_txbx": txbx_idx is not None,
            "txbx": txbx_idx,
            "align": proposal_writer._para_align(p),
            # "does this paragraph carry Word numbering at all" — TRUE for a bulleted WORK/NOTES
            # row AND for a numbered Terms clause, so it cannot answer "what does it print".
            # `para.bullet` / `para.marker` do that; this stays as the fallback for a level whose
            # definition cannot be read.
            "list": proposal_writer._para_is_list(p_elem),
            # PRICE-list rows (numId=3). They print their bullet since the REBID layout
            # (2026-09-25; they were flattened before), and the ribbon's indent moves one between
            # the list's two levels, square and "o" (proposal_writer._para_price_list).
            "price_flat": proposal_writer._para_price_list(p_elem),
            # The paragraph's own Word properties: {bullet, indent (twips), locked}. The
            # toolbar cannot render a bullet toggle without knowing whether the bullet is
            # currently on, cannot show an indent it cannot read, and — the part that matters —
            # cannot know to hide both on a numbered TERMS AND CONDITIONS clause, where
            # dropping the numbering silently renumbers every clause below it. `locked` is that
            # answer, computed from the template's numbering definitions, not guessed from
            # `list` (which is True for the contract clauses too).
            "para": proposal_writer.para_props(d, p_elem),
            "runs": proposal_writer._block_runs(p_elem, p),
            # What the writer does with this paragraph's SIZE, so the editor shows it at the size
            # it prints (the per-box shrink itself comes from POST /api/proposal-fit):
            #   hp         — the paragraph mark's size (`_fit_hp`): how tall it prints EMPTY,
            #                which the shrink never scales;
            #   typed_hp   — the size words typed into it print at (`typed_run_size`), and
            #   typed_sized  whether that run carries a size of its own;
            #   removable  — may a `removed` override take it out (`paragraph_removable`).
            "fit": _block_fit(d, p_elem, in_block, txbx_idx),
        })

    geometry = proposal_writer.template_geometry(d)
    # What the render changes about the layout beyond the values -- the Terms pages rebuilt as one
    # section with a repeating letterhead, Kyle's hand-split clauses rejoined, a WORK line that
    # would print only its label left out -- as block ids of THIS walk, so the editor makes the
    # same changes from the plan the writer applies (proposal_writer.render_adjustments). On the
    # same document the blocks were read from: none of the passes above adds or removes a
    # paragraph, so the ids are the pristine template's.
    render_adjustments = proposal_writer.render_adjustments(d)
    payload = {
        "work_type": work_type,
        "audience": audience,
        "template_name": template_path.name,
        "template_version": tver,
        # A draft saved before the version became a content hash carries the file's
        # mtime. It still belongs to THIS content when it was taken at or after this
        # second (see `template_versions`); 0 = no legacy stamp is. The editor's
        # restore guards apply the same rule the backend's `_template_version_accepts` does.
        "template_version_legacy_floor_s": template_versions.legacy_floor_s(template_path),
        # Older content versions of THIS file whose saved edits still land on the same paragraphs
        # (`template_versions.PREDECESSOR_VERSIONS`: a template replaced by a re-saved form with a
        # proven-identical walk). The editor's savedVersionMatches accepts them, as
        # `_template_version_accepts` does at generate.
        "template_version_predecessors": list(template_versions.predecessor_versions(template_path)),
        # What a blank token prints on this template -- Kyle's own placeholder on the GC spec,
        # finish and addenda lines (proposal_writer.TEMPLATE_TOKEN_DEFAULTS). The editor shows the
        # same words for a blank field that fill_proposal prints; it never sends them back.
        "token_defaults": proposal_writer.template_token_defaults(work_type, audience or None),
        "geometry": geometry,
        "blocks": blocks,
        # Ids of the free-paragraph Options heading(s), so the editor can draw the blank lines
        # above it (price_overrides.options_gap) exactly where the writer prints them. Top-level
        # rather than a per-block field: the block shape, which _BLOCK_SCHEMA_VERSION pins, is
        # unchanged, and a browser holding an older body simply draws no gap lines on GC.
        "options_heading_ids": options_heading_ids,
        # Where the editor mounts the option / manual / combo price lines on a template that has no
        # {{#price_line}} region: {"heading_id": the block they follow, "model_id": the block whose
        # paragraph properties they are drawn with -- the row the writer clones}. null on every
        # template that prints them through a region, and on an older body: the editor then mounts
        # them as it always did. Top-level for the reason above.
        "price_lines_anchor": (anchor_ids if len(anchor_ids) == 2 else None),
        # Top-level for the same reason: the block shape is unchanged. See proposal_writer
        # .render_adjustments for the fields; a browser holding an older body has none and draws
        # the template as it was.
        "render_adjustments": render_adjustments,
    }
    # Built through JSONResponse so the cached bytes ARE the bytes this
    # endpoint has always sent — same encoder, same separators, same
    # content-type — and a cache hit is byte-identical to a miss by
    # construction rather than by resemblance. Bytes are immutable, so no
    # caller can mutate a later response by editing an earlier one.
    body = JSONResponse(content=jsonable_encoder(payload)).body
    with _PROPOSAL_TEMPLATE_LOCK:
        _PROPOSAL_TEMPLATE_CACHE[version] = body
    return Response(content=body, media_type="application/json", headers=headers)


# Media (letterhead artwork) served straight out of the template package.
# Kyle's templates bake the entire page design — buffalo logo, DATE:/JOB
# NAME: labels, the red PROPOSAL stamp, the bordered WORK/PRICE/NOTES/
# ACCEPTANCE frame with its rotated labels — into full-page PNGs under
# word/media/, so rendering these behind the text gives the editor the exact
# printed look with no hand-drawn approximation.
_MEDIA_CONTENT_TYPES = {
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
    "gif": "image/gif", "bmp": "image/bmp", "tiff": "image/tiff",
    "emf": "image/emf", "wmf": "image/wmf", "svg": "image/svg+xml",
}


@app.get("/api/proposal-template/media")
def api_proposal_template_media(request: Request, work_type: str = "epoxy",
                                audience: str = "Direct", name: str = "") -> Response:
    """One media part (by basename) from the picked template's package.
    Whitelisted against the package's own word/media/ listing — a crafted
    `name` can't reach any other part (no separators survive the basename
    match), and unknown names 404."""
    import zipfile
    template_path = proposal_writer.pick_template(work_type, audience or None)
    if not template_path.exists():
        raise HTTPException(404, f"Proposal template not found: {template_path.name}")
    version = f"{work_type}:{audience}:{name}:{_template_proposal_version(template_path)}"
    etag = _etag_of(version)
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    # Before the unzip, not after: the old order inflated a ~90 KB PNG out of
    # the package and then threw it away on every revalidation. The name is
    # already inside `version`, so a client can only be holding a matching tag
    # for a name this package actually served — an unknown name has no tag to
    # match and still falls through to the 404 below.
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    try:
        with zipfile.ZipFile(str(template_path)) as z:
            allowed = {n.rsplit("/", 1)[-1]: n for n in z.namelist()
                       if n.startswith("word/media/") and "/" not in n[len("word/media/"):]}
            part = allowed.get(name)
            if not part:
                raise HTTPException(404, "No such media in this template")
            data = z.read(part)
    except zipfile.BadZipFile as exc:
        raise HTTPException(500, "Template package is unreadable.") from exc
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    ctype = _MEDIA_CONTENT_TYPES.get(ext, "application/octet-stream")
    return Response(content=data, media_type=ctype, headers=headers)


@app.get("/api/proposal-font/{name}")
def api_proposal_font(request: Request, name: str) -> Response:
    """The proposal typeface (Zetta Serif) for the editor, to signed-in staff only.

    Licensed, so it lives behind the login: this is an /api route, and `_auth_gate` refuses an
    unauthenticated request with a 401 before it gets here. `name` is a public name looked up in
    proposal_fonts.FONTS; it is never joined onto a path, and anything else is a 404. See
    proposal_fonts.py for the why, and frontend/js/proposal-fonts.js for the page that asks."""
    hit = proposal_fonts.load(name)
    if hit is None:
        raise HTTPException(404, "No such font")
    data, etag = hit
    headers = {"ETag": etag, "Cache-Control": proposal_fonts.CACHE_CONTROL,
               "X-Content-Type-Options": "nosniff"}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=proposal_fonts.MEDIA_TYPE, headers=headers)


@app.on_event("startup")
def _report_proposal_font() -> None:
    """Say ONCE, loudly, when the licensed proposal font is not on this box.

    Neither git nor the image carries Zetta Serif any more; compose mounts it from the host. A
    host without the files gets an EMPTY mount from Docker, boots, passes /healthz and prints every
    PDF in a substitute font, so this log line is the only thing on the box that says so. A log
    line and nothing more: never a failed boot, and never /healthz, which must stay cheap and must
    not flap (the Basisboard outage). See proposal_fonts.py."""
    try:
        proposal_fonts.report_once(log)
    except Exception as exc:  # noqa: BLE001 — a font check is never worth a failed boot
        log.warning("Proposal font check failed: %s", exc)


# Block-model SCHEMA version for /api/proposal-template's ETag. The template
# ETag is otherwise keyed on the .docx content (and, since 2026-09-25, on the
# builders' source via _BLOCK_CODE_VERSION below), so a CODE change to the block
# dict (new fields, changed semantics) must not 304 into stale blocks. BUMP THIS
# whenever the block shape changes; it is the explicit, reviewable signal. v2: added `price_flat` (flush/bullet-less PRICE rows).
# v4: added `geometry.page.max_box` (the resize limit the drag handle must stop at). Nothing
# reads it yet, so a stale cache is harmless today — but Phase 3's handle would find the field
# missing on any browser holding a v3 response, which is a confusing way to learn about caching.
# v5: added per-block `para` ({bullet, indent, locked}) for the bullet/indent controls. NOT
# harmless if stale: a browser replaying a v4 response has no `locked` for any block, so it
# cannot tell a WORK row from a numbered contract clause. The frontend's fallback for a block
# with no `para` is therefore to offer no controls at all, and this bump is what makes sure it
# never has to.
# v6: `para` gained `marker` — what an ORDERED list level prints in front of the paragraph
# ("1." to "27." for the Terms and Conditions clauses). Stale is WRONG ON SCREEN, not merely
# degraded: with no `marker` the renderer falls back to `list`, which is what drew a red square
# in front of all 27 numbered clauses in the first place.
# v8 (2026-09-26, the bullets branch): the REBID price box. `para` gained `level` (w:ilvl) and
# `glyph` ("o" for the hollow sub-bullet), and the PRICE rows' `para.bullet` / `indent` are read off
# the UNTUCKED template (proposal_writer._untuck_price_bullets): the Direct files' rows used to
# report indent 0. Stale is WRONG ON SCREEN: the editor would draw those rows flush while the
# document prints them one bullet in, and measure its indent presses from the old 0.
#
# v8 (2026-09-26, the editor-parity branch): `fit` {hp, typed_hp, typed_sized, removable}, the sizes
# the writer's override path and overflow shrink give each paragraph, so the editor shows every line
# at the size the PDF prints it and knows which emptied lines Backspace may remove. A v7 body has no
# `fit`: the editor would show typed words at the page's 9pt and offer no line removal.
#
# v9 (2026-09-26, the editor release): both v8s at once. Each branch bumped 7 -> 8 on its own, so a
# browser holding EITHER branch's v8 body (staging served neither, but a local or review build did)
# would replay it as current, missing the other half: no `fit`, or `para` measured off the tucked
# template.
_BLOCK_SCHEMA_VERSION = "9"


def _block_fit(d, p_elem, in_block, txbx_idx) -> Dict[str, Any]:
    """One block's `fit` record for /api/proposal-template (see the block dict)."""
    typed_hp, typed_sized = proposal_writer.typed_run_size(d, p_elem)
    return {
        "hp": proposal_writer._fit_hp(p_elem),
        "typed_hp": typed_hp,
        "typed_sized": typed_sized,
        "removable": proposal_writer.paragraph_removable(d, p_elem, in_block, txbx_idx),
    }

# The code that BUILDS a block response, fingerprinted once at import. The ETag used to move on
# every deploy only by accident, because the template version was the file's mtime; now that it is
# a content hash, a change to template_geometry or the block dict with no schema bump would be
# answered 304 against a browser's old body. Folding the builders' own source in restores the
# refetch on exactly the deploys that could change the response, and never touches the override
# guard (template_version stays the template's content alone).
_BLOCK_CODE_VERSION = hashlib.sha256(b"\0".join(
    Path(_m).read_bytes() for _m in (__file__, proposal_writer.__file__, cover_letter_writer.__file__)
)).hexdigest()[:12]


def _template_proposal_version(path: Path) -> str:
    """The version an editor override is pinned to: a hash of the template's CONTENT.

    It was the file's mtime, and a deploy rewrites every mtime without changing a byte,
    so each deploy silently dropped every saved edit, including the edits on proposals
    customers had already been sent. `template_versions` explains the change and how a
    stamp saved before it is still honoured (`_template_version_accepts`)."""
    return template_versions.content_version(path)


def _template_version_accepts(pinned: str, path: Path) -> bool:
    """Whether overrides stamped `pinned` were captured against `path` as it is now.
    Accepts the current content hash, and a pre-hash mtime stamp taken after this
    content landed. An EMPTY stamp is the caller's decision (legacy caller = apply)."""
    return template_versions.accepts(pinned, path)


def _etag_of(version: str) -> str:
    """The weak ETag for a cache-version string — the SAME formula
    `_versioned_json` uses, so an endpoint that serves a pre-serialized body
    still revalidates against the identical tag. (Kept as its own function
    rather than folded into `_versioned_json`: `api_proposal_template` needs the
    tag before it has a payload to hand that helper. `test_proposal_template_cache`
    pins the two to each other so they cannot drift.)"""
    return 'W/"' + hashlib.md5(version.encode()).hexdigest()[:16] + '"'


# Parsed-and-serialized /api/proposal-template responses, keyed on the SAME
# string the ETag is derived from (see the endpoint). Rebuilding the block
# list costs 84-118 ms of CPU per request depending on the template, and the
# templates only change on a deploy — so this is the whole server cost of a
# Proposal Review load after the first.
#
# Bounded: `work_type` comes off the query string and `pick_template` FALLS
# BACK rather than raising, so every unmapped spelling would otherwise mint a
# fresh ~106 KB entry holding the Direct Epoxy body. There are 11 real
# (work_type, audience) pairs; 16 holds them all and evicts the junk.
_PROPOSAL_TEMPLATE_CACHE: cachetools.LRUCache = cachetools.LRUCache(maxsize=16)
# cachetools caches are documented as NOT thread-safe, and FastAPI runs a sync
# endpoint in a threadpool — two concurrent Proposal Review loads really can
# touch this at the same moment. The lock covers only the dict bookkeeping, never
# the ~100 ms build, so a miss still parses in parallel; the loser just stores a
# second identical body.
_PROPOSAL_TEMPLATE_LOCK = threading.Lock()


def _cover_letter_template_version(work_type: str, audience: Optional[str]) -> str:
    """The version string a cover-letter override id is pinned to:
    `"<work_type>:<audience>@<content hash>"` (`@<mtime_ns>` before 2026-09-25,
    still honoured by `template_versions.accepts_prefixed`).

    NOT the bare file version the proposal uses, and the difference is load-bearing.
    A block id is a position in a walk over ONE file, and the variant prefix makes
    sure a stamp names which one. It dates from when the stamp was an mtime: the
    seven cover letters are written by ONE generator run, so two variants could
    share an mtime, and a guard that only compared mtimes would accept a
    Direct/Combo override set against GC/Epoxy and rewrite whichever sentence
    happened to sit at that index, in a document a customer reads.

    `cover_letter_writer.variant_key` resolves the pair the same way the picker
    does (epoxy fallback, audience-agnostic gyp), so the stamp always names the
    file that was actually opened."""
    path = cover_letter_writer.pick_template(work_type, audience)
    return (cover_letter_writer.variant_key(work_type, audience) + "@"
            + _template_proposal_version(path))


@app.get("/api/coverletter-template")
def api_coverletter_template(request: Request, work_type: str = "epoxy",
                             audience: str = "Direct") -> Response:
    """The Cover Letter template for `(work_type, audience)`, as the same ordered
    list of editable blocks `/api/proposal-template` returns — restored
    2026-09-11 so Proposal Review can render the letter's own editable page(s)
    ahead of the proposal's, in the SAME document canvas (no separate tab this
    time — see cover_letter_enabled's docstring on GenerateIn).

    Keyed on BOTH, exactly like the proposal: `cover_letter_writer` mirrors
    `proposal_writer.TEMPLATE_PICKER`'s audience-first folders, including its
    asymmetry (gyp ignores audience; sealer and budget have no letter and fall
    back). An unmapped combination serves the fallback template rather than
    404-ing, because an empty editor is a worse answer than the wrong-but-usable
    one the proposal already gives.

    `id` is the paragraph's index in `proposal_writer.iter_editable_blocks` over
    THIS file — the walk `cover_letter_writer.fill_cover_letter` resolves
    `cover_letter_paragraph_overrides` against. `template_version` is
    `"<work_type>:<audience>@<content hash>"` (see `_cover_letter_template_version`),
    so a stale cached id set is detectable after the letter's content changes AND
    after an audience/work-type switch; `_generate` drops overrides that no longer match.

    Every block comes back with `in_block: null` — a letter has no
    priced/repeatable regions, so every paragraph is freely editable. Exactly ONE
    block, the floating date, comes back with `in_txbx: true` and a `txbx` index
    into `geometry.boxes` (which therefore holds exactly one entry): Hanz's
    example letter floats the date over the artwork rather than typing it on a
    line, and the editor needs to know it cannot place that one freely. The
    letterhead artwork arrives in `geometry.images`, served by
    /api/coverletter-template/media."""
    try:
        template_path, blocks, geometry = cover_letter_writer.describe_template(
            work_type, audience or None)
    except FileNotFoundError as exc:
        log.warning("Cover letter template lookup failed: %s", exc)
        raise HTTPException(404, "Cover letter template not found.") from exc

    payload = {
        "work_type": work_type,
        "audience": audience,
        # Folder + file: `Epoxy.docx` alone does not say which of Direct/ and GC/
        # the editor is showing, and those are two different documents.
        "template_name": template_path.relative_to(
            cover_letter_writer.TEMPLATES_ROOT / "CoverLetter").as_posix(),
        "template_version": _cover_letter_template_version(work_type, audience or None),
        # Pre-hash stamps at or after this second are still this content (see
        # `template_versions`). 0 = none are. The editor applies the same rule.
        "template_version_legacy_floor_s": template_versions.legacy_floor_s(template_path),
        "geometry": geometry,
        "blocks": blocks,
    }
    return _versioned_json(
        request, payload,
        version=f"cl:{payload['template_version']}:s{_BLOCK_SCHEMA_VERSION}:c{_BLOCK_CODE_VERSION}")


@app.get("/api/coverletter-template/media")
def api_coverletter_template_media(request: Request, work_type: str = "epoxy",
                                   audience: str = "Direct", name: str = "") -> Response:
    """One media part (by basename) from the picked cover-letter template's
    package — the letterhead artwork the editor draws the page on.

    Same whitelist-against-the-package's-own-listing as
    /api/proposal-template/media: a crafted `name` can't reach any other part
    (no separators survive the basename match), and unknown names 404."""
    import zipfile
    template_path = cover_letter_writer.pick_template(work_type, audience or None)
    if not template_path.exists():
        raise HTTPException(404, f"Cover letter template not found: {template_path.name}")
    try:
        with zipfile.ZipFile(str(template_path)) as z:
            allowed = {n.rsplit("/", 1)[-1]: n for n in z.namelist()
                       if n.startswith("word/media/") and "/" not in n[len("word/media/"):]}
            part = allowed.get(name)
            if not part:
                raise HTTPException(404, "No such media in this template")
            data = z.read(part)
    except zipfile.BadZipFile as exc:
        raise HTTPException(500, "Cover letter template package is unreadable.") from exc
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    ctype = _MEDIA_CONTENT_TYPES.get(ext, "application/octet-stream")
    version = (f"cl:{name}:"
               + _cover_letter_template_version(work_type, audience or None))
    etag = 'W/"' + hashlib.md5(version.encode()).hexdigest()[:16] + '"'
    headers = {"ETag": etag, "Cache-Control": "no-cache"}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    return Response(content=data, media_type=ctype, headers=headers)


@app.post("/api/generate", response_model=GenerateOut)
def api_generate(payload: GenerateIn, request: Request) -> GenerateOut:
    """The HTTP route. A real browser generate MAY write its values back to the draft.

    Since the Files page renders a SAVED payload through /api/draft/{id}/documents, this route's
    one browser caller is that page's rebuild for a draft with no payload at all, which builds its
    body from the draft's own fields at click time. That is a composition, so it is signed as the
    caller here, exactly as the browser signs the payloads it composes itself."""
    _sign_as_caller(payload.values, request)
    return _generate(payload, request, persist=True)


@app.post("/api/proposal-fit")
def api_proposal_fit(payload: GenerateIn, request: Request) -> Dict[str, Any]:
    """The size every text box of this payload PRINTS at, for the Proposal step's editor.

    Hanz, 2026-09-26: "please follow the text size of what is written in the proposal PDFs. Its
    different on the editor and on the output". The writer shrinks an overflowing box's runs down
    to a 0.60 floor; the editor ran its own browser-measured ladder that stopped at 0.75 and then
    clipped. So the editor now sends the body Continue would build and shows what comes back.

    Answered by the REAL fill (`_generate` with `fit_report`), not by a second estimate: which
    paragraphs a box holds at print time depends on region expansion, the frame padding
    `_pad_frame_boxes` keys on note text, the estimator's box overrides and the hand-sized
    paragraphs the shrink leaves alone, and a copy of that in the browser would drift from it.
    Writes nothing: no file, no event, no draft (see `_generate`).

    `boxes`: one `{id, scale, default_hp, exempt, at_floor, content_pt, usable_pt}` per text box
    (`proposal_writer._shrink_overflowing_text_boxes`), `id` being the box id in
    /api/proposal-template's geometry. `template_version` is the file the answer was computed on,
    so the editor can drop an answer that arrives after a base flip switched the template."""
    report: list = []
    _generate(payload, request, persist=False, want_estimate=False, fit_report=report)
    template_path = proposal_writer.pick_template(payload.work_type, payload.audience or None)
    return {
        "work_type": payload.work_type,
        "audience": payload.audience,
        "template_version": _template_proposal_version(template_path),
        "boxes": report,
    }


def _name_from_email(email: str) -> str:
    """"kyle.smith@wetreadwell.com" -> "Kyle Smith". The signature line's last resort."""
    return email.split("@")[0].replace(".", " ").replace("_", " ").title()


def _sign_as_caller(values: Dict[str, Any], request: Request) -> None:
    """Fill a blank estimator name and email from the signed-in caller — at COMPOSE time only.

    It lived inside `_generate` until 2026-09-25, and that made every render depend on who was
    signed in (see the signature block there). A composition is the one moment "who is doing this"
    is the right answer: the browser does it in computeTokenValues, and `api_generate` does it
    here for the body it is handed. Nothing that re-renders a saved payload calls this."""
    if not str(values.get("estimator_name") or "").strip():
        nm = ""
        try:
            claims = supabase_client.verify_token_claims(request.headers.get("authorization"))
            meta = claims.get("user_metadata") or {}
            nm = (meta.get("full_name") or meta.get("name") or "").strip()
        except Exception:  # noqa: BLE001
            nm = ""
        if not nm:
            em = (_user_email(request) or "").strip()
            if em:
                nm = _name_from_email(em)
        if nm:
            values["estimator_name"] = nm
    # The signature's contact line: the letter printed a literal "[ESTIMATOR EMAIL]" at the
    # customer until 2026-09-09. `cover_letter_writer` turns it into the whole line and drops the
    # separator when there is no address.
    if not str(values.get("estimator_email") or "").strip():
        em = (_user_email(request) or "").strip()
        if em:
            values["estimator_email"] = em


def _generate(payload: GenerateIn, request: Request, *,
              persist: bool = True,
              want_estimate: bool = True,
              fit_report: Optional[list] = None) -> Optional[GenerateOut]:
    """Final generate: fill xlsx + docx, return download links (xlsx / docx /
    on-demand pdf). The estimator downloads + files them manually.

    `persist=False` for the SERVER-SIDE REPLAYS — the on-demand customer PDF, a revision's file
    links, the To-Dropbox re-upload. Those re-run a payload that was frozen at some earlier
    moment; writing its values back would push that moment over the live draft (an old revision's
    replay is literally time travel). Only a browser POST, which carries the current state,
    persists.

    `want_estimate=False` SKIPS THE .xlsx ENTIRELY, and exactly one caller passes it: the
    customer's on-demand PDF at /api/admin/proposal-pdf, which reads `docx_download_url` and
    nothing else. It was filling a 653 KB workbook, caching it under a token nobody would ever
    request, and throwing it away — about 3.2 s of the ~3.5 s a customer spent staring at a
    spinner. The other two persist=False callers genuinely need the file: the revision download
    RETURNS the xlsx link, and To-Dropbox uploads the xlsx by name.

    DO NOT READ THIS AS THE `want_cover_letter` FLAG COMING BACK. That one changed the DOCUMENT —
    a customer received a proposal whose first page was missing, and could not tell. This changes
    no document at all: the .docx and the PDF rendered from it are byte-for-byte what they were,
    and `totals` comes off `payload.computed_bid`, never off the workbook. The only difference is
    an artefact nobody asked for is not built. A caller that DOES need the xlsx and passes False
    gets an empty `xlsx_download_url`, which its own `_FILE_CACHE.get` already turns into a
    refusal rather than a wrong file.

    THERE IS NO LONGER A WAY TO ASK FOR THE PROPOSAL WITHOUT THE LETTER, and that is the point.
    Three callers used to pass `want_cover_letter=False` — the customer PDF, a revision's file
    links and the To-Dropbox re-file — on the reasonable grounds that none of them read the
    separate letter document. Since 2026-09-09 the letter is prepended into the proposal's own
    bytes (see the cover-letter block below), so "the proposal without the letter" is a document
    missing its first page, and every one of those three callers wants that page. The cost is a
    wider blast radius, stated plainly: a cover-letter template that cannot fill now refuses the
    customer PDF and the Dropbox filing too, where before it refused only a live generate.

    `fit_report` (a list) is POST /api/proposal-fit's question: "what size does each text box of
    THIS payload print at". The proposal is filled exactly as for a download, the writer's overflow
    shrink records its decisions into the list, and the function returns None right after the
    fill: no cover letter, no file cache, no audit event, no draft write. Pass it only with
    persist=False and want_estimate=False, which is how the route calls it."""
    values = payload.values
    _ensure_state_name(values)
    # payload.work_type is authoritative; make sure it's in `values` so the
    # audience/work_type-keyed narrative fallback (_ensure_value_aliases) can't
    # mismatch the picked template when a caller omits work_type from values.
    values.setdefault("work_type", payload.work_type)
    _ensure_value_aliases(values, payload.audience)

    # The epoxy PRICE block itemizes Base Bid + Material Sales Tax. The frontend
    # fills these from the bid; backfill for any caller that doesn't so the
    # template never shows a raw token (Base Bid falls back to the flooring total,
    # Material Sales Tax to $0.00).
    if not str(values.get("base_bid_formatted") or "").strip():
        values["base_bid_formatted"] = (values.get("lump_sum_formatted")
                                        or values.get("total_formatted") or "")
    # Asked BEFORE the backfill below: a payload that never said what the sales tax was has not
    # said the job is exempt (price_rules.tax_rule reads an unknown figure as taxable).
    _sales_known = bool(str(values.get("material_tax_formatted") or "").strip())
    if not _sales_known:
        values["material_tax_formatted"] = "$0.00"

    # Site-visit phrase (epoxy template uses {{site_visit_phrase}}): "per site visit
    # on <date>", or "per plans and specifications provided" when there was no site
    # visit — explicit toggle, or a blank / N/A date (Kyle: no more "per site visit on N/A").
    _sv = str(values.get("site_visit_date") or "").strip()
    if values.get("no_site_visit") or not _sv or _sv.upper() == "N/A":
        values["site_visit_phrase"] = "per plans and specifications provided"
    else:
        values["site_visit_phrase"] = f"per site visit on {_sv}"

    # When the estimator marked ≥1 shown option, the proposal shows the base via
    # {{#single_bid}} and each option relative to it. Force the displayed base total
    # from the base room so the printed base EQUALS the deduct denominator
    # (savings = base_total − option_total). Runs before the PRICE layout so the
    # tax block below derives base_bid_formatted from the corrected total.
    _base_room = next((r for r in (payload.rooms or [])
                       if isinstance(r, dict) and r.get("is_base")), None)
    _has_shown_options = any(
        isinstance(r, dict) and not r.get("is_base") and r.get("show", True)
        and float((r.get("bid") or {}).get("total") or 0) > 0
        for r in (payload.rooms or []))
    if _base_room and _has_shown_options:
        try:
            _btf = _fmt_usd(float((_base_room.get("bid") or {}).get("total")))
            if _btf:
                values["total_formatted"] = _btf
        except (TypeError, ValueError):
            pass

    # THE PRICE BLOCK, BY THE RULE (price_rules.tax_rule — the editor runs the same rule, and
    # test_price_rules_parity.py runs both). Hanz, 2026-09-25: the estimate sheet decides WHETHER
    # there is tax — Taxable? for material sales tax, Remodel Tax? for remodel tax — and the TAX
    # control decides only the layout, "One line" or "Broken out". A sheet with no tax is tax
    # exempt, and tax exempt is one line whatever the layout (Hanz, 2026-09-28; the rule does it,
    # so a payload frozen with Broken out on such a sheet prints "(tax exempt)" and no Total row
    # under a base line of the same figure). So the base line, the
    # parenthetical and which rows print all come out of one call, on every template: the Direct
    # files' {{#tax_breakout}} / {{#remodel}} regions and the GC / Gyp files' plain paragraphs are
    # told the same thing, and a row whose tax does not apply is taken out of either kind
    # (fill_proposal `price_rows`). No row prints "$0 – Remodel Tax" on a job with no remodel.
    #
    # Computed server-side every time rather than trusting the payload's own base bid: a replayed
    # payload was frozen elsewhere, and the rule is what makes the printed rows add up.
    _free_rows = proposal_writer.template_free_tax_rows(payload.work_type, payload.audience)
    _total_v = _parse_usd(values.get("total_formatted")) or 0.0
    _sales_v = _parse_usd(values.get("material_tax_formatted")) or 0.0
    _remodel_amt = next((str((r or {}).get("amount_formatted") or "").strip()
                         for r in (payload.remodel or []) if isinstance(r, dict)
                         and str((r or {}).get("amount_formatted") or "").strip()), "")
    _remodel_v = (_parse_usd(values.get("tax_amount_formatted"))
                  or _parse_usd(_remodel_amt) or 0.0)
    _taxable = price_rules.flag(values.get("price_taxable"),
                                (_sales_v > 0) if _sales_known else True)
    _remodel_on = price_rules.flag(values.get("price_remodel_on"),
                                   _remodel_v > 0 or bool(_remodel_amt))
    _layout = price_rules.layout_for(
        values.get("tax_layout"), values.get("tax_inclusion"),
        free_rows=bool(_free_rows["material"] or _free_rows["remodel"]),
        taxable=_taxable, remodel_on=_remodel_on)
    _rule = price_rules.tax_rule(_total_v, _sales_v, _remodel_v, taxable=_taxable,
                                 remodel_on=_remodel_on, layout=_layout)
    # The remodel row's printed amount, spelled the way the page sent it.
    _remodel_str = (_remodel_amt or str(values.get("tax_amount_formatted") or "").strip()
                    or _fmt_usd(_remodel_v))
    if not str(values.get("tax_amount_formatted") or "").strip():
        values["tax_amount_formatted"] = _remodel_str
    _remodel_lines = [{"amount_formatted": _remodel_str}] if _rule["remodel"] else []
    _tax_breakout = bool(_rule["material"] or _rule["total"])
    _price_rows = {"material": _rule["material"], "remodel": _rule["remodel"],
                   "total": _rule["total"]}
    values["base_tax_phrase"] = _rule["phrase"]
    # The base line equals the Total minus the tax rows that print — in the Total's own money style.
    # Only the rows that PRINT: a tax the page does not show is still in the price the customer pays.
    _printed_tax = []
    if _rule["material"]:
        _printed_tax.append(values.get("material_tax_formatted"))
    if _rule["remodel"]:
        _printed_tax.append(values.get("tax_amount_formatted") if _free_rows["remodel"] else _remodel_str)
    _base_line = _base_bid_less_printed_tax(values.get("total_formatted"), _printed_tax)
    if _base_line is not None:
        values["base_bid_formatted"] = _base_line

    # Combo WORK lists the real picked epoxy system as "Option 1: <name>" (from
    # the Epoxy!A22 dropdown), falling back to the generic label.
    if not str(values.get("epoxy_system_name") or "").strip():
        a22 = str(payload.cell_values.get("Epoxy!A22") or "").strip()
        values["epoxy_system_name"] = a22 if (a22 and "Options" not in a22) else "Epoxy System"

    # Sign the proposal with the estimator THE PAYLOAD names (the templates' old hardcoded
    # "Troy Holmes" is now the {{estimator_name}} token). The browser writes the name and the
    # email from the signed-in user when it composes the payload (computeTokenValues), so both
    # ride the saved draft and every revision snapshot; `api_generate` does the same for the one
    # caller that composes on the server (`_sign_as_caller`).
    #
    # NEVER FROM THIS REQUEST. This used to backfill a blank name and email from whoever was
    # signed in, which made the document depend on who pressed the button: the estimator's
    # Download signed a payload with no email as themselves, while the customer's copy of the
    # SAME pinned payload, rendered server-to-server with nobody signed in, printed no address.
    # One payload, two documents — and a replay could never reproduce the send. A name missing
    # beside a present email is derived from THAT email, which is a fact of the payload.
    if not str(values.get("estimator_name") or "").strip():
        em = str(values.get("estimator_email") or "").strip()
        if em:
            values["estimator_name"] = _name_from_email(em)

    # Doc-editor per-line DISPLAY overrides for the PRICE section (display TEXT
    # only — never touches cell_values, the .xlsx, or the totals; see
    # _sanitize_price_overrides). Applied to the manual price lines + option lines
    # below, and to the single_bid base amount/tax phrase after the tax layout.
    _pov = _sanitize_price_overrides(payload.price_overrides)

    def _edited_line(key: str, amount: str, phrase: str = "") -> Optional[str]:
        """The estimator's own text for one whole price line, or None when he left it alone.

        The live shape (`lines2`) is resolved against TODAY's amount and tax wording, so a line he
        re-worded still follows the estimate; a line saved before that shape existed (`lines`)
        prints exactly as it was saved."""
        if key in _pov["lines2"]:
            return price_rules.resolve_line(_pov["lines2"][key], amount, phrase)
        return _pov["lines"].get(key) or None

    def _line_para(key: str, pos: Optional[str] = None, index: Optional[int] = None,
                   text: str = "x") -> dict:
        """What one PRICE line's bullet prints (Kyle's REBID layout, the estimator's override on
        top): price_rules.resolve_line_props, the same rule the editor draws with."""
        return price_rules.resolve_line_props(
            key, pos, text, price_rules.line_props_for(_pov, key, pos, index))

    def _extra_rows(key: str, where: str) -> list:
        """The lines typed above (`before`) or below (`after`) one price line, as label-only
        {{#price_line}} rows: their own paragraphs, cloned from the price row itself, so they
        print in the price box's own font rather than the document default."""
        return [{"label": t, "amount_formatted": "", "_typed": True,
                 "_para": _line_para(key, where, i, t)}
                for i, t in enumerate(_pov[where].get(key) or [])]

    def _legacy_split(key: str, amount: str, phrase: str = "", candidates=()) -> Optional[tuple]:
        """A line saved in the OLD shape (`lines`), laid out the way the editor lays it out on load:
        (the lines typed above it, the price line, the lines typed below it), each exactly as saved
        — or None: a line in the live shape, no old-shape line, or nothing to lay out (no line
        break in it). price_rules.split_legacy_line has the rule, with the parts the editor passes
        migrateLine for the same line (`candidates`: the other figures an old line could have frozen
        in, the Total for a base or an option line)."""
        if key in _pov["lines2"] or not _pov["lines"].get(key):
            return None
        return price_rules.split_legacy_line(_pov["lines"][key], amount, phrase, candidates)

    def _split_rows(key: str, where: str, texts: list) -> list:
        """The lines an old-shape line typed above (`before`) or below (`after`) itself, as the
        same label-only rows `_extra_rows` makes. The editor makes them the line's `before` /
        `after` when it has none there yet (so a stored bullet for that position is theirs); with
        some there already they are extra, and print the default."""
        has_own = bool(_pov[where].get(key))
        return [{"label": t, "amount_formatted": "", "_typed": True,
                 "_para": _line_para(key, where, None if has_own else i, t)}
                for i, t in enumerate(texts)]

    def _priced(key: str, amount: str, label: str, phrase: str = "", candidates=()) -> list:
        """One price line as {{#price_line}} rows: the lines above it, the line, the lines below."""
        own = _edited_line(key, amount, phrase)
        split = _legacy_split(key, amount, phrase, candidates) if own is not None else None
        above = below = []
        if split:
            above, below = _split_rows(key, "before", split[0]), _split_rows(key, "after", split[2])
            own = split[1]
        row = ({"label": own, "amount_formatted": ""} if own is not None
               else {"label": label, "amount_formatted": amount})
        row["_para"] = _line_para(key, text=own if own is not None else label)
        return _extra_rows(key, "before") + above + [row] + below + _extra_rows(key, "after")

    # Structured PRICE option lines -> repeatable {{#price_line}} rows.
    price_line_dicts = []
    for _i, pl in enumerate(payload.price_lines or []):
        label = str((pl or {}).get("label") or "").strip()
        try:
            amt = float((pl or {}).get("amount") or 0)
        except (TypeError, ValueError):
            amt = 0.0
        if label and amt:
            _key = "manual:" + str(_i)
            # WHOLE-LINE override for this manual line wins: the estimator rewrote the
            # entire line, so put it in the label and blank the amount (the writer's
            # _strip_leading_separator drops the orphaned " – " and prints it verbatim).
            if _key in _pov["lines2"] or _pov["lines"].get(_key):
                price_line_dicts.extend(_priced(_key, _fmt_usd(amt), label))
                continue
            row = {"label": label, "amount_formatted": _fmt_usd(amt), "_para": _line_para(_key)}
            # Legacy per-field override (positional by ORIGINAL price_lines index).
            _mov = _pov["manual"][_i] if _i < len(_pov["manual"]) else None
            if _mov:
                if _mov.get("label"):
                    row["label"] = _mov["label"]
                if _mov.get("amount"):
                    row["amount_formatted"] = _mov["amount"]
            price_line_dicts.extend(_extra_rows(_key, "before") + [row] + _extra_rows(_key, "after"))

    # Recommended ALTERNATE system -> a 0/1-item {{#alternate}} block + a second
    # estimate tab. Tax-inclusive total; flooring = total − remodel tax.
    acb = payload.alternate_computed_bid or {}
    alt_fb = acb.get("alternate_full_bid") or {}
    alt_meta = acb.get("alternate") or {}
    alternates = []
    alternate_arg = None
    alt_total = None
    if alt_fb.get("total_base_bid"):
        alt_total = float(alt_fb["total_base_bid"])
        alt_remodel = float(alt_fb.get("remodel_tax") or 0)
        alt_label = (payload.alternate_label or alt_meta.get("label") or "Alternate System").strip()
        alternates = [{
            "system_name": alt_label,
            "lump_sum_formatted": _fmt_usd(alt_total - alt_remodel),
            "remodel_tax": _fmt_usd(alt_remodel),
            "total_formatted": _fmt_usd(alt_total),
        }]
        alternate_arg = {"sf": alt_meta.get("sf"),
                         "material_sub": alt_meta.get("material_sub"),
                         "label": alt_label}
        # Doc-editor DISPLAY overrides for the ALTERNATE SYSTEM block (name + each
        # row's amount/label). Display-only — updates the {{#alternate}} docx item
        # only; alternate_arg (the .xlsx tab) keeps the COMPUTED figures. Amounts
        # ride the item dict; static labels via private keys rewritten in place by
        # proposal_writer._apply_price_label_overrides.
        _aov = _pov["alternate"]
        if _aov:
            if _aov.get("name"):
                alternates[0]["system_name"] = _aov["name"]
            if _aov.get("flooring_amount"):
                alternates[0]["lump_sum_formatted"] = _aov["flooring_amount"]
            if _aov.get("remodel_amount"):
                alternates[0]["remodel_tax"] = _aov["remodel_amount"]
            if _aov.get("total_amount"):
                alternates[0]["total_formatted"] = _aov["total_amount"]
            if _aov.get("flooring_label"):
                values["_alt_flooring_label_override"] = _aov["flooring_label"]
            if _aov.get("remodel_label"):
                values["_alt_remodel_label_override"] = _aov["remodel_label"]
            if _aov.get("total_label"):
                values["_alt_total_label_override"] = _aov["total_label"]

    # Non-base priced options. Render them through the existing {{#price_line}}
    # block (which sits under the "Options:" heading, right after the base bid),
    # so the Direct templates need NO structural change: each option is
    # "$8,310 – <system> as described above (…)" or "($6,000) – Deduct VE … in
    # lieu of <base>". Any per-option notes fold inline. The base bid itself shows
    # via {{#single_bid}}. (The GC files have no {{#price_line}}: the writer prints these rows
    # directly under their free "Options & Unit Prices" heading instead, as the editor draws them
    # -- proposal_writer._insert_price_lines_under_headings. Gyp's sits under its own
    # {{#has_options}}.)
    #
    # EACH OPTION FOLLOWS ITS OWN TAB (price_rules.tax_rule, the same rule as the base): one line
    # carrying its total and its own tax wording.
    #
    # ALWAYS ONE LINE. Hanz, 2026-09-28: "Options should only be total amount, cannot be broken
    # out ... Only the base bid would be broken out or one line." Broken out is the base bid's
    # alone, so an option has no tax rows of its own under any layout, and its figure is its whole
    # tax-inclusive total: "(tax exempt)" when its own tab has no tax, its own INCLUDED wording
    # otherwise. The screen's twin is renderOptionLinesPreview in proposal-review.js.
    _options = _build_options(payload.rooms, values, payload.work_type)
    _option_lines = []
    for _o in _options:
        _label = _o["price_desc"]
        if _o.get("notes_joined"):
            _label += " — " + _o["notes_joined"].replace("\n", "; ")
        _amount = _o["price_formatted"]
        _oid = str(_o.get("id") or "")
        _key = "option:" + _oid
        if _oid and (_key in _pov["lines2"] or _pov["lines"].get(_key)):
            # WHOLE-LINE override wins (whole line in the label, blank amount → the
            # writer strips the orphaned separator and prints it verbatim).
            # The option's tax-inclusive total, which an old-shape line could have frozen in (the
            # editor's candidates for it): on one line it IS the amount.
            _option_lines.extend(_priced(_key, _o.get("amount") or _amount, _label,
                                         _o.get("tax_phrase") or "", _o.get("candidates") or []))
        else:
            # Legacy per-field override, keyed by the option's id.
            _oov = _pov["options"].get(_oid) if _oid else None
            if _oov:
                if _oov.get("label"):
                    _label = _oov["label"]
                if _oov.get("amount"):
                    _amount = _oov["amount"]
            _option_lines.extend((_extra_rows(_key, "before") if _oid else [])
                                 + [{"label": _label, "amount_formatted": _amount,
                                     "_para": _line_para(_key)}]
                                 + (_extra_rows(_key, "after") if _oid else []))
    # Options first, then the estimator's manual "Add for" price lines.
    price_line_dicts = _option_lines + price_line_dicts

    # Combo per-option breakout (pre-formatted on the frontend): Option 1 (Epoxy) +
    # Option 2 (Polish), each with its own flooring / Kansas Remodel Tax / Total.
    # When present these LEAD the PRICE section and the combined single-bid line is
    # suppressed — the two option totals ARE the base price (per Treadwell's combo
    # proposal format).
    # Coerce with str() BEFORE stripping — a caller can send {"label": 123} or
    # {"label": {"a": 1}} (bad client state, a stale draft, a hand-built request);
    # calling .strip() on the raw value first raised AttributeError and 500'd the
    # whole endpoint. Cap the list too: it drives one deep-copied paragraph set
    # per entry in the docx, and nothing legitimate ever sends more than a handful.
    _combo_lines = []
    for c in (payload.combo_options or [])[:50]:
        if not isinstance(c, dict):
            continue
        # Which line this is, for its bullet: the page sends the line's key ("combo:epoxy.flooring")
        # and, for a typed line, where it sits and which one it is. A payload composed before that
        # carries none of it and gets the default for its kind — a typed line's "o", a money line's
        # square — which is what an untouched line prints anyway.
        _ck = str(c.get("key") or "combo:")[:120]
        _cpos = c.get("pos") if c.get("pos") in ("before", "after") else None
        _cidx = c.get("idx") if isinstance(c.get("idx"), int) and not isinstance(c.get("idx"), bool) else None
        if c.get("extra") is True:
            # A line the estimator typed above or below a combo price line: its own paragraph,
            # kept exactly as typed — a blank one included, which is the blank line he added.
            _t = str(c.get("label") or "")
            _combo_lines.append({"label": _t, "amount_formatted": "", "_typed": True,
                                 "_para": _line_para(_ck, _cpos or "after", _cidx, _t)})
            continue
        label = str(c.get("label") or "").strip()
        amount_formatted = str(c.get("amount_formatted") or "").strip()
        # An OLD-SHAPE combo line: the page composed its label from the old-shape line itself
        # (`lines`), breaks and all, before the combo lines carried their key — or its key still
        # holds one. Laid out like every other old-shape line (_legacy_split): the lines round it
        # print as its typed lines, and only the line itself is the money line.
        _cs = (price_rules.split_legacy_line(c.get("label"), amount_formatted)
               if isinstance(c.get("label"), str) and (
                   not c.get("key") or (_ck not in _pov["lines2"] and _pov["lines"].get(_ck)))
               else None)
        if _cs:
            label = _cs[1].strip()
        if label or amount_formatted:
            _combo_lines.extend(_split_rows(_ck, "before", _cs[0]) if _cs else [])
            _combo_lines.append({"label": label, "amount_formatted": amount_formatted,
                                 "_para": _line_para(_ck)})
            _combo_lines.extend(_split_rows(_ck, "after", _cs[2]) if _cs else [])
    if _combo_lines:
        # The combined single-bid line is suppressed below (single_bid=[]), but
        # the template's "Options:" heading is a {{#has_options}} block that
        # lives NESTED INSIDE {{#single_bid}} — suppressing single_bid also
        # deletes it. If there are extra option/manual price lines after the
        # combo breakout, restore the heading as a label-only price_line row
        # (empty amount_formatted, stripped of its dash separator in
        # proposal_writer._strip_leading_separator) so those lines aren't
        # visually indistinguishable from the combo base price. Skip it when
        # there's nothing after the breakout — an empty "Options:" would have
        # nothing to introduce. And skip it where the template keeps its OWN heading, which
        # {{#single_bid}} does not take with it (the GC files: "Options & Unit Prices"): the
        # lines print under that one, and a second heading would print a second blank gap and
        # the lines typed under the heading twice.
        if price_line_dicts and not proposal_writer.template_lines_under_heading(
                payload.work_type, payload.audience):
            # `_options_heading`: this row IS the Options heading on this layout, so the blank
            # lines the estimator set above the heading print above it (options_gap). It prints
            # what the editor shows there -- a renamed heading as renamed, and the lines typed
            # under it -- because on this layout the template's own heading is gone.
            _combo_lines = (_combo_lines
                            + [{"label": _edited_line("heading_options", "") or "Options:",
                                "amount_formatted": "", "_options_heading": True,
                                "_para": _line_para("heading_options")}]
                            + _extra_rows("heading_options", "after"))
        price_line_dicts = _combo_lines + price_line_dicts

    # The {{#room}} block is unused now (options ride the price_line block) — strip it.
    rooms_arg = []

    # Base bid shows via {{#single_bid}} — EXCEPT when the combo breakout supplies its
    # own Option 1/Option 2 base lines, in which case suppress the combined line.
    _single_bid = [] if _combo_lines else None

    # "Options:" label prints when there ARE option lines; else it's stripped.
    _has_options = bool(price_line_dicts)

    # Doc-editor DISPLAY overrides for the base bid line (single_bid): the shown
    # base AMOUNT and the tax phrase. Applied last so they win over the tax-layout
    # defaults set above. The Total / Material Sales Tax / Remodel rows stay
    # engine-computed — only the base line's own display text is overridable.
    # (Combo suppresses single_bid, so these no-op there — combo stays read-only.)
    if _pov["single_bid"].get("amount"):
        values["base_bid_formatted"] = _pov["single_bid"]["amount"]
    if _pov["single_bid"].get("tax_phrase"):
        values["base_tax_phrase"] = _pov["single_bid"]["tax_phrase"]
    # The base line's DESCRIPTION (the noun between the amount and the tax phrase,
    # e.g. "Epoxy flooring as described above") is static text in each template,
    # not a token — so proposal_writer replaces it in place at fill time. Passed
    # via a private (underscore) key so the flat {{token}} pass ignores it. Only
    # set when overridden: absent → each template keeps its own wording (no
    # per-template default to drift, no regression for GC/Gyp variants).
    if _pov["single_bid"].get("desc"):
        values["_base_desc_override"] = _pov["single_bid"]["desc"]

    # Doc-editor DISPLAY overrides for the tax rows (Material Sales Tax / Remodel /
    # Total) — amount + label, display-only. Applied AFTER the tax layout so the
    # included-mode base collapse (base_bid_formatted = total_formatted, above) ran
    # on the COMPUTED total and can't pick up an override. Gated to the Direct
    # epoxy/polish/combo templates whose tax rows are engine-owned blocks (the
    # editable islands only mount there); gyp/GC tax rows are FREE paragraphs edited
    # via paragraph_overrides, so a stale row override must never touch them. Amount
    # tokens (material_tax_formatted / total_formatted) and the {{#remodel}} item
    # amount ride the values dict / _remodel_lines; the static row LABELS are
    # rewritten in place by proposal_writer._apply_price_label_overrides via private
    # keys (only set when overridden, so each template keeps its own wording).
    _rows_ok = (str(payload.work_type or "").lower() in ("epoxy", "polish", "combo")
                and str(payload.audience or "Direct").strip().lower() != "gc")
    if _rows_ok:
        _st = _pov["rows"].get("sales_tax") or {}
        if _st.get("amount"):
            values["material_tax_formatted"] = _st["amount"]
        if _st.get("label"):
            values["_sales_tax_label_override"] = _st["label"]
        _rm = _pov["rows"].get("remodel") or {}
        if _rm.get("amount"):
            for _rl in _remodel_lines:
                _rl["amount_formatted"] = _rm["amount"]
        if _rm.get("label"):
            values["_remodel_label_override"] = _rm["label"]
        _tt = _pov["rows"].get("total") or {}
        if _tt.get("amount"):
            values["total_formatted"] = _tt["amount"]
        if _tt.get("label"):
            values["_total_label_override"] = _tt["label"]
        # Polish's Total line is a single {{total_label}} token ("$X – Total"), not
        # "{{total_formatted}} – Total" — recompose it when either part is overridden
        # (matches the frontend format `${fmtUSD(total)} – Total`).
        if _tt.get("amount") or _tt.get("label"):
            _t_amt = _tt.get("amount") or values.get("total_formatted") or ""
            _t_lbl = _tt.get("label") or "Total"
            values["total_label"] = f"{_t_amt} – {_t_lbl}"

    # WHOLE-LINE overrides (state.price_overrides.lines): the estimator rewrote an
    # ENTIRE line. Display-only. combo/option/manual lines were already folded into
    # the price_line rows above; base/tax/total/headings/alternate lines are replaced
    # in place by proposal_writer._apply_line_overrides via private keys. Gated like
    # the tax rows for base/sales_tax/remodel/total (Direct epoxy/polish/combo);
    # headings + the alternate block apply wherever the template carries them.
    #
    # The live shape (`lines2`) is resolved here against the figures the rows above just settled —
    # the base line's own amount and parenthetical, each tax row's amount, the Total — so a line he
    # re-worded prints TODAY's money (see _edited_line). The lines typed above and below these rows
    # ride `_line_extras`, and proposal_writer inserts each as its own paragraph cloned from the
    # row it sits next to; a row that does not print takes its extra lines with it.
    _row_parts = {
        "base": (values.get("base_bid_formatted") or "", values.get("base_tax_phrase") or ""),
        "sales_tax": (values.get("material_tax_formatted") or "", ""),
        "remodel": ((_remodel_lines[0].get("amount_formatted") if _remodel_lines else _remodel_str) or "", ""),
        "total": (values.get("total_formatted") or "", ""),
        "heading_base": ("", ""), "heading_options": ("", ""),
        # The ALTERNATE flooring row's tax wording is the TEMPLATE's (price_rules.alt_flooring_phrase:
        # Epoxy's literal "(material sales tax INCLUDED)", or {{base_tax_phrase}} on Polish and Combo)
        # — the phrase its ⟦tax⟧ marker resolves to, the one the editor declares on the line too. With
        # none declared, a keystroke anywhere in the price box stored the line with an empty marker
        # and the customer's document dropped the wording (review of fix 7, finding 1).
        "alt_name": ("", ""),
        "alt_flooring": ("", price_rules.alt_flooring_phrase(
            proposal_writer.template_alt_flooring_row(payload.work_type, payload.audience)
            if alternates else "", values.get("base_tax_phrase") or "")),
        "alt_remodel": ("", ""), "alt_total": ("", ""),
    }
    _whole = {k: _edited_line(k, *parts) for k, parts in _row_parts.items()}
    # An OLD-SHAPE line on one of these rows is laid out the way the editor lays it out on load
    # (_legacy_split): the row prints the line itself, and the lines typed round it ride `_extras`
    # below like the ones typed there since. Not the headings: a heading carries no bullet, so a
    # break in one prints as the blank line it always was.
    _split = {}
    for _k, (_amt, _ph) in _row_parts.items():
        if _k in price_rules.HEADING_LINE_KEYS or _whole[_k] is None:
            continue
        _s = _legacy_split(_k, _amt, _ph, [values.get("total_formatted") or ""] if _k == "base" else ())
        if _s:
            _split[_k] = _s
            _whole[_k] = _s[1]
    # The base line and the "Base Bid" heading print his words only where the editor draws them as
    # the page's own lines (a {{#single_bid}} template: Epoxy and Combo Direct). On Polish Direct,
    # GC and Gyp the editor draws the TEMPLATE's paragraph there, so words that rode a base pick in
    # from an Epoxy tab were printed while the screen showed the computed line, and nothing asked
    # (review of the 2026-09-26 release). They stay in the draft for a base whose template draws
    # them. proposal_writer.page_built_lines has the rule; the lines typed round them follow it too.
    _drawn = proposal_writer.template_page_built_lines(payload.work_type, payload.audience)
    for _k in ("base", "heading_base"):
        if not _drawn[_k]:
            _whole[_k] = None
    if _rows_ok:
        if _whole["base"]:      values["_line_base"] = _whole["base"]
        if _whole["sales_tax"]: values["_line_sales_tax"] = _whole["sales_tax"]
        if _whole["remodel"]:   values["_line_remodel"] = _whole["remodel"]
        if _whole["total"]:
            # Polish's Total line is the whole-line {{total_label}} token; epoxy/
            # combo use "{{total_formatted}} – Total" (replaced in place).
            if str(payload.work_type or "").lower() == "polish":
                values["total_label"] = _whole["total"]
            else:
                values["_line_total"] = _whole["total"]
    if _whole["heading_base"]:    values["_line_heading_base"] = _whole["heading_base"]
    if _whole["heading_options"]: values["_line_heading_options"] = _whole["heading_options"]
    if _whole["alt_name"]:        values["_line_alt_name"] = _whole["alt_name"]
    if _whole["alt_flooring"]:    values["_line_alt_flooring"] = _whole["alt_flooring"]
    if _whole["alt_remodel"]:     values["_line_alt_remodel"] = _whole["alt_remodel"]
    if _whole["alt_total"]:       values["_line_alt_total"] = _whole["alt_total"]
    _extras = {}
    for _k in ("base", "sales_tax", "remodel", "total", "heading_base", "heading_options",
               "alt_name", "alt_flooring", "alt_remodel", "alt_total"):
        if _k in ("base", "sales_tax", "remodel", "total") and not _rows_ok:
            continue
        if _k in _drawn and not _drawn[_k]:
            continue                       # a line the editor does not draw here: see _drawn above
        # The ALTERNATE rows' typed lines print too: the editor draws them (and makes them, with
        # Enter), so a line typed under "$30,000 – Total" that reached the screen and not the PDF was
        # a line the customer never read (review of fix 7, finding 4). They are cloned inside the
        # {{#alternate}} block, so with no alternate they go with it.
        _b, _a = price_rules.extras_for(_pov, _k)
        _spec: Dict[str, Any] = {}
        # Nearest the row, the lines its old-shape line typed round it (_split, _split_rows).
        _sb = _split_rows(_k, "before", _split[_k][0]) if _k in _split else []
        _sa = _split_rows(_k, "after", _split[_k][2]) if _k in _split else []
        if _b or _a or _sb or _sa:
            _spec = {"before": _b + [r["label"] for r in _sb],
                     "after": [r["label"] for r in _sa] + _a,
                     "before_para": [_line_para(_k, "before", i, t) for i, t in enumerate(_b)]
                                    + [r["_para"] for r in _sb],
                     "after_para": [r["_para"] for r in _sa]
                                   + [_line_para(_k, "after", i, t) for i, t in enumerate(_a)]}
        # The row's OWN bullet, only where the estimator set one: an untouched template row prints
        # Kyle's own numbering, untucked (proposal_writer._untuck_price_bullets). The alternate's
        # name is the exception — the file puts that heading on the PRICE list, and a heading
        # carries no bullet (price_rules.HEADING_LINE_KEYS).
        if _k in _pov["line_props"] or _k == "alt_name":
            _spec["para"] = _line_para(_k)
        if _spec:
            _extras[_k] = _spec

    # GC additional-phase amount: force the estimator's cell value into the GC
    # Clarifications text ONLY when they changed it off the $4,500 default; else
    # each GC template keeps its native $5,000/$2,300 wording. Private (underscore)
    # key so the flat {{token}} pass ignores it (proposal_writer._apply_gc_phase_override
    # rewrites the static clause in place). Direct proposals are unaffected — they
    # track the cell through the {{#notes}} "$xxxx" bullet instead.
    _ppo = _phase_price_override_amount((payload.values or {}).get("phase_price"))
    if _ppo:
        values["_phase_price_override"] = _ppo

    # Fill estimate workbook — unless the caller has said it will not read it. See the
    # `want_estimate` paragraph in this function's docstring for why exactly one caller does.
    xlsx_bytes: Optional[bytes] = None
    if want_estimate:
        try:
            xlsx_bytes = estimate_writer.fill_estimate(
                values,
                cell_values=payload.cell_values,
                extras=payload.extras,
                alternate=alternate_arg,
                tab_copies=payload.tab_copies,
                tab_labels=payload.tab_labels,
                tab_order=payload.tab_order,
                tab_structs=payload.tab_structs,
                lock_overrides=payload.lock_overrides,
            )
        except Exception as exc:
            log.exception("Estimate fill failed")
            raise HTTPException(500, "Failed to generate the estimate. Please try again.") from exc

    # Version guard for the document editor's paragraph_overrides. Their ids are
    # positions in iter_editable_blocks over a SPECIFIC template file; a re-annotation
    # (e.g. the GC Scope/Schedule/Exclusions tokenization) shifts those ids, so a
    # draft captured against the old template could land an edit on the wrong
    # paragraph. If the client echoed a template_version and it no longer matches the
    # current template, drop the overrides (fail-safe). Empty = legacy caller = apply.
    # "Matches" means the same CONTENT (`_template_version_accepts`), never the file's
    # mtime: this path also re-renders pinned revisions for the portal, so a guard that
    # tripped on every deploy stripped Kyle's edits out of proposals already sent.
    _template_path = proposal_writer.pick_template(payload.work_type, payload.audience or None)
    _cur_template_version = _template_proposal_version(_template_path)
    _para_overrides = payload.paragraph_overrides
    # box_overrides ids are positions in the same walk over the same template file, so they go
    # stale for exactly the same reason and are dropped by the same guard. Extending this block
    # rather than adding a second one keeps the two from drifting apart.
    _box_overrides = payload.box_overrides
    if (payload.template_version
            and not _template_version_accepts(payload.template_version, _template_path)):
        log.warning(
            "Dropping %d paragraph_override(s) and %d box_override(s): "
            "stale template_version %r != current %r",
            len(_para_overrides or []), len(_box_overrides or {}),
            payload.template_version, _cur_template_version)
        _para_overrides = []
        _box_overrides = {}

    # Fill proposal document
    try:
        # Epoxy WORK section lists each picked system as its own row (1 system →
        # "System: …", 2+ → "Option 1/2: …") via the template's {{#system}} block.
        systems_arg = (_build_epoxy_systems(payload.cell_values, values,
                                             _sanitize_sheet_systems(payload.sheet_systems))
                       if str(payload.work_type or "").lower() == "epoxy" else None)
        # Doc-editor DISPLAY overrides for the WORK rows, applied by option index
        # over the computed systems. Nothing here touches cell_values or the
        # price — display text only. Ignored for non-epoxy (systems_arg is None).
        #
        # `name_line` / `texture_line` / `area_line` are the WHOLE ROW as the estimator
        # rewrote it, static words and all — the only channel that can delete text like
        # " SF of epoxy flooring". A row that carries one prints it verbatim and stops
        # tracking the sheet; a row that does not is still composed from the tokens
        # below, so a changed square footage still flows through. The narrower per-field
        # keys stay for drafts saved under the older island editor.
        #
        # An override applies to THAT ROW ONLY. Rewriting row 1 leaves rows 2+ reading
        # "Option 2:" / "Option 3:", because the computed prefix is a per-index default
        # rather than a sequence contract, and silently rewriting a row nobody opened in
        # a document a customer receives is the worse failure. `lf_clause` stays computed
        # (it is composed into the Area line, which the estimator edits as one line).
        if systems_arg:
            for i, ov in enumerate(_sanitize_system_overrides(payload.system_overrides)):
                if i >= len(systems_arg):
                    break
                systems_arg[i].update(ov)
        docx_bytes = proposal_writer.fill_proposal(
            work_type=payload.work_type,
            audience=payload.audience,
            values=values,
            price_lines=price_line_dicts,
            alternates=alternates,
            systems=systems_arg,
            remodel=_remodel_lines,
            # WHICH TAX ROWS PRINT, by the rule, on every template: a row whose tax does not apply
            # is taken out whether the file wraps it in a {{#block}} or authors it as a plain
            # paragraph (GC, Gyp), and one-line takes out the Total too.
            price_rows=_price_rows,
            # The lines typed above and below the base / tax / total rows and the headings.
            line_extras=_extras,
            rooms=rooms_arg,
            # Base shows via {{#single_bid}} normally; suppressed for the combo
            # breakout (its Option 1/Option 2 lines are the base price).
            single_bid=_single_bid,
            # Editable NOTES (estimator's edits, else standard boilerplate).
            notes=_notes_for(payload.work_type, payload.notes, (payload.values or {}).get("phase_price")),
            # PRICE layout: itemize tax lines only when "broken out"; show the
            # "Options:" label only when options exist.
            tax_breakout=_tax_breakout,
            has_options=_has_options,
            # Proposal Review's document editor: free-text paragraph edits
            # outside the priced/repeatable regions (see /api/proposal-template).
            # Version-guarded above (stale template_version -> dropped).
            paragraph_overrides=_sanitize_paragraph_overrides(_para_overrides),
            box_overrides=_box_overrides,
            # The blank lines above the Options heading, as the editor drew them (absent = 2).
            options_gap=_pov.get("options_gap"),
            # ...and the lines he typed ON that gap, printed above its blank lines (the editor's
            # typeOnGapLine): price_overrides.before.heading_options.
            options_gap_typed=_pov["before"].get("heading_options"),
            # ...each with its own bullet (a typed line on the gap is a heading's, so none by default).
            options_gap_typed_para=[_line_para("heading_options", "before", i, t) for i, t
                                    in enumerate(_pov["before"].get("heading_options") or [])],
            fit_report=fit_report,
        )
    except FileNotFoundError as exc:
        # The message names a path on this server (proposal_writer writes the absolute one).
        log.error("Proposal template missing: %s", exc)
        raise HTTPException(500, "Proposal template not found.") from exc
    except Exception as exc:
        log.exception("Proposal fill failed")
        raise HTTPException(500, "Failed to generate the proposal. Please try again.") from exc
    if fit_report is not None:
        return None

    # ── The optional Cover Letter, merged onto the FRONT of the proposal ────
    #
    # Built AFTER the proposal, from the SAME `values` dict — by this point
    # _ensure_value_aliases and the epoxy_system_name / bid_date_formatted
    # backfills have all run, so the letter and the proposal cannot disagree
    # about the job name, the system or the date.
    #
    # THEN PREPENDED INTO THE PROPOSAL'S OWN BYTES, so the letter is page 1 of
    # ONE document instead of a second file (`docx_merge`, which explains how).
    # Every consumer inherits it without knowing it exists: the .docx download,
    # the LibreOffice PDF, the portal's /api/admin/proposal-pdf and the
    # To-Dropbox copy. The old shape — its own cache token, its own
    # /api/admin/cover-letter-pdf, and a has_cover_letter flag for the portal to
    # act on — reached no customer at all, because the portal implemented none
    # of it. The ESTIMATOR did have one -- a "Cover letter .docx" button on the
    # Done page -- and it is removed with this change, which is exactly why
    # `cover_letter_placeholders` below exists: without that button, nothing on
    # screen would say a page 1 had been built at all.
    #
    # AND IT REFUSES LOUDLY. A cover letter that failed to build cannot be
    # allowed to return 200 with the proposal alone: the estimator would read
    # "generated", press Send, and the customer would receive a document with
    # its first page missing and nothing on screen saying so.
    if payload.cover_letter_enabled:
        _cl_audience = payload.audience or None
        # NO FALLBACK LETTER, EVER. `pick_template` resolves an unmapped work type
        # to (epoxy, Direct) so the old editor always had something to show. That
        # is the wrong answer now the letter is signed paperwork: a sealer or
        # budget bid has no letter of its own, and the epoxy one would open a GC
        # sealer contract in the owner's voice, name Treadwell Epoxy as the
        # system, and offer epoxy-only adders. Refuses by name — the estimator
        # asked for a letter, so silently sending the wrong one and silently
        # sending none are both worse than being told which work types have one.
        if not cover_letter_writer.has_template(payload.work_type, _cl_audience):
            raise HTTPException(
                400,
                f"There is no cover letter written for a {payload.work_type} bid, "
                f"so one cannot be added. Untick 'Cover letter' to generate the "
                f"proposal on its own.")
        _cl_path = cover_letter_writer.pick_template(payload.work_type, _cl_audience)
        _cl_cur_version = _cover_letter_template_version(payload.work_type, _cl_audience)
        _cl_overrides = payload.cover_letter_paragraph_overrides
        if (payload.cover_letter_template_version
                and not template_versions.accepts_prefixed(
                    payload.cover_letter_template_version,
                    cover_letter_writer.variant_key(payload.work_type, _cl_audience),
                    _cl_path)):
            # Same fail-safe as the proposal's template_version guard, plus the
            # variant: the ids are positions in a walk over a SPECIFIC file, so a
            # regenerated template — or a switch between Direct and GC, or
            # between work types — can land an edit on the wrong paragraph.
            log.warning(
                "Dropping %d cover-letter paragraph override(s): stale "
                "cover_letter_template_version %r != current %r",
                len(_cl_overrides or {}),
                payload.cover_letter_template_version, _cl_cur_version)
            _cl_overrides = {}
        try:
            cover_letter_bytes = cover_letter_writer.fill_cover_letter(
                work_type=payload.work_type,
                audience=_cl_audience,
                values=values,
                paragraph_overrides=_sanitize_cover_letter_overrides(_cl_overrides),
            )
            docx_bytes = docx_merge.prepend_cover_letter(docx_bytes,
                                                         cover_letter_bytes)
            # FOR THE LOG ONLY — the estimator is warned by the page, which
            # reads /api/cover-letter/placeholders live. This line exists so a
            # letter that went out with draft instructions on it is answerable
            # afterwards from the container logs, which is the one question a
            # stale-free UI still cannot answer retrospectively.
            _cl_placeholders = cover_letter_writer.template_placeholders(
                payload.work_type, _cl_audience)
            if _cl_placeholders:
                log.warning("Cover letter for %r still carries %d unresolved "
                            "placeholder(s): %s",
                            values.get("project_name") or "(unnamed)",
                            len(_cl_placeholders), "; ".join(_cl_placeholders))
        except FileNotFoundError as exc:
            log.error("Cover letter template missing: %s", exc)
            raise HTTPException(500, "Cover letter template not found.") from exc
        except Exception as exc:  # noqa: BLE001 — re-raised as a named refusal
            log.exception("Cover letter fill/merge failed (work_type=%s, "
                          "audience=%s, template=%s): %s: %s",
                          payload.work_type, _cl_audience, _cl_path.name,
                          type(exc).__name__, exc)
            raise HTTPException(
                500, "Failed to generate the cover letter. Please try again.") from exc

    project_name = (values.get("project_name") or "Untitled Project").strip()

    # Cache files for download (Done screen download buttons hit /api/file/{token}).
    # The docx token doubles as the PDF source: /api/file/{docx_token}/pdf renders
    # it on demand via LibreOffice.
    safe_name = (project_name or "proposal").replace(" ", "_")[:80]
    # No workbook was built, so there is nothing to hand a token to. Caching b"" under a real
    # token would be worse than an empty string: the caller's `_FILE_CACHE.get` would SUCCEED and
    # the estimator would download a zero-byte .xlsx named after their project.
    xlsx_token = "" if xlsx_bytes is None else _cache_file(
        xlsx_bytes,
        f"{safe_name}_estimate.xlsx",
        XLSX_MEDIA_TYPE,
    )
    docx_token = _cache_file(
        docx_bytes,
        f"{safe_name}_proposal.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    # Audit trail: who generated this proposal, for what, and where it landed.
    fb = (payload.computed_bid or {}).get("full_bid") or {}
    drafts.log_event(
        request.headers.get("x-project-id"),
        _user_email(request),
        "generated",
        {
            "project_name": project_name,
            "total": fb.get("total_base_bid"),
            "alternate_total": alt_total,
            "alternate_label": (alternates[0]["system_name"] if alternates else None),
            "price_lines_count": len(price_line_dicts),
            "work_type": payload.work_type,
            "audience": payload.audience,
        },
    )

    # Persist the generated proposal as a SAVED PROJECT so it appears in the
    # unified, domain-wide Projects list for everyone (not just whoever was
    # mid-edit). Normal flow already autosaved the draft while editing; this is
    # belt-and-suspenders so a proposal is never generated without a visible
    # project. Keyed on the draft id (X-Project-Id); non-fatal on failure.
    draft_id = (request.headers.get("x-project-id") or "").strip()
    if persist and draft_id and draft_id != "no-draft":
        try:
            # MERGE onto the existing draft data — never DROP fields the payload
            # doesn't carry. Critically preserves proposal_payload / generate_result
            # (the step-5 "To Dropbox" re-upload + the portal PDF read them back);
            # a plain replace here wiped them, breaking re-generation server-side.
            #
            # AND NEVER LET THE PAYLOAD'S ECHO OF PRICING OVERWRITE THE DRAFT. `values` is a spread
            # of the whole page state as it stood when the payload was BUILT (the last "Continue"),
            # so any re-generate from a stored payload — "View files" from Projects, the download
            # 404 self-heal, a revision replay — carries that moment's rooms, base_tab_id, lump sum
            # and even its own nested proposal_payload. Merging those over a draft that has since
            # been re-priced is how the newer pricing gets silently reverted: the portal page reads
            # `rooms` straight from the draft, and its base-only price falls back to `computed_bid`.
            # The draft is the authority for these keys whenever it already has them; the payload
            # may only SEED them on the belt-and-suspenders first save.
            existing = (drafts.load_draft(draft_id) or {}).get("data") or {}
            incoming = dict(values)
            for _k in _GENERATE_WRITEBACK_DRAFT_AUTHORITY:
                if _k in existing:
                    incoming.pop(_k, None)
            proj_data = {**existing, **incoming}
            proj_data["work_type"] = payload.work_type
            proj_data.setdefault("project_name", project_name)
            if payload.computed_bid and "computed_bid" not in existing:
                proj_data["computed_bid"] = payload.computed_bid
            # AND NEVER LET IT UNDO A PERSON'S FILING EITHER. `values` also echoes the server-owned keys (is_test, archived,
            # assigned_estimator) as that page's blob held them when the payload was built, and `proj_data` above lays the echo
            # over the stored copy. keep_server_owned makes the stored value of each of the three win, as it does for the
            # browser's own save, so a payload built before Test? or Move to Active was pressed (or the project was reassigned or
            # archived) cannot put the old answer back; a key the row has never had is still seeded from the payload.
            drafts.save_draft(draft_id, proj_data, owner_email=_user_email(request), keep_server_owned=True)
        except Exception as exc:  # noqa: BLE001 — never block the download
            log.warning("generate: project save failed: %s", exc)

    return GenerateOut(
        work_type=payload.work_type,
        audience=payload.audience,
        # Empty, not "/api/file/", when no workbook was built. A bare prefix would be a URL that
        # looks real, 404s on click, and reads as a broken download rather than an absent one.
        xlsx_download_url=f"/api/file/{xlsx_token}" if xlsx_token else "",
        docx_download_url=f"/api/file/{docx_token}",
        pdf_download_url=f"/api/file/{docx_token}/pdf",
        # Authoritative totals from the 5.7-recipe engine (computed on
        # Screen 2 and passed through). Falls back to an empty dict if a
        # caller generated without first running the pricing engine.
        totals=payload.computed_bid or {},
    )


@app.get("/api/file/{token}")
def api_get_file(token: str) -> Response:
    """One-time-ish file download (cached in-memory for the session)."""
    entry = _FILE_CACHE.get(token)
    if not entry:
        raise HTTPException(404, "File expired or already downloaded")
    # HTTP headers are latin-1 only, so a filename with non-ASCII chars (em-dash,
    # accents — common in project names) would 500 the response. Send an ASCII
    # fallback `filename=` plus an RFC 5987 UTF-8 `filename*` for real browsers.
    fname = entry["filename"]
    ascii_name = re.sub(r"[^\x20-\x7e]", "_", fname).replace('"', "'")
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(fname)}"
    return Response(
        content=entry["content"],
        media_type=entry["content_type"],
        headers={"Content-Disposition": disposition},
    )


@app.get("/api/file/{token}/pdf")
def api_get_file_pdf(token: str) -> Response:
    """Render a cached .docx proposal to PDF on demand (LibreOffice headless).

    Lazy by design: the PDF isn't built at generate time (keeps Generate fast),
    only when someone clicks "Download as PDF". The result is memoized on the
    cache entry so repeat clicks are instant. Public like /api/file/{token}
    (the token is the capability)."""
    entry = _FILE_CACHE.get(token)
    if not entry:
        raise HTTPException(404, "File expired or already downloaded")
    if not str(entry["filename"]).lower().endswith(".docx"):
        raise HTTPException(400, "Only .docx files can be converted to PDF")

    try:
        # Memoised on the entry, and shared: a Send of the same saved payload while its render is
        # still cached reads this entry's PDF too (see _render_documents), so those bytes are the
        # file sent. Past the cache a Send re-renders the same key: same content, new timestamps.
        pdf_bytes = _entry_pdf(entry)
    except Exception as exc:  # noqa: BLE001
        log.exception("PDF conversion failed")
        raise HTTPException(500, "Failed to render the PDF. Please try again.") from exc

    fname = re.sub(r"\.docx$", ".pdf", str(entry["filename"]), flags=re.IGNORECASE)
    ascii_name = re.sub(r"[^\x20-\x7e]", "_", fname).replace('"', "'")
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(fname)}"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": disposition},
    )


# ─── ONE RENDER: the Files page's downloads, Send, and the customer's PDF ─────────────────────
#
# Hanz, 2026-09-25: "Sending out the proposal should be the same PDF from the download button in
# the last page." It was not, by construction. Download served the files cached under a token
# persisted in `generate_result` — built from whatever payload the last generate had been handed,
# alive for up to an hour — while Send pinned the SAVED `proposal_payload` and the portal
# re-rendered that on demand. Change the texture, the tax mode or a note after a generate, and the
# estimator checked one document while the customer was sent another.
#
# Now there is one path from a saved payload to its files. /api/draft/{id}/documents (the Files
# page's buttons), /api/portal/publish (Send), /api/admin/proposal-pdf (the customer) and a
# revision's file links all call `_render_documents` with the payload they were given, keyed by
# `_render_key`: the payload's hash, the content of every template it fills, and the code that
# fills them (`_RENDERER_ID`). What that buys, stated exactly, because the first version of this
# comment claimed more than the code did:
#
#   * SAME CONTENT, BY CONSTRUCTION. Two renders under one key are the same document: same
#     payload, same templates, same code, and nothing read off the request. And a Send is checked
#     against the key of the Download the estimator pressed (`document_render_id`, see
#     api_portal_publish): if the saved payload, a template or the code changed in between, the
#     send is refused and the estimator is asked to download again. So what is frozen is what was
#     checked, or nothing is sent.
#   * SAME BYTES, WHILE THE RENDER IS CACHED. LibreOffice stamps a creation time into every PDF and
#     python-docx one into docProps/core.xml, so two renders of one key are never byte-equal. The
#     result is memoised here, and `_entry_pdf` memoises the PDF on the .docx entry, so a Send
#     inside the cache's life hands out the very bytes the Download did. Past it (an hour, 24
#     other renders, a restart), the Send renders the same key again: same content, new timestamps.
#     So does step 3's "Rebuild all" (`fresh`, js/generate.js), on purpose: it replaces the cached
#     render inside its life, so a Send after it hands out the rebuilt bytes, not the ones a
#     Download before it gave. Same key, so the same content and the Send is not refused; only the
#     timestamps differ, exactly as past the cache's life. Accepted (review of c6016a9d): keeping the
#     old PDF on a fresh rebuild would mean "Rebuild all" did not rebuild the PDF.
#   * AT MOST _GENERATE_SEM FILLS AT ONCE. One fill loads the estimate workbook (~40 MB resident
#     for the template alone), the .docx and the cover letter, on a small shared box; step 3 builds
#     several proposals at once, and two estimators can press it together. LibreOffice has its
#     own, smaller cap (_PDF_RENDER_SEM).
#
# In process memory, like _FILE_CACHE. What makes a SENT PDF permanent is draft_revision_documents,
# not this.
_RENDER_CACHE: cachetools.TTLCache = cachetools.TTLCache(maxsize=24, ttl=3600)
_RENDER_LOCKS: Dict[str, threading.Lock] = {}
_RENDER_LOCKS_GUARD = threading.Lock()
_GENERATE_SEM = threading.Semaphore(3)   # template fills at once, across every caller (see above)


def _canonical_sha256(obj: Any) -> str:
    """sha256 of `obj` as canonical JSON (sorted keys, no whitespace) — the payload's identity."""
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _renderer_source_id() -> str:
    """Which CODE renders a document: sha256 over this backend's own Python source.

    Every top-level module, not a hand-kept list of the ones that "affect rendering": a list is a
    second description of the renderer that drifts the first time somebody moves a helper, and a
    missed module would let a deploy change a document without changing its key. The price of
    being broad is small and visible — a deploy landing between a Download and a Send asks the
    estimator to download again."""
    h = hashlib.sha256()
    for p in sorted(Path(__file__).resolve().parent.glob("*.py")):
        h.update(p.name.encode("utf-8") + b"\0" + p.read_bytes() + b"\0")
    return h.hexdigest()


# Read once, at import. A running process cannot change its own code, so this is the code that
# rendered every document this process hands out.
_RENDERER_ID = _renderer_source_id()


def _render_key(payload: Dict[str, Any], gi: GenerateIn) -> str:
    """What decides the document: the payload, the content of every template it fills, and the
    code that fills them. Also the `render_id` a Download hands the Files page and a Send is
    checked against."""
    audience = gi.audience or None
    parts = [_canonical_sha256(payload), _RENDERER_ID,
             _template_proposal_version(proposal_writer.pick_template(gi.work_type, audience))]
    if gi.cover_letter_enabled and cover_letter_writer.has_template(gi.work_type, audience):
        parts.append(_cover_letter_template_version(gi.work_type, audience))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _render_lock(key: str) -> threading.Lock:
    """One lock per payload, so a Download and a Send pressed together render it ONCE."""
    with _RENDER_LOCKS_GUARD:
        lock = _RENDER_LOCKS.get(key)
        if lock is None:
            if len(_RENDER_LOCKS) >= 256:
                _RENDER_LOCKS.clear()
            lock = _RENDER_LOCKS[key] = threading.Lock()
        return lock


def _render_documents(payload: Dict[str, Any], request: Request, *,
                      want_estimate: bool, fresh: bool = False) -> Dict[str, Any]:
    """The files for `payload`: `{"docx": entry, "xlsx": entry | None, "payload_sha256", ...}`.

    The entries are _FILE_CACHE-shaped dicts (`content`, `filename`, `content_type`, and a `_pdf`
    once `_entry_pdf` has rendered one), shared by every caller that renders the same payload.

    Always persist=False: this renders what it is handed and writes nothing back, whoever asks.
    The payload is deep-copied before `_generate` mutates its values, so the caller's copy — the
    one `create_revision` is about to pin, on the Send path — is untouched.

    `want_estimate=False` builds no workbook (the customer's PDF and Send read the .docx only). A
    later caller that wants the workbook gets it added to the SAME entry set, keeping the .docx
    already handed out, because that .docx may already carry the PDF somebody downloaded.

    `fresh=True` is step 3's "Rebuild all" (js/generate.js): the cached render is not reused, the
    files are built again and replace it. Same key, so the same content; new bytes (timestamps),
    which a later Send then hands out, as it does past the cache's life."""
    gi = GenerateIn(**copy.deepcopy(payload))
    key = _render_key(payload, gi)
    with _render_lock(key):
        with _RENDER_LOCKS_GUARD:   # a TTLCache is not safe across threads on its own
            docs = None if fresh else _RENDER_CACHE.get(key)
        if docs is None or (want_estimate and docs.get("xlsx") is None):
            with _GENERATE_SEM:
                out = _generate(gi, request, persist=False, want_estimate=want_estimate)
            docx_entry = _FILE_CACHE.get((out.docx_download_url or "").rsplit("/", 1)[-1])
            if not docx_entry:
                raise HTTPException(500, "Could not build the proposal document.")
            xlsx_entry = (_FILE_CACHE.get(out.xlsx_download_url.rsplit("/", 1)[-1])
                          if out.xlsx_download_url else None)
            if docs is None:
                _total = (payload.get("values") or {}).get("total_formatted")
                docs = {"docx": docx_entry, "xlsx": xlsx_entry,
                        "work_type": out.work_type, "audience": out.audience,
                        "totals": out.totals, "payload_sha256": _canonical_sha256(payload),
                        "render_id": key,
                        # The Total THIS payload was filled with, for the Files page's card. It is
                        # the server's copy of the payload that was rendered, which is not always
                        # the one the page holds (see done.js freshDocuments).
                        "document_total": _total if isinstance(_total, str) else ""}
            else:
                docs["xlsx"] = xlsx_entry
            with _RENDER_LOCKS_GUARD:
                _RENDER_CACHE[key] = docs
    return docs


def _cache_entry(entry: Dict[str, Any]) -> str:
    """A fresh download token for an entry that already exists. Minted per request, so a token
    _FILE_CACHE has expired can never be what a still-cached render hands out."""
    token = uuid.uuid4().hex
    _FILE_CACHE[token] = entry
    return token


def _documents_out(docs: Dict[str, Any]) -> GenerateOut:
    """`_render_documents`' result as the GenerateOut every download page already reads."""
    docx_tok = _cache_entry(docs["docx"])
    xlsx_tok = _cache_entry(docs["xlsx"]) if docs.get("xlsx") else ""
    return GenerateOut(
        work_type=docs["work_type"], audience=docs["audience"],
        xlsx_download_url=f"/api/file/{xlsx_tok}" if xlsx_tok else "",
        docx_download_url=f"/api/file/{docx_tok}",
        pdf_download_url=f"/api/file/{docx_tok}/pdf",
        totals=docs.get("totals") or {},
        render_id=docs.get("render_id") or "",
        document_total=docs.get("document_total") or "",
    )


def _stored_revision_documents(draft_id: str, revision_no: int) -> Optional[Dict[str, Any]]:
    """The files revision `revision_no` was SENT with, or None to re-render it.

    None means it was sent before draft_revision_documents existed — or that the table itself does
    not exist yet on this database (the migration has not reached it), where re-rendering is
    exactly how every revision was served before it.

    ANY OTHER FAILURE TO READ IS A 503, NOT A RE-RENDER. A timeout on this select used to fall
    back to re-rendering the revision through whatever code is deployed that day, and the portal
    caches what it is given for ten minutes and hashes it into `contract_sha256` if the customer
    approves inside them — so one database blip could put a document that was never sent in front
    of the customer, and on their signature. A 503 serves nothing: the portal shows no PDF, and an
    approval in that window records no hash and rebuilds the contract from the stored bytes later
    (treadwell-portal api_approve / _proposal_pdf_bytes)."""
    try:
        return drafts.get_revision_documents(draft_id, revision_no)
    except Exception as exc:  # noqa: BLE001 — sorted into the two cases above
        if supabase_client.table_missing(exc):
            log.warning("draft_revision_documents is missing on this database; re-rendering %s "
                        "revision %s from its snapshot: %s", draft_id, revision_no, exc)
            return None
        log.exception("stored documents for %s revision %s could not be read", draft_id,
                      revision_no)
        raise HTTPException(503, "The proposal PDF could not be read right now. "
                                 "Please try again in a minute.") from exc


class DocumentsIn(BaseModel):
    # When the server stored the copy of the draft the Files page asked its question of (the
    # draft row's `updated_at`, from GET /api/draft/{id}): TWPrice.confirmSavedCopy asks "This line
    # says $X but the estimate says $Y — download anyway?" of the SERVER's copy, and the question
    # can sit on screen while a colleague's save lands. Optional: the page's own builds (the files
    # it shows on arrival) and an older page send nothing, and are built as before.
    draft_version: Optional[str] = None
    # The 3 · Generate Files step (js/generate.js) builds every proposal of a project with nobody
    # reading the documents first. A document Send all's walk composed unattended that still prints
    # Kyle's template placeholders (_send_all_placeholders) is then refused with words, never handed
    # out as a download. The Files page sends nothing here and builds as before.
    hold_placeholders: bool = False
    # False from ANOTHER proposal's line on step 5's list (done.js downloadOther): its files are
    # handed out and nothing is recorded on it. Send all asks a proposal with no files whether it is
    # closed lost or on hold (_send_all_draft_closed); a neighbour's press must not answer that.
    record: bool = True
    # True from step 3's "Rebuild all" only: build the files again even when this exact document's
    # render is cached (_render_documents `fresh`). Everyone else reuses the cached render.
    rebuild: bool = False


def _stored_since(row: Dict[str, Any], version: Optional[str]) -> bool:
    """Has the draft been stored again since the save a page checked (`version`, the row's
    `updated_at` as that page read it)? False when the page named none. The publish makes the same
    comparison inline (api_portal_publish); Download and To Dropbox ask it here."""
    v = (version or "").strip()
    return bool(v) and v != str(row.get("updated_at") or "")


@app.post("/api/draft/{draft_id}/documents", response_model=GenerateOut)
def api_draft_documents(draft_id: str, request: Request,
                        payload: Optional[DocumentsIn] = None) -> GenerateOut:
    """The Files page's Download buttons: the SAVED draft's document, through the one render.

    Loads the draft from the store rather than taking a payload in the body, because the store's
    copy is what Send pins — the page flushes its pending save first (TW.flushState). The answer
    carries `render_id`, which the page hands back on Send so the send can refuse a document that
    changed after this download (api_portal_publish).

    ONE WRITE, AND ONLY THIS ONE: the first time a draft's files are built, `generate_result` is
    recorded on the SERVER's copy, because the Active Projects board's "Created but not sent"
    column reads `has_files` off it. The page used to record it with TW.setState, which PUTs the
    page's WHOLE blob — and a Files page can hold a copy older than the server's (initDraftSync
    does not re-read a blob already stamped for this draft), so pressing Download wrote a
    colleague's newer revision away. The page now keeps its copy locally (TW.setLocalState)."""
    draft_id = _safe_id(draft_id)
    row = drafts.load_draft(draft_id)
    if not row:
        raise HTTPException(404, "Draft not found")
    # THE COPY HE WAS ASKED ABOUT, OR NOTHING (review of dfcf589). The page asked its question of
    # the save it names; a draft stored again since may carry a figure nobody was asked about, so
    # nothing is rendered or recorded. Pressing Download again asks about the copy stored now.
    if _stored_since(row, payload.draft_version if payload else None):
        log.warning("documents refused for draft %s: saved again after the page checked it "
                    "(checked %s, now %s)", draft_id, payload.draft_version, row.get("updated_at"))
        raise HTTPException(409, "Not built — this proposal was saved again after this page "
                                 "checked it (from another page or computer). Press Download "
                                 "again to check the copy saved now.")
    pp = (row.get("data") or {}).get("proposal_payload")
    if not (isinstance(pp, dict) and pp.get("values")):
        raise HTTPException(422, "This proposal hasn't been built yet — open the Proposal step "
                                 "and press Continue.")
    if payload and payload.hold_placeholders:
        held = _send_all_placeholders(row.get("data") or {}, True)
        if held:
            raise HTTPException(409, "Not built — this proposal was put together automatically and "
                                     "still has template placeholders (%s). Open its Proposal "
                                     "step, fill them, and press Continue." % ", ".join(held))
    if payload and payload.rebuild:   # step 3's "Rebuild all": not the cached render
        out = _documents_out(_render_documents(pp, request, want_estimate=True, fresh=True))
    else:
        out = _documents_out(_render_documents(pp, request, want_estimate=True))
    if (payload is None or payload.record) and not (row.get("data") or {}).get("generate_result"):
        try:
            drafts.record_generate_result(draft_id, out.model_dump())
        except Exception as exc:  # noqa: BLE001 — a board column must never block a download
            log.warning("could not record %s's files on the draft: %s", draft_id, exc)
    return out


class DocumentsHeldIn(BaseModel):
    # The saved copy step 3 judged "its document holds" on (the row's `updated_at`, from GET
    # /api/draft/{id}). Required: without it there is no saying the server's copy is that one.
    draft_version: str = ""
    hold_placeholders: bool = False


def _render_held(pp: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The cached render of exactly `pp` with ALL THREE files already built (the .docx, the .xlsx
    and the .docx's PDF), or None. Reads the cache only: never renders, never runs LibreOffice."""
    try:
        gi = GenerateIn(**copy.deepcopy(pp))
        key = _render_key(pp, gi)
    except Exception:  # noqa: BLE001 — a payload that does not even parse is not "built"
        return None
    with _RENDER_LOCKS_GUARD:
        docs = _RENDER_CACHE.get(key)
    if not docs or docs.get("render_id") != key or not docs.get("xlsx"):
        return None
    if (docs.get("docx") or {}).get("_pdf") is None:
        return None
    return docs


@app.post("/api/draft/{draft_id}/documents/held")
def api_draft_documents_held(draft_id: str, request: Request,
                             payload: DocumentsHeldIn) -> Dict[str, Any]:
    """Step 3 (js/generate.js): "are this proposal's files already built for exactly its saved
    document?" Hanz, 2026-10-29: "if we only edited one proposal then it should only regenerate
    that proposal".

    `{"held": true, "files": GenerateOut}` only when ALL of these are true, else `{"held": false}`:
      * the draft is the copy the page judged (`draft_version` is its `updated_at` now). The page
        has already checked that copy's document holds for its draft (TW.documentHolds: built
        from the inputs the draft carries now, estimate included);
      * it has a document (`proposal_payload` with values), and it is not held for placeholders;
      * this process's render cache holds the render of exactly that document — `_render_key`:
        the payload's hash (everything the .xlsx and the .docx are filled from), the template's
        content and the renderer's code — with the .docx, the .xlsx AND the PDF already made.
    The files are handed out under fresh tokens (`_documents_out`), so nothing is rendered and
    LibreOffice does not run. Anything short of that is "not held" and the page builds as before."""
    draft_id = _safe_id(draft_id)
    row = drafts.load_draft(draft_id)
    if not row:
        raise HTTPException(404, "Draft not found")
    version = (payload.draft_version or "").strip()
    if not version or _stored_since(row, version):
        return {"ok": True, "held": False}
    data = row.get("data") or {}
    pp = data.get("proposal_payload")
    if not (isinstance(pp, dict) and pp.get("values")):
        return {"ok": True, "held": False}
    if payload.hold_placeholders and _send_all_placeholders(data, True):
        return {"ok": True, "held": False}
    docs = _render_held(pp)
    if docs is None:
        return {"ok": True, "held": False}
    out = _documents_out(docs)
    if not data.get("generate_result"):
        try:
            drafts.record_generate_result(draft_id, out.model_dump())
        except Exception as exc:  # noqa: BLE001 — a board column must never block a download
            log.warning("could not record %s's files on the draft: %s", draft_id, exc)
    return {"ok": True, "held": True, "files": out.model_dump()}


# ─── Project persistence (Supabase) ───────────────────────────────────
# Multi-device autosave: the frontend POSTs the whole state blob here every
# few seconds, keyed by a UUID in the URL (?d=<uuid>). Stored in Supabase so
# every signed-in user shares one unified project list. See drafts.py.
class DraftIn(BaseModel):
    data: Dict[str, Any] = Field(default_factory=dict)


class ArchiveIn(BaseModel):
    archived: bool = True


@app.on_event("startup")
def _init_drafts_db() -> None:
    try:
        drafts.init_db()
        log.info("Drafts DB ready")
    except Exception as exc:  # noqa: BLE001
        log.warning("Drafts DB init failed (drafts disabled): %s", exc)


@app.on_event("startup")
def _start_digest() -> None:
    """The morning digest runs from a startup hook, not lazily on first request like
    the lead autopilot — nobody opens a page at 6 AM, so a lazy start would mean the
    digest only went out once somebody signed in, by which point it's redundant.

    The hooks are set either way: the manual trigger has to work on staging whether
    or not the schedule is enabled."""
    digest_worker.set_hooks(portal=_portal, run_claude=_autofill_via_cli)
    digest_worker.ensure_started(portal=_portal, run_claude=_autofill_via_cli)


@app.on_event("startup")
def _start_bell_worker() -> None:
    """The bell's notification worker (#972, backend/notification_worker.py) runs from a startup
    hook for the digest's reason: a Customer's 10 PM question must reach the bell whether or not
    anybody has a tab open. It reads the portal every minute, Basisboard and the Lead inbox every
    15 minutes in Central office hours within a daily budget (#973, and starts the Lead autopilot
    then), and the Projects every few minutes; the feed reads only the store.
    BELL_WORKER_ENABLED=off holds it back. Never raises."""
    notification_worker.ensure_started()


@app.on_event("startup")
def _start_pva_refresh() -> None:
    """Plan vs Actual's 7:30 AM Central refresh (#784, backend/pva_refresh_worker.py) runs from a
    startup hook for the digest's reason: nobody may open the page by 7:30 AM. It runs the "Refresh now"
    step once a day; PVA_REFRESH_ENABLED=off holds it back. Never raises."""
    pva_refresh_worker.ensure_started()


# Project Analytics' Claude runner (#880, backend/pva_claude.py): the one runner above, with no
# tools, no MCP servers and a scrubbed environment, the payload (a job's figures, or a tie's names)
# on stdin, and the reply kept out of the log. A note call covers up to pva_claude.NOTES_PER_CALL
# flagged jobs at once, so it gets two minutes, as the BD call summary does.
_PVA_CLAUDE_TIMEOUT_S = 120


def _pva_claude_via_cli(user_input: str, system_prompt: str) -> Dict[str, Any]:
    """The runner pva_claude is handed: Claude suggests a tie-break, or writes the notes on the
    flagged jobs. Never changes a number; pva_claude checks every reply."""
    return _autofill_via_cli(user_input, system_prompt, timeout=_PVA_CLAUDE_TIMEOUT_S,
                             log_reply=False)


@app.on_event("startup")
def _start_pva_claude() -> None:
    """Hand pva_claude its runner. Not under pytest (the tests hand in a fake), nor with
    PVA_CLAUDE_ENABLED=off. Never raises."""
    pva_claude.install(_pva_claude_via_cli)


@app.on_event("startup")
def _start_bd_weekly() -> None:
    """The BD CRM's Friday weekly-10 batch (#807, backend/bd/weekly_worker.py) runs from a startup
    hook, never a lifespan: a lifespan would stop every hook in this file running. Only with
    BD_WEEKLY_ENABLED and BD_ENABLED on (both default off; staging keeps the batch off). The run
    day and hour come from BD's settings, in Central time. Never raises."""
    bd_weekly_worker.ensure_started()


# The BD call summary's runner (#848). The CLI can take longer over a long call's transcript than
# over a lead email, so it gets two minutes; a timeout is a failure the worker tries again later.
_BD_CALL_SUMMARY_TIMEOUT_S = 120


def _bd_call_summary_via_cli(user_input: str, system_prompt: str, model: str) -> Dict[str, Any]:
    """The runner the BD call summary worker is handed (bd/call_summary_worker.py, #848): the one
    Claude runner above, with no tools, no MCP servers and a scrubbed environment, the transcript on
    stdin, the model the worker names (BD_CALL_SUMMARY_MODEL, read by bd/config.py), and the reply
    kept out of the log. BD never imports main.py; this is passed in at startup instead."""
    return _autofill_via_cli(user_input, system_prompt, model=model,
                             timeout=_BD_CALL_SUMMARY_TIMEOUT_S, log_reply=False)


@app.on_event("startup")
def _start_bd_call_summary() -> None:
    """The BD call summary (#848, backend/bd/call_summary_worker.py): a thread that asks Claude, one
    call at a time, to summarise each recorded call and name its next step. Started from a startup
    hook like the weekly batch, with the runner handed over here because BD never imports main.py.
    Runs with BD_ENABLED and BD_CALL_SUMMARY_ENABLED (default on). Never raises."""
    bd_call_summary_worker.set_runner(_bd_call_summary_via_cli)
    bd_call_summary_worker.ensure_started()


# Find email's runner (#997, spec #947). The one Claude call that may use tools: web search and web page
# reading, nothing else (claude_web_runner.py says why it is a second command builder and not a setting
# on `_autofill_via_cli`, which stays no-tools). A search reads several pages, so it gets three minutes.
_BD_FIND_EMAIL_TIMEOUT_S = 180


def _bd_find_email_via_cli(user_input: str, system_prompt: str, model: str) -> Dict[str, Any]:
    """The runner BD's Find email is handed (bd/find_email_worker.py): the web-only runner, with this
    process's scrubbed environment (`_cli_env`, the no-tools call's), the contact on stdin, the model BD
    names (BD_FIND_EMAIL_MODEL) and the reply kept out of the log. Guarded by
    tests/test_bd_find_email_runner.py."""
    return claude_web_runner.run_web_only(user_input, system_prompt, model=model,
                                          timeout=_BD_FIND_EMAIL_TIMEOUT_S, env=_cli_env())


@app.on_event("startup")
def _start_bd_find_email() -> None:
    """Find email (#998, backend/bd/find_email_worker.py): a thread that runs the queued web searches
    on BD contacts (the Nightly search queues them; nobody starts one by hand since #1103), one at a
    time. Handed its web-only Claude runner here, because BD never imports main.py. Runs with BD_ENABLED
    and BD_FIND_EMAIL_ENABLED (default off). Never raises."""
    bd_find_email_worker.set_runner(_bd_find_email_via_cli)
    bd_find_email_worker.ensure_started()


@app.on_event("startup")
def _start_bd_nightly_search() -> None:
    """The BD Nightly search (#1069, backend/bd/nightly_search.py): a thread that, inside the night's window
    (1 to 5 AM Central), queues one automatic Find email run at a time, at most 10 a night, for contacts missing
    an email or a phone; Find email's worker runs each and fills the field as an Unconfirmed value. Registered
    after _start_bd_find_email, because it starts only once that worker has its web-only runner. Runs with
    BD_ENABLED, BD_FIND_EMAIL_ENABLED and BD_NIGHTLY_SEARCH_ENABLED (default off), and touches only the owners
    BD_NIGHTLY_SEARCH_OWNERS allows. Never raises."""
    bd_nightly_search.ensure_started()


def _sent_proposal_people(since: Any = None, project_id: Optional[str] = None) -> Dict[str, Any]:
    """The sent-proposal people provider BD's Potential BD Contacts reads (#1023, spec #1022): one
    row per (sent proposal, person) since `since`, or on one project, with the freshness word. The
    board's pipeline snapshot (one portal call, its cache on a blip, read quietly: the provider logs
    the type and the freshness word itself) and the drafts looked up by id; sent_proposal_people.py
    holds the rules. Reads only. Raises ValueError for a `since` it cannot read. BD never imports
    main.py, so this is handed to bd/sent_proposals.py at startup and called in-process: no HTTP
    hop, no token."""
    return sent_proposal_people.provide(lambda: _pipeline_read(quiet=True),
                                        drafts.sent_proposal_fields,
                                        since=since, project_id=project_id)


@app.on_event("startup")
def _register_sent_proposal_people() -> None:
    """Hand BD the sent-proposal people provider (#1023), the way the call summary is handed its
    runner. No thread, no network: a registration only. Never raises."""
    bd_sent_proposals.set_provider(_sent_proposal_people)


@app.on_event("startup")
def _start_basisboard_refresher() -> None:
    """Keep the Basisboard analytics dataset warm in the background.

    Reading the whole bid history is ~45 paced requests, and it used to happen on
    somebody's page load — so the first person to open Analytics after a deploy paid
    for it, or watched an empty "building…" page. Now a clock pays for it, the
    snapshot on the data volume survives the restart, and both Analytics and the Bid
    Calendar open on real numbers immediately.

    Cheap and safe to call when Basisboard isn't configured: it returns without
    starting a thread."""
    try:
        basisboard_client.ensure_refresher_started()
    except Exception as exc:  # noqa: BLE001 — a warm cache is never worth a failed boot
        log.warning("Basisboard analytics refresher failed to start: %s", exc)


# The three tabs a deploy used to warm, and still the three worth building
# first. Epoxy is the default tab estimate-review opens on and the most
# expensive grid in the workbook; Polish and the USG 1-8" gypsum tab are the
# next two anyone actually lands on. Everything else in the workbook follows
# them, in whatever order the template lists it — see _warm_sheet_cache.
_WARM_FIRST: Tuple[str, ...] = ("Epoxy", "Polish", 'Gyp (USG 1-8")')


def _warm_all_sheets() -> None:
    """Build every grid in the estimate template into estimate_writer's cache.

    A module-level function rather than a closure inside the startup hook below,
    so a test can run the warm itself instead of racing a daemon thread it has
    no handle on — the hook's job is to spawn it, and those are two claims worth
    failing separately.

    Nothing here raises. It runs on a thread nobody joins, so an exception would
    be logged by the interpreter and lost; every failure mode has to end with
    the request path still able to build the tab on demand, which it always can.
    """
    t0 = time.time()
    try:
        names = estimate_writer.list_sheet_names()
    except Exception as exc:  # noqa: BLE001 — a warm cache is never worth a failed boot
        log.warning("Sheet warm could not list the tabs: %s", exc)
        return
    # THE WARM STOPS AT THREE, AND THAT IS THE WHOLE MEMORY STORY.
    #
    # Warming all sixteen took the container's boot working set from 182.3 MB to 337.8 MB.
    # Measured on the VPS on 2026-09-17: 1,967 MB total, 399 MB available, 1,591 MB ALREADY
    # IN SWAP, eighteen containers, and no mem_limit on this service. estimate_writer's
    # _SHEET_GRID_CACHE has no eviction, so a boot-time warm of every tab is a permanent
    # floor, not a peak. We have taken production down on this box before.
    #
    # None of the speed came from here. The 206 ms -> 4 ms on /api/sheets and 809 ms -> 268 ms
    # on sixteen grids are the jsonable_encoder fix and the name cache, both of which cost
    # nothing. Warming the other thirteen only bought the FIRST request after a deploy, and it
    # bought it with 156 MB this box does not have.
    #
    # So this stays at the three tabs a deploy has always warmed. The cache still fills as tabs
    # are actually opened, exactly as it does today -- unbounded growth on use is pre-existing
    # behaviour and is not what this change adds.
    #
    # list_sheet_names() above is still called and still wanted: it fills the name cache, which
    # is the half of the /api/sheets win that has nothing to do with grids.
    ordered = [n for n in _WARM_FIRST if n in names]
    warmed = 0
    for name in ordered:
        try:
            estimate_writer.read_sheet_grid(name)  # populates _SHEET_GRID_CACHE
            warmed += 1
        except Exception as exc:  # noqa: BLE001
            log.warning("Sheet warm failed for %s: %s", name, exc)
    log.info("Warmed sheet cache: %d/%d tabs in %.1fs",
             warmed, len(ordered), time.time() - t0)


@app.on_event("startup")
def _warm_sheet_cache() -> None:
    """Pre-build + cache EVERY grid in a background thread so the first real
    user after a deploy doesn't pay the cold build cost.
    Runs off-thread so it never blocks startup / the health check.

    IT USED TO WARM THREE TABS OF SIXTEEN, and the other thirteen were the
    problem. Measured 2026-09-17 on the dev box, cold process: building all
    sixteen grids costs 7,469 ms, of which the warmed three are 3,872 ms (Epoxy
    alone is 3,134 of that) — so the first estimate-review after every deploy
    still spent ~3.6 s building grids for tabs nobody had touched yet, and it
    spent it inside the estimator's request rather than in the seconds after the
    container came up. The tab bar lists all sixteen, so "the tabs people use"
    was never a useful filter: the page fetches whichever one gets clicked, and
    the unwarmed ones were exactly the slow ones.

    Priority order, not template order. A grid built on a background thread is
    only a win if it lands before someone asks for it, and somebody opening
    estimate-review fifteen seconds after a deploy is going to ask for Epoxy.
    _WARM_FIRST goes first; the rest follow in whatever order the workbook
    lists them.

    The `list_sheet_names()` that opens _warm_all_sheets does double duty: the
    warm loop needs the names, and calling it fills estimate_writer's name
    cache, so the `/api/sheets` that gates the whole page is already answered
    from memory by the time a browser asks. That is the head-of-line request —
    no grid is fetched until the tab bar renders — so warming it is worth more
    than its 236 bytes suggest.

    STILL DOES NOT BLOCK STARTUP, which is the constraint that matters on a box
    running thirteen containers: this is a daemon thread, /healthz answers
    immediately, and nothing waits on the result. A tab that fails to build is
    logged and skipped — the request path rebuilds it on demand, exactly as it
    did before any of this existed.
    """
    threading.Thread(target=_warm_all_sheets, daemon=True).start()


@app.put("/api/draft/{draft_id}")
@app.post("/api/draft/{draft_id}")
def api_save_draft(draft_id: str, payload: DraftIn, request: Request) -> Dict[str, Any]:
    """Upsert a draft's full state blob. Called on a debounce as the
    estimator types — so a tab close / device switch doesn't lose work.
    Stamps the signed-in user as the project owner on first save.

    The server-owned keys (drafts._SERVER_OWNED_KEYS: assigned_estimator, is_test, archived) keep
    their stored values whatever the blob says: they are set through their own routes, and a
    browser's blob carries whatever that browser last read."""
    try:
        return {"ok": True, **drafts.save_draft(draft_id, payload.data,
                                                owner_email=_user_email(request),
                                                keep_server_owned=True)}
    except drafts.StaleSplitWrite:
        # A copy of the project from BEFORE it was split into scopes (drafts.SPLIT_MARK): storing it
        # would put every sheet back on the first scope while the other scopes hold them too. A 409,
        # not the 200 {"ok": false} below, because nothing is wrong with the server: the page holds a
        # copy that is out of date for good, and shared.js reads any non-2xx as "not saved".
        log.warning("save refused for draft %s: the page's copy predates the split into scopes",
                    _log_safe(draft_id))
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "split_since",
            "error": "Not saved — this project was split into separate proposals after this "
                     "page opened it. Reload the page to work on the scope it is now."})
    except drafts.StaleSheetNamesWrite:
        # A copy of the estimate from BEFORE a proposal's tab renamed one of its sheets
        # (drafts.SHEET_NAMES_MARK): storing it would put the old sheet name back, and every
        # proposal's name would follow it back, with nobody told.
        log.warning("save refused for draft %s: the page's copy predates a sheet rename",
                    _log_safe(draft_id))
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "renamed_since",
            "error": "Not saved — a sheet of this estimate was renamed from a proposal's tab after "
                     "this page opened it. Reload the page to work on the renamed copy."})
    except drafts.StaleProposalWrite:
        # A copy of a proposal from BEFORE Refresh re-priced it (drafts.StaleProposalWrite): storing
        # it would put the old price back under the new digest, and nobody would be told.
        log.warning("save refused for draft %s: the page's copy predates the last refresh",
                    _log_safe(draft_id))
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "refreshed_since",
            "error": "Not saved — this proposal was refreshed from the estimate after this page "
                     "opened it. Reload the page to work on the refreshed copy."})
    except Exception as exc:  # noqa: BLE001
        log.warning("save_draft failed: %s", exc)
        return {"ok": False, "error": "Couldn't save the project. Please try again."}


@app.get("/api/draft/{draft_id}")
def api_load_draft(draft_id: str) -> Dict[str, Any]:
    """Fetch a draft by id. 404 if it doesn't exist (fresh draft id)."""
    row = drafts.load_draft(draft_id)
    if row is None:
        raise HTTPException(404, "Draft not found")
    return {"ok": True, **row}


# ─── Scope groups: one project, several separately approved proposals ──
# RJ, 2026-10-24. The store's side is the scope-group block in drafts.py; the portal's is its
# publish and POST /api/admin/scope-group/{id}/send (one combined email for every scope).
class ScopeIn(BaseModel):
    """POST /api/draft/{id}/scope. `label` is the NEW scope's name, or with `rename` this scope's
    new name. `draft_version` is the stale-write guard the publish uses (PortalPublishIn's note):
    the row's `updated_at` as the page read it, optional on the same contract."""
    label: str = ""
    rename: bool = False
    draft_version: Optional[str] = None


def _scope_refusal(exc: "drafts.ScopeError") -> JSONResponse:
    return JSONResponse(status_code=exc.status,
                        content={"ok": False, "code": exc.code, "error": exc.message})


def _stale_draft_refusal(draft_id: str, checked: Optional[str], row: Dict[str, Any],
                         what: str) -> Optional[JSONResponse]:
    """The publish's stale-copy refusal (api_portal_publish, `_version`), for the scope routes: a
    409 `document_changed` when the page checked a copy that has been stored again since."""
    if not _stored_since(row, checked):
        return None
    log.warning("%s refused for draft %s: saved again after the page checked it "
                "(checked %s, now %s)", what, _log_safe(draft_id), _log_safe(checked),
                _log_safe(row.get("updated_at")))
    return JSONResponse(status_code=409, content={
        "ok": False, "code": "document_changed",
        # No dash in this sentence: the CRM drawer prints it, and the drawer's copy style has none.
        "error": "Nothing changed. This project was saved again after this page read it "
                 "(from another page or computer). Reload, check it, then try again."})


@app.post("/api/draft/{draft_id}/scope")
def api_draft_scope(draft_id: str, payload: ScopeIn, request: Request) -> Any:
    """A NEW SCOPE OF THIS PROJECT (tier A0), or with `rename` a new name for this scope.

    New: 200 {ok, id, group_id, label, parent_label} — `id` is the new draft, which shares this
    project's intake (drafts.sibling_intake) and goes through the ordinary pipeline on its own.
    Rename: 200 {ok, group_id, label}; for a proposal of an estimate with proposals its sheet is
    renamed (drafts.rename_proposal), and the answer adds parent_id, sheet {id, label},
    parent_patch, renamed and proposals (the strip). Refusals are flat {ok: false, code, error}:
    404 not_found, 400 invalid_label / not_grouped / invalid_scope_group, 409 document_changed /
    label_taken / too_many_scopes / parent_gone / sheet_gone / parent_changed."""
    draft_id = _safe_id(draft_id)
    row = drafts.load_draft(draft_id)
    if not row:
        return JSONResponse(status_code=404, content={"ok": False, "code": "not_found",
                                                      "error": "That project is not there any more."})
    stale = _stale_draft_refusal(draft_id, payload.draft_version, row,
                                 "scope rename" if payload.rename else "new scope")
    if stale is not None:
        return stale
    actor = _user_email(request)
    try:
        if payload.rename:
            # A proposal of an estimate with proposals is renamed by renaming its SHEET on that
            # estimate (drafts.rename_proposal, the one-name rule); any other scope as before. The
            # strip is answered too, since every proposal's name may follow.
            out = drafts.rename_proposal(draft_id, payload.label, actor)
            if out.get("sheet"):
                out["proposals"] = drafts.proposals_view(draft_id)
            return {"ok": True, **out}
        return {"ok": True, **drafts.create_sibling(draft_id, payload.label, actor)}
    except drafts.ScopeError as exc:
        return _scope_refusal(exc)


class SplitChildIn(BaseModel):
    tab_id: str = ""
    label: str = ""
    # The scope's one-sheet save (bid-model splitOut + buildSavePatch): filtered through
    # drafts.SPLIT_CHILD_KEYS, so nothing else the request carries reaches a draft.
    data: Dict[str, Any] = Field(default_factory=dict)


class SplitIn(BaseModel):
    # REQUIRED, unlike the other routes' Optional guard: a split rewrites the whole estimate, and the
    # page that asks has always just read the copy it split (it flushes and reads before it asks).
    draft_version: str = ""
    children: List[SplitChildIn] = Field(default_factory=list)


_SPLIT_WORK_TYPES = ("polish", "epoxy", "gyp")


def _draft_was_sent(draft_id: str) -> bool:
    """Has the customer been sent this project? A revision is the local proof (create_revision runs
    on every publish and is rolled back when it fails); the portal is asked too, because a row there
    is what the customer has. 404 and 503 are "no row" (_portal_visibility's reading); anything else
    RAISES, so a split is never let through on a portal that could not answer."""
    if drafts.latest_revision_no(draft_id):
        return True
    try:
        _portal("/api/admin/proposal/%s" % _safe_id(draft_id), "GET")
        return True
    except HTTPException as exc:
        if exc.status_code in (404, 503):
            return False
        raise


@app.post("/api/draft/{draft_id}/split")
def api_draft_split(draft_id: str, payload: SplitIn, request: Request) -> Any:
    """SPLIT AN ESTIMATE'S SHEETS INTO SEPARATE PROPOSALS (tier A1): Breakroom, Lab 1 and Lab 2 priced
    as sheets of one estimate become three scopes of one project, each its own proposal.

    Body {draft_version, children: [{tab_id, label, data}]}, children[0] being the sheet that stays on
    THIS draft (the page sends the one that carried the job's travel first). 200 {ok, group_id,
    parent: {id, label, data, updated_at}, children: [{id, label}]}: the page adopts `parent.data` as
    its copy before anything else can save (polish-estimate.js), and the server refuses any older copy
    of it from then on (drafts.SPLIT_MARK).

    Refused, flat {ok: false, code, error}: 400 draft_version_required / too_few_scopes / not_v2 /
    invalid_scope / invalid_label, 404 not_found, 409 document_changed (saved again since the page
    read it) / already_sent (the customer has this project: a split only makes sense before the
    first send) / label_taken / too_many_scopes, 502 portal_unreachable."""
    draft_id = _safe_id(draft_id)
    row = drafts.load_draft(draft_id)
    if not row:
        return JSONResponse(status_code=404, content={"ok": False, "code": "not_found",
                                                      "error": "That project is not there any more."})
    if not (payload.draft_version or "").strip():
        return JSONResponse(status_code=400, content={
            "ok": False, "code": "draft_version_required",
            "error": "Nothing was split — the page did not say which copy it split. Reload and "
                     "try again."})
    stale = _stale_draft_refusal(draft_id, payload.draft_version, row, "split")
    if stale is not None:
        return stale
    data = row.get("data") or {}
    # A PROJECT WHOSE BASE BIDS ARE ALREADY SEPARATE PROPOSALS (Create Multiple Proposals) is not
    # split again: its children are copies of this estimate, and a split would rewrite the estimate
    # they were copied from into one sheet. A child is one of those copies, never split either.
    if data.get("proposal_of") or drafts.proposal_children(draft_id, drafts._scope_of(data)[0]):
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "has_proposals",
            "error": "Nothing was split. This project's base bids are already separate proposals "
                     "(Create Multiple Proposals on the proposal page). Change them there."})
    if not (isinstance(data.get("polish_estimate"), dict) and data["polish_estimate"].get("version") == 2):
        return JSONResponse(status_code=400, content={
            "ok": False, "code": "not_v2",
            "error": "Only an Estimating Tool v2 estimate can be split into proposals."})
    kids = payload.children
    if len(kids) < 2:
        return JSONResponse(status_code=400, content={
            "ok": False, "code": "too_few_scopes",
            "error": "A split needs two sheets or more, each its own proposal."})
    tabs = [k.tab_id for k in kids]
    for k in kids:
        pe = k.data.get("polish_estimate")
        if (not k.tab_id or not isinstance(pe, dict) or pe.get("version") != 2
                or k.data.get("work_type") not in _SPLIT_WORK_TYPES):
            return JSONResponse(status_code=400, content={
                "ok": False, "code": "invalid_scope",
                "error": "Nothing was split — a sheet's proposal could not be read. Reload and "
                         "try again."})
    if len(set(tabs)) != len(tabs):
        return JSONResponse(status_code=400, content={
            "ok": False, "code": "invalid_scope",
            "error": "Nothing was split — one sheet was sent twice. Reload and try again."})
    try:
        sent = _draft_was_sent(draft_id)
    except HTTPException as exc:
        log.warning("split refused for draft %s: the portal could not say whether it was sent (%s)",
                    _log_safe(draft_id), exc.status_code)
        return JSONResponse(status_code=502, content={
            "ok": False, "code": "portal_unreachable",
            "error": "Nothing was split — the customer portal is not answering, so the tool "
                     "cannot tell whether this proposal was already sent. Try again in a minute."})
    if sent:
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "already_sent",
            "error": "This proposal has already been sent to the customer, so its sheets cannot be "
                     "split into separate proposals any more. Use “Create Multiple "
                     "Proposals” on the Proposal step instead."})
    actor = _user_email(request)
    try:
        out = drafts.split_draft(draft_id, [{"label": k.label, "data": k.data} for k in kids], actor)
    except drafts.ScopeError as exc:
        return _scope_refusal(exc)
    for c, k in zip(out["children"], kids[1:]):
        c["tab_id"] = k.tab_id
    out["parent"]["tab_id"] = kids[0].tab_id
    return {"ok": True, **out}


# ─── One estimate, several proposals ("Create Multiple Proposals", 2026-10-27) ──
# The store's side is the proposals block in drafts.py. Under /api/draft/*, which every role reaches
# (nav_access.py: the wizard's routes are never gated by a tab), behind the sign-in gate.
class ProposalsIn(BaseModel):
    """POST /api/draft/{id}/proposals. `base_ids` are the ticked base sheets in Base Bid order, the
    first being this draft's own base; `draft_version` is the scope routes' stale-copy guard."""
    draft_version: Optional[str] = None
    base_ids: List[str] = Field(default_factory=list)
    # Base bids that stay ticked but get no new proposal: 3 · Generate Files names the ones whose
    # proposal is in the Trash (drafts.proposals_view `trashed`), so a deleted one is not made again.
    leave_out: List[str] = Field(default_factory=list)
    # True from 3 · Generate Files, which fans out on its own: refused (409 already_sent / closed) for
    # a project the customer has, or one won, lost, on hold or handed off. The button sends none.
    auto: bool = False


class ProposalsRefreshIn(BaseModel):
    draft_version: Optional[str] = None


def _no_draft() -> JSONResponse:
    return JSONResponse(status_code=404, content={"ok": False, "code": "not_found",
                                                  "error": "That project is not there any more."})


@app.get("/api/draft/{draft_id}/proposals")
def api_draft_proposals(draft_id: str) -> Any:
    """The proposal page's tab strip (drafts.proposals_view): this draft's parent first, then every
    proposal made from its base bids, each saying whether the estimate changed since it was copied.
    A child's id answers its parent's strip. 404 not_found."""
    draft_id = _safe_id(draft_id)
    view = drafts.proposals_view(draft_id)
    if view is None:
        return _no_draft()
    return {"ok": True, **view}


@app.post("/api/draft/{draft_id}/proposals")
def api_draft_proposals_create(draft_id: str, payload: ProposalsIn, request: Request) -> Any:
    """CREATE MULTIPLE PROPOSALS (drafts.fan_out_proposals): one proposal per ticked base bid after
    the first, each a draft of its own the server keeps copied from this estimate. Idempotent.

    200 {ok, group_id, parent: {id, label}, children: [{id, label, base_tab_id, created}],
    proposals: <the strip>}. Refused, flat {ok: false, code, error}: 404 not_found; 400
    too_few_bases / no_such_sheet / combined_base / option_only_base / base_order /
    not_fanned_from_child / invalid_scope_group; 409 document_changed / test_mix / label_taken /
    too_many_scopes; 502 portal_unreachable (the portal could not say whether this was sent, which
    decides whether its options may be edited); 503 split_failed."""
    draft_id = _safe_id(draft_id)
    row = drafts.load_draft(draft_id)
    if not row:
        return _no_draft()
    stale = _stale_draft_refusal(draft_id, payload.draft_version, row, "create proposals")
    if stale is not None:
        return stale
    if (row.get("data") or {}).get("proposal_of"):
        return _scope_refusal(drafts.ScopeError(
            "not_fanned_from_child", "This proposal was made from Base Bid 1's estimate. Base bids "
                                     "are picked on Base Bid 1's tab."))
    # STEP 3 NEVER FANS OUT ON ITS OWN A PROJECT THAT HAS MOVED ON (review of 99c5cff0): won, lost,
    # on hold or handed off on the board, or already with the customer. Nothing is made; the
    # Proposal step's button still can.
    closed = _auto_fan_out_closed(row.get("data") or {}) if payload.auto else None
    if closed:
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "closed",
            "error": "This project is %s, so no new proposals were made here. Press Create Multiple "
                     "Proposals on the Proposal step if you want them." % closed})
    try:
        sent = _draft_was_sent(draft_id)
    except HTTPException as exc:
        log.warning("create proposals refused for draft %s: the portal could not say whether it "
                    "was sent (%s)", _log_safe(draft_id), exc.status_code)
        return JSONResponse(status_code=502, content={
            "ok": False, "code": "portal_unreachable",
            "error": "No proposals were made. The customer portal is not answering, so the tool "
                     "cannot tell whether this proposal was already sent. Try again in a minute."})
    if payload.auto and sent:
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "already_sent",
            "error": "This project was already sent, so no new proposals were made here. Press "
                     "Create Multiple Proposals on the Proposal step if you want them."})
    if payload.auto:
        # THE BOARD READS A PROJECT OF SEVERAL PROPOSALS AS ONE ("a won mark on any scope stops the
        # lot", _followups_off_for_outcome): any live proposal of it that moved on or was sent
        # stops step 3 too, not only Base Bid 1 (review of 028b1701).
        refused = _auto_fan_out_group_refusal(draft_id, row.get("data") or {})
        if refused is not None:
            return refused
    try:
        # A proposal a base swap left out of step is MOVED to the base bid it should price, unless
        # the customer has it: the same question, asked of that child (drafts._plan_reconcile).
        out = drafts.fan_out_proposals(draft_id, payload.base_ids, _user_email(request), sent,
                                       child_sent=_draft_was_sent, leave_out=payload.leave_out)
    except drafts.ScopeError as exc:
        return _scope_refusal(exc)
    except HTTPException as exc:
        log.warning("create proposals refused for draft %s: the portal could not say whether a "
                    "proposal to move was sent (%s)", _log_safe(draft_id), exc.status_code)
        return _proposals_portal_silent("No proposals were made.")
    return {"ok": True, **out, "proposals": drafts.proposals_view(draft_id)}


def _auto_fan_out_closed(data: Dict[str, Any]) -> Optional[str]:
    """What the board says this project is when it has moved on ("won", "closed as lost", "on
    hold", "handed off"), else None. The marks are drafts.set_won / set_close_lost / set_on_hold /
    set_handed_off's, each an object while set."""
    for key, said in (("closed_lost", "closed as lost"), ("on_hold", "on hold"),
                      ("handed_off", "handed off"), ("won", "won")):
        if data.get(key):
            return said
    return None


_AUTO_TAIL = ", so no new proposals were made here. Press Create Multiple Proposals on the Proposal step if you want them."


def _auto_fan_out_group_refusal(parent_id: str, parent: Dict[str, Any]) -> Optional[JSONResponse]:
    """Step 3's own fan-out (`auto`) refused for a LIVE proposal of `parent_id` (drafts._proposal_rows:
    its children not trashed and not archived) that is won, lost, on hold or handed off (409 closed),
    or that the customer has (409 already_sent), named by its sheet; None when none is. Marks first
    (no read), then each child's revisions, the portal asked only for one with none
    (_draft_was_sent's order). A portal that cannot say refuses (502 portal_unreachable): step 3
    never makes proposals on a guess. Writes nothing."""
    gid = drafts._scope_of(parent)[0]
    kids = drafts._proposal_rows(parent_id, gid) if gid else []

    def name(c: Dict[str, Any]) -> str:
        return (drafts.proposal_sheet_label(parent, (c.get("data") or {}).get("base_tab_id"))
                or c.get("label") or "A proposal of this project")
    for c in kids:
        said = _auto_fan_out_closed(c.get("data") or {})
        if said:
            return JSONResponse(status_code=409, content={
                "ok": False, "code": "closed", "error": "%s is %s%s" % (name(c), said, _AUTO_TAIL)})
    for c in kids:
        try:
            sent = _draft_was_sent(c["id"])
        except HTTPException as exc:
            log.warning("create proposals (auto) refused for draft %s: the portal could not say "
                        "whether proposal %s was sent (%s)", _log_safe(parent_id), _log_safe(c["id"]),
                        exc.status_code)
            return _proposals_portal_silent("No proposals were made.")
        if sent:
            return JSONResponse(status_code=409, content={
                "ok": False, "code": "already_sent",
                "error": "%s was already sent%s" % (name(c), _AUTO_TAIL)})
    return None


def _proposals_portal_silent(head: str) -> JSONResponse:
    """502 portal_unreachable for a press that would move a proposal the portal could not say it
    has: a sent proposal is never moved, so the press waits for an answer rather than guess."""
    return JSONResponse(status_code=502, content={
        "ok": False, "code": "portal_unreachable",
        "error": head + " The customer portal is not answering, so the tool cannot tell whether a "
                        "proposal that has to follow the base bids was already sent. Try again in "
                        "a minute."})


@app.post("/api/draft/{draft_id}/proposals/refresh")
def api_draft_proposals_refresh(draft_id: str, payload: ProposalsRefreshIn,
                                request: Request) -> Any:
    """"Estimate changed" -> Refresh (drafts.refresh_proposals): every proposal made from this
    estimate re-copies it and keeps its own words. `draft_id` is the parent or any child; the stale
    guard is this draft's own row (the page that pressed it flushed and read it). A proposal out of
    step with the base bids (a base swap) moves to the base bid it should price unless the customer
    has it (_draft_was_sent): then `skipped` carries the sentence saying so, and it is not touched.

    200 {ok, parent_id, estimate_digest, refreshed: [ids], skipped: [{id, label, code[, message]}],
    moved: [{id, label, from, to}], proposals}. 404 not_found, 409 document_changed, 502
    portal_unreachable (nothing was written)."""
    draft_id = _safe_id(draft_id)
    row = drafts.load_draft(draft_id)
    if not row:
        return _no_draft()
    stale = _stale_draft_refusal(draft_id, payload.draft_version, row, "refresh proposals")
    if stale is not None:
        return stale
    try:
        out = drafts.refresh_proposals(draft_id, _user_email(request), is_sent=_draft_was_sent)
    except drafts.ScopeError as exc:
        return _scope_refusal(exc)
    except HTTPException as exc:
        log.warning("refresh proposals refused for draft %s: the portal could not say whether a "
                    "proposal to move was sent (%s)", _log_safe(draft_id), exc.status_code)
        return _proposals_portal_silent("Nothing was refreshed.")
    return {"ok": True, **out, "proposals": drafts.proposals_view(draft_id)}


class ScopeSendIn(BaseModel):
    message: str = ""
    resend: bool = False
    # Mail ONLY the contacts the last send failed to reach (the portal reads who from its own mark),
    # never everybody again: the drawer's "try the failed contacts again".
    retry_failed: bool = False
    # A PERSON'S "send them again" for scopes whose last send lost its result (the portal's
    # `unknown`, findings 9 and 16). Never assumed: the portal mails them only when asked.
    resend_unknown: bool = False


@app.post("/api/portal/scope-group/{group_id}/send")
async def api_scope_group_send(group_id: str, request: Request,
                               payload: Optional[ScopeSendIn] = None) -> Response:
    """THE ONE COMBINED EMAIL for every scope of a project (RJ: three proposals, one email): a proxy
    to the portal's POST /api/admin/scope-group/{id}/send, which owns the rules — every scope
    published first (409 scopes_not_published with `missing`), once unless `resend`.

    The portal's answer is handed back WHOLE, status and body, through _portal_raw: the drawer needs
    the `missing` list of a 409 and the `already_sent` of a repeat, and `_portal` keeps only an
    error string.

    Asked of a portal that handles scope groups only (_scope_groups_refusal): 409 portal_not_ready
    or 502 portal_unreachable otherwise, and nothing is forwarded. `retry_failed` mails only the
    contacts the last send missed; `resend_unknown` is the drawer's explicit "send them again" for
    scopes whose last send lost its result."""
    if not drafts.SCOPE_ID_RE.match(group_id or ""):
        return JSONResponse(status_code=400, content={"ok": False, "code": "invalid_scope_group",
                                                      "error": "That is not a scope group."})
    # An older portal has no such route and would answer a bare "Not Found" (finding 31), having
    # already emailed each scope on its own: said in words, and nothing is forwarded.
    from starlette.concurrency import run_in_threadpool
    _not_ready = await run_in_threadpool(_scope_groups_refusal)
    if _not_ready is not None:
        return _not_ready
    body: Dict[str, Any] = {"by": _user_email(request) or ""}
    if payload is not None:
        msg = (payload.message or "").strip()
        if msg:
            body["message"] = msg[:2000]
        if payload.resend:
            body["resend"] = True
        if payload.retry_failed:
            body["retry_failed"] = True
        if payload.resend_unknown:
            body["resend_unknown"] = True
    return await _portal_raw("/api/admin/scope-group/%s/send" % _safe_id(group_id), "POST",
                             json.dumps(body).encode("utf-8"), "application/json")


# ─── "Send all proposals in one email" (Hanz, 2026-10-27) ──
# "When I send the proposals out it should send out without publishing. That's the point. And it
# must come in one email only." One press publishes every proposal of the project that the customer
# does not have at its current document, then asks the portal for the project's ONE combined email.
# Every proposal is checked (and its document built) before any is published, so a proposal that
# cannot go stops the whole press and the customer is never half-sent. Never a per-proposal email:
# a scope's publish emails nobody (the portal holds it for the combined send).
class ScopeSendAllIn(BaseModel):
    """POST /api/portal/scope-group/{gid}/send-all. `message` rides the one email. `draft_id` is the
    proposal whose Files page pressed it and `publish` that page's publish body (PortalPublishIn:
    recipients, estimator, deposit, attachments, notify picks, the stale-copy guards); its
    recipients, follow-up opt-outs and estimator apply to every proposal published by the press. The
    drawer sends neither, and each proposal then goes to its own customer contact and estimator."""
    message: str = ""
    resend: bool = False
    draft_id: Optional[str] = None
    publish: Optional[PortalPublishIn] = None


def _send_all_needs_publish(draft_id: str, data: Dict[str, Any]) -> bool:
    """Does this proposal have to be published before the project's email can carry it? Yes when it
    was never published (no revision: create_revision runs on every publish and is taken back when
    one fails), or when its document (the `proposal_payload` the customer's PDF is built from)
    differs from the one its last revision froze. A proposal the customer already has, unchanged, is
    never published again: a new revision can reopen an approval."""
    rev_no = drafts.latest_revision_no(draft_id)
    if not rev_no:
        return True
    before = ((drafts.get_revision(draft_id, rev_no) or {}).get("data") or {}).get("proposal_payload")
    return _canonical_sha256(data.get("proposal_payload")) != _canonical_sha256(before)


def _send_all_settled_reason(row: Optional[Dict[str, Any]]) -> Optional[str]:
    """Why a proposal the customer has already DECIDED on must not be republished by the press, or
    None. A republish is a new revision on the portal: reset_for_revision cancels an approval ("this
    revision needs a new approval") and reopen_if_closed puts a lost one back in play. That is a
    choice made on the proposal's own Files page, never a side effect of sending its neighbours."""
    if not isinstance(row, dict):
        return None
    status = str(row.get("proposal_status") or "")
    deposit = str(row.get("deposit_status") or "")
    if deposit in ("submitted", "received"):
        return "the customer already paid its deposit; send its revision from its own Files page"
    if status == "approved" or row.get("approved_at"):
        return "the customer already approved it; send its revision from its own Files page"
    if status == "closed_lost":
        return "it is closed as lost; reopen it and send its revision from its own Files page"
    return None


def _send_all_draft_closed(data: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """(code, words) when the board has closed this unsent proposal lost or put it on hold (the
    draft-side marks, drafts.set_close_lost / set_on_hold), else None. Such a proposal is never
    built or published by a neighbour's press: before the press built proposals itself, one with no
    files stopped it, and a lost or paused bid must not reach the customer as a side effect."""
    if data.get("closed_lost"):
        return ("closed_lost", "it is closed as lost; bring it back from its card on the board "
                               "first, or leave it out of this project")
    if data.get("on_hold"):
        return ("on_hold", "it is on hold; make it active again from its card on the board first")
    return None


# The Proposal step's own words for a tab that prices no base bid of its own (proposal-review.js
# OUT_OF_STEP), so the press and the tab say the same thing.
_SEND_ALL_OUT_OF_STEP = {"same_as_base": "same sheet as Base Bid 1",
                         "duplicate": "same sheet as another proposal",
                         "not_base": "its sheet is not a base bid any more",
                         "sheet_gone": "its sheet is not on the estimate any more"}


def _send_all_strip_warning(draft_id: str, data: Dict[str, Any],
                            strips: Dict[str, Optional[Dict[str, Any]]]) -> Optional[str]:
    """What the Proposal step's tab strip warns about this proposal of Create Multiple Proposals
    (drafts.proposals_view: `stale`, its copy of the estimate is older than its parent's; or
    `out_of_step`, it prices no base bid of its own), in the press's words, or None. A person
    building it by hand opens that tab and reads the warning before pressing Continue; Send all's
    walk builds it with nobody looking, so it is asked here and the press stops instead. `strips`
    holds each parent's view, read once per press. Only a child of a parent can be either."""
    parent_id = data.get("proposal_of")
    if not isinstance(parent_id, str) or not parent_id or parent_id == draft_id:
        return None
    if parent_id not in strips:
        strips[parent_id] = drafts.proposals_view(parent_id)
    view = strips[parent_id] or {}
    me = next((x for x in view.get("members") or [] if x.get("id") == draft_id), None)
    if not me:
        return None
    if me.get("out_of_step"):
        why = _SEND_ALL_OUT_OF_STEP.get(me["out_of_step"], "out of step")
        return ("it prices no base bid of its own (%s); press Refresh on its Proposal step "
                "first" % why)
    if me.get("stale"):
        return ("the estimate changed after it was copied; press Refresh on its Proposal step "
                "first")
    return None


# KYLE'S PLACEHOLDERS (Hanz, 2026-10-28). The GC narrative defaults and the GC templates' blank-field
# words are Kyle's own file with its blanks still in it: "xx gallons/kits" of patch material, a
# "[ 1 mob/phase ]" schedule, "-or-" choices to strike ("Apply [1 coat -or- up to 2 coats"),
# "xx Architects" and the Sealer spec "03xx" (_DEFAULT_SCOPE_GC_*, _DEFAULT_SCHEDULE_GC,
# proposal_writer.TEMPLATE_TOKEN_DEFAULTS). A person composing on the Proposal step reads them and
# fills them; Send all's walk builds a proposal with nobody looking, so such a proposal is held.
# (shown, pattern), in the order the press names them.
_PLACEHOLDERS = (
    ("xx gallons", re.compile(r"\bxx\s+gallons\b", re.I)),
    ("xx kits", re.compile(r"\bxx\s+(?:gallons\s*/\s*)?kits\b", re.I)),
    ("[ 1 mob/phase ]", re.compile(r"\[\s*1\s+mob\s*/\s*phase\s*\]", re.I)),
    ("-or- choices", re.compile(r"(?<![\w-])-or-(?![\w-])", re.I)),
    ("xx Architects", re.compile(r"\bxx\s+Architects?\b", re.I)),
    ("03xx", re.compile(r"\b03xx\b", re.I)),
)
# The values a template prints that a placeholder can sit in: the narrative and the GC spec line.
_PLACEHOLDER_KEYS = ("scope_notes", "schedule_notes", "exclusions", "work_notes", "system_name",
                     "texture", "work_description", "architect", "spec_section", "finish_tag",
                     "plan_sheet")
_NARRATIVE_FIELDS = ("scope_notes", "schedule_notes", "exclusions", "architect", "spec_section",
                     "finish_tag", "plan_sheet", "work_notes", "system_name", "texture")


def _placeholders_in(values: Dict[str, Any], work_type: Any, audience: Any) -> List[str]:
    """Which of _PLACEHOLDERS `values` would print, as fill_proposal fills them: a blank narrative
    field takes its audience's default (_ensure_value_aliases) and a blank spec-line field its
    template's words (proposal_writer.TEMPLATE_TOKEN_DEFAULTS). [] for none."""
    vals = dict(values or {})
    wt = str(work_type or vals.get("work_type") or "epoxy").lower()
    aud = str(audience or vals.get("audience") or "Direct")
    vals["work_type"] = wt
    try:
        _ensure_value_aliases(vals, aud)
        vals = proposal_writer._with_token_defaults(
            vals, proposal_writer.template_token_defaults(wt, aud))
    except Exception:  # noqa: BLE001 — judged on the words as they are, never a crash of the press
        log.warning("placeholder check: defaults could not be applied", exc_info=True)
    text = "\n".join(str(vals.get(k) or "") for k in _PLACEHOLDER_KEYS)
    return [shown for shown, rx in _PLACEHOLDERS if rx.search(text)]


def _send_all_placeholders(data: Dict[str, Any], built: bool) -> List[str]:
    """The template placeholders a proposal Send all would build or publish UNATTENDED still prints,
    or []. Two cases, and only these:

    * never built (`built` False): the document the walk WOULD compose, from the draft's own words,
      each blank one its default, for the type its Proposal step resolves (effectiveWorkType: combo
      stays combo, else the base sheet's role when epoxy/polish/gyp, else the draft's work_type). So
      the press says so before any walk, instead of building a proposal it would then hold.
    * built by the walk and never composed by a person since (`proposal_auto_built`, which
      proposal-review.js continueToDone sets on a Send all door and clears on a person's Continue):
      the document itself, its `values`.

    A proposal a person composed on its Proposal step is theirs to send as they wrote it."""
    if built:
        if data.get("proposal_auto_built") is not True:
            return []
        pp = data.get("proposal_payload") or {}
        vals = pp.get("values") if isinstance(pp.get("values"), dict) else {}
        return _placeholders_in(vals, pp.get("work_type") or vals.get("work_type"),
                                pp.get("audience") or vals.get("audience") or data.get("audience"))
    wt = str(data.get("work_type") or "epoxy").lower()
    if wt != "combo":
        base = data.get("base_tab_id")
        role = ""
        for t in data.get("priced_tabs") or []:
            if isinstance(t, dict) and t.get("id") == base:
                role = str(t.get("role") or "").lower()
                break
        if role in ("epoxy", "polish", "gyp"):
            wt = role
    vals = {k: data.get(k) for k in _NARRATIVE_FIELDS}
    return _placeholders_in(vals, wt, data.get("audience") or "Direct")


def _sync_group_names(group_id: str, actor: Optional[str]) -> None:
    """Name every proposal of each estimate with proposals in scope group `group_id` after its sheet
    (drafts.sync_proposal_labels). Best-effort: a failure is logged, and the names stay as stored."""
    try:
        rows = drafts._group_rows(group_id)
        parents = []
        for m in rows:
            pid = m.get("proposal_of") or None
            if pid and pid not in parents:
                parents.append(pid)
        for pid in parents:
            drafts.sync_proposal_labels(pid, actor)
    except Exception as exc:  # noqa: BLE001 — a name never stops a send
        log.warning("scope group %s: the proposals were not named after their sheets: %s",
                    _log_safe(group_id), exc)


def _send_all_label(m: Dict[str, Any], data: Dict[str, Any]) -> str:
    """A proposal's name in what the press says: the stored one (the press stored THE ONE NAME first,
    _sync_group_names), or for an old "Base Bid N" default that could not be renamed the name its
    tab shows (drafts._shown_label)."""
    stored = m.get("label") or ""
    if stored and drafts._OLD_DEFAULT_LABEL.match(stored):
        return drafts._shown_label(stored, drafts.proposal_sheet_label(
            data, data.get("base_tab_id"))) or stored
    return stored or "A proposal"


def _send_all_block_reason(refusal: Any) -> str:
    """What the estimator does about one proposal's refused publish, in a few words."""
    if isinstance(refusal, HTTPException):
        detail = str(refusal.detail or "")
        if detail == "missing_estimator":
            return "choose its assigned estimator on its Files page first"
        if detail in ("invalid_estimator", "invalid_email", "too_many_emails"):
            return "check its recipients and estimator on its Files page first"
        return detail.rstrip(".") or "it could not be published"
    try:
        j = json.loads(bytes(refusal.body).decode("utf-8"))
    except Exception:  # noqa: BLE001 — any refusal still blocks, in general words
        j = {}
    code = j.get("code")
    if code == STALE_DOCUMENT_CODE:
        return ("its document does not match its price. Open its Proposal step, press Continue, "
                "then send again")
    if code == "document_changed":
        return "it changed after this page read it. Reload, check it, then send again"
    return str(j.get("error") or "it could not be published").rstrip(".")


@app.post("/api/portal/scope-group/{group_id}/send-all")
async def api_scope_group_send_all(group_id: str, request: Request,
                                   payload: Optional[ScopeSendAllIn] = None) -> Response:
    """ONE PRESS, ONE EMAIL: publish every live proposal of the project the customer does not have at
    its current document (_send_all_needs_publish, through the publish's own _prepare_publish and
    _commit_publish), then the combined send exactly once (the same body api_scope_group_send
    forwards). Never a per-proposal email.

    Refused before anything is published or sent, flat {ok: false, code, error}: 400
    invalid_scope_group / not_in_group, 404 group_not_found, 409 test_mix, the capability refusals
    (_scope_groups_refusal), 409 needs_build with `build` [{id, label}] when the only thing in the
    way is proposals that were never built (the page builds them and presses again), and 409
    not_ready_to_send with `blocked` [{id, label, code, error}] when any proposal cannot be
    published ("Room 2: add a customer email on its Files page first"; a never-built one its
    Proposal step's tab warns about is `needs_refresh`, and one closed lost or on hold on the board
    is `closed_lost` / `on_hold`, never `needs_build`; one built or to be built unattended whose
    words still hold Kyle's template placeholders is `placeholders`, _send_all_placeholders). A
    publish the portal refuses midway answers 502 publish_failed with the `published` ones and sends
    nothing. Every proposal of an estimate with proposals is named after its sheet first
    (_sync_group_names, drafts.sync_proposal_labels), and again as it is published (_commit_publish,
    drafts.adopt_sheet_label).
    Otherwise the portal's answer to the combined send, status and body, with `published` [{id,
    label, revision_no}] added: a second press with nothing new is its 409 nothing_to_send."""
    if not drafts.SCOPE_ID_RE.match(group_id or ""):
        return JSONResponse(status_code=400, content={"ok": False, "code": "invalid_scope_group",
                                                      "error": "That is not a scope group."})
    from starlette.concurrency import run_in_threadpool
    payload = payload or ScopeSendAllIn()
    planned = await run_in_threadpool(_send_all_publish, group_id, request, payload)
    if isinstance(planned, Response):
        return planned
    body: Dict[str, Any] = {"by": _user_email(request) or ""}
    msg = (payload.message or "").strip()
    if msg:
        body["message"] = msg[:2000]
    if payload.resend:
        body["resend"] = True
    resp = await _portal_raw("/api/admin/scope-group/%s/send" % _safe_id(group_id), "POST",
                             json.dumps(body).encode("utf-8"), "application/json")
    try:
        j = json.loads(bytes(resp.body).decode("utf-8"))
    except Exception:  # noqa: BLE001 — not JSON: handed back exactly as the portal wrote it
        return resp
    if not isinstance(j, dict):
        return resp
    j["published"] = planned
    return JSONResponse(status_code=resp.status_code, content=j)


def _send_all_publish(group_id: str, request: Request, payload: ScopeSendAllIn) -> Any:
    """The publishing half of the send-all: a refusal Response, or the list of what it published."""
    # THE ONE NAME FIRST (drafts.sync_proposal_labels): every proposal of each estimate in the
    # group is named after its sheet before anything is said or published, so the press's own
    # sentences, every publish and the combined email (which reads the draft's name) agree.
    _sync_group_names(group_id, _user_email(request))
    members = drafts._group_rows(group_id)
    if not members:
        return JSONResponse(status_code=404, content={
            "ok": False, "code": "group_not_found",
            "error": "Nothing was sent. This project has no proposals any more. Reload the page."})
    rows = {m["id"]: drafts.load_draft(m["id"]) for m in members}
    live = [m for m in members if rows.get(m["id"])]
    page_id = (payload.draft_id or "").strip() or None
    if page_id:
        page_id = _safe_id(page_id)
    # A TEST PROJECT AND A REAL ONE ARE NEVER ONE PROJECT, asked before anything else: the live-member
    # rule leaves the other kind out of `members`, so the stored drafts are asked directly.
    probe = page_id or (live[0]["id"] if live else None)
    probe_row = rows.get(probe) if probe in rows else (drafts.load_draft(probe) if probe else None)
    if probe_row:
        mixed = drafts.scope_test_mix(probe, probe_row.get("data") or {}, group_id)
        if mixed:
            return JSONResponse(status_code=409, content={"ok": False, "code": "test_mix",
                                                          "error": "Nothing was sent. " + mixed})
    if page_id and page_id not in {m["id"] for m in live}:
        return JSONResponse(status_code=400, content={
            "ok": False, "code": "not_in_group",
            "error": "Nothing was sent. This proposal is not one of this project's proposals any "
                     "more. Reload the page."})
    not_ready = _scope_groups_refusal()
    if not_ready is not None:
        return not_ready
    page = payload.publish
    page_est = (page.assigned_estimator or "").strip() if page else ""
    stored_ests = [str((rows[m["id"]].get("data") or {}).get("assigned_estimator") or "").strip()
                   for m in live]
    group_est = next((e for e in stored_ests if e), "")
    prepared: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    blocked: List[Dict[str, Any]] = []
    # THE CUSTOMER'S ANSWER, asked once and only when a proposal they already have would be
    # published again by this press (not the page's own: its Files page is where a revision of a
    # decided proposal is meant to be sent from). A portal that cannot answer live cannot confirm
    # nobody approved, so those proposals are blocked rather than guessed about.
    portal_rows: Optional[Dict[str, Dict[str, Any]]] = None
    portal_live = False
    # Each parent's proposals_view, read once and only when a never-built proposal asks for it.
    strips: Dict[str, Optional[Dict[str, Any]]] = {}
    for m in live:
        row = rows[m["id"]]
        data = row.get("data") or {}
        label = _send_all_label(m, data)
        if not _send_all_needs_publish(m["id"], data):
            continue
        if m["id"] != page_id and drafts.latest_revision_no(m["id"]):
            if portal_rows is None:
                snap, snap_status = _pipeline_snapshot()
                portal_live = snap_status == "live"
                portal_rows = {str(p.get("proposal_id")): p for p in snap if isinstance(p, dict)}
            if not portal_live:
                blocked.append({"id": m["id"], "label": label,
                                "error": "the portal could not say whether the customer already "
                                         "approved it; try again in a minute"})
                continue
            settled = _send_all_settled_reason(portal_rows.get(m["id"]))
            if settled:
                blocked.append({"id": m["id"], "label": label, "error": settled})
                continue
        # NEVER BUILT IS NOT THE SAME AS NOT READY (Hanz, 2026-10-28: a third base bid made by
        # Create Multiple Proposals refused the press five times with "build its files on its Files
        # page first"). A proposal with no `proposal_payload` has never had its document composed,
        # and only the Proposal step composes one, so the press answers `needs_build` and the page
        # that pressed builds each such proposal through that step's own door
        # (send-all-chain.js), then presses again. One WITH a document but no files yet needs no
        # page at all: its files are the ones _prepare_publish renders below, recorded on the draft
        # once it is published (_record_built_files), exactly as its Files page's Download would.
        pp = data.get("proposal_payload")
        built = isinstance(pp, dict) and bool(pp.get("values"))
        # WHAT THE OLD REFUSAL USED TO CATCH (review of this change). Until 2026-10-28 any proposal
        # without files stopped the press, and nobody saw what it would have sent. Now the press
        # builds or publishes it unattended, so what a person sees before pressing Continue on the
        # manual path is asked here: closed lost or on hold on the board, and the Proposal step's
        # tab-strip warnings (_send_all_strip_warning). A NEIGHBOUR is asked whether or not it has
        # files: its own Download built them, which says nothing about whether it is still lost or
        # paused (review of #747, 2026-10-29). The page that pressed keeps the files rule.
        if m["id"] != page_id or not built or not data.get("generate_result"):
            closed = _send_all_draft_closed(data)
            if closed:
                blocked.append({"id": m["id"], "label": label, "code": closed[0],
                                "error": closed[1]})
                continue
        if not built:
            warn = _send_all_strip_warning(m["id"], data, strips)
            if warn:
                blocked.append({"id": m["id"], "label": label, "code": "needs_refresh",
                                "error": warn})
                continue
        # KYLE'S PLACEHOLDERS ARE NEVER SENT UNATTENDED (Hanz, 2026-10-28): a proposal the walk would
        # build, or built and nobody has composed since, that still prints "xx gallons" or a
        # "-or-" choice is held, and the press says which and what to do (_send_all_placeholders).
        held = _send_all_placeholders(data, built)
        if held:
            blocked.append({"id": m["id"], "label": label, "code": "placeholders",
                            "error": "its scope still has template placeholders (%s). Open its "
                                     "Proposal step, fill them, then send again" % ", ".join(held)})
            continue
        if m["id"] == page_id and page is not None:
            one = page
        else:
            own = str(data.get("assigned_estimator") or "").strip()
            # ITS OWN DEPOSIT CHOICE, the way its Files page would tick the box (mountRequireDeposit):
            # a choice it was sent with before wins, else on for Direct work and off for GC. Left
            # out, a never-published proposal would get the portal's default, a 25% deposit even
            # on a GC scope. One the customer already has, with no stored choice, keeps the portal's
            # (None forwards nothing).
            stored_dep = data.get("require_deposit")
            if isinstance(stored_dep, bool):
                dep: Optional[bool] = stored_dep
            elif drafts.latest_revision_no(m["id"]):
                dep = None
            else:
                dep = pipelines.pipeline_of(data.get("audience")) != pipelines.GC
            one = PortalPublishIn(
                emails=list(page.emails) if page else [],
                no_followups=list(page.no_followups) if page else [],
                assigned_estimator=page_est or own or group_est,
                require_deposit=dep,
                has_cover_letter=bool(pp.get("cover_letter_enabled")) if built else None)
        if not one.emails and not str(data.get("contact_email") or "").strip():
            blocked.append({"id": m["id"], "label": label, "code": "no_recipient",
                            "error": "add a customer email on its Files page first"})
            continue
        if not built:
            # Asked here as well, because _prepare_publish (which asks it of a built one) cannot run
            # on a proposal with no document: building it would only end in this refusal.
            if not (one.assigned_estimator or "").strip():
                blocked.append({"id": m["id"], "label": label, "code": "no_estimator",
                                "error": "choose its assigned estimator on its Files page first"})
            else:
                blocked.append({"id": m["id"], "label": label, "code": "needs_build",
                                "error": "it has never been built; Send all builds it for you "
                                         "once the others can go"})
            continue
        try:
            prep = _prepare_publish(m["id"], request, one, row=row)
        except HTTPException as exc:
            prep = exc
        if isinstance(prep, (Response, HTTPException)):
            blocked.append({"id": m["id"], "label": label, "code": "refused",
                            "error": _send_all_block_reason(prep)})
            continue
        prepared.append((m, prep))
    if blocked:
        log.warning("send-all refused for group %s: %s", _log_safe(group_id),
                    "; ".join("%s (%s)" % (b["id"], b["error"]) for b in blocked))
        if all(b.get("code") == "needs_build" for b in blocked):
            # NOTHING ELSE STANDS IN THE WAY: the page builds these, then presses again. Nothing was
            # published, minted or written. `error` is for a page that cannot build them (an older
            # page, or a browser that blocks the storage the build needs): the manual way, in words.
            names = [b["label"] for b in blocked]
            return JSONResponse(status_code=409, content={
                "ok": False, "code": "needs_build",
                "build": [{"id": b["id"], "label": b["label"]} for b in blocked],
                "error": "Nothing was sent. %s %s never been built. Open %s Proposal step and "
                         "press Continue to Done, then send again." % (
                             _and_list(names), "has" if len(names) == 1 else "have",
                             "its" if len(names) == 1 else "each one's")})
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "not_ready_to_send", "blocked": blocked,
            "error": "Nothing was sent. " + " ".join(
                "%s: %s." % (b["label"], b["error"]) for b in blocked)})
    published: List[Dict[str, Any]] = []
    for m, prep in prepared:
        label = _send_all_label(m, prep["row"].get("data") or {})
        try:
            out = _commit_publish(prep)
        except Exception as exc:  # noqa: BLE001 — said in words, and nothing is emailed
            reason = exc.detail if isinstance(exc, HTTPException) else "the portal did not take it"
            log.warning("send-all stopped for group %s: %s was not published (%s)",
                        _log_safe(group_id), _log_safe(m["id"]), reason)
            done = ", ".join(p["label"] for p in published)
            return JSONResponse(status_code=502, content={
                "ok": False, "code": "publish_failed", "published": published,
                "failed": {"id": m["id"], "label": label},
                "error": "Nothing was emailed. %s could not be published (%s)." % (label, reason)
                         + (" %s %s published and will go in the email." % (
                             done, "was" if len(published) == 1 else "were") if done else "")
                         + " Press the button again in a minute to finish."})
        label = drafts._scope_of(prep["row"].get("data") or {})[1] or label   # as now stored
        published.append({"id": m["id"], "label": label,
                          "revision_no": out.get("revision_no") if isinstance(out, dict) else None})
        # Sent after a won mark, and the portal would not switch its emails off (_commit_publish).
        if isinstance(out, dict) and out.get("followups_note"):
            published[-1]["followups_note"] = out["followups_note"]
        if not (prep["row"].get("data") or {}).get("generate_result"):
            _record_built_files(m["id"], (prep["row"].get("data") or {}).get("proposal_payload"),
                                request)
    return published


def _and_list(names: List[str]) -> str:
    """"Room 2", "Room 2 and Room 3", "Room 2, Room 3 and Room 4"."""
    names = [str(n) for n in names if n]
    if len(names) <= 1:
        return names[0] if names else "A proposal"
    return ", ".join(names[:-1]) + " and " + names[-1]


def _record_built_files(draft_id: str, pp: Any, request: Request) -> None:
    """A proposal the send-all published with a document but no files yet: its files recorded on
    the draft, as its Files page's Download records them (api_draft_documents, the same render and
    the same one write), so the board's "has files" and its Files page agree with what was sent.
    After the publish, and only logged when it fails: the proposal has already gone."""
    if not (isinstance(pp, dict) and pp.get("values")):
        return
    try:
        out = _documents_out(_render_documents(pp, request, want_estimate=True))
        drafts.record_generate_result(draft_id, out.model_dump())
    except Exception as exc:  # noqa: BLE001 — a board column must never undo a send
        log.warning("send-all: could not record %s's files on the draft: %s",
                    _log_safe(draft_id), exc)


@app.get("/api/scope-group/{group_id}/workbook")
def api_scope_group_workbook(group_id: str) -> Any:
    """ONE WORKBOOK FOR A PROJECT OF SEVERAL SCOPES, one tab per scope (estimate_writer's
    fill_group_estimate; RJ's picture). Staff only, like every /api route (the sign-in gate), and a
    download only: nothing is filed to Dropbox and no draft is written.

    The scopes are the project's LIVE members (drafts._group_rows: not deleted, not archived, never
    a Test scope beside real ones), each read from its stored draft, in the group's order.
    200 {ok, xlsx_download_url, filename, tabs: [{id, label, tab, sheet}]} — the link is the usual
    one-hour /api/file token. Refusals are flat {ok: false, code, error}: 400 invalid_scope_group,
    404 not_found (no live scope), 409 with the builder's code (a scope it cannot put on a tab of
    its own, too many scopes), 500 build_failed."""
    if not drafts.SCOPE_ID_RE.match(group_id or ""):
        return JSONResponse(status_code=400, content={"ok": False, "code": "invalid_scope_group",
                                                      "error": "That is not a scope group."})
    members: List[Dict[str, Any]] = []
    for m in drafts._group_rows(group_id):
        row = drafts.load_draft(m["id"])
        data = (row or {}).get("data") or {}
        sg = data.get("scope_group")
        if not row or not isinstance(sg, dict) or sg.get("id") != group_id:
            continue                       # deleted or moved out between the two reads
        members.append({"id": m["id"], "data": data,
                        "label": sg.get("label") or m.get("label") or ""})
    if not members:
        return JSONResponse(status_code=404, content={
            "ok": False, "code": "not_found", "error": "That project has no scopes any more."})
    try:
        plan_tabs = estimate_writer.plan_group_workbook(members)["tabs"]
        content = estimate_writer.fill_group_estimate(members)
    except estimate_writer.GroupWorkbookError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "code": exc.code,
                                                      "error": exc.message})
    except Exception:  # noqa: BLE001 — logged; the page gets a sentence, never a stack
        log.exception("project workbook failed for scope group %s", _log_safe(group_id))
        return JSONResponse(status_code=500, content={
            "ok": False, "code": "build_failed",
            "error": "The project workbook could not be built. Try again."})
    name = str(members[0]["data"].get("project_name") or "project").replace(" ", "_")[:80]
    filename = f"{name}_scopes_estimate.xlsx"
    token = _cache_file(content, filename,
                        XLSX_MEDIA_TYPE)
    return {"ok": True, "xlsx_download_url": f"/api/file/{token}", "filename": filename,
            "tabs": plan_tabs}


@app.delete("/api/draft/{draft_id}")
def api_delete_draft(draft_id: str, request: Request, permanent: bool = False) -> Dict[str, Any]:
    """Delete a project. Default = soft-delete (moves it to Trash, restorable).
    `?permanent=true` = hard delete (used by 'Delete forever' from the Trash
    page). Any signed-in user can manage the shared list."""
    actor = _user_email(request)
    if permanent:
        existed = drafts.delete_draft(draft_id)
        if existed:
            drafts.log_event(draft_id, actor, "purged_project", {"id": draft_id})
        return {"ok": True, "existed": existed, "permanent": True}
    kids = _proposals_to_trash_with(draft_id, actor, hide_self=True)
    existed = drafts.trash_draft(draft_id, actor)
    cascaded = [k for k in kids if existed and drafts.trash_draft(k, actor)]
    return {"ok": True, "existed": existed, "trashed": True, "cascaded": cascaded}


def _proposals_to_trash_with(draft_id: str, actor: Optional[str],
                             hide_self: bool = False) -> List[str]:
    """The proposals that go to the Trash with `draft_id` (Create Multiple Proposals), their portal
    rows already hidden. Both delete routes call it BEFORE the draft itself is trashed.

    A PARENT'S PROPOSALS GO WITH IT: they are copies of its estimate, and left behind they would be
    proposals of an estimate nobody can open. Read before the parent is trashed (the group's rows
    are the not-deleted ones). A child's own delete takes nothing with it, and restoring the parent
    brings back the parent only.

    EACH CHILD'S PORTAL ROW IS HIDDEN FIRST (_portal_visibility, why at api_delete_project): a sent
    child trashed in our store alone would keep its card on the board and its page in front of the
    customer. A portal that fails raises here, before anything of ours has moved.

    `hide_self` (DELETE /api/draft, whose own body never touches the portal): a CHILD'S OWN portal
    row is hidden too. The x on its proposal-page tab trashes it through that route, and a sent
    Base Bid 2 left live would stay on the board, open, approvable and payable by the customer.
    The board's delete hides draft_id itself, so it leaves this off."""
    try:
        row = drafts.load_draft(draft_id)
        data = (row or {}).get("data") or {}
        kids = [] if data.get("proposal_of") else \
            [m["id"] for m in drafts.proposal_children(draft_id, drafts._scope_of(data)[0])]
    except Exception as exc:  # noqa: BLE001 — the delete itself still runs, and says so in the log
        log.warning("delete of draft %s: its proposals could not be read (%s); only the draft "
                    "itself is trashed", _log_safe(draft_id), exc)
        return []
    if hide_self and data.get("proposal_of"):
        _portal_visibility(draft_id, "delete", actor)
    for k in kids:
        _portal_visibility(k, "delete", actor)
    return kids


@app.post("/api/draft/{draft_id}/restore")
def api_restore_draft(draft_id: str, request: Request) -> Dict[str, Any]:
    """Restore a soft-deleted project from Trash back to the active list.

    THE PORTAL ROW COMES BACK FIRST, and it is not optional. A sent project that was deleted has a
    hidden portal row; clearing only our own deleted_at would put the draft back in the Proposals
    Database while _not_sent_rows, which synthesises a card for every draft with files and NO
    portal row, filed it under "Created but not sent" — a project the customer has had for weeks,
    sitting in the column for paperwork nobody has sent. So the portal half is done before ours and
    a real failure aborts, leaving the project in Trash where the estimator can press it again.

    THE CADENCE STAYS OFF (db.restore_proposal leaves followup_disabled_at alone). Restoring is
    somebody looking for a project, not asking us to start emailing their customer again.

    Unchanged for everything else: a project that never had a portal row gets a 404 from that end,
    which _portal_visibility reads as "nothing to un-hide", and this is still open to any signed-in
    user because the Trash page is."""
    actor = _user_email(request)
    unhidden = _portal_visibility(draft_id, "restore", actor)
    existed = drafts.restore_draft(draft_id, actor)
    return {"ok": True, "existed": existed, "portal_restored": unhidden}


@app.post("/api/project/{draft_id}/delete")
def api_delete_project(draft_id: str, request: Request) -> Dict[str, Any]:
    """Delete a project off the board — BOTH stores — reversibly. Admins only.

    Hanz, 2026-08-24: "In the proposals tab under the Active Projects create a 'delete project'
    button". This is the route behind it, and it exists rather than reusing DELETE /api/draft/{id}
    because that route touches one table and the board reads the other: a sent project trashed
    through it kept its card forever. See _portal_visibility for the whole of why.

    ORDER MATTERS AND SO DOES THE ABORT. The portal is hidden first; only then is the draft
    trashed. A portal failure raises before anything of ours moves, so the project stays exactly
    as it was — the alternative is the trashed-but-still-on-the-board card this feature is fixing,
    now with no way to reach the project that made it.

    REVERSIBLE, which is Hanz's decision and not a hedge: this is a move to Trash, restorable from
    the Trash page (api_restore_draft above), and the permanent purge stays where it already lives
    — 'Delete forever' on that page. So this logs the EXISTING `trashed` history verb, written by
    drafts.trash_draft; `deleted_project` stays the dead verb it has always been rather than
    becoming a second word for one act.

    ADMINS ONLY, at the endpoint and not merely in the drawer."""
    actor = _require_grant(request, special_permissions.PROJECTS)
    who = actor.get("email")
    kids = _proposals_to_trash_with(draft_id, who)
    hidden = _portal_visibility(draft_id, "delete", who)
    existed = drafts.trash_draft(draft_id, who)
    cascaded = [k for k in kids if existed and drafts.trash_draft(k, who)]
    return {"ok": True, "existed": existed, "trashed": True, "portal_hidden": hidden,
            "cascaded": cascaded}


@app.post("/api/draft/{draft_id}/archive")
def api_archive_draft(draft_id: str, payload: ArchiveIn, request: Request) -> Dict[str, Any]:
    """Mark a project active/inactive for the Projects-tab active/inactive
    filter. `{"archived": true}` = inactive; `false` = active. Any signed-in
    user can manage the shared list."""
    try:
        existed = drafts.set_archived(draft_id, payload.archived, _user_email(request))
        return {"ok": True, "existed": existed, "archived": payload.archived}
    except Exception as exc:  # noqa: BLE001
        log.warning("set_archived failed: %s", exc)
        return {"ok": False, "error": "Couldn't update status."}


class TestFlagIn(BaseModel):
    is_test: bool = True


@app.post("/api/draft/{draft_id}/test")
def api_test_flag_draft(draft_id: str, payload: TestFlagIn, request: Request) -> Dict[str, Any]:
    """File a project as test/demo, or put it back with the real bids.

    `{"is_test": true}` moves it to the Projects page's Test tab; `false` returns it to
    Active. Both are recorded — `false` is a deliberate "this IS a real bid", which is how a
    project whose NAME looks like a test (the page's fallback heuristic for legacy rows) gets
    pulled back into the working list. Any signed-in user can manage the shared list, same as
    archive."""
    try:
        existed = drafts.set_test_flag(draft_id, payload.is_test, _user_email(request))
        return {"ok": True, "existed": existed, "is_test": payload.is_test}
    except drafts.ScopeError as exc:
        # A scope of a project would be filed apart from its others (test and real in one group):
        # refused in words, which the Projects page shows as it is (projects.js toggleTest).
        return _scope_refusal(exc)
    except Exception as exc:  # noqa: BLE001
        log.warning("set_test_flag failed: %s", exc)
        return {"ok": False, "error": "Couldn't file that project."}


class AssignDraftIn(BaseModel):
    estimator_email: str = ""


@app.post("/api/draft/{draft_id}/assign")
def api_assign_draft(draft_id: str, payload: AssignDraftIn, request: Request) -> Dict[str, Any]:
    """Hand a project to an estimator from the Projects tab.

    Projects rows are DRAFTS, most of them never sent, so this writes the draft's own
    copy — which is what pre-fills the Files-page picker on the next send. A project
    the customer already has ALSO carries the assignment on its portal row, and that
    is the copy the CRM board and the morning digest read, so a sent project is
    forwarded on to the portal as well.

    A portal failure does not fail the request. The draft write already succeeded, and
    reporting `portal_updated: false` lets the page say "also reassign it from the CRM
    drawer" instead of pretending nothing happened or losing the draft-side change."""
    email = _clean_estimator(payload.estimator_email)
    try:
        existed = drafts.set_assigned_estimator(draft_id, email, _user_email(request))
    except Exception as exc:  # noqa: BLE001
        log.warning("set_assigned_estimator failed: %s", exc)
        raise HTTPException(502, "Could not save the assignment.") from exc
    if not existed:
        raise HTTPException(404, "project_not_found")

    # Never sent → there is no portal row to update, so skip the round-trip entirely.
    try:
        sent = bool(drafts.latest_revision_no(draft_id))
    except Exception as exc:  # noqa: BLE001 — a revisions read must not undo the assign
        log.warning("revision lookup failed for %s: %s", draft_id, exc)
        sent = False
    if not sent:
        return {"ok": True, "assigned_estimator": email, "portal_updated": False, "sent": False}

    try:
        _portal(f"/api/admin/proposal/{_safe_id(draft_id)}/assign", "POST",
                {"estimator_email": email, "by": _user_email(request)})
        portal_ok = True
    except Exception as exc:  # noqa: BLE001 — see the docstring
        log.warning("portal assign failed for %s: %s", draft_id, exc)
        portal_ok = False
    return {"ok": True, "assigned_estimator": email, "portal_updated": portal_ok, "sent": True}


# Every reason a bid can be closed LOST under. Kept in step with LOST_REASON in
# frontend/js/crm-core.js, which is also what the Lost tab's columns are built from — a reason the
# board has no column for would file the bid under "Not recorded" and read as though nobody said.
# test_close_reason_vocabulary.py compares this tuple against that map, against the portal's
# _LOST_REASONS and against the portal's label map, in every direction. Nothing compared them
# until 2026-08-20 and two of the four had been carrying different labels for the same key.
#
# Kyle's six close-lost answers first, then the four only the CUSTOMER's own form can produce.
LOST_REASONS = ("not_low_bid", "no_response", "to_rebid", "different_gc", "gc_schedule",
                "canceled", "other",
                "price", "another_contractor", "scope_changed", "timing")

# The two answers on Kyle's list that DO NOT close anything. Hanz, 2026-08-20: "Project on Hold"
# and "Small Bid <$25k - Pending" put the bid on hold — it stays on the Active board and the
# reminders pause. A SENT project routes these to the portal's existing `delayed` status; an
# UNSENT one has no portal row and no cadence to pause, so the draft records the fact (see
# drafts.set_on_hold) and the board reads it back as a paused card in the Created column.
HOLD_REASONS = ("on_hold", "small_bid_pending")

# Why the comment is required, in one place, since three routes now say it.
#
# THIS IS THE FIRST REQUIRED FREE-TEXT FIELD IN THE TOOL. Every other note here is optional and
# one of them carries a comment saying why ("A bare 'Call' with no note is still worth logging").
# Hanz asked for this one on 2026-08-20: a reason alone does not tell the next person anything —
# "Not Low Bid" is eight identical cards by the end of a quarter, and "we were 12% over Wilson on
# the pour" is the sentence the sales meeting is actually held to read.
NOTE_REQUIRED = "note_required"
_NOTE_MAX = 2000

# How long a hold pauses the chasing for, on a project with no portal row to pause.
#
# FOUR because four is the picker's open-ended top ("4+ months" — see _delay_window in the
# portal), and a hold has no date on it. Kyle presses "Project on Hold" when the GC has gone
# quiet indefinitely; guessing one or two months would restart the chasing on a date nobody
# chose, and the estimator can always bring the bid back by hand the day it wakes up.
HOLD_PAUSE_MONTHS = 4


def _hold_until(now: Optional[datetime] = None) -> str:
    """The day an on-hold bid stops being paused, as YYYY-MM-DD in the business timezone.

    A SENT project's pause is computed by the PORTAL (followup_rules.add_months) because the
    portal owns the cadence. This is the unsent half, which has no portal row and therefore no
    cadence: nothing is chasing the bid, so the date is not a schedule, it is what the board's
    "Paused to …" chip says out loud. Reusing that chip rather than inventing an on-hold one is
    what keeps the two halves of this feature looking like one feature."""
    d = digest_worker.biz_now(now).date()
    years, month = divmod(d.month - 1 + HOLD_PAUSE_MONTHS, 12)
    year, month = d.year + years, month + 1
    return d.replace(year=year, month=month,
                     day=min(d.day, calendar.monthrange(year, month)[1])).isoformat()


def _followups_off_for_outcome(draft_id: str, actor: Optional[str]) -> Dict[str, Any]:
    """Switch the automatic customer follow-up emails OFF on the portal, after a won or hand-off mark.

    Hanz, 2026-10-28: "If staff mark a project Won (or Hand it off) by hand in the tool while the
    portal still says sent/viewed, the automatic customer emails STOP." The won mark lives on OUR
    blob and the portal never reads it, so without this the portal kept emailing a customer who had
    already said yes on the phone.

    THE SAME CALL THE DRAWER'S FOLLOW-UPS SWITCH MAKES (`followup-automation`, enabled false), not a
    new portal route: that switch is the one per-project stop both repos already agree on, it is
    sticky across re-publishes, and turning it back on is a control the drawer already has.

    EVERY PROPOSAL OF A SCOPE GROUP. A project with several scopes is one project to the customer,
    who is chased with one email for all of them, so a won mark on any scope stops the lot (the
    portal does the same when the customer approves one scope: group_chase_stopped).

    EVERY ONE IS ASKED, sent or not, and the portal's 404 is the answer "never sent, nothing to stop".
    A missing revision row is NOT proof a proposal was never sent: revisions began with #219
    (2026-07-31), so a proposal published before then has a live portal row, may still be on the
    cadence, and has no revision (the reason _draft_was_sent asks the portal too). Skipping on it
    left those customers being emailed while the drawer said the emails had stopped. The revision
    row still counts for one thing: when the portal cannot be asked, a proposal with no revision on
    a box with NO portal configured (503) has nothing chasing it, so it is not called a failure;
    on an unreachable portal (502) it is, because a pre-#219 one cannot be told apart from an
    unsent one without asking.

    NEVER RAISES. The mark is already saved when this runs, and it stays saved; what this returns
    says which proposals could not be switched off, so the route can SAY so rather than fail
    silently. A portal that cannot be reached at all is not asked again for the rest of the group:
    twelve 20-second timeouts would be the drawer hanging for four minutes.

    Returns {"off": [ids switched off], "failed": [ids not switched off or not checked]}."""
    off: List[str] = []
    failed: List[str] = []
    try:
        row = drafts.load_draft(draft_id)
        gid = drafts._scope_of((row or {}).get("data") or {})[0] if row else None
        ids = [draft_id]
        if gid:
            for m in drafts._group_rows(gid):
                if m.get("id") and m["id"] not in ids:
                    ids.append(m["id"])
    except Exception as exc:  # noqa: BLE001 — cannot tell which proposals there are: say so
        log.warning("follow-up switch-off: could not read %s: %s", _log_safe(draft_id), _log_safe(exc))
        return {"off": off, "failed": [draft_id]}
    unreachable: Optional[int] = None       # the status the portal could not be asked with
    for pid in ids:
        try:
            revised: Optional[bool] = bool(drafts.latest_revision_no(pid))
        except Exception as exc:  # noqa: BLE001 — unknown: the portal is asked all the same
            log.warning("follow-up switch-off: revision lookup failed for %s: %s", _log_safe(pid), _log_safe(exc))
            revised = None
        if unreachable is not None:
            if unreachable == 503 and revised is False:
                continue                    # no portal on this box, and no sign it was ever sent
            failed.append(pid)              # may be sent, and the portal is down: maybe chased
            continue
        try:
            _portal(f"/api/admin/proposal/{_safe_id(pid)}/followup-automation", "POST",
                    {"enabled": False, "by": actor})
            off.append(pid)
        except HTTPException as exc:
            if exc.status_code == 404:
                continue                    # the portal has no such proposal, so nothing to stop
            if exc.status_code in (502, 503):
                unreachable = exc.status_code
                if exc.status_code == 503 and revised is False:
                    continue
            log.warning("follow-up switch-off failed for %s: %s", _log_safe(pid), _log_safe(exc.detail))
            failed.append(pid)
        except Exception as exc:  # noqa: BLE001
            log.warning("follow-up switch-off failed for %s: %s", _log_safe(pid), _log_safe(exc))
            failed.append(pid)
    return {"off": off, "failed": failed}


def _outcome_mark_of(draft_id: str, data: Dict[str, Any]) -> str:
    """"won" or "handed off" when this proposal, or any live proposal of its scope group, carries the
    mark on its draft; "" otherwise. Read off the STORED drafts (the mark is server-owned)."""
    def _mark(d: Dict[str, Any]) -> str:
        if d.get("handed_off"):
            return "handed off"
        return "won" if d.get("won") else ""
    found = _mark(data or {})
    if found:
        return found
    gid = drafts._scope_of(data or {})[0]
    if not gid:
        return ""
    for m in drafts._group_rows(gid):
        mid = m.get("id")
        if not mid or mid == draft_id:
            continue
        found = _mark(((drafts.load_draft(mid) or {}).get("data")) or {})
        if found:
            return found
    return ""


def _followups_off_after_publish(draft_id: str, data: Dict[str, Any],
                                 actor: Optional[str]) -> Dict[str, Any]:
    """A proposal SENT AFTER its project was marked won or handed off starts with its automatic
    follow-up emails switched off. {} when there is no mark; else the keys the status route answers
    with (followups_off, followups_failed, followups_note).

    The switch-off at the mark (_followups_off_for_outcome) can only reach proposals the portal
    already has. One sent later (the customer said yes on the phone, then the formal proposal goes
    out for signature; or scope 3 of a group sent after scope 1 was marked won) was enrolled by the
    portal's first publish (portal db.enroll_followup) and chased about a job already won. So
    _commit_publish asks for the same switch right after the portal took the proposal. The portal
    keeps followup_disabled_at across re-publishes and the combined scope email (enroll_followup
    never clears it), so the first send is the only one that needs this.

    NEVER RAISES: the proposal has already gone to the customer when this runs."""
    try:
        what = _outcome_mark_of(draft_id, data)
    except Exception as exc:  # noqa: BLE001 — cannot tell: the publish answer says so
        log.warning("publish: could not read the won / hand-off marks for %s: %s",
                    _log_safe(draft_id), exc)
        return {}
    if not what:
        return {}
    try:
        _portal(f"/api/admin/proposal/{_safe_id(draft_id)}/followup-automation", "POST",
                {"enabled": False, "by": actor})
        return {"followups_off": [draft_id], "followups_failed": [], "followups_note": ""}
    except Exception as exc:  # noqa: BLE001
        log.warning("publish: follow-up switch-off failed for %s (project %s): %s",
                    _log_safe(draft_id), what, getattr(exc, "detail", None) or exc)
        return {"followups_off": [], "followups_failed": [draft_id],
                "followups_note": ("Sent. This project is marked %s, but the automatic follow-up "
                                   "emails could not be switched off for this proposal, because "
                                   "the customer portal did not answer. Press Turn automation off "
                                   "on the Follow-up tab." % what)}


def _followups_off_note(result: Dict[str, Any], what: str) -> str:
    """The sentence the drawer and the card show when `_followups_off_for_outcome` left any proposal
    still being chased, or "" when nothing was left on. `what` is "marked won" or "handed off"."""
    failed = result.get("failed") or []
    if not failed:
        return ""
    many = len(failed) + len(result.get("off") or []) > 1
    return ("Saved as %s, but the automatic follow-up emails could not be switched off for %s, "
            "because the customer portal did not answer. Press Turn automation off on the "
            "Follow-up tab." % (what, ("%d of the proposals of this project" % len(failed))
                                       if many else "this project"))


class DraftStatusIn(BaseModel):
    """Close an unsent project as lost or on hold, mark one won or handed off, or clear any of it."""
    status: str = "closed_lost"
    reason: str = ""
    note: str = ""


@app.post("/api/draft/{draft_id}/status")
def api_draft_status(draft_id: str, payload: DraftStatusIn, request: Request) -> Dict[str, Any]:
    """Record a project's outcome on the DRAFT: lost, won, or neither.

    Hanz, 2026-08-19: "Allow to mark a proposal as lost tho in the Created not sent category."

    Kyle's case, and the commonest dead bid there is: priced, paperwork generated, and then the GC
    went with somebody else before we ever sent it. The only existing way to close a bid lost is
    the portal's `/status` route, and an unsent project has no `portal_proposals` row to close.
    Third time this wall has come up on this drawer, after the estimator picker and the notify
    picks, and the answer is the same one: the draft records it and the board reads it back.

    Deliberately NOT forwarded to the portal, which is where this differs from `/assign` and
    `/notify`. Those two record an intention that a future send has to honour, so a project the
    customer already has needs the portal's copy updated too. Closing a bid lost is a fact about a
    project no customer ever saw — and a project that HAS been sent already has the portal route,
    which does more than this could (it stops the follow-up cadence). Writing both would give one
    bid two closed-lost records that can disagree.

    Reopening is the same call with `status: "active"`, because a mis-click must not be permanent.

    ALSO MARKS A PROJECT WON, with `status: "won"`. Hanz, 2026-08-19: "Is there any way to also mark
    as won for now other than after the deposit has been received". Won was derived only — approved
    AND the deposit settled — so between the verbal yes and the money landing the board called a won
    job Active. Same route because it is the same kind of fact recorded in the same place, and
    because a project that HAS been sent needs this too: unlike closing lost, marking won has no
    portal equivalent to defer to, so this endpoint serves both drawers.

    "won" needs no reason and takes none. There is no vocabulary of ways to win.

    CLEARING WON IS ITS OWN STATUS, `not_won`, rather than more work for "active". Each undo aims at
    the thing it undid: "active" is the Reactivate button's word for "this bid is live again", and
    overloading it would mean one call making two blob writes and logging two events, so a project
    nobody had ever closed would show a "reactivated" line in its history.

    `bring_back` IS THE ONE COMBINED CLEAR, added 2026-08-20, and it is not a rethink of the line
    above. Hanz: "if projects are both won and lost there should be an option to bring it back to
    its latest step in the CRM". A job marked won and THEN closed lost reads as Lost only (every
    reader asks isLost first), so an undo that clears one mark leaves the card on the other tab and
    the button looks broken. One press, one write, one event — see drafts.clear_outcome. The narrow
    undos stay because they say what they undid; this one exists because "bring it back" is one act.

    HANDING OFF IS ITS OWN STATUS, `handed_off`, added 2026-08-28, and it is the status that let
    "won" stop meaning two things. Until that day, marking a job won took its card off the Active
    board, so one press said both "we got it" and "we are done looking at it" — and the second half
    was wrong, because a won job still owes a deposit and a set of contacts, and the sales meeting
    is run off that board. Hanz: "the mark as won button would move the project the Won/Approved not
    into a separate pipeline", and "we need to add a button on the Project container in the Active
    project named as 'Hand it off'". So winning is now a column and handing off is the press that
    empties the card off the board. `not_handed_off` clears it, aiming at the thing it undid exactly
    as `not_won` does.

    ON HOLD, `on_hold`, is not an outcome at all. Kyle's list carries two answers that pause a bid
    instead of killing it (HOLD_REASONS above), and an unsent project has no portal row to pause,
    so the draft records the reason and a date and the board keeps the card in its Created column.

    WON AND HANDED OFF ALSO STOP THE AUTOMATIC CUSTOMER EMAILS, since 2026-10-28 (Hanz: "If staff
    mark a project Won (or Hand it off) by hand in the tool while the portal still says sent/viewed,
    the automatic customer emails STOP"). See _followups_off_for_outcome. The mark is saved either
    way; `followups_note` says so when the portal could not be told. Clearing either mark does NOT
    turn them back on.

    THE COMMENT IS REQUIRED on both closing paths, and only there. See NOTE_REQUIRED."""
    status = (payload.status or "").strip().lower()
    if status in ("won", "not_won"):
        try:
            existed = drafts.set_won(draft_id, status == "won", _user_email(request))
        except Exception as exc:  # noqa: BLE001 — the drawer repaints itself on ok; see below
            log.warning("set_won failed for %s: %s", draft_id, exc)
            raise HTTPException(502, "Could not save the status.") from exc
        if not existed:
            raise HTTPException(404, "project_not_found")
        if status == "not_won":
            # CLEARING THE MARK DOES NOT TURN THE FOLLOW-UPS BACK ON, deliberately. Whether a
            # customer should be emailed again is a decision, and the Follow-up tab's own switch is
            # where it is made; an undo that resumed the chasing would also resume it on a project
            # somebody had switched off for a reason of their own.
            return {"ok": True, "status": status}
        fu = _followups_off_for_outcome(draft_id, _user_email(request))
        return {"ok": True, "status": status, "followups_off": fu["off"],
                "followups_failed": fu["failed"],
                "followups_note": _followups_off_note(fu, "won")}

    if status in ("handed_off", "not_handed_off"):
        try:
            existed = drafts.set_handed_off(draft_id, status == "handed_off",
                                            _user_email(request))
        except Exception as exc:  # noqa: BLE001 — same contract as the won branch above
            log.warning("set_handed_off failed for %s: %s", draft_id, exc)
            raise HTTPException(502, "Could not save the status.") from exc
        if not existed:
            raise HTTPException(404, "project_not_found")
        if status == "not_handed_off":
            return {"ok": True, "status": status}     # same rule as not_won above
        fu = _followups_off_for_outcome(draft_id, _user_email(request))
        return {"ok": True, "status": status, "followups_off": fu["off"],
                "followups_failed": fu["failed"],
                "followups_note": _followups_off_note(fu, "handed off")}

    if status == "bring_back":
        try:
            existed = drafts.clear_outcome(draft_id, _user_email(request))
        except Exception as exc:  # noqa: BLE001
            log.warning("clear_outcome failed for %s: %s", draft_id, exc)
            raise HTTPException(502, "Could not save the status.") from exc
        if not existed:
            raise HTTPException(404, "project_not_found")
        # THE ONLY DRAFT-SIDE STATUS THAT FORWARDS, and the asymmetry with closed_lost above is the
        # point rather than an oversight. Closing a bid lost has a portal route of its own that does
        # strictly more (it stops the cadence), so writing both would give one bid two closed-lost
        # records that can disagree. Bringing one back has to clear BOTH stores or it clears
        # neither in the estimator's eyes: the won mark is ours, a sent project's closed_lost is the
        # portal's, and isLost is asked first by every reader — so a card whose portal row is still
        # closed stays on the Lost tab no matter what this blob says.
        #
        # Draft first, portal second, and both legs are idempotent (clear_outcome pops absent keys;
        # the portal's "active" resumes an already-live proposal without a card). So a failure here
        # is recoverable by pressing the button again, which is what the drawer tells the estimator
        # to do. Reported rather than swallowed, unlike /assign: a bid that looks brought back and
        # is still filed as lost is the exact confusion this feature exists to end.
        try:
            sent = bool(drafts.latest_revision_no(draft_id))
        except Exception as exc:  # noqa: BLE001 — the draft is already cleared; say what we know
            log.warning("revision lookup failed for %s: %s", draft_id, exc)
            sent = False
        if not sent:
            return {"ok": True, "status": "active", "portal_updated": False, "sent": False}
        try:
            _portal(f"/api/admin/proposal/{_safe_id(draft_id)}/status", "POST",
                    {"status": "active", "by": _user_email(request)})
        except Exception as exc:  # noqa: BLE001
            log.warning("portal reactivate failed for %s: %s", draft_id, exc)
            raise HTTPException(502, "Could not bring it back — try again.") from exc
        return {"ok": True, "status": "active", "portal_updated": True, "sent": True}

    if status == "on_hold":
        reason = (payload.reason or "").strip().lower()
        if reason not in HOLD_REASONS:
            raise HTTPException(422, "unknown_reason")
        note = (payload.note or "").strip()[:_NOTE_MAX]
        if not note:
            raise HTTPException(422, NOTE_REQUIRED)
        # ONCE, not once per use: two calls either side of midnight in Kansas would store one
        # date and report another, and the drawer paints what it is told.
        until = _hold_until()
        try:
            existed = drafts.set_on_hold(draft_id, reason, note, _user_email(request),
                                         until=until)
        except Exception as exc:  # noqa: BLE001
            log.warning("set_on_hold failed for %s: %s", draft_id, exc)
            raise HTTPException(502, "Could not save the status.") from exc
        if not existed:
            raise HTTPException(404, "project_not_found")
        return {"ok": True, "status": "on_hold", "reason": reason, "paused_until": until}

    if status in ("active", "reactivated", "reopen"):
        reason = ""
        note = ""
    elif status == "closed_lost":
        reason = (payload.reason or "").strip().lower()
        if reason not in LOST_REASONS:
            raise HTTPException(422, "unknown_reason")
        note = (payload.note or "").strip()[:_NOTE_MAX]
        if not note:
            raise HTTPException(422, NOTE_REQUIRED)
    else:
        raise HTTPException(422, "unknown_status")

    try:
        existed = drafts.set_close_lost(draft_id, reason or None, _user_email(request),
                                        note=note or None)
    except Exception as exc:  # noqa: BLE001
        log.warning("set_close_lost failed for %s: %s", draft_id, exc)
        raise HTTPException(502, "Could not save the status.") from exc
    if not existed:
        raise HTTPException(404, "project_not_found")
    return {"ok": True, "status": "closed_lost" if reason else "active",
            "reason": reason or None}


class DraftStarIn(BaseModel):
    """Star a project, or take its star off."""
    starred: bool = True


@app.post("/api/draft/{draft_id}/star")
def api_draft_star(draft_id: str, payload: DraftStarIn, request: Request) -> Any:
    """Star or unstar a project from the board (drafts.set_starred). Hanz, 2026-10-29: "the ability
    to Star a project and it always gets put up to the top of the pipeline."

    Its own small route rather than a field of the autosave, because every browser save PUTs the
    whole blob: the star is server-owned (drafts._SERVER_OWNED_KEYS) and only this route writes it.
    One star per project, shared by the team, so anybody who can see the board may press it
    (nav_access: /api/draft/* is never gated). Never touches the portal: the board stamps the star
    onto a sent project's row from the drafts list (api_portal_pipeline).

    200 {ok, starred}; 404 {ok: false, code: not_found}; 409 {ok: false, code: star_busy} when the
    project kept being saved under the press (drafts.StarBusy: nothing was written)."""
    draft_id = _safe_id(draft_id)
    try:
        found = drafts.set_starred(draft_id, bool(payload.starred), _user_email(request))
    except drafts.StarBusy:
        return JSONResponse(status_code=409, content={
            "ok": False, "code": "star_busy",
            "error": "The project was being saved at the same moment, so the star was not changed. "
                     "Press it again."})
    if not found:
        return JSONResponse(status_code=404, content={"ok": False, "code": "not_found",
                                                      "error": "That project is not there any more."})
    return {"ok": True, "starred": bool(payload.starred)}


def _copy_portal_lost() -> List[str]:
    """The proposal ids the portal's pipeline calls closed_lost (a sent proposal the customer declined
    or a rep closed from its drawer), for drafts.copy_project to leave out of a copy. The live answer,
    else the cached one (_pipeline_snapshot); with neither, none, and only the board's own marks on
    the drafts count."""
    rows, _status = _pipeline_snapshot()
    return [str(p.get("proposal_id")) for p in rows
            if isinstance(p, dict) and str(p.get("proposal_status") or "") == "closed_lost"]


@app.post("/api/draft/{draft_id}/copy")
def api_draft_copy(draft_id: str, request: Request) -> Any:
    """COPY A PROJECT from the board (drafts.copy_project). Hanz, 2026-10-29: "we should be able to
    copy a project ... the copied project should live under Created but not sent."

    The copy is the same job without its send history, owned by whoever pressed Copy, named
    "<project> (copy)", and on the board's "Created but not sent" column at once. A project of
    several proposals is copied whole, whichever card was pressed, less the proposals closed lost or
    on hold (drafts.copy_project). Nothing is sent, published, filed to Dropbox or emailed, and the
    copy has no portal row until somebody sends it. The portal is only READ, and only for a project
    of several proposals: its pipeline (_pipeline_snapshot, the board's own read and its cache) is
    where a SENT proposal the customer declined is closed lost (_copy_portal_lost).

    200 {ok, id, ids, project_name, group_id, from, left_out}; refusals are flat {ok: false, code,
    error}: 404 not_found, 503 copy_failed."""
    draft_id = _safe_id(draft_id)
    try:
        return {"ok": True, **drafts.copy_project(draft_id, _user_email(request),
                                                  closed_ids=_copy_portal_lost)}
    except drafts.ScopeError as exc:
        return _scope_refusal(exc)


class NotifyPicksIn(BaseModel):
    """Deviations from the global Notification Sending roster for ONE project."""
    add: list[str] = Field(default_factory=list)
    mute: list[str] = Field(default_factory=list)


@app.post("/api/draft/{draft_id}/notify")
def api_draft_notify(draft_id: str, payload: NotifyPicksIn, request: Request) -> Dict[str, Any]:
    """Choose who on the team hears about this project, from the CRM drawer.

    Hanz, 2026-08-19: "add the notif sending in this step of the CRM" — asked of the drawer for a
    project that has been created but NOT SENT, which is exactly the case the portal cannot store.
    `portal_notify_overrides.proposal_id` is a foreign key onto a proposal row that does not exist
    until the first send, so an unsent project has nowhere in the portal to record this. The draft
    does, and the Files screen carries it into the send.

    Same two-sided shape as `api_assign_draft`: the draft's copy is written always, and a project the
    customer already has is forwarded to the portal too, because for a SENT project the portal's
    override table is the copy that decides who actually gets emailed. A portal failure does not fail
    the request — the draft write already succeeded, and `portal_updated: false` lets the drawer say
    so rather than pretending or losing the change."""
    add = _clean_portal_emails(payload.add)
    mute = _clean_portal_emails(payload.mute)

    # Read ONCE, and used twice: to authorise the change (see _guard_notify_picks) and, further down,
    # to spare the project's owner from the reconcile loop's clearing pass. Unconditional because the
    # reconcile loop runs for admins too — gating this read on `not _caller_is_admin` is how the
    # owner exclusion would silently apply to nobody who actually uses the control.
    try:
        prior = drafts.get_notify_picks(draft_id)
    except Exception as exc:  # noqa: BLE001 — cannot authorise without it, so fail closed
        log.warning("get_notify_picks failed for %s: %s", draft_id, exc)
        raise HTTPException(502, "Could not check your permissions.") from exc
    _guard_notify_picks(request, prior, add, mute)

    try:
        existed = drafts.set_notify_picks(draft_id, add, mute, _user_email(request))
    except Exception as exc:  # noqa: BLE001
        log.warning("set_notify_picks failed for %s: %s", draft_id, exc)
        raise HTTPException(502, "Could not save who to notify.") from exc
    if not existed:
        raise HTTPException(404, "project_not_found")

    # Never sent → no portal row to override against, so skip the round-trip entirely. This is the
    # normal path for the drawer state that prompted the feature.
    try:
        sent = bool(drafts.latest_revision_no(draft_id))
    except Exception as exc:  # noqa: BLE001 — a revisions read must not undo the write
        log.warning("revision lookup failed for %s: %s", draft_id, exc)
        sent = False
    if not sent:
        return {"ok": True, "add": add, "mute": mute, "portal_updated": False, "sent": False}

    portal_ok = True
    try:
        chosen = {e.lower() for e in add} | {e.lower() for e in mute}
        for email in add:
            _portal(f"/api/admin/proposal/{_safe_id(draft_id)}/notify-overrides", "PUT",
                    {"email": email, "mode": "add"})
        for email in mute:
            _portal(f"/api/admin/proposal/{_safe_id(draft_id)}/notify-overrides", "PUT",
                    {"email": email, "mode": "mute"})
        # The project's OWNER is never cleared, whatever the chips say. The publish path forwards
        # `created_by` and the portal records the estimate's author as a recipient on purpose (Will,
        # via Hanz, 2026-08-13: "this estimator created an estimate, by default this estimator should
        # be included") — and the portal's own clearing loop spares them for that reason. Without the
        # same exclusion here, one save from this drawer strips an override the portal deliberately
        # set, and the person who built the estimate quietly stops hearing about their own job.
        spared = chosen | {(prior.get("owner_email") or "").strip().lower()}
        # Anyone previously overridden who now follows the roster: clear them, so the drawer's chips
        # and the mail agree. Read first, because clearing blind would need a list we do not have.
        current = _portal(f"/api/admin/proposal/{_safe_id(draft_id)}/notify-overrides", "GET")
        for row in (current.get("overrides") or []):
            email = str(row.get("email") or "")
            if email and email.lower() not in spared:
                _portal(f"/api/admin/proposal/{_safe_id(draft_id)}/notify-overrides", "PUT",
                        {"email": email, "mode": "clear"})
    except Exception as exc:  # noqa: BLE001 — see the docstring
        log.warning("portal notify override failed for %s: %s", draft_id, exc)
        portal_ok = False
    return {"ok": True, "add": add, "mute": mute, "portal_updated": portal_ok, "sent": True}


@app.get("/api/drafts")
def api_list_drafts() -> Dict[str, Any]:
    """Unified ACTIVE project list (all users) for the Projects dashboard."""
    try:
        return {"ok": True, "projects": drafts.list_drafts()}
    except Exception as exc:  # noqa: BLE001
        log.warning("list_drafts failed: %s", exc)
        return {"ok": False, "error": "Couldn't load the projects.", "projects": []}


@app.get("/api/v2/pipeline")
def api_v2_pipeline() -> Dict[str, Any]:
    """The v2 Estimates board (BETA): every Estimating Tool v2 bid as a pipeline-shaped row.

    Its OWN route, deliberately beside and not inside /api/portal/pipeline: Hanz, 2026-10-13, "the
    V2 pipeline is still in beta ... so do not merge it to the existing". Read only: it writes no
    draft and no portal row. (`_pipeline_snapshot` refreshes its own in-memory cache on a good
    read, as it does for every reader.) See v2_pipeline.py.

    An unreadable drafts list answers ok:false with no rows, the same shape /api/drafts uses, so the
    page can tell a failed read from an empty board."""
    try:
        summaries = drafts.list_drafts()
    except Exception as exc:  # noqa: BLE001
        log.warning("v2 pipeline drafts unavailable: %s", exc)
        return {"ok": False, "error": "Couldn't load the v2 estimates.", "proposals": []}
    portal_rows, portal_status = _pipeline_snapshot()
    return {"ok": True,
            "proposals": v2_pipeline.build_rows(summaries, portal_rows, portal_status),
            "portal_status": portal_status,
            # The cache's stamp, null when "offline": the page dates a "stale" notice with it.
            "portal_fetched_at": _PIPELINE_CACHE["fetched_at"],
            "read_ceiling": v2_pipeline.READ_CEILING}


@app.get("/api/trash")
def api_list_trash() -> Dict[str, Any]:
    """Soft-deleted projects for the Trash page (all users, newest-trashed first)."""
    try:
        return {"ok": True, "projects": drafts.list_trashed()}
    except Exception as exc:  # noqa: BLE001
        log.warning("list_trashed failed: %s", exc)
        return {"ok": False, "error": "Couldn't load the trash.", "projects": []}


@app.get("/api/history")
def api_history() -> Dict[str, Any]:
    """Recent activity (who created / generated each proposal) for History."""
    try:
        return {"ok": True, "events": drafts.list_events()}
    except Exception as exc:  # noqa: BLE001
        log.warning("list_events failed: %s", exc)
        return {"ok": False, "error": "Couldn't load the history.", "events": []}


@app.get("/api/notifications")
def api_notifications(request: Request) -> Dict[str, Any]:
    """The OLD notification-bell feed, kept for one release for tabs opened before the bell shipped
    (#974; removed by #980): the old shape, served from the notification store for the signed-in
    person (bell.old_feed). It reads no source."""
    try:
        return {"ok": True, **bell.old_feed(_user_email(request) or "")}
    except notification_store.NotSetUp:
        return {"ok": True, "notifications": [], "unread": 0, "last_seen_at": None}
    except Exception as exc:  # noqa: BLE001
        log.warning("notifications failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't load notifications.", "notifications": [], "unread": 0}


@app.post("/api/notifications/seen")
def api_notifications_seen(request: Request) -> Dict[str, Any]:
    """The OLD "seen": this person's own cards, seen up to their newest (bell.old_mark_seen)."""
    try:
        bell.old_mark_seen(_user_email(request) or "")
        return {"ok": True}
    except notification_store.NotSetUp:
        return {"ok": True}
    except Exception as exc:  # noqa: BLE001
        log.warning("notifications seen failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't mark notifications as seen."}


# ─── The bell (#969, spec #967): each person's own read state ─────────────
# The two routes above answer in their old shape for one release, for tabs opened before this
# shipped. These
# read and act for the VERIFIED sign-in only (request.state.user_email, set by _auth_gate); an email
# in the query or the body is never read. A bell table missing on this database answers
# "set_up": false, never a 500.
class BellSeenIn(BaseModel):
    up_to: int = 0                    # the newest row id the panel actually showed
    card: Optional[str] = None        # or ONE card: what closing its Urgent pop-up sends (#971)


class BellCardIn(BaseModel):
    card: Optional[str] = None        # a card's id, from the feed
    event_id: Optional[int] = None    # or one event on it


def _bell_person(request: Request) -> str:
    who = (_user_email(request) or "").strip().lower()
    if not who:
        raise HTTPException(401, "Sign in to see your notifications.")
    return who


def _bell_action(request: Request, act) -> Dict[str, Any]:
    person = _bell_person(request)
    try:
        found = act(person)
        return {"ok": True, "set_up": True, "found": found,
                "badge": notification_store.badge(person)}
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell action failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't update your notifications. Try again."}


def _bell_board_rows() -> Optional[List[Dict[str, Any]]]:
    """The board's copy of the portal rows for the bell: None until the board has read them once.
    NOT KNOWN YET IS NOT NOBODY: `[]` here would tell the bell that nothing is sent, and it would
    route a sent Project's news to the wrong estimator, once, for good."""
    return _PIPELINE_CACHE.get("rows")


# Routing (#970): the Notification Sending roster through the portal, and a sent Project's
# estimator off the portal's slim status read (#974), both read away from the feed request
# (bell._PortalRead), and the portal's staff-event outbox (bell_outbox) on the worker's thread.
bell.set_hooks(portal=_portal, portal_rows=_bell_board_rows)


def _bell_denied_pages(request: Request, person: str) -> List[str]:
    """The pages this person's role may not open (after their Special permissions), which All team
    leaves out. Fails open, like the menu: a policy blip costs a filter, never the bell."""
    try:
        prof = _caller_profile(request) or {}
        role = str(prof.get("role") or "user")
        return list(nav_access.denied_page_map(role, _nav_policy_for(role, person)))
    except Exception as exc:  # noqa: BLE001
        log.warning("bell: the page access could not be read (%s)", type(exc).__name__)
        return []


@app.get("/api/bell")
def api_bell(request: Request, view: str = "mine", hidden: int = 0) -> Dict[str, Any]:
    """The signed-in person's cards and badge: Mine (their own, the default) or All team (`view=team`:
    the newest news on every page they may open, which never changes their badge). Mine also names
    the unread Urgent count and the pop-up candidates (#971), and `sources`, the plain lines that
    say a source is down (#972).

    It reads the notification store and nothing else (#972): the notification worker reads the
    sources on its own clock, Basisboard and the Lead inbox included (every 15 minutes in office
    hours, #973), and it starts the Lead autopilot. So no check, in view or hidden (`hidden=1`, #971:
    at most every 5 minutes), costs a Basisboard request (basisboard-429-outage)."""
    person = _bell_person(request)
    team = (view or "").strip().lower() == bell.TEAM
    try:
        if team:
            return bell.feed(person, view=bell.TEAM,
                             denied_pages=_bell_denied_pages(request, person))
        return bell.feed(person)
    except Exception as exc:  # noqa: BLE001
        log.warning("bell feed failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't load your notifications.", "cards": [], "badge": 0}


class BellRoleIn(BaseModel):
    role: str = ""
    emails: Optional[List[str]] = None     # the whole list (replaces it)
    add: List[str] = []                    # or one tab's change: people put on ...
    remove: List[str] = []                 # ... and people taken off, applied to the list as stored


@app.get("/api/bell/roles")
def api_bell_roles(request: Request) -> Dict[str, Any]:
    """The role lists (Billing, Company owner, Estimating head, BD, system alerts) for the
    Notification Sending page. Anyone signed in may read them; changing one is admin-only."""
    _bell_person(request)
    try:
        return {"ok": True, "set_up": True, **bell.role_lists()}
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell roles read failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't load the role lists."}


@app.put("/api/bell/roles")
def api_bell_role_set(body: BellRoleIn, request: Request) -> Dict[str, Any]:
    """Change one role list: `add` / `remove` (what the page sends, so two tabs never drop each
    other's change), or `emails` to replace it. Admin, or a member given Notification Sending on
    Special permissions."""
    _require_grant(request, special_permissions.NOTIFICATIONS)

    def clean(values: Optional[List[str]]) -> List[str]:
        out = [str(e or "").strip().lower() for e in (values or [])]
        if len(out) > 50:
            raise HTTPException(400, "A role list holds at most 50 people.")
        for e in out:
            if len(e) > 254 or not _PORTAL_EMAIL_RE.match(e):
                raise HTTPException(400, "Enter a valid email address.")
        return out

    emails, add, remove = clean(body.emails), clean(body.add), clean(body.remove)
    role = (body.role or "").strip().lower()
    try:
        if body.emails is not None:
            saved = bell.set_role_list(role, emails)
        else:
            saved = bell.change_role_list(role, add=add, remove=remove)
    except bell.RoleListFull as exc:
        raise HTTPException(400, "A role list holds at most 50 people.") from exc
    except ValueError as exc:
        raise HTTPException(400, "Unknown role list.") from exc
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell role save failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't save the role list. Try again."}
    drafts.log_event(None, _user_email(request), "bell_role_changed",
                     {"role": body.role, "count": len(saved)})
    return {"ok": True, "role": body.role, "emails": saved}


# ── the Foreman directory (#978, decision 3 on #967) ─────────────────────────
# Who a job's Foreman is when Project Analytics flags it Over budget or Behind: the name as written on
# the calendar bar, the Foreman's email, other spellings, and whether they have a Treadwell sign-in
# (an email-only Foreman is emailed at once and has no bell row). Admin-only, to read as well as to
# change: it holds the email of people who are not staff.
FOREMAN_NAME_MAX = 80
FOREMAN_SPELLINGS_MAX = 10


class BellForemanIn(BaseModel):
    name: str = ""
    email: str = ""
    other_spellings: List[str] = []
    has_sign_in: bool = False
    replaces: str = ""              # Change: the name the form started from (a spelling fixed)


def _one_line(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


@app.get("/api/bell/foremen")
def api_bell_foremen(request: Request) -> Dict[str, Any]:
    _require_admin(request)
    try:
        return {"ok": True, "set_up": True, "foremen": notification_store.foremen()}
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell foremen read failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't load the Foreman directory."}


@app.put("/api/bell/foremen")
def api_bell_foreman_save(body: BellForemanIn, request: Request) -> Dict[str, Any]:
    """Add a Foreman, or change one: keyed on the name, matched ignoring case and spaces, so typing
    the same name in another case changes that Foreman rather than adding a second. `replaces` is
    the name Change started from, so fixing a misspelt name changes that Foreman too. A name or a
    spelling another Foreman already has is refused: each spelling belongs to one Foreman."""
    _require_admin(request)
    name = _one_line(body.name)
    if not name or len(name) > FOREMAN_NAME_MAX:
        raise HTTPException(400, "Enter the Foreman's name as it is written on the calendar.")
    email = (body.email or "").strip().lower()
    if email and (len(email) > 254 or not _PORTAL_EMAIL_RE.match(email)):
        raise HTTPException(400, "Enter a valid email address.")
    if len(body.other_spellings or []) > FOREMAN_SPELLINGS_MAX:
        raise HTTPException(400, "A Foreman has at most %d other spellings." % FOREMAN_SPELLINGS_MAX)
    spellings: List[str] = []
    seen = {pva_alerts.name_key(name)}
    for raw in body.other_spellings or []:
        one = _one_line(raw)
        if len(one) > FOREMAN_NAME_MAX:
            raise HTTPException(400, "Each other spelling is at most %d characters."
                                % FOREMAN_NAME_MAX)
        if one and pva_alerts.name_key(one) not in seen:
            seen.add(pva_alerts.name_key(one))
            spellings.append(one)
    mine = {pva_alerts.name_key(name), pva_alerts.name_key(_one_line(body.replaces))} - {""}
    try:
        listed = notification_store.foremen()
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell foreman save failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't save the Foreman. Try again."}
    same = [f["name"] for f in listed if pva_alerts.name_key(f["name"]) in mine]
    for other in (f for f in listed if f["name"] not in same):
        theirs = {pva_alerts.name_key(s) for s in [other["name"]] + other["other_spellings"]}
        for typed in [name] + spellings:
            if pva_alerts.name_key(typed) in theirs:
                raise HTTPException(400, "%s is already written for %s. Each spelling belongs to "
                                         "one Foreman." % (typed, other["name"]))
    try:
        saved = notification_store.save_foreman(
            {"name": name, "email": email, "other_spellings": spellings,
             "has_sign_in": bool(body.has_sign_in)}, replaces=same)
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell foreman save failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't save the Foreman. Try again."}
    drafts.log_event(None, _user_email(request), "bell_foreman_saved", {"count": 1})
    return {"ok": True, "foreman": saved}


@app.delete("/api/bell/foremen")
def api_bell_foreman_delete(request: Request, name: str = "") -> Dict[str, Any]:
    _require_admin(request)
    try:
        found = notification_store.delete_foreman(_one_line(name))
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell foreman delete failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't remove the Foreman. Try again."}
    if found:
        drafts.log_event(None, _user_email(request), "bell_foreman_removed", {"count": 1})
    return {"ok": True, "found": found}


@app.post("/api/bell/pva-alerts/run")
def api_bell_pva_alerts_run(request: Request) -> Dict[str, Any]:
    """The manual trigger made for testing Over budget and Behind on staging (#978), where the 7:30
    AM Daily refresh is off: the alert's comparison on the read Project Analytics already keeps (no
    Raken call), now. Admin only, and only on a server limited to fixture users (BELL_WORKER_ONLY)
    with BELL_PVA_ALERTS_ENABLED on: prod refuses it."""
    _require_admin(request)
    try:
        done = pva_alerts.run_for_test(plan_vs_actual.fetch())
    except pva_alerts.Refused as exc:
        raise HTTPException(409, str(exc)) from exc
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell pva alerts trigger failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't run the Over budget and Behind check."}
    return {"ok": True, **done}


@app.post("/api/bell/seen")
def api_bell_seen(body: BellSeenIn, request: Request) -> Dict[str, Any]:
    """Seen, up to the newest row the panel showed; or, with `card`, that one card (closing its
    Urgent pop-up, #971: it stays unread and pinned). Clears only the caller's own badge."""
    if body.card is not None:                 # `up_to` here is the Urgent row the pop-up showed
        return _bell_action(request, lambda person: notification_store.mark_card_seen(
            person, body.card, body.up_to))
    person = _bell_person(request)
    try:
        return {"ok": True, "set_up": True,
                "badge": notification_store.mark_seen(person, max(int(body.up_to or 0), 0))}
    except notification_store.NotSetUp:
        return bell.not_set_up()
    except Exception as exc:  # noqa: BLE001
        log.warning("bell seen failed: %s", type(exc).__name__)
        return {"ok": False, "error": "Couldn't update your notifications. Try again."}


@app.post("/api/bell/read")
def api_bell_read(body: BellCardIn, request: Request) -> Dict[str, Any]:
    """Mark one card, or one event on it, read for the caller."""
    return _bell_action(request, lambda person: notification_store.mark_read(
        person, card=body.card, event_id=body.event_id))


@app.post("/api/bell/dismiss")
def api_bell_dismiss(body: BellCardIn, request: Request) -> Dict[str, Any]:
    """Take a card off the caller's list until something new happens on it."""
    return _bell_action(request, lambda person: notification_store.dismiss(person, body.card or ""))


@app.post("/api/bell/handled")
def api_bell_handled(body: BellCardIn, request: Request) -> Dict[str, Any]:
    """The Handled button on a Project card holding a Customer question (#975, decision 20 on
    #967): a call answered it, so the Project's questions and their 4-office-hour escalation are
    read for everyone they went to, and no question asked before it is raised again. Only for a
    person who was given a question or its escalation on that card (`found` False otherwise, and
    nothing changes)."""
    return _bell_action(request, lambda person: bell_timers.handle(person, body.card))


class ToDropboxIn(BaseModel):
    draft_id: str
    destination: str   # "gyp" | "plans_specs" | "commercial"
    folder_owner: str | None = None   # Commercial Sales only: blank/None = category folder, else "liz"/"kyle"/"troy"/"hanz"/"rj"
    # An EXISTING project folder the estimator picked (Kyle 2026-08-19: file into
    # the folder his team already made instead of inventing a second one). When
    # set, nothing new is created. Blank/None keeps the old create-a-folder path.
    folder_path: str | None = None
    # When the server stored the copy the page asked "… — file anyway?" of (DocumentsIn has the
    # why). A draft stored again since is not filed. Absent (an older page): filed as before.
    draft_version: str | None = None


def _dropbox_project_vals(data: Dict[str, Any]) -> Dict[str, Any]:
    """The intake values step 5 names a folder from.

    A project generated through Screen 3 carries `proposal_payload.values`; older
    ones never did, and api_to_dropbox reconstructs their payload from the draft's
    top-level data instead (see the branch below). The folder picker has to read
    the name the same way or it would rank folders against a blank name for
    exactly the existing projects Kyle is trying to file."""
    pp = data.get("proposal_payload")
    if isinstance(pp, dict) and isinstance(pp.get("values"), dict) and pp["values"]:
        return pp["values"]
    return {k: v for k, v in data.items()
            if k not in ("proposal_payload", "generate_result")}


@app.get("/api/dropbox/project-folders")
def api_dropbox_project_folders(destination: str = "", folder_owner: str = "",
                                draft_id: str = "") -> Dict[str, Any]:
    """The project folders that ALREADY exist in the chosen Estimating
    destination, ranked against this project's name, so step 5 can offer Kyle's
    own folder instead of making a duplicate beside it.

    For Commercial Sales with no person chosen we descend one level into the
    `*Name` folders — that category holds no project folders of its own.

    Best-effort by design: any Dropbox trouble still returns ok:True with an
    empty list plus `error`, so the page can fall back to creating a new folder.
    Step 5 must never dead-end."""
    base_path = dropbox_client.destination_path(destination)
    if not base_path:
        return {"ok": False, "error": "Unknown destination folder.", "folders": []}
    owner_subfolder = ""
    if destination == "commercial":
        owner_subfolder = dropbox_client.commercial_owner_subfolder(folder_owner)
        if owner_subfolder:
            base_path = f"{base_path}/{owner_subfolder}"

    project_name, deadline, previous_path = "", None, None
    row = drafts.load_draft(draft_id) if draft_id else None
    if row:
        data = row.get("data") or {}
        vals = _dropbox_project_vals(data)
        project_name = vals.get("project_name") or vals.get("job_name") or ""
        deadline = vals.get("deadline")
        prev = data.get("dropbox_result")
        if isinstance(prev, dict):
            previous_path = prev.get("folder_path") or None

    out: Dict[str, Any] = {
        "ok": True,
        "base_path": base_path,
        # What the create-a-new-folder option would be called, so the UI can show
        # the two choices side by side. Same convention _simple_folder_path uses.
        "suggested_new_name": (
            dropbox_client._deadline_prefix(deadline) + " "
            + dropbox_client._sanitize_folder_name(project_name or "Untitled Project")),
        "previous_path": previous_path,
        "folders": [],
    }
    try:
        folders = dropbox_client.list_project_folders(
            base_path,
            include_owner_subfolders=(destination == "commercial" and not owner_subfolder))
        out["folders"] = dropbox_client.rank_project_folders(folders, project_name)
    except Exception as exc:  # noqa: BLE001 — never dead-end step 5
        log.warning("dropbox project-folder listing failed: %s", exc)
        out["error"] = "Couldn't read the Dropbox folders — you can still create a new one."
    return out


@app.post("/api/to-dropbox")
def api_to_dropbox(payload: ToDropboxIn, request: Request) -> Dict[str, Any]:
    """Step 5 'To Dropbox': create the project folder in the chosen Treadwell
    Estimating folder and upload the estimate .xlsx + proposal .docx + PDF.

    Regenerates the files from the saved proposal_payload (same pipeline as the
    portal PDF path) so the Dropbox copy always matches the latest estimate +
    proposal. Best-effort — never raises to the user; degrades to a message.

    THAT PROMISE USED TO BE FALSE. Kyle, 2026-09: revised an estimate, filed to
    Dropbox, and the file that landed there still quoted the ORIGINAL price — the
    correct one only showed up through Download PDF. `proposal_payload` is only
    refreshed by the Proposal step's own Continue button (see
    generate-result-is-a-stale-artefact in project memory); this route trusted it
    unconditionally whenever it existed, with no check against the live draft it
    was supposedly still describing. The publish path already has a name for
    exactly this disagreement — `_publish_digest` / `_stale_document_refusal`,
    built after a customer received $29,104 where the estimator's screen said
    $27,721 — so this route now asks the same question before trusting the
    payload, and falls back to the SAME reconstruction-from-the-live-draft path
    already used for a project with no `proposal_payload` at all. There is
    nothing for an estimator to notice or retry: the file that reaches Dropbox is
    simply built from whichever source is actually current."""
    # Resolve via the LIVE listing first (a folder added in Dropbox is filable
    # right away), falling back to the constants. Looking the key up only in
    # ESTIMATING_DESTINATIONS would reject any newly-listed folder.
    base_path = dropbox_client.destination_path(payload.destination)
    if not base_path:
        return {"ok": False, "error": "Unknown destination folder."}
    # Commercial Sales can file into a per-person sub-folder (*Liz, *Kyle, …); a
    # blank owner — and every other category — files into the category folder itself.
    owner_subfolder = ""
    if payload.destination == "commercial":
        owner_subfolder = dropbox_client.commercial_owner_subfolder(payload.folder_owner)
        if owner_subfolder:
            base_path = f"{base_path}/{owner_subfolder}"
    row = drafts.load_draft(payload.draft_id)
    if not row:
        raise HTTPException(404, "Draft not found")
    # THE COPY HE WAS ASKED ABOUT, OR NOTHING (review of dfcf589; api_draft_documents has the same).
    if _stored_since(row, payload.draft_version):
        log.warning("to-dropbox refused for draft %s: saved again after the page checked it "
                    "(checked %s, now %s)", payload.draft_id, payload.draft_version,
                    row.get("updated_at"))
        return {"ok": False, "code": "document_changed",
                "error": "Nothing was filed — this proposal was saved again after this page "
                         "checked it (from another page or computer). Press the button again to "
                         "check the copy saved now."}
    data = row.get("data") or {}
    pp = data.get("proposal_payload")
    # STALE, NOT JUST ABSENT, SENDS US TO THE SAME FALLBACK BELOW. A payload that
    # disagrees with the live draft on base bid, price or option count is exactly
    # as untrustworthy as no payload at all — reusing `_stale_document_refusal`
    # rather than re-deriving "does this disagree" a second way, since two
    # answers to the same question is how a page and a document drifted apart in
    # the first place. `_publish_digest` reads `has_document` off `pp` itself, so
    # this costs nothing extra when `pp` is already absent.
    stale = bool(pp) and _stale_document_refusal(_publish_digest(data)) is not None
    if isinstance(pp, dict) and pp.get("values") and not stale:
        gi = GenerateIn(**pp)
    else:
        if stale:
            log.warning("to-dropbox: stored proposal_payload for draft %s disagreed with the "
                       "live estimate — filing from the live draft instead", payload.draft_id)
        # Existing/older projects may not carry a stored proposal_payload (never
        # generated through Screen 3, or a prior save dropped it) -- OR the one
        # they carry is stale (see above). Either way, reconstruct the generate
        # payload from the draft's saved intake/estimate data so "To Dropbox"
        # still works and always describes what is actually on the estimate now.
        _list = lambda x: x if isinstance(x, list) else []
        _dict = lambda x: x if isinstance(x, dict) else {}
        # Same read the folder picker uses, so the name we file under and the name
        # we rank Dropbox folders against can't drift apart.
        vals = _dropbox_project_vals(data)
        if not (data.get("cell_values") or vals.get("epoxy_sf") or vals.get("polish_sf") or vals.get("sqft")
                or vals.get("gyp_soft_sf") or vals.get("gyp_hard_sf") or vals.get("gyp_corridor_sf")):
            return {"ok": False, "error": "This project has no estimate yet — open it and generate first."}
        gi = GenerateIn(
            work_type=data.get("work_type") or "epoxy",
            audience=data.get("audience") or "Direct",
            values=vals,
            cell_values=_dict(data.get("cell_values")),
            extras=_list(data.get("extras")),
            computed_bid=(data.get("computed_bid") if isinstance(data.get("computed_bid"), dict) else None),
            rooms=_list(data.get("rooms")),
            tab_copies=_list(data.get("tab_copies")),
            tab_labels=_dict(data.get("tab_labels")),
            tab_order=_list(data.get("tab_order")),
            tab_structs=_list(data.get("tab_structs")),
            lock_overrides=_dict(data.get("lock_overrides")),
        )
    # Which folder the files go into, in priority order:
    #   1. the folder the estimator picked in step 5 (Kyle's own folder);
    #   2. the folder we filed into LAST time — re-filing after the project name
    #      or the bid date was corrected used to compute a NEW name and leave the
    #      first folder behind, which is half of the duplicates Kyle is seeing.
    #      Only reused when it still sits under the destination now selected, so
    #      deliberately switching destination (or person) still files afresh.
    #   3. neither → create the folder as before.
    #
    # A folder_path of "" is NOT "neither": it is the estimator picking the
    # picker's last row, "＋ Create a new folder", and (2) must not overrule it —
    # that would file into last time's folder while the page reported "(the folder
    # you picked)", and it dead-ends the case where the recorded folder has since
    # been renamed in Dropbox (validation then fails with no way forward). So the
    # fallback applies only when the caller expressed no opinion at all: the field
    # absent, which frontend/js/dropbox.js sends only when the folder list could
    # not be read (a Dropbox outage — the one case where reuse is the safer guess).
    prev = data.get("dropbox_result")
    prev = prev if isinstance(prev, dict) else {}
    existing_path = (payload.folder_path or "").strip() or None
    # The picked folder has to sit under the destination THIS request selected.
    # Nothing on the page can produce a mismatch — changing the destination or the
    # person clears the choice and re-queries the list — so a mismatch is a stale
    # tab, and the old code let it through: the files landed in the picked folder
    # while log_event below recorded the destination the select was showing, so the
    # project history said something untrue about where a customer's paperwork went
    # (review 2026-08-20). Refused rather than logged-as-used, because the request
    # carries two contradictory intentions and no way to tell which the estimator
    # meant; a refusal files nothing anywhere, and one reload makes both agree.
    if existing_path and not existing_path.startswith(base_path.rstrip("/") + "/"):
        return {"ok": False,
                "error": "That folder isn't in the destination you picked — "
                         "reload the page and choose the folder again."}
    if not existing_path and payload.folder_path is None:
        recorded = (prev.get("folder_path") or "").strip()
        if recorded and recorded.startswith(base_path.rstrip("/") + "/"):
            existing_path = recorded
    # The paths OUR last run wrote in that same folder: those are ours to
    # overwrite, so a genuine re-file replaces them instead of piling up
    # "… (1).xlsx". Anything else in there belongs to a human.
    known_paths: tuple = ()
    if existing_path and existing_path == (prev.get("folder_path") or "").strip():
        known_paths = tuple(p for p in (prev.get("written_paths") or [])
                            if isinstance(p, str))
    try:
        # persist=False — the payload came OUT of this draft a moment ago; feeding its values back
        # in can only ever re-age it. Re-filing to Dropbox is not an edit.
        # The letter, if the project has one, is page 1 of the proposal .docx this files —
        # Kyle's Estimating folder gets the same document the customer does, which is the whole
        # reason the folder exists.
        out = _generate(gi, request, persist=False)
        xlsx_entry = _FILE_CACHE.get((out.xlsx_download_url or "").rsplit("/", 1)[-1])
        docx_entry = _FILE_CACHE.get((out.docx_download_url or "").rsplit("/", 1)[-1])
        if not xlsx_entry or not docx_entry:
            return {"ok": False, "error": "Couldn't build the files to upload — please try again."}
        pdf_bytes = docx_entry.get("_pdf")
        if pdf_bytes is None:                              # render + memoize like the portal path
            with _PDF_RENDER_SEM:
                pdf_bytes = pdf_writer.docx_to_pdf(docx_entry["content"])
            docx_entry["_pdf"] = pdf_bytes
        vals = gi.values or {}
        result = dropbox_client.upload_project_files(
            project_name=vals.get("project_name") or vals.get("job_name") or "Untitled Project",
            xlsx_bytes=xlsx_entry["content"],
            docx_bytes=docx_entry["content"],
            pdf_bytes=pdf_bytes,
            deadline=vals.get("deadline"),
            bid_date=vals.get("bid_date"),
            work_type=gi.work_type,
            audience=gi.audience,
            base_path=base_path,
            existing_folder_path=existing_path,
            known_paths=known_paths,
            # One scope of a split project: its files carry its name, so the scopes share the
            # project folder without one writing over another (dropbox_client._scoped_name).
            scope_label=drafts._scope_of(data)[1],
        )
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        log.warning("to-dropbox failed: %s", exc)
        return {"ok": False, "error": "Upload failed — please try again."}
    if result.get("configured"):
        _vals = gi.values or {}
        # Bookkeeping only, and deliberately non-fatal — same discipline as the
        # result-save below. Dropbox has ALREADY accepted the files by the time we
        # get here, so a store hiccup used to turn a filing that genuinely
        # succeeded into a 500: the estimator saw "Upload failed — try again",
        # pressed it again, and filed a second time (review 2026-08-20).
        try:
            drafts.log_event(payload.draft_id, _user_email(request), "to_dropbox",
                             {"destination": payload.destination,
                              "label": dropbox_client.DESTINATION_LABELS.get(payload.destination),
                              "folder_owner": payload.folder_owner,
                              "project_name": _vals.get("project_name") or _vals.get("job_name"),
                              "folder": result.get("folder_path"),
                              # Whose folder it went in — the audit question Kyle's
                              # duplicates raised ("did we make another one?").
                              "existing_folder": bool(result.get("existing")),
                              "folder_url": result.get("folder_url")})
        except Exception as exc:  # noqa: BLE001 — the files are already filed
            log.warning("to-dropbox: event log failed: %s", exc)
        # Persist the upload result on the draft so the To-Dropbox page shows the
        # "already filed" (green) state whenever the user comes back to it.
        try:
            cur = (drafts.load_draft(payload.draft_id) or {}).get("data") or {}
            cur["dropbox_result"] = {
                "destination": payload.destination,
                "folder_owner": payload.folder_owner,
                "folder_path": result.get("folder_path"),
                "folder_url": result.get("folder_url"),
                "xlsx_url": result.get("xlsx_url"),
                "docx_url": result.get("docx_url"),
                "pdf_url": result.get("pdf_url"),
                # Read back on the NEXT filing: `folder_path` above is reused
                # rather than recomputed, and these are the files we may
                # overwrite there (everything else in the folder is a human's).
                "existing": bool(result.get("existing")),
                "written_paths": result.get("written_paths") or [],
                "renamed": result.get("renamed") or [],
            }
            drafts.save_draft(payload.draft_id, cur, owner_email=_user_email(request))
        except Exception as exc:  # noqa: BLE001 — never block the response
            log.warning("to-dropbox: result save failed: %s", exc)
        return {"ok": True, **result}
    return {"ok": False, "error": result.get("error") or "Dropbox isn't configured."}


# ─── Identity + admin (Supabase profiles / roles) ─────────────────────
# A new staff account's first sign-in (#977, story 71, decision 16): a Normal item for the System alerts
# list. "New" is a profile made within the last day, so the accounts that already exist are never
# announced on the day this ships; the bell records it once per account (its key is the account),
# and this process asks once per account.
_FIRST_SIGN_IN_WITHIN = timedelta(days=1)
_SIGN_INS_NOTED: set = set()


def _note_first_sign_in(user_id: str, prof: Optional[Dict[str, Any]]) -> None:
    if not user_id or user_id in _SIGN_INS_NOTED or not prof:
        return
    _SIGN_INS_NOTED.add(user_id)
    try:
        # A row ensure_profile has just inserted carries no created_at at all: new. A stored row
        # is new when it was made within the last day; one with no time is not judged new.
        if "created_at" in prof:
            made = prof.get("created_at")
            when = datetime.fromisoformat(str(made).replace("Z", "+00:00")) if made else None
            if when is None or when.tzinfo is None or \
                    project_facts.now_utc() - when > _FIRST_SIGN_IN_WITHIN:
                return
        import system_alerts
        mail = str(prof.get("email") or "")
        system_alerts.note("first_sign_in", "accounts", "first_sign_in:" + str(user_id),
                           "New account signed in",
                           "%s signed in for the first time (%s)." % (
                               bell.person_name(mail), mail or "no email"))
    except Exception as exc:  # noqa: BLE001 - the sign-in is not worth the item
        log.warning("first sign-in not noted (%s)", type(exc).__name__)


@app.get("/api/me")
def api_me(request: Request) -> Dict[str, Any]:
    """Current signed-in user (drives the login indicator + Admin link).
    The DB trigger creates profiles on signup; this just reads it, with a
    safe fallback if the row isn't there yet."""
    email = _user_email(request) or ""
    prof = None
    try:
        claims = supabase_client.verify_token_claims(request.headers.get("authorization"))
        meta = claims.get("user_metadata") or {}
        name = meta.get("full_name") or meta.get("name")
        if claims.get("sub"):
            prof = profiles.ensure_profile(claims["sub"], email or claims.get("email"), name)
            _note_first_sign_in(claims["sub"], prof)
        else:
            prof = profiles.get_by_email(email)
    except Exception as exc:  # noqa: BLE001
        log.warning("api_me profile resolve failed: %s", exc)
        try:
            prof = profiles.get_by_email(email)
        except Exception:  # noqa: BLE001
            prof = None
    # `nav_denied` rides along here rather than on a route of its own: auth.js already awaits this
    # response before drawing the sidebar, so the menu it draws and the gate that refuses come out
    # of the same answer — and there is no second request for a browser to skip.
    if prof:
        role = prof.get("role", "user")
        return {"ok": True, "email": prof.get("email"), "name": prof.get("full_name"),
                "role": role, "status": prof.get("status", "active"),
                "nav_denied": _nav_denied_for(role, prof.get("email") or email),
                "nav_denied_pages": _nav_denied_pages_for(role, prof.get("email") or email),
                "nav_off": _nav_off(),
                "grants": _grants_for(role, prof.get("email") or email)}
    # Fallback (profile row not created yet) — bootstrap super admin by email.
    role = "super_admin" if email == _SUPER_ADMIN_EMAIL else "user"
    # No profile row means _require_grant refuses this caller, so /api/me promises nothing either:
    # showing a control the server would 403 is the lie this list exists to avoid.
    return {"ok": True, "email": email, "name": None, "role": role, "status": "active",
            "nav_denied": _nav_denied_for(role),
            "nav_denied_pages": _nav_denied_pages_for(role),
            "nav_off": _nav_off(),
            "grants": _grants_for(role, "") if role == "super_admin" else []}


# ─── The caller's role, resolved in ONE place ─────────────────────────
# _require_admin used to be the only role reader; _nav_gate needs the same answer on every /api/*
# request, so it was factored out rather than written twice. The SUPER_ADMIN_EMAIL fallback below is
# carried over VERBATIM: it is what gets the owner into a box where his profile row does not exist
# yet, and a second role reader that quietly forgot it would lock him out of his own tool.
#
# CACHED because the gate now asks per REQUEST rather than per admin route, which would otherwise be
# a PostgREST round trip on every call the app makes. Short TTL, and the role/status/ban/delete
# handlers clear it, so a demotion takes effect on the next request instead of up to 30s later —
# that is the direction that matters.
#
# HITS ONLY. A miss is deliberately not cached: /api/me creates the profile row moments after a
# first-ever sign-in, and a cached miss would 403 a brand-new admin for the length of the TTL.
_PROFILE_CACHE: cachetools.TTLCache = cachetools.TTLCache(maxsize=64, ttl=30)


def _profile_cache_clear() -> None:
    """Drop the cached profiles — called after every role / status / membership write."""
    _PROFILE_CACHE.clear()


def _caller_profile(request: Request) -> Optional[Dict[str, Any]]:
    """The signed-in caller's profile row, or None. Raises whatever the store raises."""
    email = _user_email(request) or ""
    cached = _PROFILE_CACHE.get(email)
    if cached is not None:
        return cached
    prof = profiles.get_by_email(email)
    if not prof and email == _SUPER_ADMIN_EMAIL:
        prof = {"id": None, "email": email, "role": "super_admin"}
    if prof:
        _PROFILE_CACHE[email] = prof
    return prof


def _granted_tabs(email: Any) -> List[str]:
    """What this person was given on the Special permissions card: tab hrefs, then any ability
    (e.g. "bank_numbers"), which is not an href, matches no denied tab and so changes nothing in
    _nav_policy_for's subtraction. [] on any store trouble."""
    try:
        return special_permissions.grants_for(email)
    except Exception as exc:  # noqa: BLE001 - a bad store grants nothing
        log.warning("special permissions unreadable for the nav policy: %s", exc)
        return []


def _nav_policy_for(role: str, email: Any = "") -> Dict[str, Any]:
    """The nav policy as it applies to ONE caller: their role's denied tabs minus the tabs they were
    granted. Shaped like nav_access.get(), so every nav_access reader takes it as its `policy`.

    Without a grant it IS nav_access.get(), so an ungranted member is judged exactly as before.
    Raises whatever the policy read raises; callers keep their own fail-open handling.
    """
    policy = nav_access.get()
    granted = _granted_tabs(email) if email else []
    if not granted:
        return policy
    key = str(role or "").strip().lower()
    return dict(policy, deny={key: [h for h in nav_access.denied_paths(role, policy)
                                    if h not in granted]})


def _nav_denied_for(role: str, email: Any = "") -> List[str]:
    """The tab hrefs `role` (and this caller, after their granted tabs) may not reach, for /api/me.

    auth.js already awaits /api/me at boot before it draws the sidebar, so riding along on that
    response costs no round trip and means the menu and the gate read ONE source. Fails open: a
    policy blip costs a menu item, never the page.
    """
    try:
        return nav_access.denied_paths(role, _nav_policy_for(role, email))
    except Exception as exc:  # noqa: BLE001
        log.warning("nav policy unreadable for /api/me: %s", exc)
        return []


def _nav_off() -> List[str]:
    """The sidebar rows a switched-off feature takes out of EVERY menu, for /api/me: the BD CRM's row
    while BD_ENABLED is off (#806, Q26).

    Its own field, NOT folded into nav_denied, because it is not a denial: nobody gets a refusal card
    for it (the server answers BD's pages and routes "not turned on" itself), it reaches admins and
    the super admin too, and the Admin page keeps drawing the BD CRM switch so the user-role box can
    be unticked before the switch goes on. auth.js leaves these rows out of the menu it draws for the
    person and out of nothing else.
    """
    return [] if bd_web.is_enabled() else ["/bd/"]


def _nav_denied_pages_for(role: str, email: Any = "") -> Dict[str, str]:
    """{page path: the denied tab href that owns it}, so auth.js can refuse the page it is ON.

    Expanded HERE rather than in the browser because one tab owns two pages — the Polish beta's step
    2 is opened from places that are not its sidebar row — and a second copy of that mapping in
    auth.js is the copy that goes stale. Fails open for the same reason as _nav_denied_for.
    """
    try:
        return nav_access.denied_page_map(role, _nav_policy_for(role, email))
    except Exception as exc:  # noqa: BLE001
        log.warning("nav policy unreadable for /api/me: %s", exc)
        return {}


def _require_admin(request: Request) -> Dict[str, Any]:
    """Resolve the caller's profile and require admin/super_admin; else 403."""
    prof = _caller_profile(request)
    if not prof or prof.get("role") not in ("admin", "super_admin"):
        raise HTTPException(403, "Admin access required.")
    return prof


def _require_grant(request: Request, key: str) -> Dict[str, Any]:
    """_require_admin, OR a member who was given `key` (one of special_permissions.KEYS: a
    nav_access.TABS href, or an ability that is not a tab such as special_permissions.BANK_NUMBERS)
    on the Admin page's Special permissions card.

    Same profile lookup and the same 403 sentence as _require_admin, so a member without the grant
    sees exactly what they saw before this existed. The grant is read by the caller's email off the
    profile (falling back to the signed-in email), never from anything the browser sends.
    """
    prof = _caller_profile(request)
    if prof and prof.get("role") in ("admin", "super_admin"):
        return prof
    email = (prof or {}).get("email") or _user_email(request) or ""
    if prof and special_permissions.has(email, key):
        return prof
    raise HTTPException(403, "Admin access required.")


def _grants_for(role: str, email: str) -> List[str]:
    """The grants for /api/me: tab hrefs followed by abilities (special_permissions.ABILITIES, which
    are not hrefs and open no page). Every grantable key for an admin, the stored grants for anyone
    else."""
    if role in ("admin", "super_admin"):
        return list(special_permissions.KEYS)
    try:
        return special_permissions.grants_for(email)
    except Exception as exc:  # noqa: BLE001 - a bad store grants nothing, and never breaks /api/me
        log.warning("special permissions unreadable for /api/me: %s", exc)
        return []


class RoleIn(BaseModel):
    role: str


class StatusIn(BaseModel):
    status: str


class EstimatorIn(BaseModel):
    is_estimator: bool = True


class BanIn(BaseModel):
    reason: str = ""


@app.get("/api/admin/users")
def api_admin_users(request: Request, search: str = "", role: str = "") -> Dict[str, Any]:
    _require_admin(request)
    return {"ok": True, "users": profiles.list_users(search=search, role=role)}


@app.get("/api/admin/stats")
def api_admin_stats(request: Request) -> Dict[str, Any]:
    _require_admin(request)
    return {"ok": True, "stats": profiles.stats()}


@app.patch("/api/admin/users/{user_id}/role")
def api_admin_set_role(user_id: str, payload: RoleIn, request: Request) -> Dict[str, Any]:
    actor = _require_admin(request)
    out = profiles.set_role(actor, user_id, payload.role)
    # Unconditional, not `if out.get("ok")`: a write that partly landed and reported a failure would
    # otherwise leave the old role cached for the whole TTL. Clearing costs one profile read.
    _profile_cache_clear()
    if out.get("ok"):
        drafts.log_event(None, actor.get("email"), "role_changed",
                         {"target": user_id, "role": payload.role})
    return out


@app.put("/api/admin/users/{user_id}/status")
def api_admin_set_status(user_id: str, payload: StatusIn, request: Request) -> Dict[str, Any]:
    actor = _require_admin(request)
    out = profiles.set_status(actor, user_id, payload.status)
    _profile_cache_clear()
    if out.get("ok"):
        drafts.log_event(None, actor.get("email"), "status_changed",
                         {"target": user_id, "status": payload.status})
    return out


@app.put("/api/admin/users/{user_id}/estimator")
def api_admin_set_estimator(user_id: str, payload: EstimatorIn, request: Request) -> Dict[str, Any]:
    """Add somebody to the estimator roster, or take them off it.

    Independent of `role`: a Treadwell employee can be a member, an admin and an estimator
    at the same time, which one role column can't express. Only affects who is ASSIGNABLE
    — it grants nothing and takes nothing away."""
    actor = _require_admin(request)
    out = profiles.set_estimator(actor, user_id, payload.is_estimator)
    if out.get("ok"):
        drafts.log_event(None, actor.get("email"),
                         "estimator_added" if payload.is_estimator else "estimator_removed",
                         {"target": user_id, "email": out.get("email")})
    return out


@app.post("/api/admin/users/{user_id}/ban")
def api_admin_ban(user_id: str, payload: BanIn, request: Request) -> Dict[str, Any]:
    actor = _require_admin(request)
    out = profiles.ban_user(actor, user_id, reason=payload.reason)
    _profile_cache_clear()
    if out.get("ok"):
        drafts.log_event(None, actor.get("email"), "banned", {"target": user_id})
    return out


@app.post("/api/admin/users/{user_id}/unban")
def api_admin_unban(user_id: str, request: Request) -> Dict[str, Any]:
    actor = _require_admin(request)
    out = profiles.unban_user(actor, user_id)
    _profile_cache_clear()
    if out.get("ok"):
        drafts.log_event(None, actor.get("email"), "unbanned", {"target": user_id})
    return out


@app.delete("/api/admin/users/{user_id}")
def api_admin_delete(user_id: str, request: Request) -> Dict[str, Any]:
    actor = _require_admin(request)
    out = profiles.delete_user(actor, user_id)
    _profile_cache_clear()
    if out.get("ok"):
        drafts.log_event(None, actor.get("email"), "deleted_user",
                         {"target": user_id, "email": out.get("email")})
    return out


@app.delete("/api/admin/projects/{project_id}")
def api_admin_delete_project(project_id: str, request: Request) -> Dict[str, Any]:
    """Admin: move a project to Trash (soft-delete, audit-logged). It can be
    restored or permanently removed from the Trash page. Files already uploaded
    to Dropbox are NOT affected — this only touches the in-app draft/state."""
    actor = _require_admin(request)
    existed = drafts.trash_draft(project_id, actor.get("email"))
    return {"ok": True, "existed": existed, "trashed": True}


# ─── Which sidebar tabs each role may reach ───────────────────────────
# The read/write half of the Admin page's role matrix. The matrix ROWS are not served from here —
# auth.js builds them by rendering the real sidebar once per role, which is what stops the ticks and
# the switches disagreeing. This endpoint serves only the stored denials plus the capability table,
# so the page can say on screen which tabs a switch really blocks and which it only hides.
class NavAccessIn(BaseModel):
    """`extra="forbid"` so a typo'd key is a 422 rather than a save that reports success while
    silently lifting every restriction in force — and so `by` can never come from the browser."""
    model_config = {"extra": "forbid"}
    deny: Dict[str, List[str]] = Field(default_factory=dict)


@app.get("/api/admin/nav-access")
def api_admin_nav_access(request: Request) -> Dict[str, Any]:
    """The stored deny list, what may never be denied, and what each tab actually owns."""
    _require_admin(request)
    return {"ok": True, **nav_access.get(),
            "roles": list(nav_access.ROLES),
            "locked_pages": list(nav_access.LOCKED),
            "locked_roles": list(nav_access.LOCKED_ROLES),
            "tabs": nav_access.capability_table()}


@app.put("/api/admin/nav-access")
def api_admin_set_nav_access(payload: NavAccessIn, request: Request) -> Dict[str, Any]:
    """Replace the deny list. Admin-only, and it will not let a caller shut their own role out.

    A failed WRITE is a 500 that changes nothing: a policy that saved into one container's memory
    and nowhere else is worse than one that refused, because nobody can tell which happened.
    """
    actor = _require_admin(request)
    locked = nav_access.locked_requested(payload.deny)
    if locked["pages"] or locked["roles"]:
        raise HTTPException(400, "These can never be restricted: %s"
                            % ", ".join(locked["pages"] + locked["roles"]))
    # EVERY self-lockout starts with somebody testing the toggle on themselves, and this app has
    # three accounts — there may be nobody else awake to undo it. Lifting a denial from your own role
    # stays allowed, because that can only give access back.
    my_role = actor.get("role") or "user"
    losing = nav_access.newly_denied(nav_access.get().get("deny"), payload.deny, my_role)
    if losing:
        raise HTTPException(400, "You can't take %s away from your own role (%s). Change it for a "
                                 "different role, or ask another admin."
                            % (", ".join(losing), my_role))
    try:
        pol = nav_access.save(payload.deny, actor.get("email") or _user_email(request) or "")
    except nav_access.NavAccessWriteError as exc:
        log.error("nav access save failed: %s", exc)
        raise HTTPException(500, "Couldn't save the tab permissions") from exc
    drafts.log_event(None, actor.get("email"), "nav_access_changed", {"deny": pol["deny"]})
    return {"ok": True, **pol,
            "roles": list(nav_access.ROLES),
            "locked_pages": list(nav_access.LOCKED),
            "locked_roles": list(nav_access.LOCKED_ROLES),
            "tabs": nav_access.capability_table()}


# ─── Special permissions: one tab for one named person ───────────────
# Hanz, 2026-10-27: "a list of names and then the checkboxes", one box per tab (the tab, plus every
# admin-only edit inside it). The grants themselves are NOT
# grantable — both routes are _require_admin — or a member given one could give themselves the rest.
class SpecialPermissionsIn(BaseModel):
    model_config = {"extra": "forbid"}
    grants: Dict[str, List[str]] = Field(default_factory=dict)


def _special_permissions_body(store: Dict[str, Any]) -> Dict[str, Any]:
    return {"ok": True, "grants_catalog": special_permissions.catalog(),
            "grants": store.get("grants") or {},
            "updated_at": store.get("updated_at"), "updated_by": store.get("updated_by")}


@app.get("/api/admin/special-permissions")
def api_admin_special_permissions(request: Request) -> Dict[str, Any]:
    """Who holds which grantable ability, plus the list of abilities the page draws as columns."""
    _require_admin(request)
    return _special_permissions_body(special_permissions.load())


@app.put("/api/admin/special-permissions")
def api_admin_set_special_permissions(payload: SpecialPermissionsIn,
                                      request: Request) -> Dict[str, Any]:
    """Replace the whole grants map. Unknown keys and blank emails are dropped, not refused."""
    actor = _require_admin(request)
    try:
        store = special_permissions.save(payload.grants,
                                         actor.get("email") or _user_email(request) or "")
    except special_permissions.SpecialPermissionsWriteError as exc:
        log.error("special permissions save failed: %s", exc)
        raise HTTPException(500, "Couldn't save the special permissions") from exc
    drafts.log_event(None, actor.get("email"), "special_permissions_changed",
                     {"grants": store["grants"]})
    return _special_permissions_body(store)


# ─── Lead inbox (Basisboard messages + OUR state) ─────────────────────
# Company-wide like the CRM board — every signed-in estimator works the same
# queue, so none of these are admin-gated. Basisboard stays READ-ONLY: the
# messages come from its API and every decision we make about them lands in our
# own `leads` table (backend/leads.py).
class LeadStatusIn(BaseModel):
    lead_status: str                    # new|qualified|passed|estimate_created|trash
    category: Optional[str] = None      # epoxy|polish|combo|gyp|other
    notes: Optional[str] = None


# Mirrors the DB check constraint. Kept here too so a bad value fails as a 400
# with a readable message instead of a PostgREST constraint error.
_LEAD_STATUSES = {"new", "qualified", "passed", "estimate_created", "trash"}


def _lead_message(message_id: str) -> Optional[Dict[str, Any]]:
    """The raw Basisboard message behind `message_id`, from the 60s-cached inbox.

    Reading it out of the cached list (rather than fetching the message again)
    keeps a drawer action off Basisboard's rate limiter and guarantees the
    handler sees exactly the row the page is showing."""
    mid = (message_id or "").strip()
    if not mid:
        return None
    for msg in (basisboard_client.get_inbox().get("messages") or []):
        if str(msg.get("id") or "") == mid:
            return msg
    return None


def _draft_exists(draft_id: str) -> bool:
    """Whether a draft id still resolves to a LIVE project. Trashed doesn't
    count: binning a bad auto-draft is the documented remedy for a misread
    email, and it has to actually free the lead to try again. A DB blip answers
    True — a duplicate project is worse than a stale link."""
    try:
        return drafts.draft_is_active(draft_id)
    except Exception:  # noqa: BLE001
        return True


def _existing_lead_draft(msg: Dict[str, Any]) -> Optional[str]:
    """The draft already created from this lead — or from any message Basisboard
    grouped with it. Bid invites arrive two and three times (the GC's platform,
    a forward, a resend); each copy is its own message id, and none of them
    should become a second project."""
    ids = [str(msg.get("id") or "")]
    ids += [str(g.get("id") or "") for g in (msg.get("groupedMessages") or [])]
    ids = [i for i in ids if i]
    states = leads.get_lead_states(ids)
    for mid in ids:                      # the lead's own draft wins over a sibling's
        did = str((states.get(mid) or {}).get("draft_id") or "")
        if did and _draft_exists(did):
            return did
    return None


def _prequalify_lead(msg: Dict[str, Any],
                     actor_email: Optional[str] = None) -> Dict[str, Any]:
    """Score one lead and store the result on its row. Raises if the AI leg
    fails — the caller decides whether that's a refunded error (the button) or a
    logged skip (the autopilot).

    Shared by `/api/leads/{id}/prequalify` and leads_worker, so a staff-pressed
    score and an autopilot score are the same computation."""
    mid = str(msg.get("id") or "")
    text = (leads.fetch_email_text(mid).get("text") or "")
    ai = _autofill_via_cli(leads.build_prompt_input(msg, text),
                           leads._PREQUAL_SYSTEM_PROMPT)
    if not isinstance(ai, dict):
        raise ValueError("Prequalify returned a non-object.")

    patch: Dict[str, Any] = {"ai": ai}
    guess = str(ai.get("work_type_guess") or "").strip().lower()
    row = leads.get_lead_states([mid]).get(mid) or {}
    # The AI's work-type guess seeds the category, but never overwrites one a
    # human already chose.
    if guess and guess != "none" and not (row.get("category") or ""):
        patch["category"] = guess
    leads.upsert_lead(mid, patch, actor_email=actor_email)
    # A "pursue" score is a Normal bell item for the Estimating head (#973), the button's and the
    # autopilot's alike. Best-effort: it never fails the score.
    bell.record_lead_pursue(msg, ai, actor_email)
    return ai


def _create_estimate_from_lead(msg: Dict[str, Any], actor_email: Optional[str] = None,
                               auto: bool = False, skip_ai_reason: str = "") -> Dict[str, Any]:
    """Turn one lead into a prefilled intake draft. Returns
    {ok, draft_id, ai_used, existing, warning}.

    THE implementation — the drawer button and the autopilot both call this, so
    "how a lead becomes a project" can never mean two different things.

    Metadata first: the scraped blob always succeeds, and the AI only ever
    overlays whitelisted keys on top of it. A dead AI costs the estimator some
    typing; it never costs them the draft."""
    mid = str(msg.get("id") or "")
    existing = _existing_lead_draft(msg)
    if existing:
        # No `ai_used` key on this path — we don't know how the first one was
        # built, and the page reads ai_used === false as "thin draft, warn me".
        return {"ok": True, "draft_id": existing, "existing": True}

    draft_id = str(uuid.uuid4())
    text = (leads.fetch_email_text(mid).get("text") or "")
    blob = leads.build_base_blob(msg, text, draft_id)
    blob["lead_auto"] = bool(auto)       # labels the drafts nobody asked for

    ai: Dict[str, Any] = {}
    ai_ran = False
    warning = skip_ai_reason
    if not skip_ai_reason:
        try:
            result = _autofill_via_cli(leads.build_prompt_input(msg, text),
                                       leads._EXTRACT_SYSTEM_PROMPT)
            if not isinstance(result, dict):
                raise ValueError("Extract returned a non-object.")
            ai, ai_ran = result, True
            blob = leads.apply_ai_overlay(blob, ai)
        except Exception as exc:  # noqa: BLE001 — the draft ships regardless
            log.warning("Lead %s: intake extract failed: %s", mid, exc)
            warning = ("Prefilled from the scraped fields only — the AI couldn't "
                       "read this email.")

    drafts.save_draft(draft_id, blob, owner_email=actor_email)
    leads.upsert_lead(mid, {"lead_status": "estimate_created", "draft_id": draft_id,
                            "extract": ai}, actor_email=actor_email)
    drafts.log_event(draft_id, actor_email,
                     "auto_created_from_lead" if auto else "created_from_lead",
                     {"lead_id": mid, "project_name": blob.get("project_name"),
                      "subject": str(msg.get("subject") or ""), "ai_used": bool(ai)})
    # `ai_ran` is not `ai_used`: the extract prompt is told to omit anything it
    # can't find, so an honest empty answer still cost a 20-30s paid call and
    # must not be refunded as a failure.
    return {"ok": True, "draft_id": draft_id, "existing": False,
            "ai_used": bool(ai), "ai_ran": ai_ran, "warning": warning or None}


# The Lead autopilot runs these two, the drawer buttons' own code. The bell's notification worker
# starts it after its office-hours Basisboard read (#973), never a request.
leads_worker.set_hooks(create_estimate=_create_estimate_from_lead, prequalify=_prequalify_lead)


@app.get("/api/leads")
def api_leads() -> Dict[str, Any]:
    """The lead inbox: live Basisboard messages LEFT-merged with our lead rows.

    Always HTTP 200. An unset key or an unreachable Basisboard comes back as
    {ok: false} with the reason, because the page renders its own empty state
    (and keeps its stale-while-revalidate list) — a 500 would blank a work queue
    over someone else's outage. It does not start the Lead autopilot: the bell's worker does,
    on its office-hours clock (#973)."""
    data = basisboard_client.get_inbox()
    if not data.get("ok"):
        return {"ok": False, "configured": bool(data.get("configured")),
                "error": data.get("error") or "Couldn't reach Basisboard.",
                "leads": [], "stats": {}}
    messages = data.get("messages") or []
    states = leads.get_lead_states([str(m.get("id")) for m in messages if m.get("id")])
    return {"ok": True, "configured": True,
            "leads": leads.merge_inbox(messages, states),
            "stats": data.get("stats") or {},
            "shown": data.get("shown"), "total": data.get("total")}


@app.get("/api/leads/{message_id}/body")
def api_lead_body(message_id: str) -> Dict[str, Any]:
    """The readable text of one lead email. Text only — a bid invite is foreign
    HTML from a platform we don't control, and it is never rendered as markup.
    The id goes into Basisboard's URL path, so it is held to _safe_id's charset first."""
    if not basisboard_client.is_message_id(message_id):
        raise HTTPException(400, "Invalid id.")
    return leads.fetch_email_text(message_id)


@app.post("/api/leads/{message_id}/status")
def api_lead_status(message_id: str, payload: LeadStatusIn,
                    request: Request) -> Dict[str, Any]:
    """Qualify / Pass / Trash a lead (and optionally set its category + notes)."""
    status = (payload.lead_status or "").strip().lower()
    if status not in _LEAD_STATUSES:
        raise HTTPException(400, "Unknown lead status.")
    patch: Dict[str, Any] = {"lead_status": status}
    if payload.category is not None:
        patch["category"] = payload.category.strip().lower()
    if payload.notes is not None:
        patch["notes"] = payload.notes
    # upsert_lead logs `lead_status_changed` itself — logging here too would
    # double every status change in History.
    row = leads.upsert_lead(message_id, patch, actor_email=_user_email(request))
    if row is None:
        return {"ok": False, "error": "Couldn't save that lead. Try again."}
    return {"ok": True, "lead": row}


@app.post("/api/leads/{message_id}/prequalify")
def api_lead_prequalify(message_id: str, request: Request,
                        force: bool = False) -> Any:
    """Score a lead for fit. The result is cached on the row forever: reopening
    the drawer re-reads it, and only `?force=1` spends another AI run."""
    row = leads.get_lead_states([message_id]).get(message_id) or {}
    cached = row.get("ai") if isinstance(row.get("ai"), dict) else {}
    if cached and not force:
        return {"ok": True, "ai": cached, "cached": True}

    msg = _lead_message(message_id)
    if msg is None:
        raise HTTPException(404, "That lead isn't in the current inbox.")

    bucket = f"prequal|{_user_email(request) or 'anon'}"
    retry = _autofill_rate_retry(bucket)
    if retry is not None:
        return _ai_rate_limited(retry, "Prequalify")
    _autofill_rate_record(bucket)       # reserve up front, refund on failure
    try:
        ai = _prequalify_lead(msg, actor_email=_user_email(request))
    except FileNotFoundError:
        _autofill_rate_refund(bucket)
        return {"ok": False, "error": "`claude` CLI not on PATH — AI scoring is off."}
    except Exception as exc:  # noqa: BLE001
        _autofill_rate_refund(bucket)
        log.warning("Prequalify %s failed: %s", message_id, exc)
        return {"ok": False, "error": "Couldn't score this lead. Please try again."}
    return {"ok": True, "ai": ai, "cached": False}


@app.post("/api/leads/{message_id}/create-estimate")
def api_lead_create_estimate(message_id: str, request: Request) -> Dict[str, Any]:
    """Create the prefilled project for a lead and hand back its draft id."""
    msg = _lead_message(message_id)
    if msg is None:
        raise HTTPException(404, "That lead isn't in the current inbox.")

    # Idempotency BEFORE anything expensive: a double-click, a second estimator,
    # or a grouped duplicate must reopen the existing draft, not spend an AI run.
    existing = _existing_lead_draft(msg)
    if existing:
        return {"ok": True, "draft_id": existing, "existing": True}

    actor = _user_email(request)
    bucket = f"leadest|{actor or 'anon'}"
    retry = _autofill_rate_retry(bucket)
    skip = ""
    if retry is None:
        _autofill_rate_record(bucket)   # reserve up front, refund if the read fails
    else:
        # A spent AI budget downgrades the prefill — it never blocks the project.
        # The estimator still lands on intake with everything Basisboard scraped,
        # which is the whole reason the blob is built metadata-first.
        skip = ("Prefilled from the scraped fields only — the AI prefill limit is "
                f"reached (max {_AUTOFILL_RATE_MAX} per "
                f"{_AUTOFILL_RATE_WINDOW // 60} min). Try again in "
                f"~{math.ceil(retry / 60)} min for a full read.")
    try:
        out = _create_estimate_from_lead(msg, actor_email=actor, skip_ai_reason=skip)
    except Exception as exc:  # noqa: BLE001 — save_draft / DB failure
        if retry is None:
            _autofill_rate_refund(bucket)
        log.warning("Create estimate from lead %s failed: %s", message_id, exc)
        return {"ok": False, "error": "Couldn't create the estimate. Please try again."}
    # Refund only when the call never happened. An empty-but-successful extract
    # still burned a 20-30s paid run; refunding it would let a thin invite be
    # retried without limit.
    if retry is None and not out.get("ai_ran"):
        _autofill_rate_refund(bucket)
    return out


# ─── Static frontend ──────────────────────────────────────────────────
# Serve the 4 HTML pages from ../frontend. Mount AFTER the API routes
# so /api/* takes precedence.
#
# Every static file is revalidated with us on EVERY request, because this tool
# iterates frequently (filename fixes, layout tweaks) and a browser sitting on a
# stale done.html would miss the fetch+Blob downloader and downloads would still
# come down with UUID names — don't make users hard-refresh every time. See
# NoCacheStaticFiles below for how that guarantee is kept without re-sending a
# file that has not changed.
# Frontend dir — handle BOTH layouts:
#   local dev:  backend/main.py + frontend/  → parent.parent/frontend
#   Docker:     /app/main.py   + /app/frontend/ → parent/frontend
_FRONTEND_CANDIDATES = [
    Path(__file__).parent.parent / "frontend",  # local dev
    Path(__file__).parent / "frontend",          # Docker (COPY frontend/ /app/frontend/)
]
FRONTEND_DIR = next(
    (p.resolve() for p in _FRONTEND_CANDIDATES if p.exists()),
    _FRONTEND_CANDIDATES[0].resolve(),
)


class NoCacheStaticFiles(StaticFiles):
    """Serve the frontend with `Cache-Control: no-cache, must-revalidate`: the browser
    asks us about EVERY file on EVERY request, and only re-downloads the ones that
    actually changed.

    THE GUARANTEE THIS CLASS EXISTS FOR IS UNCHANGED. It was written because a browser
    sitting on a stale done.html missed the fetch+Blob downloader and proposals came
    down named after their UUID. The tool still ships several times a day, so a
    deployed file has to reach the estimator on their next page load — not on their
    next hard refresh. That is still exactly what happens here.

    WHY `no-cache` IS NOT `no-store`, AND WHY THE NAME IS MISLEADING. `no-cache` does
    not mean "do not cache"; it means "you may store this, but you MUST ask the origin
    before you reuse it, every single time". So the freshness rule above holds
    unchanged: the browser still comes to us for done.html on every load, and if the
    file moved it gets the new body. The only thing that changes is our answer when it
    did NOT move — `304 Not Modified` with no body, instead of the whole file again.
    `no-store` forbade the storing, so there was never a copy to validate against and
    every reply had to be a full 200. That cost the boot chain shared by all ~23 pages
    (/js/icons.js, /auth.js, /shared.js, /styles.css — 211 KB raw, ~69 KB gzipped) a
    complete re-transfer on every one of the four wizard steps.

    THE VALIDATOR IS WHAT MAKES IT SAFE, so be explicit about it. Starlette's
    FileResponse sets `ETag: md5(st_mtime-st_size)` from the file on disk. A deploy is
    `git pull` + `docker compose up -d --build`; git rewrites the mtime of every file
    it changes and Docker's COPY carries that mtime into the image. A changed file
    therefore gets a new ETag, `is_not_modified()` says no, and the browser is sent a
    200 with the new bytes on its very next request. Staleness would need a changed
    file whose mtime AND size both survived the deploy unchanged, which the pull
    itself rules out.

    `is_not_modified` is deliberately NOT overridden here any more. The override this
    replaced returned False unconditionally, which killed the 304 at its source: the
    browser dutifully sent `If-None-Match`, and we ignored it and shipped the full
    body regardless. Re-adding it would silently undo this whole change while every
    header below still read correctly — which is why
    tests/test_static_asset_caching.py asserts the 304 and not just the header.

    `must-revalidate` stays, and it is not the redundancy it looks like next to
    `no-cache`: `no-cache` governs the ordinary path, `must-revalidate` additionally
    forbids falling back to the stored copy when the revalidation itself FAILS —
    offline, or a 5xx from us mid-deploy. Serving a stale page when we are unreachable
    is precisely the failure this class was written for, so it keeps its braces.

    `Pragma: no-cache` and `Expires: 0` are gone. Neither says anything to a cache that
    understands `Cache-Control`: `Expires` is ignored whenever `Cache-Control` is
    present, and `Pragma` has no defined meaning in a RESPONSE at all (RFC 9111 makes
    it a request directive). The only listener left for them is an HTTP/1.0-era cache,
    and to that cache `Expires: 0` reads "never reuse this" — making it the one header
    whose sole remaining effect could be to defeat the conditional GET this change is
    for. They were belt-and-braces for `no-store`; under `no-cache` they are two
    headers on every asset response that can only subtract.
    """

    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        return resp


# The static mount, held on a module global so `_root` can serve a page THROUGH it
# rather than beside it. Assigned at the bottom of this file, read at request time.
#
# `_root` could just FileResponse the file, and that is what the ?new branch does — but
# FileResponse alone answers every conditional GET with the whole body: Starlette puts the
# ETag on the response and leaves the If-None-Match comparison to StaticFiles. Going
# through the mount gets that comparison, and NoCacheStaticFiles' Cache-Control with it,
# so the bare domain answers exactly as /portal.html does instead of nearly.
_frontend_files: Optional[StaticFiles] = None


@app.get("/", include_in_schema=False)
async def _root(request: Request) -> Response:
    """Home is Active Projects. The intake ("New Project") screen is served only when a
    project is explicitly being created (?new) or edited (?edit) — so hitting the bare
    domain, or an old ?d=… link left in browser history, lands on a board instead of a
    blank intake form. Must be declared BEFORE the "/" static mount so it wins for the
    exact root path (the mount still serves /index.html and every other asset).

    Hanz, 2026-08-12: "tHE DEFAULT page when I go in to propsals.wetreadwel should be the
    Active projects CRM not he databgase." It used to be /projects.html, which was right
    while the Proposals Database was the only place to start a bid; that stopped being true
    when the board grew a + New button. `auth.js`'s HOME_PAGE — where signing in lands —
    moved in the same commit, because two places deciding one landing page is how they end
    up disagreeing.

    THE ?new / ?edit BRANCH IS LOAD-BEARING and must stay above everything else. Both the
    Database and the board's + New button navigate to `/?new=1`; serving the board for that
    would bounce somebody straight back to a board instead of the intake form, and there
    would be no way to start a proposal at all.

    IT SERVES THE BOARD'S BYTES; IT USED TO 307 TO /portal.html. The redirect was a round
    trip that bought nothing and could never be cached — a 307 with no Cache-Control is
    revalidated every single time — so every visit to the bare domain, which is how staff
    open this app, paid a full request before the first byte of the page moved. Now the
    board comes back on the first request.

    THE PATHNAME IS THE TRAP, and the page closes it, not this function. `auth.js`
    reads `location.pathname` three times: HOME_PAGE comparisons, the DENIED_PAGES
    permission lookup, and the sidebar's active-row test in navItem(), which is an
    full-path match against "/portal.html". After a 307 the browser's pathname WAS
    "/portal.html"; served here it would be "/", and the Active Projects row would quietly
    stop being highlighted while nothing looked broken enough to investigate.
    frontend/js/root-path.js rewrites the address bar, and portal.html loads it ahead of
    auth.js, so every one of those reads sees exactly the string it saw before. Its header
    explains the rest: why the query string is deliberately dropped (the 307 dropped it too,
    and shared.js would otherwise adopt a stale `?d=`), and why it is a separate file that
    only this page loads rather than an inline tag or a line in auth.js.
    """
    q = request.query_params
    if "new" in q or "edit" in q:
        return FileResponse(
            str(FRONTEND_DIR / "index.html"),
            headers={"Cache-Control": "no-store, must-revalidate, max-age=0"},
        )
    if _frontend_files is None:                 # no frontend dir (API-only deployment)
        raise HTTPException(404, "Frontend not available")
    return await _frontend_files.get_response("portal.html", request.scope)


# GET and HEAD, because the static mount answers both for /portal.html and a bare @app.get does not
# register HEAD: a HEAD here would otherwise fall through to the mount, which has no such file, and
# 404 an address that works.
@app.api_route(pipelines.BOARD_PAGE[pipelines.GC], methods=["GET", "HEAD"], include_in_schema=False)
async def _gc_board(request: Request) -> Response:
    """The General Contractor board: portal.html, built for the GC pipeline.

    Hanz, 2026-09-29: "we add a new pipeline named 'General Contractor' as a new sidebar ... it
    will have the same steps but just on a different webpage." Same steps means the same page, so
    this serves portal.html's own bytes with the four strings pipelines.board_page swaps — the
    heading, the tab title, the sub-line, and `data-pipeline`, which is what portal.js reads to
    draw GC projects only. There is no second copy of the board to fall out of step; see the note
    in pipelines.py for why the swap happens here rather than in the browser.

    Declared BEFORE the static mount, the same as `_root`, so it wins for this one path.

    Same caching contract as every other page (NoCacheStaticFiles): `no-cache, must-revalidate`,
    and an ETag so an unchanged page answers 304 with no body. The ETag is taken over the bytes
    actually sent, so an edit to portal.html changes it exactly as it changes the Direct page's.

    A portal.html that no longer carries one of the swapped strings raises (BoardPageError) and
    this answers 500. Deliberately: serving the Direct page's bytes here would put every Direct
    project under a "General Contractor" address with nothing on screen to say so.
    """
    if _frontend_files is None:                 # no frontend dir (API-only deployment)
        raise HTTPException(404, "Frontend not available")
    # read_bytes, not read_text: text mode would turn a CRLF checkout into LF on the way through,
    # and this page should be byte for byte what portal.html is, apart from the four swaps.
    html = (FRONTEND_DIR / "portal.html").read_bytes().decode("utf-8")
    body = pipelines.board_page(html, pipelines.GC).encode("utf-8")
    etag = '"%s"' % hashlib.md5(body, usedforsecurity=False).hexdigest()
    headers = {"Cache-Control": "no-cache, must-revalidate", "ETag": etag}
    sent = [t.strip() for t in (request.headers.get("if-none-match") or "").split(",")]
    if etag in sent or "*" in sent:
        return Response(status_code=304, headers=headers)
    return Response(content=body, media_type="text/html; charset=utf-8", headers=headers)


# ─── The BD CRM's API (#806) ──────────────────────────────────────────
# One router, every route under /api/bd/, included AFTER every route of the tool's own so BD's
# catch-all 404 (its last route) can never shadow one. BD's error envelope is applied by that
# router's route class, never registered on the app. BD_ENABLED off: every /api/bd/ path answers
# 503 "not turned on" before touching BD's database. See backend/bd/api.py.
app.include_router(bd_api.router)

# The Gmail button on a Project's Follow-up tab (#956): the person's own Gmail connection, shared with
# the BD CRM, under /api/gmail (outside /api/bd/, so the BD switch and BD roles play no part; the
# tool's sign-in is the door). See backend/project_gmail.py.
app.include_router(project_gmail.router)
# Write email (#957) reads the Customer's portal link and writes the history line through the same
# transport as the follow-up proxies, looked up at call time so a test's stand-in for it is the one used.
project_gmail.set_portal(lambda path, method="GET", body=None: _portal_call(path, method, body))


def _board_row_for(proposal_id: str) -> Optional[Dict[str, Any]]:
    """The board's row for one Proposal, built exactly as the two boards build theirs (the Bid and the
    sent date a card shows), or None when the boards don't have it. AI draft email (#958) reads it."""
    for row in api_portal_pipeline().get("proposals") or []:
        if row.get("proposal_id") == proposal_id:
            return row
    return None


# AI draft email (#958). Claude runs through the one no-tools runner above (`--tools ""`, no MCP servers,
# a scrubbed environment, the facts on stdin), with the reply kept out of the log: it is an email to a
# Customer, written from their own messages. Both looked up at call time, so a test's stand-in for the
# portal or for subprocess.run is the one used.
project_gmail.set_board(lambda proposal_id: _board_row_for(proposal_id))
project_gmail.set_cli(lambda user_input, system_prompt: _autofill_via_cli(
    user_input, system_prompt, timeout=project_gmail.AI_TIMEOUT_S, log_reply=False))


# ─── The BD CRM's pages (#806) ────────────────────────────────────────
# Everything under /bd/ is BD's: its pages, its scripts (bd/js/) and its one stylesheet. With
# BD_ENABLED off, every one of those addresses answers the plain "not turned on" page (503, never
# stored) before a byte of BD is sent. On, it is served THROUGH the static mount, exactly as every other
# page is (no-cache with an ETag and its 304, /bd going to /bd/, the mount's 404). Declared before the
# mount, like `_root`, so it wins for these paths. The switch is read on every request.
@app.api_route("/bd", methods=["GET", "HEAD"], include_in_schema=False)
@app.api_route("/bd/{rest:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def _bd_pages(request: Request, rest: str = "") -> Response:
    if not bd_web.is_enabled():
        return bd_web.not_turned_on_page()
    if _frontend_files is None:                 # no frontend dir (API-only deployment)
        raise HTTPException(404, "Frontend not available")
    return await _frontend_files.get_response("bd/" + rest if rest else "bd", request.scope)


if FRONTEND_DIR.exists():
    _frontend_files = NoCacheStaticFiles(directory=str(FRONTEND_DIR), html=True)
    app.mount("/", _frontend_files, name="frontend")
else:
    log.warning("Frontend dir not found at %s", FRONTEND_DIR)
