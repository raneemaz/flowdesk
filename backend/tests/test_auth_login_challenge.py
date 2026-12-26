"""F22: per-account login challenge (Section 35 open decision #3/#13,
decided: Turnstile + challenge).

After LOGIN_CHALLENGE_THRESHOLD failed logins for one email - from any
number of IPs - every login for that email needs a token from the
separate (Managed) challenge widget, redeemed only with
TURNSTILE_CHALLENGE_SECRET, and must wait a short, capped delay after
the previous failure. It is never a lockout: the real owner with the
right password and a solved challenge always gets in.
"""

from datetime import datetime, timezone

import pytest

from app.auth import guards, turnstile
from app.extensions import db
from app.models import User

PASSWORD = "correct horse battery"
EMAIL = "challenge-owner@example.com"


@pytest.fixture(autouse=True)
def _setup(app, monkeypatch):
    app.config["TURNSTILE_SECRET"] = "server-secret"
    app.config["TURNSTILE_HOSTNAMES"] = "flowdesk.example.com"
    app.config["LOGIN_CHALLENGE_THRESHOLD"] = 5
    app.config["LOGIN_CHALLENGE_WINDOW_SECONDS"] = 900
    app.config["TURNSTILE_CHALLENGE_SECRET"] = "challenge-secret"
    # The backoff has its own tests below; off (0 s) for the rest.
    app.config["LOGIN_BACKOFF_BASE_SECONDS"] = 0
    app.config["LOGIN_BACKOFF_MAX_SECONDS"] = 30
    # fakeredis shares one in-process server between apps: start clean.
    app.config["SESSION_REDIS"].flushdb()

    # A token "ok-<action>" verifies for that action - but, like real
    # Turnstile, only with the secret of the widget that issued it: the
    # challenge widget issues "login-challenge" tokens, the base widget
    # everything else. Anything else fails.
    def fake_siteverify(secret, token, remote_ip):
        if token.startswith("ok-"):
            action = token[3:]
            widget_secret = "challenge-secret" if action == "login-challenge" else "server-secret"
            if secret == widget_secret:
                return {"success": True, "action": action, "hostname": "flowdesk.example.com"}
        return {"success": False}

    monkeypatch.setattr(turnstile, "_siteverify", fake_siteverify)

    with app.app_context():
        user = User(name="Owner", email=EMAIL, email_verified_at=datetime.now(timezone.utc))
        user.set_password(PASSWORD)
        db.session.add(user)
        db.session.commit()
    yield
    with app.app_context():
        db.session.query(User).delete()
        db.session.commit()


def _login(client, email=EMAIL, password=PASSWORD, token="ok-login", ip="203.0.113.1"):
    return client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password, "turnstile_token": token},
        environ_overrides={"REMOTE_ADDR": ip},
    )


def _fail_from_many_ips(client, email=EMAIL, times=5):
    for i in range(times):
        response = _login(client, email=email, password="wrong guess", ip=f"198.51.100.{i + 1}")
        # The first five are counted 401s; later ones are refused by the challenge.
        assert response.status_code == (401 if i < 5 else 403)


def test_failures_from_many_ips_put_the_account_into_challenge_mode(client):
    _fail_from_many_ips(client)

    response = _login(client, password="another guess", ip="192.0.2.77")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "LOGIN_CHALLENGE_REQUIRED"


def test_in_challenge_mode_guesses_get_no_answer_without_a_solved_challenge(client):
    _fail_from_many_ips(client)

    # Even the right password gets no verdict with an ordinary login token.
    response = _login(client, password=PASSWORD, token="ok-login")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "LOGIN_CHALLENGE_REQUIRED"
    assert "csrf_token" not in str(response.get_json())


def test_the_owner_with_the_right_password_and_a_solved_challenge_always_gets_in(client):
    _fail_from_many_ips(client, times=20)

    response = _login(client, password=PASSWORD, token="ok-login-challenge", ip="192.0.2.10")

    assert response.status_code == 200
    assert response.get_json()["data"]["csrf_token"]


def test_a_wrong_password_with_a_solved_challenge_is_still_just_a_wrong_password(client):
    _fail_from_many_ips(client)

    response = _login(client, password="wrong again", token="ok-login-challenge")

    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_a_failed_challenge_token_is_refused_with_the_challenge_code(client):
    _fail_from_many_ips(client)

    response = _login(client, token="garbage")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "LOGIN_CHALLENGE_REQUIRED"


