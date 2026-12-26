from flask import Blueprint, current_app, g, jsonify, request, session
from pydantic import ValidationError

from app.auth import guards
from app.auth.decorators import csrf_protect, login_required
from app.auth.schemas import (
    ChangePasswordRequest,
    LinkLookupRequest,
    LoginRequest,
    RegisterRequest,
    RequestPasswordResetRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    UpdateProfileRequest,
    VerifyEmailRequest,
)
from app.auth import password_reset, verification
from app.auth.password_reset import request_password_reset, reset_password
from app.auth.service import authenticate_user, create_session, destroy_session, password_fingerprint
from app.auth.turnstile import require_turnstile, turnstile_enabled
from app.auth.verification import confirm_registration, start_registration
from app.email import client as email_client
from app.email.client import EmailDeliveryError
from app.errors import APIError, validation_error_details
from app.extensions import db, limiter

auth_bp = Blueprint("auth", __name__)


# FD-064 (Section 13's "auth rate limiting" item). Per-IP (app.extensions's
# own `key_func=client_ip_key`, IPv6 grouped by /64). The unauthenticated
# auth routes are the only ones an anonymous caller can hit repeatedly
# for free: register (signup spam), login (credential brute-forcing; it
# also has the per-account challenge below), verify-email,
# resend-verification and the two password-reset routes. Limits are
# deliberately generous enough that no genuine user ever notices them in
# normal use, while still bounding an automated attempt to a trickle.
@auth_bp.route("/auth/register", methods=["POST"])
@limiter.limit("5 per hour")
def post_register():
    payload = request.get_json(silent=True)
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")

    # Bot check first, so automated sign-ups never reach validation or the
    # database. The token is not part of the account data.
    require_turnstile(payload.pop("turnstile_token", None) if isinstance(payload, dict) else None, "signup")

    try:
        data = RegisterRequest.model_validate(payload)
    except ValidationError as exc:
        raise APIError(
            "Validation failed",
            status_code=422,
            code="VALIDATION_ERROR",
            details=validation_error_details(exc),
        )

    if current_app.config["EMAIL_VERIFICATION_REQUIRED"]:
        # Email-first: the name and password are chosen on the
        # confirmation page by whoever opens the emailed link.
        extra = {
            field: "Choose this when you confirm your email."
            for field in ("name", "password")
            if getattr(data, field) is not None
        }
        if extra:
            raise APIError("Validation failed", status_code=422, code="VALIDATION_ERROR", details=extra)
    elif data.password is not None and not (data.name or "").strip():
        # Test-suite-only direct sign-up (verification off) still needs a name.
        raise APIError("Validation failed", status_code=422, code="VALIDATION_ERROR", details={"name": "Name is required."})

    # Same answer whether or not the email already has an account (F2):
    # the address itself gets either a confirmation link or an "you
    # already have an account" notice (app/auth/verification.py).
    start_registration(email=data.email, name=data.name, password=data.password)

    return jsonify(_REGISTER_ACCEPTED), 202


_REGISTER_ACCEPTED = {
    "success": True,
    "message": "Check your email to finish creating your account.",
    "data": None,
}


@auth_bp.route("/auth/login", methods=["POST"])
@limiter.limit("10 per minute")
def post_login():
    payload = request.get_json(silent=True)
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")

    token = payload.pop("turnstile_token", None) if isinstance(payload, dict) else None

    try:
        data = LoginRequest.model_validate(payload)
    except ValidationError as exc:
        raise APIError(
            "Validation failed",
            status_code=422,
            code="VALIDATION_ERROR",
            details=validation_error_details(exc),
        )

    # F22: (a) once THIS client network has LOGIN_CHALLENGE_THRESHOLD
    # failures for the email, it must wait a short, growing delay after
    # its previous failure (at most LOGIN_BACKOFF_MAX_SECONDS; 429 with
    # Retry-After) - keyed per (email, network), so another network's
    # failures can never delay the owner; (b) after that many failures
    # for the email from ANY networks, every login for it must carry a
    # token from the separate Managed challenge widget, redeemed only
    # with TURNSTILE_CHALLENGE_SECRET. Both are checked before the
    # password, so such guesses get no answer at all. Never a lockout:
    # the right password with a solved challenge always gets in. Keyed on
    # the validated email - the same value the password check uses.
    if turnstile_enabled():
        retry_after = guards.login_retry_after(data.email)
        if retry_after:
            raise _login_too_soon(retry_after)
    if turnstile_enabled() and guards.login_challenge_required(data.email):
        require_turnstile(token, "login-challenge", rejection=_login_challenge_required, challenge=True)
    else:
        require_turnstile(token, "login")

    try:
        user = authenticate_user(email=data.email, password=data.password)
    except APIError as exc:
        # Wrong password, unknown email, or an unconfirmed sign-up. Only
        # counted while Turnstile is on: that is what the challenge needs,
        # and it means every counted attempt already cost a solved check.
        if turnstile_enabled() and exc.code in ("INVALID_CREDENTIALS", "EMAIL_NOT_VERIFIED"):
            guards.record_failed_login(data.email)
        raise
    # A successful login deliberately doesn't reset the count: while
    # someone keeps guessing, the challenge stays on for everyone trying
    # this email (the window expires LOGIN_CHALLENGE_WINDOW_SECONDS
    # after the last failure).
    csrf_token = create_session(user)

    body = {
        "success": True,
        "message": "Logged in successfully",
        "data": {"user": user.to_public_dict(), "csrf_token": csrf_token},
    }
    return jsonify(body), 200


