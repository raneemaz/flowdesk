"""Email-first sign-up with required email verification (Section 35 open
decision #2, decided: required before use).

Flow:
1. POST /auth/register takes only the email address - never a name or a
   password - and always answers the same "check your email" 202. The
   address gets either a confirmation link (no account yet) or a fixed
   "you already have an account" notice. Both branches do the same work
   (one user lookup, one pending-row upsert, one email), so neither the
   response nor its timing says which it was (F2).
2. POST /auth/verify-email takes the token from the link plus the name
   and password the confirmer chooses. Only then is the User created
   (email_verified_at set), and the pending row is deleted.

Why this closes F21 (claiming or blocking someone else's address):
- Nothing is reserved before confirmation, and whoever confirms chooses
  the password - which takes access to the inbox. A link a stranger
  requested for your address is a link YOU can use.
- There is one pending row per address. While it is valid, every
  further request for that address (sign-up or resend, from anyone)
  re-sends the SAME link (app/auth/email_tokens.py) instead of minting a
  new one, so nobody can use up, replace or invalidate the link already
  in the owner's inbox.
- The per-address email caps (app/auth/guards.py) only limit how many
  emails are sent. Once any link has reached the inbox the owner can
  always finish with it - confirming is not capped per address - however
  hard others hammer sign-up or resend.
- Emails contain fixed wording only - never text a requester typed.

Reclaim policy: an address nobody has confirmed is reclaimed simply by
signing up (or confirming any link already received). An account that
someone created with your address before verification existed is
reclaimed with "Forgot your password?" (app/auth/password_reset.py):
the reset link goes to your inbox, and resetting signs out every session
of that account.

With EMAIL_VERIFICATION_REQUIRED off (test suite only - production
refuses to start that way), a sign-up that includes a name and password
creates the verified account immediately, as before, still with the same
uniform response.
"""

from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.auth import email_tokens
from app.auth.guards import normalize_email, take_email_slot
from app.email import client as email_client
from app.email.client import EmailDeliveryError
from app.errors import APIError
from app.extensions import db
from app.models import PendingRegistration, User

PURPOSE = "verify-email"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expiry() -> datetime:
    return _now() + timedelta(hours=current_app.config["EMAIL_VERIFICATION_TOKEN_HOURS"])


def _invalid_link() -> APIError:
    return APIError(
        "This confirmation link is invalid or has expired. Sign up again to get a new one.",
        status_code=400,
        code="INVALID_VERIFICATION_LINK",
    )


def _purge_expired() -> None:
    db.session.query(PendingRegistration).filter(PendingRegistration.expires_at <= _now()).delete(
        synchronize_session=False
    )


def send_account_email(to: str, subject: str, body: str) -> None:
    # Best-effort, like invitation emails: a mail server outage must not
    # turn into a different response (which would also leak which
    # branch ran).
    try:
        email_client.send_email(to=to, subject=subject, body=body)
    except EmailDeliveryError:
        current_app.logger.warning("Failed to send an account email", exc_info=True)


def _send_verification_link(email: str, raw_token: str, expires_at: datetime) -> None:
    # The token travels in the URL fragment, which browsers never send
    # to the frontend host, so it doesn't land in its access logs.
    # Fixed wording only: nothing a requester typed appears in it.
    link = f"{current_app.config['FRONTEND_URL']}/verify-email#token={raw_token}"
    # A re-sent link keeps its original expiry, so state the real one.
    expiry = email_tokens.describe_expiry(expires_at)
    send_account_email(
        email,
        "Confirm your email to create your FlowDesk account",
        "Someone asked to create a FlowDesk account with this email address.\n\n"
        f"To create it, open this link and choose your name and password:\n\n{link}\n\n"
        f"The link works once and {expiry}. If you get several of these emails, "
        "they all contain the same link.\n\n"
        "If you didn't ask for this, ignore this email - no account is created unless the link is used.\n",
    )


def _send_existing_account_notice(email: str) -> None:
    frontend = current_app.config["FRONTEND_URL"]
    send_account_email(
        email,
        "You already have a FlowDesk account",
        "Someone - hopefully you - just tried to sign up for FlowDesk with this email address, "
        "but it already has an account. Nothing was changed.\n\n"
        f"To use your account, log in at {frontend}/login.\n"
        f"Forgot your password? Reset it at {frontend}/forgot-password.\n\n"
        "If this wasn't you, you can ignore this email.\n",
    )


