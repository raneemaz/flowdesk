"""Per-environment Flask configuration, selected by FLASK_ENV.

Config values are read inside __init__, not as class attributes, and
load_dotenv() runs before any of that - so .env is always picked up
regardless of import order, and tests that monkeypatch os.environ before
calling create_app() see their changes take effect.
"""
import os
from datetime import timedelta

import redis
from dotenv import load_dotenv

load_dotenv()

API_PREFIX = "/api/v1"


def _engine_options():
    return {
        "pool_pre_ping": True,
        "pool_size": int(os.environ.get("DB_POOL_SIZE", "5")),
        "max_overflow": int(os.environ.get("DB_MAX_OVERFLOW", "10")),
        "pool_recycle": 1800,
    }


class Config:
    JSON_SORT_KEYS = False
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    def __init__(self):
        self.DEBUG = False
        self.TESTING = False
        self.SECRET_KEY = os.environ.get("FLASK_SECRET_KEY")
        self.SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
        self.SQLALCHEMY_ENGINE_OPTIONS = _engine_options()

        # Server-side sessions (Redis), per Section 35 open decision #3.
        # redis.from_url() is lazy - it does not connect until first used,
        # so this is safe even when Redis isn't reachable yet.
        self.SESSION_TYPE = "redis"
        self.SESSION_REDIS = redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
        self.SESSION_PERMANENT = True
        self.PERMANENT_SESSION_LIFETIME = timedelta(days=int(os.environ.get("SESSION_LIFETIME_DAYS", "7")))
        # SESSION_USE_SIGNER is deliberately omitted: Flask-Session 0.8.0
        # deprecated it (no documented replacement yet, slated for
        # near-term removal). The session ID itself is already a long
        # cryptographically random value; HttpOnly/Secure/SameSite below
        # remain the primary cookie protections regardless.
        self.SESSION_KEY_PREFIX = "flowdesk:session:"
        self.SESSION_COOKIE_HTTPONLY = True
        self.SESSION_COOKIE_SAMESITE = os.environ.get("SESSION_COOKIE_SAMESITE", "Lax")
        # Default false for local (non-HTTPS) dev; ProductionConfig flips
        # the default to true per NFR-002 (all production traffic is HTTPS).
        self.SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"

        # Auth rate limiting (FD-064, Section 13's security checklist).
        # Shares the same Redis instance as sessions above rather than
        # Flask-Limiter's own in-memory default, which would reset on
        # every worker restart and not share counts across workers -
        # trivially bypassable in any real multi-process deployment.
        self.RATELIMIT_STORAGE_URI = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
        self.RATELIMIT_ENABLED = True

        # Invitation email delivery (FD-016), per Section 35 open
        # decision #4: SMTP rather than a vendor SDK, so dev and
        # production run the exact same code path (app/email/client.py)
        # - only these env vars change between them. SMTP_HOST empty is
        # the dev-only "log instead of send" fallback; ProductionConfig
        # requires it to be set (checked at startup in app/__init__.py).
        self.SMTP_HOST = os.environ.get("SMTP_HOST", "")
        self.SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
        self.SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "")
        self.SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
        self.SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "true").lower() == "true"
        self.EMAIL_FROM_ADDRESS = os.environ.get("EMAIL_FROM_ADDRESS", "no-reply@flowdesk.local")
        # Reuses FRONTEND_ORIGIN (already defined for CORS) to build the
        # link inside an invitation email, rather than adding a second,
        # near-duplicate "where's the frontend" env var. The frontend
        # route itself doesn't exist yet (FD-017+).
        self.FRONTEND_URL = os.environ.get("FRONTEND_ORIGIN", "http://localhost:5173")
        self.INVITATION_EXPIRY_DAYS = int(os.environ.get("INVITATION_EXPIRY_DAYS", "7"))

        # AI reporting service (FD-055), per Section 35 open decision
        # #12: Anthropic Claude API, no hard per-report budget cap
        # beyond a bounded AI_MAX_TOKENS + AI_REQUEST_TIMEOUT_SECONDS
        # (app.ai.providers.complete_with_retries). ANTHROPIC_MODEL
        # defaults to a cost-effective model since this will eventually
        # run on a recurring per-organization schedule (FD-059) -
        # override for a higher-quality model if desired. Nothing in the
        # running application calls app.ai.providers yet (FD-056/057
        # do), so - unlike SMTP_HOST below - there is deliberately no
        # startup requirement for ANTHROPIC_API_KEY in production.
        self.ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
        self.ANTHROPIC_MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")
        self.AI_REQUEST_TIMEOUT_SECONDS = float(os.environ.get("AI_REQUEST_TIMEOUT_SECONDS", "30"))
        self.AI_MAX_RETRIES = int(os.environ.get("AI_MAX_RETRIES", "2"))
        self.AI_MAX_TOKENS = int(os.environ.get("AI_MAX_TOKENS", "1024"))

        # Scheduled AI reports (FD-059), per Section 14 ("Weekly
        # business/AI summary: once per week, per organization, in the
        # org's own timezone") and Section 35 open decision #11,
        # resolved at the user's direction: Monday 06:00 in each
        # organization's own local time (app.ai_reports.tasks's own
        # _TARGET_WEEKDAY/_TARGET_HOUR constants), covering the
        # preceding Monday-Sunday week. These two URLs are only read by
        # app/celery_app.py's own create_app() call (a separate
        # process - `celery -A app.celery_app.celery_app worker`/`beat`
        # - never the Flask dev server/wsgi.py itself), so, like
        # ANTHROPIC_API_KEY, there is no startup requirement for them
        # here; Celery only actually connects when a worker/beat
        # process starts.
        # Cloudflare Turnstile on register/login (app/auth/turnstile.py).
        # Empty secret = check disabled; set it together with the
        # frontend's VITE_TURNSTILE_SITE_KEY. TURNSTILE_HOSTNAMES is the
        # comma-separated list of frontend hostnames a token may come from.
        self.TURNSTILE_SECRET = os.environ.get("TURNSTILE_SECRET", "")
        self.TURNSTILE_HOSTNAMES = os.environ.get("TURNSTILE_HOSTNAMES", "")

        # Number of reverse proxies in front of the app whose
        # X-Forwarded-For/-Proto headers are trusted (app/__init__.py).
        # 0 locally; 1 on Render; 2 with Cloudflare in front of Render.
        self.TRUSTED_PROXY_HOPS = int(os.environ.get("TRUSTED_PROXY_HOPS", "0"))

        # Per-user caps on the metered AI endpoints (Flask-Limiter syntax),
        # so one account can't run up the Anthropic bill.
        self.AI_ASK_RATE_LIMIT = os.environ.get("AI_ASK_RATE_LIMIT", "20 per hour;100 per day")
        self.AI_REPORT_RATE_LIMIT = os.environ.get("AI_REPORT_RATE_LIMIT", "10 per hour;30 per day")

        # Swagger UI + /openapi.json: on outside production by default.
        self.ENABLE_API_DOCS = os.environ.get("ENABLE_API_DOCS", "true").lower() == "true"

        self.CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
        self.CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/0")


