"""FD-059: the scheduled weekly AI report job's real logic (Section
14: "Weekly business/AI summary | Once per week, per organization, in
the org's own timezone"; Section 35 open decision #11, resolved at
the user's explicit direction: every Monday at 06:00 in each
organization's own local time, covering the preceding Monday-Sunday
week.

**Only organizations with activity that week** (Section 35 #11/#12,
later decided by the product owner; findings F5/F12): an organization
is reported on only if at least one task, task history entry,
customer request, request history entry or payment of its own was
created or updated, or an invoice created, during the reported week
(its own local midnight-to-midnight bounds; invoice updates don't count
because the overdue refresh updates invoices automatically). Others are skipped and logged, with no
AI call.

**Budgets and fair share**: every report draws on the organization's
own monthly AI budget, the account budget shared by all organizations
of the same owner of record (`app.ai.limits.owner_of_record_id`), and
the deployment-wide ceiling - including the headroom interactive AI
may not use (`app.ai.limits`); an organization whose
budget is used up is skipped
(logged), and once the deployment ceiling is reached the rest of the
run is skipped. Due organizations are processed round-robin by the
account that created them (each creator's oldest organization first,
then each creator's second, ...), so one account's organizations can
never all go ahead of another account's first one when the ceiling is
close.

**Bounded, one organization at a time** (F11): Beat's hourly sweep task
(`app.celery_app`) only plans the due organizations
(`plan_due_weekly_reports`) and queues one time-limited Celery task per
organization (`run_weekly_report_for_organization`) on the
`ai_scheduled` queue, so one large organization can never hold the
sweep or the others. Each report gets its own deadline
(`AI_SCHEDULED_REPORT_DEADLINE_SECONDS`) covering the snapshot's queries
and the AI calls.

**Celery-free by design** - `app.celery_app` wraps the functions
below in thin `@celery_app.task`s; this
module itself imports nothing Celery-related, so it's directly
unit-testable with no broker/worker involved (same "pure function +
thin framework wrapper" split this codebase already uses throughout,
e.g. `app.ai.providers.complete_with_retries`).

**"One organization's failure never blocks another's"** (Epic E08's
own acceptance criterion): every organization is processed inside its
own try/except; a provider failure or an already-existing report
(`409` - e.g. the same hour's Beat tick firing twice) is logged and
the loop continues, never propagated past that one organization.

**"No duplicates"**: this job never tracks "has this organization
already gotten a report this week" itself - it relies entirely on
`AIReport`'s own `UniqueConstraint` (FD-058) via `save_ai_report`'s
`409`. Re-running this job (a worker restart mid-sweep, a retried
Celery task, Beat double-firing) is always safe: an organization
already generated this week is skipped by the database, not by this
job's own bookkeeping - one less thing that could ever get out of
sync."""

import logging
from collections import OrderedDict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, or_

from app.ai.limits import (
    AIBudgetExhaustedError,
    AIDeadline,
    AILimitError,
    AIUsageContext,
    acquire_weekly_report_lock,
    REPORT_AI_CALLS,
    check_ai_budget_available,
    release_ai_slots,
)
from app.ai.service import AIReportGenerationError
from app.ai_reports.service import generate_and_store_report
from app.errors import APIError
from app.extensions import db
from app.models import CustomerRequest, Invoice, Organization, Payment, RequestHistory, Task, TaskHistory

logger = logging.getLogger(__name__)

_TARGET_WEEKDAY = 0  # date.weekday(): Monday == 0
_TARGET_HOUR = 6  # 06:00, in the organization's own local timezone