def test_below_the_threshold_an_ordinary_token_still_works(client):
    _fail_from_many_ips(client, times=4)

    assert _login(client).status_code == 200


def test_unknown_emails_behave_exactly_like_known_ones(client):
    """No account enumeration through the challenge."""
    _fail_from_many_ips(client, email="nobody-here@example.com")

    response = _login(client, email="nobody-here@example.com", password="x")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "LOGIN_CHALLENGE_REQUIRED"


def test_the_count_is_per_normalised_email(client):
    for i in range(5):
        _login(client, email="CHALLENGE-OWNER@Example.COM", password="wrong", ip=f"198.51.100.{i + 1}")

    assert _login(client, email=EMAIL).get_json()["error"]["code"] == "LOGIN_CHALLENGE_REQUIRED"
    # Another account is unaffected.
    other = _login(client, email="someone-else@example.com", password="wrong")
    assert other.get_json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_a_successful_login_does_not_reset_the_count(client):
    _fail_from_many_ips(client)
    assert _login(client, token="ok-login-challenge").status_code == 200

    assert _login(client, token="ok-login").get_json()["error"]["code"] == "LOGIN_CHALLENGE_REQUIRED"


def test_counter_keys_are_short_lived_and_do_not_contain_the_email(client, app):
    _fail_from_many_ips(client, times=1)

    redis_client = app.config["SESSION_REDIS"]
    assert len(redis_client.keys("flowdesk:login-fail:*")) == 1  # per email (challenge)
    assert len(redis_client.keys("flowdesk:login-fail-net:*")) == 1  # per email + network (backoff)
    assert len(redis_client.keys("flowdesk:login-last-fail:*")) == 1
    keys = [k.decode() for k in redis_client.keys("flowdesk:login-*")]
    assert len(keys) == 3
    for key in keys:
        assert EMAIL not in key
        assert "203.0.113" not in key and "198.51.100" not in key
        assert 0 < redis_client.ttl(key) <= app.config["LOGIN_CHALLENGE_WINDOW_SECONDS"]


def test_requests_that_fail_the_bot_check_or_validation_are_not_counted(client, app):
    for _ in range(10):
        _login(client, password="wrong", token="garbage")  # fails Turnstile
    for _ in range(10):
        client.post("/api/v1/auth/login", json={"email": "not-an-email", "password": "x", "turnstile_token": "ok-login"})

    assert app.config["SESSION_REDIS"].keys("flowdesk:login-*") == []
    assert _login(client).status_code == 200


