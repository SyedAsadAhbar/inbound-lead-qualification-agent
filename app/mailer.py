"""Outreach email over SMTP (Gmail: smtp.gmail.com or Hostinger: smtp.hostinger.com, port 465 SSL)."""
from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from urllib.parse import urlencode

from .config import Settings


def booking_link(settings: Settings, name: str, email: str) -> str:
    if not settings.calcom_booking_url:
        return ""
    sep = "&" if "?" in settings.calcom_booking_url else "?"
    # Cal.com pre-fills the booking form from these query params.
    return settings.calcom_booking_url + sep + urlencode({"name": name, "email": email})


def compose_body(settings: Settings, draft: str, name: str, email: str) -> str:
    link = booking_link(settings, name, email)
    parts = [draft.strip()]
    if link:
        parts.append(f"You can pick a time that suits you here:\n{link}")
    parts.append(settings.email_signature.replace("\\n", "\n"))
    return "\n\n".join(parts)


def _send_sync(settings: Settings, to: str, subject: str, body: str, bcc: str | None = None) -> None:
    msg = EmailMessage()
    msg["From"] = formataddr((settings.email_from_name, settings.email_from_address))
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain=settings.email_from_address.split("@")[-1])
    if settings.email_reply_to:
        msg["Reply-To"] = settings.email_reply_to
    msg.set_content(body)
    recipients = [to] + ([bcc] if bcc else [])

    with smtp_connection(settings) as s:
        s.send_message(msg, to_addrs=recipients)


def smtp_connection(settings: Settings) -> smtplib.SMTP:
    """Logged-in SMTP connection (use as a context manager)."""
    # Gmail app passwords are shown as "abcd efgh ijkl mnop"; the spaces are not part of it.
    password = settings.smtp_password.replace(" ", "") if "gmail" in settings.smtp_host \
        else settings.smtp_password
    ctx = ssl.create_default_context()
    if settings.smtp_port == 465:
        s = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=ctx, timeout=30)
    else:
        s = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
        s.starttls(context=ctx)
    s.login(settings.smtp_username, password)
    return s


async def send_email(settings: Settings, to: str, subject: str, body: str, bcc: str | None = None) -> None:
    await asyncio.to_thread(_send_sync, settings, to, subject, body, bcc)
