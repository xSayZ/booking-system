"""Email jobs (ADR 0004). Thin sync wrappers around `app.core.notifications`.

Contract for every task here:
- keyword arguments only, JSON strings: `tenant_id` first, the `hostname` the request came in
  on (both from the resolved tenant, never from client input), then row IDs. No addresses,
  names, tokens or free text: the job reads those from the tenant's database;
- the tenant is resolved by the job through the control plane (`JobTenancy`);
- an SMTP failure (`EmailDeliveryError`) or a failure to reach the database or Redis
  (`TransientJobError`) is retried with exponential backoff and jitter;
- any other failure is re-raised as `JobFailed` carrying the error class only: Celery logs a
  failing task's exception and traceback, and database errors can quote row values.
"""

from collections.abc import Awaitable, Callable

import redis.exceptions
import sqlalchemy.exc

from app.core.email import EmailDeliveryError
from app.core.notifications import (
    deliver_booking_cancellation,
    deliver_booking_confirmation,
    deliver_magic_link,
)
from app.workers.celery_app import celery_app
from app.workers.loop import run


class JobFailed(Exception):
    """A job failed for a reason other than SMTP. Message: the error class only."""


class TransientJobError(JobFailed):
    """A connection-class failure (database, Redis, network) that may pass: retried with
    backoff like an SMTP failure. Message: the error class only."""


# Errors of reaching a service rather than of the job itself. SQLAlchemy's DBAPI errors quote
# the statement and its parameters, so they are re-raised sanitised like everything else.
_TRANSIENT = (
    OSError,  # includes ConnectionError and TimeoutError
    sqlalchemy.exc.OperationalError,
    sqlalchemy.exc.InterfaceError,
    redis.exceptions.ConnectionError,
    redis.exceptions.TimeoutError,
)


def _run(deliver: Callable[..., Awaitable[None]], **payload: str | None) -> None:
    error: Exception | None = None
    try:
        run(deliver(**payload))
    except EmailDeliveryError:
        raise  # names no recipient; retried by `autoretry_for`
    except _TRANSIENT as exc:
        error = TransientJobError(f"job failed: {type(exc).__name__}")
    except Exception as exc:
        error = JobFailed(f"job failed: {type(exc).__name__}")
    if error is not None:
        raise error  # outside the `except`: the original isn't chained (see email.py)


_EMAIL_TASK = {
    "autoretry_for": (EmailDeliveryError, TransientJobError),
    "retry_backoff": 30,  # seconds: 30, 60, 120, 240, 480 (+ jitter, capped below)
    "retry_backoff_max": 600,
    "retry_jitter": True,
    "max_retries": 5,
}


@celery_app.task(
    name="email.magic_link",
    **{**_EMAIL_TASK, "retry_backoff": 10, "retry_backoff_max": 60, "max_retries": 3},
)
def send_magic_link_email(*, tenant_id: str, hostname: str, user_id: str | None) -> None:
    # Short backoff: a link is only useful for a few minutes, the user is waiting for it.
    _run(deliver_magic_link, tenant_id=tenant_id, hostname=hostname, user_id=user_id)


@celery_app.task(name="email.booking_confirmation", **_EMAIL_TASK)
def send_booking_confirmation_email(*, tenant_id: str, hostname: str, booking_id: str) -> None:
    _run(
        deliver_booking_confirmation, tenant_id=tenant_id, hostname=hostname, booking_id=booking_id
    )


@celery_app.task(name="email.booking_cancellation", **_EMAIL_TASK)
def send_booking_cancellation_email(*, tenant_id: str, hostname: str, booking_id: str) -> None:
    _run(
        deliver_booking_cancellation, tenant_id=tenant_id, hostname=hostname, booking_id=booking_id
    )


# Task name -> the async job body, so tests can run a queued job in-process.
DELIVERIES: dict[str, Callable[..., Awaitable[None]]] = {
    send_magic_link_email.name: deliver_magic_link,
    send_booking_confirmation_email.name: deliver_booking_confirmation,
    send_booking_cancellation_email.name: deliver_booking_cancellation,
}
