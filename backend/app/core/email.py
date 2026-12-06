import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import aiosmtplib
from jinja2 import Environment, FileSystemLoader, select_autoescape

SMTP_HOST = os.environ.get("SMTP_HOST", "")
SMTP_PORT = int(os.environ.get("SMTP_PORT", 587))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")
SMTP_FROM = os.environ.get("SMTP_FROM", "noreply@example.com")

template_env = Environment(
    autoescape=select_autoescape(["html"]),
    loader=FileSystemLoader(os.path.join(os.path.dirname(__file__), "../templates")),
)


async def send_email(to: str, subject: str, html: str):
    if not SMTP_HOST:
        # No SMTP configured — print to console for dev
        print(f"\n📧 Email to {to}\nSubject: {subject}\n{html}\n")
        return

    message = MIMEMultipart("alternative")
    message["From"] = SMTP_FROM
    message["To"] = to
    message["Subject"] = subject
    message.attach(MIMEText(html, "html"))

    await aiosmtplib.send(
        message,
        hostname=SMTP_HOST,
        port=SMTP_PORT,
        username=SMTP_USER,
        password=SMTP_PASS,
        start_tls=False,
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
