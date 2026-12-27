"""F10: a client that skips Cloudflare must not be able to choose its own
IP. With TRUSTED_PROXY_SECRET set, only requests carrying the secret
header (added by a Cloudflare Transform Rule) are served, and only they
get their X-Forwarded-For believed. IPv6 clients are rate-limited per
/64 so rotating addresses inside one allocation doesn't buy fresh limits.

Rate limiting is off for the suite by default, so tests that need it
build their own app after setting the environment.
"""

import pytest
from flask import request

from app import create_app
from app.extensions import db
from app.models import User
from app.proxy import validate_proxy_settings

SECRET = "s" * 48
HEADER = "X-Origin-Verify"


@pytest.fixture
def fresh_app(monkeypatch):
    apps = []

    def build(**env):
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        app = create_app("testing")
        apps.append(app)
        return app

    yield build
    for app in apps:
        with app.app_context():
            db.session.query(User).delete()
            db.session.commit()
            db.session.remove()
            db.engine.dispose()


def _with_ip_probe(app):
    seen = {}

    @app.route("/_ip")
    def _ip():
        seen["ip"] = request.remote_addr
        seen["secret_visible"] = "HTTP_X_ORIGIN_VERIFY" in request.environ or request.headers.get(HEADER) is not None
        return "ok"

    return seen


def test_requests_through_cloudflare_get_their_forwarded_ip(fresh_app):
    app = fresh_app(TRUSTED_PROXY_HOPS="2", TRUSTED_PROXY_SECRET=SECRET)
    seen = _with_ip_probe(app)

    response = app.test_client().get(
        "/_ip",
        headers={"X-Forwarded-For": "1.2.3.4, 198.51.100.7, 172.70.0.1", HEADER: SECRET},
        environ_overrides={"REMOTE_ADDR": "10.0.0.1"},
    )

    assert response.status_code == 200
    # Client-written "1.2.3.4" ignored; Cloudflare's entry for the visitor believed.
    assert seen["ip"] == "198.51.100.7"
    assert seen["secret_visible"] is False


def test_requests_that_skip_cloudflare_are_refused(fresh_app):
    app = fresh_app(TRUSTED_PROXY_HOPS="2", TRUSTED_PROXY_SECRET=SECRET)
    client = app.test_client()

    response = client.post(
        "/api/v1/auth/login",
        json={"email": "a@example.com", "password": "x"},
        headers={"X-Forwarded-For": "6.6.6.6, 7.7.7.7"},
        environ_overrides={"REMOTE_ADDR": "10.0.0.1"},
    )

    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "ORIGIN_NOT_ALLOWED"


def test_a_wrong_secret_is_refused(fresh_app):
    app = fresh_app(TRUSTED_PROXY_HOPS="2", TRUSTED_PROXY_SECRET=SECRET)

    response = app.test_client().get("/api/v1/auth/me", headers={HEADER: "s" * 47 + "x"})

    assert response.status_code == 403


def test_the_health_check_is_served_without_the_secret(fresh_app):
    app = fresh_app(TRUSTED_PROXY_HOPS="2", TRUSTED_PROXY_SECRET=SECRET)

    assert app.test_client().get("/api/v1/health").status_code == 200


def test_the_readiness_check_is_served_without_the_secret(fresh_app):
    app = fresh_app(TRUSTED_PROXY_HOPS="2", TRUSTED_PROXY_SECRET=SECRET)

    assert app.test_client().get("/api/v1/health/ready").status_code == 200


def test_spoofed_forwarded_for_cannot_dodge_the_login_limit_through_cloudflare(fresh_app):
    app = fresh_app(TRUSTED_PROXY_HOPS="2", TRUSTED_PROXY_SECRET=SECRET, RATELIMIT_ENABLED="true")
    client = app.test_client()

    def attempt(fake):
        # Cloudflare appends the real visitor (203.0.113.9) after whatever the client wrote.
        return client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "wrong"},
            headers={"X-Forwarded-For": f"{fake}, 203.0.113.9, 172.70.0.1", HEADER: SECRET},
            environ_overrides={"REMOTE_ADDR": "10.0.0.1"},
        )

    for i in range(10):
        assert attempt(f"192.0.2.{i}").status_code == 401
    assert attempt("192.0.2.200").status_code == 429


def test_ipv6_clients_share_a_limit_per_64(fresh_app):
    app = fresh_app(RATELIMIT_ENABLED="true", TRUSTED_PROXY_HOPS="0", TRUSTED_PROXY_SECRET="")
    client = app.test_client()

    def attempt(ip):
        return client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": "wrong"},
            environ_overrides={"REMOTE_ADDR": ip},
        )

    for i in range(10):
        assert attempt(f"2001:db8:aa:bb::{i + 1:x}").status_code == 401
    # Same /64, new address: still throttled.
    assert attempt("2001:db8:aa:bb:ffff:ffff:ffff:ffff").status_code == 429
    # A different /64 is a different client.
    assert attempt("2001:db8:aa:cc::1").status_code == 401


@pytest.mark.parametrize(
    ("config_name", "hops", "secret", "ok"),
    [
        ("development", 0, "", True),
        ("development", 2, "", True),
        ("testing", 0, SECRET, False),  # secret without a proxy in front
        ("production", 1, "", True),  # Render alone
        ("production", 2, "", False),  # Cloudflare + Render with no origin lock
        ("production", 2, "short", False),
        ("production", 2, SECRET, True),
        ("production", -1, "", False),
    ],
)
def test_validate_proxy_settings(config_name, hops, secret, ok):
    if ok:
        validate_proxy_settings(config_name, hops, secret)
    else:
        with pytest.raises(RuntimeError):
            validate_proxy_settings(config_name, hops, secret)
