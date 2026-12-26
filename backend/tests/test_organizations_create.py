import re

import pytest
from sqlalchemy import event

from app.extensions import db
from app.models import Membership, MembershipRole, MembershipStatus, Organization, User


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _register_and_login(client, email="ada@example.com", password="correct horse battery"):
    client.post("/api/v1/auth/register", json={"name": "Ada Lovelace", "email": email, "password": password})
    login_response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return login_response.get_json()["data"]["csrf_token"]


def test_create_organization_without_a_session_returns_401(client):
    response = client.post("/api/v1/organizations", json={"name": "Acme Inc"})

    assert response.status_code == 401


def test_create_organization_without_csrf_token_returns_403(client):
    _register_and_login(client)

    response = client.post("/api/v1/organizations", json={"name": "Acme Inc"})

    assert response.status_code == 403


def test_create_organization_with_valid_payload_returns_201(client):
    csrf_token = _register_and_login(client)

    response = client.post(
        "/api/v1/organizations", json={"name": "Acme Inc"}, headers={"X-CSRF-Token": csrf_token}
    )

    assert response.status_code == 201
    body = response.get_json()
    assert body["success"] is True
    assert body["data"]["name"] == "Acme Inc"
    assert body["data"]["slug"] == "acme-inc"
    assert body["data"]["currency"] == "USD"
    assert body["data"]["timezone"] == "UTC"


def test_create_organization_makes_the_creator_the_owner(client, app):
    csrf_token = _register_and_login(client)

    response = client.post(
        "/api/v1/organizations", json={"name": "Acme Inc"}, headers={"X-CSRF-Token": csrf_token}
    )
    org_id = response.get_json()["data"]["id"]

    with app.app_context():
        user = db.session.query(User).filter_by(email="ada@example.com").one()
        membership = db.session.query(Membership).filter_by(organization_id=org_id, user_id=user.id).one()
        assert membership.role == MembershipRole.OWNER
        assert membership.status == MembershipStatus.ACTIVE


def test_create_organization_atomicity_creates_exactly_one_org_and_one_membership(client, app):
    csrf_token = _register_and_login(client)

    client.post("/api/v1/organizations", json={"name": "Acme Inc"}, headers={"X-CSRF-Token": csrf_token})

    with app.app_context():
        assert db.session.query(Organization).count() == 1
        assert db.session.query(Membership).count() == 1


