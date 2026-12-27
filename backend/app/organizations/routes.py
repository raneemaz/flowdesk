from flask import Blueprint, Response, current_app, g, jsonify, request
from pydantic import ValidationError

from app.auth.decorators import csrf_protect, login_required
from app.authz.decorators import require_permission
from app.authz.permissions import Permission
from app.authz.service import get_active_membership_or_404
from app.errors import APIError, validation_error_details
from app.extensions import current_user_key, db, limiter
from app.employees.service import open_assignment_counts
from app.models import MembershipStatus, OrganizationLogo
from app.organizations.logo import (
    logo_too_large_message,
    max_logo_bytes,
    reject_logo_url,
    remove_organization_logo,
    save_organization_logo,
)
from app.work_slots import logo_processing_admission
from app.organizations.schemas import CreateOrganizationRequest, UpdateMemberRequest, UpdateOrganizationRequest
from app.organizations.service import create_organization, list_user_memberships
from app.organizations.settings import list_members, serialize_member, update_member, update_organization

organizations_bp = Blueprint("organizations", __name__)


@organizations_bp.route("/organizations", methods=["POST"])
@login_required
@csrf_protect
def post_organizations():
    payload = request.get_json(silent=True)
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")

    try:
        data = CreateOrganizationRequest.model_validate(payload)
    except ValidationError as exc:
        raise APIError(
            "Validation failed",
            status_code=422,
            code="VALIDATION_ERROR",
            details=validation_error_details(exc),
        )

    # Logo URLs are retired (security report F4/F16): upload the image
    # with POST /organizations/{id}/logo once the organization exists.
    reject_logo_url(data.logo)

    # Only pass fields the caller actually supplied - an explicit None
    # would override Organization's own currency/timezone defaults
    # (USD/UTC) instead of falling through to them.
    optional_fields = {k: v for k, v in data.model_dump(exclude={"name", "logo"}).items() if v is not None}

    organization = create_organization(creator=g.current_user, name=data.name, **optional_fields)

    body = {
        "success": True,
        "message": "Organization created successfully",
        "data": organization.to_public_dict(),
    }
    return jsonify(body), 201


@organizations_bp.route("/organizations", methods=["GET"])
@login_required
def get_organizations():
    memberships = list_user_memberships(g.current_user)

    body = {
        "success": True,
        "message": "Organizations retrieved",
        "data": [m.to_public_dict() for m in memberships],
    }
    return jsonify(body), 200


def _validated(model, payload):
    if payload is None:
        raise APIError("Request body must be valid JSON.", status_code=400, code="BAD_REQUEST")
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        raise APIError(
            "Validation failed", status_code=422, code="VALIDATION_ERROR", details=validation_error_details(exc)
        )


@organizations_bp.route("/organizations/<uuid:organization_id>", methods=["PATCH"])
@login_required
@csrf_protect
@require_permission(Permission.ORGANIZATION_SETTINGS_MANAGE)
def patch_organization(organization_id):
    """Settings > Organization. Owner: every field. Manager: contact
    details and date format only (403 naming the Owner-only fields)."""
    data = _validated(UpdateOrganizationRequest, request.get_json(silent=True))
    organization = update_organization(g.current_membership, g.permission_scope, data.model_dump(exclude_unset=True))
    return jsonify({"success": True, "message": "Organization updated", "data": organization.to_public_dict()}), 200


# Multipart framing (boundaries, part headers, the filename) on top of the
# file itself; anything beyond this is refused before the body is parsed.
MULTIPART_OVERHEAD_BYTES = 16 * 1024


