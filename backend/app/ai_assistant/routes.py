"""FD-061: the one conversational-assistant endpoint (FR-041).

Gated by `require_permission(Permission.ANALYTICS_VIEW)` - but every
role has at least some non-`NONE` scope for this permission (Owner/
Manager `full`, Employee `own`, Accountant/CustomerSupport `limited`),
so this never actually rejects anyone at the route layer; what varies
by role is the REAL answer each tool call in `app.ai_assistant.tools`
produces, exactly like `GET .../analytics/employees` already varies
by caller scope rather than by a route-level gate.

`@csrf_protect` even though this makes no database write - a request
here spends real money on an AI provider call, which deserves the
same forgery protection as a persisted write.

F11/F13: the question is answered by a background job on the Celery
worker, never in this request worker (`app.ai_jobs`). Once the body is
valid, this route checks the budgets (`429 AI_BUDGET_EXHAUSTED`), takes
an in-flight slot for the caller and one for the organization (`429
AI_REQUEST_IN_PROGRESS`), queues the job and answers `202` with it; the
answer is read from `GET .../ai-jobs/<job_id>`."""

from flask import Blueprint, current_app, g, jsonify, request, url_for
from pydantic import ValidationError

from app.ai.limits import AILimitError, ai_limit_api_error
from app.ai_assistant.schemas import AskAssistantRequest
from app.ai_jobs.service import KIND_ASSISTANT, create_ai_job
from app.auth.decorators import csrf_protect, login_required
from app.authz.decorators import require_permission
from app.authz.permissions import Permission
from app.errors import APIError, validation_error_details
from app.extensions import current_user_key, limiter

ai_assistant_bp = Blueprint("ai_assistant", __name__)


@ai_assistant_bp.route("/organizations/<uuid:organization_id>/ai-assistant/ask", methods=["POST"])
@login_required
@csrf_protect
@require_permission(Permission.ANALYTICS_VIEW)
# Each call is billed by Anthropic: cap it per account, counted only for
# callers who passed the permission check above.
@limiter.limit(lambda: current_app.config["AI_ASK_RATE_LIMIT"], key_func=current_user_key)
def post_ask_assistant(organization_id):
    try:
        body = AskAssistantRequest.model_validate(request.get_json(silent=True) or {})
    except ValidationError as exc:
        raise APIError(
            "Validation failed", status_code=422, code="VALIDATION_ERROR", details=validation_error_details(exc)
        )

    try:
        job = create_ai_job(
            KIND_ASSISTANT,
            organization=g.current_membership.organization,
            user_id=g.current_user.id,
            payload={"question": body.question},
        )
    except AILimitError as exc:
        raise ai_limit_api_error(exc) from exc

    response_body = {"success": True, "message": "Assistant question queued", "data": job}
    response = jsonify(response_body)
    response.headers["Location"] = url_for("ai_jobs.get_ai_job", organization_id=organization_id, job_id=job["id"])
    return response, 202
