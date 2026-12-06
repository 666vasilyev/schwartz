"""Отправка писем по SMTP (стандартная smtplib в потоке — отдельных зависимостей нет)."""
from __future__ import annotations

import asyncio
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from app.core.config import get_settings


class MailNotConfiguredError(RuntimeError):
    """SMTP не настроен (пустой SMTP_HOST)."""


class MailSendError(RuntimeError):
    """Сервер отверг письмо или не удалось соединиться."""


def sender_address() -> str:
    s = get_settings()
    return (s.smtp_from or s.smtp_user).strip()


def is_configured() -> bool:
    return bool(get_settings().smtp_host.strip() and sender_address())


def _send_sync(message: EmailMessage) -> None:
    s = get_settings()
    try:
        if s.smtp_use_ssl:
            client: smtplib.SMTP = smtplib.SMTP_SSL(
                s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds, context=ssl.create_default_context()
            )
        else:
            client = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds)
        with client:
            if not s.smtp_use_ssl and s.smtp_starttls:
                client.starttls(context=ssl.create_default_context())
            if s.smtp_user:
                client.login(s.smtp_user, s.smtp_password)
            client.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        raise MailSendError(f"{type(exc).__name__}: {exc}") from exc


async def send_mail(*, to: str, subject: str, body: str) -> None:
    """Отправляет текстовое письмо. Бросает MailNotConfiguredError / MailSendError."""
    if not is_configured():
        raise MailNotConfiguredError("SMTP не настроен: задайте SMTP_HOST и SMTP_FROM (или SMTP_USER)")
    message = EmailMessage()
    message["From"] = sender_address()
    message["To"] = to
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False)
    message["Message-ID"] = make_msgid()
    message.set_content(body)
    # smtplib синхронный — в поток, чтобы не блокировать event loop
    await asyncio.to_thread(_send_sync, message)
