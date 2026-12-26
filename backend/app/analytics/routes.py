"""FD-052: the four analytics endpoints (FR-030/031/032/033), all
gated by `Permission.ANALYTICS_VIEW` and thin wrappers around
`app.analytics.service`. Routes - not the service functions
themselves - do the cross-organization existence check for a
caller-supplied `target_membership_id`/`department_id` before calling
in, exactly per the service module's own documented warning that it
otherwise silently returns an empty result rather than a 404 for a
bad id.

FD-054 adds the four `.../export` routes below (FR-035: "CSV and PDF
for authorized users"). Each one re-runs the *exact* same query
validation, period resolution, cross-org existence check, and service
call as its JSON sibling above - same permission, same scope rules,
same 404s - and only differs in handing that already-authorized
result to `app.analytics.export` for CSV/PDF rendering instead of
`jsonify`. No business logic is duplicated between a JSON route and
its export counterpart; the export route is never anything but a
thin reuse of its sibling's own call sequence plus a rendering step.

Finance access (spec Section 35 #9): only roles holding
`Permission.FINANCIAL_REPORTS_VIEW` (Owner, Accountant) may read
finance analytics. The two `/analytics/finance` routes check it up
front with `_require_financial_reports` (403 otherwise) on top of
`ANALYTICS_VIEW`, and `get_financial_analytics` re-checks it itself.
The overview routes stay open to every FULL-scope caller but pass
`include_finance=can_view_financial_reports(role)`, so for a Manager
`monthly_invoiced`/`monthly_collected` are `null` in JSON and the two
money columns are left out of the CSV/PDF export."""

from flask import Blueprint, Response, g, jsonify, request
from pydantic import ValidationError

from app.invoices.service import financial_summary_public
from app.analytics.export import (
    build_department_export,
    build_employee_export,
    build_finance_export,
    build_overview_export,
)
from app.analytics.schemas import (
    DepartmentAnalyticsQuery,
    DepartmentExportQuery,
    EmployeeAnalyticsQuery,
    EmployeeExportQuery,
    FinancialAnalyticsQuery,
    FinancialExportQuery,
    OverviewAnalyticsQuery,
    OverviewExportQuery,
)
from app.analytics.service import (
    get_department_analytics,
    get_employee_performance,
    get_financial_analytics,
    get_overview_metrics,
    resolve_period_filter,
)
from app.auth.decorators import login_required
from app.authz.decorators import require_permission
from app.authz.permissions import Permission
from app.authz.service import can_view_financial_reports
from app.departments.service import get_department_or_404
from app.employees.service import get_target_membership_or_404
from app.errors import APIError, validation_error_details

analytics_bp = Blueprint("analytics", __name__)


def _validate_query(schema_cls, args):
    try:
        return schema_cls.model_validate(args)
    except ValidationError as exc:
        raise APIError(
            "Validation failed", status_code=422, code="VALIDATION_ERROR", details=validation_error_details(exc)
        )


def _require_financial_reports() -> None:
    """403 unless the caller's own membership role holds
    `FINANCIAL_REPORTS_VIEW`. Runs after `require_permission`, which
    has already resolved `g.current_membership` server-side."""
    if not can_view_financial_reports(g.current_membership.role):
        raise APIError("You do not have permission to do this.", status_code=403, code="FORBIDDEN")


def _money_or_none(value):
    return str(value) if value is not None else None


def _export_response(content, fmt: str, filename_stub: str) -> Response:
    if fmt == "csv":
        response = Response(content, mimetype="text/csv")
    else:
        response = Response(content, mimetype="application/pdf")
    response.headers["Content-Disposition"] = f'attachment; filename="{filename_stub}.{fmt}"'
    return response


