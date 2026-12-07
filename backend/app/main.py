from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.availability import router as availability_router
from app.api.bookings import router as bookings_router
from app.api.locations import router as locations_router
from app.api.resources import router as resources_router
from app.api.rooms import router as rooms_router
from app.api.users import router as users_router
from app.api.windows import router as windows_router
from app.core.config import Settings, assert_safe_to_start, get_settings
from app.core.csrf import CSRF_HEADER, CSRFHeaderMiddleware
from app.tenancy.control_db import assert_control_role_is_read_only
from app.tenancy.registry import dispose_engine_registry, get_engine_registry


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Refuse to start with weak, missing or development-default secrets (raises ConfigError).
    assert_safe_to_start()
    # Refuse to start without a strong TENANT_DB_MASTER_SECRET (raises TenantConfigError).
    get_engine_registry()
    # ... or with a control-plane role that could write it (raises ControlPlaneConfigError).
    await assert_control_role_is_read_only()
    yield
    await dispose_engine_registry()


def configure_cors(app: FastAPI, settings: Settings) -> None:
    """Allow exactly the CORS_ORIGINS (never `*`: requests carry credentials). None = no CORS."""
    if origins := settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Content-Type", CSRF_HEADER],
        )


app = FastAPI(
    title="Booking System API",
    version="0.1.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
    swagger_ui_init_oauth={},
    swagger_ui_parameters={"persistAuthorization": True},
    lifespan=lifespan,
)

# By default no CORS: the browser reaches the API same-origin via the tenant's host (`/api` is
# proxied by the Nuxt dev server / nginx with the original Host header). See ADR 0001.
# CORS_ORIGINS opts specific origins in (never `*`: requests carry credentials).
# Unsafe methods need the X-Requested-With header (CSRF, ADR 0003). Added before CORS, so
# CORS is the outer layer and answers preflights (OPTIONS is a safe method anyway).
app.add_middleware(CSRFHeaderMiddleware)
configure_cors(app, get_settings())

app.include_router(auth_router)
app.include_router(users_router)
app.include_router(rooms_router)
app.include_router(locations_router)
app.include_router(resources_router)
app.include_router(bookings_router)
app.include_router(windows_router)
app.include_router(availability_router)
app.include_router(admin_router)


@app.get("/api/health")
async def health():
    # Tenantless on purpose: works on any host (load balancer / uptime checks).
    return {"status": "ok"}
