"""F-13: request bodies and free-text fields have an upper bound."""

import pytest
from pydantic import ValidationError

from app.customer_requests.schemas import (
    CreateCustomerRequestRequest,
    CreateRequestCommentRequest,
    UpdateCustomerRequestStatusRequest,
)
from app.customers.schemas import CreateCustomerRequest, UpdateCustomerRequest
from app.departments.schemas import CreateDepartmentRequest, UpdateDepartmentRequest
from app.extensions import db
from app.invoices.schemas import CreateInvoiceRequest, UpdateInvoiceRequest
from app.models import Membership, Organization, User
from app.organizations.schemas import CreateOrganizationRequest, UpdateOrganizationRequest
from app.payments.schemas import CreatePaymentRequest
from app.tasks.schemas import CreateTaskCommentRequest, CreateTaskRequest, UpdateTaskRequest

TEXT_LIMIT = 10_000

FREE_TEXT_FIELDS = [
    (CreateTaskRequest, "description"),
    (UpdateTaskRequest, "description"),
    (CreateTaskCommentRequest, "body"),
    (CreateCustomerRequestRequest, "description"),
    (UpdateCustomerRequestStatusRequest, "resolution_notes"),
    (CreateRequestCommentRequest, "body"),
    (CreateCustomerRequest, "address"),
    (CreateCustomerRequest, "notes"),
    (UpdateCustomerRequest, "address"),
    (UpdateCustomerRequest, "notes"),
    (CreateDepartmentRequest, "description"),
    (UpdateDepartmentRequest, "description"),
    (CreateInvoiceRequest, "notes"),
    (UpdateInvoiceRequest, "notes"),
    (CreatePaymentRequest, "notes"),
    (CreateOrganizationRequest, "address"),
    (UpdateOrganizationRequest, "address"),
]


def _field_errors(schema, field, value):
    try:
        schema.model_validate({field: value})
    except ValidationError as exc:
        return [e for e in exc.errors() if e["loc"] and e["loc"][0] == field]
    return []


@pytest.mark.parametrize("schema, field", FREE_TEXT_FIELDS, ids=lambda v: getattr(v, "__name__", v))
def test_free_text_over_the_limit_is_refused(schema, field):
    errors = _field_errors(schema, field, "x" * (TEXT_LIMIT + 1))
    assert errors and errors[0]["type"] == "string_too_long"


@pytest.mark.parametrize("schema, field", FREE_TEXT_FIELDS, ids=lambda v: getattr(v, "__name__", v))
def test_free_text_at_the_limit_is_accepted(schema, field):
    assert _field_errors(schema, field, "x" * TEXT_LIMIT) == []


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _register_and_login(client, email):
    password = "correct horse battery"
    client.post("/api/v1/auth/register", json={"name": "Ada Lovelace", "email": email, "password": password})
    return client.post("/api/v1/auth/login", json={"email": email, "password": password}).get_json()["data"][
        "csrf_token"
    ]


def test_a_body_over_one_megabyte_gets_413_in_the_json_envelope(client, app):
    csrf_token = _register_and_login(client, "limits1@example.com")

    response = client.post(
        "/api/v1/organizations",
        data='{"name": "' + "x" * (2 * 1024 * 1024) + '"}',
        content_type="application/json",
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 413
    body = response.get_json()
    assert body["success"] is False
    assert body["error"]["code"] == "PAYLOAD_TOO_LARGE"
    with app.app_context():
        assert db.session.query(Organization).count() == 0


def test_a_text_field_over_the_limit_gets_422_naming_the_field(client):
    csrf_token = _register_and_login(client, "limits2@example.com")

    response = client.post(
        "/api/v1/organizations",
        json={"name": "Acme", "address": "x" * (TEXT_LIMIT + 1)},
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 422
    assert "address" in response.get_json()["error"]["details"]
