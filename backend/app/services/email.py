"""Email delivery abstraction. Without SMTP configured, messages are logged (development) and kept in
an in-memory outbox (used by tests)."""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.core.config import get_settings

log = logging.getLogger("documind.email")
OUTBOX: list[dict] = []


def send_email(to: str, subject: str, body: str) -> None:
    s = get_settings()
    OUTBOX.append({"to": to, "subject": subject, "body": body})
    del OUTBOX[:-50]
    if not s.smtp_host:
        log.info("email_not_sent_smtp_unconfigured", extra={"to": to, "subject": subject, "body": body})
        return
    msg = EmailMessage()
    msg["From"] = s.email_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
            smtp.starttls()
            if s.smtp_user and s.smtp_password:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError):
        log.exception("email_send_failed", extra={"to": to})
