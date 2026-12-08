"""All configuration, from the environment, in one `Settings` object (P0-6).

Env var names are the upper-cased field names (`SECRET_KEY`, `TENANT_DB_MASTER_SECRET`, ...).
`APP_ENV` is `production` unless set to `development`: a missing setting never makes a
deployment less safe. Development may fall back to convenient defaults; production refuses
them (`startup_problems`, checked by the app at startup and by the tenancy tools).

Error messages name variables, never their values: `hide_input_in_errors` keeps secrets and
URLs with passwords out of validation errors, and our own checks only print names.
"""

import logging
from collections.abc import Mapping
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

logger = logging.getLogger(__name__)

MIN_SECRET_BYTES = 32  # HMAC-SHA256 key: at least the hash's output size

# Used only when APP_ENV=development and SECRET_KEY is unset. Public: production refuses it.
DEV_SECRET_KEY = "dev-only-secret-key-not-for-production-0123456789"  # noqa: S105  # gitleaks:allow

# Placeholders and dev defaults shipped in this repo (code, infra/.env.example, compose).
# Long enough to pass the length check, so production rejects them by value.
KNOWN_DEV_SECRETS = frozenset(
    {
        DEV_SECRET_KEY,
        "change-me-in-production",  # gitleaks:allow
        "change-me-to-a-long-random-string",  # gitleaks:allow
        "dev-only-tenant-db-master-secret-not-for-prod",  # gitleaks:allow
        "dev-only-control-app-password",  # gitleaks:allow
    }
)


