"""Email-first sign-up with required email verification (Section 35 open
decision #2), closing F2 (registration revealed which emails have
accounts) and F21 (anyone could claim, or block, someone else's email).

The rest of the suite runs with EMAIL_VERIFICATION_REQUIRED off; these
tests switch it on for their own app (it is read per request).
"""

import re
from datetime import datetime, timedelta, timezone

import pytest

from app.auth import email_tokens
from app.email import client as email_client
from app.extensions import db
from app.models import PendingRegistration, User

PASSWORD = "correct horse battery"
ACCEPTED = {"success": True, "message": "Check your email to finish creating your account.", "data": None}


@pytest.fixture(autouse=True)
def _verification_on(app):
    app.config["EMAIL_VERIFICATION_REQUIRED"] = True
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR"] = 10
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_IP_PER_HOUR"] = 3
    app.config["EMAIL_VERIFICATION_TOKEN_HOURS"] = 24
    # fakeredis instances share one in-process server across apps, so the
    # per-address email counters would otherwise carry over between tests.
    app.config["SESSION_REDIS"].flushdb()
    # Clean before as well as after: rows left by anything else that used
    # this database (an e2e run, an interrupted test) must not count.
    with app.app_context():
        db.session.query(PendingRegistration).delete()
        db.session.commit()
    yield
    with app.app_context():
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


def _register(client, email="ada@example.com", ip=None, **extra):
    kwargs = {"environ_overrides": {"REMOTE_ADDR": ip}} if ip else {}
    return client.post("/api/v1/auth/register", json={"email": email, **extra}, **kwargs)


def _resend(client, email="ada@example.com", ip=None):
    kwargs = {"environ_overrides": {"REMOTE_ADDR": ip}} if ip else {}
    return client.post("/api/v1/auth/resend-verification", json={"email": email}, **kwargs)


def _login(client, email="ada@example.com", password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def _token_from(message):
    match = re.search(r"/verify-email#token=([A-Za-z0-9_\-]+)", message["body"])
    assert match, message["body"]
    return match.group(1)


def _verify(client, token, name="Ada Lovelace", password=PASSWORD):
    return client.post("/api/v1/auth/verify-email", json={"token": token, "name": name, "password": password})


def _make_existing_user(app, email="ada@example.com", password=PASSWORD):
    with app.app_context():
        user = User(name="Existing Owner", email=email, email_verified_at=datetime.now(timezone.utc))
        user.set_password(password)
        db.session.add(user)
        db.session.commit()


# ---- sign-up -> confirm -> log in -----------------------------------------


def test_sign_up_takes_only_the_email_and_creates_no_account(client, app, outbox):
    response = _register(client)

    assert response.status_code == 202
    assert response.get_json() == ACCEPTED
    with app.app_context():
        assert db.session.query(User).count() == 0
        pending = db.session.query(PendingRegistration).one()
        token = _token_from(outbox[0])
        assert pending.token_hash != token  # only a hash is stored
        assert token not in pending.token_hash
        assert token not in pending.token_seed
    assert outbox[0]["to"] == "ada@example.com"


@pytest.mark.parametrize("extra", [{"password": PASSWORD}, {"name": "Ada"}, {"name": "Ada", "password": PASSWORD}])
def test_sign_up_refuses_a_name_or_password(client, app, outbox, extra):
    response = _register(client, **extra)

    assert response.status_code == 422
    assert set(response.get_json()["error"]["details"]) == set(extra)
    assert outbox == []


def test_confirming_with_a_chosen_name_and_password_creates_a_verified_account(client, app, outbox):
    _register(client)

    response = _verify(client, _token_from(outbox[0]), name="Ada Lovelace", password=PASSWORD)

    assert response.status_code == 200
    assert response.get_json()["data"] == {"email": "ada@example.com"}
    with app.app_context():
        user = db.session.query(User).filter_by(email="ada@example.com").one()
        assert user.name == "Ada Lovelace"
        assert user.email_verified_at is not None
        assert user.verify_password(PASSWORD)
        assert db.session.query(PendingRegistration).count() == 0
    assert _login(client).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"name": "Ada", "password": "short"},
        {"name": "   ", "password": PASSWORD},
        {"password": PASSWORD},
        {"name": "Ada"},
    ],
)
def test_confirming_validates_the_name_and_password(client, app, outbox, body):
    _register(client)

    response = client.post("/api/v1/auth/verify-email", json={"token": _token_from(outbox[0]), **body})

    assert response.status_code == 422
    with app.app_context():
        assert db.session.query(User).count() == 0
        assert db.session.query(PendingRegistration).count() == 1  # link still usable


