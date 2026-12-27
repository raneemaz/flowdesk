"""F-18: /health/ready gates on PostgreSQL and Redis; /health stays a
liveness check."""

import redis
from sqlalchemy.exc import OperationalError

from app.extensions import db


class _DeadRedis:
    def ping(self):
        raise redis.exceptions.ConnectionError("Connection refused")


class _HungRedis:
    def ping(self):
        raise redis.exceptions.TimeoutError("Timeout reading from socket")


def test_ready_when_database_and_redis_answer(client):
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.get_json()["data"] == {"status": "ready", "checks": {"database": "ok", "redis": "ok"}}


def test_not_ready_when_redis_is_down(app, client):
    app.config["SESSION_REDIS"] = _DeadRedis()
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    error = response.get_json()["error"]
    assert error["code"] == "NOT_READY"
    assert error["details"] == {"database": "ok", "redis": "unavailable"}
    assert "redis" in error["message"]


def test_not_ready_when_redis_stops_answering(app, client):
    app.config["SESSION_REDIS"] = _HungRedis()
    assert client.get("/api/v1/health/ready").status_code == 503


def test_not_ready_when_the_database_is_down(app, client, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    monkeypatch.setattr(db.session, "execute", broken)
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.get_json()["error"]["details"] == {"database": "unavailable", "redis": "ok"}


def test_liveness_stays_200_when_redis_is_down(app, client):
    app.config["SESSION_REDIS"] = _DeadRedis()
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.get_json()["data"]["status"] == "ok"


def test_the_session_redis_client_has_bounded_waits(monkeypatch):
    from app.config import DevelopmentConfig

    monkeypatch.setenv("REDIS_SOCKET_TIMEOUT_SECONDS", "2")
    kwargs = DevelopmentConfig().SESSION_REDIS.connection_pool.connection_kwargs
    assert kwargs["socket_timeout"] == 2.0
    assert kwargs["socket_connect_timeout"] == 2.0
