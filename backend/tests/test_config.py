"""P0-6: one `Settings` object, startup refusal of weak secrets, no SQL echo, CORS from config,
SMTP STARTTLS, and no personal data from the email fallback."""

import ast
import logging
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import URL

import app.main as main_module
from app.core import email as email_module
from app.core import rate_limit
from app.core.config import (
    DEV_SECRET_KEY,
    ConfigError,
    Settings,
    assert_safe_to_start,
    get_settings,
)
from app.main import configure_cors, lifespan
from app.tenancy import registry as registry_module
from app.tenancy.control_db import control_engine
from app.tenancy.credentials import TenantConfigError, load_tenant_db_settings
from app.tenancy.provisioning import ProvisioningError, control_app_credentials
from app.tenancy.registry import _default_engine_factory

APP_DIR = Path(__file__).resolve().parents[1] / "app"

STRONG_KEY = "k" * 32
STRONG_MASTER = "m" * 32
# Production also needs SMTP_HOST (P0-9: magic link is the only login).
STRONG = {
    "SECRET_KEY": STRONG_KEY,
    "TENANT_DB_MASTER_SECRET": STRONG_MASTER,
    "SMTP_HOST": "smtp.example.se",
}
DEV = {"APP_ENV": "development"}
# Dev defaults published in this repo (code, infra/.env.example, compose): production refuses them.
OLD_DEFAULT_KEY = "change-me-in-production"  # gitleaks:allow
ENV_EXAMPLE_KEY = "change-me-to-a-long-random-string"  # gitleaks:allow
DEV_MASTER_SECRET = "dev-only-tenant-db-master-secret-not-for-prod"  # gitleaks:allow
DEV_CONTROL_PASSWORD = "dev-only-control-app-password"  # gitleaks:allow


def _problems(env: dict[str, str]) -> list[str]:
    return Settings.from_env(env).startup_problems()


# --------------------------------------------------------------------------- startup refusal


def test_app_env_defaults_to_production():
    assert Settings.from_env({}).is_production
    assert not Settings.from_env(DEV).is_production


@pytest.mark.parametrize(
    "override",
    [
        {"SECRET_KEY": None},  # missing
        {"SECRET_KEY": ""},
        {"SECRET_KEY": "s" * 31},  # one byte short
        {"SECRET_KEY": OLD_DEFAULT_KEY},  # old code default
        {"SECRET_KEY": ENV_EXAMPLE_KEY},  # infra/.env.example
        {"SECRET_KEY": DEV_SECRET_KEY},
        {"TENANT_DB_MASTER_SECRET": None},
        {"TENANT_DB_MASTER_SECRET": "m" * 31},
        {"TENANT_DB_MASTER_SECRET": DEV_MASTER_SECRET},
        {"CONTROL_APP_DB_PASSWORD": DEV_CONTROL_PASSWORD},
        {
            "CONTROL_DATABASE_URL": (
                f"postgresql+asyncpg://control_app:{DEV_CONTROL_PASSWORD}@db/booking_control"
            )
        },
    ],
)
def test_production_refuses_weak_or_default_secrets(override):
    env = {**STRONG, **override}
    env = {k: v for k, v in env.items() if v is not None}
    problems = _problems(env)
    (name,) = override
    assert problems and all(name in problem for problem in problems)
    with pytest.raises(ConfigError) as exc:
        assert_safe_to_start(Settings.from_env(env))
    # Names only: the rejected value never appears in the error.
    for value in override.values():
        if value:
            assert value not in str(exc.value)


def test_production_accepts_strong_secrets():
    assert _problems(STRONG) == []
    assert_safe_to_start(Settings.from_env(STRONG))
    assert Settings.from_env(STRONG).signing_key == STRONG_KEY