def _organization_local_time(organization: Organization, now_utc: datetime) -> datetime:
    """Identical in intent to `app.analytics.service._today_in_timezone`'s
    own invalid-timezone fallback - duplicated, not imported, same
    "don't cross-import a private per-module helper" convention this
    codebase already follows."""
    try:
        tz = ZoneInfo(organization.timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        tz = timezone.utc
    return now_utc.astimezone(tz)


def _is_due_now(organization: Organization, now_utc: datetime) -> bool:
    local_time = _organization_local_time(organization, now_utc)
    return local_time.weekday() == _TARGET_WEEKDAY and local_time.hour == _TARGET_HOUR


def _preceding_week(local_date: date) -> tuple[date, date]:
    """`local_date` is "today" in the organization's own local time
    (a Monday, since this is only ever called when `_is_due_now` just
    confirmed that) - the week this report covers is the one that
    just ended: the Sunday before `local_date`, back through the
    Monday 7 days before `local_date`."""
    period_end = local_date - timedelta(days=1)
    period_start = period_end - timedelta(days=6)
    return period_start, period_end


def _local_bounds_utc(organization: Organization, period_start: date, period_end: date) -> tuple[datetime, datetime]:
    """The reported week as [local Monday 00:00, local next-Monday 00:00)
    in the organization's own timezone, as aware datetimes."""
    tz = _organization_local_time(organization, datetime.now(timezone.utc)).tzinfo
    start = datetime.combine(period_start, time.min, tzinfo=tz)
    end = datetime.combine(period_end + timedelta(days=1), time.min, tzinfo=tz)
    return start, end


def _had_activity(organization: Organization, period_start: date, period_end: date) -> bool:
    """True if any of the organization's own business records was
    created or updated in the reported week (invoices: created only -
    see below). Organization settings changes deliberately don't
    count."""
    start, end = _local_bounds_utc(organization, period_start, period_end)

    def in_window(column):
        return and_(column >= start, column < end)

    for model in (Task, CustomerRequest, Payment):
        found = (
            db.session.query(model.id)
            .filter(
                model.organization_id == organization.id,
                or_(in_window(model.created_at), in_window(model.updated_at)),
            )
            .first()
        )
        if found is not None:
            return True
    # Invoices count only when created: app.invoices.service
    # ._refresh_overdue_invoices bulk-updates overdue invoices whenever
    # invoices are read, which bumps updated_at without anyone changing
    # anything.
    found = (
        db.session.query(Invoice.id)
        .filter(Invoice.organization_id == organization.id, in_window(Invoice.created_at))
        .first()
    )
    if found is not None:
        return True
    for model in (TaskHistory, RequestHistory):
        found = (
            db.session.query(model.id)
            .filter(model.organization_id == organization.id, in_window(model.created_at))
            .first()
        )
        if found is not None:
            return True
    return False


def _fair_share_order(organizations: list[Organization]) -> list[Organization]:
    """Round-robin over creators: every creator's oldest organization,
    then every creator's second-oldest, and so on. Creators are ordered
    by their oldest organization; an organization with no recorded
    creator is a group of its own."""
    groups: "OrderedDict[object, list[Organization]]" = OrderedDict()
    for organization in sorted(organizations, key=lambda org: (org.created_at, str(org.id))):
        creator = organization.created_by_user_id or ("org", organization.id)
        groups.setdefault(creator, []).append(organization)
    ordered: list[Organization] = []
    round_index = 0
    while len(ordered) < len(organizations):
        for members in groups.values():
            if round_index < len(members):
                ordered.append(members[round_index])
        round_index += 1
    return ordered


def _skip(results: list[dict], organization: Organization, detail: str) -> None:
    logger.info("Weekly AI report skipped for organization %s: %s", organization.id, detail)
    results.append({"organization_id": organization.id, "status": "skipped", "detail": detail})


def plan_due_weekly_reports(now: datetime | None = None) -> list[dict]:
    """The organizations at their own Monday-06:00 local time right now,
    in fair-share order, each as `{"organization_id", "period_start",
    "period_end"}` (dates, the week just ended). Cheap: no activity or
    budget check and no AI - those happen per organization in
    `run_weekly_report_for_organization`, which the Celery sweep runs as
    one bounded task per organization."""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    due: list[Organization] = []
    for organization in db.session.query(Organization).all():
        try:
            if _is_due_now(organization, now_utc):
                due.append(organization)
        except Exception:  # noqa: BLE001 - one bad row must not end the sweep
            logger.exception("Could not check whether organization %s is due", organization.id)

    plan: list[dict] = []
    for organization in _fair_share_order(due):
        local_date = _organization_local_time(organization, now_utc).date()
        period_start, period_end = _preceding_week(local_date)
        plan.append({"organization_id": organization.id, "period_start": period_start, "period_end": period_end})
    return plan


def run_weekly_report_for_organization(organization_id, period_start: date, period_end: date) -> dict:
    """One organization's weekly report: activity check, budget
    pre-check, then generation under its own deadline
    (`AI_SCHEDULED_REPORT_DEADLINE_SECONDS`, covering the snapshot's
    queries and the AI calls). Returns `{"organization_id", "status":
    "generated"|"skipped"|"failed", "detail"}`, where a skip's detail is
    `no_activity`, `organization_budget_exhausted`,
    `creator_budget_exhausted`, `deployment_budget_exhausted`,
    `not_found`, `already_running` (another run holds this organization
    and period's lock) or the existing report's 409 message. Never
    raises."""
    organization = db.session.get(Organization, organization_id)
    if organization is None:
        return {"organization_id": organization_id, "status": "skipped", "detail": "not_found"}
    # A double-fired Beat tick or a redelivered task must not run two
    # generations of the same report at once (each would spend AI budget
    # before the unique constraint refuses the second).
    try:
        lock = acquire_weekly_report_lock(organization.id, period_start)
    except AILimitError as exc:
        logger.warning("Weekly AI report lock unavailable for organization %s: %s", organization.id, exc.message)
        return {"organization_id": organization.id, "status": "failed", "detail": exc.message}
    if lock is None:
        results: list[dict] = []
        _skip(results, organization, "already_running")
        return results[0]
    try:
        return _run_weekly_report_locked(organization, period_start, period_end)
    finally:
        release_ai_slots(lock)


def _run_weekly_report_locked(organization: Organization, period_start: date, period_end: date) -> dict:
    results: list[dict] = []
    try:
        if not _had_activity(organization, period_start, period_end):
            _skip(results, organization, "no_activity")
            return results[0]

        # Raises AIBudgetExhaustedError (handled below) when the
        # organization's, its owner of record's or the deployment's budget is
        # too low for both of a report's calls - checked before building
        # the snapshot.
        check_ai_budget_available(AIUsageContext.scheduled(organization), min_requests=REPORT_AI_CALLS)

        report = generate_and_store_report(
            organization,
            period_start=period_start,
            period_end=period_end,
            deadline=AIDeadline.for_scheduled_report(),
        )
    except AIBudgetExhaustedError as exc:
        db.session.rollback()
        _skip(results, organization, f"{exc.scope}_budget_exhausted")
        return results[0]
    except AIReportGenerationError as exc:
        db.session.rollback()
        logger.warning("Weekly AI report generation failed for organization %s: %s", organization.id, exc)
        return {"organization_id": organization.id, "status": "failed", "detail": str(exc)}
    except APIError as exc:
        db.session.rollback()
        if exc.status_code == 409:
            _skip(results, organization, exc.message)
            return results[0]
        logger.warning("Weekly AI report failed for organization %s: %s", organization.id, exc.message)
        return {"organization_id": organization.id, "status": "failed", "detail": exc.message}
    except AILimitError as exc:
        db.session.rollback()
        logger.warning("Weekly AI report failed for organization %s: %s", organization.id, exc.message)
        return {"organization_id": organization.id, "status": "failed", "detail": exc.message}
    except Exception as exc:  # noqa: BLE001 - see the module docstring
        db.session.rollback()
        if type(exc).__name__ == "SoftTimeLimitExceeded":
            raise  # Celery's backstop: let the task end here
        logger.exception("Weekly AI report failed unexpectedly for organization %s", organization.id)
        return {"organization_id": organization.id, "status": "failed", "detail": type(exc).__name__}

    logger.info("Generated weekly AI report %s for organization %s", report.id, organization.id)
    return {"organization_id": organization.id, "status": "generated", "detail": str(report.id)}


def run_due_weekly_reports(now: datetime | None = None) -> list[dict]:
    """Runs every due organization's weekly report in this process, one
    after another (`plan_due_weekly_reports` +
    `run_weekly_report_for_organization`); used by tests and by hand.
    Production's Celery sweep (`app.celery_app`) instead dispatches one
    time-limited task per organization, so one organization can't hold
    the sweep. Returns one result dict per due organization. Once the
    deployment ceiling is reached, the rest of the run is skipped
    (`deployment_budget_exhausted`) without further checks."""
    results: list[dict] = []
    deployment_exhausted = False
    for item in plan_due_weekly_reports(now):
        if deployment_exhausted:
            organization = db.session.get(Organization, item["organization_id"])
            _skip(results, organization, "deployment_budget_exhausted")
            continue
        result = run_weekly_report_for_organization(item["organization_id"], item["period_start"], item["period_end"])
        results.append(result)
        if result["detail"] == "deployment_budget_exhausted":
            deployment_exhausted = True
    return results
