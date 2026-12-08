# ADR 0003: Sessions in an httpOnly cookie, backed by Redis

**Status:** Accepted · **Date:** 2026-12-07 · Lead decision (P0-7)

## Context
After the magic-link exchange the backend issued a 7-day HS256 JWT. The SPA kept it in
`localStorage` and sent it as `Authorization: Bearer`. Problems:
- any XSS can read `localStorage` and exfiltrate a credential that works for a week from
  anywhere;
- a JWT can't be revoked: there was no logout, and removing a staff member (offboarding)
  didn't end their access until the token expired;
- the lifetime was long for a shared-workstation healthcare setting.

The API is same-origin (ADR 0001: the SPA calls relative `/api/...` on the tenant's own host,
no CORS by default), so a cookie is the natural credential.

## Decision
**An opaque, server-side session in Redis, referenced by an httpOnly cookie.**

- **Session ID:** `secrets.token_urlsafe(32)` (32 random bytes). Only its SHA-256 is stored:
  `t:{tenant_id}:session:{sha256(id)}` (hard rule 1: Redis keys carry the tenant). The value is
  `{"user_id", "created_at"}` (UTC, ISO 8601). Someone who can read Redis can't use what they
  read as a cookie.
- **Lifetime: absolute 8 h from login**, never extended by use. The Redis TTL is set once at
  creation, and every lookup also checks `created_at` (so a lost or changed TTL can't keep a
  session alive). The cookie's `Max-Age` is 8 h too.
- **Cookie:** `__Host-session`, `HttpOnly; Secure; SameSite=Lax; Path=/`, no `Domain`. The
  `__Host-` prefix makes browsers refuse it unless it is Secure, host-only and `Path=/`, so it
  is never shared between tenant hostnames (even sibling subdomains) and can't be planted by
  a sibling subdomain.
  **Development** (`APP_ENV=development`, plain `http://demo.localhost`) can't set `Secure` or
  `__Host-` cookies, so it uses `dev_session` without `Secure`. The name and flag come from
  `Settings` (`session_cookie_name`, `session_cookie_secure`); production (the default when
  `APP_ENV` is unset) never sets nor reads the development name.
- **Tenant binding:** sessions are looked up under the tenant resolved from `Host`
  (ADR 0001). A session created on tenant A's host doesn't exist under B's prefix: on B it is
  a 401 by construction, even for a user ID that also exists in B's database.
- **Only the cookie authenticates.** `Authorization: Bearer` is ignored (401 without a
  cookie). No JWTs are issued any more; PyJWT is removed. `SECRET_KEY` stays: it keys the
  rate-limit hashes (below).
- **Endpoints:**
  - `POST /api/auth/magic-link/exchange` with `{"token": ...}` in the JSON body creates the
    session, sets the cookie and returns the user (the `/api/users/me` shape); no credential
    in the response body. A session cookie the browser already had is revoked first. The
    emailed link points at the SPA route `/auth/callback?token=...`, which makes this call.
    It is a POST, not a GET, against **login CSRF**: SameSite=Lax sends cookies on top-level
    GET navigations and the CSRF check skips GET, so a GET exchange would let an attacker
    lure a colleague to a URL with the attacker's own unredeemed token and sign them in as
    the attacker. As a POST it needs `X-Requested-With` (below). `GET` on the old path
    `/api/auth/magic-link/{token}` no longer exists.
  - `POST /api/auth/logout` (role `user`) deletes the Redis session and clears the cookie
    (`Max-Age=0`, same attributes). 204.
  - `GET /api/users/me` returns the signed-in user; the SPA calls it on load.
  - A 401 caused by a cookie that names no live session also clears the cookie.
- **Revocation / offboarding:** logout deletes the session. Every request re-reads the user
  from the tenant DB, so a deleted user loses access on the next request; a suspended tenant
  is a 404 (ADR 0001). "Sign out everywhere" for one user (a per-user session index) is not
  built yet.

### CSRF: a required custom header
SameSite=Lax keeps the cookie off cross-site subresource requests and POSTs. On top of that,
**every request with an unsafe method (anything but GET, HEAD, OPTIONS) must carry a non-empty
`X-Requested-With` header**, or a middleware answers 403 before routing
(`app/core/csrf.py`). The SPA sends `X-Requested-With: XMLHttpRequest` on every call
(`useApi`).

