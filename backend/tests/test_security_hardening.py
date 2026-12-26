"""Security hardening from the 2026-11-28 review:

1. Real client IP behind a proxy (TRUSTED_PROXY_HOPS / ProxyFix), so rate
   limits are per visitor, not one bucket shared by everyone.
2. Per-account rate limits on the metered AI endpoints.
3. Changing a password signs out every other session.
4. Security headers on API responses.
5. API docs hidden in production unless explicitly enabled.

Rate limiting is off for the suite by default, so tests that need it build
their own app after setting the environment (see test_auth_rate_limiting.py).
"""
import pytest
from flask import request

from app import create_app
from app.auth.turnstile import _client_ip
from app.config import ProductionConfig
from app.extensions import db
from app.models import Membership, Organization, User

PASSWORD = "correct horse battery"


def _clean(app):
    with app.app_context():
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def fresh_app(monkeypatch):
    """create_app("testing") built after the test has set its env vars."""
    apps = []

    def build(**env):
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        app = create_app("testing")
        apps.append(app)
        return app

    yield build
    for app in apps:
        _clean(app)


def _register_and_login(client, email, **kwargs):
    client.post("/api/v1/auth/register", json={"name": "Test User", "email": email, "password": PASSWORD}, **kwargs)
    response = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}, **kwargs)
    return response.get_json()["data"]["csrf_token"]


# ---- 1. Real client IP behind a proxy -------------------------------------


def _failed_login(client, forwarded_for):
    return client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "wrong password"},
        headers={"X-Forwarded-For": forwarded_for},
        environ_overrides={"REMOTE_ADDR": "10.0.0.1"},  # the proxy
    )


def test_behind_a_trusted_proxy_each_visitor_gets_their_own_login_limit(fresh_app):
    client = fresh_app(RATELIMIT_ENABLED="true", TRUSTED_PROXY_HOPS="1").test_client()

    for _ in range(10):
        assert _failed_login(client, "198.51.100.7").status_code == 401
    assert _failed_login(client, "198.51.100.7").status_code == 429

    # Same proxy, different visitor: not locked out by someone else.
    assert _failed_login(client, "198.51.100.8").status_code == 401


def test_without_trusted_proxies_a_forged_forwarded_for_header_is_ignored(fresh_app):
    client = fresh_app(RATELIMIT_ENABLED="true", TRUSTED_PROXY_HOPS="0").test_client()

    for i in range(10):
        _failed_login(client, f"198.51.100.{i}")
    # Rotating the header doesn't buy a fresh limit: the real address is used.
    assert _failed_login(client, "198.51.100.99").status_code == 429


def test_only_the_trusted_hop_count_is_believed(fresh_app):
    app = fresh_app(TRUSTED_PROXY_HOPS="1")
    client = app.test_client()
    seen = {}

    @app.route("/_ip")
    def _ip():
        seen["ip"] = request.remote_addr
        seen["turnstile_ip"] = _client_ip()
        return "ok"

    # A client prepends a fake address; the one trusted proxy appends the real one.
    client.get(
        "/_ip", headers={"X-Forwarded-For": "1.2.3.4, 198.51.100.7"}, environ_overrides={"REMOTE_ADDR": "10.0.0.1"}
    )
    assert seen == {"ip": "198.51.100.7", "turnstile_ip": "198.51.100.7"}


# ---- 2. Per-account AI limits --------------------------------------------


def _ask(client, org_id, csrf_token):
    return client.post(
        f"/api/v1/organizations/{org_id}/ai-assistant/ask",
        json={"question": "how many tasks are there?"},
        headers={"X-CSRF-Token": csrf_token},
    )


