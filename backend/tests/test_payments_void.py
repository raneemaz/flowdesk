"""F-03 (decision D2): voiding a payment.

A payment is never deleted or edited. Voiding marks it with who, when
and why; it stays listed, stops counting toward any total, and the
invoice's status is recomputed from the payments that still count.
Owner and Accountant only (INVOICE_PAYMENT_MANAGE).
"""

import uuid

import pytest

from app.extensions import db
from app.models import (
    ActivityLog,
    Customer,
    CustomerStatus,
    Invoice,
    InvoiceLineItem,
    Membership,
    MembershipRole,
    MembershipStatus,
    Organization,
    Payment,
    User,
)


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(ActivityLog).delete()
        db.session.query(Payment).delete()
        db.session.query(InvoiceLineItem).delete()
        db.session.query(Invoice).delete()
        db.session.query(Customer).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _login(client, email, password="correct horse battery"):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}).get_json()["data"][
        "csrf_token"
    ]


def _register_and_login(client, email):
    client.post("/api/v1/auth/register", json={"name": "Test User", "email": email, "password": "correct horse battery"})
    return _login(client, email)


def _create_org(client, csrf_token, name="Org One"):
    return client.post("/api/v1/organizations", json={"name": name}, headers={"X-CSRF-Token": csrf_token}).get_json()[
        "data"
    ]


def _give_role(app, organization_id, email, role):
    with app.app_context():
        user = db.session.query(User).filter_by(email=email).one()
        db.session.add(
            Membership(organization_id=organization_id, user_id=user.id, role=role, status=MembershipStatus.ACTIVE)
        )
        db.session.commit()


def _make_customer(app, organization_id):
    with app.app_context():
        customer = Customer(organization_id=uuid.UUID(organization_id), name="Jane Customer", status=CustomerStatus.ACTIVE)
        db.session.add(customer)
        db.session.commit()
        return str(customer.id)


def _issued_invoice(client, csrf_token, org_id, customer_id, *, unit_price="100.00", issue_date=None, due_date=None):
    invoice = client.post(
        f"/api/v1/organizations/{org_id}/invoices",
        json={
            "customer_id": customer_id,
            "currency": "USD",
            "issue_date": issue_date,
            "due_date": due_date,
            "line_items": [{"description": "Widget", "quantity": "1", "unit_price": unit_price}],
        },
        headers={"X-CSRF-Token": csrf_token},
    ).get_json()["data"]
    client.patch(f"/api/v1/organizations/{org_id}/invoices/{invoice['id']}/issue", headers={"X-CSRF-Token": csrf_token})
    return invoice


def _pay(client, csrf_token, org_id, invoice_id, amount, key):
    response = client.post(
        f"/api/v1/organizations/{org_id}/invoices/{invoice_id}/payments",
        json={"amount": amount, "payment_date": "2026-01-15", "method": "bank_transfer", "idempotency_key": key},
        headers={"X-CSRF-Token": csrf_token},
    )
    assert response.status_code == 201, response.get_json()
    return response.get_json()["data"]["payment"]


def _void(client, csrf_token, org_id, invoice_id, payment_id, reason="Recorded against the wrong invoice"):
    body = {} if reason is None else {"reason": reason}
    return client.post(
        f"/api/v1/organizations/{org_id}/invoices/{invoice_id}/payments/{payment_id}/void",
        json=body,
        headers={"X-CSRF-Token": csrf_token},
    )


def _setup(client, app, email="owner@example.com", **invoice_kwargs):
    csrf = _register_and_login(client, email)
    org = _create_org(client, csrf)
    customer_id = _make_customer(app, org["id"])
    invoice = _issued_invoice(client, csrf, org["id"], customer_id, **invoice_kwargs)
    return csrf, org, invoice


# --- The void itself ------------------------------------------------------


