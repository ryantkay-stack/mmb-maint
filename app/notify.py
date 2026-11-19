"""Email to requesters.

Set these environment variables to send real email:
    MMB_SMTP_HOST, MMB_SMTP_PORT (default 587), MMB_SMTP_USER, MMB_SMTP_PASSWORD,
    MMB_SMTP_FROM (for example "Maj Management <maintenance@example.com>")

Without MMB_SMTP_HOST, each email is saved as a .eml file in the outbox folder
(MMB_OUTBOX, default ./outbox), so the flow can be tested without a mail server.
A failed send is logged and recorded on the request; it never blocks the decision.
"""
import datetime as dt
import logging
import os
import re
import smtplib
from email.message import EmailMessage
from pathlib import Path

log = logging.getLogger("mmb.notify")


def _outbox() -> Path:
    folder = Path(os.environ.get("MMB_OUTBOX") or Path(__file__).resolve().parent.parent / "outbox")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def send_email(to: str, subject: str, body: str) -> str:
    """Sends one email and returns a short status for the record."""
    host = os.environ.get("MMB_SMTP_HOST")
    msg = EmailMessage()
    msg["To"] = to
    msg["From"] = os.environ.get("MMB_SMTP_FROM", "Maj Management <noreply@localhost>")
    msg["Subject"] = subject
    msg.set_content(body)
    if not host:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        safe_to = re.sub(r"[^A-Za-z0-9]+", "_", to)
        (_outbox() / f"{stamp}-{safe_to}.eml").write_bytes(msg.as_bytes())
        return "saved to outbox (email not configured)"
    try:
        port = int(os.environ.get("MMB_SMTP_PORT", "587"))
        with smtplib.SMTP(host, port, timeout=20) as smtp:
            smtp.starttls()
            user = os.environ.get("MMB_SMTP_USER")
            if user:
                smtp.login(user, os.environ.get("MMB_SMTP_PASSWORD", ""))
            smtp.send_message(msg)
        return "sent"
    except Exception:
        log.exception("Email to %s failed", to)
        return "failed (see the app log)"


def received(req) -> tuple[str, str]:
    return (f"We received your request {req.number}",
            f"Hello {req.requester_name},\n\n"
            f"Thank you. We received your request about \"{req.title}\" and will review it shortly. "
            f"You'll get another email when we schedule the work or if we need more information.\n\n"
            f"Request number: {req.number}\n\n"
            f"Maj Management")


def accepted(req, wo) -> tuple[str, str]:
    return (f"Your request {req.number} is being worked on",
            f"Hello {req.requester_name},\n\n"
            f"Good news: your request about \"{req.title}\" is being worked on.\n\n"
            f"Work order: {wo.number}\n"
            f"Priority: {wo.priority}\n\n"
            f"If we need anything else, we'll contact you at this address.\n\n"
            f"Maj Management")


def rejected(req) -> tuple[str, str]:
    return (f"About your request {req.number}",
            f"Hello {req.requester_name},\n\n"
            f"We reviewed your request about \"{req.title}\" and are unable to act on it.\n\n"
            f"Reason: {req.reject_reason}\n\n"
            f"If the problem is still there, please submit a new request with more detail.\n\n"
            f"Maj Management")


def emergency_alert(req) -> str:
    """Tells the on-call person about an emergency request right away.

    Set MMB_ONCALL_EMAIL to the on-call inbox. Set MMB_ONCALL_TEXT_GATEWAY to the carrier's
    email-to-text address (for example 5551234567@vtext.com) to also send a text. Contact
    numbers are kept in the environment, never shown in the app.
    """
    targets = [t for t in (os.environ.get("MMB_ONCALL_EMAIL"), os.environ.get("MMB_ONCALL_TEXT_GATEWAY")) if t]
    if not targets:
        return "On-call not set up (MMB_ONCALL_EMAIL is empty); no alert sent"
    where = req.location.name if getattr(req, "location", None) else None
    subject = f"EMERGENCY {req.number}: {req.title}"[:200]
    body = (
        f"Emergency request {req.number} was submitted.\n\n"
        f"Problem: {req.title}\n"
        f"Where: {req.unit.unit_number if req.unit else ''}{' · ' + where if where else ''}"
        f"{' · ' + req.area if req.area else ''}\n"
        f"Requester: {req.requester_name} ({req.requester_email}"
        f"{', ' + req.requester_phone if req.requester_phone else ''})\n\n"
        f"Details: {req.description}\n\n"
        f"Open the requests queue in Maj Management CMMS. Emergency requests are listed first.\n"
    )
    return "; ".join(f"{'text' if 'vtext' in t or 'txt' in t else 'email'} to on-call: {send_email(t, subject, body)}"
                     for t in targets)
