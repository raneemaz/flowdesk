import hashlib
import re
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app.activity.service import log_activity
from app.authz.service import can_invite_with_role, can_inviter_still_grant
from app.email import client as email_client
from app.email.client import EmailDeliveryError
from app.errors import APIError
from app.extensions import db
from app.models import Invitation, Membership, MembershipRole, MembershipStatus, Organization, User


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _normalize_email(email: str) -> str:
    return email.strip().lower()


# F3: the organization name is chosen by whoever created the
# organization, and invitation emails go out from FlowDesk's own sender.
# It never goes into the Subject, and in the body only a short,
# defanged form appears, quoted and labelled as the organization's own
# name: no URLs, no domain-like text, no phone numbers, no line breaks
# or control/format characters, at most _EMAIL_ORG_NAME_MAX_CHARS
# characters.
#
# Phone numbers: a character is "digit-like" if it is any Unicode number
# (Nd/No/Nl - Arabic-Indic, Devanagari, circled... digits) or, within a
# word made only of such characters, a letter that passes for a digit
# (_DIGIT_LOOKALIKES: O/О/Ο for 0, l/I/І/ӏ for 1, З/Ʒ for 3, Ƽ for 5,
# Б for 6, ...). A name with more than _EMAIL_ORG_NAME_MAX_DIGITS
# digit-like characters in total loses all its numbers and those
# all-lookalike words, so no separator or lookalike trick carries a
# number through ("Call 5O5-l2З4" becomes "Call"), while ordinary words
# that merely contain an o or an l ("Hollow Tools") are left alone.
#
# The name stays in the email, rather than a generic "you've been
# invited to an organization", because the recipient has no other way to
# see which organization is inviting them before accepting: FlowDesk has
# no invitation preview page and no "my pending invitations" list for a
# logged-in user - POST /invitations/accept creates the membership
# straight away.
_EMAIL_ORG_NAME_MAX_CHARS = 60
_EMAIL_ORG_NAME_MAX_DIGITS = 3
_DIGIT_LOOKALIKES = frozenset(
    "Oo\u041e\u043e\u039f\u03bf\u0555\u0585"  # O o, Cyrillic О о, Greek Ο ο, Armenian Օ օ
    "lI\u0406\u0456\u04c0\u04cf\u01c0\u0196"  # l I, Cyrillic І і Ӏ ӏ, Latin ǀ Ɩ
    "\u0417\u0437\u01b7\u0292\u04e0\u04e1"  # Cyrillic З з, Latin Ʒ ʒ, Cyrillic Ӡ ӡ
    "\u01bc\u01bd"  # Ƽ ƽ (5)
    "\u0411\u0431"  # Cyrillic Б б (6)
    "\u0222\u0223"  # Ȣ ȣ (8)
    "\u01a7\u01a8"  # Ƨ ƨ (2)
    "\u0427\u0447"  # Cyrillic Ч ч (4)
)
_NAME_WORD = re.compile(r"[^\s\-.()+,_]+")
_LONE_SEPARATORS = re.compile(r"(?<!\S)[\-.()+,_]+(?!\S)")
_URL_PATTERN = re.compile(r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)\S*")
_DOT_BETWEEN_WORDS = re.compile(r"(?<=\w)[.\u2024\uff0e](?=\w)")
_DISALLOWED_CHARS = re.compile(r"[^\w &'()+,.\-!?]")


def _is_number(ch: str) -> bool:
    return unicodedata.category(ch) in ("Nd", "No", "Nl")


def _strip_phone_like(text: str) -> str:
    """See the F3 comment above: drops every number and every word made
    only of digit-like characters once the name holds more than
    _EMAIL_ORG_NAME_MAX_DIGITS digit-like characters."""
    lookalike_words = [
        match.span()
        for match in _NAME_WORD.finditer(text)
        if all(_is_number(ch) or ch in _DIGIT_LOOKALIKES for ch in match.group())
    ]
    in_lookalike_word = set()
    for start, end in lookalike_words:
        in_lookalike_word.update(range(start, end))
    digit_like = sum(1 for index, ch in enumerate(text) if index in in_lookalike_word or _is_number(ch))
    if digit_like <= _EMAIL_ORG_NAME_MAX_DIGITS:
        return text
    text = "".join(" " if index in in_lookalike_word or _is_number(ch) else ch for index, ch in enumerate(text))
    # Separators left standing on their own ("Billing - - -") go too.
    return _LONE_SEPARATORS.sub(" ", text)


