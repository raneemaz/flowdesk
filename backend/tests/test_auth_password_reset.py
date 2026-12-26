"""Password reset by email - also how a real owner reclaims an account
that someone else created with their address before email verification
existed (F21).
"""

import re
from datetime import datetime, timedelta, timezone

import pytest

from app.auth import turnstile
from app.email import client as email_client
from app.extensions import db
from app.models import PasswordResetToken, PendingRegistration, User

PASSWORD = "correct horse battery"
NEW_PASSWORD = "a brand new passphrase"
EMAIL = "reset-owner@example.com"
ACCEPTED_MESSAGE = "If that address has a FlowDesk account, we've emailed it a link to reset the password."


@pytest.fixture(autouse=True)
def _setup(app):
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR"] = 10
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_IP_PER_HOUR"] = 3
    app.config["PASSWORD_RESET_TOKEN_MINUTES"] = 60
    app.config["SESSION_REDIS"].flushdb()
    with app.app_context():
        user = User(name="Owner", email=EMAIL, email_verified_at=datetime.now(timezone.utc))
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.commit()
    yield
    with app.app_context():
        db.session.query(PasswordResetToken).delete()
        db.session.query(PendingRegistration).delete()
        db.session.query(User).delete()
        db.session.commit()


@pytest.fixture
def outbox(monkeypatch):
    sent = []

    def fake_send(*, to, subject, body):
        sent.append({"to": to, "subject": subject, "body": body})

    monkeypatch.setattr(email_client, "send_email", fake_send)
    return sent


def _request(client, email=EMAIL, ip=None, **extra):
    kwargs = {"environ_overrides": {"REMOTE_ADDR": ip}} if ip else {}
    return client.post("/api/v1/auth/request-password-reset", json={"email": email, **extra}, **kwargs)


def _token_from(message):
    match = re.search(r"/reset-password#token=([A-Za-z0-9_\-]+)", message["body"])
    assert match, message["body"]
    return match.group(1)


def _reset(client, token, new_password=NEW_PASSWORD):
    return client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": new_password})


