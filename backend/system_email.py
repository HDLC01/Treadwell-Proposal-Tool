"""The tool's own minimal email path, for System alerts to the admin only (#977, decision 22 on #967).

Every other staff email the Bell asks for goes through the portal's staff alert endpoint, which owns
the Resend key and the From address. A System alert cannot: "Can't reach the portal", "the portal's
follow-up worker stopped" and "team emails failed" would have to travel through the thing that is
down. So this module sends one plain-text email straight to Resend's API with its OWN sending key,
and nothing else ever uses it. When Resend itself is down, the admin sees only the Bell card.

WHO CALLS IT: bell_email.send_due, for the rows of a "system" rule (notification_routing), on the
notification worker's tick: due at once, day or night (no Quiet hours), whether or not the portal
answers.

THE SWITCHES:
  SYSTEM_ALERT_RESEND_KEY   the sending key, its own (not the portal's). Unset: nothing is sent and
                            the rows wait, retried every 15 minutes (bell_email.RETRY) and dropped
                            12 hours late, like any Urgent email.
  SYSTEM_ALERT_FROM         the From address, on a domain the key may send from
                            (e.g. "Treadwell alerts <alerts@notify.wetreadwell.com>"). Unset:
                            nothing is sent, as with no key.
  BELL_SYSTEM_EMAIL_ENABLED on | off (default ON; staging's compose keeps it OFF unless the box's
                            .env switches it on, and even then only BELL_WORKER_ONLY's fixture
                            users are emailed: bell_email applies BELL_URGENT_EMAIL_NEEDS_ONLY)
  TOOL_PUBLIC_URL           the tool's address for the email's link (default prod's; staging's
                            compose sets staging's)

A key or From address left unset is logged once per process, so a forgotten setting is seen.

The body is plain text (no HTML, so nothing in a card's words can become markup), with a link to
the tool's Admin page. Logs carry fixed text and the status code, never an address, a subject or a
response body.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Callable, Dict, Optional

log = logging.getLogger("treadwell.system_email")

RESEND_URL = "https://api.resend.com/emails"
TIMEOUT_S = 10
TOOL_URL_DEFAULT = "https://proposals.wetreadwell.com"
_TOLD: Dict[str, bool] = {"unset": False}


def _on(name: str, default: str) -> bool:
    return (os.environ.get(name) or default).strip().lower() not in ("off", "0", "false", "no", "")


def enabled() -> bool:
    """BELL_SYSTEM_EMAIL_ENABLED: ON unless switched off."""
    return _on("BELL_SYSTEM_EMAIL_ENABLED", "on")


def _key() -> str:
    return (os.environ.get("SYSTEM_ALERT_RESEND_KEY") or "").strip()


def _from() -> str:
    return (os.environ.get("SYSTEM_ALERT_FROM") or "").strip()


def configured() -> bool:
    """Is there a key and a From address to send with?"""
    return bool(_key() and _from())


def _tool_url() -> str:
    return (os.environ.get("TOOL_PUBLIC_URL") or TOOL_URL_DEFAULT).strip().rstrip("/")


def _post(payload: Dict[str, Any]) -> int:
    """POST one email to Resend; answers the status code (tests replace this)."""
    import httpx
    resp = httpx.post(RESEND_URL, json=payload, timeout=TIMEOUT_S,
                      headers={"Authorization": "Bearer " + _key()})
    return int(resp.status_code)


def body_text(title: str, body: str, link: str) -> str:
    """The email's words: what happened, then where to look. Plain text."""
    lines = [str(title or "System alert").strip()]
    if str(body or "").strip():
        lines += ["", str(body).strip()]
    path = str(link or "").strip()
    if path.startswith("/") and not path.startswith("//"):
        lines += ["", "Open it in the proposal tool: " + _tool_url() + path]
    lines += ["", "This is a system alert from the proposal tool. It goes to the System alerts "
              "list only, day or night."]
    return "\n".join(lines)


def send(to: str, title: str, body: str = "", link: str = "", *,
         post: Optional[Callable[[Dict[str, Any]], int]] = None) -> bool:
    """Email one person one System alert. Answers whether Resend took it. Never raises."""
    addr = str(to or "").strip().lower()
    if not addr or "@" not in addr:
        return False
    if not configured():
        if not _TOLD["unset"]:
            _TOLD["unset"] = True
            log.warning("system alert email not sent: SYSTEM_ALERT_RESEND_KEY or SYSTEM_ALERT_FROM "
                        "is not set on this server")
        return False
    subject = "System alert: " + " ".join(str(title or "").replace("\r", " ").replace(
        "\n", " ").split())[:150]
    payload = {"from": _from(), "to": [addr], "subject": subject,
               "text": body_text(title, body, link)}
    try:
        code = (post or _post)(payload)
    except Exception as exc:  # noqa: BLE001 - tried again on a later tick
        log.warning("system alert email not sent (%s)", type(exc).__name__)
        return False
    if 200 <= code < 300:
        return True
    log.warning("system alert email refused (status %s)", code)
    return False