def test_without_turnstile_there_is_no_challenge_and_no_lockout(client, app):
    app.config["TURNSTILE_SECRET"] = ""
    for _ in range(20):
        client.post("/api/v1/auth/login", json={"email": EMAIL, "password": "wrong"})

    response = client.post("/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 200
    assert app.config["SESSION_REDIS"].keys("flowdesk:login-*") == []


# ---- the challenge widget is a separate, stronger widget -----------------


def test_challenge_tokens_are_redeemed_only_with_the_challenge_secret(client, app, monkeypatch):
    seen = []
    real = turnstile._siteverify

    def recording(secret, token, remote_ip):
        seen.append(secret)
        return real(secret, token, remote_ip)

    monkeypatch.setattr(turnstile, "_siteverify", recording)
    _fail_from_many_ips(client)
    seen.clear()

    assert _login(client, token="ok-login-challenge").status_code == 200
    assert seen == ["challenge-secret"]


def test_a_base_widget_token_never_passes_the_challenge(client, app, monkeypatch):
    """Even a base-widget token that claims the challenge action fails:
    it is redeemed with the challenge widget's secret."""

    def base_widget_only(secret, token, remote_ip):
        if secret == "server-secret":
            return {"success": True, "action": "login-challenge", "hostname": "flowdesk.example.com"}
        return {"success": False}

    _fail_from_many_ips(client)
    monkeypatch.setattr(turnstile, "_siteverify", base_widget_only)

    response = _login(client, token="base-widget-token")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "LOGIN_CHALLENGE_REQUIRED"


def test_production_never_falls_back_to_the_base_secret(client, app):
    app.config["TURNSTILE_CHALLENGE_SECRET"] = ""
    app.config["ENV_NAME"] = "production"
    _fail_from_many_ips(client)

    response = _login(client, token="ok-login-challenge")

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "LOGIN_CHALLENGE_REQUIRED"


# ---- per-(email, network) backoff: a capped delay, never a lockout -------


class _Clock:
    def __init__(self, start=1_000_000.0):
        self.now = start

    def time(self):
        return self.now


@pytest.fixture
def clock(app, monkeypatch):
    app.config["LOGIN_BACKOFF_BASE_SECONDS"] = 1
    fake = _Clock()
    monkeypatch.setattr(guards.time, "time", fake.time)
    return fake


ATTACKER_IP = "198.51.100.66"
OWNER_IP = "192.0.2.10"


def test_below_the_threshold_there_is_no_delay(client, clock):
    for _ in range(4):
        assert _login(client, password="wrong", ip=ATTACKER_IP).status_code == 401

    assert _login(client, ip=ATTACKER_IP).status_code == 200


def test_above_the_threshold_each_attempt_from_that_network_must_wait(client, clock):
    for _ in range(5):
        _login(client, password="wrong", ip=ATTACKER_IP)

    too_soon = _login(client, token="ok-login-challenge", ip=ATTACKER_IP)

    assert too_soon.status_code == 429
    assert too_soon.get_json()["error"]["code"] == "LOGIN_TOO_SOON"
    assert too_soon.headers["Retry-After"] == "1"

    clock.now += 1
    assert _login(client, token="ok-login-challenge", ip=ATTACKER_IP).status_code == 200


def test_failures_from_one_network_never_delay_another_network(client, clock):
    """The lockout the backoff must not allow: someone keeps failing for
    the owner's email from network A; the owner on network B is never
    told to wait (they only need to solve the per-email challenge)."""
    for _ in range(5):  # puts the email into challenge mode
        _login(client, password="wrong", ip=ATTACKER_IP)
    clock.now += 1
    for _ in range(30):
        _login(client, password="wrong", token="ok-login-challenge", ip=ATTACKER_IP)
        # The owner logs in right after each of the attacker's failures.
        owner = _login(client, token="ok-login-challenge", ip=OWNER_IP)
        assert owner.status_code == 200  # never 429 LOGIN_TOO_SOON
        clock.now += 30


def test_the_backoff_is_per_ipv6_64_network(client, clock):
    for i in range(5):
        _login(client, password="wrong", ip=f"2001:db8:1:2::{i + 1}")

    # Another address in the same /64 is the same network...
    same_net = _login(client, token="ok-login-challenge", ip="2001:db8:1:2::ff")
    assert same_net.status_code == 429
    # ...a different /64 is not.
    assert _login(client, token="ok-login-challenge", ip="2001:db8:1:3::1").status_code == 200


def test_the_delay_doubles_but_never_exceeds_the_cap(client, app, clock):
    for _ in range(5):
        _login(client, password="wrong", ip=ATTACKER_IP)
    waits = []
    for _ in range(10):
        response = _login(client, password="wrong", token="ok-login-challenge", ip=ATTACKER_IP)
        if response.status_code == 429:
            wait = int(response.headers["Retry-After"])
            waits.append(wait)
            clock.now += wait
            response = _login(client, password="wrong", token="ok-login-challenge", ip=ATTACKER_IP)
        assert response.status_code == 401

    assert waits[:5] == [1, 2, 4, 8, 16]
    assert max(waits) == app.config["LOGIN_BACKOFF_MAX_SECONDS"] == 30


def test_a_too_soon_attempt_is_not_counted_and_never_checks_the_password(client, app, clock, monkeypatch):
    for _ in range(5):
        _login(client, password="wrong", ip=ATTACKER_IP)
    with app.test_request_context():
        fail_key = guards._login_fail_key(EMAIL)
    count_before = app.config["SESSION_REDIS"].get(fail_key)

    checked = []
    monkeypatch.setattr(guards, "record_failed_login", lambda email: checked.append(email))
    for _ in range(5):
        assert _login(client, password=PASSWORD, token="ok-login-challenge", ip=ATTACKER_IP).status_code == 429

    assert checked == []
    assert app.config["SESSION_REDIS"].get(fail_key) == count_before