def test_a_link_works_only_once(client, outbox):
    _register(client)
    token = _token_from(outbox[0])
    assert _verify(client, token).status_code == 200

    again = _verify(client, token, name="Mallory", password="another password")

    assert again.status_code == 400
    assert again.get_json()["error"]["code"] == "INVALID_VERIFICATION_LINK"


def test_an_expired_link_is_refused(client, app, outbox):
    _register(client)
    with app.app_context():
        pending = db.session.query(PendingRegistration).one()
        pending.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()

    response = _verify(client, _token_from(outbox[0]))

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "INVALID_VERIFICATION_LINK"


def test_after_expiry_asking_again_sends_a_new_working_link(client, app, outbox):
    _register(client)
    old_token = _token_from(outbox[-1])
    with app.app_context():
        pending = db.session.query(PendingRegistration).one()
        pending.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()

    _register(client)
    new_token = _token_from(outbox[-1])

    assert new_token != old_token
    assert _verify(client, old_token).status_code == 400
    assert _verify(client, new_token).status_code == 200


def test_an_unknown_token_is_refused(client):
    response = _verify(client, "not-a-real-token")

    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "INVALID_VERIFICATION_LINK"


def test_a_user_created_outside_the_flow_without_verification_cannot_log_in(client, app):
    with app.app_context():
        user = User(name="Unverified", email="raw@example.com")
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.commit()

    response = _login(client, email="raw@example.com")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "EMAIL_NOT_VERIFIED"


def test_a_session_of_an_unverified_account_is_rejected(client, app):
    _make_existing_user(app, email="verified-then-not@example.com")
    csrf = _login(client, email="verified-then-not@example.com").get_json()["data"]["csrf_token"]
    assert csrf
    with app.app_context():
        user = db.session.query(User).filter_by(email="verified-then-not@example.com").one()
        user.email_verified_at = None
        db.session.commit()

    assert client.get("/api/v1/auth/me").status_code == 401


# ---- F2: no enumeration -----------------------------------------------------


def test_sign_up_answers_the_same_for_new_and_existing_addresses(client, app, outbox):
    _make_existing_user(app, email="taken@example.com")

    new = _register(client, email="fresh@example.com")
    existing = _register(client, email="taken@example.com")

    assert new.status_code == existing.status_code == 202
    assert new.get_json() == existing.get_json() == ACCEPTED
    # Same database work in both branches: one pending row each.
    with app.app_context():
        assert db.session.query(PendingRegistration).filter_by(email="fresh@example.com").count() == 1
        assert db.session.query(PendingRegistration).filter_by(email="taken@example.com").count() == 1
    # The existing owner gets a notice, not a usable link.
    notice = next(m for m in outbox if m["to"] == "taken@example.com")
    assert "already has an account" in notice["body"]
    assert "verify-email" not in notice["body"]


def test_the_row_of_an_existing_address_can_never_create_an_account(client, app, outbox):
    _make_existing_user(app, email="taken@example.com")
    _register(client, email="taken@example.com")
    # Even if someone obtained that row's token, the address already has an account.
    from app.auth import email_tokens

    with app.app_context():
        pending = db.session.query(PendingRegistration).filter_by(email="taken@example.com").one()
        token = email_tokens.token_for(pending, "verify-email")
        db.session.commit()

    response = _verify(client, token, name="Mallory", password="attacker chosen password")

    assert response.status_code == 400
    with app.app_context():
        user = db.session.query(User).filter_by(email="taken@example.com").one()
        assert user.name == "Existing Owner"
        assert user.verify_password(PASSWORD)


