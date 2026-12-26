import pytest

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


def _register_and_login(client, email, password="correct horse battery"):
    client.post("/api/v1/auth/register", json={"name": "Test User", "email": email, "password": password})
    login_response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return login_response.get_json()["data"]["csrf_token"]


def _create_org(client, csrf_token, name="Org One"):
    return client.post("/api/v1/organizations", json={"name": name}, headers={"X-CSRF-Token": csrf_token}).get_json()[
        "data"
    ]


def _give_role(app, organization_id, email, role, status=MembershipStatus.ACTIVE):
    with app.app_context():
        user = db.session.query(User).filter_by(email=email).one()
        membership = Membership(organization_id=organization_id, user_id=user.id, role=role, status=status)
        db.session.add(membership)
        db.session.commit()


def _invite(client, csrf_token, org_id, email="invitee@example.com", role="employee"):
    return client.post(
        f"/api/v1/organizations/{org_id}/invitations",
        json={"email": email, "role": role},
        headers={"X-CSRF-Token": csrf_token},
    )


def test_unauthenticated_request_returns_401(client, app):
    response = client.post(
        "/api/v1/organizations/00000000-0000-0000-0000-000000000000/invitations", json={}
    )
    assert response.status_code == 401


def test_owner_can_invite_an_employee(client, app):
    csrf_token = _register_and_login(client, "owner@example.com")
    org = _create_org(client, csrf_token)

    response = _invite(client, csrf_token, org["id"])

    assert response.status_code == 201
    body = response.get_json()["data"]
    assert body["email"] == "invitee@example.com"
    assert body["role"] == "employee"
    assert body["status"] == "pending"
    assert body["email_delivery"] == "sent"  # dev-log fallback, no SMTP_HOST in testing
    assert "token" not in body
    assert "token_hash" not in body


def test_owner_can_invite_a_manager(client, app):
    csrf_token = _register_and_login(client, "owner2@example.com")
    org = _create_org(client, csrf_token)

    response = _invite(client, csrf_token, org["id"], role="manager")

    assert response.status_code == 201


def test_without_csrf_token_returns_403(client, app):
    csrf_token = _register_and_login(client, "owner3@example.com")
    org = _create_org(client, csrf_token)

    response = client.post(f"/api/v1/organizations/{org['id']}/invitations", json={"email": "x@example.com", "role": "employee"})

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "CSRF_TOKEN_INVALID"


def test_non_member_gets_404(client, app):
    owner_csrf = _register_and_login(client, "realowner@example.com")
    org = _create_org(client, owner_csrf)
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": owner_csrf})

    # Logging in as the stranger last, right before the request under
    # test, is deliberate - _register_and_login's login overwrites the
    # test client's one session cookie, so whichever login happens last
    # is who the next request is actually made as.
    csrf_token = _register_and_login(client, "stranger@example.com")
    response = _invite(client, csrf_token, org["id"])

    assert response.status_code == 404


def test_employee_has_no_permission_to_invite_returns_403(client, app):
    owner_csrf = _register_and_login(client, "owner4@example.com")
    org = _create_org(client, owner_csrf)
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": owner_csrf})

    csrf_token = _register_and_login(client, "employee@example.com")
    _give_role(app, org["id"], "employee@example.com", MembershipRole.EMPLOYEE)

    response = _invite(client, csrf_token, org["id"])

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "FORBIDDEN"


def test_manager_can_invite_an_employee(client, app):
    owner_csrf = _register_and_login(client, "owner5@example.com")
    org = _create_org(client, owner_csrf)
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": owner_csrf})

    csrf_token = _register_and_login(client, "manager@example.com")
    _give_role(app, org["id"], "manager@example.com", MembershipRole.MANAGER)

    response = _invite(client, csrf_token, org["id"], role="employee")

    assert response.status_code == 201


def test_manager_cannot_invite_a_manager(client, app):
    owner_csrf = _register_and_login(client, "owner6@example.com")
    org = _create_org(client, owner_csrf)
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": owner_csrf})

    csrf_token = _register_and_login(client, "manager2@example.com")
    _give_role(app, org["id"], "manager2@example.com", MembershipRole.MANAGER)

    response = _invite(client, csrf_token, org["id"], role="manager")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "FORBIDDEN"


