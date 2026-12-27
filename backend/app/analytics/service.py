"""FD-051: the analytics service - deterministic metrics, explicit
periods, org-scoped (this task's own title names all three required
properties). FD-052 ("analytics API... date filters") added the one
function below that resolves FR-034's named date-filter taxonomy
(`resolve_period_filter`) plus the routes/schemas that call into this
module over HTTP (`app.analytics.routes`/`app.analytics.schemas`) -
everything else here is still FD-051's own, unchanged. The four
`get_*` functions below take `period_start`/`period_end` as
**required, already-resolved** arguments - "explicit periods" means
they never infer or default a period themselves, unlike
`app.invoices.service.get_financial_summary` (FD-044), which predates
this requirement and still defaults to the current calendar month when
omitted. That leniency is left alone; every call into it from here
always passes explicit dates.

Design principle #5 (spec Section 4.2): "Explainable analytics -
calculations are deterministic and traceable to stored data." Every
number below is a plain aggregate (`COUNT`/`SUM`/`AVG`) over real rows,
never estimated, interpolated, or carried over from a cache. Principle
#6 ("AI as an interpreter, not an accountant") is why there is no
AI-facing summarization here - a later epic (AIReport, FD-055+)
*consumes* this service's output as its own `metrics_snapshot`, never
the reverse.

**Four categories, matching FD-052's own title ("overview/employee/
department/finance") and FR-030/031/032/033** - the FRs, not the
`Permission.ANALYTICS_VIEW` comments, are what actually define the
category boundaries used here:
- `get_overview_metrics` (FR-030) - FULL scope only (Owner/Manager;
  Section 12.3 only ever lists an org-wide overview on their own
  dashboards).
- `get_employee_performance` (FR-031) - FULL sees any/every employee;
  OWN (Employee) is silently forced to the caller's own membership
  regardless of what was asked, same oracle-prevention convention
  `app.tasks.service.list_tasks` already established for `assigned`
  scope.
- `get_department_analytics` (FR-032) - FULL scope only (Section
  12.3's "department-level activity" is named only on the Manager
  dashboard).
- `get_financial_analytics` (FR-033) - FULL, **or** LIMITED when the
  caller's role is Accountant (`ANALYTICS_VIEW`'s own LIMITED comment:
  "the financial analytics subset... not operational/task/employee
  analytics") - same scope+role disambiguation pattern
  `app.activity.service.list_activity` already established for a
  LIMITED value with more than one meaning.
  On top of that the caller's role must hold `FINANCIAL_REPORTS_VIEW`
  (spec Section 35 #9: Owner/Accountant only), so a Manager's FULL
  `ANALYTICS_VIEW` no longer reaches it; `get_overview_metrics`' two
  money fields follow the same rule via its `include_finance` flag.

**CustomerSupport's own LIMITED grant ("the customer/request analytics
subset (volume, resolution time)") has no matching function here** -
a deliberate, documented gap, not an oversight: FR-030 through FR-033
name exactly four categories, none of them a customer/request-specific
one, and Section 12.3's own CustomerSupport dashboard ("open/waiting
requests, assignments, response workload") is already fully served by
the real-time `GET .../customer-requests` list endpoint FD-037 already
built, with its own filters - there is no FR asking for a *historical/
aggregate* customer-analytics view for this role. Revisiting this is a
decision for whichever future task (if any) actually names that
requirement, not something to invent here.

**Department-level request volume is derived, not stored** -
`CustomerRequest` has no `department_id` of its own (its own model
docstring: "unlike Task, FR-018 never lists a department"), so
`get_department_analytics` attributes a request to a department via
its assignee's own `EmployeeProfile.department_id` (a join). A request
with no assignee, or whose assignee has no `EmployeeProfile` row yet,
contributes to no department's count - never silently folded into an
arbitrary bucket.

**A cross-organization `target_membership_id`/`department_id` yields
an empty result, never an error** - `get_employee_performance`/
`get_department_analytics` filter the given id by `organization_id`
and simply produce nothing for one that doesn't resolve, the same
"indistinguishable from legitimate empty data, no existence oracle"
shape every other cross-tenant case in this codebase uses. This means
neither function can tell a future route layer "that id isn't yours";
FD-052's own route must do its own membership/department
existence-and-ownership lookup first if it wants to return `404`
rather than `200` with an empty list/array for a bad id.

**No separate "trend" computation** - FR-032's "completion trends" and
the Epic's own caution ("no fabricated trends when comparison data is
missing") are deliberately not built as a dedicated time-series field
here. Every count below is already period-scoped; a caller wanting a
trend calls this twice (once per period) and compares the two real,
independently-computed results - inventing an interpolated/synthetic
single-call "trend" field risks exactly the fabrication the Epic
criterion warns against, for a shape no FR actually specifies.
"""

