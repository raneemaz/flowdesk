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