@analytics_bp.route("/organizations/<uuid:organization_id>/analytics/overview", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def get_analytics_overview(organization_id):
    query = _validate_query(OverviewAnalyticsQuery, request.args.to_dict())
    organization_timezone = g.current_membership.organization.timezone
    period_start, period_end = resolve_period_filter(
        query.period, organization_timezone, period_start=query.period_start, period_end=query.period_end
    )

    metrics = get_overview_metrics(
        organization_id,
        organization_timezone,
        g.permission_scope,
        period_start=period_start,
        period_end=period_end,
        include_finance=can_view_financial_reports(g.current_membership.role),
    )

    body = {
        "success": True,
        "message": "Overview analytics retrieved",
        "data": {
            "period_start": metrics["period_start"].isoformat(),
            "period_end": metrics["period_end"].isoformat(),
            "employee_count": metrics["employee_count"],
            "active_tasks": metrics["active_tasks"],
            "completed_tasks": metrics["completed_tasks"],
            "overdue_tasks": metrics["overdue_tasks"],
            "open_requests": metrics["open_requests"],
            # null for a caller without FINANCIAL_REPORTS_VIEW (Manager).
            # Both null when more than one currency is involved (F-01);
            # money_by_currency has the per-currency figures.
            "monthly_invoiced": _money_or_none(metrics["monthly_invoiced"]),
            "monthly_collected": _money_or_none(metrics["monthly_collected"]),
            "money_by_currency": (
                None
                if metrics["money_by_currency"] is None
                else [
                    {
                        "currency": entry["currency"],
                        "invoiced": str(entry["invoiced"]),
                        "collected": str(entry["collected"]),
                    }
                    for entry in metrics["money_by_currency"]
                ]
            ),
        },
    }
    return jsonify(body), 200


@analytics_bp.route("/organizations/<uuid:organization_id>/analytics/employees", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def get_analytics_employees(organization_id):
    query = _validate_query(EmployeeAnalyticsQuery, request.args.to_dict())
    organization_timezone = g.current_membership.organization.timezone
    period_start, period_end = resolve_period_filter(
        query.period, organization_timezone, period_start=query.period_start, period_end=query.period_end
    )

    if query.target_membership_id is not None:
        get_target_membership_or_404(organization_id, query.target_membership_id)

    results = get_employee_performance(
        organization_id,
        organization_timezone,
        g.permission_scope,
        g.current_membership.id,
        period_start=period_start,
        period_end=period_end,
        target_membership_id=query.target_membership_id,
    )

    body = {
        "success": True,
        "message": "Employee performance analytics retrieved",
        "data": [
            {
                "membership_id": str(row["membership_id"]),
                "name": row["name"],
                "assigned_tasks": row["assigned_tasks"],
                "completed_tasks": row["completed_tasks"],
                "overdue_tasks": row["overdue_tasks"],
                "completion_rate": row["completion_rate"],
                "avg_completion_time_hours": row["avg_completion_time_hours"],
            }
            for row in results
        ],
        "meta": {"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
    }
    return jsonify(body), 200


@analytics_bp.route("/organizations/<uuid:organization_id>/analytics/departments", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def get_analytics_departments(organization_id):
    query = _validate_query(DepartmentAnalyticsQuery, request.args.to_dict())
    organization_timezone = g.current_membership.organization.timezone
    period_start, period_end = resolve_period_filter(
        query.period, organization_timezone, period_start=query.period_start, period_end=query.period_end
    )

    if query.department_id is not None:
        get_department_or_404(organization_id, query.department_id)

    results = get_department_analytics(
        organization_id,
        organization_timezone,
        g.permission_scope,
        period_start=period_start,
        period_end=period_end,
        department_id=query.department_id,
    )

    body = {
        "success": True,
        "message": "Department analytics retrieved",
        "data": [
            {
                "department_id": str(row["department_id"]) if row["department_id"] is not None else None,
                "department_name": row["department_name"],
                "active_tasks": row["active_tasks"],
                "completed_tasks": row["completed_tasks"],
                "overdue_tasks": row["overdue_tasks"],
                "request_volume": row["request_volume"],
            }
            for row in results
        ],
        "meta": {"period_start": period_start.isoformat(), "period_end": period_end.isoformat()},
    }
    return jsonify(body), 200


@analytics_bp.route("/organizations/<uuid:organization_id>/analytics/finance", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def get_analytics_finance(organization_id):
    _require_financial_reports()
    query = _validate_query(FinancialAnalyticsQuery, request.args.to_dict())
    organization_timezone = g.current_membership.organization.timezone
    period_start, period_end = resolve_period_filter(
        query.period, organization_timezone, period_start=query.period_start, period_end=query.period_end
    )

    analytics = get_financial_analytics(
        organization_id,
        organization_timezone,
        g.permission_scope,
        g.current_membership.role,
        period_start=period_start,
        period_end=period_end,
    )

    body = {
        "success": True,
        "message": "Financial analytics retrieved",
        "data": {
            **financial_summary_public(analytics),
            "revenue_by_day": [
                {"date": row["date"].isoformat(), "currency": row["currency"], "amount": str(row["amount"])}
                for row in analytics["revenue_by_day"]
            ],
            "invoice_distribution": analytics["invoice_distribution"],
        },
    }
    return jsonify(body), 200


@analytics_bp.route("/organizations/<uuid:organization_id>/analytics/overview/export", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def export_analytics_overview(organization_id):
    query = _validate_query(OverviewExportQuery, request.args.to_dict())
    organization = g.current_membership.organization
    period_start, period_end = resolve_period_filter(
        query.period, organization.timezone, period_start=query.period_start, period_end=query.period_end
    )

    metrics = get_overview_metrics(
        organization_id,
        organization.timezone,
        g.permission_scope,
        period_start=period_start,
        period_end=period_end,
        include_finance=can_view_financial_reports(g.current_membership.role),
    )

    content = build_overview_export(metrics, organization.name, query.format)
    filename = f"overview-{period_start.isoformat()}-to-{period_end.isoformat()}"
    return _export_response(content, query.format, filename)


@analytics_bp.route("/organizations/<uuid:organization_id>/analytics/employees/export", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def export_analytics_employees(organization_id):
    query = _validate_query(EmployeeExportQuery, request.args.to_dict())
    organization = g.current_membership.organization
    period_start, period_end = resolve_period_filter(
        query.period, organization.timezone, period_start=query.period_start, period_end=query.period_end
    )

    if query.target_membership_id is not None:
        get_target_membership_or_404(organization_id, query.target_membership_id)

    results = get_employee_performance(
        organization_id,
        organization.timezone,
        g.permission_scope,
        g.current_membership.id,
        period_start=period_start,
        period_end=period_end,
        target_membership_id=query.target_membership_id,
    )

    content = build_employee_export(results, organization.name, period_start, period_end, query.format)
    filename = f"employee-performance-{period_start.isoformat()}-to-{period_end.isoformat()}"
    return _export_response(content, query.format, filename)


@analytics_bp.route("/organizations/<uuid:organization_id>/analytics/departments/export", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def export_analytics_departments(organization_id):
    query = _validate_query(DepartmentExportQuery, request.args.to_dict())
    organization = g.current_membership.organization
    period_start, period_end = resolve_period_filter(
        query.period, organization.timezone, period_start=query.period_start, period_end=query.period_end
    )

    if query.department_id is not None:
        get_department_or_404(organization_id, query.department_id)

    results = get_department_analytics(
        organization_id,
        organization.timezone,
        g.permission_scope,
        period_start=period_start,
        period_end=period_end,
        department_id=query.department_id,
    )

    content = build_department_export(results, organization.name, period_start, period_end, query.format)
    filename = f"department-analytics-{period_start.isoformat()}-to-{period_end.isoformat()}"
    return _export_response(content, query.format, filename)


@analytics_bp.route("/organizations/<uuid:organization_id>/analytics/finance/export", methods=["GET"])
@login_required
@require_permission(Permission.ANALYTICS_VIEW)
def export_analytics_finance(organization_id):
    _require_financial_reports()
    query = _validate_query(FinancialExportQuery, request.args.to_dict())
    organization = g.current_membership.organization
    period_start, period_end = resolve_period_filter(
        query.period, organization.timezone, period_start=query.period_start, period_end=query.period_end
    )

    analytics = get_financial_analytics(
        organization_id,
        organization.timezone,
        g.permission_scope,
        g.current_membership.role,
        period_start=period_start,
        period_end=period_end,
    )

    content = build_finance_export(analytics, organization.name, query.format)
    filename = f"financial-report-{period_start.isoformat()}-to-{period_end.isoformat()}"
    return _export_response(content, query.format, filename)
