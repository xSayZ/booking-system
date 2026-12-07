"""CSRF protection for cookie sessions (ADR 0003).

Every request with an unsafe method (anything but GET, HEAD, OPTIONS) must carry a non-empty
`X-Requested-With` header, or it gets 403 before any route runs. A cross-site page can't
add a custom header without a CORS preflight, and the API answers no preflight unless an
origin is listed in CORS_ORIGINS (ADR 0001). HTML forms can't set headers at all. The
frontend sends the header on every API call (`useApi`). SameSite=Lax on the session cookie
is the first layer; this check also covers same-site, cross-origin attackers (another
tenant's subdomain is same-site), which SameSite doesn't stop.
"""

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

CSRF_HEADER = "X-Requested-With"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_HEADER_KEY = CSRF_HEADER.lower().encode()


class CSRFHeaderMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in SAFE_METHODS:
            if not any(k == _HEADER_KEY and v.strip() for k, v in scope["headers"]):
                response = JSONResponse(
                    {"detail": f"Missing {CSRF_HEADER} header"}, status_code=403
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
