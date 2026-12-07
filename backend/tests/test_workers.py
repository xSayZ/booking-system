"""P0-9: Celery email jobs (ADR 0004). Tasks carry `tenant_id` and reach only that tenant's
database; the magic-link request and the admin actions queue jobs instead of sending; SMTP
failures never name the recipient; production refuses to start without SMTP_HOST."""

import asyncio
import inspect
import logging
import ssl
import threading
import traceback
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import aiosmtplib
import pytest
import redis.exceptions
import sqlalchemy.exc
from celery.concurrency import get_implementation

from app.core import email as email_module
from app.core import notifications
from app.core.config import ConfigError, Settings, get_settings
from app.core.email import EmailDeliveryError
from app.models import Booking
from app.models.room import Room
from app.workers import celery_app as celery_app_module
from app.workers import loop, tasks
from app.workers.celery_app import StartupChecks, celery_app
from app.workers.tasks import DELIVERIES, JobFailed, TransientJobError
from tests.conftest import auth_header

integration = pytest.mark.integration

RECIPIENT = "anna.andersson@region-x.se"
MAGIC = "email.magic_link"
CONFIRMATION = "email.booking_confirmation"
CANCELLATION = "email.booking_cancellation"
STRONG = {"SECRET_KEY": "k" * 32, "TENANT_DB_MASTER_SECRET": "m" * 32}


# --------------------------------------------------------------------------- task contract


def _email_tasks():
    return {name: task for name, task in celery_app.tasks.items() if name.startswith("email.")}


def test_every_task_takes_tenant_id_explicitly_and_ids_only():
    """ADR 0001 §8 / ADR 0004: keyword-only payload, `tenant_id` first, then the hostname
    and row IDs. No parameter that could carry an address, a name or a token."""
    found = _email_tasks()
    assert set(found) == {MAGIC, CONFIRMATION, CANCELLATION} == set(DELIVERIES)
    for name, task in found.items():
        params = inspect.signature(task.run).parameters
        assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in params.values()), name
        names = list(params)
        assert names[:2] == ["tenant_id", "hostname"], name
        assert all(n.endswith("_id") for n in names[2:]), name
        assert set(inspect.signature(DELIVERIES[name]).parameters) == {*names, "tenancy"}


def test_email_tasks_retry_smtp_and_connection_failures_with_backoff():
    for name, task in _email_tasks().items():
        assert task.autoretry_for == (EmailDeliveryError, TransientJobError), name
        assert task.retry_backoff and task.retry_jitter and task.max_retries >= 3, name


def test_broker_transport_accepts_the_pinned_redis_client():
    """The worker crash-looped on kombu's Redis transport refusing our redis-py version
    (an unpinned kombu needed redis-py >= 6.1). The broker is mocked everywhere else."""
    from kombu.transport.redis import Channel

    Channel._get_client(MagicMock())  # raises kombu.exceptions.VersionMismatch


def test_celery_uses_json_and_the_app_redis():
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.accept_content == ["json"]
    assert celery_app.conf.broker_url == get_settings().redis_url


# --------------------------------------------------------------------------- no recipient in logs


SMTP_FAILURES = [
    aiosmtplib.SMTPRecipientsRefused(
        [aiosmtplib.SMTPRecipientRefused(550, f"<{RECIPIENT}>: no such user", RECIPIENT)]
    ),
    aiosmtplib.SMTPRecipientRefused(550, f"<{RECIPIENT}>: no such user", RECIPIENT),
    aiosmtplib.SMTPResponseException(530, "5.7.0 Must issue a STARTTLS command first"),
    aiosmtplib.SMTPConnectError(f"Error connecting to smtp.example.se for {RECIPIENT}"),
    aiosmtplib.SMTPServerDisconnected("Connection lost"),
    ssl.SSLError(1, f"[SSL] handshake failed for {RECIPIENT}"),
    ConnectionRefusedError(111, "Connection refused"),
    TimeoutError(),
]


