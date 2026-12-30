import asyncio
import logging
import smtplib
from email.message import EmailMessage

from ..config import get_settings

log = logging.getLogger("anshapi.mail")
outbox: list[tuple[str, str, str]] = []  # filled only when ENV=test


def _send(to: str, subject: str, body: str) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.mail_from, to, subject
    msg.set_content(body)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=15) as smtp:
        smtp.starttls()
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)


async def send(to: str, subject: str, body: str) -> None:
    s = get_settings()
    if s.env == "test":
        outbox.append((to, subject, body))
    elif not s.smtp_host:
        log.warning("DEV MAIL to %s: %s | %s", to, subject, body)
    else:
        try:
            await asyncio.to_thread(_send, to, subject, body)
        except Exception:
            log.exception("Email delivery failed")