def test_manager_cannot_invite_an_owner(client, app):
    owner_csrf = _register_and_login(client, "owner7@example.com")
    org = _create_org(client, owner_csrf)
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": owner_csrf})

    csrf_token = _register_and_login(client, "manager3@example.com")
    _give_role(app, org["id"], "manager3@example.com", MembershipRole.MANAGER)

    response = _invite(client, csrf_token, org["id"], role="owner")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "FORBIDDEN"


def test_manager_cannot_invite_an_accountant(client, app):
    """Accountant is Owner-only (product owner, 2026-12-25)."""
    owner_csrf = _register_and_login(client, "owner-acct-inv@example.com")
    org = _create_org(client, owner_csrf)
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": owner_csrf})

    csrf_token = _register_and_login(client, "manager-acct-inv@example.com")
    _give_role(app, org["id"], "manager-acct-inv@example.com", MembershipRole.MANAGER)

    response = _invite(client, csrf_token, org["id"], role="accountant")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "FORBIDDEN"


def test_owner_can_invite_an_accountant(client, app):
    csrf_token = _register_and_login(client, "owner-acct-inv2@example.com")
    org = _create_org(client, csrf_token)

    response = _invite(client, csrf_token, org["id"], role="accountant")

    assert response.status_code == 201


def test_inviting_an_already_pending_email_returns_409(client, app):
    csrf_token = _register_and_login(client, "owner8@example.com")
    org = _create_org(client, csrf_token)
    _invite(client, csrf_token, org["id"], email="dup@example.com")

    response = _invite(client, csrf_token, org["id"], email="dup@example.com")

    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "INVITATION_ALREADY_PENDING"


def test_inviting_an_existing_active_member_returns_409(client, app):
    owner_csrf = _register_and_login(client, "owner9@example.com")
    org = _create_org(client, owner_csrf)
    # Register only - must not switch the ambient session away from the
    # owner, since the next request needs to be made as them.
    client.post(
        "/api/v1/auth/register",
        json={"name": "Test User", "email": "already-member@example.com", "password": "correct horse battery"},
    )
    _give_role(app, org["id"], "already-member@example.com", MembershipRole.EMPLOYEE)

    response = _invite(client, owner_csrf, org["id"], email="already-member@example.com")

    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "ALREADY_A_MEMBER"


def test_invalid_role_returns_422(client, app):
    csrf_token = _register_and_login(client, "owner10@example.com")
    org = _create_org(client, csrf_token)

    response = _invite(client, csrf_token, org["id"], role="superadmin")

    assert response.status_code == 422


