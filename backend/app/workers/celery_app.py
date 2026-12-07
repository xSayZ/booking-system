"""The Celery app (ADR 0004). Worker: `celery -A app.workers.celery_app worker`.

Broker: the app's Redis (`REDIS_URL`). JSON payloads only, no result backend (the API never
waits for a job). Celery's own log lines name the task and its ID, never its arguments, and
our payloads hold IDs only anyway.
"""

import asyncio
import logging

from celery import Celery, bootsteps

from app.core.config import ConfigError, assert_safe_to_start, get_settings
from app.tenancy.jobs import check_worker_startup
from app.workers.loop import SUPPORTED_POOLS

logger = logging.getLogger(__name__)

celery_app = Celery("booking", broker=get_settings().redis_url, include=["app.workers.tasks"])
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    # Redis isn't always up before the worker (compose starts them together).
    broker_connection_retry_on_startup=True,
    # A job is acknowledged after it ran, so a worker killed mid-send redelivers it. Emails
    # may then go out twice; that beats never.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    timezone="UTC",
    enable_utc=True,
)


class StartupChecks(bootsteps.StartStopStep):
    """The app's startup refusals, in the worker: weak or default secrets, production without
    SMTP_HOST (`ConfigError`), a weak tenant master secret, a privileged control-plane role.
    Also a pool that runs jobs on several threads (see `app.workers.loop`).
    Raising here stops the worker before it consumes anything."""

    def start(self, worker) -> None:
        pool = pool_name(worker)
        if pool not in SUPPORTED_POOLS:
            raise ConfigError(
                f"worker pool {pool!r} is not supported: use -P prefork (default) or -P solo"
            )
        assert_safe_to_start()
        asyncio.run(check_worker_startup())
        logger.info("startup checks passed")


def pool_name(worker) -> str:
    """The `-P` name of the worker's pool class, e.g. `prefork` for celery.concurrency.prefork."""
    return getattr(worker.pool_cls, "__module__", "").rsplit(".", 1)[-1]


celery_app.steps["worker"].add(StartupChecks)
