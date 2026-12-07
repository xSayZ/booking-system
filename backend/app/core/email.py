"""Rendering and sending email. Called only by the Celery worker (app.workers, ADR 0004).

No path here logs or raises anything that names the recipient, subject or body: they hold
personal data and magic-link tokens. SMTP errors are re-raised as `EmailDeliveryError`,
whose message is the error class (and SMTP reply code) only, with the original exception
detached: server replies often echo the address ("550 <anna@...>: no such user").
"""

import logging
import os
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import aiosmtplib
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.config import get_settings

logger = logging.getLogger(__name__)

template_env = Environment(
    autoescape=select_autoescape(["html"]),
    loader=FileSystemLoader(os.path.join(os.path.dirname(__file__), "../templates")),
)


class EmailDeliveryError(Exception):
    """Sending failed (SMTP down, TLS refused, rejected). Safe to log: no personal data.
    The worker retries tasks that raise it, with backoff."""


def _delivery_error(exc: BaseException) -> EmailDeliveryError:
    code = getattr(exc, "code", None)
    detail = f" (SMTP {code})" if isinstance(code, int) else ""
    return EmailDeliveryError(f"email not sent: {type(exc).__name__}{detail}")


async def send_email(to: str, subject: str, html: str) -> None:
    settings = get_settings()
    if not settings.smtp_host:
        # Only reachable in development or with ALLOW_NO_SMTP (production refuses to start
        # otherwise). In dev, compose points SMTP_HOST at Mailhog (localhost:8025).
        logger.warning("SMTP_HOST is not set: email not sent")
        return

    message = MIMEMultipart("alternative")
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.attach(MIMEText(html, "html"))

    error: EmailDeliveryError | None = None
    try:
        await aiosmtplib.send(
            message,
            hostname=settings.smtp_host,
            port=settings.smtp_port,
            # No credentials = no AUTH (e.g. Mailhog, or a relay that trusts the network).
            username=settings.smtp_user or None,
            password=settings.smtp_pass or None,
            # Implicit TLS (port 465) or STARTTLS, never both.
            use_tls=settings.smtp_use_tls,
            start_tls=settings.smtp_starttls and not settings.smtp_use_tls,
        )
    except (aiosmtplib.SMTPException, OSError, ssl.SSLError, TimeoutError) as exc:
        error = _delivery_error(exc)
    if error is not None:
        # Raised outside the `except`, so neither __cause__ nor __context__ refers to the
        # original (whose text may name the recipient): no traceback or error tracker sees it.
        raise error


async def send_magic_link(to: str, token: str, base_url: str) -> None:
    """`base_url` is the tenant's own origin, so the link is redeemed on the same tenant."""
    url = f"{base_url}/auth/callback?token={token}"
    template = template_env.get_template("magic_link.html")
    html = template.render(url=url)
    await send_email(to=to, subject="Din inloggningslänk", html=html)


async def send_booking_confirmation(to: str, booking: dict) -> None:
    template = template_env.get_template("booking_confirmation.html")
    html = template.render(booking=booking)
    await send_email(
        to=to,
        subject=f"Bokning bekräftad — {booking['title'] or booking['entity_name']}",
        html=html,
    )


async def send_booking_cancellation(to: str, booking: dict, reason: str) -> None:
    template = template_env.get_template("booking_cancellation.html")
    html = template.render(booking=booking, reason=reason)
    await send_email(
        to=to,
        subject=f"Bokning avbokad — {booking['title'] or booking['entity_name']}",
        html=html,
    )
