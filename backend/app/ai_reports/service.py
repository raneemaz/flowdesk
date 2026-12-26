"""FD-058: AI report persistence (store report + snapshot + generation
metadata, FR-040/FR-042). Lives in its own top-level module rather
than inside `app.ai` - `app.ai` stays the stateless generation
pipeline it was built as in FD-055/056/057 (no DB model, no HTTP
routes); this module owns the one genuinely new persisted entity
(`AIReport`) and its HTTP surface, the same separation
`app.analytics` (computes, owns no model) and `app.invoices`/
`app.payments` (own their own models) already draw elsewhere in this
codebase.

`save_ai_report` is pure persistence - no AI call, no snapshot
computation - and `generate_and_store_report` is the one function
that actually ties FD-057's `generate_report_for_organization` to it.
Splitting them this way means a caller already holding a
`GeneratedWeeklyReport` (so a future retry path, FD-059, could in
principle regenerate once and persist separately) is never forced
through a second AI call just to persist, and `save_ai_report` itself
is trivially unit-testable with no provider/network involved at all.

**Collision handling**: `AIReport`'s own `UniqueConstraint` on
`(organization_id, report_type, period_start, period_end)` means a
second `save_ai_report` call for the same organization/type/period
raises `IntegrityError`, caught here and re-raised as `APIError(409)`
- never a silent second row, never a silent overwrite. See
`app.models.ai_report.AIReport`'s own docstring for why this
constraint exists now rather than being retrofitted once FD-059
(Celery Beat, "retry-safe... no duplicates") actually needs it.

**A failed generation never produces a misleading "successful"
report** (Epic E08's own acceptance criterion): `generate_and_store_report`
adds no `except` of its own around the generation call -
`AIReportGenerationError` from `app.ai.service` propagates unchanged,
and nothing is ever written to the database unless generation
actually succeeded first.

**Finance is withheld per viewer, not per report** (spec Section 35
#9: finance figures are Owner/Accountant only; Managers keep AI
Reports). A weekly report is one row the whole organization shares,
so the stored row always keeps everything, and
`public_ai_report_dict` decides at read time what a given viewer
gets. For a viewer without `FINANCIAL_REPORTS_VIEW` it nulls
`metrics_snapshot.finance` and `metrics_snapshot.overview.monthly_*`
and blanks the finance narrative (`summary.financial_overview`/
`financial_recommendations`/`financial_missing_data`). That is
enough because `app.ai.service` writes every other section from a
finance-free snapshot (see `app.ai.schemas`). Reports stored before
that split (no `financial_recommendations` key in `summary`) had
every section written from the full snapshot, so for those the whole
narrative and recommendations are withheld from such viewers
(`narrative_withheld: true`); their redacted metrics stay visible."""

import copy
import uuid
from datetime import date
from typing import Any

from sqlalchemy.exc import IntegrityError

from app.ai.limits import AIDeadline, AIUsageContext, allow_result_statement_time
from app.ai.providers import AIProvider
from app.ai.schemas import WeeklyReportOutput
from app.ai.service import generate_report_for_organization
from app.errors import APIError
from app.extensions import db
from app.models import AIReport, Organization

_PROVIDER_NAME = "anthropic"  # the one real AIProvider this project implements (FD-055, Section 35 decision #12)


def report_already_exists_error() -> APIError:
    return APIError(
        "A report for this organization, type, and period already exists.",
        status_code=409,
        code="REPORT_ALREADY_EXISTS",
        details={"period": "a report for this period already exists"},
    )


def ai_report_exists(organization_id: uuid.UUID, report_type: str, period_start: date, period_end: date) -> bool:
    return (
        db.session.query(AIReport.id)
        .filter_by(
            organization_id=organization_id, report_type=report_type, period_start=period_start, period_end=period_end
        )
        .first()
        is not None
    )


