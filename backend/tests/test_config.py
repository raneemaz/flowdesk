import pytest

from app import create_app


def test_unknown_env_name_is_rejected():
    with pytest.raises(ValueError):
        create_app("not-a-real-environment")


def test_production_requires_secret_key(monkeypatch):
    monkeypatch.delenv("FLASK_SECRET_KEY", raising=False)

    with pytest.raises(RuntimeError):
        create_app("production")


def test_production_requires_database_url(monkeypatch):
    monkeypatch.setenv("FLASK_SECRET_KEY", "a-real-production-secret")
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(RuntimeError):
        create_app("production")


def test_production_requires_smtp_host(monkeypatch):
    monkeypatch.setenv("FLASK_SECRET_KEY", "a-real-production-secret")
    monkeypatch.setenv("DATABASE_URL", "postgresql://example")
    monkeypatch.delenv("SMTP_HOST", raising=False)

    with pytest.raises(RuntimeError):
        create_app("production")


def test_production_requires_redis_url(monkeypatch):
    # FD-064: sessions/rate limiting are required for the app to
    # function at all (unlike ANTHROPIC_API_KEY, an optional feature
    # that fails gracefully per-request) - REDIS_URL silently
    # defaulting to localhost:6379 would otherwise fail confusingly at
    # first login rather than at startup.
    monkeypatch.setenv("FLASK_SECRET_KEY", "a-real-production-secret")
    monkeypatch.setenv("DATABASE_URL", "postgresql://example")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.delenv("REDIS_URL", raising=False)

    with pytest.raises(RuntimeError):
        create_app("production")


def test_production_requires_frontend_origin(monkeypatch):
    # FD-065: the dev default (localhost:5173) would otherwise silently
    # become production's own CORS allow-list.
    monkeypatch.setenv("FLASK_SECRET_KEY", "a-real-production-secret")
    monkeypatch.setenv("DATABASE_URL", "postgresql://example")
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("REDIS_URL", "redis://example:6379/0")
    monkeypatch.delenv("FRONTEND_ORIGIN", raising=False)

    with pytest.raises(RuntimeError):
        create_app("production")


def test_development_config_has_debug_enabled(monkeypatch):
    # The development config reads DATABASE_URL, which a local .env usually
    # provides but CI doesn't (it only sets TEST_DATABASE_URL). Building the
    # app never connects, so any well-formed URL will do.
    monkeypatch.setenv("DATABASE_URL", "postgresql://example")
    app = create_app("development")

    assert app.config["DEBUG"] is True


def test_testing_config_has_testing_enabled():
    app = create_app("testing")

    assert app.config["TESTING"] is True


def _production_env(monkeypatch, **overrides):
    env = {
        "FLASK_SECRET_KEY": "a-real-production-secret",
        "DATABASE_URL": "postgresql://example",
        "SMTP_HOST": "smtp.example.com",
        "REDIS_URL": "redis://example:6379/0",
        "FRONTEND_ORIGIN": "https://app.example.com",
        "TURNSTILE_SECRET": "turnstile-secret",
        "TURNSTILE_HOSTNAMES": "app.example.com",
        "TURNSTILE_CHALLENGE_SECRET": "turnstile-challenge-secret",
        "EMAIL_VERIFICATION_REQUIRED": "true",
        "TRUSTED_PROXY_HOPS": "1",
        "TRUSTED_PROXY_SECRET": "",
    }
    env.update(overrides)
    for key, value in env.items():
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)


def test_production_starts_with_every_required_setting(monkeypatch):
    _production_env(monkeypatch)

    app = create_app("production")

    assert app.config["EMAIL_VERIFICATION_REQUIRED"] is True


def test_production_requires_turnstile(monkeypatch):
    # Section 35 open decision #3/#13: Turnstile on sign-up and login.
    _production_env(monkeypatch, TURNSTILE_SECRET=None)

    with pytest.raises(RuntimeError, match="TURNSTILE"):
        create_app("production")


def test_production_requires_turnstile_hostnames(monkeypatch):
    _production_env(monkeypatch, TURNSTILE_HOSTNAMES=None)

    with pytest.raises(RuntimeError, match="TURNSTILE"):
        create_app("production")


def test_production_requires_a_separate_challenge_widget(monkeypatch):
    # F22: the login challenge must cost more than the base check.
    _production_env(monkeypatch, TURNSTILE_CHALLENGE_SECRET=None)

    with pytest.raises(RuntimeError, match="TURNSTILE_CHALLENGE_SECRET"):
        create_app("production")


def test_production_refuses_a_challenge_secret_equal_to_the_base_secret(monkeypatch):
    _production_env(monkeypatch, TURNSTILE_CHALLENGE_SECRET="turnstile-secret")

    with pytest.raises(RuntimeError, match="TURNSTILE_CHALLENGE_SECRET"):
        create_app("production")


def test_production_refuses_to_turn_email_verification_off(monkeypatch):
    _production_env(monkeypatch, EMAIL_VERIFICATION_REQUIRED="false")

    with pytest.raises(RuntimeError, match="EMAIL_VERIFICATION_REQUIRED"):
        create_app("production")


def test_production_behind_cloudflare_requires_the_origin_secret(monkeypatch):
    # F10: with two trusted hops and no secret, a client calling the
    # origin directly could choose its own IP.
    _production_env(monkeypatch, TRUSTED_PROXY_HOPS="2")

    with pytest.raises(RuntimeError, match="TRUSTED_PROXY_SECRET"):
        create_app("production")


def test_production_refuses_a_short_origin_secret(monkeypatch):
    _production_env(monkeypatch, TRUSTED_PROXY_HOPS="2", TRUSTED_PROXY_SECRET="too-short")

    with pytest.raises(RuntimeError, match="TRUSTED_PROXY_SECRET"):
        create_app("production")


def test_production_behind_cloudflare_starts_with_a_long_origin_secret(monkeypatch):
    _production_env(monkeypatch, TRUSTED_PROXY_HOPS="2", TRUSTED_PROXY_SECRET="s" * 48)

    assert create_app("production").config["TRUSTED_PROXY_HOPS"] == 2


def test_production_warns_when_no_proxy_hops_are_trusted(monkeypatch, caplog):
    _production_env(monkeypatch, TRUSTED_PROXY_HOPS="0")
    with caplog.at_level("WARNING"):
        create_app("production")
    assert any("TRUSTED_PROXY_HOPS is 0" in r.getMessage() for r in caplog.records)


def test_production_does_not_warn_when_proxy_hops_are_set(monkeypatch, caplog):
    _production_env(monkeypatch)  # TRUSTED_PROXY_HOPS=1
    with caplog.at_level("WARNING"):
        create_app("production")
    assert not any("TRUSTED_PROXY_HOPS is 0" in r.getMessage() for r in caplog.records)


def test_an_origin_secret_without_trusted_hops_is_refused_everywhere(monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "0")
    monkeypatch.setenv("TRUSTED_PROXY_SECRET", "s" * 48)

    with pytest.raises(RuntimeError, match="TRUSTED_PROXY_HOPS"):
        create_app("testing")