def test_development_allows_dev_defaults_but_not_short_secrets():
    dev_defaults = {
        **DEV,
        "TENANT_DB_MASTER_SECRET": DEV_MASTER_SECRET,
        "CONTROL_APP_DB_PASSWORD": DEV_CONTROL_PASSWORD,
    }
    settings = Settings.from_env(dev_defaults)  # SECRET_KEY unset
    assert settings.startup_problems() == []
    assert settings.signing_key == DEV_SECRET_KEY
    assert _problems({**dev_defaults, "SECRET_KEY": ENV_EXAMPLE_KEY}) == []
    assert _problems({**dev_defaults, "SECRET_KEY": "short"}) == [
        "SECRET_KEY must be set to at least 32 bytes"
    ]


def test_missing_secret_key_cannot_be_used_in_production():
    with pytest.raises(ConfigError, match="SECRET_KEY"):
        _ = Settings.from_env({}).signing_key


@pytest.mark.parametrize("key", [ENV_EXAMPLE_KEY, DEV_SECRET_KEY])
def test_dev_secret_key_cannot_be_used_in_production_even_without_startup(monkeypatch, key):
    """A process that skips the lifespan (worker, `--lifespan off`) still can't use it."""
    with pytest.raises(ConfigError, match="SECRET_KEY is a development default"):
        _ = Settings.from_env({**STRONG, "SECRET_KEY": key}).signing_key
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("SECRET_KEY", key)
    with pytest.raises(ConfigError, match="development default"):
        rate_limit.pseudonymise(uuid.uuid4(), "a@example.org")
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    assert rate_limit.pseudonymise(uuid.uuid4(), "a@example.org")


@pytest.mark.parametrize(
    ("env", "refused"),
    [
        ({"SMTP_HOST": "smtp.example.se", "SMTP_STARTTLS": "false"}, True),
        ({"SMTP_HOST": "smtp.example.se", "SMTP_STARTTLS": "true"}, False),
        ({"SMTP_HOST": "smtp.example.se"}, False),  # on by default
        ({"SMTP_STARTTLS": "false", "SMTP_USE_TLS": "true"}, False),  # implicit TLS
        ({"SMTP_HOST": "", "SMTP_STARTTLS": "false", "ALLOW_NO_SMTP": "true"}, False),  # no mail
        ({**DEV, "SMTP_HOST": "mailhog", "SMTP_STARTTLS": "false"}, False),
    ],
)
def test_production_refuses_smtp_without_starttls(env, refused):
    """Magic links are bearer credentials: production never sends them in plaintext."""
    problems = _problems({**STRONG, **env})
    expected = ["SMTP_STARTTLS must be on in production (or SMTP_USE_TLS)"] if refused else []
    assert problems == expected


def test_invalid_values_are_reported_by_name_without_the_value():
    with pytest.raises(ConfigError, match="APP_ENV") as exc:
        Settings.from_env({"APP_ENV": "prod-hunter2"})
    assert "hunter2" not in str(exc.value)
    with pytest.raises(ConfigError, match="SMTP_PORT") as exc:
        Settings.from_env({"SMTP_PORT": "hunter2"})
    assert "hunter2" not in str(exc.value)


def test_get_settings_reports_invalid_environment_as_config_error(monkeypatch):
    monkeypatch.setenv("TENANT_DB_PORT", "not-a-port-hunter2")
    with pytest.raises(ConfigError, match="TENANT_DB_PORT") as exc:
        get_settings()
    assert "hunter2" not in str(exc.value)


def test_secrets_are_not_in_repr():
    settings = Settings.from_env(
        {
            **STRONG,
            "SMTP_PASS": "smtp-pass-hunter2",
            "SMTP_USER": "smtp-user-hunter2",
            "REDIS_URL": "redis://:redis-pw-hunter2@redis:6379/0",  # gitleaks:allow
            "CONTROL_DATABASE_URL": "postgresql+asyncpg://control_app:url-pw-hunter2@db/c",
        }
    )
    assert "hunter2" not in repr(settings)
    assert STRONG_KEY not in repr(settings) and STRONG_MASTER not in repr(settings)