import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func

from app.authz.permissions import PermissionScope
from app.authz.service import can_view_financial_reports
from app.errors import APIError
from app.extensions import db
from app.invoices.service import get_financial_summary, ordered_currencies
from app.models import (
    CustomerRequest,
    Department,
    EmployeeProfile,
    Invoice,
    InvoiceStatus,
    Membership,
    MembershipRole,
    MembershipStatus,
    Payment,
    RequestStatus,
    Task,
    TaskHistory,
    TaskStatus,
    User,
)

_TERMINAL_TASK_STATUSES = (TaskStatus.COMPLETED, TaskStatus.CANCELLED)
_OPEN_REQUEST_STATUSES_EXCLUDED = (RequestStatus.RESOLVED, RequestStatus.CLOSED)
# Duplicated from app.invoices.service's own (private) constant of the
# same name/values - same "don't cross-import a private per-module
# helper" convention `_today_in_timezone` below already follows.
_EVER_INVOICED_STATUSES = (InvoiceStatus.SENT, InvoiceStatus.PARTIALLY_PAID, InvoiceStatus.OVERDUE, InvoiceStatus.PAID)


def _require_full_scope(scope: PermissionScope) -> None:
    if scope != PermissionScope.FULL:
        raise APIError("You do not have permission to do this.", status_code=403, code="FORBIDDEN")


def _validate_period(period_start: date, period_end: date) -> None:
    if period_end < period_start:
        raise APIError(
            "period_end must not be before period_start.",
            status_code=422,
            code="INVALID_PERIOD",
            details={"period_end": "must not be before period_start"},
        )


