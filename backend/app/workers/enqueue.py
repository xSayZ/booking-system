"""Queueing jobs from the API (ADR 0004). Payloads carry the resolved tenant's ID and
hostname plus row IDs, nothing from the request body and no personal data."""

import asyncio
import logging
from uuid import UUID

from celery import Task

from app.tenancy.resolver import ResolvedTenant
from app.workers.tasks import (
    send_booking_cancellation_email,
    send_booking_confirmation_email,
    send_magic_link_email,
)

logger = logging.getLogger(__name__)


def tenant_payload(tenant: ResolvedTenant) -> dict[str, str]:
    """The tenant part of every payload: from the resolved tenant only (ADR 0001 §8)."""
    return {"tenant_id": str(tenant.id), "hostname": tenant.hostname}


async def _enqueue(task: Task, payload: dict[str, str | None]) -> None:
    # Publishing talks to Redis synchronously: keep it off the event loop.
    await asyncio.to_thread(task.apply_async, kwargs=payload)


async def enqueue_magic_link(tenant: ResolvedTenant, user_id: UUID | None) -> None:
    """Queue the magic-link job, also for an unknown address (`user_id` None, the job does
    nothing), so known and unknown addresses take the same path and time. Raises if the
    broker is down: the caller must not claim a link was sent."""
    payload = {**tenant_payload(tenant), "user_id": str(user_id) if user_id else None}
    await _enqueue(send_magic_link_email, payload)


async def _enqueue_booking_email(task: Task, tenant: ResolvedTenant, booking_id: UUID) -> None:
    # The booking change is already committed: a broker outage must not turn it into an
    # error response. The mail is lost; say so in the log (IDs only).
    try:
        await _enqueue(task, {**tenant_payload(tenant), "booking_id": str(booking_id)})
    except Exception as exc:
        logger.error(
            "could not queue %s for booking %s in tenant %s: %s",
            task.name,
            booking_id,
            tenant.id,
            type(exc).__name__,
        )


async def enqueue_booking_confirmation(tenant: ResolvedTenant, booking_id: UUID) -> None:
    await _enqueue_booking_email(send_booking_confirmation_email, tenant, booking_id)


async def enqueue_booking_cancellation(tenant: ResolvedTenant, booking_id: UUID) -> None:
    await _enqueue_booking_email(send_booking_cancellation_email, tenant, booking_id)