class DevelopmentConfig(Config):
    def __init__(self):
        super().__init__()
        self.DEBUG = True
        self.SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "dev-secret-key-not-for-production")


class TestingConfig(Config):
    def __init__(self):
        super().__init__()
        self.TESTING = True
        self.SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "test-secret-key-not-for-production")
        self.SQLALCHEMY_DATABASE_URI = os.environ.get("TEST_DATABASE_URL", os.environ.get("DATABASE_URL"))

        # No Redis in this dev environment (same gap as Docker in FD-006) -
        # fakeredis stands in so tests still exercise the real Flask-Session
        # Redis code path. Dev/production always use genuine Redis above.
        # fakeredis is dev/test-only (requirements-dev.txt); importing it
        # lazily here keeps it off the production dependency list.
        import fakeredis

        self.SESSION_REDIS = fakeredis.FakeStrictRedis()

        # Same "no real Redis in this dev environment" gap applies to
        # the rate limiter's storage - but unlike sessions, the limiter
        # is simply OFF for the whole suite by default (every other
        # test that hits /auth/login or /auth/register repeatedly would
        # otherwise start getting 429s it isn't testing for). The one
        # or two tests that specifically assert on rate-limiting behavior
        # flip `app.config["RATELIMIT_ENABLED"] = True` on their own,
        # already-isolated fresh app - Flask-Limiter checks this config
        # value per-request, not just at init time, so that works.
        # `memory://` (not fakeredis) is Flask-Limiter's own built-in
        # in-process backend - no Redis client object involved, perfect
        # for one isolated test's own fresh counters. Flask-Limiter
        # reads RATELIMIT_ENABLED once, at `limiter.init_app(app)`
        # inside create_app() - skipping its own storage/hook setup
        # entirely when disabled - so a test that wants it on must set
        # this env var (os.environ, via monkeypatch) BEFORE calling
        # create_app("testing") itself; flipping app.config afterward
        # has no effect (tests/test_auth_rate_limiting.py).
        self.RATELIMIT_ENABLED = os.environ.get("RATELIMIT_ENABLED", "false").lower() == "true"
        self.RATELIMIT_STORAGE_URI = "memory://"

        # Force the dev-log fallback regardless of a real SMTP_HOST in
        # .env (set for local development use) - tests must never
        # attempt a real network send. app.email.client.send_email logs
        # instead of connecting when SMTP_HOST is empty.
        self.SMTP_HOST = ""

        # Bot check off for the suite (tests that cover it switch it on
        # for their own app); never reach Cloudflare from a test run.
        self.TURNSTILE_SECRET = ""
        self.TURNSTILE_HOSTNAMES = ""


class ProductionConfig(Config):
    def __init__(self):
        super().__init__()
        self.DEBUG = False
        self.SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "true").lower() == "true"
        self.ENABLE_API_DOCS = os.environ.get("ENABLE_API_DOCS", "false").lower() == "true"


CONFIG_BY_NAME = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
