"""What the email jobs do (ADR 0004). Run by the Celery worker (`app.workers.tasks`).

Each job gets its payload as queued: `tenant_id`, the `hostname` the request came in on, and
row IDs, all strings. It resolves the tenant through the control plane (`JobTenancy`), reads
everything else (address, names, times) from that tenant's own database, and sends. Nothing
here logs an address, a name or a token: only tenant, user and booking IDs.
"""

import logging
from uuid import UUID

from sqlalchemy import select

from app.core.email import send_booking_cancellation, send_booking_confirmation, send_magic_link
from app.core.redis import redis_client
from app.core.security import MAGIC_LINK_EXPIRE, generate_magic_token, magic_link_key
from app.core.timezones import entity_timezone
from app.models.booking import Booking
from app.models.resource import Resource
from app.models.room import Room
from app.models.user import User
from app.tenancy.jobs import JobTenancy, get_job_tenancy
from app.tenancy.resolver import ResolvedTenant, public_base_url

logger = logging.getLogger(__name__)

_ENTITY_MODELS = {"room": Room, "resource": Resource}
_TIME_FORMAT = "%Y-%m-%d %H:%M"


async def _resolve(tenancy: JobTenancy, tenant_id: str, hostname: str) -> ResolvedTenant | None:
    tenant = await tenancy.resolve(UUID(tenant_id), hostname)
    if tenant is None:
        logger.info("job dropped: tenant %s is not active on that hostname", tenant_id)
    return tenant


async def deliver_magic_link(
    *, tenant_id: str, hostname: str, user_id: str | None, tenancy: JobTenancy | None = None
) -> None:
    """Issue a magic-link token for `user_id` and email it. `user_id` is None when the
    address is unknown: the request queues a job either way, so both take the same path."""
    if user_id is None:
        return
    tenancy = tenancy or get_job_tenancy()
    tenant = await _resolve(tenancy, tenant_id, hostname)
    if tenant is None:
        return
    async with tenancy.session(tenant) as db:
        user = (await db.execute(select(User).where(User.id == UUID(user_id)))).scalar_one_or_none()
    if user is None:
        logger.info("magic link not sent: user %s no longer exists", user_id)
        return

    token = generate_magic_token()
    await redis_client.setex(magic_link_key(tenant.id, token), MAGIC_LINK_EXPIRE, str(user.id))
    await send_magic_link(to=user.email, token=token, base_url=public_base_url(tenant))


async def _booking_email_context(db, booking: Booking, base_url: str) -> dict:
    """Template values. Times in the location's timezone: email is an edge (hard rule 3)."""
    model = _ENTITY_MODELS.get(booking.entity_type)
    entity_name = None
    if model is not None:
        entity_name = (
            await db.execute(select(model.name).where(model.id == booking.entity_id))
        ).scalar_one_or_none()
    tz = await entity_timezone(db, booking.entity_id, booking.entity_type)
    return {
        "title": booking.title,
        "entity_name": entity_name or "",
        "start_time": booking.start_time.astimezone(tz).strftime(_TIME_FORMAT),
        "end_time": booking.end_time.astimezone(tz).strftime(_TIME_FORMAT),
        "url": f"{base_url}/dashboard",
    }


async def _load_booking_and_owner(db, booking_id: str) -> tuple[Booking, User] | None:
    booking = (
        await db.execute(select(Booking).where(Booking.id == UUID(booking_id)))
    ).scalar_one_or_none()
    if booking is None:
        logger.info("booking email not sent: booking %s not found", booking_id)
        return None
    owner = (
        await db.execute(select(User).where(User.id == booking.booked_by))
    ).scalar_one_or_none()
    if owner is None:
        logger.info("booking email not sent: owner of booking %s not found", booking_id)
        return None
    return booking, owner


async def deliver_booking_confirmation(
    *, tenant_id: str, hostname: str, booking_id: str, tenancy: JobTenancy | None = None
) -> None:
    """An admin acknowledged the booking: tell its owner it is reviewed and confirmed."""
    tenancy = tenancy or get_job_tenancy()
    tenant = await _resolve(tenancy, tenant_id, hostname)
    if tenant is None:
        return
    async with tenancy.session(tenant) as db:
        loaded = await _load_booking_and_owner(db, booking_id)
        if loaded is None:
            return
        booking, owner = loaded
        if booking.status != "confirmed" or booking.admin_status != "acknowledged":
            # Changed since the job was queued (cancelled, flagged): the mail would be wrong.
            logger.info("confirmation not sent: booking %s changed since", booking_id)
            return
        context = await _booking_email_context(db, booking, public_base_url(tenant))
    await send_booking_confirmation(to=owner.email, booking=context)


async def deliver_booking_cancellation(
    *, tenant_id: str, hostname: str, booking_id: str, tenancy: JobTenancy | None = None
) -> None:
    """An admin cancelled the booking (and asked to notify): tell its owner, with the reason."""
    tenancy = tenancy or get_job_tenancy()
    tenant = await _resolve(tenancy, tenant_id, hostname)
    if tenant is None:
        return
    async with tenancy.session(tenant) as db:
        loaded = await _load_booking_and_owner(db, booking_id)
        if loaded is None:
            return
        booking, owner = loaded
        if booking.status != "cancelled":
            logger.info("cancellation not sent: booking %s is not cancelled", booking_id)
            return
        context = await _booking_email_context(db, booking, public_base_url(tenant))
        reason = booking.cancel_reason or ""
    await send_booking_cancellation(to=owner.email, booking=context, reason=reason)
