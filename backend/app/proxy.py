"""Which client IP to believe behind reverse proxies (F10).

ProxyFix with a fixed hop count trusts the last N X-Forwarded-For
entries. With Cloudflare in front of Render (N=2), a client that skips
Cloudflare and calls the origin directly (the onrender.com hostname)
only passes through Render's one proxy - so the second-to-last entry,
which ProxyFix then believes, is whatever the client wrote itself, and
every per-IP limit can be dodged by changing that header.

The fix is to only trust the forwarded headers on requests that provably
came through Cloudflare: a Cloudflare Transform Rule adds a secret
header (TRUSTED_PROXY_SECRET, in TRUSTED_PROXY_SECRET_HEADER) to every
request it forwards, and a request without it is refused outright - the
origin only serves traffic that came through Cloudflare. The health
check path is exempt (Render's own health checks call the origin
directly); it is served without trusting any forwarded header.

Settings that would reopen the hole are refused at startup
(validate_proxy_settings).
"""

import hmac
import json

from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import API_PREFIX

_MIN_PRODUCTION_SECRET_LENGTH = 32
# Platform health probes call the origin directly (F-18: readiness too).
_EXEMPT_PATHS = frozenset({f"{API_PREFIX}/health", f"{API_PREFIX}/health/ready"})

_REFUSED_BODY = json.dumps(
    {
        "success": False,
        "error": {
            "code": "ORIGIN_NOT_ALLOWED",
            "message": "This server only accepts requests through its public address.",
            "details": {},
        },
    }
).encode()


def validate_proxy_settings(config_name: str, hops: int, secret: str) -> None:
    """Raises RuntimeError for proxy settings that would let a client
    choose its own IP (or put every client in one rate-limit bucket)."""
    if hops < 0:
        raise RuntimeError("TRUSTED_PROXY_HOPS must not be negative.")
    if secret and hops == 0:
        raise RuntimeError(
            "TRUSTED_PROXY_SECRET is set but TRUSTED_PROXY_HOPS is 0. Set TRUSTED_PROXY_HOPS to the number "
            "of proxies in front of the app (2 for Cloudflare + Render)."
        )
    if config_name != "production":
        return
    if hops >= 2 and not secret:
        raise RuntimeError(
            "TRUSTED_PROXY_HOPS >= 2 (Cloudflare in front of the host) requires TRUSTED_PROXY_SECRET: "
            "without it, a client that calls the origin directly can choose its own IP. "
            "See .env.example."
        )
    if secret and len(secret) < _MIN_PRODUCTION_SECRET_LENGTH:
        raise RuntimeError(f"TRUSTED_PROXY_SECRET must be at least {_MIN_PRODUCTION_SECRET_LENGTH} characters.")


class TrustedProxyMiddleware:
    """WSGI middleware: ProxyFix(x_for=hops, x_proto=hops), applied only
    to requests carrying the shared secret header when one is configured;
    other requests are refused with 403 (except the health check)."""

    def __init__(self, app, *, hops: int, secret: str = "", header_name: str = "X-Origin-Verify"):
        self.app = app
        self.proxied = ProxyFix(app, x_for=hops, x_proto=hops) if hops else app
        self.secret = secret.encode()
        self.environ_key = "HTTP_" + header_name.upper().replace("-", "_")

    def __call__(self, environ, start_response):
        # Removed in every case so it never reaches application code or logs.
        provided = environ.pop(self.environ_key, "")
        if not self.secret:
            return self.proxied(environ, start_response)
        if isinstance(provided, str) and provided and hmac.compare_digest(provided.encode("latin-1"), self.secret):
            return self.proxied(environ, start_response)
        if environ.get("PATH_INFO", "") in _EXEMPT_PATHS:
            return self.app(environ, start_response)
        start_response(
            "403 FORBIDDEN",
            [("Content-Type", "application/json"), ("Content-Length", str(len(_REFUSED_BODY)))],
        )
        return [_REFUSED_BODY]
