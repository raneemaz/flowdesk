"""F-20: `flask seed-demo` creates exactly the spec Section 16 dataset,
refuses production, and refuses to run twice."""

from collections import Counter
from decimal import Decimal

import pytest

from app.demo.seed import DEMO_DOMAIN, PEOPLE
from app.extensions import db
from app.models import (
    ActivityLog,
    Customer,
    CustomerRequest,
    Department,
    EmployeeProfile,
    Invoice,
    Membership,
    Notification,
    Organization,
    Payment,
    Task,
    User,
)

PASSWORD = "demo-" + "test-" + "pw-16"


@pytest.fixture(autouse=True)
def _clean(app):
    def wipe():
        with app.app_context():
            for model in (Notification, ActivityLog, Payment, Invoice, CustomerRequest, Customer, Task,
                          EmployeeProfile, Department, Membership, Organization, User):
                db.session.query(model).delete()
            db.session.commit()

    wipe()
    yield
    wipe()


def _seed(app, *args, env=None):
    runner = app.test_cli_runner()
    if env:
        app.config["ENV_NAME"] = env
    return runner.invoke(args=["seed-demo", *args])


def test_creates_exactly_the_section_16_dataset(app, client):
    result = _seed(app, "--password", PASSWORD)
    assert result.exit_code == 0, result.output
    assert "Juniper Street Bakery" in result.output
    assert PASSWORD not in result.output  # a supplied password isn't echoed

    with app.app_context():
        org = db.session.query(Organization).one()
        roles = Counter(m.role.value for m in db.session.query(Membership).filter_by(organization_id=org.id))
        assert roles == {"owner": 1, "manager": 2, "accountant": 1, "customer_support": 1, "employee": 8}
        assert db.session.query(Department).filter_by(organization_id=org.id).count() == 4
        assert db.session.query(Customer).filter_by(organization_id=org.id).count() == 12

        tasks = db.session.query(Task).filter_by(organization_id=org.id).all()
        assert len(tasks) == 30
        assert {t.status.value for t in tasks} == {"to_do", "in_progress", "under_review", "completed", "cancelled"}
        assert len({t.priority for t in tasks}) == 4

        requests = db.session.query(CustomerRequest).filter_by(organization_id=org.id).all()
        assert len(requests) == 20
        assert {r.status.value for r in requests} == {
            "new", "assigned", "in_progress", "waiting_for_customer", "resolved", "closed"
        }

        invoices = db.session.query(Invoice).filter_by(organization_id=org.id).all()
        assert len(invoices) == 15
        assert Counter(i.status.value for i in invoices) == {
            "draft": 3, "sent": 3, "partially_paid": 3, "paid": 4, "overdue": 1, "cancelled": 1
        }
        payments = db.session.query(Payment).filter_by(organization_id=org.id).all()
        assert len(payments) == 3 + 4 * 2  # partial, and paid in two instalments
        for invoice in invoices:
            paid = sum((p.amount for p in payments if p.invoice_id == invoice.id), Decimal("0"))
            assert invoice.total > 0
            if invoice.status.value == "paid":
                assert paid == invoice.total
            elif invoice.status.value == "partially_paid":
                assert Decimal("0") < paid < invoice.total
            else:
                assert paid == 0

        activity = db.session.query(ActivityLog).filter_by(organization_id=org.id).all()
        notes = db.session.query(Notification).filter_by(organization_id=org.id).all()
        assert len(activity) >= 40 and len(notes) >= 10
        assert len({a.actor_membership_id for a in activity}) >= 3
        assert len({a.created_at.date() for a in activity}) >= 10  # spread over days

        users = db.session.query(User).all()
        assert len(users) == len(PEOPLE) == 13
        assert all(u.email.endswith("@" + DEMO_DOMAIN) for u in users)
        assert all(u.email_verified_at is not None for u in users)

    # The documented accounts work: sign in as the accountant.
    response = client.post(
        "/api/v1/auth/login", json={"email": f"accountant@{DEMO_DOMAIN}", "password": PASSWORD}
    )
    assert response.status_code == 200, response.get_json()


def test_refuses_the_production_configuration(app):
    result = _seed(app, "--password", PASSWORD, env="production")
    assert result.exit_code != 0
    assert "production" in result.output
    with app.app_context():
        assert db.session.query(User).count() == 0
        assert db.session.query(Organization).count() == 0


def test_refuses_to_run_twice(app):
    assert _seed(app, "--password", PASSWORD).exit_code == 0
    again = _seed(app, "--password", PASSWORD)
    assert again.exit_code != 0
    assert "already exist" in again.output
    with app.app_context():
        assert db.session.query(Organization).count() == 1
        assert db.session.query(Task).count() == 30


def test_generates_and_shows_a_password_when_none_is_given(app, monkeypatch):
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    result = _seed(app)
    assert result.exit_code == 0, result.output
    assert "shown once" in result.output
