"""F-26: get_employee_performance must give exactly the same answer as the
original per-member implementation, with a query count that doesn't grow
with the number of members.

`_reference` below is a frozen copy of the pre-F-26 loop (five queries
per member). It exists only to pin the behaviour; don't "fix" it."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event, func

from app.analytics.service import (
    _TERMINAL_TASK_STATUSES,
    _datetime_range,
    _today_in_timezone,
    get_employee_performance,
)
from app.authz.permissions import PermissionScope
from app.extensions import db
from app.models import Membership, MembershipRole, MembershipStatus, Organization, Task, TaskHistory, TaskStatus, User

PERIOD_START = date(2026, 1, 1)
PERIOD_END = date(2026, 1, 31)


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(TaskHistory).delete()
        db.session.query(Task).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _at(day, hour=0):
    return datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=day, hours=hour)


def _org(slug):
    org = Organization(name=slug, slug=slug)
    db.session.add(org)
    db.session.commit()
    return org


def _member(org, email, role=MembershipRole.EMPLOYEE, status=MembershipStatus.ACTIVE):
    user = User(name=email.split("@")[0], email=email)
    user.set_password("correct horse battery")
    db.session.add(user)
    db.session.commit()
    m = Membership(organization_id=org.id, user_id=user.id, role=role, status=status)
    db.session.add(m)
    db.session.commit()
    return m


def _task(org, creator, assignee, *, created, status=TaskStatus.TODO, due=None, completed_at=None):
    t = Task(organization_id=org.id, creator_membership_id=creator.id, title="T", status=status,
             assignee_membership_id=assignee.id if assignee else None, due_date=due)
    db.session.add(t)
    db.session.commit()
    db.session.query(Task).filter_by(id=t.id).update({"created_at": created})
    if completed_at is not None:
        h = TaskHistory(organization_id=org.id, task_id=t.id, actor_membership_id=t.assignee_membership_id,
                        event_type="status_changed", previous_value="under_review", new_value="completed")
        db.session.add(h)
        db.session.flush()
        db.session.query(TaskHistory).filter_by(id=h.id).update({"created_at": completed_at})
    db.session.commit()
    return t


def _reference(organization_id, organization_timezone, scope, caller_membership_id, *, period_start, period_end,
               target_membership_id=None):
    """Frozen copy of the pre-F-26 implementation (scope handling included)."""
    if scope == PermissionScope.OWN:
        membership_ids = [caller_membership_id]
    elif target_membership_id is not None:
        membership_ids = [target_membership_id]
    else:
        membership_ids = [r[0] for r in db.session.query(Membership.id).filter(
            Membership.organization_id == organization_id, Membership.status == MembershipStatus.ACTIVE).all()]
    start, end = _datetime_range(period_start, period_end)
    today = _today_in_timezone(organization_timezone)
    out = []
    for mid in membership_ids:
        m = db.session.query(Membership).filter_by(id=mid, organization_id=organization_id).first()
        if m is None:
            continue
        name = db.session.query(User.name).filter(User.id == m.user_id).scalar()
        assigned = db.session.query(func.count(Task.id)).filter(
            Task.organization_id == organization_id, Task.assignee_membership_id == mid,
            Task.created_at >= start, Task.created_at < end).scalar()
        rows = db.session.query(TaskHistory.created_at, Task.created_at).join(Task, TaskHistory.task_id == Task.id).filter(
            TaskHistory.organization_id == organization_id, TaskHistory.event_type == "status_changed",
            TaskHistory.new_value == TaskStatus.COMPLETED.value, TaskHistory.created_at >= start,
            TaskHistory.created_at < end, Task.assignee_membership_id == mid).all()
        completed = len(rows)
        avg = (sum((a - b).total_seconds() / 3600 for a, b in rows) / completed) if completed else None
        overdue = db.session.query(func.count(Task.id)).filter(
            Task.organization_id == organization_id, Task.assignee_membership_id == mid, Task.due_date.isnot(None),
            Task.due_date < today, Task.status.notin_(_TERMINAL_TASK_STATUSES)).scalar()
        out.append({"membership_id": mid, "name": name, "assigned_tasks": assigned, "completed_tasks": completed,
                    "overdue_tasks": overdue, "completion_rate": (completed / assigned) if assigned else None,
                    "avg_completion_time_hours": avg})
    return out


def _seed():
    org = _org("f26-main")
    other = _org("f26-other")
    owner = _member(org, "f26-owner@example.com", MembershipRole.OWNER)
    a = _member(org, "f26-a@example.com")
    b = _member(org, "f26-b@example.com")
    idle = _member(org, "f26-idle@example.com")  # active, no tasks at all
    gone = _member(org, "f26-gone@example.com", status=MembershipStatus.INACTIVE)
    stranger = _member(other, "f26-stranger@example.com", MembershipRole.OWNER)
    past = date(2020, 1, 1)
    # a: two completed in period (10 h and 30 h), one open overdue, one created before the period
    _task(org, owner, a, created=_at(2), status=TaskStatus.COMPLETED, completed_at=_at(2, 10))
    _task(org, owner, a, created=_at(3), status=TaskStatus.COMPLETED, completed_at=_at(4, 6))
    _task(org, owner, a, created=_at(5), status=TaskStatus.IN_PROGRESS, due=past)
    _task(org, owner, a, created=_at(-20), status=TaskStatus.COMPLETED, completed_at=_at(6))  # completed in period, created before
    # b: overdue but cancelled (not counted), completed after the period, one open
    _task(org, owner, b, created=_at(1), status=TaskStatus.CANCELLED, due=past)
    _task(org, owner, b, created=_at(7), status=TaskStatus.COMPLETED, completed_at=_at(40))
    _task(org, owner, b, created=_at(8), status=TaskStatus.TODO, due=past)
    # inactive member and unassigned work, and the other organization's data
    _task(org, owner, gone, created=_at(2), status=TaskStatus.COMPLETED, completed_at=_at(3))
    _task(org, owner, None, created=_at(2))
    _task(other, stranger, stranger, created=_at(2), status=TaskStatus.COMPLETED, completed_at=_at(3), due=past)
    return org, owner, a, b, idle, gone, stranger


def _as_comparable(rows):
    return [{**r, "completion_rate": None if r["completion_rate"] is None else round(r["completion_rate"], 9),
             "avg_completion_time_hours": None if r["avg_completion_time_hours"] is None else round(r["avg_completion_time_hours"], 9)}
            for r in rows]


def test_matches_the_original_implementation_for_every_scope(app):
    with app.app_context():
        org, owner, a, b, idle, gone, stranger = _seed()
        kw = {"period_start": PERIOD_START, "period_end": PERIOD_END}
        cases = [
            (PermissionScope.FULL, owner.id, None),        # every active member
            (PermissionScope.FULL, owner.id, a.id),        # one target
            (PermissionScope.FULL, owner.id, gone.id),     # inactive target is still reported
            (PermissionScope.FULL, owner.id, stranger.id), # another org's member: skipped
            (PermissionScope.OWN, b.id, a.id),             # OWN ignores the target
            (PermissionScope.OWN, idle.id, None),
        ]
        for scope, caller, target in cases:
            expected = _reference(org.id, "UTC", scope, caller, target_membership_id=target, **kw)
            actual = get_employee_performance(org.id, "UTC", scope, caller, target_membership_id=target, **kw)
            assert _as_comparable(actual) == _as_comparable(expected), (scope, target)

        everyone = {r["membership_id"]: r for r in get_employee_performance(org.id, "UTC", PermissionScope.FULL, owner.id, **kw)}
        assert set(everyone) == {owner.id, a.id, b.id, idle.id}
        assert (everyone[a.id]["assigned_tasks"], everyone[a.id]["completed_tasks"], everyone[a.id]["overdue_tasks"]) == (3, 3, 1)
        assert everyone[b.id]["overdue_tasks"] == 1 and everyone[b.id]["completed_tasks"] == 0
        assert everyone[idle.id]["completion_rate"] is None and everyone[idle.id]["avg_completion_time_hours"] is None


def _count_queries(fn):
    statements = []
    engine = db.engine

    def before(conn, cursor, statement, *args):
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", before)
    return len(statements)


def test_query_count_does_not_grow_with_members(app):
    with app.app_context():
        org = _org("f26-count")
        owner = _member(org, "f26-count-owner@example.com", MembershipRole.OWNER)
        kw = {"period_start": PERIOD_START, "period_end": PERIOD_END}

        org_id, owner_id = org.id, owner.id  # read before expiring, so only the function's own queries count

        def run():
            db.session.expire_all()
            get_employee_performance(org_id, "UTC", PermissionScope.FULL, owner_id, **kw)

        for i in range(3):
            m = _member(org, f"f26-count-{i}@example.com")
            _task(org, owner, m, created=_at(2), status=TaskStatus.COMPLETED, completed_at=_at(3))
        few = _count_queries(run)
        for i in range(3, 15):
            m = _member(org, f"f26-count-{i}@example.com")
            _task(org, owner, m, created=_at(2), due=date(2020, 1, 1))
        many = _count_queries(run)

        assert many == few, f"{few} queries for 4 members, {many} for 16"
        # member ids, names, assigned counts, completions, overdue counts
        assert many == 5
