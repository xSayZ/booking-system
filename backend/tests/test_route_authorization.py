"""Route enumeration guard (ADR 0002). Unit test: no database needed.

Every route must either be on the small public allowlist or depend on authentication.
Every /api/admin route must additionally require the admin role (or stricter).
Adding a route without a role requirement therefore fails CI.
"""

from collections.abc import Iterable, Iterator
from types import SimpleNamespace

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from starlette.routing import BaseRoute, Route

from app.core.dependencies import get_current_user, has_role, require_role
from app.main import app
from app.tenancy.resolver import get_tenant

# Keep these lists SMALL. Each entry is intentionally unauthenticated.
# API routes are allowlisted per (method, path): another method on the same path is NOT public.
PUBLIC_API_ROUTES = frozenset(
    {
        ("GET", "/api/health"),
        ("POST", "/api/auth/magic-link"),  # request a login link
        ("POST", "/api/auth/magic-link/exchange"),  # exchange a link token for a session cookie
    }
)
# Plain Starlette routes FastAPI adds for the API docs (GET/HEAD only, no handlers of ours).
PUBLIC_NON_API_PATHS = frozenset(
    {
        "/api/docs",
        "/docs/oauth2-redirect",  # Swagger UI OAuth helper page (FastAPI default path)
        "/api/redoc",
        "/api/openapi.json",
    }
)

ADMIN_PREFIX = "/api/admin"
ADMIN_ROLES = frozenset({"admin", "super_admin"})


def _calls(dependant: Dependant) -> Iterator[object]:
    for dep in dependant.dependencies:
        yield dep.call
        yield from _calls(dep)


def _flatten(routes: Iterable[BaseRoute]) -> list[RouteContext]:
    """Every route as served, with included routers expanded. In current FastAPI
    `app.routes` holds one opaque entry per `include_router()`; the effective route's
    `path`, `methods` and `dependant` include the router prefixes and dependencies."""
    return list(iter_route_contexts(list(routes)))


def _is_api(route: RouteContext) -> bool:
    return isinstance(route.original_route, APIRoute)


def _is_authenticated(route: RouteContext) -> bool:
    return any(
        call is get_current_user or getattr(call, "required_role", None)
        for call in _calls(route.dependant)
    )


def _is_admin(route: RouteContext) -> bool:
    return any(
        getattr(call, "required_role", None) in ADMIN_ROLES for call in _calls(route.dependant)
    )


def _violations(
    routes: Iterable[BaseRoute],
    public_api: frozenset[tuple[str, str]],
    public_non_api: frozenset[str] = frozenset(),
) -> list[str]:
    problems = []
    for route in _flatten(routes):
        path = route.path or repr(route.original_route)
        if not _is_api(route):
            if path not in public_non_api:
                problems.append(f"{path}: non-API route not on the public allowlist")
            continue
        is_admin_path = path == ADMIN_PREFIX or path.startswith(ADMIN_PREFIX + "/")
        # Check every method the route actually serves; one APIRoute may serve several.
        for method in sorted(route.methods):
            if (method, path) in public_api:
                if is_admin_path:
                    problems.append(
                        f"{method} {path}: admin route must not be on the public allowlist"
                    )
            elif is_admin_path and not _is_admin(route):
                problems.append(f"{method} {path}: admin route without require_role('admin')")
            elif not _is_authenticated(route):
                problems.append(f"{method} {path}: route without authentication")
    return problems


def test_every_route_declares_its_role():
    assert _violations(app.routes, PUBLIC_API_ROUTES, PUBLIC_NON_API_PATHS) == []


def test_public_allowlist_has_no_stale_entries():
    routes = _flatten(app.routes)
    api_pairs = {(method, r.path) for r in routes if _is_api(r) for method in r.methods}
    other_paths = {r.path for r in routes if not _is_api(r)}
    assert PUBLIC_API_ROUTES - api_pairs == set()
    assert PUBLIC_NON_API_PATHS - other_paths == set()


def test_admin_routes_exist():
    # Guards against the enumeration silently checking nothing (e.g. a prefix rename, or
    # a FastAPI upgrade that stops exposing included routes, as happened in P0-3).
    routes = _flatten(app.routes)
    admin_routes = [r for r in routes if _is_api(r) and r.path.startswith(ADMIN_PREFIX + "/")]
    assert len(admin_routes) >= 10


