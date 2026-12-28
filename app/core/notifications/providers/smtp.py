"""SMTP email provider (stdlib smtplib — no extra dependency).

Any SMTP relay works; the deployed target is Zoho ZeptoMail (smtp.zeptomail.com,
587 STARTTLS or 465 implicit TLS, username 'emailapikey'). TLS is always on and
the server certificate is always verified: there is no plaintext mode.
"""
from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from app.core.config import get_settings
from app.core.notifications.providers.base import EmailProvider

_IMPLICIT_TLS_PORT = 465


class EmailSendError(Exception):
    """Send failure, safe to log and store: never carries the recipient's
    address, the server's free text, or credentials."""


class SMTPEmailProvider(EmailProvider):
    name = "smtp"
    delivers = True

    async def send(
        self, *, to: str, subject: str, text: str, html: str | None
    ) -> str | None:
        # smtplib blocks; keep it off the event loop.
        return await asyncio.to_thread(self._send, to, subject, text, html)

    def _send(self, to: str, subject: str, text: str, html: str | None) -> str:
        settings = get_settings()
        message = EmailMessage()
        message["From"] = settings.email_from
        message["To"] = to
        message["Subject"] = " ".join(subject.split())  # headers must be one line
        message["Date"] = formatdate()
        message["Message-ID"] = make_msgid(domain=settings.email_from.rpartition("@")[2])
        message["Auto-Submitted"] = "auto-generated"
        message.set_content(text)
        if html:
            message.add_alternative(html, subtype="html")

        context = ssl.create_default_context()  # verifies certificate + hostname
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        host, port, timeout = (
            settings.smtp_host, settings.smtp_port, settings.smtp_timeout_seconds
        )
        try:
            if port == _IMPLICIT_TLS_PORT:
                client: smtplib.SMTP = smtplib.SMTP_SSL(
                    host, port, timeout=timeout, context=context
                )
            else:
                client = smtplib.SMTP(host, port, timeout=timeout)
            with client:
                if port != _IMPLICIT_TLS_PORT:
                    client.starttls(context=context)  # raises if not offered
                client.login(
                    settings.smtp_username, settings.smtp_password.get_secret_value()
                )
                client.send_message(
                    message, from_addr=settings.email_from, to_addrs=[to]
                )
        except (smtplib.SMTPException, OSError) as exc:
            code = getattr(exc, "smtp_code", None)
            detail = f" (code {code})" if code is not None else ""
            # `from None`: the original can quote the recipient's address.
            raise EmailSendError(f"smtp {type(exc).__name__}{detail}") from None
        return str(message["Message-ID"])