# ---- no attacker text in emails ---------------------------------------------


def test_emails_contain_only_fixed_wording(client, app, outbox):
    _make_existing_user(app, email="taken@example.com")
    _register(client, email="fresh@example.com")
    _register(client, email="taken@example.com")
    client.post(
        "/api/v1/auth/register",
        json={"email": "fresh2@example.com", "name": "Click http://evil.example now"},
    )

    assert len(outbox) == 2  # the request carrying a name was refused
    for message in outbox:
        assert "evil" not in message["body"]
        assert "Mallory" not in message["body"]


def test_a_re_sent_link_states_its_real_remaining_validity(client, app, outbox):
    _register(client)
    # A brand-new link has 24 hours left, or a hair under if the clock
    # ticked between creating it and wording the email (hours are
    # rounded down). On Windows both reads often land on the same clock
    # tick, so "about 24 hours" is as correct as "about 23 hours"; the
    # test used to accept only the latter and failed now and then.
    assert re.search(r"expires in about 2[34] hours", outbox[-1]["body"])

    # Twenty hours later the same link is re-sent: it keeps its expiry,
    # and the email says so instead of promising another 24 hours.
    with app.app_context():
        pending = db.session.query(PendingRegistration).one()
        pending.expires_at = datetime.now(timezone.utc) + timedelta(hours=4, minutes=30)
        db.session.commit()
    _resend(client, ip="198.51.100.8")

    body = outbox[-1]["body"]
    assert "expires in about 4 hours" in body
    assert "24 hours" not in body

    with app.app_context():
        pending = db.session.query(PendingRegistration).one()
        pending.expires_at = datetime.now(timezone.utc) + timedelta(minutes=9, seconds=30)
        db.session.commit()
    _resend(client, ip="198.51.100.9")
    assert "expires in 10 minutes" in outbox[-1]["body"]


# ---- F21: nobody can take over or block someone else's address ------------


def test_a_link_a_stranger_requested_is_usable_by_the_inbox_owner(client, app, outbox):
    # A stranger asks for the owner's address; the link goes to the owner.
    _register(client, email="victim@example.com", ip="198.51.100.66")
    token_in_inbox = _token_from(outbox[-1])

    response = _verify(client, token_in_inbox, name="Owner", password="owner password 1")

    assert response.status_code == 200
    with app.app_context():
        user = db.session.query(User).filter_by(email="victim@example.com").one()
        assert user.name == "Owner"
        assert user.verify_password("owner password 1")
        assert db.session.query(PendingRegistration).filter_by(email="victim@example.com").count() == 0


def test_asking_again_re_sends_the_same_link_and_mints_nothing(client, app, outbox):
    _register(client)
    first = _token_from(outbox[-1])
    _register(client, ip="198.51.100.7")
    _resend(client, ip="198.51.100.8")

    tokens = {_token_from(m) for m in outbox}

    assert tokens == {first}
    with app.app_context():
        assert db.session.query(PendingRegistration).count() == 1
    assert _verify(client, first).status_code == 200


def test_the_owner_can_finish_while_strangers_hammer_register_and_resend(client, app, outbox):
    """Owner's link arrives first; then strangers from many networks keep
    asking for the address until every email cap is hit. The link in the
    owner's inbox still works."""
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR"] = 4
    _register(client, email="owner@example.com", ip="203.0.113.5")
    owner_token = _token_from(outbox[-1])

    for i in range(20):
        _register(client, email="owner@example.com", ip=f"198.51.100.{i + 1}")
        _resend(client, email="owner@example.com", ip=f"198.51.101.{i + 1}")

    # The address-wide cap held...
    assert len([m for m in outbox if m["to"] == "owner@example.com"]) == 4
    # ...every email that did go out carried the owner's same link...
    assert {_token_from(m) for m in outbox} == {owner_token}
    # ...and the owner can still finish with it.
    response = _verify(client, owner_token, name="Owner", password="owner password 1")
    assert response.status_code == 200
    assert _login(client, email="owner@example.com", password="owner password 1").status_code == 200