def _assert_no_recipient(*texts: str) -> None:
    for text in texts:
        assert RECIPIENT not in text and "anna" not in text.lower(), text


@pytest.mark.parametrize("failure", SMTP_FAILURES, ids=lambda e: type(e).__name__)
async def test_send_email_failure_never_names_the_recipient(monkeypatch, caplog, failure):
    async def _fail(message, **kwargs):
        raise failure

    monkeypatch.setenv("SMTP_HOST", "smtp.example.se")
    monkeypatch.setattr(email_module.aiosmtplib, "send", _fail)
    with caplog.at_level(logging.DEBUG), pytest.raises(EmailDeliveryError) as exc:
        await email_module.send_email(RECIPIENT, "Din inloggningslänk", "<p>x</p>")

    # Nothing chained: a traceback or error tracker can't reach the original's text.
    assert exc.value.__cause__ is None and exc.value.__context__ is None
    formatted = "".join(traceback.format_exception(exc.value))
    _assert_no_recipient(str(exc.value), formatted, caplog.text)
    assert type(failure).__name__ in str(exc.value)


def _record_text(record: logging.LogRecord) -> str:
    parts = [record.getMessage(), str(record.args), str(getattr(record, "data", ""))]
    if record.exc_info:
        parts.append("".join(traceback.format_exception(*record.exc_info)))
    return "\n".join(parts)


def test_failing_task_logs_no_recipient_on_any_path(monkeypatch, caplog):
    """Through Celery itself (eager): retries, then the final failure. Celery logs the
    exception and traceback of a failing task; none of it may name the recipient."""

    async def _fail(message, **kwargs):
        raise aiosmtplib.SMTPRecipientsRefused(
            [aiosmtplib.SMTPRecipientRefused(550, f"<{RECIPIENT}> unknown", RECIPIENT)]
        )

    async def _deliver(**payload):
        await email_module.send_email(RECIPIENT, "s", "<p>x</p>")

    monkeypatch.setenv("SMTP_HOST", "smtp.example.se")
    monkeypatch.setattr(email_module.aiosmtplib, "send", _fail)
    monkeypatch.setattr(tasks, "deliver_booking_confirmation", _deliver)
    payload = {"tenant_id": str(uuid.uuid4()), "hostname": "a.example.test", "booking_id": "x"}

    with caplog.at_level(logging.DEBUG):
        result = tasks.send_booking_confirmation_email.apply(kwargs=payload)

    assert result.failed()
    assert isinstance(result.result, EmailDeliveryError)
    texts = [_record_text(r) for r in caplog.records]
    _assert_no_recipient(caplog.text, *texts, str(result.result), result.traceback or "")


def test_non_smtp_job_failure_keeps_only_the_error_class(monkeypatch, caplog):
    """E.g. a database error, whose text can quote row values: re-raised as JobFailed."""

    async def _deliver(**payload):
        raise ValueError(f"duplicate key value (email)=({RECIPIENT})")

    monkeypatch.setattr(tasks, "deliver_booking_cancellation", _deliver)
    payload = {"tenant_id": str(uuid.uuid4()), "hostname": "a.example.test", "booking_id": "x"}
    with caplog.at_level(logging.DEBUG):
        result = tasks.send_booking_cancellation_email.apply(kwargs=payload)

    assert result.failed() and isinstance(result.result, JobFailed)
    assert str(result.result) == "job failed: ValueError"
    _assert_no_recipient(caplog.text, result.traceback or "")