def test_ai_assistant_is_capped_per_account(fresh_app):
    app = fresh_app(RATELIMIT_ENABLED="true", AI_ASK_RATE_LIMIT="2 per hour")
    alice, bob = app.test_client(), app.test_client()

    alice_csrf = _register_and_login(alice, "alice-ai-cap@example.com", environ_overrides={"REMOTE_ADDR": "203.0.113.1"})
    org = alice.post("/api/v1/organizations", json={"name": "Alice Co"}, headers={"X-CSRF-Token": alice_csrf}).get_json()["data"]

    # Each accepted question is queued as an AI job (202; with no API key
    # in tests the job itself then fails cleanly) - and still counts.
    assert _ask(alice, org["id"], alice_csrf).status_code == 202
    assert _ask(alice, org["id"], alice_csrf).status_code == 202
    throttled = _ask(alice, org["id"], alice_csrf)
    assert throttled.status_code == 429
    assert throttled.get_json()["error"]["code"] == "TOO_MANY_REQUESTS"

    # Another account (same office IP) has its own allowance.
    bob_csrf = _register_and_login(bob, "bob-ai-cap@example.com", environ_overrides={"REMOTE_ADDR": "203.0.113.2"})
    bob_org = bob.post("/api/v1/organizations", json={"name": "Bob Co"}, headers={"X-CSRF-Token": bob_csrf}).get_json()["data"]
    assert _ask(bob, bob_org["id"], bob_csrf).status_code == 202


def test_ai_limit_is_not_spent_by_callers_who_fail_the_permission_check(fresh_app):
    app = fresh_app(RATELIMIT_ENABLED="true", AI_ASK_RATE_LIMIT="1 per hour")
    owner, outsider = app.test_client(), app.test_client()
    owner_csrf = _register_and_login(owner, "owner-ai-gate@example.com", environ_overrides={"REMOTE_ADDR": "203.0.113.3"})
    org = owner.post("/api/v1/organizations", json={"name": "Gate Co"}, headers={"X-CSRF-Token": owner_csrf}).get_json()["data"]
    outsider_csrf = _register_and_login(outsider, "outsider-ai-gate@example.com", environ_overrides={"REMOTE_ADDR": "203.0.113.4"})

    for _ in range(3):
        assert _ask(outsider, org["id"], outsider_csrf).status_code == 404
    assert _ask(owner, org["id"], owner_csrf).status_code == 202


# ---- 3. Password change signs out other sessions -------------------------


def test_changing_the_password_signs_out_other_sessions_but_keeps_this_one(client, app):
    laptop, phone = client, app.test_client()
    laptop_csrf = _register_and_login(laptop, "two-devices@example.com")
    phone.post("/api/v1/auth/login", json={"email": "two-devices@example.com", "password": PASSWORD})
    assert phone.get("/api/v1/auth/me").status_code == 200

    response = laptop.post(
        "/api/v1/auth/change-password",
        json={"current_password": PASSWORD, "new_password": "a brand new passphrase"},
        headers={"X-CSRF-Token": laptop_csrf},
    )
    assert response.status_code == 200

    assert laptop.get("/api/v1/auth/me").status_code == 200
    assert phone.get("/api/v1/auth/me").status_code == 401
    # And the dead session stays dead even after a retry.
    assert phone.get("/api/v1/auth/me").status_code == 401
    _clean_users(app)


def test_a_session_without_a_password_fingerprint_is_rejected(client, app):
    _register_and_login(client, "old-session@example.com")
    with client.session_transaction() as sess:
        sess.pop("pw_fp")
    assert client.get("/api/v1/auth/me").status_code == 401
    _clean_users(app)


def _clean_users(app):
    with app.app_context():
        db.session.query(User).delete()
        db.session.commit()


# ---- 4. Security headers -------------------------------------------------


def test_api_responses_carry_security_headers(client):
    response = client.get("/api/v1/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Content-Security-Policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert response.headers["Cache-Control"] == "no-store"
    assert "Strict-Transport-Security" not in response.headers  # plain HTTP


def test_hsts_is_sent_over_https(client):
    response = client.get("/api/v1/health", base_url="https://localhost")
    assert response.headers["Strict-Transport-Security"] == "max-age=63072000; includeSubDomains"


# ---- 5. API docs ---------------------------------------------------------


def test_api_docs_can_be_switched_off(fresh_app):
    client = fresh_app(ENABLE_API_DOCS="false").test_client()
    assert client.get("/api/v1/openapi.json").status_code == 404
    assert client.get("/api/v1/docs/").status_code == 404


def test_api_docs_are_off_by_default_in_production(monkeypatch):
    monkeypatch.delenv("ENABLE_API_DOCS", raising=False)
    assert ProductionConfig().ENABLE_API_DOCS is False
    monkeypatch.setenv("ENABLE_API_DOCS", "true")
    assert ProductionConfig().ENABLE_API_DOCS is True