def test_extra_fields_are_rejected_with_422(client, app):
    csrf_token = _register_and_login(client, "owner11@example.com")
    org = _create_org(client, csrf_token)

    response = client.post(
        f"/api/v1/organizations/{org['id']}/invitations",
        json={"email": "x@example.com", "role": "employee", "organization_id": "smuggled"},
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 422


def test_invitation_email_is_normalized(client, app):
    csrf_token = _register_and_login(client, "owner12@example.com")
    org = _create_org(client, csrf_token)

    response = _invite(client, csrf_token, org["id"], email="Mixed-Case@Example.com")

    assert response.status_code == 201
    assert response.get_json()["data"]["email"] == "mixed-case@example.com"


# --- F3: invitation rate limits ---------------------------------------------
# Rate limiting is off for the suite by default; these tests build their
# own app with it on (see tests/test_auth_rate_limiting.py for why the
# environment variable must be set before create_app).


def _rate_limited_app(monkeypatch, **limits):
    from app import create_app

    monkeypatch.setenv("RATELIMIT_ENABLED", "true")
    for name, value in limits.items():
        monkeypatch.setenv(name, value)
    return create_app("testing")


def _clean_app(app):
    with app.app_context():
        db.session.query(Invitation).delete()
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def test_invitations_are_limited_per_inviter_across_their_organizations(monkeypatch):
    app = _rate_limited_app(monkeypatch, INVITATION_RATE_LIMIT_PER_INVITER="3 per day")
    client = app.test_client()
    try:
        csrf_token = _register_and_login(client, "owner-inviter-limit@example.com")
        org_one = _create_org(client, csrf_token, name="Org One")
        org_two = _create_org(client, csrf_token, name="Org Two")

        assert _invite(client, csrf_token, org_one["id"], email="a@example.com").status_code == 201
        assert _invite(client, csrf_token, org_one["id"], email="b@example.com").status_code == 201
        assert _invite(client, csrf_token, org_two["id"], email="c@example.com").status_code == 201
        throttled = _invite(client, csrf_token, org_two["id"], email="d@example.com")

        assert throttled.status_code == 429
        assert throttled.get_json()["error"]["code"] == "TOO_MANY_REQUESTS"
    finally:
        _clean_app(app)


def test_invitations_are_limited_per_organization_across_its_members(monkeypatch):
    app = _rate_limited_app(monkeypatch, INVITATION_RATE_LIMIT_PER_ORGANIZATION="2 per day")
    client = app.test_client()
    try:
        owner_csrf = _register_and_login(client, "owner-org-limit@example.com")
        org = _create_org(client, owner_csrf)
        assert _invite(client, owner_csrf, org["id"], email="a@example.com").status_code == 201
        assert _invite(client, owner_csrf, org["id"], email="b@example.com").status_code == 201

        manager_csrf = _register_and_login(client, "manager-org-limit@example.com")
        _give_role(app, org["id"], "manager-org-limit@example.com", MembershipRole.MANAGER)
        throttled = _invite(client, manager_csrf, org["id"], email="c@example.com")

        assert throttled.status_code == 429
    finally:
        _clean_app(app)


def test_another_organization_cannot_use_up_an_organizations_invitation_quota(monkeypatch):
    """The recipient limit belongs to the inviting organization: another
    organization inviting (and re-inviting) the same address never stops
    this organization from inviting it."""
    app = _rate_limited_app(monkeypatch, INVITATION_RATE_LIMIT_PER_RECIPIENT="1 per day")
    client = app.test_client()
    try:
        attacker_csrf = _register_and_login(client, "attacker-recipient@example.com")
        attacker_org = _create_org(client, attacker_csrf, name="Attacker Org")
        first = _invite(client, attacker_csrf, attacker_org["id"], email="target@example.com")
        assert first.status_code == 201
        client.delete(
            f"/api/v1/organizations/{attacker_org['id']}/invitations/{first.get_json()['data']['id']}",
            headers={"X-CSRF-Token": attacker_csrf},
        )
        assert _invite(client, attacker_csrf, attacker_org["id"], email="target@example.com").status_code == 429

        victim_csrf = _register_and_login(client, "victim-recipient@example.com")
        victim_org = _create_org(client, victim_csrf, name="Victim Org")
        assert _invite(client, victim_csrf, victim_org["id"], email="target@example.com").status_code == 201
    finally:
        _clean_app(app)


def test_refused_invitations_do_not_count_against_the_limits(monkeypatch):
    app = _rate_limited_app(monkeypatch, INVITATION_RATE_LIMIT_PER_INVITER="1 per day")
    client = app.test_client()
    try:
        csrf_token = _register_and_login(client, "owner-refused-limit@example.com")
        org = _create_org(client, csrf_token)

        assert _invite(client, csrf_token, org["id"], email="a@example.com", role="not-a-role").status_code == 422
        assert _invite(client, csrf_token, org["id"], email="a@example.com").status_code == 201
        assert _invite(client, csrf_token, org["id"], email="b@example.com").status_code == 429
    finally:
        _clean_app(app)


def test_plus_and_dot_variants_share_the_recipient_limit(monkeypatch):
    app = _rate_limited_app(monkeypatch, INVITATION_RATE_LIMIT_PER_RECIPIENT="1 per day")
    client = app.test_client()
    try:
        csrf_token = _register_and_login(client, "owner-variant-limit@example.com")
        org = _create_org(client, csrf_token)

        assert _invite(client, csrf_token, org["id"], email="target.person@gmail.com").status_code == 201
        assert _invite(client, csrf_token, org["id"], email="targetperson+1@gmail.com").status_code == 429
        assert _invite(client, csrf_token, org["id"], email="Target.Person+x@googlemail.com").status_code == 429
        assert _invite(client, csrf_token, org["id"], email="someone.else@gmail.com").status_code == 201
    finally:
        _clean_app(app)