def test_create_organization_accepts_optional_fields(client):
    csrf_token = _register_and_login(client)

    response = client.post(
        "/api/v1/organizations",
        json={
            "name": "Acme Inc",
            "email": "hello@acme.example",
            "phone": "+1-555-0100",
            "currency": "eur",
            "timezone": "Europe/Paris",
        },
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 201
    body = response.get_json()["data"]
    assert body["email"] == "hello@acme.example"
    assert body["phone"] == "+1-555-0100"
    assert body["currency"] == "EUR"
    assert body["timezone"] == "Europe/Paris"


def test_create_organization_missing_name_returns_422(client):
    csrf_token = _register_and_login(client)

    response = client.post("/api/v1/organizations", json={}, headers={"X-CSRF-Token": csrf_token})

    assert response.status_code == 422
    assert response.get_json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("extra_field", ["role", "user_id", "organization_id", "slug"])
def test_create_organization_rejects_unknown_fields_that_could_imply_escalation(client, extra_field):
    """Defense in depth: the request schema has no role/user_id/org_id/slug
    field, so there was never a path to specify them - this makes that an
    explicit 422 (model_config extra='forbid') instead of relying on
    pydantic's default silent-drop behavior for undeclared fields."""
    csrf_token = _register_and_login(client)

    response = client.post(
        "/api/v1/organizations",
        json={"name": "Acme Inc", extra_field: "something"},
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 422


def test_create_organization_malformed_json_returns_400(client):
    csrf_token = _register_and_login(client)

    response = client.post(
        "/api/v1/organizations", data="not json", content_type="application/json",
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 400


def test_duplicate_organization_names_get_distinct_auto_generated_slugs(client):
    csrf_token = _register_and_login(client)

    first = client.post(
        "/api/v1/organizations", json={"name": "Acme Inc"}, headers={"X-CSRF-Token": csrf_token}
    ).get_json()["data"]
    second = client.post(
        "/api/v1/organizations", json={"name": "Acme Inc"}, headers={"X-CSRF-Token": csrf_token}
    ).get_json()["data"]

    assert first["slug"] == "acme-inc"
    assert second["slug"] == "acme-inc-2"
    assert first["slug"] != second["slug"]


def test_pre_seeded_slug_chain_does_not_make_creation_walk_it_query_by_query(client, app):
    """Anyone can pre-seed a long org, org-2, ..., org-N chain (orgs named
    "org 2", "org 3", ...), and every name without ASCII letters or
    digits falls back to the base "org". Creation must stay a bounded
    number of queries however long that chain is: past the sequential
    candidates the slug gets a random suffix instead of the next number."""
    with app.app_context():
        db.session.add_all(
            [Organization(name="Org", slug="org")]
            + [Organization(name=f"Org {n}", slug=f"org-{n}") for n in range(2, 151)]
        )
        db.session.commit()
        engine = db.engine

    csrf_token = _register_and_login(client)

    organization_selects = []

    def _record_organization_selects(conn, cursor, statement, parameters, context, executemany):
        lowered = statement.lower()
        if lowered.lstrip().startswith("select") and "from organizations" in lowered:
            organization_selects.append(statement)

    event.listen(engine, "before_cursor_execute", _record_organization_selects)
    try:
        response = client.post(
            "/api/v1/organizations", json={"name": "!!!"}, headers={"X-CSRF-Token": csrf_token}
        )
    finally:
        event.remove(engine, "before_cursor_execute", _record_organization_selects)

    assert response.status_code == 201
    assert re.fullmatch(r"org-[0-9a-f]{6}", response.get_json()["data"]["slug"])
    assert len(organization_selects) <= 5


def test_same_user_can_own_multiple_organizations(client, app):
    csrf_token = _register_and_login(client)

    client.post("/api/v1/organizations", json={"name": "Org One"}, headers={"X-CSRF-Token": csrf_token})
    client.post("/api/v1/organizations", json={"name": "Org Two"}, headers={"X-CSRF-Token": csrf_token})

    with app.app_context():
        user = db.session.query(User).filter_by(email="ada@example.com").one()
        memberships = db.session.query(Membership).filter_by(user_id=user.id).all()
        assert len(memberships) == 2
        assert all(m.role == MembershipRole.OWNER for m in memberships)


# --- Per-user organization cap (product decision; F3/F5/F12/F13) -----------


def _create(client, csrf_token, name):
    return client.post("/api/v1/organizations", json={"name": name}, headers={"X-CSRF-Token": csrf_token})


def test_a_user_can_create_five_organizations_and_the_sixth_is_refused(client, app):
    csrf_token = _register_and_login(client, email="cap@example.com")

    for index in range(5):
        assert _create(client, csrf_token, f"Org {index}").status_code == 201
    refused = _create(client, csrf_token, "Org 6")

    assert refused.status_code == 403
    body = refused.get_json()
    assert body["success"] is False
    assert body["error"]["code"] == "ORGANIZATION_LIMIT_REACHED"
    assert body["error"]["details"] == {"limit": 5}
    with app.app_context():
        user = db.session.query(User).filter_by(email="cap@example.com").one()
        assert db.session.query(Organization).filter_by(created_by_user_id=user.id).count() == 5


def test_the_creator_is_recorded_on_the_organization(client, app):
    csrf_token = _register_and_login(client, email="creator@example.com")
    org = _create(client, csrf_token, "Created Org").get_json()["data"]

    assert "created_by_user_id" not in org  # internal, not part of the public shape
    with app.app_context():
        user = db.session.query(User).filter_by(email="creator@example.com").one()
        assert db.session.get(Organization, org["id"]).created_by_user_id == user.id


def test_memberships_from_invitations_or_promotion_do_not_count_toward_the_cap(client, app):
    """Only organizations the user created count - being an Owner of
    organizations someone else created (via invitation or promotion)
    must never use up the user's own allowance."""
    csrf_token = _register_and_login(client, email="joiner@example.com")
    with app.app_context():
        joiner = db.session.query(User).filter_by(email="joiner@example.com").one()
        for index in range(6):
            org = Organization(name=f"Someone else's {index}", slug=f"someone-elses-{index}")
            db.session.add(org)
            db.session.flush()
            db.session.add(
                Membership(
                    organization_id=org.id,
                    user_id=joiner.id,
                    role=MembershipRole.OWNER,
                    status=MembershipStatus.ACTIVE,
                )
            )
        db.session.commit()

    assert _create(client, csrf_token, "My own org").status_code == 201


def test_the_cap_is_configurable(client, app):
    app.config["MAX_ORGANIZATIONS_PER_USER"] = 1
    csrf_token = _register_and_login(client, email="cap-one@example.com")

    assert _create(client, csrf_token, "Only Org").status_code == 201
    assert _create(client, csrf_token, "Second Org").status_code == 403


# --- F-17: the organization currency must be a real ISO 4217 code ---


def test_create_organization_rejects_a_currency_that_is_not_an_iso_code(client):
    csrf_token = _register_and_login(client, "iso1@example.com")

    response = client.post(
        "/api/v1/organizations", json={"name": "Acme Inc", "currency": "ABC"}, headers={"X-CSRF-Token": csrf_token}
    )

    assert response.status_code == 422
    assert "currency" in response.get_json()["error"]["details"]


def test_create_organization_accepts_a_lowercase_iso_code(client):
    csrf_token = _register_and_login(client, "iso2@example.com")

    response = client.post(
        "/api/v1/organizations", json={"name": "Acme Inc", "currency": "eur"}, headers={"X-CSRF-Token": csrf_token}
    )

    assert response.status_code == 201
    assert response.get_json()["data"]["currency"] == "EUR"
