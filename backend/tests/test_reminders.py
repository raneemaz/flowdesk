"""F-07: scheduled reminders - deadline approaching, task overdue,
invoice overdue. Each is sent once, in the organization's own day,
only to active members of that organization."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.extensions import db
from app.models import (
    Customer,
    Invoice,
    InvoiceStatus,
    Membership,
    MembershipRole,
    MembershipStatus,
    Notification,
    Organization,
    Task,
    TaskStatus,
    User,
)
from app.reminders import service as reminders

# 10:00 UTC: past 08:00 local for a UTC organization.
NOW = datetime(2026, 3, 10, 10, 0, tzinfo=timezone.utc)
TODAY = date(2026, 3, 10)


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Notification).delete()
        db.session.query(Task).delete()
        db.session.query(Invoice).delete()
        db.session.query(Customer).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _org(name, tz="UTC"):
    org = Organization(name=name, slug=f"{name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:6]}", timezone=tz)
    db.session.add(org)
    db.session.flush()
    return org


def _member(org, role, status=MembershipStatus.ACTIVE):
    user = User(name=role.value, email=f"{uuid.uuid4().hex[:10]}@reminders.example.com", password_hash="x")
    db.session.add(user)
    db.session.flush()
    membership = Membership(organization_id=org.id, user_id=user.id, role=role, status=status)
    db.session.add(membership)
    db.session.flush()
    return membership


def _task(org, creator, assignee, due, status=TaskStatus.TODO, title="Bake bread"):
    task = Task(
        organization_id=org.id,
        title=title,
        creator_membership_id=creator.id,
        assignee_membership_id=assignee.id if assignee else None,
        due_date=due,
        status=status,
    )
    db.session.add(task)
    db.session.flush()
    return task


def _notes(**filters):
    return db.session.query(Notification).filter_by(**filters).all()


@pytest.fixture
def world(app):
    with app.app_context():
        org = _org("Bakery")
        owner = _member(org, MembershipRole.OWNER)
        worker = _member(org, MembershipRole.EMPLOYEE)
        db.session.commit()
        yield {"org": org, "owner": owner, "worker": worker}


def test_due_tomorrow_and_today_remind_the_assignee(world):
    org, owner, worker = world["org"], world["owner"], world["worker"]
    tomorrow = _task(org, owner, worker, TODAY + timedelta(days=1), title="Order flour")
    today = _task(org, owner, worker, TODAY, status=TaskStatus.IN_PROGRESS, title="Clean ovens")
    _task(org, owner, worker, TODAY + timedelta(days=2))  # too far ahead
    db.session.commit()

    reminders.run_daily_reminders(now=NOW)

    notes = {n.entity_id: n for n in _notes(recipient_membership_id=worker.id)}
    assert set(notes) == {tomorrow.id, today.id}
    assert notes[tomorrow.id].type == "task_due_soon"
    assert notes[tomorrow.id].title == "Task due tomorrow"
    assert notes[tomorrow.id].body == '"Order flour" is due tomorrow (2026-03-11).'
    assert notes[today.id].title == "Task due today"
    assert notes[today.id].entity_type == "task"
    assert notes[today.id].organization_id == org.id


def test_overdue_tasks_within_the_lookback_are_reported_closed_ones_never(world):
    org, owner, worker = world["org"], world["owner"], world["worker"]
    late = _task(org, owner, worker, TODAY - timedelta(days=1), title="File taxes")
    _task(org, owner, worker, TODAY - timedelta(days=reminders.OVERDUE_LOOKBACK_DAYS + 1))  # too old
    _task(org, owner, worker, TODAY - timedelta(days=1), status=TaskStatus.COMPLETED)
    _task(org, owner, worker, TODAY + timedelta(days=1), status=TaskStatus.CANCELLED)
    _task(org, owner, worker, None)
    db.session.commit()

    reminders.run_daily_reminders(now=NOW)

    notes = _notes(recipient_membership_id=worker.id)
    assert [(n.entity_id, n.type) for n in notes] == [(late.id, "task_overdue")]
    assert notes[0].body == '"File taxes" was due on 2026-03-09 and isn\'t finished.'


def test_each_reminder_is_sent_once_however_often_the_sweep_runs(world):
    org, owner, worker = world["org"], world["owner"], world["worker"]
    _task(org, owner, worker, TODAY + timedelta(days=1))
    _task(org, owner, worker, TODAY - timedelta(days=2))
    db.session.commit()

    first = reminders.run_daily_reminders(now=NOW)
    second = reminders.run_daily_reminders(now=NOW + timedelta(hours=1))
    third = reminders.run_daily_reminders(now=NOW + timedelta(hours=2))

    assert [r["created"] for r in first] == [2]
    assert [r["created"] for r in second] == [0]
    assert [r["created"] for r in third] == [0]
    assert len(_notes(recipient_membership_id=worker.id)) == 2


def test_a_task_due_tomorrow_then_overdue_gets_one_of_each(world):
    org, owner, worker = world["org"], world["owner"], world["worker"]
    task = _task(org, owner, worker, TODAY + timedelta(days=1))
    db.session.commit()

    for day in range(4):  # the day before, the due day, then two days late
        reminders.run_daily_reminders(now=NOW + timedelta(days=day))

    types = sorted(n.type for n in _notes(entity_id=task.id))
    assert types == ["task_due_soon", "task_overdue"]


def test_moving_the_deadline_gives_a_fresh_reminder(world):
    org, owner, worker = world["org"], world["owner"], world["worker"]
    task = _task(org, owner, worker, TODAY + timedelta(days=1))
    db.session.commit()
    reminders.run_daily_reminders(now=NOW)

    task.due_date = TODAY
    db.session.commit()
    reminders.run_daily_reminders(now=NOW + timedelta(hours=1))

    assert sorted(n.title for n in _notes(entity_id=task.id)) == ["Task due today", "Task due tomorrow"]


def test_unassigned_work_reaches_the_creator_and_inactive_people_get_nothing(world):
    org, owner = world["org"], world["owner"]
    gone = _member(org, MembershipRole.EMPLOYEE, status=MembershipStatus.INACTIVE)
    unassigned = _task(org, owner, None, TODAY)
    _task(org, owner, gone, TODAY)
    db.session.commit()

    reminders.run_daily_reminders(now=NOW)

    assert [n.entity_id for n in _notes(recipient_membership_id=owner.id)] == [unassigned.id]
    assert _notes(recipient_membership_id=gone.id) == []


def test_overdue_invoices_reach_owners_and_accountants_only(world):
    org, owner = world["org"], world["owner"]
    accountant = _member(org, MembershipRole.ACCOUNTANT)
    manager = _member(org, MembershipRole.MANAGER)
    customer = Customer(organization_id=org.id, name="Acme")
    db.session.add(customer)
    db.session.flush()
    # Still "sent": the job applies the same overdue refresh reads do.
    invoice = Invoice(
        organization_id=org.id,
        customer_id=customer.id,
        invoice_number="INV-0042",
        currency="USD",
        created_by=owner.id,
        status=InvoiceStatus.SENT,
        due_date=TODAY - timedelta(days=1),
    )
    paid = Invoice(
        organization_id=org.id,
        customer_id=customer.id,
        invoice_number="INV-0043",
        currency="USD",
        created_by=owner.id,
        status=InvoiceStatus.PAID,
        due_date=TODAY - timedelta(days=1),
    )
    # Inconsistent stored data (status overdue, due date still ahead):
    # no reminder claiming it "was due".
    not_yet_due = Invoice(
        organization_id=org.id,
        customer_id=customer.id,
        invoice_number="INV-0044",
        currency="USD",
        created_by=owner.id,
        status=InvoiceStatus.OVERDUE,
        due_date=TODAY + timedelta(days=3),
    )
    db.session.add_all([invoice, paid, not_yet_due])
    db.session.commit()

    reminders.run_daily_reminders(now=NOW)

    notes = _notes(type="invoice_overdue")
    assert sorted(str(n.recipient_membership_id) for n in notes) == sorted([str(owner.id), str(accountant.id)])
    assert {n.entity_id for n in notes} == {invoice.id}
    assert notes[0].body == "Invoice INV-0042 was due on 2026-03-09 and isn't fully paid."
    assert _notes(recipient_membership_id=manager.id) == []
    db.session.refresh(invoice)
    assert invoice.status == InvoiceStatus.OVERDUE


def test_the_organizations_own_day_and_morning_decide(app):
    with app.app_context():
        # 23:30 UTC on 10 March is 08:30 on 11 March in Tokyo, and 18:30
        # on 10 March in New York.
        now = datetime(2026, 3, 10, 23, 30, tzinfo=timezone.utc)
        tokyo = _org("Tokyo", "Asia/Tokyo")
        tokyo_owner = _member(tokyo, MembershipRole.OWNER)
        tokyo_task = _task(tokyo, tokyo_owner, tokyo_owner, date(2026, 3, 12))
        # 05:00 local in Los Angeles: before the morning hour, so skipped.
        la = _org("Los Angeles", "America/Los_Angeles")
        la_owner = _member(la, MembershipRole.OWNER)
        _task(la, la_owner, la_owner, date(2026, 3, 11))
        db.session.commit()

        results = reminders.run_daily_reminders(now=datetime(2026, 3, 10, 13, 0, tzinfo=timezone.utc))
        assert [r["organization_id"] for r in results] == [tokyo.id]  # LA is at 06:00

        db.session.query(Notification).delete()
        db.session.commit()
        reminders.run_daily_reminders(now=now)
        notes = _notes(recipient_membership_id=tokyo_owner.id)
        # Tokyo's today is 11 March, so a task due on the 12th is "tomorrow".
        assert [(n.entity_id, n.title) for n in notes] == [(tokyo_task.id, "Task due tomorrow")]


def test_organizations_stay_separate_and_one_failure_does_not_stop_the_rest(world, monkeypatch):
    org, owner, worker = world["org"], world["owner"], world["worker"]
    other = _org("Other")
    other_owner = _member(other, MembershipRole.OWNER)
    _task(other, other_owner, other_owner, TODAY)
    broken = _org("Broken")
    broken_owner = _member(broken, MembershipRole.OWNER)
    _task(broken, broken_owner, broken_owner, TODAY)
    _task(org, owner, worker, TODAY)
    db.session.commit()

    real = reminders.send_reminders_for_organization

    def flaky(organization, now_utc):
        if organization.id == broken.id:
            raise RuntimeError("boom")
        return real(organization, now_utc)

    monkeypatch.setattr(reminders, "send_reminders_for_organization", flaky)
    results = reminders.run_daily_reminders(now=NOW)

    assert {r["organization_id"] for r in results} == {org.id, other.id}
    for note in db.session.query(Notification).all():
        recipient = db.session.get(Membership, note.recipient_membership_id)
        assert recipient.organization_id == note.organization_id
    assert len(_notes(organization_id=org.id)) == 1
    assert len(_notes(organization_id=other.id)) == 1
    assert _notes(organization_id=broken.id) == []


def test_reminders_do_not_block_ordinary_notifications(world):
    from app.notifications.service import create_notification

    org, worker = world["org"], world["worker"]
    for _ in range(2):  # event notifications have no dedupe key
        create_notification(org.id, worker.id, "task_comment_added", "t", "b", "task", uuid.uuid4())
    db.session.commit()
    assert len(_notes(recipient_membership_id=worker.id)) == 2
