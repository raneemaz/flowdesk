import pytest

from app.extensions import db
from app.models import PendingRegistration, User


@pytest.fixture(autouse=True)
def _clean_users(app):
    app.config["SESSION_REDIS"].flushdb()
    yield
    with app.app_context():
        db.session.query(PendingRegistration).delete()
        db.session.query(User).delete()
        db.session.commit()


def _register(client, **overrides):
    payload = {"name": "Ada Lovelace", "email": "ada@example.com", "password": "correct horse battery"}
    payload.update(overrides)
    return client.post("/api/v1/auth/register", json=payload)


# The suite runs with EMAIL_VERIFICATION_REQUIRED off (TestingConfig), so
# a sign-up that includes a name and password creates the account straight
# away (production refuses that: sign-up there takes only the email); the verification flow
# itself is covered by tests/test_auth_email_verification.py. Either way
# the response is the same uniform 202 (F2).

ACCEPTED = {"success": True, "message": "Check your email to finish creating your account.", "data": None}


def test_register_with_valid_payload_returns_the_uniform_202(client):
    response = _register(client)

    assert response.status_code == 202
    assert response.get_json() == ACCEPTED


def test_register_response_never_includes_account_data(client):
    body = _register(client).get_json()

    assert body["data"] is None
    assert "password" not in str(body)


def test_register_persists_a_hashed_password_not_plaintext(client, app):
    _register(client, email="hash-check@example.com")

    with app.app_context():
        user = db.session.query(User).filter_by(email="hash-check@example.com").one()
        assert user.password_hash != "correct horse battery"
        assert user.verify_password("correct horse battery") is True
        assert user.email_verified_at is not None


def test_register_normalizes_email_case(client, app):
    response = _register(client, email="ADA@Example.COM")

    assert response.status_code == 202
    with app.app_context():
        assert db.session.query(User).filter_by(email="ada@example.com").count() == 1


def test_duplicate_email_gets_the_same_response_as_a_new_one(client):
    first = _register(client, email="dup@example.com")
    second = _register(client, email="DUP@example.com", name="Someone Else")

    assert first.status_code == second.status_code == 202
    assert first.get_json() == second.get_json() == ACCEPTED


def test_duplicate_email_does_not_create_a_second_row_or_change_the_first(client, app):
    _register(client, email="dup2@example.com")
    _register(client, email="dup2@example.com", name="Mallory", password="attacker chosen password")

    with app.app_context():
        users = db.session.query(User).filter_by(email="dup2@example.com").all()
        assert len(users) == 1
        assert users[0].name == "Ada Lovelace"
        assert users[0].verify_password("correct horse battery") is True


def test_blank_name_is_422(client):
    response = _register(client, name="   ")

    assert response.status_code == 422
    assert response.get_json()["error"]["details"]["name"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"email": "not-an-email"},
        {"password": "short"},
        {"name": ""},
    ],
)
def test_invalid_payloads_return_422(client, overrides):
    response = _register(client, **overrides)

    assert response.status_code == 422
    body = response.get_json()
    assert body["success"] is False
    assert body["error"]["code"] == "VALIDATION_ERROR"
    assert body["error"]["details"]


def test_missing_email_returns_422(client):
    response = client.post("/api/v1/auth/register", json={"name": "Ada", "password": "correct horse battery"})

    assert response.status_code == 422


def test_a_password_without_a_name_is_422(client):
    response = client.post("/api/v1/auth/register", json={"email": "a@example.com", "password": "correct horse battery"})

    assert response.status_code == 422
    assert response.get_json()["error"]["details"]["name"]


def test_email_only_sign_up_starts_the_email_flow_and_creates_no_account(client, app):
    # Email-first sign-up (what the frontend sends): no account until the
    # emailed link is confirmed, even with verification off.
    response = client.post("/api/v1/auth/register", json={"email": "email-only@example.com"})

    assert response.status_code == 202
    assert response.get_json() == ACCEPTED
    with app.app_context():
        assert db.session.query(User).filter_by(email="email-only@example.com").count() == 0


def test_malformed_json_body_returns_400(client):
    response = client.post(
        "/api/v1/auth/register", data="not json", content_type="application/json"
    )

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "BAD_REQUEST"