@pytest.mark.parametrize(
    "failure",
    [
        sqlalchemy.exc.OperationalError(
            "SELECT * FROM users WHERE email = $1", (RECIPIENT,), ConnectionError("gone")
        ),
        sqlalchemy.exc.InterfaceError(
            "SELECT * FROM users WHERE email = $1", (RECIPIENT,), Exception("closed")
        ),
        redis.exceptions.ConnectionError(f"Error 111 connecting for {RECIPIENT}"),
        ConnectionRefusedError(111, "Connection refused"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_connection_failures_are_retried_and_sanitised(monkeypatch, caplog, failure):
    """Database, Redis or network down: retried with backoff like SMTP, and the error that
    reaches Celery's log carries the class only (DBAPI errors quote statement parameters)."""
    calls = []

    async def _deliver(**payload):
        calls.append(payload)
        raise failure

    monkeypatch.setattr(tasks, "deliver_booking_confirmation", _deliver)
    payload = {"tenant_id": str(uuid.uuid4()), "hostname": "a.example.test", "booking_id": "x"}
    with caplog.at_level(logging.DEBUG):
        result = tasks.send_booking_confirmation_email.apply(kwargs=payload)

    assert result.failed() and isinstance(result.result, TransientJobError)
    assert str(result.result) == f"job failed: {type(failure).__name__}"
    assert len(calls) == tasks.send_booking_confirmation_email.max_retries + 1
    _assert_no_recipient(caplog.text, *[_record_text(r) for r in caplog.records])
    _assert_no_recipient(result.traceback or "")


async def test_smtp_use_tls_is_implicit_tls_without_starttls(monkeypatch):
    sent: list[dict] = []

    async def _send(message, **kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(email_module.aiosmtplib, "send", _send)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.se")
    monkeypatch.setenv("SMTP_PORT", "465")
    monkeypatch.setenv("SMTP_USE_TLS", "true")
    monkeypatch.delenv("SMTP_STARTTLS", raising=False)  # on by default: ignored with TLS
    await email_module.send_email("someone@example.se", "s", "<p>x</p>")
    assert (sent[0]["use_tls"], sent[0]["start_tls"], sent[0]["port"]) == (True, False, 465)


# --------------------------------------------------------------------------- startup


def test_production_refuses_to_start_without_smtp_host():
    problem = "SMTP_HOST must be set in production (or ALLOW_NO_SMTP=true)"
    assert problem in Settings.from_env(STRONG).startup_problems()
    allowed = Settings.from_env({**STRONG, "ALLOW_NO_SMTP": "true"})
    assert allowed.startup_problems() == []
    assert Settings.from_env({**STRONG, "SMTP_HOST": "smtp.example.se"}).startup_problems() == []
    dev = Settings.from_env({**STRONG, "APP_ENV": "development"})
    assert dev.startup_problems() == []


def test_production_accepts_implicit_tls_instead_of_starttls():
    env = {**STRONG, "SMTP_HOST": "smtp.example.se", "SMTP_STARTTLS": "false"}
    assert Settings.from_env({**env, "SMTP_USE_TLS": "true"}).startup_problems() == []
    assert Settings.from_env(env).startup_problems() == [
        "SMTP_STARTTLS must be on in production (or SMTP_USE_TLS)"
    ]


def test_worker_refuses_to_start_in_production_without_smtp_host(monkeypatch):
    """The worker runs the app's startup checks before consuming anything."""
    touched: list[str] = []

    async def _checks() -> None:
        touched.append("control plane")

    monkeypatch.setattr(celery_app_module, "check_worker_startup", _checks)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("ALLOW_NO_SMTP", raising=False)
    monkeypatch.setenv("SECRET_KEY", STRONG["SECRET_KEY"])
    monkeypatch.setenv("TENANT_DB_MASTER_SECRET", STRONG["TENANT_DB_MASTER_SECRET"])
    step = StartupChecks(MagicMock())
    with pytest.raises(ConfigError, match="SMTP_HOST"):
        step.start(_worker("prefork"))
    assert touched == []

    monkeypatch.setenv("SMTP_HOST", "smtp.example.se")
    get_settings.cache_clear()
    step.start(_worker("prefork"))
    assert touched == ["control plane"]


def _worker(pool: str) -> MagicMock:
    return MagicMock(pool_cls=get_implementation(pool))


@pytest.mark.parametrize(("pool", "ok"), [("prefork", True), ("solo", True), ("threads", False)])
def test_worker_refuses_pools_that_run_jobs_on_several_threads(monkeypatch, pool, ok):
    """Pooled DB/Redis connections belong to one event loop (app.workers.loop)."""

    async def _checks() -> None:
        pass

    monkeypatch.setattr(celery_app_module, "check_worker_startup", _checks)
    monkeypatch.setenv("APP_ENV", "development")
    step = StartupChecks(MagicMock())
    if ok:
        step.start(_worker(pool))
    else:
        with pytest.raises(ConfigError, match="pool"):
            step.start(_worker(pool))


def test_event_loop_is_per_thread():
    async def _current():
        return asyncio.get_running_loop()

    loops = []
    threads = [threading.Thread(target=lambda: loops.append(loop.run(_current()))) for _ in "ab"]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(loops) == 2 and loops[0] is not loops[1]
    assert loop.run(_current()) is loop.run(_current())  # reused within a thread


# --------------------------------------------------------------------------- integration


class Mail(list):
    def __call__(self, kind: str):
        async def _capture(to: str, booking: dict, reason: str | None = None) -> None:
            self.append({"kind": kind, "to": to, "booking": booking, "reason": reason})

        return _capture


@pytest.fixture
def mail(monkeypatch) -> Mail:
    """Booking emails the jobs would have sent."""
    sent = Mail()
    monkeypatch.setattr(notifications, "send_booking_confirmation", sent("confirmation"))
    monkeypatch.setattr(notifications, "send_booking_cancellation", sent("cancellation"))
    return sent


async def _booking(tenant, owner, *, title: str | None = "Övning") -> Booking:
    tenant.location.timezone = "Europe/Stockholm"
    room = Room(location_id=tenant.location.id, name="Simlabb 1")
    tenant.db.add(room)
    await tenant.db.flush()
    start = datetime(2027, 1, 15, 8, 0, tzinfo=UTC)  # 09:00 in Stockholm (winter, +01:00)
    booking = Booking(
        location_id=tenant.location.id,
        entity_id=room.id,
        entity_type="room",
        booked_by=owner.id,
        start_time=start,
        end_time=start + timedelta(hours=2),
        title=title,
        status="confirmed",
        admin_status="pending_review",
        created_at=datetime.now(UTC),
    )
    tenant.db.add(booking)
    await tenant.db.commit()
    return booking


@integration
async def test_magic_link_request_enqueues_and_does_not_send(
    client, make_tenant, make_user, jobs, outbox, fake_redis, job_tenancy
):
    jobs.run_inline = False
    tenant = await make_tenant()
    user = await make_user(tenant, email="known@example.org")

    for email in (user.email, "unknown@example.org"):
        r = await client.post(
            "/api/auth/magic-link", headers={"Host": tenant.host}, json={"email": email}
        )
        assert r.status_code == 200
        assert r.json() == {"message": "If that email exists, a link has been sent"}

    # Same path for both: one job each, nothing sent or issued during the request.
    known, unknown = jobs.of(MAGIC)
    base = {"tenant_id": str(tenant.id), "hostname": tenant.host}
    assert known == {**base, "user_id": str(user.id)}
    assert unknown == {**base, "user_id": None}
    assert outbox == []
    assert not any(":magic:" in k for k in fake_redis.store)
    assert "example.org" not in str(list(jobs))  # no address in any payload

    # The worker sends it; the unknown address's job does nothing.
    await DELIVERIES[MAGIC](**unknown, tenancy=job_tenancy)
    assert outbox == []
    await DELIVERIES[MAGIC](**known, tenancy=job_tenancy)
    [link] = outbox
    assert link.to == user.email and tenant.host in link.base_url
    assert fake_redis.store[f"t:{tenant.id}:magic:{link.token}"] == str(user.id)


@integration
async def test_jobs_use_only_their_own_tenants_database(
    client, make_tenant, make_user, registry, job_tenancy, mail, outbox, fake_redis
):
    tenant_a = await make_tenant("A")
    tenant_b = await make_tenant("B")
    owner_a = await make_user(tenant_a, email="owner@example.org")
    owner_b = await make_user(tenant_b, email="owner@example.org")
    booking_a = await _booking(tenant_a, owner_a)
    booking_a.admin_status = "acknowledged"
    await tenant_a.db.commit()

    await DELIVERIES[CONFIRMATION](
        tenant_id=str(tenant_a.id),
        hostname=tenant_a.host,
        booking_id=str(booking_a.id),
        tenancy=job_tenancy,
    )
    [sent] = mail
    assert sent["to"] == owner_a.email
    assert registry.created == [tenant_a.database.db_name]
    assert set(registry.requested) == {tenant_a.id}

    # A's booking ID under B's tenant ID: looked up in B's database, where it doesn't exist.
    await DELIVERIES[CONFIRMATION](
        tenant_id=str(tenant_b.id),
        hostname=tenant_b.host,
        booking_id=str(booking_a.id),
        tenancy=job_tenancy,
    )
    assert len(mail) == 1
    assert registry.created == [tenant_a.database.db_name, tenant_b.database.db_name]

    # B's user ID with A's tenant: not in A's database, no token issued anywhere.
    await DELIVERIES[MAGIC](
        tenant_id=str(tenant_a.id),
        hostname=tenant_a.host,
        user_id=str(owner_b.id),
        tenancy=job_tenancy,
    )
    assert outbox == [] and not any(":magic:" in k for k in fake_redis.store)

    # A tenant ID paired with another tenant's hostname resolves to nothing: no DB touched.
    requested = len(registry.requested)
    for tenant_id, hostname in ((tenant_b.id, tenant_a.host), (uuid.uuid4(), tenant_a.host)):
        await DELIVERIES[CONFIRMATION](
            tenant_id=str(tenant_id),
            hostname=hostname,
            booking_id=str(booking_a.id),
            tenancy=job_tenancy,
        )
    assert len(mail) == 1 and len(registry.requested) == requested


@integration
async def test_job_for_a_suspended_tenant_is_dropped(
    client, make_tenant, make_user, registry, job_tenancy, outbox
):
    tenant = await make_tenant(status="suspended")
    user = await make_user(tenant)
    await DELIVERIES[MAGIC](
        tenant_id=str(tenant.id), hostname=tenant.host, user_id=str(user.id), tenancy=job_tenancy
    )
    assert outbox == [] and registry.requested == []


async def _cancel(client, booking, user, tenant, **body):
    return await client.request(
        "DELETE",
        f"/api/bookings/{booking.id}",
        headers=auth_header(user, tenant),
        json={"reason": "Lokalen är avstängd", **body},
    )


@integration
async def test_admin_cancel_with_send_email_enqueues_the_cancellation(
    client, make_tenant, make_user, jobs, mail
):
    tenant = await make_tenant()
    owner = await make_user(tenant, email="owner@example.org")
    admin = await make_user(tenant, is_admin=True)
    booking = await _booking(tenant, owner)

    r = await _cancel(client, booking, admin, tenant, send_email=True)

    assert r.status_code == 200
    assert jobs.of(CANCELLATION) == [
        {"tenant_id": str(tenant.id), "hostname": tenant.host, "booking_id": str(booking.id)}
    ]
    [sent] = mail  # run inline by the `jobs` fixture
    assert sent["kind"] == "cancellation" and sent["to"] == owner.email
    assert sent["reason"] == "Lokalen är avstängd"
    # Times in the location's timezone (email is an edge, hard rule 3).
    assert sent["booking"]["start_time"] == "2027-01-15 09:00"
    assert sent["booking"]["end_time"] == "2027-01-15 11:00"
    assert sent["booking"]["entity_name"] == "Simlabb 1"


@integration
@pytest.mark.parametrize(
    ("canceller", "body"),
    [("admin", {}), ("admin", {"send_email": False}), ("owner", {"send_email": True})],
)
async def test_cancel_without_admin_send_email_enqueues_nothing(
    client, make_tenant, make_user, jobs, mail, canceller, body
):
    tenant = await make_tenant()
    owner = await make_user(tenant)
    admin = await make_user(tenant, is_admin=True)
    booking = await _booking(tenant, owner)

    r = await _cancel(client, booking, admin if canceller == "admin" else owner, tenant, **body)

    assert r.status_code == 200
    assert list(jobs) == [] and mail == []


@integration
async def test_acknowledge_enqueues_a_confirmation(client, make_tenant, make_user, jobs, mail):
    tenant = await make_tenant()
    owner = await make_user(tenant, email="owner@example.org")
    admin = await make_user(tenant, is_admin=True)
    booking = await _booking(tenant, owner)

    r = await client.patch(
        f"/api/admin/bookings/{booking.id}/acknowledge", headers=auth_header(admin, tenant)
    )

    assert r.status_code == 200
    assert jobs.of(CONFIRMATION) == [
        {"tenant_id": str(tenant.id), "hostname": tenant.host, "booking_id": str(booking.id)}
    ]
    [sent] = mail
    assert sent["kind"] == "confirmation" and sent["to"] == owner.email
    assert sent["booking"]["title"] == "Övning"
    url = sent["booking"]["url"]
    assert f"://{tenant.host}" in url and url.endswith("/dashboard")


@integration
async def test_acknowledging_twice_queues_one_confirmation(client, make_tenant, make_user, jobs):
    jobs.run_inline = False
    tenant = await make_tenant()
    owner = await make_user(tenant)
    admin = await make_user(tenant, is_admin=True)
    booking = await _booking(tenant, owner)

    for _ in range(2):
        r = await client.patch(
            f"/api/admin/bookings/{booking.id}/acknowledge", headers=auth_header(admin, tenant)
        )
        assert r.status_code == 200
    assert len(jobs.of(CONFIRMATION)) == 1


@integration
async def test_confirmation_is_not_sent_if_the_booking_changed_meanwhile(
    client, make_tenant, make_user, jobs, mail, job_tenancy
):
    jobs.run_inline = False
    tenant = await make_tenant()
    owner = await make_user(tenant)
    admin = await make_user(tenant, is_admin=True)
    booking = await _booking(tenant, owner)
    await client.patch(
        f"/api/admin/bookings/{booking.id}/acknowledge", headers=auth_header(admin, tenant)
    )
    await _cancel(client, booking, owner, tenant)  # before the worker got to it

    [payload] = jobs.of(CONFIRMATION)
    await DELIVERIES[CONFIRMATION](**payload, tenancy=job_tenancy)
    assert mail == []


@integration
async def test_broker_outage_does_not_fail_a_committed_acknowledge(
    client, make_tenant, make_user, monkeypatch, caplog
):
    from app.workers import enqueue as enqueue_module

    async def _down(task, payload):
        raise ConnectionError("redis down")

    monkeypatch.setattr(enqueue_module, "_enqueue", _down)
    tenant = await make_tenant()
    owner = await make_user(tenant, email="owner@example.org")
    admin = await make_user(tenant, is_admin=True)
    booking = await _booking(tenant, owner)

    with caplog.at_level(logging.ERROR):
        r = await client.patch(
            f"/api/admin/bookings/{booking.id}/acknowledge", headers=auth_header(admin, tenant)
        )

    assert r.status_code == 200
    assert str(booking.id) in caplog.text and "owner@example.org" not in caplog.text