def _login_challenge_required() -> APIError:
    return APIError(
        "There have been several failed attempts to log in to this account. "
        "Complete the security check and try again.",
        status_code=403,
        code="LOGIN_CHALLENGE_REQUIRED",
    )


def _login_too_soon(retry_after: int) -> APIError:
    error = APIError(
        "There have been several failed attempts to log in to this account. "
        f"Wait {retry_after} seconds, then try again.",
        status_code=429,
        code="LOGIN_TOO_SOON",
        details={"retry_after": retry_after},
    )
    error.headers = {"Retry-After": str(retry_after)}
    return error


@auth_bp.route("/auth/verify-email", methods=["POST"])
@limiter.limit("10 per minute;50 per hour")
def post_verify_email():
    data = _validated(VerifyEmailRequest, request.get_json(silent=True))
    if not data.name.strip():
        raise APIError("Validation failed", status_code=422, code="VALIDATION_ERROR", details={"name": "Name is required."})
    user = confirm_registration(data.token, data.name, data.password)
    body = {
        "success": True,
        "message": "Email confirmed. You can now log in.",
        "data": {"email": user.email},
    }
    return jsonify(body), 200


# The two link pages show the address a link is for, in full, before
# anything is set - so a link to someone else's address forwarded as an
# "invitation" is recognisable ("Not your address? Don't continue.").
# The address comes from the server, looked up by the token: a display
# value carried in the link itself could be edited by whoever forwards
# it. Invalid, expired and unusable tokens all get the same 400 the
# confirm/reset call would give. Tokens are 256-bit, so the limit only
# bounds load; the person holding a valid link has that inbox anyway.
@auth_bp.route("/auth/verify-email/lookup", methods=["POST"])
@limiter.limit("30 per minute;200 per hour")
def post_verify_email_lookup():
    data = _validated(LinkLookupRequest, request.get_json(silent=True))
    email = verification.address_for_link(data.token)
    return jsonify({"success": True, "message": "Link is valid.", "data": {"email": email}}), 200


@auth_bp.route("/auth/reset-password/lookup", methods=["POST"])
@limiter.limit("30 per minute;200 per hour")
def post_reset_password_lookup():
    data = _validated(LinkLookupRequest, request.get_json(silent=True))
    email = password_reset.address_for_link(data.token)
    return jsonify({"success": True, "message": "Link is valid.", "data": {"email": email}}), 200


@auth_bp.route("/auth/resend-verification", methods=["POST"])
@limiter.limit("3 per hour")
def post_resend_verification():
    payload = request.get_json(silent=True)
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")
    require_turnstile(
        payload.pop("turnstile_token", None) if isinstance(payload, dict) else None, "resend-verification"
    )
    data = _validated(ResendVerificationRequest, payload)
    # Same as signing up again: re-sends the address's still-valid link
    # (never a new one while it is valid), or the "already have an
    # account" notice.
    start_registration(email=data.email)
    body = {
        "success": True,
        "message": "We've sent the confirmation link to that address again.",
        "data": None,
    }
    return jsonify(body), 202


@auth_bp.route("/auth/request-password-reset", methods=["POST"])
@limiter.limit("5 per hour")
def post_request_password_reset():
    payload = request.get_json(silent=True)
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")
    require_turnstile(payload.pop("turnstile_token", None) if isinstance(payload, dict) else None, "password-reset")
    data = _validated(RequestPasswordResetRequest, payload)
    request_password_reset(data.email)
    body = {
        "success": True,
        "message": "If that address has a FlowDesk account, we've emailed it a link to reset the password.",
        "data": None,
    }
    return jsonify(body), 202


@auth_bp.route("/auth/reset-password", methods=["POST"])
@limiter.limit("10 per minute;50 per hour")
def post_reset_password():
    data = _validated(ResetPasswordRequest, request.get_json(silent=True))
    user = reset_password(data.token, data.new_password)
    # Signs out this browser too, if it had a session.
    session.clear()
    body = {
        "success": True,
        "message": "Password reset. Log in with your new password.",
        "data": {"email": user.email},
    }
    return jsonify(body), 200