Why this rather than an `Origin` check: a cross-origin page can't add a custom header without
a CORS preflight, and the API answers preflights only for `CORS_ORIGINS` (empty by default);
HTML forms can't set headers at all. It doesn't depend on the backend knowing the public
scheme and port behind proxies (it sees `http` behind TLS termination, and the dev proxy
changes ports), and it doesn't break the explicit `CORS_ORIGINS` opt-in, whose origins are
trusted and may send the header. SameSite alone isn't enough: tenants on sibling subdomains
of one product domain are *same-site*, so Lax doesn't stop one tenant's origin from posting to
another's; the custom header does (cross-origin → preflight → refused).

### Magic-link rate limits
`POST /api/auth/magic-link` is limited per tenant, both **per client IP and per email
address**, fixed windows in Redis (`INCR`, TTL set on the first hit):
- defaults **300 per IP** and 5 per address per 15 minutes; configurable
  (`MAGIC_LINK_RATE_PER_IP`, `MAGIC_LINK_RATE_PER_EMAIL`, `MAGIC_LINK_RATE_WINDOW_SECONDS`);
- keys `t:{tenant_id}:ratelimit:magic-link:{ip|email}:{hmac}`, where the HMAC is
  HMAC-SHA256(`SECRET_KEY`, tenant ID + value) of the lower-cased address or the IP. No email
  or IP address appears in a key or a log line, and the hashes can't be recomputed from a
  list of addresses without the key, nor linked across tenants;
- the per-IP limit is deliberately generous: hospital and municipal networks put all their
  staff behind one NAT address, and a tight limit (an earlier draft had 20) would lock out a
  whole site at shift change. The per-address limit is what bounds mail bombing of one
  address; the per-IP limit only stops one client from sweeping many addresses quickly;
- over the limit: **429 with `Retry-After`** (seconds until the window resets). The check
  runs before the user lookup, so known and unknown addresses get the same 200 or 429.
- **Trade-off:** anyone can use up a victim's per-address allowance (5 requests) and delay
  their login by up to 15 minutes. Accepted: it doesn't grant access, and it bounds mail
  bombing of that address.

**Client IP and `X-Forwarded-For`.** By default (`TRUSTED_PROXY_HOPS=0`) the header is
ignored and the IP is the TCP peer, because a client can send any `X-Forwarded-For`. Behind
our own reverse proxies, set `TRUSTED_PROXY_HOPS` to their number: the N-th entry from the
right is used, which is what the outermost of our proxies saw; entries a client prepends
itself are never used. Without this setting behind nginx, every client shares the proxy's
IP, so the per-IP limit applies to everyone together (set it in P2-3). In production
(`APP_ENV` not `development`) with `TRUSTED_PROXY_HOPS=0`, the app logs a startup warning
(setting name only) so this can't ship unnoticed; it is a warning, not a refusal, because
staging may legitimately run without a proxy. Don't combine it with uvicorn's
`--forwarded-allow-ips='*'`.

## Alternatives considered
- **Short-lived JWT (≤ 8 h) + refresh token.** Rejected. It keeps a bearer credential readable
  by JavaScript (or needs the refresh token in a cookie anyway, so we'd have cookies *and*
  JWTs), and revocation needs a server-side denylist or refresh-token store, which is a
  session store with extra steps. Its main benefit, stateless verification across services,
  doesn't apply: one API, same-origin, and Redis is already required (locks, magic links).
- **Longer-lived JWT in an httpOnly cookie.** Fixes XSS exfiltration but not revocation.
- **Origin/Referer check for CSRF.** Workable, but see above (proxies, schemes, CORS
  opt-in); the custom header is simpler and testable.

## Consequences
- **+** No credential readable by JavaScript; logout is real; sessions end after 8 h; lookups
  are tenant-scoped like everything else in Redis.
- **+** The route-enumeration guard (ADR 0002) is unchanged: authentication still goes through
  `get_current_user` / `require_role`.
- **−** Redis is now on the request path of every authenticated call; if Redis is down, nobody
  is signed in (it was already required to log in and to book).
- **−** Every non-browser client must send the cookie and `X-Requested-With`. API clients
  for integrations (P2-6) will need their own credential type (e.g. scoped API keys).
- Users who were signed in with a JWT are signed out by the deploy and log in again.
