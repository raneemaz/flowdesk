"""Small Redis-backed counters for the auth flows.

All of them live in the same Redis as the sessions (SESSION_REDIS;
fakeredis in tests), under short-lived keys, and none of them is keyed
on anything an anonymous caller can create for free:

- the per-address email throttle and the failed-login counter are only
  touched after the request passed Turnstile (required in production)
  and schema validation, so every new key costs a solved bot check, and
  each key expires within an hour;
- the change-password and revoked-session keys exist only for
  authenticated sessions.

Emails and session ids are never stored in key names as-is: they are
HMAC-SHA256'd with the app's SECRET_KEY, so a Redis dump doesn't list
who tried to sign in.
"""

import hashlib
import hmac
import math
import time
from datetime import timedelta

from flask import current_app, session

from app.extensions import client_ip_key

_MAIL_PREFIX = "flowdesk:auth-mail:"
_LOGIN_FAIL_PREFIX = "flowdesk:login-fail:"
_LOGIN_NET_FAIL_PREFIX = "flowdesk:login-fail-net:"
_LOGIN_LAST_FAIL_PREFIX = "flowdesk:login-last-fail:"
_PW_GUESS_PREFIX = "flowdesk:pw-guess:"
_REVOKED_SESSION_PREFIX = "flowdesk:revoked-session:"

_MAIL_WINDOW_SECONDS = 3600
# How long a session's wrong-current-password count is remembered after
# the session was last used. Every authenticated request renews it
# (session_is_revoked), so a session that stays in use - the only kind
# that can keep guessing - never gets its count back; it only lapses
# well after an idle session would have expired anyway (7-day default).
_PW_GUESS_TTL_SECONDS = 30 * 24 * 3600


def _redis():
    return current_app.config["SESSION_REDIS"]


def _digest(value: str) -> str:
    key = (current_app.config.get("SECRET_KEY") or "").encode()
    return hmac.new(key, value.encode(), hashlib.sha256).hexdigest()


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


# ---- per-address email throttle (sign-up + resend) -----------------------
# Keys: flowdesk:auth-mail:<kind>:<address> and
# flowdesk:auth-mail:<kind>:<address>:<network>, one hour each. Kinds:
# "signup" (sign-up + resend) and "reset" (password reset), counted
# separately so sign-up spam can't hold up a reset email.


def _take_slot(key: str, limit: int) -> bool:
    # Fixed window: the first email starts it.
    pipe = _redis().pipeline()
    pipe.set(key, 0, ex=_MAIL_WINDOW_SECONDS, nx=True)
    pipe.incr(key)
    _, count = pipe.execute()
    return int(count) <= limit


def take_email_slot(email: str, kind: str) -> bool:
    """True if one more account email of this kind may go to this
    address in the current hour window.

    Two caps: VERIFICATION_EMAILS_PER_ADDRESS_PER_IP_PER_HOUR per
    (address, client network) - so one sender can't flood an inbox - and
    the higher VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR across everyone.
    The caps only limit how many emails are SENT: every email for an
    address carries the same still-valid link (app/auth/email_tokens.py),
    and using a link is never capped per address, so an owner who has
    received any one of them can always finish, however many requests
    others make for their address."""
    config = current_app.config
    address = _digest(normalize_email(email))
    base = f"{_MAIL_PREFIX}{kind}:{address}"
    per_sender_key = f"{base}:{_digest(client_ip_key())}"
    if not _take_slot(per_sender_key, config["VERIFICATION_EMAILS_PER_ADDRESS_PER_IP_PER_HOUR"]):
        return False
    return _take_slot(base, config["VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR"])


# ---- failed logins per account (F22) --------------------------------------


def _login_fail_key(email: str) -> str:
    return _LOGIN_FAIL_PREFIX + _digest(normalize_email(email))


def login_challenge_required(email: str) -> bool:
    """True once this email has had LOGIN_CHALLENGE_THRESHOLD failed
    logins inside the window, from any number of IPs. Unknown and known
    emails are treated the same, so this says nothing about whether an
    account exists."""
    raw = _redis().get(_login_fail_key(email))
    return raw is not None and int(raw) >= current_app.config["LOGIN_CHALLENGE_THRESHOLD"]


def _backoff_keys(email: str) -> tuple[str, str]:
    """Per-(email, client network) keys for the backoff: count and
    time of the last failure. Never shared across networks, so one
    network's failures can't delay another's attempts."""
    scope = f"{_digest(normalize_email(email))}:{_digest(client_ip_key())}"
    return _LOGIN_NET_FAIL_PREFIX + scope, _LOGIN_LAST_FAIL_PREFIX + scope


