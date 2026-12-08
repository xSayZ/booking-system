# ADR 0002: Role-based authorization

**Status:** Accepted · **Date:** 2026-12-06

## Context
`User` has `is_admin` and `is_super_admin`, but no endpoint checks them. Several routes carry
`TODO: permission check`.

## Decision
- Roles, from most to least privileged: `super_admin` (vendor, cross-tenant), `admin`
  (tenant-wide), `user` (staff member). Location-scoped admins come later through
  `accessible_location_ids`.
- One dependency factory: `require_role("admin")` returns the user or raises 403. Routes
  declare it explicitly, and `/api/admin/*` routers declare it at the router level
  (`APIRouter(dependencies=[Depends(require_role("admin"))])`).
- Ownership rules (e.g. "the owner or an admin may cancel") live in the domain layer
  (`booking_engine`) and receive the user, so they can't be bypassed by another route.
- Authentication (updated in P0-7, ADR 0003): `get_current_user` reads the session cookie
  (only the cookie; `Authorization: Bearer` is ignored), looks the session up in Redis under
  the resolved tenant's prefix and loads the user from the tenant DB. No cookie, or one that
  names no live session, is a 401 (previously a missing Bearer header was a 403).
  `require_role` builds on it unchanged. `POST /api/auth/logout` requires `user`.
- A test enumerates every route, including those from included routers (`fastapi.routing.iter_route_contexts(app.routes)`; since FastAPI 0.16x, `app.routes` alone no longer lists them), and fails if any non-public route lacks an auth dependency.

## Consequences
Adding a route without a role becomes a CI failure, not a review comment.
