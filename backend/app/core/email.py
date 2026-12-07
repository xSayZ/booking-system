import logging
import os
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


async def send_email(to: str, subject: str, html: str):
    settings = get_settings()
    if not settings.smtp_host:
        # Never print or log the recipient, subject or body: they hold personal data and
        # magic-link tokens. In dev, compose points SMTP_HOST at Mailhog (localhost:8025).
        logger.warning("SMTP_HOST is not set: email not sent")
        return

    message = MIMEMultipart("alternative")
    message["From"] = settings.smtp_from
    message["To"] = to
    message["Subject"] = subject
    message.attach(MIMEText(html, "html"))

    await aiosmtplib.send(
        message,
        hostname=settings.smtp_host,
        port=settings.smtp_port,
        # No credentials = no AUTH (e.g. Mailhog, or a relay that trusts the network).
        username=settings.smtp_user or None,
        password=settings.smtp_pass or None,
        start_tls=settings.smtp_starttls,
    )


async def send_magic_link(to: str, token: str, base_url: str):
    """`base_url` is the tenant's own origin, so the link is redeemed on the same tenant."""
    url = f"{base_url}/auth/callback?token={token}"
    template = template_env.get_template("magic_link.html")
    html = template.render(url=url)
    await send_email(to=to, subject="Din inloggningslänk", html=html)


async def send_booking_confirmation(to: str, booking: dict):
    template = template_env.get_template("booking_confirmation.html")
    html = template.render(booking=booking)
    await send_email(
        to=to,
        subject=f"Bokning bekräftad — {booking['title'] or booking['entity_name']}",
        html=html,
    )


async def send_booking_cancellation(to: str, booking: dict, reason: str):
    template = template_env.get_template("booking_cancellation.html")
    html = template.render(booking=booking, reason=reason)
    await send_email(
        to=to,
        subject=f"Bokning avbokad — {booking['title'] or booking['entity_name']}",
        html=html,
    )