def record_failed_login(email: str) -> None:
    """Counts one failure for the email (all networks: drives the
    challenge) and for this (email, network) pair (drives the backoff),
    and (re)starts both windows, so they stay on for as long as the
    guessing continues."""
    window = current_app.config["LOGIN_CHALLENGE_WINDOW_SECONDS"]
    email_key = _login_fail_key(email)
    net_count_key, net_last_key = _backoff_keys(email)
    pipe = _redis().pipeline()
    pipe.incr(email_key)
    pipe.expire(email_key, window)
    pipe.incr(net_count_key)
    pipe.expire(net_count_key, window)
    pipe.set(net_last_key, repr(time.time()), ex=window)
    pipe.execute()


def login_retry_after(email: str) -> int:
    """Seconds this client network must still wait before its next
    login attempt for this email (0 = go ahead).

    Keyed on (email, client network) - IPv4 address or IPv6 /64 - not on
    the email alone: once THIS network has LOGIN_CHALLENGE_THRESHOLD
    failures for the email, each of its next attempts must come at least
    LOGIN_BACKOFF_BASE_SECONDS * 2^(failures - threshold) after its
    previous failure, capped at LOGIN_BACKOFF_MAX_SECONDS (30 s). Failures
    from other networks never delay it, so an attacker can't keep the
    owner waiting; across networks the per-email Managed challenge
    (login_challenge_required) is what slows guessing. A too-early attempt
    is not a failure and changes nothing."""
    config = current_app.config
    count_raw, last_raw = _redis().mget(*_backoff_keys(email))
    if count_raw is None or last_raw is None:
        return 0
    excess = int(count_raw) - config["LOGIN_CHALLENGE_THRESHOLD"]
    if excess < 0:
        return 0
    gap = min(config["LOGIN_BACKOFF_MAX_SECONDS"], config["LOGIN_BACKOFF_BASE_SECONDS"] * (2 ** min(excess, 16)))
    remaining = float(last_raw) + gap - time.time()
    return max(0, math.ceil(remaining))


# ---- change-password guessing with a stolen session (F24) -----------------


def _sid() -> str | None:
    return getattr(session, "sid", None)


def count_wrong_password_attempt() -> int:
    """Reserves one current-password attempt for this session and
    returns how many it has now used, before the password is checked -
    so concurrent requests can never get more than the allowed number
    of answers. The caller refunds it with clear_wrong_password_attempts()
    when the password turns out to be right. Fails closed: without a
    session id to count against, it reports the limit as exceeded."""
    sid = _sid()
    if not sid:
        return current_app.config["CHANGE_PASSWORD_MAX_WRONG_PER_SESSION"] + 1
    key = _PW_GUESS_PREFIX + _digest(sid)
    pipe = _redis().pipeline()
    pipe.incr(key)
    pipe.expire(key, _PW_GUESS_TTL_SECONDS)
    count, _ = pipe.execute()
    return int(count)


def clear_wrong_password_attempts() -> None:
    sid = _sid()
    if sid:
        _redis().delete(_PW_GUESS_PREFIX + _digest(sid))


def _revocation_ttl_seconds() -> int:
    """Outlives both the session data (whose TTL a late in-flight
    request can restart, up to the session lifetime) and the guess
    counter, with a day to spare."""
    lifetime = current_app.permanent_session_lifetime
    if not isinstance(lifetime, timedelta):
        lifetime = timedelta(seconds=int(lifetime))
    return max(int(lifetime.total_seconds()), _PW_GUESS_TTL_SECONDS) + 24 * 3600


def end_session_permanently() -> None:
    """Ends the current session so it can't come back.

    session.clear() alone is not enough: Flask-Session re-saves the
    session on every request (SESSION_REFRESH_EACH_REQUEST), so another
    request still in flight on the same cookie writes the old data back
    under the same id. The revocation marker is checked before EVERY
    request (clear_revoked_session, registered in app/__init__.py), which
    wipes such a revived copy before any handler sees it."""
    sid = _sid()
    if sid:
        _redis().set(_REVOKED_SESSION_PREFIX + _digest(sid), 1, ex=_revocation_ttl_seconds())
    session.clear()


def session_is_revoked() -> bool:
    """True if this session id was ended for good. A hit renews the
    marker, so a session someone keeps reviving stays dead for as long
    as they try. Also keeps the session's wrong-password count alive
    while it is in use."""
    sid = _sid()
    if not sid:
        return False
    digest = _digest(sid)
    key = _REVOKED_SESSION_PREFIX + digest
    redis_client = _redis()
    pipe = redis_client.pipeline(transaction=False)
    pipe.exists(key)
    pipe.expire(_PW_GUESS_PREFIX + digest, _PW_GUESS_TTL_SECONDS)
    revoked, _ = pipe.execute()
    if not revoked:
        return False
    redis_client.expire(key, _revocation_ttl_seconds())
    return True


def clear_revoked_session() -> None:
    """before_request hook for every route (health included). A session
    that carries data but was ended for good is emptied here; Flask-Session
    then deletes it at the end of the request instead of re-saving it.
    Empty (anonymous) sessions cost no Redis call."""
    if session and session_is_revoked():
        session.clear()