def test_enumeration_detects_missing_requirements():
    """Self-test: the guard flags unprotected routes on a throwaway app."""
    fake = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    async def handler():
        return {}

    async def user_handler(user=Depends(get_current_user)):
        return {}

    async def admin_handler(user=Depends(require_role("admin"))):
        return {}

    admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_role("admin"))])
    admin_router.add_api_route("/ok-router-level", handler)
    fake.include_router(admin_router)
    fake.add_api_route("/api/admin/ok-param", admin_handler)
    fake.add_api_route("/api/admin/only-authenticated", user_handler)
    fake.add_api_route("/api/admin/open", handler)
    fake.add_api_route("/api/things", handler)
    fake.add_api_route("/api/things/mine", user_handler)
    fake.add_api_route("/api/public", handler)
    # Allowlisted path, but an extra method on it: separate route, and same route.
    fake.add_api_route("/api/public", handler, methods=["DELETE"])
    fake.add_api_route("/api/public-multi", handler, methods=["GET", "POST"])
    fake.router.routes.append(Route("/raw", handler))
    fake.router.routes.append(Route("/docs-page", handler))

    public_api = frozenset({("GET", "/api/public"), ("GET", "/api/public-multi")})
    problems = _violations(fake.routes, public_api, frozenset({"/docs-page"}))

    assert sorted(problems) == sorted(
        [
            "GET /api/admin/only-authenticated: admin route without require_role('admin')",
            "GET /api/admin/open: admin route without require_role('admin')",
            "GET /api/things: route without authentication",
            "DELETE /api/public: route without authentication",
            "POST /api/public-multi: route without authentication",
            "/raw: non-API route not on the public allowlist",
        ]
    )
    allowlisted_admin = _violations(fake.routes, frozenset({("GET", "/api/admin/open")}))
    assert "GET /api/admin/open: admin route must not be on the public allowlist" in (
        allowlisted_admin
    )


# Routes that work on any host, without a resolved tenant (ADR 0001 §3). Keep this tiny.
TENANTLESS_API_ROUTES = frozenset({("GET", "/api/health")})


def _tenantless_violations(routes: Iterable[BaseRoute]) -> list[str]:
    problems = []
    for route in _flatten(routes):
        if not _is_api(route):
            continue  # docs pages: no handlers of ours, no tenant data
        for method in sorted(route.methods):
            if (method, route.path) in TENANTLESS_API_ROUTES:
                continue
            if not any(call is get_tenant for call in _calls(route.dependant)):
                problems.append(f"{method} {route.path}: route without get_tenant")
    return problems


def test_every_tenant_route_resolves_the_tenant():
    """Every API route except the tenantless allowlist depends on `get_tenant`, so an
    unknown or suspended host is a 404 there (and P0-2b's `get_db` can rely on it)."""
    assert _tenantless_violations(app.routes) == []


def test_tenant_enumeration_detects_missing_dependency():
    fake = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    async def handler():
        return {}

    async def user_handler(user=Depends(get_current_user)):
        return {}

    fake.add_api_route("/api/no-tenant", handler)
    fake.add_api_route("/api/via-user", user_handler)
    # Routes behind include_router() must be seen too (and router-level deps count).
    nested = APIRouter(prefix="/api/nested")
    nested.add_api_route("/no-tenant", handler)
    fake.include_router(nested)
    via_router = APIRouter(prefix="/api/via-router", dependencies=[Depends(get_tenant)])
    via_router.add_api_route("/ok", handler)
    fake.include_router(via_router)
    assert sorted(_tenantless_violations(fake.routes)) == [
        "GET /api/nested/no-tenant: route without get_tenant",
        "GET /api/no-tenant: route without get_tenant",
    ]


def test_require_role_rejects_unknown_roles():
    with pytest.raises(ValueError):
        require_role("owner")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("is_admin", "is_super_admin", "expected"),
    [
        (False, False, {"user"}),
        (True, False, {"user", "admin"}),
        (False, True, {"user", "admin", "super_admin"}),
        (True, True, {"user", "admin", "super_admin"}),
    ],
)
def test_role_hierarchy(is_admin, is_super_admin, expected):
    user = SimpleNamespace(is_admin=is_admin, is_super_admin=is_super_admin)
    held = {role for role in ("user", "admin", "super_admin") if has_role(user, role)}
    assert held == expected


def test_null_role_flags_mean_plain_user():
    # The DB columns are nullable; NULL must never grant a role.
    user = SimpleNamespace(is_admin=None, is_super_admin=None)
    assert has_role(user, "user")
    assert not has_role(user, "admin")
