import hashlib

from flask import Blueprint, current_app, g, jsonify, request
from pydantic import ValidationError

from app.auth.decorators import csrf_protect, login_required
from app.authz.decorators import require_permission
from app.authz.permissions import Permission
from app.errors import APIError, validation_error_details
from app.extensions import current_user_key, limiter
from app.invitations.schemas import AcceptInvitationRequest, CreateInvitationRequest
from app.invitations.service import (
    accept_invitation,
    accept_invitation_by_id,
    cancel_invitation,
    create_invitation,
    list_invitations,
    list_my_invitations,
    my_invitation_dict,
)

invitations_bp = Blueprint("invitations", __name__)


# F3: invitation emails go out through FlowDesk's own sender, so they
# are capped. Every key below belongs to the inviting side - the
# account, the organization, or the organization + recipient address -
# so only members of that organization can use its quota, and nobody
# can stop a recipient from getting another organization's invitation.
# The decorators sit after require_permission (only real inviters are
# counted) and count only invitations actually created (201): a
# validation error, duplicate or refusal costs nothing.
def _organization_key() -> str:
    return f"invitations:org:{(request.view_args or {}).get('organization_id')}"


# Spellings that deliver to the same mailbox share one per-recipient
# bucket: case, a "+tag" suffix (plus addressing, supported by most
# providers - merging it elsewhere only makes this organization's own
# limit stricter), and for Gmail the dots in the local part and the
# googlemail.com alias.
_GMAIL_DOMAINS = ("gmail.com", "googlemail.com")


def recipient_rate_limit_identity(email: str) -> str:
    normalized = email.strip().lower()
    local, separator, domain = normalized.rpartition("@")
    if not separator:
        return normalized
    local = local.split("+", 1)[0]
    if domain in _GMAIL_DOMAINS:
        local = local.replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def _organization_recipient_key() -> str:
    payload = request.get_json(silent=True)
    email = payload.get("email") if isinstance(payload, dict) else None
    identity = recipient_rate_limit_identity(email) if isinstance(email, str) else ""
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return f"{_organization_key()}:to:{digest}"


def _invitation_created(response) -> bool:
    return response.status_code == 201


@invitations_bp.route("/organizations/<uuid:organization_id>/invitations", methods=["POST"])
@login_required
@csrf_protect
@require_permission(Permission.MEMBERSHIP_MANAGE)
@limiter.limit(
    lambda: current_app.config["INVITATION_RATE_LIMIT_PER_INVITER"],
    key_func=current_user_key,
    scope="invitations-per-inviter",
    deduct_when=_invitation_created,
)
@limiter.limit(
    lambda: current_app.config["INVITATION_RATE_LIMIT_PER_ORGANIZATION"],
    key_func=_organization_key,
    scope="invitations-per-organization",
    deduct_when=_invitation_created,
)
@limiter.limit(
    lambda: current_app.config["INVITATION_RATE_LIMIT_PER_RECIPIENT"],
    key_func=_organization_recipient_key,
    scope="invitations-per-recipient",
    deduct_when=_invitation_created,
)
def post_invitations(organization_id):
    payload = request.get_json(silent=True)
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")

    try:
        data = CreateInvitationRequest.model_validate(payload)
    except ValidationError as exc:
        raise APIError("Validation failed", status_code=422, code="VALIDATION_ERROR", details=validation_error_details(exc))

    organization = g.current_membership.organization
    invitation, email_delivery = create_invitation(g.current_membership, organization, data.email, data.role)

    body = {
        "success": True,
        "message": "Invitation created",
        "data": {**invitation.to_public_dict(), "email_delivery": email_delivery},
    }
    return jsonify(body), 201


@invitations_bp.route("/organizations/<uuid:organization_id>/invitations", methods=["GET"])
@login_required
@require_permission(Permission.MEMBERSHIP_MANAGE)
def get_invitations(organization_id):
    invitations = list_invitations(organization_id)

    body = {
        "success": True,
        "message": "Invitations retrieved",
        "data": [invitation.to_public_dict() for invitation in invitations],
    }
    return jsonify(body), 200


@invitations_bp.route("/organizations/<uuid:organization_id>/invitations/<uuid:invitation_id>", methods=["DELETE"])
@login_required
@csrf_protect
@require_permission(Permission.MEMBERSHIP_MANAGE)
def delete_invitation(organization_id, invitation_id):
    invitation = cancel_invitation(g.current_membership, organization_id, invitation_id)

    body = {
        "success": True,
        "message": "Invitation cancelled",
        "data": invitation.to_public_dict(),
    }
    return jsonify(body), 200


@invitations_bp.route("/invitations/accept", methods=["POST"])
@login_required
@csrf_protect
def post_invitations_accept():
    payload = request.get_json(silent=True)
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")

    try:
        data = AcceptInvitationRequest.model_validate(payload)
    except ValidationError as exc:
        raise APIError("Validation failed", status_code=422, code="VALIDATION_ERROR", details=validation_error_details(exc))

    membership = accept_invitation(g.current_user, data.token)

    body = {
        "success": True,
        "message": "Invitation accepted",
        "data": membership.to_public_dict(),
    }
    return jsonify(body), 200


@invitations_bp.route("/invitations/mine", methods=["GET"])
@login_required
def get_my_invitations():
    """Invitations waiting for the signed-in person (sent to their own,
    verified email address) - shown on the home screen so an invited
    person can join without the emailed link."""
    invitations = list_my_invitations(g.current_user)
    body = {
        "success": True,
        "message": "Invitations retrieved",
        "data": [my_invitation_dict(invitation) for invitation in invitations],
    }
    return jsonify(body), 200


@invitations_bp.route("/invitations/<uuid:invitation_id>/accept", methods=["POST"])
@login_required
@csrf_protect
def post_my_invitation_accept(invitation_id):
    membership = accept_invitation_by_id(g.current_user, invitation_id)
    body = {
        "success": True,
        "message": "Invitation accepted",
        "data": membership.to_public_dict(),
    }
    return jsonify(body), 200
