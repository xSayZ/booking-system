"""All configuration, from the environment, in one `Settings` object (P0-6).

Env var names are the upper-cased field names (`SECRET_KEY`, `TENANT_DB_MASTER_SECRET`, ...).
`APP_ENV` is `production` unless set to `development`: a missing setting never makes a
deployment less safe. Development may fall back to convenient defaults; production refuses
them (`startup_problems`, checked by the app at startup and by the tenancy tools).

Error messages name variables, never their values: `hide_input_in_errors` keeps secrets and
URLs with passwords out of validation errors, and our own checks only print names.
"""

from collections.abc import Mapping
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

MIN_SECRET_BYTES = 32  # HMAC keys: PyJWT warns below this for HS256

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

    # Auth. No default: production must set it (development falls back to DEV_SECRET_KEY).
    secret_key: str | None = Field(default=None, repr=False)
    # Scheme and port of links in emails; the host is always the tenant's (resolver).
    base_url: str = "http://localhost:3000"
    # Comma-separated origins allowed cross-origin with credentials. Empty (default) = no
    # CORS at all: the browser reaches the API same-origin via the tenant's host (ADR 0001).
    cors_origins: str = ""

    redis_url: str = Field(default="redis://redis:6379", repr=False)  # may hold a password

    # Email. STARTTLS is on unless explicitly disabled (dev Mailhog doesn't support it).
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_user: str = Field(default="", repr=False)
    smtp_pass: str = Field(default="", repr=False)
    smtp_from: str = "noreply@example.com"
    smtp_starttls: bool = True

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
    def jwt_secret(self) -> str:
        """The JWT signing key. Raises `ConfigError` if missing, short, or (in production) a
        development default. Checked on every use, so a process that skips the app's startup
        check (a worker, `--lifespan off`) still can't sign with a published key."""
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
            _ = self.jwt_secret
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
        if self.is_production and self.smtp_host and not self.smtp_starttls:
            # Magic links are bearer credentials: never send them in plaintext.
            problems.append("SMTP_STARTTLS must be on in production")
        if self.is_production:
            problems.extend(self.production_secret_problems())
        return problems

    def production_secret_problems(self) -> list[str]:
        """Dev defaults that production refuses (APP_ENV is not development)."""
        # SECRET_KEY: checked by `jwt_secret` (also outside startup).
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
    """Raise `ConfigError` listing every unsafe setting (by name). Called at app startup."""
    problems = (settings or get_settings()).startup_problems()
    if problems:
        raise ConfigError("refusing to start: " + "; ".join(problems))
