"""Flask application factory."""
import os

from flask import Flask, Request, request

from app.activity.routes import activity_bp
from app.auth.guards import clear_revoked_session
from app.ai_assistant.routes import ai_assistant_bp
from app.ai_jobs.routes import ai_jobs_bp
from app.ai_reports.routes import ai_reports_bp
from app.analytics.routes import analytics_bp
from app.auth.routes import auth_bp
from app.config import API_PREFIX, CONFIG_BY_NAME
from app.customer_requests.routes import customer_requests_bp
from app.customers.routes import customers_bp
from app.departments.routes import departments_bp
from app.docs.routes import build_swagger_ui_blueprint, docs_bp
from app.employees.routes import employees_bp
from app.errors import register_error_handlers
from app.extensions import cors, db, limiter, migrate, sess
from app.health.routes import health_bp
from app.invitations.routes import invitations_bp
from app.invoices.routes import invoices_bp
from app.notifications.routes import notifications_bp
from app.observability import configure_logging, init_error_tracking, init_request_ids
from app.organizations.logo import max_logo_bytes
from app.organizations.routes import MULTIPART_OVERHEAD_BYTES, organizations_bp
from app.payments.routes import payments_bp
from app.proxy import TrustedProxyMiddleware, validate_proxy_settings
from app.tasks.routes import tasks_bp

# Importing app.models registers every model's table on db.metadata, so
# Alembic autogenerate and db.create_all() both see them. Required even
# though nothing here references the names directly.
from app import models  # noqa: F401


class FlowDeskRequest(Request):
    """F-13: MAX_CONTENT_LENGTH (1 MB) applies to every route except the
    logo upload, whose own, larger limit is checked in its view."""

    @property
    def max_content_length(self) -> int | None:  # type: ignore[override]
        if self.endpoint == "organizations.post_organization_logo":
            return max_logo_bytes() + MULTIPART_OVERHEAD_BYTES
        return super().max_content_length


def create_app(config_name=None):
    config_name = config_name or os.environ.get("FLASK_ENV", "development")
    if config_name not in CONFIG_BY_NAME:
        raise ValueError(f"Unknown FLASK_ENV '{config_name}'. Expected one of: {', '.join(CONFIG_BY_NAME)}")

    app = Flask(__name__)
    app.request_class = FlowDeskRequest
    app.config.from_object(CONFIG_BY_NAME[config_name]())
    app.config["ENV_NAME"] = config_name

    # F-05: logging and error tracking first, so start-up problems
    # below are logged and reported too.
    configure_logging(app)
    init_error_tracking(app)

    if config_name == "production" and not app.config["SECRET_KEY"]:
        raise RuntimeError("FLASK_SECRET_KEY must be set in the environment for production.")
    if config_name == "production" and not app.config["SQLALCHEMY_DATABASE_URI"]:
        raise RuntimeError("DATABASE_URL must be set in the environment for production.")
    if config_name == "production" and not app.config["SMTP_HOST"]:
        raise RuntimeError("SMTP_HOST must be set in the environment for production (invitation emails).")
    # FD-064: unlike ANTHROPIC_API_KEY (an optional feature that fails
    # gracefully per-request when unset), sessions and rate limiting
    # are required for the app to function at all - REDIS_URL silently
    # defaulting to localhost:6379 (app/config.py) would otherwise fail
    # confusingly at first login/request in production rather than at
    # startup, the same "fail fast with a clear message" the three
    # checks above already give SECRET_KEY/DATABASE_URL/SMTP_HOST.
    if config_name == "production" and not os.environ.get("REDIS_URL"):
        raise RuntimeError("REDIS_URL must be set in the environment for production (sessions, rate limiting).")
    # FD-065: the dev default (localhost:5173) would otherwise silently
    # become production's own CORS allow-list, blocking the real
    # frontend origin entirely rather than failing at startup with a
    # clear message.
    if config_name == "production" and not os.environ.get("FRONTEND_ORIGIN"):
        raise RuntimeError("FRONTEND_ORIGIN must be set in the environment for production (CORS).")

    # Section 35 open decision #3/#13 (decided): Cloudflare Turnstile is
    # required in production for sign-up and login, and is what the
    # per-account login challenge (F22) is solved with.
    if config_name == "production" and not (app.config["TURNSTILE_SECRET"] and app.config["TURNSTILE_HOSTNAMES"]):
        raise RuntimeError(
            "TURNSTILE_SECRET and TURNSTILE_HOSTNAMES must be set in the environment for production "
            "(bot check on sign-up and login)."
        )
    # The per-account login challenge (F22) must cost more than the base
    # check: a separate Managed widget with its own secret.
    if config_name == "production" and (
        not app.config["TURNSTILE_CHALLENGE_SECRET"]
        or app.config["TURNSTILE_CHALLENGE_SECRET"] == app.config["TURNSTILE_SECRET"]
    ):
        raise RuntimeError(
            "TURNSTILE_CHALLENGE_SECRET must be set for production, to the secret of a separate Managed "
            "Turnstile widget (not the same as TURNSTILE_SECRET)."
        )
    # Section 35 open decision #2 (decided): email verification is
    # required before an account can be used.
    if config_name == "production" and not app.config["EMAIL_VERIFICATION_REQUIRED"]:
        raise RuntimeError("EMAIL_VERIFICATION_REQUIRED cannot be turned off in production.")

    # Behind Render's (and optionally Cloudflare's) proxy, request.remote_addr
    # is the proxy, not the visitor - so every caller would share one rate-
    # limit bucket. Trust X-Forwarded-For/-Proto for exactly the number of
    # proxies in front of the app (TRUSTED_PROXY_HOPS), never more, and -
    # with Cloudflare in front - only on requests carrying the secret
    # header Cloudflare adds (app/proxy.py, F10).
    hops = app.config["TRUSTED_PROXY_HOPS"]
    proxy_secret = app.config["TRUSTED_PROXY_SECRET"]
    validate_proxy_settings(config_name, hops, proxy_secret)
    if config_name == "production" and hops == 0:
        app.logger.warning(
            "TRUSTED_PROXY_HOPS is 0 in production: if the app runs behind a proxy (Render, Cloudflare), "
            "every client will look like the proxy's address, so the per-IP rate limits and the login "
            "backoff collapse into one shared bucket for everyone. Set TRUSTED_PROXY_HOPS to the number "
            "of proxies in front of the app."
        )
    if hops or proxy_secret:
        app.wsgi_app = TrustedProxyMiddleware(
            app.wsgi_app, hops=hops, secret=proxy_secret, header_name=app.config["TRUSTED_PROXY_SECRET_HEADER"]
        )

    db.init_app(app)
    migrate.init_app(app, db)
    sess.init_app(app)
    # F24: before anything else on every request (health included),
    # empty a session that was ended for good, so a copy a late
    # in-flight request wrote back is deleted instead of re-saved.
    # F-05: before every other hook, so all their log lines carry it.
    init_request_ids(app)
    app.before_request(clear_revoked_session)
    limiter.init_app(app)
    cors.init_app(
        app,
        resources={f"{API_PREFIX}/*": {"origins": app.config["FRONTEND_URL"]}},
        supports_credentials=True,
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"],
        # Lets the frontend show the ID when something goes wrong (F-05).
        expose_headers=["X-Request-ID"],
        methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
    )

    register_error_handlers(app)
    register_blueprints(app)

    from app.demo.cli import register_cli

    register_cli(app)
    app.after_request(_security_headers)

    return app