def save_ai_report(
    organization_id: uuid.UUID,
    report_type: str,
    metrics_snapshot: dict,
    report: WeeklyReportOutput,
    *,
    provider_name: str = _PROVIDER_NAME,
) -> AIReport:
    ai_report = AIReport(
        organization_id=organization_id,
        report_type=report_type,
        period_start=report.period_start,
        period_end=report.period_end,
        metrics_snapshot=metrics_snapshot,
        summary={
            "business_overview": report.business_overview,
            "employee_productivity": report.employee_productivity,
            "financial_overview": report.financial_overview,
            "operational_problems": report.operational_problems,
            "missing_data": report.missing_data,
            # Finance-only call's output (app.ai.service); its presence
            # also marks the report as finance-separated - see
            # public_ai_report_dict.
            "financial_recommendations": report.financial_recommendations,
            "financial_missing_data": report.financial_missing_data,
        },
        recommendations=report.recommendations,
        model=report.model,
        provider=provider_name,
        generated_at=report.generated_at,
    )
    db.session.add(ai_report)
    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise report_already_exists_error() from exc
    return ai_report


def generate_and_store_report(
    organization: Organization,
    *,
    period_start: date,
    period_end: date,
    report_type: str = "weekly",
    provider: AIProvider | None = None,
    deadline: AIDeadline | None = None,
    usage: AIUsageContext | None = None,
) -> AIReport:
    # Checked before the paid AI call (F11/F13): a period that already
    # has a report is refused without spending budget or holding a
    # worker for the generation. The unique constraint in
    # save_ai_report still closes the race between two concurrent calls.
    if ai_report_exists(organization.id, report_type, period_start, period_end):
        raise report_already_exists_error()
    generated = generate_report_for_organization(
        organization,
        period_start=period_start,
        period_end=period_end,
        provider=provider,
        deadline=deadline,
        usage=usage,
    )
    if deadline is not None:
        allow_result_statement_time()
    return save_ai_report(organization.id, report_type, generated.metrics_snapshot, generated.output)


_OVERVIEW_MONEY_FIELDS = ("monthly_invoiced", "monthly_collected", "money_by_currency")
_NON_FINANCE_NARRATIVE_FIELDS = ("business_overview", "employee_productivity", "operational_problems")


def public_ai_report_dict(report: AIReport, *, include_finance: bool) -> dict[str, Any]:
    """The one serializer every AI report response uses.
    `include_finance` must be `can_view_financial_reports(<caller's own
    membership role>)` - it has no default so no caller can forget it.
    See this module's docstring for what is withheld and why. Adds two
    flags to `AIReport.to_public_dict()`: `finance_redacted` (finance
    parts withheld from this viewer) and `narrative_withheld` (an older,
    not finance-separated report whose whole narrative is withheld)."""
    data = report.to_public_dict()
    data["finance_redacted"] = not include_finance
    data["narrative_withheld"] = False
    if include_finance:
        return data

    snapshot = copy.deepcopy(data["metrics_snapshot"]) if isinstance(data["metrics_snapshot"], dict) else {}
    if "finance" in snapshot:
        snapshot["finance"] = None
    overview = snapshot.get("overview")
    if isinstance(overview, dict):
        for key in _OVERVIEW_MONEY_FIELDS:
            if key in overview:
                overview[key] = None
    data["metrics_snapshot"] = snapshot

    summary = dict(data["summary"]) if isinstance(data["summary"], dict) else {}
    finance_separated = "financial_recommendations" in summary
    summary["financial_overview"] = None
    summary["financial_recommendations"] = []
    summary["financial_missing_data"] = []
    if not finance_separated:
        for key in _NON_FINANCE_NARRATIVE_FIELDS:
            summary[key] = None
        summary["missing_data"] = []
        data["recommendations"] = []
        data["narrative_withheld"] = True
    data["summary"] = summary
    return data


def list_ai_reports(organization_id: uuid.UUID, *, page: int, per_page: int) -> tuple[list[AIReport], int]:
    query = db.session.query(AIReport).filter_by(organization_id=organization_id)
    total = query.count()
    reports = query.order_by(AIReport.period_start.desc()).offset((page - 1) * per_page).limit(per_page).all()
    return reports, total


def get_ai_report_or_404(organization_id: uuid.UUID, report_id: uuid.UUID) -> AIReport:
    report = db.session.query(AIReport).filter_by(id=report_id, organization_id=organization_id).first()
    if report is None:
        raise APIError("Not found.", status_code=404, code="NOT_FOUND")
    return report