def _today_in_timezone(organization_timezone: str, *, now: datetime | None = None) -> date:
    """Identical in intent to `app.tasks.service._today_in_timezone`/
    `app.invoices.service._today_in_timezone` (FD-033/FD-042) -
    duplicated rather than imported, same "no shared utility module for
    this yet" precedent those two already established."""
    try:
        tz = ZoneInfo(organization_timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        tz = timezone.utc
    reference = now if now is not None else datetime.now(timezone.utc)
    return reference.astimezone(tz).date()


def _datetime_range(period_start: date, period_end: date) -> tuple[datetime, datetime]:
    """An inclusive day-level `[start, end)` range for comparing a
    `date` period against a `timestamptz` column - same UTC-anchored
    simplification `app.tasks.service.list_tasks`'s own
    `created_from`/`created_to` filters already established (not
    org-timezone-aware; a deliberate, already-precedented
    simplification for day-level range filtering, not a new one
    introduced here)."""
    start = datetime.combine(period_start, time.min, tzinfo=timezone.utc)
    end = datetime.combine(period_end, time.min, tzinfo=timezone.utc) + timedelta(days=1)
    return start, end


def _sum_decimal(query) -> Decimal:
    result = query.scalar()
    return result if result is not None else Decimal("0.00")


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    """Duplicated from `app.invoices.service._current_month_bounds`'s
    own first-day/last-day-of-month logic (FD-044), generalized to any
    (year, month) so `resolve_period_filter` can reuse it for both
    `current_month` and `previous_month` - same "duplicate, don't
    cross-import" convention as every other private helper above."""
    period_start = date(year, month, 1)
    if month == 12:
        next_month_start = date(year + 1, 1, 1)
    else:
        next_month_start = date(year, month + 1, 1)
    period_end = next_month_start - timedelta(days=1)
    return period_start, period_end


def resolve_period_filter(
    period: str,
    organization_timezone: str,
    *,
    period_start: date | None = None,
    period_end: date | None = None,
    now: datetime | None = None,
) -> tuple[date, date]:
    """FD-052 (FR-034): resolves the named date-filter taxonomy into
    the explicit `(period_start, period_end)` pair every function
    above requires as an already-resolved argument - the module
    docstring's own forward reference to this task. `last_7_days`/
    `last_30_days`/`last_90_days` are inclusive of today (`today - 6`
    through `today` for "last 7 days"). `current_month`/
    `previous_month` reuse the exact first-day/last-day-of-month
    convention `app.invoices.service._current_month_bounds` (FD-044)
    already established - the full month, not bounded to today, via
    `_month_bounds` above.

    `custom` trusts `period_start`/`period_end` as already given and
    validated (not inverted) - the route's own pydantic query schema
    (`app.analytics.schemas._PeriodQuery`) is the one place that
    enforces "both given, together, only for custom"; this is only a
    defensive re-check in case some other, future caller reaches this
    function without going through that schema first."""
    today = _today_in_timezone(organization_timezone, now=now)

    if period == "custom":
        if period_start is None or period_end is None:
            raise APIError(
                "period_start and period_end are required when period is custom.",
                status_code=422,
                code="VALIDATION_ERROR",
                details={"period": "period_start and period_end are required when period is custom"},
            )
        _validate_period(period_start, period_end)
        return period_start, period_end

    if period == "last_7_days":
        return today - timedelta(days=6), today
    if period == "last_30_days":
        return today - timedelta(days=29), today
    if period == "last_90_days":
        return today - timedelta(days=89), today
    if period == "current_month":
        return _month_bounds(today.year, today.month)
    if period == "previous_month":
        if today.month == 1:
            return _month_bounds(today.year - 1, 12)
        return _month_bounds(today.year, today.month - 1)

    raise APIError(
        "Unknown period.", status_code=422, code="VALIDATION_ERROR", details={"period": "unrecognized period value"}
    )


def get_overview_metrics(
    organization_id: uuid.UUID,
    organization_timezone: str,
    scope: PermissionScope,
    *,
    period_start: date,
    period_end: date,
    include_finance: bool,
    now: datetime | None = None,
) -> dict:
    """FR-030. FULL scope only. `employee_count`/`active_tasks`/
    `overdue_tasks`/`open_requests` are current-state snapshots (not
    period-scoped - "how many right now", same convention
    `app.invoices.service._refresh_overdue_invoices`'s own
    `overdue_invoice_count` already uses); `completed_tasks` and the
    two money fields are the ones this period actually bounds.
    `monthly_collected` reuses `get_financial_summary`'s own
    `monthly_revenue_collected` computation exactly (and gets its
    overdue-invoice refresh as a side effect) rather than duplicating
    it; `monthly_invoiced` is this module's own query, since
    `get_financial_summary`'s own `total_invoiced` is deliberately
    all-time, not period-scoped (FD-044).

    **`include_finance` is security-relevant and has no default**, so
    every caller must decide it explicitly. Over a custom all-time
    range the two money fields equal `total_invoiced`/`total_collected`
    (and so the outstanding balance), and single-day ranges rebuild
    `revenue_by_day` - the same data `get_financial_analytics` reserves
    for `FINANCIAL_REPORTS_VIEW` (spec Section 35 #9: finance analytics
    is Owner/Accountant only). HTTP and AI-assistant callers pass
    `can_view_financial_reports(<caller's own membership role>)`; when
    it is False both money fields come back as `None` and neither
    money query runs."""
    _require_full_scope(scope)
    _validate_period(period_start, period_end)
    today = _today_in_timezone(organization_timezone, now=now)

    employee_count = (
        db.session.query(func.count(Membership.id))
        .filter(Membership.organization_id == organization_id, Membership.status == MembershipStatus.ACTIVE)
        .scalar()
    )

    active_tasks = (
        db.session.query(func.count(Task.id))
        .filter(Task.organization_id == organization_id, Task.status.notin_(_TERMINAL_TASK_STATUSES))
        .scalar()
    )

    history_start, history_end = _datetime_range(period_start, period_end)
    completed_tasks = (
        db.session.query(func.count(TaskHistory.id))
        .filter(
            TaskHistory.organization_id == organization_id,
            TaskHistory.event_type == "status_changed",
            TaskHistory.new_value == TaskStatus.COMPLETED.value,
            TaskHistory.created_at >= history_start,
            TaskHistory.created_at < history_end,
        )
        .scalar()
    )

    overdue_tasks = (
        db.session.query(func.count(Task.id))
        .filter(
            Task.organization_id == organization_id,
            Task.due_date.isnot(None),
            Task.due_date < today,
            Task.status.notin_(_TERMINAL_TASK_STATUSES),
        )
        .scalar()
    )

    open_requests = (
        db.session.query(func.count(CustomerRequest.id))
        .filter(
            CustomerRequest.organization_id == organization_id,
            CustomerRequest.status.notin_(_OPEN_REQUEST_STATUSES_EXCLUDED),
        )
        .scalar()
    )

    monthly_invoiced = None
    monthly_collected = None
    money_by_currency = None
    if include_finance:
        # F-01: grouped by currency, never summed across currencies. The
        # scalar fields stay for single-currency organizations and are
        # None when more than one currency is involved.
        invoiced_rows = dict(
            db.session.query(Invoice.currency, func.sum(Invoice.total))
            .filter(
                Invoice.organization_id == organization_id,
                Invoice.status.in_(_EVER_INVOICED_STATUSES),
                Invoice.issue_date.isnot(None),
                Invoice.issue_date >= period_start,
                Invoice.issue_date <= period_end,
            )
            .group_by(Invoice.currency)
            .all()
        )
        summary = get_financial_summary(
            organization_id, organization_timezone, period_start=period_start, period_end=period_end, now=now
        )
        collected_rows = {
            row["currency"]: row["monthly_revenue_collected"]
            for row in summary["currency_totals"]
            if row["monthly_revenue_collected"] != Decimal("0.00")
        }
        money_by_currency = [
            {
                "currency": code,
                "invoiced": invoiced_rows.get(code) or Decimal("0.00"),
                "collected": collected_rows.get(code, Decimal("0.00")),
            }
            for code in ordered_currencies(organization_id, invoiced_rows, collected_rows)
        ]
        if len(money_by_currency) == 1:
            monthly_invoiced = money_by_currency[0]["invoiced"]
            monthly_collected = money_by_currency[0]["collected"]

    return {
        "period_start": period_start,
        "period_end": period_end,
        "employee_count": employee_count,
        "active_tasks": active_tasks,
        "completed_tasks": completed_tasks,
        "overdue_tasks": overdue_tasks,
        "open_requests": open_requests,
        "monthly_invoiced": monthly_invoiced,
        "monthly_collected": monthly_collected,
        "money_by_currency": money_by_currency,
    }


def get_employee_performance(
    organization_id: uuid.UUID,
    organization_timezone: str,
    scope: PermissionScope,
    caller_membership_id: uuid.UUID,
    *,
    period_start: date,
    period_end: date,
    target_membership_id: uuid.UUID | None = None,
) -> list[dict]:
    """FR-031 ("raw task counts are not a complete performance
    measure" - `completion_rate`/`avg_completion_time_hours` are
    included for exactly that reason, not as a replacement for the raw
    counts, which stay alongside them). `OWN` scope (Employee) is
    silently forced to the caller's own membership regardless of
    `target_membership_id` - never a flat 403, same oracle-prevention
    convention `list_tasks`'s own `assigned` scope already established.
    `FULL` (Owner/Manager) may pass `target_membership_id` to scope to
    one employee, or omit it for every active employee in the org.
    Any other scope is rejected.

    `assigned_tasks` counts tasks **created** within the period whose
    *current* assignee is this member - a documented simplification: a
    task reassigned into this member mid-period, but created earlier,
    isn't counted as "assigned" to them this period even though the
    reassignment itself happened in-period. `completed_tasks` is the
    precise one: every `TaskHistory` row marking *this member's* task
    completed within the period, which also drives
    `avg_completion_time_hours` (completion event time minus the
    task's own `created_at`, averaged over that same set - never
    computed from a different set than the count it's paired with).
    `completion_rate`/`avg_completion_time_hours` are `None`, never
    `0`/fabricated, when their denominator is zero - no performance
    signal exists to report yet.
    """
    if scope == PermissionScope.OWN:
        membership_ids = [caller_membership_id]
    elif scope == PermissionScope.FULL:
        if target_membership_id is not None:
            membership_ids = [target_membership_id]
        else:
            membership_ids = [
                row[0]
                for row in db.session.query(Membership.id)
                .filter(Membership.organization_id == organization_id, Membership.status == MembershipStatus.ACTIVE)
                .all()
            ]
    else:
        raise APIError("You do not have permission to do this.", status_code=403, code="FORBIDDEN")

    _validate_period(period_start, period_end)
    task_created_start, task_created_end = _datetime_range(period_start, period_end)
    history_start, history_end = task_created_start, task_created_end
    today = _today_in_timezone(organization_timezone)

    # F-26: one query per measure for every member at once, instead of
    # five per member. Same filters as before, grouped by assignee; the
    # per-member arithmetic and the order of `membership_ids` are kept.
    if not membership_ids:
        return []
    names = dict(
        db.session.query(Membership.id, User.name)
        .join(User, User.id == Membership.user_id)
        .filter(Membership.organization_id == organization_id, Membership.id.in_(membership_ids))
        .all()
    )
    assigned_by_member = dict(
        db.session.query(Task.assignee_membership_id, func.count(Task.id))
        .filter(
            Task.organization_id == organization_id,
            Task.assignee_membership_id.in_(membership_ids),
            Task.created_at >= task_created_start,
            Task.created_at < task_created_end,
        )
        .group_by(Task.assignee_membership_id)
        .all()
    )
    completions_by_member: dict[uuid.UUID, list[tuple[datetime, datetime]]] = {}
    for assignee_id, completed_at, task_created_at in (
        db.session.query(Task.assignee_membership_id, TaskHistory.created_at, Task.created_at)
        .join(Task, TaskHistory.task_id == Task.id)
        .filter(
            TaskHistory.organization_id == organization_id,
            TaskHistory.event_type == "status_changed",
            TaskHistory.new_value == TaskStatus.COMPLETED.value,
            TaskHistory.created_at >= history_start,
            TaskHistory.created_at < history_end,
            Task.assignee_membership_id.in_(membership_ids),
        )
        .all()
    ):
        completions_by_member.setdefault(assignee_id, []).append((completed_at, task_created_at))
    overdue_by_member = dict(
        db.session.query(Task.assignee_membership_id, func.count(Task.id))
        .filter(
            Task.organization_id == organization_id,
            Task.assignee_membership_id.in_(membership_ids),
            Task.due_date.isnot(None),
            Task.due_date < today,
            Task.status.notin_(_TERMINAL_TASK_STATUSES),
        )
        .group_by(Task.assignee_membership_id)
        .all()
    )

    results = []
    for membership_id in membership_ids:
        # A membership outside this organization (e.g. a foreign target id)
        # has no name row here and is skipped, as before.
        if membership_id not in names:
            continue
        assigned_tasks = assigned_by_member.get(membership_id, 0)
        completion_rows = completions_by_member.get(membership_id, [])
        completed_tasks = len(completion_rows)
        if completed_tasks:
            total_hours = sum((completed_at - task_created_at).total_seconds() / 3600 for completed_at, task_created_at in completion_rows)
            avg_completion_time_hours = total_hours / completed_tasks
        else:
            avg_completion_time_hours = None
        completion_rate = (completed_tasks / assigned_tasks) if assigned_tasks else None

        results.append(
            {
                "membership_id": membership_id,
                "name": names[membership_id],
                "assigned_tasks": assigned_tasks,
                "completed_tasks": completed_tasks,
                "overdue_tasks": overdue_by_member.get(membership_id, 0),
                "completion_rate": completion_rate,
                "avg_completion_time_hours": avg_completion_time_hours,
            }
        )

    return results


def get_department_analytics(
    organization_id: uuid.UUID,
    organization_timezone: str,
    scope: PermissionScope,
    *,
    period_start: date,
    period_end: date,
    department_id: uuid.UUID | None = None,
) -> list[dict]:
    """FR-032. FULL scope only. One entry per active department in the
    organization (or just `department_id` if given), plus a trailing
    `department_id: None` entry for tasks genuinely unassigned to any
    department (`Task.department_id` is nullable) - never silently
    dropped. `request_volume` is derived via each request's assignee's
    own `EmployeeProfile.department_id` (see module docstring) and has
    no "no department" bucket of its own - an unattributable request
    (no assignee, or an assignee with no profile row) simply isn't
    counted anywhere, a different kind of gap than a task's genuinely
    nullable column.
    """
    _require_full_scope(scope)
    _validate_period(period_start, period_end)
    today = _today_in_timezone(organization_timezone)
    history_start, history_end = _datetime_range(period_start, period_end)
    request_start, request_end = _datetime_range(period_start, period_end)

    if department_id is not None:
        departments = (
            db.session.query(Department).filter_by(id=department_id, organization_id=organization_id).all()
        )
        include_unassigned = False
    else:
        departments = db.session.query(Department).filter_by(organization_id=organization_id).all()
        include_unassigned = True

    results = []
    for department in [*departments, None]:
        if department is None and not include_unassigned:
            continue
        dept_id = department.id if department is not None else None

        task_filter = [Task.organization_id == organization_id, Task.department_id == dept_id]
        active_tasks = (
            db.session.query(func.count(Task.id))
            .filter(*task_filter, Task.status.notin_(_TERMINAL_TASK_STATUSES))
            .scalar()
        )
        completed_tasks = (
            db.session.query(func.count(TaskHistory.id))
            .join(Task, TaskHistory.task_id == Task.id)
            .filter(
                TaskHistory.organization_id == organization_id,
                TaskHistory.event_type == "status_changed",
                TaskHistory.new_value == TaskStatus.COMPLETED.value,
                TaskHistory.created_at >= history_start,
                TaskHistory.created_at < history_end,
                Task.department_id == dept_id,
            )
            .scalar()
        )
        overdue_tasks = (
            db.session.query(func.count(Task.id))
            .filter(
                *task_filter,
                Task.due_date.isnot(None),
                Task.due_date < today,
                Task.status.notin_(_TERMINAL_TASK_STATUSES),
            )
            .scalar()
        )

        if dept_id is None:
            request_volume = 0
        else:
            request_volume = (
                db.session.query(func.count(CustomerRequest.id))
                .join(EmployeeProfile, CustomerRequest.assignee_membership_id == EmployeeProfile.membership_id)
                .filter(
                    CustomerRequest.organization_id == organization_id,
                    EmployeeProfile.department_id == dept_id,
                    CustomerRequest.created_at >= request_start,
                    CustomerRequest.created_at < request_end,
                )
                .scalar()
            )

        results.append(
            {
                "department_id": dept_id,
                "department_name": department.name if department is not None else None,
                "active_tasks": active_tasks,
                "completed_tasks": completed_tasks,
                "overdue_tasks": overdue_tasks,
                "request_volume": request_volume,
            }
        )

    return results


def get_financial_analytics(
    organization_id: uuid.UUID,
    organization_timezone: str,
    scope: PermissionScope,
    caller_role: MembershipRole,
    *,
    period_start: date,
    period_end: date,
    now: datetime | None = None,
) -> dict:
    """FR-033. `FULL`, or `LIMITED` when the caller is an Accountant -
    same scope+role disambiguation `app.activity.service.list_activity`
    already established for `ACTIVITY_HISTORY_VIEW`'s own dual-meaning
    `LIMITED`. Returns `get_financial_summary`'s own dict (FD-044:
    `total_invoiced`/`total_collected`/`outstanding_balance`/
    `overdue_invoice_count`/`monthly_revenue_collected`/
    `recent_payments`, already correctly all-time vs. period-scoped per
    field - not re-derived here) merged with two new, genuinely
    period-scoped fields: `revenue_by_day` (one real `Payment` sum per
    calendar day that actually had a payment - never a zero-filled day
    for a date nothing happened on) serves both "revenue over time"
    and "payment trends" from FR-033, which this module reads as the
    same underlying time series described two ways rather than two
    separately-computed, identically-shaped fields; `invoice_distribution`
    is a count of this organization's invoices, grouped by status,
    issued within the period.

    **`caller_role` is security-relevant** (the `LIMITED`+Accountant
    half of the check below) - it must always come from the caller's
    own server-resolved membership (e.g. `g.current_membership.role`),
    never from request body/query input. There is no route here yet to
    enforce that; FD-052's own route must not wire this from anything
    client-supplied.

    **Also requires `FINANCIAL_REPORTS_VIEW`** (spec Section 35 #9:
    only Owners and Accountants see finance analytics). `ANALYTICS_VIEW`
    FULL alone - a Manager - is not enough, so `caller_role` is read
    for every scope, not only LIMITED.
    """
    if not (scope == PermissionScope.FULL or (scope == PermissionScope.LIMITED and caller_role == MembershipRole.ACCOUNTANT)):
        raise APIError("You do not have permission to do this.", status_code=403, code="FORBIDDEN")
    if not can_view_financial_reports(caller_role):
        raise APIError("You do not have permission to do this.", status_code=403, code="FORBIDDEN")
    _validate_period(period_start, period_end)

    summary = get_financial_summary(
        organization_id, organization_timezone, period_start=period_start, period_end=period_end, now=now
    )

    # F-01: one row per (day, currency); a payment is in its invoice's currency.
    revenue_rows = (
        db.session.query(Payment.payment_date, Invoice.currency, func.sum(Payment.amount))
        .join(
            Invoice,
            (Invoice.id == Payment.invoice_id) & (Invoice.organization_id == Payment.organization_id),
        )
        .filter(
            Payment.organization_id == organization_id,
            Payment.voided_at.is_(None),  # F-03: voided payments don't count
            Payment.payment_date >= period_start,
            Payment.payment_date <= period_end,
        )
        .group_by(Payment.payment_date, Invoice.currency)
        .order_by(Payment.payment_date.asc(), Invoice.currency.asc())
        .all()
    )
    revenue_by_day = [
        {"date": payment_date, "currency": currency, "amount": amount}
        for payment_date, currency, amount in revenue_rows
    ]

    distribution_rows = (
        db.session.query(Invoice.status, func.count(Invoice.id))
        .filter(
            Invoice.organization_id == organization_id,
            Invoice.issue_date.isnot(None),
            Invoice.issue_date >= period_start,
            Invoice.issue_date <= period_end,
        )
        .group_by(Invoice.status)
        .all()
    )
    invoice_distribution = {status.value: count for status, count in distribution_rows}

    return {
        **summary,
        "revenue_by_day": revenue_by_day,
        "invoice_distribution": invoice_distribution,
    }