def _organization_name_for_email(name: str) -> str:
    text = unicodedata.normalize("NFKC", name or "")
    text = "".join(" " if unicodedata.category(ch)[0] in ("C", "Z") else ch for ch in text)
    text = _URL_PATTERN.sub(" ", text)
    text = _DOT_BETWEEN_WORDS.sub(" ", text)
    text = _DISALLOWED_CHARS.sub(" ", text)
    text = _strip_phone_like(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > _EMAIL_ORG_NAME_MAX_CHARS:
        text = text[: _EMAIL_ORG_NAME_MAX_CHARS - 3].rstrip() + "..."
    return text or "an organization"


def _invitation_email(organization_name: str, role: MembershipRole, invite_link: str, expires_at) -> tuple[str, str]:
    safe_name = _organization_name_for_email(organization_name)
    subject = "You're invited to join an organization on FlowDesk"
    body = (
        f'You\'ve been invited to join the organization "{safe_name}" on FlowDesk as {role.value}.\n'
        "(The organization name is chosen by the organization itself, not by FlowDesk.)\n\n"
        f"Accept your invitation: {invite_link}\n\n"
        f"This link expires on {expires_at.isoformat()}.\n"
        "If you weren't expecting this invitation, you can ignore this email."
    )
    return subject, body


def _has_active_membership(organization_id, user_id) -> bool:
    return (
        db.session.query(Membership)
        .filter_by(organization_id=organization_id, user_id=user_id, status=MembershipStatus.ACTIVE)
        .first()
        is not None
    )


def create_invitation(
    actor_membership: Membership,
    organization: Organization,
    email: str,
    role: MembershipRole,
    send_email_fn=None,
) -> tuple[Invitation, str]:
    """Creates and (best-effort) emails an invitation. Returns
    (invitation, "sent" | "failed") - a failed send never rolls back the
    invitation row: the organization's intent to invite this person is
    real business data independent of whether the mail server happened
    to be reachable just now (same principle as Section 14's "a failed
    [external] call must never corrupt business data"). The raw token is
    deliberately not returned to the caller - see app/email/client.py's
    module docstring and this task's completion report for why real
    email delivery means the API response itself shouldn't also carry
    the secret.

    `send_email_fn` defaults to None rather than binding
    email_client.send_email directly as the parameter default - a
    default value is evaluated once at function-definition time, which
    would make it impossible for tests to monkeypatch
    app.email.client.send_email and have it take effect here. Resolving
    it inside the function body (just below) keeps every call site that
    doesn't pass its own stub using whatever send_email currently is.
    """
    if not can_invite_with_role(actor_membership, role):
        raise APIError("You do not have permission to invite this role.", status_code=403, code="FORBIDDEN")

    normalized_email = _normalize_email(email)

    existing_user = db.session.query(User).filter_by(email=normalized_email).first()
    if existing_user is not None and _has_active_membership(organization.id, existing_user.id):
        raise APIError("This person is already a member of the organization.", status_code=409, code="ALREADY_A_MEMBER")

    # Check-then-insert, not race-closed like email/slug uniqueness
    # elsewhere in this project - documented, minor limitation: two
    # concurrent invite requests for the same email could both succeed,
    # leaving a harmless duplicate pending invitation rather than a
    # security issue (whichever is accepted first succeeds normally;
    # the other remains cancellable).
    now = datetime.now(timezone.utc)
    existing_pending = (
        db.session.query(Invitation)
        .filter_by(organization_id=organization.id, email=normalized_email, accepted_at=None, cancelled_at=None)
        .filter(Invitation.expires_at > now)
        .first()
    )
    if existing_pending is not None:
        raise APIError(
            "An invitation is already pending for this email.", status_code=409, code="INVITATION_ALREADY_PENDING"
        )

    raw_token = secrets.token_urlsafe(32)
    expiry_days = current_app.config["INVITATION_EXPIRY_DAYS"]

    invitation = Invitation(
        organization_id=organization.id,
        email=normalized_email,
        role=role,
        token_hash=_hash_token(raw_token),
        expires_at=now + timedelta(days=expiry_days),
        inviter_id=actor_membership.user_id,
    )
    db.session.add(invitation)
    db.session.flush()
    log_activity(
        organization.id,
        actor_membership.id,
        "employee_invited",
        "invitation",
        invitation.id,
        metadata={"email": normalized_email, "role": role.value},
    )
    db.session.commit()

    invite_link = f"{current_app.config['FRONTEND_URL']}/invitations/accept?token={raw_token}"
    subject, body = _invitation_email(organization.name, role, invite_link, invitation.expires_at)

    sender = send_email_fn or email_client.send_email
    try:
        sender(to=normalized_email, subject=subject, body=body)
        email_delivery = "sent"
    except EmailDeliveryError:
        # Logged by ID, not address: logs stay free of personal data (F-05).
        current_app.logger.warning("Failed to send invitation email for invitation %s", invitation.id, exc_info=True)
        email_delivery = "failed"

    return invitation, email_delivery


def list_invitations(organization_id) -> list[Invitation]:
    return (
        db.session.query(Invitation)
        .filter_by(organization_id=organization_id)
        .order_by(Invitation.created_at.desc())
        .all()
    )


def cancel_invitation(actor_membership: Membership, organization_id, invitation_id) -> Invitation:
    invitation = db.session.query(Invitation).filter_by(id=invitation_id, organization_id=organization_id).first()
    if invitation is None:
        raise APIError("Not found.", status_code=404, code="NOT_FOUND")

    if not can_invite_with_role(actor_membership, invitation.role):
        raise APIError("You do not have permission to cancel this invitation.", status_code=403, code="FORBIDDEN")

    if invitation.status != "pending":
        raise APIError("This invitation is no longer pending.", status_code=409, code="INVITATION_NOT_PENDING")

    invitation.cancelled_at = datetime.now(timezone.utc)
    db.session.commit()
    return invitation


_TERMINAL_STATUS_CODES = {
    "cancelled": "INVITATION_CANCELLED",
    "accepted": "INVITATION_ALREADY_ACCEPTED",
    "expired": "INVITATION_EXPIRED",
}


def list_my_invitations(user: User) -> list[Invitation]:
    """Pending, unexpired invitations sent to the caller's own email
    address, for organizations they aren't already an active member of.

    Matching on the account's email is safe because that address is
    verified: an account only exists once its email link was confirmed
    (W1), production refuses to start with that off, and
    login_required turns away an unverified account. So "invited to this
    address" proves the same thing the emailed token does."""
    now = datetime.now(timezone.utc)
    active_organization_ids = (
        db.session.query(Membership.organization_id)
        .filter(Membership.user_id == user.id, Membership.status == MembershipStatus.ACTIVE)
        .scalar_subquery()
    )
    return (
        db.session.query(Invitation)
        .filter(
            Invitation.email == _normalize_email(user.email),
            Invitation.accepted_at.is_(None),
            Invitation.cancelled_at.is_(None),
            Invitation.expires_at > now,
            Invitation.organization_id.not_in(active_organization_ids),
        )
        .order_by(Invitation.created_at.desc())
        .all()
    )


def my_invitation_dict(invitation: Invitation) -> dict:
    """What the invited person sees: the organization's name, the role
    and the expiry - not the inviter's id or the organization's other
    settings, which only members get."""
    return {
        "id": str(invitation.id),
        "organization": {"id": str(invitation.organization_id), "name": invitation.organization.name},
        "role": invitation.role.value,
        "expires_at": invitation.expires_at.isoformat(),
        "created_at": invitation.created_at.isoformat(),
    }


def accept_invitation(user: User, raw_token: str) -> Membership:
    token_hash = _hash_token(raw_token)
    invitation = db.session.query(Invitation).filter_by(token_hash=token_hash).first()
    if invitation is None:
        raise APIError("Invitation not found.", status_code=404, code="INVITATION_NOT_FOUND")
    return _accept(user, invitation)


def accept_invitation_by_id(user: User, invitation_id) -> Membership:
    """Accepts one of the invitations `list_my_invitations` shows. An
    invitation sent to anyone else is a 404, exactly like one that
    doesn't exist, so ids can't be used to learn about other people's
    invitations (see list_my_invitations for why the email match is
    enough)."""
    invitation = db.session.get(Invitation, invitation_id)
    if invitation is None or invitation.email != _normalize_email(user.email):
        raise APIError("Invitation not found.", status_code=404, code="INVITATION_NOT_FOUND")
    return _accept(user, invitation)


def _accept(user: User, invitation: Invitation) -> Membership:
    # Checked before the lifecycle-status check below (tenant-security-
    # reviewer's note during FD-016's own review): a caller who isn't
    # the invited person shouldn't learn anything about the
    # invitation's state - whether it's expired, already accepted, or
    # cancelled - before being told they're simply the wrong recipient.
    if _normalize_email(user.email) != invitation.email:
        raise APIError(
            "This invitation was issued to a different email address.",
            status_code=403,
            code="INVITATION_EMAIL_MISMATCH",
        )

    status = invitation.status
    if status != "pending":
        raise APIError(
            "This invitation can no longer be accepted.",
            status_code=409,
            code=_TERMINAL_STATUS_CODES[status],
        )

    if _has_active_membership(invitation.organization_id, user.id):
        raise APIError("You are already a member of this organization.", status_code=409, code="ALREADY_A_MEMBER")

    # Owner-only roles (incl. Accountant since 2026-12-25) are re-checked
    # against the inviter's *current* membership - see
    # app.authz.service.can_inviter_still_grant.
    inviter_membership = (
        db.session.query(Membership)
        .filter_by(organization_id=invitation.organization_id, user_id=invitation.inviter_id)
        .first()
        if invitation.inviter_id is not None
        else None
    )
    if not can_inviter_still_grant(inviter_membership, invitation.role):
        raise APIError(
            "This invitation is no longer valid. Ask an owner to invite you again.",
            status_code=409,
            code="INVITATION_NO_LONGER_VALID",
        )

    membership = Membership(
        organization_id=invitation.organization_id,
        user_id=user.id,
        role=invitation.role,
        status=MembershipStatus.ACTIVE,
    )
    db.session.add(membership)
    invitation.accepted_at = datetime.now(timezone.utc)

    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise APIError("You are already a member of this organization.", status_code=409, code="ALREADY_A_MEMBER")

    return membership
