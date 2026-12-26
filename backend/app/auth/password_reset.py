"""Password reset by email.

1. POST /auth/request-password-reset takes an email and always answers
   the same 202. If the address has an account, it gets a reset link;
   otherwise it gets a fixed "there's no account with this address"
   note. Either way exactly one email is sent, so the response time
   doesn't reveal whether an account exists. Per-address email caps
   (app/auth/guards.py, kind "reset") and Turnstile apply, as for
   sign-up.
2. The link (FRONTEND_URL/reset-password#token=..., token in the
   fragment) works once and expires after PASSWORD_RESET_TOKEN_MINUTES.
   There is one reset row per user; while it is valid, asking again
   re-sends the SAME link (app/auth/email_tokens.py), so nobody can
   invalidate the link in the owner's inbox by asking repeatedly.
3. POST /auth/reset-password sets the new password. That changes the
   password hash, and every session stores a fingerprint of the hash it
   was created under (app/auth/service.py password_fingerprint), which
   login_required checks on every request - so every existing session
   of the account stops working at once. The owner gets a notice email.
   Resetting also proves control of the inbox, so an unverified address
   becomes verified.

This is also how a real owner reclaims an account that someone else
created with their address before email verification existed: the reset
link only reaches the inbox, and using it signs the other person out of
every session.
"""

from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.auth import email_tokens
from app.auth.guards import normalize_email, take_email_slot
from app.auth.verification import send_account_email
from app.errors import APIError
from app.extensions import db
from app.models import PasswordResetToken, User

PURPOSE = "reset-password"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expiry() -> datetime:
    return _now() + timedelta(minutes=current_app.config["PASSWORD_RESET_TOKEN_MINUTES"])


def _invalid_link() -> APIError:
    return APIError(
        "This password reset link is invalid or has expired. Ask for a new one.",
        status_code=400,
        code="INVALID_RESET_LINK",
    )


def _reset_row_for(user: User) -> PasswordResetToken:
    row = (
        db.session.query(PasswordResetToken)
        .filter(PasswordResetToken.user_id == user.id)
        .with_for_update()
        .one_or_none()
    )
    if row is not None:
        if row.is_expired:
            email_tokens.rotate(row, PURPOSE)
            row.expires_at = _expiry()
        return row

    row = PasswordResetToken(user_id=user.id, expires_at=_expiry())
    email_tokens.rotate(row, PURPOSE)
    try:
        with db.session.begin_nested():
            db.session.add(row)
    except IntegrityError:
        row = (
            db.session.query(PasswordResetToken)
            .filter(PasswordResetToken.user_id == user.id)
            .with_for_update()
            .one()
        )
    return row


def request_password_reset(email: str) -> None:
    """POST /auth/request-password-reset. Same response in every case."""
    normalized = normalize_email(email)
    db.session.query(PasswordResetToken).filter(PasswordResetToken.expires_at <= _now()).delete(
        synchronize_session=False
    )
    if not take_email_slot(normalized, "reset"):
        db.session.commit()
        return

    user = db.session.query(User).filter(User.email == normalized).one_or_none()
    frontend = current_app.config["FRONTEND_URL"]
    if user is None:
        db.session.commit()
        send_account_email(
            normalized,
            "FlowDesk password reset",
            "Someone asked to reset the FlowDesk password for this email address, but there is no "
            "FlowDesk account with it.\n\n"
            f"If you meant to create an account, sign up at {frontend}/register.\n\n"
            "If you didn't ask for this, you can ignore this email.\n",
        )
        return

    row = _reset_row_for(user)
    raw_token = email_tokens.token_for(row, PURPOSE)
    expiry = email_tokens.describe_expiry(row.expires_at)  # real expiry: a re-sent link keeps its own
    db.session.commit()
    send_account_email(
        normalized,
        "Reset your FlowDesk password",
        "Someone asked to reset the password of the FlowDesk account for this email address.\n\n"
        f"To choose a new password, open this link:\n\n{frontend}/reset-password#token={raw_token}\n\n"
        f"The link works once and {expiry}. Resetting your password signs out "
        "every device that is signed in to the account.\n\n"
        "If you didn't ask for this, ignore this email - your password stays the same.\n",
    )


def address_for_link(raw_token: str) -> str:
    """POST /auth/reset-password/lookup: the address of the account a
    still-usable reset link belongs to, shown in full on the page before
    a new password is chosen. Read-only; invalid and expired links get
    the same INVALID_RESET_LINK as resetting would."""
    row = (
        db.session.query(PasswordResetToken)
        .filter(PasswordResetToken.token_hash == email_tokens.hash_token(raw_token))
        .one_or_none()
    )
    user = db.session.get(User, row.user_id) if row is not None and not row.is_expired else None
    if user is None:
        raise _invalid_link()
    return user.email


def reset_password(raw_token: str, new_password: str) -> User:
    """POST /auth/reset-password. Sets the new password and deletes the
    link (single use); every existing session of the account fails its
    password-fingerprint check from the next request on."""
    row = (
        db.session.query(PasswordResetToken)
        .filter(PasswordResetToken.token_hash == email_tokens.hash_token(raw_token))
        .with_for_update()
        .one_or_none()
    )
    if row is None or row.is_expired:
        db.session.rollback()
        raise _invalid_link()

    user = db.session.get(User, row.user_id)
    if user is None:
        db.session.rollback()
        raise _invalid_link()

    user.set_password(new_password)
    if user.email_verified_at is None:
        user.email_verified_at = _now()
    db.session.delete(row)
    db.session.commit()

    send_account_email(
        user.email,
        "Your FlowDesk password was changed",
        "The password of the FlowDesk account for this email address was just reset, and every "
        "device that was signed in has been signed out.\n\n"
        "If you didn't do this, reset your password again right away at "
        f"{current_app.config['FRONTEND_URL']}/forgot-password.\n",
    )
    return user
