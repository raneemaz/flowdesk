from flask import Blueprint, current_app, jsonify
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db

health_bp = Blueprint("health", __name__)


def _database_status() -> str:
    try:
        db.session.execute(text("SELECT 1"))
        return "ok"
    except SQLAlchemyError:
        db.session.rollback()
        return "unavailable"


def _redis_status() -> str:
    """Sessions, rate limits and AI limits all live in Redis; without it
    nobody can log in (F-18)."""
    try:
        current_app.config["SESSION_REDIS"].ping()
        return "ok"
    except (RedisError, OSError):
        return "unavailable"


@health_bp.route("/health", methods=["GET"])
def get_health():
    """Liveness check. Always 200 if the app process can respond; the
    'database' field reports connectivity without coupling liveness to it
    (the readiness probe below gates on it)."""
    body = {
        "success": True,
        "message": "FlowDesk API is healthy",
        "data": {"status": "ok", "database": _database_status()},
    }
    return jsonify(body), 200


@health_bp.route("/health/ready", methods=["GET"])
def get_readiness():
    """Readiness check (F-18): 200 only when PostgreSQL and Redis both
    answer, otherwise 503 naming the one that didn't, so a deploy or load
    balancer stops sending traffic to an instance that can't serve it."""
    checks = {"database": _database_status(), "redis": _redis_status()}
    if all(status == "ok" for status in checks.values()):
        body = {"success": True, "message": "FlowDesk API is ready", "data": {"status": "ready", "checks": checks}}
        return jsonify(body), 200
    failing = ", ".join(name for name, status in checks.items() if status != "ok")
    current_app.logger.warning("Readiness check failed: %s unavailable", failing)
    body = {
        "success": False,
        "error": {"code": "NOT_READY", "message": f"FlowDesk API is not ready: {failing} unavailable.", "details": checks},
    }
    return jsonify(body), 503