async def test_app_refuses_to_boot_in_production_with_a_default_secret(monkeypatch):
    """The lifespan checks settings first: nothing (registry, control plane) is touched."""
    touched: list[str] = []

    async def _read_only() -> None:
        touched.append("control plane")

    monkeypatch.setattr(main_module, "assert_control_role_is_read_only", _read_only)
    monkeypatch.setattr(registry_module, "_registry", None)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("SECRET_KEY", ENV_EXAMPLE_KEY)
    monkeypatch.setenv("TENANT_DB_MASTER_SECRET", STRONG_MASTER)
    monkeypatch.setenv("SMTP_HOST", "smtp.example.se")
    with pytest.raises(ConfigError, match="SECRET_KEY is a development default"):
        async with lifespan(main_module.app):
            pass
    assert touched == [] and registry_module._registry is None

    monkeypatch.setenv("SECRET_KEY", STRONG_KEY)
    get_settings.cache_clear()
    async with lifespan(main_module.app):
        assert touched == ["control plane"]


def test_production_without_trusted_proxy_hops_warns_but_starts(caplog):
    """P0-7 review: behind nginx with TRUSTED_PROXY_HOPS=0 a whole tenant shares one per-IP
    magic-link bucket. Warn (staging may run without a proxy), don't refuse."""
    with caplog.at_level(logging.WARNING, logger="app.core.config"):
        assert_safe_to_start(Settings.from_env(STRONG))
    [record] = [r for r in caplog.records if "TRUSTED_PROXY_HOPS" in r.getMessage()]
    assert record.levelno == logging.WARNING
    assert STRONG_KEY not in caplog.text and STRONG_MASTER not in caplog.text

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="app.core.config"):
        assert_safe_to_start(Settings.from_env({**STRONG, "TRUSTED_PROXY_HOPS": "1"}))
        assert_safe_to_start(Settings.from_env({**STRONG, **DEV}))
    assert "TRUSTED_PROXY_HOPS" not in caplog.text


def test_per_ip_magic_link_limit_allows_a_hospital_behind_one_nat():
    """Many staff share one public IP: the per-IP default must not lock them out."""
    settings = Settings.from_env({})
    assert settings.magic_link_rate_per_ip >= 300
    assert settings.magic_link_rate_per_email == 5


def test_tenancy_tools_refuse_dev_master_secret_in_production():
    dev_secret = {"TENANT_DB_MASTER_SECRET": DEV_MASTER_SECRET}
    with pytest.raises(TenantConfigError, match="development default"):
        load_tenant_db_settings(Settings.from_env(dev_secret))
    assert load_tenant_db_settings(Settings.from_env({**DEV, **dev_secret})).host == "db"


def test_control_app_migration_refuses_dev_password_in_production(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("CONTROL_APP_DB_PASSWORD", DEV_CONTROL_PASSWORD)
    with pytest.raises(ProvisioningError, match="development default"):
        control_app_credentials()
    monkeypatch.setenv("APP_ENV", "development")
    get_settings.cache_clear()
    assert control_app_credentials()[1] == DEV_CONTROL_PASSWORD


# --------------------------------------------------------------------------- SQL echo


def test_engines_never_echo_sql():
    url = URL.create("postgresql+asyncpg", username="u", host="h", database="d")
    assert _default_engine_factory(url).echo is False
    assert control_engine.echo is False


def test_no_echo_true_anywhere_in_app():
    """SQL echo logs statement parameters, i.e. personal data."""
    offenders = []
    for path in APP_DIR.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.keyword) and node.arg in ("echo", "echo_pool"):
                if not (isinstance(node.value, ast.Constant) and node.value.value is False):
                    offenders.append(f"{path.relative_to(APP_DIR)}:{node.value.lineno}")
    assert offenders == []


