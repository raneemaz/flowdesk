"""F-07 (FR-038, spec Section 14): the scheduled notifications.

- **Task deadline approaching:** a task due today or tomorrow, not
  completed or cancelled.
- **Task overdue:** a task whose due date has passed, not completed or
  cancelled (the same rule as `app.tasks.service.is_task_overdue`).
- **Invoice overdue:** an invoice in the stored `overdue` status whose
  due date has passed, after the same refresh every invoice read applies.

Recipients: a task's assignee, or its creator while it has no assignee,
so unassigned work still reaches someone; an overdue invoice reaches
every active Owner and Accountant, like "invoice paid". Only active
memberships are notified.

Celery Beat runs the sweep every hour (`app.celery_app`). Each
organization is handled at or after REMINDER_LOCAL_HOUR in its own
timezone, so reminders arrive in the morning rather than at midnight,
and a missed hour is caught up by the next run.

**Sent once.** Every reminder carries a `dedupe_key` that names it, such
as `task_overdue:<task id>:<due date>`, and a partial unique index on
(recipient, dedupe_key) turns a repeat into a no-op (`ON CONFLICT DO
NOTHING`). Hourly runs, retries and two overlapping sweeps therefore
never duplicate a reminder. Because the due date is part of the key,
moving a deadline produces a fresh reminder for the new date.

Overdue items are looked back on for OVERDUE_LOOKBACK_DAYS only. That
catches up after a short outage without flooding everyone, on the day
this ships, with a reminder for every item that went overdue months ago.

One organization's failure is logged and rolled back; it never stops
the others. Nothing here changes business data, apart from the invoice
overdue refresh that reads already perform.
"""

import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.extensions import db
from app.invoices.service import refresh_overdue_invoices
from app.models import (
    Invoice,
    InvoiceStatus,
    Membership,
    MembershipRole,
    MembershipStatus,
    Notification,
    Organization,
    Task,
    TaskStatus,
)

logger = logging.getLogger(__name__)

REMINDER_LOCAL_HOUR = 8
OVERDUE_LOOKBACK_DAYS = 7
_INSERT_BATCH = 500

_CLOSED_TASK_STATUSES = (TaskStatus.COMPLETED, TaskStatus.CANCELLED)
_FINANCE_ROLES = (MembershipRole.OWNER, MembershipRole.ACCOUNTANT)


def _local_now(organization: Organization, now_utc: datetime) -> datetime:
    try:
        tz = ZoneInfo(organization.timezone)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        tz = timezone.utc
    return now_utc.astimezone(tz)


def _reminder(organization_id, recipient_id, kind, title, body, entity_type, entity_id, key) -> dict:
    return {
        "id": uuid.uuid4(),
        "organization_id": organization_id,
        "recipient_membership_id": recipient_id,
        "type": kind,
        "title": title,
        "body": body,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "dedupe_key": key,
    }


def _task_reminders(organization: Organization, today: date, active: set) -> list[dict]:
    tasks = (
        db.session.query(Task)
        .filter(
            Task.organization_id == organization.id,
            Task.status.notin_(_CLOSED_TASK_STATUSES),
            Task.due_date.isnot(None),
            Task.due_date >= today - timedelta(days=OVERDUE_LOOKBACK_DAYS),
            Task.due_date <= today + timedelta(days=1),
        )
        .all()
    )
    rows = []
    for task in tasks:
        recipient = task.assignee_membership_id or task.creator_membership_id
        if recipient not in active:
            continue
        due = task.due_date
        if due < today:
            rows.append(
                _reminder(
                    organization.id,
                    recipient,
                    "task_overdue",
                    "Task overdue",
                    f'"{task.title}" was due on {due.isoformat()} and isn\'t finished.',
                    "task",
                    task.id,
                    f"task_overdue:{task.id}:{due.isoformat()}",
                )
            )
        else:
            when = "today" if due == today else "tomorrow"
            rows.append(
                _reminder(
                    organization.id,
                    recipient,
                    "task_due_soon",
                    f"Task due {when}",
                    f'"{task.title}" is due {when} ({due.isoformat()}).',
                    "task",
                    task.id,
                    f"task_due_soon:{task.id}:{due.isoformat()}",
                )
            )
    return rows


def _invoice_reminders(organization: Organization, today: date, finance_recipients: list) -> list[dict]:
    if not finance_recipients:
        return []
    invoices = (
        db.session.query(Invoice)
        .filter(
            Invoice.organization_id == organization.id,
            Invoice.status == InvoiceStatus.OVERDUE,
            Invoice.due_date.isnot(None),
            Invoice.due_date >= today - timedelta(days=OVERDUE_LOOKBACK_DAYS),
            # Overdue means the due date has passed; never say an invoice
            # "was due" on a date still to come, whatever the stored status.
            Invoice.due_date < today,
        )
        .all()
    )
    rows = []
    for invoice in invoices:
        due = invoice.due_date.isoformat()
        for recipient in finance_recipients:
            rows.append(
                _reminder(
                    organization.id,
                    recipient,
                    "invoice_overdue",
                    "Invoice overdue",
                    f"Invoice {invoice.invoice_number} was due on {due} and isn't fully paid.",
                    "invoice",
                    invoice.id,
                    f"invoice_overdue:{invoice.id}:{due}",
                )
            )
    return rows


def _insert_once(rows: list[dict]) -> int:
    """Inserts the reminders not sent before; returns how many were new."""
    created = 0
    now = datetime.now(timezone.utc)
    for start in range(0, len(rows), _INSERT_BATCH):
        batch = [{**row, "created_at": now, "updated_at": now} for row in rows[start : start + _INSERT_BATCH]]
        statement = (
            pg_insert(Notification)
            .values(batch)
            .on_conflict_do_nothing(
                index_elements=["recipient_membership_id", "dedupe_key"],
                index_where=text("dedupe_key IS NOT NULL"),
            )
            # rowcount is -1 for a multi-row insert; count what came back.
            .returning(Notification.id)
        )
        created += len(db.session.execute(statement).all())
    return created


def send_reminders_for_organization(organization: Organization, now_utc: datetime) -> dict:
    """One organization's reminders for its local `today`. Commits."""
    today = _local_now(organization, now_utc).date()
    refresh_overdue_invoices(organization.id, organization.timezone, now=now_utc)

    memberships = (
        db.session.query(Membership.id, Membership.role)
        .filter(Membership.organization_id == organization.id, Membership.status == MembershipStatus.ACTIVE)
        .all()
    )
    active = {membership_id for membership_id, _ in memberships}
    finance = [membership_id for membership_id, role in memberships if role in _FINANCE_ROLES]

    rows = _task_reminders(organization, today, active) + _invoice_reminders(organization, today, finance)
    created = _insert_once(rows)
    db.session.commit()
    return {"organization_id": organization.id, "local_date": today, "candidates": len(rows), "created": created}


def run_daily_reminders(now: datetime | None = None) -> list[dict]:
    """The hourly sweep: every organization at or past its local
    REMINDER_LOCAL_HOUR. Safe to run any number of times a day."""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    results = []
    for organization in db.session.query(Organization).all():
        try:
            if _local_now(organization, now_utc).hour < REMINDER_LOCAL_HOUR:
                continue
            result = send_reminders_for_organization(organization, now_utc)
        except Exception:  # noqa: BLE001 - one organization must not stop the others
            db.session.rollback()
            logger.exception("Reminders failed for organization %s", organization.id)
            continue
        if result["created"]:
            logger.info(
                "Sent %s reminders for organization %s (local date %s)",
                result["created"],
                organization.id,
                result["local_date"],
            )
        results.append(result)
    return results