def _login(client, password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": EMAIL, "password": password})


def test_requesting_a_reset_emails_a_single_use_link(client, app, outbox):
    response = _request(client)

    assert response.status_code == 202
    assert response.get_json()["message"] == ACCEPTED_MESSAGE
    assert [m["to"] for m in outbox] == [EMAIL]
    token = _token_from(outbox[0])
    with app.app_context():
        row = db.session.query(PasswordResetToken).one()
        assert token not in row.token_hash and token not in row.token_seed


def test_the_response_is_the_same_for_unknown_addresses_and_one_email_is_sent_either_way(client, outbox):
    known = _request(client)
    unknown = _request(client, email="nobody@example.com")

    assert known.status_code == unknown.status_code == 202
    assert known.get_json() == unknown.get_json()
    note = next(m for m in outbox if m["to"] == "nobody@example.com")
    assert "reset-password#token" not in note["body"]
    assert "no FlowDesk account" in note["body"]


def test_resetting_sets_the_password_and_signs_out_every_session(client, app, outbox):
    other_device = app.test_client()
    assert _login(other_device).status_code == 200
    assert other_device.get("/api/v1/auth/me").status_code == 200
    _request(client)

    response = _reset(client, _token_from(outbox[-1]))

    assert response.status_code == 200
    assert other_device.get("/api/v1/auth/me").status_code == 401
    assert _login(client).status_code == 401
    assert _login(client, password=NEW_PASSWORD).status_code == 200
    # The owner is told.
    assert any("password was changed" in m["subject"] for m in outbox)


def test_a_reset_link_works_only_once(client, outbox):
    _request(client)
    token = _token_from(outbox[-1])
    assert _reset(client, token).status_code == 200

    again = _reset(client, token, new_password="yet another passphrase")

    assert again.status_code == 400
    assert again.get_json()["error"]["code"] == "INVALID_RESET_LINK"


def test_an_expired_reset_link_is_refused(client, app, outbox):
    _request(client)
    with app.app_context():
        row = db.session.query(PasswordResetToken).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.session.commit()

    response = _reset(client, _token_from(outbox[-1]))

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "INVALID_RESET_LINK"


def test_reset_validates_the_new_password(client, outbox):
    _request(client)

    response = _reset(client, _token_from(outbox[-1]), new_password="short")

    assert response.status_code == 422


def test_repeated_requests_by_anyone_re_send_the_same_link(client, app, outbox):
    _request(client, ip="203.0.113.5")
    owner_token = _token_from(outbox[-1])
    for i in range(5):
        _request(client, ip=f"198.51.100.{i + 1}")

    assert {_token_from(m) for m in outbox} == {owner_token}
    with app.app_context():
        assert db.session.query(PasswordResetToken).count() == 1
    assert _reset(client, owner_token).status_code == 200


def test_reset_emails_are_capped_per_address_without_changing_the_response(client, app, outbox):
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR"] = 2
    responses = [_request(client, ip=f"198.51.100.{i}") for i in range(1, 6)]

    assert {r.status_code for r in responses} == {202}
    assert len(outbox) == 2


def test_sign_up_spam_does_not_use_up_the_reset_allowance(client, app, outbox):
    app.config["EMAIL_VERIFICATION_REQUIRED"] = True
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR"] = 2
    for i in range(5):
        client.post("/api/v1/auth/register", json={"email": EMAIL}, environ_overrides={"REMOTE_ADDR": f"198.51.100.{i}"})

    _request(client, ip="203.0.113.5")

    assert any("reset-password#token" in m["body"] for m in outbox)


def test_resetting_reclaims_an_account_claimed_with_the_owners_address(client, app, outbox):
    """Someone created an account with the owner's address before
    verification existed and is signed in. The owner resets the password
    from the inbox: the claimer is signed out and can't get back in."""
    claimer = app.test_client()
    assert _login(claimer).status_code == 200  # the claimer knows PASSWORD

    _request(client)
    assert _reset(client, _token_from(outbox[-1])).status_code == 200

    assert claimer.get("/api/v1/auth/me").status_code == 401
    assert _login(claimer).status_code == 401


def test_resetting_verifies_an_unverified_address(client, app, outbox):
    app.config["EMAIL_VERIFICATION_REQUIRED"] = True
    with app.app_context():
        user = db.session.query(User).filter_by(email=EMAIL).one()
        user.email_verified_at = None
        db.session.commit()

    _request(client)
    _reset(client, _token_from(outbox[-1]))

    assert _login(client, password=NEW_PASSWORD).status_code == 200


def test_reset_emails_contain_no_requester_text(client, outbox):
    _request(client)
    _request(client, email="nobody@example.com")

    for message in outbox:
        assert "Owner" not in message["body"]


def test_requesting_a_reset_needs_the_bot_check_when_turnstile_is_on(client, app, monkeypatch, outbox):
    app.config["TURNSTILE_SECRET"] = "server-secret"
    app.config["TURNSTILE_HOSTNAMES"] = "flowdesk.example.com"
    monkeypatch.setattr(
        turnstile,
        "_siteverify",
        lambda secret, token, ip: {"success": token == "ok", "action": "password-reset", "hostname": "flowdesk.example.com"},
    )

    refused = _request(client, turnstile_token="garbage")
    accepted = _request(client, turnstile_token="ok")

    assert refused.status_code == 403
    assert refused.get_json()["error"]["code"] == "BOT_CHECK_FAILED"
    assert accepted.status_code == 202
    assert len(outbox) == 1


# ---- the page shows which account the link resets ---------------------------


def _lookup(client, token):
    return client.post("/api/v1/auth/reset-password/lookup", json={"token": token})


def test_lookup_returns_the_address_a_valid_link_resets(client, app, outbox):
    _request(client)
    token = _token_from(outbox[-1])

    response = _lookup(client, token)

    assert response.status_code == 200
    assert response.get_json()["data"] == {"email": EMAIL}
    # Read-only: the link still works afterwards.
    assert _reset(client, token).status_code == 200


def test_lookup_answers_invalid_and_expired_links_the_same(client, app, outbox):
    _request(client)
    token = _token_from(outbox[-1])
    with app.app_context():
        row = db.session.query(PasswordResetToken).one()
        row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()

    expired = _lookup(client, token)
    unknown = _lookup(client, "not-a-real-token")

    assert expired.status_code == unknown.status_code == 400
    assert expired.get_json() == unknown.get_json()
    assert unknown.get_json()["error"]["code"] == "INVALID_RESET_LINK"
    assert _lookup(client, "").status_code == 422
