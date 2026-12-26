"""Cloudflare Turnstile bot check for sign-up, login, the login
challenge, resend and password-reset requests.

The browser solves the widget and sends its one-time token with the
form; this module redeems it at Cloudflare's siteverify endpoint before
the real handler runs. It fails closed: a missing token, a network
error, a non-2xx reply, an unexpected action or hostname all reject the
request.

Configuration (app/config.py):
- TURNSTILE_SECRET: the widget's secret. Empty = check disabled (local
  dev and tests), in which case the frontend shows no widget either.
  Required in production: create_app refuses to start without it.
- TURNSTILE_HOSTNAMES: comma-separated frontend hostnames the token must
  come from. A production value must never contain localhost.
- TURNSTILE_CHALLENGE_SECRET: the secret of a SEPARATE widget used only
  for the per-account login challenge (F22). Configure that widget in
  Cloudflare as "Managed" (may ask the visitor to interact), and the base
  widget (TURNSTILE_SECRET) as "Invisible"/"Non-interactive", so a
  challenge costs more to solve than the ordinary check. Challenge
  tokens are redeemed only with this secret, so a token from the base
  widget never passes it. Required in production (and must differ from
  TURNSTILE_SECRET); outside production it falls back to TURNSTILE_SECRET.

Cloudflare's published test keys (always pass, hostname "example.com",
no action) are accepted only outside production.
"""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable

from flask import current_app, request

from app.errors import APIError

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_MAX_TOKEN_LENGTH = 2048
_TIMEOUT_SECONDS = 10


def _reject() -> APIError:
    return APIError(
        "The security check didn't pass. Please try again.",
        status_code=403,
        code="BOT_CHECK_FAILED",
    )


def _client_ip() -> str | None:
    # remote_addr, not the raw X-Forwarded-For header: the header's first
    # entry is whatever the client chose to send. app/proxy.py already
    # resolves the real visitor IP from trusted proxy hops.
    return request.remote_addr


def _siteverify(secret: str, token: str, remote_ip: str | None) -> dict:
    fields = {"secret": secret, "response": token}
    if remote_ip:
        fields["remoteip"] = remote_ip
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        SITEVERIFY_URL, data=body, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    with urllib.request.urlopen(req, timeout=_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode())


def turnstile_enabled() -> bool:
    return bool(current_app.config.get("TURNSTILE_SECRET", ""))


def require_turnstile(
    token: object,
    expected_action: str,
    rejection: Callable[[], APIError] = _reject,
    *,
    challenge: bool = False,
) -> None:
    """No-op when Turnstile isn't configured; otherwise raises a 403
    APIError (from `rejection`, BOT_CHECK_FAILED by default) unless
    Cloudflare confirms this exact token, action and hostname. With
    challenge=True the token is redeemed with the challenge widget's
    secret. Call before any of the handler's own work."""
    config = current_app.config
    secret = config.get("TURNSTILE_SECRET", "")
    if not secret:
        return
    if challenge:
        secret = config.get("TURNSTILE_CHALLENGE_SECRET", "") or (
            "" if config.get("ENV_NAME") == "production" else secret
        )
        if not secret:
            raise rejection()

    hostnames = {h.strip() for h in config.get("TURNSTILE_HOSTNAMES", "").split(",") if h.strip()}
    if not isinstance(token, str) or not token or len(token) > _MAX_TOKEN_LENGTH or not hostnames:
        raise rejection()

    try:
        result = _siteverify(secret, token, _client_ip())
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        current_app.logger.warning("Turnstile siteverify unreachable or invalid response; rejecting.")
        raise rejection()

    is_test_key = bool((result.get("metadata") or {}).get("result_with_testing_key"))
    if is_test_key and config.get("ENV_NAME") == "production":
        raise rejection()
    action_ok = result.get("action") == expected_action or (is_test_key and not result.get("action"))
    if result.get("success") is not True or not action_ok or result.get("hostname") not in hostnames:
        raise rejection()