# --------------------------------------------------------------------------- CORS


def test_cors_origins_parsing():
    assert Settings.from_env({}).cors_origin_list == []
    origins = " https://boka.region-x.se, http://localhost:3000/ ,"
    assert Settings.from_env({"CORS_ORIGINS": origins}).cors_origin_list == [
        "https://boka.region-x.se",
        "http://localhost:3000",
    ]


@pytest.mark.parametrize(
    "bad",
    [
        "*",
        "https://a.example.se,*",
        "https://*.example.se",
        "https://a.example.se/path",
        "ftp://a.example.se",
        "a.example.se",
        "https://user:pw@a.example.se",
    ],
)
def test_cors_origins_reject_wildcards_and_non_origins(bad):
    settings = Settings.from_env({"CORS_ORIGINS": bad})
    with pytest.raises(ConfigError, match="CORS_ORIGINS"):
        _ = settings.cors_origin_list
    assert any("CORS_ORIGINS" in p for p in settings.startup_problems())


async def _preflight(cors_origins: str, origin: str):
    app = FastAPI()

    @app.get("/api/ping")
    async def ping():
        return {}

    configure_cors(app, Settings.from_env({"CORS_ORIGINS": cors_origins}))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
        return await client.options(
            "/api/ping",
            headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
        )


async def test_cors_allows_only_configured_origins_with_credentials():
    allowed = await _preflight("https://boka.example.se", "https://boka.example.se")
    assert allowed.headers["access-control-allow-origin"] == "https://boka.example.se"
    assert allowed.headers["access-control-allow-credentials"] == "true"

    other = await _preflight("https://boka.example.se", "https://evil.example")
    assert "access-control-allow-origin" not in other.headers

    none = await _preflight("", "https://boka.example.se")  # default: no CORS at all
    assert "access-control-allow-origin" not in none.headers


# --------------------------------------------------------------------------- email


@pytest.fixture
def sent(monkeypatch) -> list[dict]:
    calls: list[dict] = []

    async def _send(message, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(email_module.aiosmtplib, "send", _send)
    return calls


async def test_smtp_starttls_is_on_by_default(monkeypatch, sent):
    monkeypatch.setenv("SMTP_HOST", "smtp.example.se")
    monkeypatch.delenv("SMTP_STARTTLS", raising=False)
    monkeypatch.delenv("SMTP_USER", raising=False)
    monkeypatch.delenv("SMTP_PASS", raising=False)
    await email_module.send_email("someone@example.se", "s", "<p>x</p>")
    assert sent[0]["start_tls"] is True
    assert sent[0]["hostname"] == "smtp.example.se"
    assert sent[0]["username"] is None and sent[0]["password"] is None  # no AUTH


async def test_smtp_starttls_can_be_disabled_for_mailhog(monkeypatch, sent):
    monkeypatch.setenv("SMTP_HOST", "mailhog")
    monkeypatch.setenv("SMTP_PORT", "1025")
    monkeypatch.setenv("SMTP_STARTTLS", "false")
    await email_module.send_email("someone@example.se", "s", "<p>x</p>")
    assert (sent[0]["start_tls"], sent[0]["port"]) == (False, 1025)


async def test_email_fallback_without_smtp_has_no_personal_data(monkeypatch, sent, capsys, caplog):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    recipient, token = "anna.andersson@region-x.se", "magic-token-hunter2"
    with caplog.at_level(logging.DEBUG):
        await email_module.send_magic_link(recipient, token, "https://boka.region-x.se")
    out = capsys.readouterr()
    logged = caplog.text + "".join(str(r.args) for r in caplog.records)
    for text in (out.out, out.err, logged):
        assert recipient not in text and "anna" not in text
        assert token not in text and "auth/callback" not in text
    assert out.out == "" and out.err == ""
    assert "SMTP_HOST is not set" in caplog.text
    assert sent == []