def _pending_row_for(email: str) -> PendingRegistration:
    """The address's one pending row, created if missing and given a new
    link if expired. A still-valid row is returned unchanged, so its
    link stays the one already sent."""
    row = (
        db.session.query(PendingRegistration)
        .filter(PendingRegistration.email == email)
        .with_for_update()
        .one_or_none()
    )
    if row is not None:
        if row.is_expired:
            email_tokens.rotate(row, PURPOSE)
            row.expires_at = _expiry()
        return row

    row = PendingRegistration(email=email, expires_at=_expiry())
    email_tokens.rotate(row, PURPOSE)
    try:
        with db.session.begin_nested():
            db.session.add(row)
    except IntegrityError:
        # A concurrent request created it first: use that one.
        row = (
            db.session.query(PendingRegistration)
            .filter(PendingRegistration.email == email)
            .with_for_update()
            .one()
        )
    return row


def start_registration(email: str, name: str | None = None, password: str | None = None) -> None:
    """POST /auth/register and POST /auth/resend-verification. Returns
    nothing on purpose: every outcome gets the same response."""
    normalized = normalize_email(email)

    if not current_app.config["EMAIL_VERIFICATION_REQUIRED"] and password is not None:
        _create_verified_user_without_email(name or "", normalized, password)
        return

    _purge_expired()
    if not take_email_slot(normalized, "signup"):
        db.session.commit()
        return

    has_account = db.session.query(User.id).filter(User.email == normalized).first() is not None
    # Upserted in both branches so the database work is the same; a row
    # for an address that already has an account can never be confirmed.
    row = _pending_row_for(normalized)
    raw_token = email_tokens.token_for(row, PURPOSE)
    db.session.commit()

    if has_account:
        _send_existing_account_notice(normalized)
    else:
        _send_verification_link(normalized, raw_token, row.expires_at)


def _create_verified_user_without_email(name: str, email: str, password: str) -> None:
    """EMAIL_VERIFICATION_REQUIRED off (tests only). Relies on the
    unique constraint, not a check-then-insert, so concurrent sign-ups
    can't both win; a duplicate is silently a no-op."""
    user = User(name=name, email=email, email_verified_at=_now())
    user.set_password(password)
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()


def address_for_link(raw_token: str) -> str:
    """POST /auth/verify-email/lookup: the address a still-usable link
    confirms, so the page can show it in full before anyone sets a
    password ("Not your address? Don't continue.") - otherwise a link to
    someone else's address, forwarded as an "invitation", could get the
    victim to create an account its real inbox owner can later take
    over. Read-only; invalid, expired and unusable links all get the
    same INVALID_VERIFICATION_LINK as confirming would."""
    pending = (
        db.session.query(PendingRegistration)
        .filter(PendingRegistration.token_hash == email_tokens.hash_token(raw_token))
        .one_or_none()
    )
    if (
        pending is None
        or pending.is_expired
        or db.session.query(User.id).filter(User.email == pending.email).first() is not None
    ):
        raise _invalid_link()
    return pending.email


def confirm_registration(raw_token: str, name: str, password: str) -> User:
    """POST /auth/verify-email. Creates the verified User, with the name
    and password chosen now, from the pending sign-up the token belongs
    to, and deletes it (single use)."""
    pending = (
        db.session.query(PendingRegistration)
        .filter(PendingRegistration.token_hash == email_tokens.hash_token(raw_token))
        .with_for_update()
        .one_or_none()
    )
    if pending is None or pending.is_expired:
        db.session.rollback()
        raise _invalid_link()

    email = pending.email
    if db.session.query(User.id).filter(User.email == email).first() is not None:
        # The address already has an account (this row's link was never
        # sent, or the account was created some other way meanwhile).
        db.session.delete(pending)
        db.session.commit()
        raise _invalid_link()

    user = User(name=name, email=email, email_verified_at=_now())
    user.set_password(password)
    db.session.add(user)
    db.session.query(PendingRegistration).filter(PendingRegistration.email == email).delete(
        synchronize_session=False
    )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise _invalid_link()
    return user