@organizations_bp.route("/organizations/<uuid:organization_id>/logo", methods=["POST"])
@login_required
@csrf_protect
@require_permission(Permission.ORGANIZATION_SETTINGS_MANAGE)
@limiter.limit(lambda: current_app.config["ORG_LOGO_UPLOAD_RATE_LIMIT"], key_func=current_user_key)
def post_organization_logo(organization_id):
    """Settings > Organization > Logo: upload or replace the invoice logo
    (multipart/form-data, field `file`, PNG or JPEG). Owner and Manager -
    the same ORGANIZATION_SETTINGS_MANAGE scopes that could set the old
    logo URL. The image is validated and re-encoded once here and stored;
    invoice PDFs embed the stored bytes and never fetch anything."""
    max_bytes = max_logo_bytes()
    content_length = request.content_length
    if content_length is None:
        raise APIError("Send the logo with a Content-Length header.", status_code=411, code="LENGTH_REQUIRED")
    if content_length > max_bytes + MULTIPART_OVERHEAD_BYTES:
        message = logo_too_large_message(max_bytes)
        raise APIError(message, status_code=413, code="LOGO_TOO_LARGE", details={"file": message})
    if not (request.mimetype or "").startswith("multipart/form-data"):
        raise APIError(
            "Upload the logo as multipart/form-data with a 'file' field.", status_code=400, code="BAD_REQUEST"
        )
    upload = request.files.get("file")
    if upload is None:
        raise APIError(
            "Validation failed", status_code=422, code="VALIDATION_ERROR", details={"file": "Choose an image to upload."}
        )
    raw = upload.stream.read(max_bytes + 1)

    # Decoding is CPU work (done in a time-limited child process): one at
    # a time per user, it shares the global heavy-work slot with PDF
    # renders, and its time is charged to the same per-user/per-org budget
    # (app/work_slots.py), so uploads and renders together can never
    # occupy every worker or let one tenant monopolise the slot.
    with logo_processing_admission(g.current_user.id, organization_id):
        organization = save_organization_logo(g.current_membership, raw)
    return jsonify({"success": True, "message": "Logo updated", "data": organization.to_public_dict()}), 200


@organizations_bp.route("/organizations/<uuid:organization_id>/logo", methods=["DELETE"])
@login_required
@csrf_protect
@require_permission(Permission.ORGANIZATION_SETTINGS_MANAGE)
def delete_organization_logo(organization_id):
    """Removes the stored logo (and any legacy logo URL). Idempotent."""
    organization = remove_organization_logo(g.current_membership)
    return jsonify({"success": True, "message": "Logo removed", "data": organization.to_public_dict()}), 200


@organizations_bp.route("/organizations/<uuid:organization_id>/logo", methods=["GET"])
@login_required
def get_organization_logo(organization_id):
    """The stored logo image, for any active member (it is shown in the
    app and printed on every invoice). 404 when there is none, or for a
    non-member. Served with the stored, server-chosen content type."""
    get_active_membership_or_404(g.current_user, organization_id)
    logo = db.session.get(OrganizationLogo, organization_id)
    if logo is None:
        raise APIError("Not found.", status_code=404, code="NOT_FOUND")

    extension = "png" if logo.content_type == "image/png" else "jpg"
    response = Response(logo.data, mimetype=logo.content_type)
    response.headers["Content-Disposition"] = f'inline; filename="logo.{extension}"'
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    # The URL carries a content hash (?v=...), so a changed logo is a new URL.
    response.headers["Cache-Control"] = "private, max-age=86400"
    return response


@organizations_bp.route("/organizations/<uuid:organization_id>/members", methods=["GET"])
@login_required
@require_permission(Permission.MEMBERSHIP_MANAGE)
def get_members(organization_id):
    """Settings > Members: everyone with a membership, including removed
    members (so their access can be restored). Owner/Manager only."""
    members = [serialize_member(m) for m in list_members(organization_id)]
    return jsonify({"success": True, "message": "Members retrieved", "data": members}), 200


@organizations_bp.route("/organizations/<uuid:organization_id>/members/<uuid:membership_id>", methods=["PATCH"])
@login_required
@csrf_protect
@require_permission(Permission.MEMBERSHIP_MANAGE)
def patch_member(organization_id, membership_id):
    data = _validated(UpdateMemberRequest, request.get_json(silent=True))
    member = update_member(g.current_membership, membership_id, data.role, data.status)
    data_out = serialize_member(member)
    if member.status != MembershipStatus.ACTIVE:
        data_out["open_assignments"] = open_assignment_counts(organization_id, member.id)
    return jsonify({"success": True, "message": "Member updated", "data": data_out}), 200
