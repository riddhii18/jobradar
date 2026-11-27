"""Protections that replace the login in laptop mode (LOGIN_REQUIRED=false).

With no login, the only thing standing between the API and other software on the laptop
is the browser. Two browser-based attacks matter, and each check stops one:

1. DNS rebinding: a malicious website makes its own domain resolve to 127.0.0.1, so the
   browser treats our API as "same origin" with that site and lets it read the responses.
   The browser still sends that site's domain in the Host header, so we only answer
   requests whose Host is localhost / 127.0.0.1.
2. Cross-site requests (CSRF): any website can make the browser POST to http://localhost
   (it just can't read the answer). For state-changing methods we reject requests that
   the browser marks as coming from another site (Origin / Sec-Fetch-Site headers).

When login is required (server mode) this middleware does nothing.
"""

from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.config import get_settings

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _host_name(host_header: str) -> str:
    """'localhost:80' -> 'localhost', '[::1]:80' -> '[::1]'."""
    host = host_header.strip().lower()
    if host.startswith("["):
        return host[: host.find("]") + 1]
    return host.split(":", 1)[0]


def allowed_hosts() -> set[str]:
    return {h.strip().lower() for h in get_settings().local_hosts.split(",") if h.strip()}


def check_request(method: str, host: str, origin: str | None, fetch_site: str | None) -> str:
    """Return '' if the request is allowed, else a short reason. Pure, for easy testing."""
    hosts = allowed_hosts()
    if _host_name(host) not in hosts:
        return "host not allowed"
    if method.upper() in UNSAFE_METHODS:
        if origin and origin != "null" and _host_name(urlsplit(origin).netloc) not in hosts:
            return "cross-site request"
        if origin == "null" or (fetch_site or "").lower() == "cross-site":
            return "cross-site request"
    return ""


class LocalGuardMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        if get_settings().login_required:
            return await call_next(request)
        reason = check_request(
            request.method,
            request.headers.get("host", ""),
            request.headers.get("origin"),
            request.headers.get("sec-fetch-site"),
        )
        if reason:
            return JSONResponse({"detail": f"Blocked: {reason}"}, status_code=403)
        return await call_next(request)
