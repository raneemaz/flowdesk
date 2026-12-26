import hmac
import uuid
from functools import wraps

from flask import current_app, g, request, session

from app.auth.guards import session_is_revoked
from app.auth.service import password_fingerprint
from app.errors import APIError
from app.extensions import db
from app.models import User, UserStatus


def login_required(view):
    """Loads the current user from the session into g.current_user, or
    raises 401. Session-cookie presence is never trusted as authorization
    by itself - the user_id it names must still exist and be active."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        user = None
        raw_user_id = session.get("user_id")
        # A session ended for good (too many wrong current passwords,
        # app/auth/guards.py) stays dead even if a concurrent request
        # re-saved its old data under the same id.
        if raw_user_id and session_is_revoked():
            session.clear()
            raise APIError("Authentication required.", status_code=401, code="UNAUTHENTICATED")
        if raw_user_id:
            try:
                user_id = uuid.UUID(raw_user_id)
            except ValueError:
                user_id = None
            if user_id is not None:
                user = db.session.get(User, user_id)

        if user is None:
            raise APIError("Authentication required.", status_code=401, code="UNAUTHENTICATED")

        # Re-checked on every request, not just at login: a session
        # created while the account was active must stop working as soon
        # as the account is suspended/deactivated, not just block future
        # logins. This is exactly what a revocable (Redis-backed) session
        # is for.
        if user.status != UserStatus.ACTIVE:
            raise APIError("Authentication required.", status_code=401, code="UNAUTHENTICATED")

        # Section 35 open decision #2: an address nobody has confirmed
        # can't be used. Accounts are normally created only by
        # confirming (app/auth/verification.py); this also covers any
        # created some other way.
        if current_app.config["EMAIL_VERIFICATION_REQUIRED"] and user.email_verified_at is None:
            raise APIError("Authentication required.", status_code=401, code="UNAUTHENTICATED")

        # A session from before the latest password change is dead - so
        # changing a password signs out every other device. Sessions that
        # predate this check carry no fingerprint and must sign in again.
        stored = session.get("pw_fp")
        if not stored or not hmac.compare_digest(stored, password_fingerprint(user)):
            session.clear()
            raise APIError("Authentication required.", status_code=401, code="UNAUTHENTICATED")

        g.current_user = user
        return view(*args, **kwargs)

    return wrapped


def csrf_protect(view):
    """Double-submit CSRF check for state-changing requests on an
    authenticated session. Must sit *inside* login_required (run after
    it) so a session actually exists to compare against."""

    @wraps(view)
    def wrapped(*args, **kwargs):
        expected = session.get("csrf_token")
        provided = request.headers.get("X-CSRF-Token")

        if not expected or not provided or not _constant_time_eq(expected, provided):
            raise APIError("Missing or invalid CSRF token.", status_code=403, code="CSRF_TOKEN_INVALID")

        return view(*args, **kwargs)

    return wrapped


def _constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a, b)
