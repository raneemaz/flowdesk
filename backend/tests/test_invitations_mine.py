"""GET /invitations/mine and POST /invitations/<id>/accept: joining an
organization from the home screen, without the emailed link."""

import re
from datetime import datetime, timedelta, timezone

import pytest

from app.email import client as email_client
from app.extensions import db
from app.models import Invitation, Membership, MembershipRole, MembershipStatus, Organization, User


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Invitation).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


@pytest.fixture
def sent_emails(monkeypatch):
    """Captures every email the test sends, the same way a real invitee
    would read their inbox - the raw token is deliberately not in any
    API response (see app/invitations/service.py), only in the emailed
    link, so this is the only legitimate way to retrieve it for a test."""
    captured = []

    def _fake_send_email(*, to, subject, body):
        captured.append({"to": to, "subject": subject, "body": body})

    monkeypatch.setattr(email_client, "send_email", _fake_send_email)
    return captured


def _register_and_login(client, email, password="correct horse battery"):
    client.post("/api/v1/auth/register", json={"name": "Test User", "email": email, "password": password})
    login_response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return login_response.get_json()["data"]["csrf_token"]


def _create_org(client, csrf_token, name="Org One"):
    return client.post("/api/v1/organizations", json={"name": name}, headers={"X-CSRF-Token": csrf_token}).get_json()[
        "data"
    ]


def _invite(client, csrf_token, org_id, email, role="employee"):
    return client.post(
        f"/api/v1/organizations/{org_id}/invitations",
        json={"email": email, "role": role},
        headers={"X-CSRF-Token": csrf_token},
    ).get_json()["data"]


def _extract_token(email_body: str) -> str:
    match = re.search(r"token=([\w\-\.]+)", email_body)
    assert match, f"no token found in email body: {email_body!r}"
    return match.group(1)


def _accept(client, csrf_token, token):
    return client.post(
        "/api/v1/invitations/accept", json={"token": token}, headers={"X-CSRF-Token": csrf_token}
    )


def _mine(client):
    return client.get("/api/v1/invitations/mine")


def _accept_by_id(client, csrf_token, invitation_id):
    return client.post(f"/api/v1/invitations/{invitation_id}/accept", headers={"X-CSRF-Token": csrf_token})


def _expire(app, invitation_id):
    with app.app_context():
        stored = db.session.get(Invitation, invitation_id)
        stored.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()


def test_both_endpoints_require_login(client, app):
    assert _mine(client).status_code == 401
    assert client.post("/api/v1/invitations/00000000-0000-0000-0000-000000000000/accept").status_code == 401


def test_an_invited_person_sees_the_invitation_without_the_link(client, app, sent_emails):
    owner_csrf = _register_and_login(client, "mine-owner@example.com")
    org = _create_org(client, owner_csrf, name="Acme")
    invitation = _invite(client, owner_csrf, org["id"], "mine-invitee@example.com", role="employee")

    _register_and_login(client, "mine-invitee@example.com")
    response = _mine(client)

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data == [
        {
            "id": invitation["id"],
            "organization": {"id": org["id"], "name": "Acme"},
            "role": "employee",
            "expires_at": invitation["expires_at"],
            "created_at": invitation["created_at"],
        }
    ]


def test_the_list_leaves_out_other_people_and_finished_invitations(client, app, sent_emails):
    owner_csrf = _register_and_login(client, "mine-owner2@example.com")
    pending_org = _create_org(client, owner_csrf, name="Pending")
    expired_org = _create_org(client, owner_csrf, name="Expired")
    cancelled_org = _create_org(client, owner_csrf, name="Cancelled")
    member_org = _create_org(client, owner_csrf, name="Already member")
    _invite(client, owner_csrf, pending_org["id"], "mine-me@example.com")
    _invite(client, owner_csrf, pending_org["id"], "someone-else@example.com")
    expired = _invite(client, owner_csrf, expired_org["id"], "mine-me@example.com")
    cancelled = _invite(client, owner_csrf, cancelled_org["id"], "mine-me@example.com")
    _invite(client, owner_csrf, member_org["id"], "mine-me@example.com")
    member_token = _extract_token(sent_emails[-1]["body"])
    _expire(app, expired["id"])
    client.delete(
        f"/api/v1/organizations/{cancelled_org['id']}/invitations/{cancelled['id']}",
        headers={"X-CSRF-Token": owner_csrf},
    )

    me_csrf = _register_and_login(client, "mine-me@example.com")
    assert _accept(client, me_csrf, member_token).status_code == 200

    names = [entry["organization"]["name"] for entry in _mine(client).get_json()["data"]]
    assert names == ["Pending"]


def test_accepting_from_the_list_makes_the_person_a_member(client, app, sent_emails):
    owner_csrf = _register_and_login(client, "mine-owner3@example.com")
    org = _create_org(client, owner_csrf)
    invitation = _invite(client, owner_csrf, org["id"], "mine-joiner@example.com", role="manager")

    joiner_csrf = _register_and_login(client, "mine-joiner@example.com")
    response = _accept_by_id(client, joiner_csrf, invitation["id"])

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert (data["organization"]["id"], data["role"], data["status"]) == (org["id"], "manager", "active")
    assert _mine(client).get_json()["data"] == []
    with app.app_context():
        assert db.session.get(Invitation, invitation["id"]).status == "accepted"


def test_someone_elses_invitation_id_is_a_404_and_grants_nothing(client, app, sent_emails):
    owner_csrf = _register_and_login(client, "mine-owner4@example.com")
    org = _create_org(client, owner_csrf)
    invitation = _invite(client, owner_csrf, org["id"], "mine-target@example.com")

    intruder_csrf = _register_and_login(client, "mine-intruder@example.com")
    response = _accept_by_id(client, intruder_csrf, invitation["id"])

    assert response.status_code == 404
    assert response.get_json()["error"]["code"] == "INVITATION_NOT_FOUND"
    with app.app_context():
        assert db.session.query(Membership).filter_by(organization_id=org["id"]).count() == 1
        assert db.session.get(Invitation, invitation["id"]).status == "pending"


def test_an_expired_invitation_cannot_be_accepted_from_the_list(client, app, sent_emails):
    owner_csrf = _register_and_login(client, "mine-owner5@example.com")
    org = _create_org(client, owner_csrf)
    invitation = _invite(client, owner_csrf, org["id"], "mine-late@example.com")
    _expire(app, invitation["id"])

    late_csrf = _register_and_login(client, "mine-late@example.com")
    response = _accept_by_id(client, late_csrf, invitation["id"])

    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "INVITATION_EXPIRED"


def test_accepting_from_the_list_needs_the_csrf_token(client, app, sent_emails):
    owner_csrf = _register_and_login(client, "mine-owner6@example.com")
    org = _create_org(client, owner_csrf)
    invitation = _invite(client, owner_csrf, org["id"], "mine-csrf@example.com")

    _register_and_login(client, "mine-csrf@example.com")
    response = client.post(f"/api/v1/invitations/{invitation['id']}/accept")

    assert response.status_code == 403
