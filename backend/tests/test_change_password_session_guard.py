"""F24: someone holding a stolen session must not be able to guess the
account's current password through POST /auth/change-password.

Each session may submit CHANGE_PASSWORD_MAX_WRONG_PER_SESSION (5) wrong
current passwords; the last one ends that session for good. The count
and the "ended" marker live in Redis outside the session data, so a
concurrent request that re-saves the old session data (Flask-Session
refreshes the session on every request) can't revive it: the marker is
checked before every request (health included), and it outlives both the
session data and the guess counter. Nothing is keyed on the account, so
the owner can always log in fresh.
"""

import pytest

from app.auth import guards
from app.email import client as email_client
from app.extensions import db
from app.models import User

PASSWORD = "correct horse battery"
EMAIL = "guarded@example.com"


@pytest.fixture(autouse=True)
def _setup(app):
    app.config["CHANGE_PASSWORD_MAX_WRONG_PER_SESSION"] = 5
    app.config["SESSION_REDIS"].flushdb()
    yield
    with app.app_context():
        db.session.query(User).delete()
        db.session.commit()


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(email_client, "send_email", lambda *, to, subject, body: sent.append({"to": to, "subject": subject}))
    return sent


def _login(client, password=PASSWORD):
    response = client.post("/api/v1/auth/login", json={"email": EMAIL, "password": password})
    assert response.status_code == 200, response.get_json()
    return response.get_json()["data"]["csrf_token"]


def _signed_in(client):
    client.post("/api/v1/auth/register", json={"name": "Owner", "email": EMAIL, "password": PASSWORD})
    return _login(client)


def _change(client, csrf, current, new="a brand new passphrase"):
    return client.post(
        "/api/v1/auth/change-password",
        json={"current_password": current, "new_password": new},
        headers={"X-CSRF-Token": csrf},
    )


def test_the_fifth_wrong_password_ends_the_session(client, outbox):
    csrf = _signed_in(client)

    for i in range(4):
        response = _change(client, csrf, f"guess {i}")
        assert response.status_code == 400
        assert response.get_json()["error"]["code"] == "INVALID_CURRENT_PASSWORD"

    fifth = _change(client, csrf, "guess 5")

    assert fifth.status_code == 401
    assert fifth.get_json()["error"]["code"] == "SESSION_ENDED"
    assert client.get("/api/v1/auth/me").status_code == 401
    # No more answers on this cookie.
    assert _change(client, csrf, PASSWORD).status_code == 401
    # The owner is told.
    assert [m["to"] for m in outbox] == [EMAIL]


def test_an_ended_session_cannot_be_revived_by_a_concurrent_write_back(client, app, outbox):
    csrf = _signed_in(client)
    sid = client.get_cookie("session").value
    redis_client = app.config["SESSION_REDIS"]
    store_key = f"flowdesk:session:{sid}"
    saved = redis_client.get(store_key)
    assert saved is not None

    for i in range(5):
        _change(client, csrf, f"guess {i}")

    # What Flask-Session's refresh-on-every-request save does when a slower
    # request on the same cookie finishes after the session was ended.
    redis_client.set(store_key, saved)
    client.set_cookie("session", sid)

    assert client.get("/api/v1/auth/me").status_code == 401
    still_dead = _change(client, csrf, "guess 6")
    assert still_dead.status_code == 401
    assert still_dead.get_json()["error"]["code"] == "UNAUTHENTICATED"


def test_requests_beyond_the_allowance_get_no_verdict(client, app, monkeypatch, outbox):
    """A request that loses the race (its reserved attempt is over the
    limit) ends the session without checking its password - even a
    correct one."""
    csrf = _signed_in(client)
    monkeypatch.setattr(guards, "count_wrong_password_attempt", lambda: 6)

    response = _change(client, csrf, PASSWORD)

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "SESSION_ENDED"
    with app.app_context():
        assert db.session.query(User).filter_by(email=EMAIL).one().verify_password(PASSWORD)


def test_the_owner_can_always_log_in_fresh_and_change_the_password(client, app, outbox):
    thief = client
    thief_csrf = _signed_in(thief)
    for i in range(5):
        _change(thief, thief_csrf, f"guess {i}")

    owner = app.test_client()
    owner_csrf = _login(owner)

    response = _change(owner, owner_csrf, PASSWORD)

    assert response.status_code == 200
    assert owner.get("/api/v1/auth/me").status_code == 200


def test_other_sessions_of_the_account_are_not_affected(client, app, outbox):
    csrf = _signed_in(client)
    other = app.test_client()
    _login(other)

    for i in range(5):
        _change(client, csrf, f"guess {i}")

    assert other.get("/api/v1/auth/me").status_code == 200


def test_a_correct_password_refunds_the_attempts(client, outbox):
    csrf = _signed_in(client)
    for i in range(4):
        _change(client, csrf, f"guess {i}")

    assert _change(client, csrf, PASSWORD, new="second passphrase").status_code == 200
    for i in range(4):
        assert _change(client, csrf, f"guess again {i}").status_code == 400
    assert client.get("/api/v1/auth/me").status_code == 200


def test_a_revived_session_is_deleted_by_any_request_even_the_health_check(client, app, outbox):
    csrf = _signed_in(client)
    sid = client.get_cookie("session").value
    redis_client = app.config["SESSION_REDIS"]
    store_key = f"flowdesk:session:{sid}"
    saved = redis_client.get(store_key)
    for i in range(5):
        _change(client, csrf, f"guess {i}")

    redis_client.set(store_key, saved)  # the late write-back
    client.set_cookie("session", sid)

    assert client.get("/api/v1/health").status_code == 200
    # The health request emptied the revived session instead of re-saving it.
    assert redis_client.get(store_key) is None


def test_the_revocation_marker_outlives_the_session_and_the_guess_counter(client, app, outbox):
    csrf = _signed_in(client)
    for i in range(5):
        _change(client, csrf, f"guess {i}")

    redis_client = app.config["SESSION_REDIS"]
    (marker,) = redis_client.keys("flowdesk:revoked-session:*")
    lifetime = int(app.permanent_session_lifetime.total_seconds())
    assert redis_client.ttl(marker) > max(lifetime, guards._PW_GUESS_TTL_SECONDS)


def test_counting_fails_closed_without_a_session_id(app, monkeypatch):
    monkeypatch.setattr(guards, "_sid", lambda: None)
    with app.test_request_context():
        assert guards.count_wrong_password_attempt() > app.config["CHANGE_PASSWORD_MAX_WRONG_PER_SESSION"]
