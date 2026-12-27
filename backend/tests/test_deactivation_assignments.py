"""Deactivating someone reports the open work still assigned to them
(audit section 9). Nothing is reassigned automatically: the spec keeps
historical ownership with the inactive employee (FD-023)."""

import uuid

import pytest

from app.extensions import db
from app.models import (
    ActivityLog,
    Customer,
    CustomerRequest,
    EmployeeProfile,
    Membership,
    MembershipRole,
    MembershipStatus,
    Organization,
    RequestStatus,
    Task,
    TaskStatus,
    User,
)

PASSWORD = "correct horse battery"
OWNER = "owner@deact.example.com"
WORKER = "worker@deact.example.com"
OTHER_OWNER = "other-owner@deact.example.com"


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(ActivityLog).delete()
        db.session.query(Task).delete()
        db.session.query(CustomerRequest).delete()
        db.session.query(Customer).delete()
        db.session.query(EmployeeProfile).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _login(client, email):
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    return response.get_json()["data"]["csrf_token"]


def _create_org(client, owner_email, name):
    csrf = _login(client, owner_email)
    return client.post("/api/v1/organizations", json={"name": name}, headers={"X-CSRF-Token": csrf}).get_json()["data"]["id"]


def _membership_id(app, org_id, email):
    with app.app_context():
        user = db.session.query(User).filter_by(email=email).one()
        return db.session.query(Membership).filter_by(organization_id=uuid.UUID(org_id), user_id=user.id).one().id


@pytest.fixture
def setup(app, client):
    for email in (OWNER, WORKER, OTHER_OWNER):
        client.post("/api/v1/auth/register", json={"name": email.split("@")[0], "email": email, "password": PASSWORD})
    org_id = _create_org(client, OWNER, "Deact Org")
    other_org_id = _create_org(client, OTHER_OWNER, "Other Org")
    owner_id = _membership_id(app, org_id, OWNER)
    other_owner_id = _membership_id(app, other_org_id, OTHER_OWNER)
    with app.app_context():
        worker = db.session.query(User).filter_by(email=WORKER).one()
        membership = Membership(
            organization_id=uuid.UUID(org_id), user_id=worker.id, role=MembershipRole.EMPLOYEE, status=MembershipStatus.ACTIVE
        )
        db.session.add(membership)
        db.session.flush()
        worker_id = membership.id

        def task(org, creator, assignee, status):
            db.session.add(
                Task(organization_id=uuid.UUID(org), title="t", creator_membership_id=creator, assignee_membership_id=assignee, status=status)
            )

        # Open: to do, in progress, under review. Closed: completed, cancelled.
        for status in (TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.UNDER_REVIEW, TaskStatus.COMPLETED, TaskStatus.CANCELLED):
            task(org_id, owner_id, worker_id, status)
        task(org_id, owner_id, owner_id, TaskStatus.TODO)  # someone else's
        task(org_id, owner_id, None, TaskStatus.TODO)  # unassigned

        customer = Customer(organization_id=uuid.UUID(org_id), name="Acme")
        db.session.add(customer)
        db.session.flush()
        for status in (
            RequestStatus.ASSIGNED,
            RequestStatus.WAITING_FOR_CUSTOMER,
            RequestStatus.RESOLVED,
            RequestStatus.CLOSED,
        ):
            db.session.add(
                CustomerRequest(
                    organization_id=uuid.UUID(org_id),
                    customer_id=customer.id,
                    title="r",
                    creator_membership_id=owner_id,
                    assignee_membership_id=worker_id,
                    status=status,
                )
            )

        # Another organization's work must never be counted.
        task(other_org_id, other_owner_id, other_owner_id, TaskStatus.TODO)
        db.session.commit()
    return {"org": org_id, "worker": str(worker_id), "owner": str(owner_id)}


def _patch_member(client, csrf, org_id, membership_id, body):
    return client.patch(f"/api/v1/organizations/{org_id}/members/{membership_id}", json=body, headers={"X-CSRF-Token": csrf})


def _patch_employee(client, csrf, org_id, membership_id, body):
    return client.patch(f"/api/v1/organizations/{org_id}/employees/{membership_id}", json=body, headers={"X-CSRF-Token": csrf})


def _assignees(app, org_id, membership_id):
    with app.app_context():
        tasks = db.session.query(Task).filter_by(organization_id=uuid.UUID(org_id), assignee_membership_id=uuid.UUID(membership_id)).count()
        requests = (
            db.session.query(CustomerRequest)
            .filter_by(organization_id=uuid.UUID(org_id), assignee_membership_id=uuid.UUID(membership_id))
            .count()
        )
        return tasks, requests


def test_removing_access_reports_open_work_and_reassigns_nothing(app, client, setup):
    csrf = _login(client, OWNER)

    response = _patch_member(client, csrf, setup["org"], setup["worker"], {"status": "inactive"})

    assert response.status_code == 200
    assert response.get_json()["data"]["open_assignments"] == {"open_tasks": 3, "open_requests": 2}
    # Historical ownership stays (FD-023): all 5 tasks and 4 requests.
    assert _assignees(app, setup["org"], setup["worker"]) == (5, 4)


def test_restoring_access_or_changing_a_role_does_not_report(client, setup):
    csrf = _login(client, OWNER)
    _patch_member(client, csrf, setup["org"], setup["worker"], {"status": "inactive"})

    restored = _patch_member(client, csrf, setup["org"], setup["worker"], {"status": "active"})
    promoted = _patch_member(client, csrf, setup["org"], setup["worker"], {"role": "manager"})

    assert "open_assignments" not in restored.get_json()["data"]
    assert "open_assignments" not in promoted.get_json()["data"]


@pytest.mark.parametrize("status", ["inactive", "suspended"])
def test_deactivating_an_employee_profile_reports_open_work(client, setup, status):
    csrf = _login(client, OWNER)

    response = _patch_employee(client, csrf, setup["org"], setup["worker"], {"status": status})

    assert response.status_code == 200
    assert response.get_json()["data"]["open_assignments"] == {"open_tasks": 3, "open_requests": 2}


def test_an_active_employee_profile_update_does_not_report(client, setup):
    csrf = _login(client, OWNER)

    response = _patch_employee(client, csrf, setup["org"], setup["worker"], {"job_title": "Baker", "status": "active"})

    assert response.status_code == 200
    assert "open_assignments" not in response.get_json()["data"]


def test_counts_only_the_deactivated_members_own_work(client, setup):
    csrf = _login(client, OWNER)
    # Make the worker a second owner, who then removes the first (nobody
    # may change themselves). The first owner has one open task.
    _patch_member(client, csrf, setup["org"], setup["worker"], {"role": "owner"})
    worker_csrf = _login(client, WORKER)

    response = _patch_member(client, worker_csrf, setup["org"], setup["owner"], {"status": "inactive"})

    assert response.status_code == 200
    assert response.get_json()["data"]["open_assignments"] == {"open_tasks": 1, "open_requests": 0}