def _security_headers(response):
    """Baseline browser protections for every API response. The API only
    ever returns JSON (and invoice PDFs/CSV exports as downloads), so it
    can deny framing and all content loading outright. The Swagger UI
    page (non-production only) is left alone - it needs its own scripts."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.path.startswith(API_PREFIX) and not request.path.startswith(f"{API_PREFIX}/docs"):
        response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        # Tenant data must never sit in a shared or browser cache.
        response.headers.setdefault("Cache-Control", "no-store")
    if request.is_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    return response


def register_blueprints(app):
    app.register_blueprint(auth_bp, url_prefix=API_PREFIX)
    app.register_blueprint(organizations_bp, url_prefix=API_PREFIX)
    app.register_blueprint(invitations_bp, url_prefix=API_PREFIX)
    app.register_blueprint(departments_bp, url_prefix=API_PREFIX)
    app.register_blueprint(employees_bp, url_prefix=API_PREFIX)
    app.register_blueprint(tasks_bp, url_prefix=API_PREFIX)
    app.register_blueprint(customers_bp, url_prefix=API_PREFIX)
    app.register_blueprint(customer_requests_bp, url_prefix=API_PREFIX)
    app.register_blueprint(invoices_bp, url_prefix=API_PREFIX)
    app.register_blueprint(payments_bp, url_prefix=API_PREFIX)
    app.register_blueprint(activity_bp, url_prefix=API_PREFIX)
    app.register_blueprint(analytics_bp, url_prefix=API_PREFIX)
    app.register_blueprint(ai_reports_bp, url_prefix=API_PREFIX)
    app.register_blueprint(ai_assistant_bp, url_prefix=API_PREFIX)
    app.register_blueprint(ai_jobs_bp, url_prefix=API_PREFIX)
    app.register_blueprint(notifications_bp, url_prefix=API_PREFIX)
    app.register_blueprint(health_bp, url_prefix=API_PREFIX)
    # The interactive docs map every endpoint - handy in development, but
    # nothing a production visitor needs. ENABLE_API_DOCS=true opts back in.
    if app.config["ENABLE_API_DOCS"]:
        app.register_blueprint(docs_bp, url_prefix=API_PREFIX)
        app.register_blueprint(build_swagger_ui_blueprint())
