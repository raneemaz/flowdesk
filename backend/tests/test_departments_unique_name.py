"""F-16: two active departments in one organization can't share a name
(case and surrounding spaces ignored). Inactive ones don't count."""

import pytest

from app.extensions import db
from app.models import Department, Membership, Organization, User


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Department).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _owner(client, email):
    password = "correct horse battery"
    client.post("/api/v1/auth/register", json={"name": "Owner", "email": email, "password": password})
    csrf = client.post("/api/v1/auth/login", json={"email": email, "password": password}).get_json()["data"]["csrf_token"]
    org = client.post("/api/v1/organizations", json={"name": "Org"}, headers={"X-CSRF-Token": csrf}).get_json()["data"]
    return csrf, org["id"]


def _create(client, csrf, org_id, name):
    return client.post(f"/api/v1/organizations/{org_id}/departments", json={"name": name}, headers={"X-CSRF-Token": csrf})


def _patch(client, csrf, org_id, dept_id, **body):
    return client.patch(f"/api/v1/organizations/{org_id}/departments/{dept_id}", json=body, headers={"X-CSRF-Token": csrf})


def _names(app, org_id):
    with app.app_context():
        return sorted(d.name for d in db.session.query(Department).filter_by(organization_id=org_id))


@pytest.mark.parametrize("duplicate", ["Kitchen", "kitchen", "  KITCHEN  "])
def test_creating_a_duplicate_name_is_refused(app, client, duplicate):
    csrf, org = _owner(client, "dup-create@example.com")
    assert _create(client, csrf, org, "Kitchen").status_code == 201

    response = _create(client, csrf, org, duplicate)

    assert response.status_code == 409
    error = response.get_json()["error"]
    assert error["code"] == "DEPARTMENT_NAME_TAKEN"
    assert error["message"] == f'A department named "{duplicate.strip()}" already exists.'
    assert _names(app, org) == ["Kitchen"]


def test_renaming_onto_another_departments_name_is_refused_and_nothing_changes(app, client):
    csrf, org = _owner(client, "dup-rename@example.com")
    _create(client, csrf, org, "Kitchen")
    retail = _create(client, csrf, org, "Retail").get_json()["data"]

    response = _patch(client, csrf, org, retail["id"], name="KITCHEN", description="changed")

    assert response.status_code == 409
    assert _names(app, org) == ["Kitchen", "Retail"]
    with app.app_context():
        assert db.session.get(Department, retail["id"]).description is None


def test_renaming_a_department_to_its_own_name_in_other_case_is_allowed(client):
    csrf, org = _owner(client, "dup-self@example.com")
    kitchen = _create(client, csrf, org, "kitchen").get_json()["data"]

    response = _patch(client, csrf, org, kitchen["id"], name="Kitchen")

    assert response.status_code == 200
    assert response.get_json()["data"]["name"] == "Kitchen"


def test_a_retired_name_can_be_reused_but_not_reactivated_while_taken(app, client):
    csrf, org = _owner(client, "dup-retired@example.com")
    old = _create(client, csrf, org, "Kitchen").get_json()["data"]
    assert client.delete(f"/api/v1/organizations/{org}/departments/{old['id']}", headers={"X-CSRF-Token": csrf}).status_code == 200

    assert _create(client, csrf, org, "Kitchen").status_code == 201  # the old one is inactive

    response = _patch(client, csrf, org, old["id"], status="active")
    assert response.status_code == 409
    with app.app_context():
        assert db.session.get(Department, old["id"]).status.value == "inactive"

    # Reactivating under a new name is fine.
    assert _patch(client, csrf, org, old["id"], status="active", name="Old Kitchen").status_code == 200


def test_names_only_clash_within_one_organization(client):
    csrf, org = _owner(client, "dup-org@example.com")
    _create(client, csrf, org, "Kitchen")
    other = client.post("/api/v1/organizations", json={"name": "Second"}, headers={"X-CSRF-Token": csrf}).get_json()["data"]

    assert _create(client, csrf, other["id"], "Kitchen").status_code == 201
