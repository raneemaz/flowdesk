"""FD-058: the three `ai-reports` HTTP endpoints (Section 11.1's own
outline: "AI Reports | GET/POST | .../ai-reports[/{id}], /generate").

All three are gated by **`require_permission(Permission.ANALYTICS_VIEW)`**
plus an explicit **`scope == PermissionScope.FULL`** check in this
module (never delegated to a service-layer helper, unlike
`app.analytics.service`'s own `_require_full_scope` - there's no
per-category scope split to make here, every AI report is the same
org-wide shape) - reusing `ANALYTICS_VIEW` rather than inventing a new
`Permission` the spec never names, required for consistency: a
report's content includes department/employee/overview data an
Accountant/CustomerSupport (`LIMITED`) or Employee (`OWN`) can't
otherwise see via the analytics API at their own scope, so letting
them read a full AI report would be a real authorization leak, not
just a style inconsistency.

`POST .../ai-reports/generate` is the only state-changing endpoint
here (`@csrf_protect`) - it queues a job that calls the real AI
provider and writes a database row. A collision with an existing report
for the same organization/type/period is `409` (see
`app.ai_reports.service.save_ai_report`'s own docstring), and any
`AIReportGenerationError` (provider failure, unparseable/invalid
response) fails the job with a `502` error - the provider/upstream failed, this
codebase's own request was fine, same distinction `APIError`'s own
status-code convention makes elsewhere for an external dependency
failing.

**The 502's own `AIReportGenerationError` text is logged, never
returned to the client** (`app.ai_jobs.service.run_ai_job`) - that exception can wrap an upstream
Anthropic HTTP error body (`app.ai.providers._send_anthropic_request`)
or other uncontrolled vendor text, and no other `APIError` raise in
this codebase forwards a caught exception's own `str()` into a
client-facing response; the response body stays a fixed, generic
message/code, exactly like every other `APIError` here.

Every response goes through `public_ai_report_dict` with
`include_finance=can_view_financial_reports(<caller's role>)`: a Manager
still lists, reads and generates reports but gets them with the finance
parts withheld (spec Section 35 #9) - see `app.ai_reports.service`.

F11/F13: generation runs as a background job on the Celery worker,
never in this request worker (`app.ai_jobs`). The route validates the
period, refuses one that already has a report (`409`), checks the
budgets (`429 AI_BUDGET_EXHAUSTED`), takes an in-flight slot for the
caller and one for the organization (`429 AI_REQUEST_IN_PROGRESS`),
queues the job and answers `202` with it; the finished report (or the
error, including the 502 cases above) is read from
`GET .../ai-jobs/<job_id>`."""

from flask import Blueprint, current_app, g, jsonify, request, url_for
from pydantic import ValidationError

from app.ai.limits import AILimitError, ai_limit_api_error
from app.ai_jobs.service import KIND_REPORT, create_ai_job
from app.ai_reports.schemas import GenerateReportRequest, ListAIReportsQuery
from app.ai_reports.service import (
    report_already_exists_error,
    ai_report_exists,
    get_ai_report_or_404,
    list_ai_reports,
    public_ai_report_dict,
)
from app.analytics.service import resolve_period_filter
from app.auth.decorators import csrf_protect, login_required
from app.authz.decorators import require_permission
from app.authz.permissions import Permission, PermissionScope
from app.authz.service import can_view_financial_reports
from app.errors import APIError, validation_error_details
from app.extensions import current_user_key, limiter

ai_reports_bp = Blueprint("ai_reports", __name__)


def _require_full_scope(scope: PermissionScope) -> None:
    if scope != PermissionScope.FULL:
        raise APIError("You do not have permission to do this.", status_code=403, code="FORBIDDEN")


@ai_reports_bp.route("/organizations/<uuid:organization_id>/ai-reports/generate", methods=["POST"])
@login_required
@csrf_protect
@require_permission(Permission.ANALYTICS_VIEW)
# Each call is billed by Anthropic: cap it per account, counted only for
# callers who passed the permission check above.
@limiter.limit(lambda: current_app.config["AI_REPORT_RATE_LIMIT"], key_func=current_user_key)
def post_generate_ai_report(organization_id):
    _require_full_scope(g.permission_scope)

    try:
        query = GenerateReportRequest.model_validate(request.get_json(silent=True) or {})
    except ValidationError as exc:
        raise APIError(
            "Validation failed", status_code=422, code="VALIDATION_ERROR", details=validation_error_details(exc)
        )

    organization = g.current_membership.organization
    period_start, period_end = resolve_period_filter(
        query.period, organization.timezone, period_start=query.period_start, period_end=query.period_end
    )

    if ai_report_exists(organization.id, "weekly", period_start, period_end):
        raise report_already_exists_error()

    try:
        job = create_ai_job(
            KIND_REPORT,
            organization=organization,
            user_id=g.current_user.id,
            payload={"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
        )
    except AILimitError as exc:
        raise ai_limit_api_error(exc) from exc

    body = {"success": True, "message": "AI report generation queued", "data": job}
    response = jsonify(body)
    response.headers["Location"] = url_for("ai_jobs.get_ai_job", organization_id=organization_id, job_id=job["id"])
    return response, 202


@ai_reports_bp.route("/organizations/<uuid:organization_id>/ai-reports", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def get_ai_reports(organization_id):
    _require_full_scope(g.permission_scope)

    try:
        query = ListAIReportsQuery.model_validate(request.args.to_dict())
    except ValidationError as exc:
        raise APIError(
            "Validation failed", status_code=422, code="VALIDATION_ERROR", details=validation_error_details(exc)
        )

    reports, total = list_ai_reports(organization_id, page=query.page, per_page=query.per_page)
    include_finance = can_view_financial_reports(g.current_membership.role)
    total_pages = (total + query.per_page - 1) // query.per_page if total else 0

    body = {
        "success": True,
        "message": "AI reports retrieved",
        "data": [public_ai_report_dict(report, include_finance=include_finance) for report in reports],
        "meta": {"page": query.page, "per_page": query.per_page, "total": total, "total_pages": total_pages},
    }
    return jsonify(body), 200


@ai_reports_bp.route("/organizations/<uuid:organization_id>/ai-reports/<uuid:report_id>", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def get_ai_report(organization_id, report_id):
    _require_full_scope(g.permission_scope)

    report = get_ai_report_or_404(organization_id, report_id)

    include_finance = can_view_financial_reports(g.current_membership.role)
    body = {
        "success": True,
        "message": "AI report retrieved",
        "data": public_ai_report_dict(report, include_finance=include_finance),
    }
    return jsonify(body), 200
