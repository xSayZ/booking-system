from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.availability import router as availability_router
from app.api.bookings import router as bookings_router
from app.api.locations import router as locations_router
from app.api.resources import router as resources_router
from app.api.rooms import router as rooms_router
from app.api.users import router as users_router
from app.api.windows import router as windows_router
from app.tenancy.control_db import assert_control_role_is_read_only
from app.tenancy.registry import dispose_engine_registry, get_engine_registry


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Refuse to start without a strong TENANT_DB_MASTER_SECRET (raises TenantConfigError).
    get_engine_registry()
    # ... or with a control-plane role that could write it (raises ControlPlaneConfigError).
    await assert_control_role_is_read_only()
    yield
    await dispose_engine_registry()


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

# No CORS: the browser reaches the API same-origin via the tenant's host (`/api` is
# proxied by the Nuxt dev server / nginx with the original Host header). See ADR 0001.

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