class ConfigError(RuntimeError):
    """Configuration is missing, invalid or unsafe. The app refuses to start."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        case_sensitive=False, extra="ignore", hide_input_in_errors=True, frozen=True
    )

    app_env: Literal["development", "production"] = "production"

    # HMAC key (pseudonymised rate-limit keys). No default: production must set it
    # (development falls back to DEV_SECRET_KEY). Sessions don't use it (ADR 0003).
    secret_key: str | None = Field(default=None, repr=False)
    # Magic-link requests per window, per email and per client IP, per tenant (ADR 0003).
    # The per-IP limit is generous: hospital and municipal networks put all staff behind one
    # NAT address. The per-email limit is what bounds mail bombing of one address.
    magic_link_rate_window_seconds: int = Field(default=15 * 60, ge=1)
    magic_link_rate_per_email: int = Field(default=5, ge=1)
    magic_link_rate_per_ip: int = Field(default=300, ge=1)
    # Number of reverse proxies in front of the app that append to X-Forwarded-For. 0 (the
    # default) ignores the header: the client IP is the TCP peer. N trusts the N-th entry
    # from the right, i.e. the address the outermost of our proxies saw (ADR 0003).
    trusted_proxy_hops: int = Field(default=0, ge=0, le=10)
    # Scheme and port of links in emails; the host is always the tenant's (resolver).
    base_url: str = "http://localhost:3000"
    # Comma-separated origins allowed cross-origin with credentials. Empty (default) = no
    # CORS at all: the browser reaches the API same-origin via the tenant's host (ADR 0001).
    cors_origins: str = ""

    redis_url: str = Field(default="redis://redis:6379", repr=False)  # may hold a password

    # Email, sent by the Celery worker (app.workers, ADR 0004). STARTTLS is on unless
    # explicitly disabled (dev Mailhog doesn't support it). SMTP_USE_TLS switches to implicit
    # TLS (usually port 465) instead; STARTTLS is then not used.
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = Field(default="", repr=False)
    smtp_pass: str = Field(default="", repr=False)
    smtp_from: str = "noreply@example.com"
    smtp_starttls: bool = True
    smtp_use_tls: bool = False
    # Magic links are the only way to log in, so production refuses to start without
    # SMTP_HOST. This explicit opt-out allows a no-mail deployment (nobody can log in by link).
    allow_no_smtp: bool = False

    # Control plane (ADR 0001). The app reads it as the read-only role; the CLI and
    # control-plane migrations write it with the admin URL.
    control_database_url: str = Field(
        default="postgresql+asyncpg://control_app@db:5432/booking_control", repr=False
    )
    control_admin_database_url: str | None = Field(default=None, repr=False)
    control_app_db_role: str = "control_app"
    control_app_db_password: str = Field(default="", repr=False)

    # Tenant databases (ADR 0001 §4-6). The master secret is checked by the tenancy code.
    tenant_db_master_secret: str = Field(default="", repr=False)
    tenant_db_host: str = "db"
    tenant_db_port: int = Field(default=5432, ge=1, le=65535)
    tenant_db_max_engines: int = Field(default=50, ge=1)
    # Operator tools only (provisioning): default cluster admin, and JSON host -> admin URL.
    tenant_admin_database_url: str | None = Field(default=None, repr=False)
    tenant_admin_database_urls: str = Field(default="", repr=False)

    # Bare `alembic` on a scratch database (APP_ENV=development only).
    database_url: str | None = Field(default=None, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        """Settings from `env` only, ignoring the process environment (tests, tools)."""
        try:
            return cls.model_validate({k.lower(): v for k, v in env.items()})
        except ValidationError as exc:
            raise _config_error(exc) from None

    @property
    def is_production(self) -> bool:
        return self.app_env != "development"

    @property
    def session_cookie_name(self) -> str:
        """`__Host-session` (Secure, host-only) in production. Browsers refuse `__Host-` and
        `Secure` cookies over plain http, so development (http://demo.localhost) uses a
        different name without `Secure`. Production never reads the development name."""
        return "__Host-session" if self.is_production else "dev_session"

    @property
    def smtp_encrypted(self) -> bool:
        """Mail to the SMTP server is encrypted: implicit TLS or STARTTLS."""
        return self.smtp_use_tls or self.smtp_starttls

    @property
    def session_cookie_secure(self) -> bool:
        return self.is_production

    @property
    def signing_key(self) -> str:
        """The HMAC key (SECRET_KEY). Raises `ConfigError` if missing, short, or (in
        production) a development default. Checked on every use, so a process that skips the
        app's startup check (a worker, `--lifespan off`) still can't use a published key."""
        key = self.secret_key
        if key is None and not self.is_production:
            key = DEV_SECRET_KEY
        if key is None or len(key.encode()) < MIN_SECRET_BYTES:
            raise ConfigError(f"SECRET_KEY must be set to at least {MIN_SECRET_BYTES} bytes")
        if self.is_production and key in KNOWN_DEV_SECRETS:
            raise ConfigError("SECRET_KEY is a development default")
        return key

    @property
    def cors_origin_list(self) -> list[str]:
        """Parsed CORS_ORIGINS. Raises `ConfigError` on `*` or anything but a bare origin."""
        origins = [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]
        for origin in origins:
            if origin == "*":
                raise ConfigError("CORS_ORIGINS must list origins: no wildcard (credentials)")
            parts = urlsplit(origin)
            if (
                parts.scheme not in ("http", "https")
                or not parts.hostname
                or "*" in origin
                or parts.path
                or parts.query
                or parts.fragment
                or parts.username
                or parts.password
            ):
                raise ConfigError(
                    "CORS_ORIGINS entries must be origins like https://boka.example.se"
                )
        return origins

    def startup_problems(self) -> list[str]:
        """Why the app must not start with these settings (empty if fine). Names only."""
        problems: list[str] = []
        try:
            _ = self.signing_key
        except ConfigError as exc:
            problems.append(str(exc))
        if len(self.tenant_db_master_secret.encode()) < MIN_SECRET_BYTES:
            problems.append(
                f"TENANT_DB_MASTER_SECRET must be set to at least {MIN_SECRET_BYTES} bytes"
            )
        try:
            _ = self.cors_origin_list
        except ConfigError as exc:
            problems.append(str(exc))
        if self.is_production and self.smtp_host and not self.smtp_encrypted:
            # Magic links are bearer credentials: never send them in plaintext.
            problems.append("SMTP_STARTTLS must be on in production (or SMTP_USE_TLS)")
        if self.is_production and not self.smtp_host and not self.allow_no_smtp:
            # Without email nobody can log in (magic link only); ALLOW_NO_SMTP opts out.
            problems.append("SMTP_HOST must be set in production (or ALLOW_NO_SMTP=true)")
        if self.is_production:
            problems.extend(self.production_secret_problems())
        return problems

    def startup_warnings(self) -> list[str]:
        """Settings that are allowed but probably wrong (logged at startup). Names only."""
        warnings: list[str] = []
        if self.is_production and self.trusted_proxy_hops == 0:
            # Not refused: staging may legitimately run without a proxy (ADR 0003).
            warnings.append(
                "TRUSTED_PROXY_HOPS is 0: X-Forwarded-For is ignored. Behind a reverse proxy, "
                "every client shares one magic-link rate-limit bucket per tenant"
            )
        return warnings

    def production_secret_problems(self) -> list[str]:
        """Dev defaults that production refuses (APP_ENV is not development)."""
        # SECRET_KEY: checked by `signing_key` (also outside startup).
        problems = []
        if self.tenant_db_master_secret in KNOWN_DEV_SECRETS:
            problems.append("TENANT_DB_MASTER_SECRET is a development default")
        if self.control_app_db_password in KNOWN_DEV_SECRETS:
            problems.append("CONTROL_APP_DB_PASSWORD is a development default")
        try:
            control_password = make_url(self.control_database_url).password
        except ArgumentError:  # malformed: the engine reports it itself
            control_password = None
        if control_password in KNOWN_DEV_SECRETS:
            problems.append("CONTROL_DATABASE_URL uses a development default password")
        return problems


def _config_error(exc: ValidationError) -> ConfigError:
    # hide_input_in_errors: messages carry the variable name and the rule, not the value.
    fields = "; ".join(
        f"{'.'.join(str(p) for p in err['loc']).upper()}: {err['msg']}" for err in exc.errors()
    )
    return ConfigError(f"invalid configuration: {fields}")


@lru_cache
def get_settings() -> Settings:
    """The process-wide settings, read from the environment once (tests clear the cache)."""
    try:
        return Settings()
    except ValidationError as exc:
        raise _config_error(exc) from None


def assert_safe_to_start(settings: Settings | None = None) -> None:
    """Raise `ConfigError` listing every unsafe setting (by name), then log a warning for
    each risky one (`startup_warnings`). Called at app startup."""
    settings = settings or get_settings()
    problems = settings.startup_problems()
    if problems:
        raise ConfigError("refusing to start: " + "; ".join(problems))
    for warning in settings.startup_warnings():
        logger.warning("%s", warning)