def test_voiding_the_only_payment_marks_it_and_reopens_the_invoice(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")

    response = _void(client, csrf, org["id"], invoice["id"], payment["id"])

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["payment"]["voided_at"] is not None
    assert data["payment"]["voided_by"] is not None
    assert data["payment"]["void_reason"] == "Recorded against the wrong invoice"
    assert data["payment"]["amount"] == "100.00"  # never edited
    assert data["invoice"]["status"] == "sent"
    assert data["amount_paid"] == "0.00"
    assert data["balance_due"] == "100.00"


def test_voiding_one_of_two_payments_leaves_the_invoice_partially_paid(client, app):
    csrf, org, invoice = _setup(client, app)
    first = _pay(client, csrf, org["id"], invoice["id"], "60.00", "k1")
    _pay(client, csrf, org["id"], invoice["id"], "40.00", "k2")

    data = _void(client, csrf, org["id"], invoice["id"], first["id"]).get_json()["data"]

    assert data["invoice"]["status"] == "partially_paid"
    assert data["amount_paid"] == "40.00"
    assert data["balance_due"] == "60.00"


def test_voiding_on_a_past_due_invoice_makes_it_overdue(client, app):
    csrf, org, invoice = _setup(client, app, issue_date="2026-01-01", due_date="2026-01-31")
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")

    data = _void(client, csrf, org["id"], invoice["id"], payment["id"]).get_json()["data"]

    assert data["invoice"]["status"] == "overdue"


def test_the_voided_payment_stays_listed_with_its_void_details(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    _void(client, csrf, org["id"], invoice["id"], payment["id"])

    listed = client.get(f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/payments").get_json()["data"]

    assert [p["id"] for p in listed] == [payment["id"]]
    assert listed[0]["void_reason"] == "Recorded against the wrong invoice"


def test_after_a_void_the_full_amount_can_be_recorded_again(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    _void(client, csrf, org["id"], invoice["id"], payment["id"])

    replacement = client.post(
        f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/payments",
        json={"amount": "100.00", "payment_date": "2026-01-16", "method": "cash", "idempotency_key": "k2"},
        headers={"X-CSRF-Token": csrf},
    )

    assert replacement.status_code == 201
    assert replacement.get_json()["data"]["invoice"]["status"] == "paid"


def test_replaying_a_voided_payments_key_returns_it_without_a_new_payment(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    _void(client, csrf, org["id"], invoice["id"], payment["id"])

    replay = client.post(
        f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/payments",
        json={"amount": "100.00", "payment_date": "2026-01-15", "method": "bank_transfer", "idempotency_key": "k1"},
        headers={"X-CSRF-Token": csrf},
    )

    assert replay.status_code == 200
    assert replay.get_json()["data"]["payment"]["voided_at"] is not None
    with app.app_context():
        assert db.session.query(Payment).count() == 1


def test_the_void_is_written_to_the_activity_log_with_its_reason(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    _void(client, csrf, org["id"], invoice["id"], payment["id"])

    with app.app_context():
        entry = db.session.query(ActivityLog).filter_by(action="payment_voided").one()
        assert str(entry.entity_id) == payment["id"]
        assert entry.metadata_["reason"] == "Recorded against the wrong invoice"
        assert entry.metadata_["amount"] == "100.00"


# --- Idempotency and validation -------------------------------------------


def test_voiding_twice_is_a_no_op_that_keeps_the_first_reason(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    first = _void(client, csrf, org["id"], invoice["id"], payment["id"], reason="First reason").get_json()["data"]

    again = _void(client, csrf, org["id"], invoice["id"], payment["id"], reason="Second reason")

    assert again.status_code == 200
    data = again.get_json()["data"]
    assert data["payment"]["void_reason"] == "First reason"
    assert data["payment"]["voided_at"] == first["payment"]["voided_at"]
    with app.app_context():
        assert db.session.query(ActivityLog).filter_by(action="payment_voided").count() == 1


@pytest.mark.parametrize("reason", [None, "", "   ", "x" * 501])
def test_a_reason_is_required_and_bounded(client, app, reason):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")

    response = _void(client, csrf, org["id"], invoice["id"], payment["id"], reason=reason)

    assert response.status_code == 422
    assert "reason" in response.get_json()["error"]["details"]
    with app.app_context():
        assert db.session.get(Payment, uuid.UUID(payment["id"])).voided_at is None


# --- Who may void ----------------------------------------------------------


def test_an_accountant_can_void(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    accountant_csrf = _register_and_login(client, "accountant@example.com")
    _give_role(app, org["id"], "accountant@example.com", MembershipRole.ACCOUNTANT)

    assert _void(client, accountant_csrf, org["id"], invoice["id"], payment["id"]).status_code == 200


@pytest.mark.parametrize("role", [MembershipRole.MANAGER, MembershipRole.EMPLOYEE, MembershipRole.CUSTOMER_SUPPORT])
def test_other_roles_cannot_void(client, app, role):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    email = f"{role.value}@example.com"
    other_csrf = _register_and_login(client, email)
    _give_role(app, org["id"], email, role)

    assert _void(client, other_csrf, org["id"], invoice["id"], payment["id"]).status_code == 403
    with app.app_context():
        assert db.session.get(Payment, uuid.UUID(payment["id"])).voided_at is None


def test_a_payment_in_another_organization_is_not_found(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    outsider_csrf = _register_and_login(client, "outsider@example.com")
    other_org = _create_org(client, outsider_csrf, name="Other Org")

    response = _void(client, outsider_csrf, other_org["id"], invoice["id"], payment["id"])

    assert response.status_code == 404
    with app.app_context():
        assert db.session.get(Payment, uuid.UUID(payment["id"])).voided_at is None


def test_a_payment_of_a_different_invoice_is_not_found(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    customer_id = _make_customer(app, org["id"])
    other_invoice = _issued_invoice(client, csrf, org["id"], customer_id)

    assert _void(client, csrf, org["id"], other_invoice["id"], payment["id"]).status_code == 404


def test_voiding_requires_the_csrf_token(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")

    response = client.post(
        f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/payments/{payment['id']}/void",
        json={"reason": "No token"},
    )

    assert response.status_code == 403


# --- Cancelling after a void -----------------------------------------------


def test_a_paid_invoice_can_be_cancelled_once_its_payments_are_voided(client, app):
    csrf, org, invoice = _setup(client, app)
    payment = _pay(client, csrf, org["id"], invoice["id"], "100.00", "k1")
    cancel_url = f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/cancel"

    assert client.patch(cancel_url, headers={"X-CSRF-Token": csrf}).status_code == 422
    _void(client, csrf, org["id"], invoice["id"], payment["id"])
    response = client.patch(cancel_url, headers={"X-CSRF-Token": csrf})

    assert response.status_code == 200
    assert response.get_json()["data"]["status"] == "cancelled"


def test_an_overdue_invoice_with_a_payment_that_still_counts_cannot_be_cancelled(client, app):
    csrf, org, invoice = _setup(client, app, issue_date="2026-01-01", due_date="2026-01-31")
    _pay(client, csrf, org["id"], invoice["id"], "30.00", "k1")
    detail = client.get(f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}").get_json()["data"]
    assert detail["status"] == "overdue"  # partially paid and past due

    response = client.patch(
        f"/api/v1/organizations/{org['id']}/invoices/{invoice['id']}/cancel", headers={"X-CSRF-Token": csrf}
    )

    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "INVALID_STATUS_TRANSITION"


# --- Totals skip voided payments -------------------------------------------


def test_financial_summary_and_analytics_skip_voided_payments(client, app):
    csrf, org, invoice = _setup(client, app)
    kept = _pay(client, csrf, org["id"], invoice["id"], "40.00", "k1")
    voided = _pay(client, csrf, org["id"], invoice["id"], "60.00", "k2")
    _void(client, csrf, org["id"], invoice["id"], voided["id"])
    period = "period_start=2026-01-01&period_end=2026-01-31"

    summary = client.get(f"/api/v1/organizations/{org['id']}/invoices/financial-summary?{period}").get_json()["data"]
    assert summary["total_collected"] == "40.00"
    assert summary["outstanding_balance"] == "60.00"
    assert summary["monthly_revenue_collected"] == "40.00"
    assert [p["id"] for p in summary["recent_payments"]] == [kept["id"]]

    finance = client.get(
        f"/api/v1/organizations/{org['id']}/analytics/finance?period=custom&{period}"
    ).get_json()["data"]
    assert finance["total_collected"] == "40.00"
    assert finance["revenue_by_day"] == [{"date": "2026-01-15", "currency": "USD", "amount": "40.00"}]