@auth_bp.route("/auth/logout", methods=["POST"])
@login_required
@csrf_protect
def post_logout():
    destroy_session()

    body = {"success": True, "message": "Logged out successfully", "data": None}
    return jsonify(body), 200


# The login response is otherwise the only place the CSRF token appears,
# and the frontend keeps it in per-tab sessionStorage - so a tab that
# didn't make that login (a new tab, or any tab after a browser restart,
# while the 7-day session cookie lives on) has no copy and could never
# call POST /auth/logout, leaving the session alive after the user signed
# out. Safe to hand out on a GET: only FRONTEND_URL may read a credentialed
# response (CORS in create_app), and API responses are Cache-Control:
# no-store, so a cross-site page can trigger this request but never see
# the token.
@auth_bp.route("/auth/csrf-token", methods=["GET"])
@login_required
def get_csrf_token():
    body = {
        "success": True,
        "message": "CSRF token retrieved",
        "data": {"csrf_token": session.get("csrf_token")},
    }
    return jsonify(body), 200


@auth_bp.route("/auth/me", methods=["GET"])
@login_required
def get_me():
    # Memberships still aren't included: the Membership model exists
    # since FD-012, but adding them to this response isn't part of any
    # assigned task yet (not FD-011, FD-012, or FD-013) - revisit once
    # one explicitly calls for it rather than adding it speculatively.
    body = {
        "success": True,
        "message": "Current user retrieved",
        "data": g.current_user.to_public_dict(),
    }
    return jsonify(body), 200


@auth_bp.route("/auth/me", methods=["PATCH"])
@login_required
@csrf_protect
def patch_me():
    data = _validated(UpdateProfileRequest, request.get_json(silent=True))
    if not data.name.strip():
        raise APIError("Validation failed", status_code=422, code="VALIDATION_ERROR", details={"name": "Name is required."})
    g.current_user.name = data.name  # the model's own validator trims it
    db.session.commit()
    return jsonify({"success": True, "message": "Profile updated", "data": g.current_user.to_public_dict()}), 200


# Per-IP throttle as before, plus (F24) a per-session cap on wrong
# current passwords: a stolen session must not become an oracle for
# guessing the account's password, whatever IPs it is used from. The cap
# is counted in Redis, outside the session data, and the session it ends
# is marked revoked there too, so a concurrent request re-saving the old
# session data can't bring it back (app/auth/guards.py). Never keyed on
# the account: the owner's own sessions, and a fresh login, are
# unaffected.
@auth_bp.route("/auth/change-password", methods=["POST"])
@limiter.limit("10 per hour")
@login_required
@csrf_protect
def post_change_password():
    data = _validated(ChangePasswordRequest, request.get_json(silent=True))
    limit = current_app.config["CHANGE_PASSWORD_MAX_WRONG_PER_SESSION"]
    attempt = guards.count_wrong_password_attempt()
    if attempt > limit:
        # Already used up (a concurrent request got there first): end the
        # session without checking - or answering about - this guess.
        raise _end_session_for_password_guessing(g.current_user, notify=False)
    if not g.current_user.verify_password(data.current_password):
        if attempt >= limit:
            raise _end_session_for_password_guessing(g.current_user, notify=True)
        raise APIError(
            "Your current password is incorrect.",
            status_code=400,
            code="INVALID_CURRENT_PASSWORD",
            details={"current_password": "Incorrect password."},
        )
    guards.clear_wrong_password_attempts()
    if data.new_password == data.current_password:
        raise APIError(
            "Validation failed",
            status_code=422,
            code="VALIDATION_ERROR",
            details={"new_password": "Choose a password different from your current one."},
        )
    g.current_user.set_password(data.new_password)
    db.session.commit()
    # Every other session now fails login_required's fingerprint check;
    # keep this one signed in by moving it to the new fingerprint.
    session["pw_fp"] = password_fingerprint(g.current_user)
    return jsonify({"success": True, "message": "Password changed", "data": None}), 200


def _end_session_for_password_guessing(user, *, notify: bool) -> APIError:
    """Ends this session for good and returns the error to raise."""
    guards.end_session_permanently()
    if notify:
        try:
            email_client.send_email(
                to=user.email,
                subject="A FlowDesk session was signed out",
                body=(
                    "A signed-in FlowDesk session for your account entered the wrong current password "
                    "several times while trying to change it, so we signed that session out.\n\n"
                    "If this wasn't you, log in and change your password - that signs out every other "
                    "session too.\n"
                ),
            )
        except EmailDeliveryError:
            current_app.logger.warning("Failed to send the session-ended notice", exc_info=True)
    return APIError(
        "Too many incorrect password attempts. This session has been signed out; log in again to continue.",
        status_code=401,
        code="SESSION_ENDED",
    )


def _validated(model, payload):
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        raise APIError(
            "Validation failed", status_code=422, code="VALIDATION_ERROR", details=validation_error_details(exc)
        )