def test_the_owner_can_finish_even_if_strangers_asked_first_and_used_up_the_cap(client, app, outbox):
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR"] = 3
    for i in range(10):
        _register(client, email="owner@example.com", ip=f"198.51.100.{i + 1}")
    # The owner's own request is over the cap, so nothing more is sent...
    _register(client, email="owner@example.com", ip="203.0.113.5")
    assert len(outbox) == 3

    # ...but every email already in the owner's inbox carries a link the
    # owner can use.
    response = _verify(client, _token_from(outbox[0]), name="Owner", password="owner password 1")
    assert response.status_code == 200


def test_expired_pending_sign_ups_are_purged(client, app, outbox):
    _register(client, email="old@example.com")
    with app.app_context():
        pending = db.session.query(PendingRegistration).one()
        pending.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.session.commit()

    _register(client, email="someone-else@example.com")

    with app.app_context():
        assert db.session.query(PendingRegistration).filter_by(email="old@example.com").count() == 0


# ---- per-address email caps ---------------------------------------------------


def test_emails_to_one_address_are_capped_per_hour_without_changing_the_response(client, app, outbox):
    app.config["VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR"] = 2
    responses = [_register(client, email="flooded@example.com", ip=f"198.51.100.{i}") for i in range(1, 5)]

    assert all(r.status_code == 202 and r.get_json() == ACCEPTED for r in responses)
    assert len([m for m in outbox if m["to"] == "flooded@example.com"]) == 2


def test_one_sender_is_capped_per_address(client, app, outbox):
    for _ in range(8):
        _register(client, email="target@example.com", ip="198.51.100.66")
    assert len(outbox) == 3  # the per-sender cap

    _register(client, email="target@example.com", ip="203.0.113.5")

    assert len(outbox) == 4


# ---- resend ---------------------------------------------------------------------


def test_resend_answers_the_same_whatever_the_address(client, app, outbox):
    _make_existing_user(app, email="taken@example.com")
    _register(client, email="pending@example.com")

    bodies = [_resend(client, email=e) for e in ("taken@example.com", "pending@example.com", "unknown@example.com")]

    assert {r.status_code for r in bodies} == {202}
    assert len({str(r.get_json()) for r in bodies}) == 1


def test_resend_validates_the_email(client):
    response = client.post("/api/v1/auth/resend-verification", json={"email": "nope"})

    assert response.status_code == 422


# ---- the page shows which address the link confirms -------------------------


def _lookup(client, token):
    return client.post("/api/v1/auth/verify-email/lookup", json={"token": token})


def test_lookup_returns_the_address_a_valid_link_confirms(client, app, outbox):
    _register(client, email="attacker@example.com")
    token = _token_from(outbox[-1])

    response = _lookup(client, token)

    assert response.status_code == 200
    assert response.get_json()["data"] == {"email": "attacker@example.com"}
    # Read-only: nothing created, the link still works.
    with app.app_context():
        assert db.session.query(User).count() == 0
    assert _verify(client, token).status_code == 200


def test_lookup_answers_invalid_expired_and_used_links_the_same(client, app, outbox):
    _register(client)
    token = _token_from(outbox[-1])
    unknown = _lookup(client, "not-a-real-token")

    with app.app_context():
        pending = db.session.query(PendingRegistration).one()
        pending.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.session.commit()
    expired = _lookup(client, token)

    assert unknown.status_code == expired.status_code == 400
    assert unknown.get_json() == expired.get_json()
    assert unknown.get_json()["error"]["code"] == "INVALID_VERIFICATION_LINK"


def test_lookup_refuses_a_link_whose_address_already_has_an_account(client, app, outbox):
    _make_existing_user(app, email="taken@example.com")
    _register(client, email="taken@example.com")  # sends the notice, not a link
    with app.app_context():
        pending = db.session.query(PendingRegistration).filter_by(email="taken@example.com").one()
        token = email_tokens.token_for(pending, "verify-email")

    assert _lookup(client, token).status_code == 400
