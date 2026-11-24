"""Send plain-text e-mail with the CAIRN_SMTP_* settings (password reset)."""

from __future__ import annotations

import smtplib
from email.message import EmailMessage

from cairn.config import Settings, get_settings


def send_email(to: str, subject: str, text: str, settings: Settings | None = None) -> None:
    """Send one plain-text e-mail with the CAIRN_SMTP_* settings."""
    s = settings or get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from or s.smtp_user or "cairn@localhost"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
        if s.smtp_tls:
            smtp.starttls()
        if s.smtp_user:
            smtp.login(s.smtp_user, s.smtp_password)
        smtp.send_message(msg)
