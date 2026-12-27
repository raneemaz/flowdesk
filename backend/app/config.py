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

from app.limits import MAX_REQUEST_BYTES
from app.observability import release_from_environment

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
        # F-13: largest request body (413 above it). The logo upload has
        # its own limit; see app.FlowDeskRequest.
        self.MAX_CONTENT_LENGTH = MAX_REQUEST_BYTES
        self.SECRET_KEY = os.environ.get("FLASK_SECRET_KEY")
        self.SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
        self.SQLALCHEMY_ENGINE_OPTIONS = _engine_options()

        # Server-side sessions (Redis), per Section 35 open decision #3.
        # redis.from_url() is lazy - it does not connect until first used,
        # so this is safe even when Redis isn't reachable yet.
        self.SESSION_TYPE = "redis"
        # F-18: bounded waits, so a Redis that stops answering fails
        # requests (and the readiness check) in seconds instead of
        # holding every worker thread indefinitely.
        _redis_timeout = float(os.environ.get("REDIS_SOCKET_TIMEOUT_SECONDS") or "5")
        self.SESSION_REDIS = redis.from_url(
            os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
            socket_connect_timeout=_redis_timeout,
            socket_timeout=_redis_timeout,
        )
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
        # #12: Anthropic Claude API, bounded AI_MAX_TOKENS +
        # AI_REQUEST_TIMEOUT_SECONDS per call
        # (app.ai.providers.complete_with_retries), plus the monthly
        # per-organization budget and deployment ceiling further down. ANTHROPIC_MODEL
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
        # Cloudflare Turnstile on register, login, resend-verification
        # and request-password-reset (app/auth/turnstile.py). Empty
        # secret = check disabled, allowed only outside production
        # (create_app refuses to start a production app without it). Set
        # it together with the frontend's VITE_TURNSTILE_SITE_KEY; create
        # this widget as "Invisible" / "Non-interactive" in Cloudflare.
        # TURNSTILE_HOSTNAMES is the comma-separated list of frontend
        # hostnames a token may come from.
        self.TURNSTILE_SECRET = os.environ.get("TURNSTILE_SECRET", "")
        self.TURNSTILE_HOSTNAMES = os.environ.get("TURNSTILE_HOSTNAMES", "")
        # A second, separate widget used only for the login challenge
        # below, created as "Managed" in Cloudflare (it can make the
        # visitor interact), so a challenge costs more than the base
        # check. Its tokens are redeemed only with this secret. Required
        # in production (and must differ from TURNSTILE_SECRET); set it
        # together with VITE_TURNSTILE_CHALLENGE_SITE_KEY. Outside
        # production an empty value falls back to the base widget.
        self.TURNSTILE_CHALLENGE_SECRET = os.environ.get("TURNSTILE_CHALLENGE_SECRET", "")

        # Login challenge (Section 35 open decision #3/#13, decided:
        # Turnstile + challenge). After LOGIN_CHALLENGE_THRESHOLD failed
        # logins for one normalised email within
        # LOGIN_CHALLENGE_WINDOW_SECONDS - counted across every IP -
        # each further login for that email needs a token from the
        # separate Managed challenge widget (action "login-challenge",
        # TURNSTILE_CHALLENGE_SECRET). Separately, once one client network
        # (IPv4 address / IPv6 /64) has that many failures for the email,
        # its next attempts must wait a growing delay after ITS previous
        # failure: LOGIN_BACKOFF_BASE_SECONDS doubled per failure above
        # the threshold, never more than LOGIN_BACKOFF_MAX_SECONDS (429
        # with Retry-After). The delay is per (email, network), so
        # failures from elsewhere never delay the owner. Never a lockout:
        # the right password plus a solved challenge always signs in. Only active while Turnstile
        # is configured (it is required in production).
        self.LOGIN_CHALLENGE_THRESHOLD = int(os.environ.get("LOGIN_CHALLENGE_THRESHOLD", "5"))
        self.LOGIN_CHALLENGE_WINDOW_SECONDS = int(os.environ.get("LOGIN_CHALLENGE_WINDOW_SECONDS", "900"))
        self.LOGIN_BACKOFF_BASE_SECONDS = int(os.environ.get("LOGIN_BACKOFF_BASE_SECONDS", "1"))
        self.LOGIN_BACKOFF_MAX_SECONDS = int(os.environ.get("LOGIN_BACKOFF_MAX_SECONDS", "30"))

        # Email verification (Section 35 open decision #2, decided:
        # required before use). Email-first: sign-up takes only the
        # address and emails a single-use link; the account (with the
        # name and password chosen then) is created when that link is
        # confirmed (app/auth/verification.py).
        # Production refuses to start with this off; the test suite turns
        # it off (TestingConfig) so the many tests that register-then-login
        # keep working, and the verification tests switch it on for their
        # own app.
        self.EMAIL_VERIFICATION_REQUIRED = os.environ.get("EMAIL_VERIFICATION_REQUIRED", "true").lower() == "true"
        self.EMAIL_VERIFICATION_TOKEN_HOURS = int(os.environ.get("EMAIL_VERIFICATION_TOKEN_HOURS", "24"))
        # Account emails to any one address per hour, counted separately
        # for sign-up/resend and for password reset: at most
        # ..._PER_IP_PER_HOUR from one client network (IPv4 address or
        # IPv6 /64) and ..._PER_HOUR from everyone together. Over a cap
        # the response is unchanged and nothing is sent. The caps never
        # lock the owner out: every email carries the same still-valid
        # link, and using a link isn't capped (app/auth/guards.py).
        self.VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR = int(
            os.environ.get("VERIFICATION_EMAILS_PER_ADDRESS_PER_HOUR", "10")
        )
        self.VERIFICATION_EMAILS_PER_ADDRESS_PER_IP_PER_HOUR = int(
            os.environ.get("VERIFICATION_EMAILS_PER_ADDRESS_PER_IP_PER_HOUR", "3")
        )

        # Wrong current passwords one session may submit to
        # POST /auth/change-password before that session is ended for
        # good (app/auth/guards.py).
        self.CHANGE_PASSWORD_MAX_WRONG_PER_SESSION = int(os.environ.get("CHANGE_PASSWORD_MAX_WRONG_PER_SESSION", "5"))

        # Password reset links (app/auth/password_reset.py): single use,
        # valid this many minutes.
        self.PASSWORD_RESET_TOKEN_MINUTES = int(os.environ.get("PASSWORD_RESET_TOKEN_MINUTES", "60"))

        # Number of reverse proxies in front of the app whose
        # X-Forwarded-For/-Proto headers are trusted (app/proxy.py).
        # 0 locally; 1 on Render; 2 with Cloudflare in front of Render.
        # It must equal the number of proxies that each append an entry
        # to X-Forwarded-For: too high trusts an entry the client wrote
        # (spoofable), too low makes every visitor look like the nearest
        # proxy (over-limiting, not spoofing). With TRUSTED_PROXY_SECRET
        # set, 1 is valid only when Cloudflare connects straight to the
        # app with no platform load balancer in between, so it is not
        # forced to 2; for the documented Cloudflare -> Render setup use 2.
        self.TRUSTED_PROXY_HOPS = int(os.environ.get("TRUSTED_PROXY_HOPS", "0"))
        # Shared secret a Cloudflare Transform Rule adds to every request
        # it forwards (header TRUSTED_PROXY_SECRET_HEADER). When set, a
        # request without it never reached the app through Cloudflare -
        # it hit the origin (e.g. the onrender.com hostname) directly -
        # and is refused, so nobody can pick their own client IP by
        # skipping Cloudflare. Required in production when
        # TRUSTED_PROXY_HOPS >= 2.
        self.TRUSTED_PROXY_SECRET = os.environ.get("TRUSTED_PROXY_SECRET", "")
        self.TRUSTED_PROXY_SECRET_HEADER = os.environ.get("TRUSTED_PROXY_SECRET_HEADER", "X-Origin-Verify")

        # Per-user caps on the metered AI endpoints (Flask-Limiter syntax),
        # so one account can't run up the Anthropic bill.
        self.AI_ASK_RATE_LIMIT = os.environ.get("AI_ASK_RATE_LIMIT", "20 per hour;100 per day")
        self.AI_REPORT_RATE_LIMIT = os.environ.get("AI_REPORT_RATE_LIMIT", "10 per hour;30 per day")

        # Organization logo upload (app/organizations/logo.py; security
        # report F4/F16). Logos are uploaded and stored once - invoice PDFs
        # never fetch a URL. PNG/JPEG only; re-encoded to fit
        # ORG_LOGO_STORED_MAX_SIDE px with all metadata stripped. Decoding
        # runs in a child process killed after ORG_LOGO_PROCESS_TIMEOUT_SECONDS
        # (422 LOGO_PROCESSING_TIMEOUT), on Linux limited to
        # ORG_LOGO_PROCESS_MEMORY_MB of address space.
        self.ORG_LOGO_MAX_BYTES = int(os.environ.get("ORG_LOGO_MAX_BYTES", str(1024 * 1024)))
        self.ORG_LOGO_MAX_PIXELS = int(os.environ.get("ORG_LOGO_MAX_PIXELS", "4000000"))
        self.ORG_LOGO_MAX_SIDE = int(os.environ.get("ORG_LOGO_MAX_SIDE", "4096"))
        self.ORG_LOGO_STORED_MAX_SIDE = int(os.environ.get("ORG_LOGO_STORED_MAX_SIDE", "800"))
        self.ORG_LOGO_UPLOAD_RATE_LIMIT = os.environ.get("ORG_LOGO_UPLOAD_RATE_LIMIT", "10 per hour")
        self.ORG_LOGO_PROCESS_TIMEOUT_SECONDS = float(os.environ.get("ORG_LOGO_PROCESS_TIMEOUT_SECONDS", "10"))
        self.ORG_LOGO_PROCESS_MEMORY_MB = int(os.environ.get("ORG_LOGO_PROCESS_MEMORY_MB", "1024"))

        # Invoice PDF rendering bounds (app/invoices/pdf.py; security
        # report F16). Over either size limit -> 422 INVOICE_PDF_TOO_LARGE
        # before rendering. Each render runs in a child process killed
        # after INVOICE_PDF_RENDER_TIMEOUT_SECONDS (422
        # INVOICE_PDF_RENDER_TIMEOUT); on Linux it is also limited to
        # INVOICE_PDF_RENDER_MEMORY_MB of address space. The rate limit is
        # per user (Flask-Limiter syntax). Each user and each organization
        # may spend INVOICE_PDF_RENDER_BUDGET_SECONDS of heavy work per
        # INVOICE_PDF_RENDER_BUDGET_WINDOW_SECONDS (429
        # PDF_RENDER_BUDGET_EXCEEDED / LOGO_PROCESSING_BUDGET_EXCEEDED) -
        # despite the name, this one budget covers PDF renders AND logo
        # processing (app/work_slots.py).
        self.INVOICE_PDF_MAX_LINE_ITEMS = int(os.environ.get("INVOICE_PDF_MAX_LINE_ITEMS", "250"))
        self.INVOICE_PDF_MAX_HTML_BYTES = int(os.environ.get("INVOICE_PDF_MAX_HTML_BYTES", str(512 * 1024)))
        self.INVOICE_PDF_RATE_LIMIT = os.environ.get("INVOICE_PDF_RATE_LIMIT", "10 per minute;100 per hour")
        self.INVOICE_PDF_RENDER_TIMEOUT_SECONDS = float(os.environ.get("INVOICE_PDF_RENDER_TIMEOUT_SECONDS", "20"))
        self.INVOICE_PDF_RENDER_MEMORY_MB = int(os.environ.get("INVOICE_PDF_RENDER_MEMORY_MB", "2048"))
        self.INVOICE_PDF_RENDER_BUDGET_SECONDS = float(os.environ.get("INVOICE_PDF_RENDER_BUDGET_SECONDS", "60"))
        self.INVOICE_PDF_RENDER_BUDGET_WINDOW_SECONDS = int(
            os.environ.get("INVOICE_PDF_RENDER_BUDGET_WINDOW_SECONDS", "600")
        )

        # Heavy-work admission (app/work_slots.py): at most
        # HEAVY_WORK_MAX_CONCURRENT PDF renders + logo decodes run at once
        # across every worker; keep it below gunicorn's worker count (2 in
        # backend/Dockerfile) so heavy work can never occupy every worker.
        # Plus one PDF per user and per organization at a time. Slots
        # expire after HEAVY_WORK_SLOT_SECONDS (raised to at least the
        # longest child timeout + 30 s) if a worker dies mid-job.
        self.HEAVY_WORK_MAX_CONCURRENT = int(os.environ.get("HEAVY_WORK_MAX_CONCURRENT", "1"))
        self.HEAVY_WORK_SLOT_SECONDS = int(os.environ.get("HEAVY_WORK_SLOT_SECONDS", "75"))

        # AI spending and capacity limits (Section 35 open decisions #11
        # and #12, decided by the product owner; app/ai/limits.py and the
        # "AI limits" section of docs/API.md). Per calendar month in UTC,
        # every call actually sent to Anthropic (each attempt, retry and
        # assistant tool round) costs one request plus its real token
        # usage (input + output), in every bucket it draws on: the asking
        # member's share, the organization, every organization created by
        # the same account together, and the whole deployment.
        self.AI_ORG_MONTHLY_REQUEST_BUDGET = int(os.environ.get("AI_ORG_MONTHLY_REQUEST_BUDGET", "500"))
        self.AI_ORG_MONTHLY_TOKEN_BUDGET = int(os.environ.get("AI_ORG_MONTHLY_TOKEN_BUDGET", "2000000"))
        # One member's interactive use is capped at this share of the
        # organization budget, so no member can lock the others out.
        self.AI_MEMBER_BUDGET_SHARE_PERCENT = float(os.environ.get("AI_MEMBER_BUDGET_SHARE_PERCENT", "20"))
        # Shared by all organizations one account created (default: twice
        # one organization's budget), so more organizations don't mean
        # more AI for the same account.
        self.AI_CREATOR_MONTHLY_REQUEST_BUDGET = int(
            os.environ.get("AI_CREATOR_MONTHLY_REQUEST_BUDGET", str(2 * self.AI_ORG_MONTHLY_REQUEST_BUDGET))
        )
        self.AI_CREATOR_MONTHLY_TOKEN_BUDGET = int(
            os.environ.get("AI_CREATOR_MONTHLY_TOKEN_BUDGET", str(2 * self.AI_ORG_MONTHLY_TOKEN_BUDGET))
        )
        # Deployment-wide safety net for the whole Anthropic bill.
        self.AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING = int(
            os.environ.get("AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING", "50000")
        )
        self.AI_DEPLOYMENT_MONTHLY_TOKEN_CEILING = int(
            os.environ.get("AI_DEPLOYMENT_MONTHLY_TOKEN_CEILING", "200000000")
        )
        # Headroom kept for the scheduled weekly report: interactive AI may
        # use only the rest of the organization/creator buckets and of the
        # deployment ceiling.
        self.AI_WEEKLY_REPORT_RESERVED_PERCENT = float(os.environ.get("AI_WEEKLY_REPORT_RESERVED_PERCENT", "10"))
        self.AI_DEPLOYMENT_SCHEDULED_RESERVED_PERCENT = float(
            os.environ.get("AI_DEPLOYMENT_SCHEDULED_RESERVED_PERCENT", "20")
        )
        # Interactive AI (assistant questions, on-demand reports) runs as
        # background jobs on the Celery worker, never in the gunicorn
        # request workers (app/ai_jobs). A queued or running job holds one
        # slot for its user and one for its organization; with one per
        # user, one member can hold at most one of the organization's.
        self.AI_MAX_IN_FLIGHT_PER_USER = int(os.environ.get("AI_MAX_IN_FLIGHT_PER_USER", "1"))
        self.AI_MAX_IN_FLIGHT_PER_ORGANIZATION = int(os.environ.get("AI_MAX_IN_FLIGHT_PER_ORGANIZATION", "3"))
        # One deadline for a whole job (every round, retry, read and tool
        # call); the Celery task is also hard-killed shortly after it.
        self.AI_JOB_DEADLINE_SECONDS = float(os.environ.get("AI_JOB_DEADLINE_SECONDS", "60"))
        # Each scheduled weekly report (one Celery task per organization)
        # gets its own deadline - snapshot queries and AI calls together.
        self.AI_SCHEDULED_REPORT_DEADLINE_SECONDS = float(
            os.environ.get("AI_SCHEDULED_REPORT_DEADLINE_SECONDS", "90")
        )
        # Tokens charged (no request unit) for the database work that
        # prepares AI input - a report's metrics snapshot, one assistant
        # tool call - so a job that does it and then fails isn't free.
        self.AI_PREPARATION_TOKEN_CHARGE = int(os.environ.get("AI_PREPARATION_TOKEN_CHARGE", "2000"))
        # A job still queued after this long fails without calling the AI.
        self.AI_JOB_MAX_QUEUE_SECONDS = float(os.environ.get("AI_JOB_MAX_QUEUE_SECONDS", "120"))
        # How long a finished job's result can be read.
        self.AI_JOB_RESULT_TTL_SECONDS = int(os.environ.get("AI_JOB_RESULT_TTL_SECONDS", "600"))
        # Polling the job-status endpoint, per account.
        self.AI_JOB_STATUS_RATE_LIMIT = os.environ.get("AI_JOB_STATUS_RATE_LIMIT", "120 per minute")
        # "celery" sends jobs to the worker. "inline" runs them inside the
        # request (tests only; ProductionConfig always uses "celery").
        self.AI_JOB_DISPATCH = os.environ.get("AI_JOB_DISPATCH", "celery")
        # Assistant: tool calls run per model turn (extras get an error
        # result) and total characters of tool results per question.
        self.AI_ASSISTANT_MAX_TOOL_USES_PER_ROUND = int(os.environ.get("AI_ASSISTANT_MAX_TOOL_USES_PER_ROUND", "4"))
        self.AI_ASSISTANT_MAX_TOOL_RESULT_CHARS = int(os.environ.get("AI_ASSISTANT_MAX_TOOL_RESULT_CHARS", "60000"))
        # Budget counters, slots and job records live in the same Redis as
        # sessions; replaced by fakeredis in tests.
        self.AI_LIMITS_REDIS = self.SESSION_REDIS

        # Organizations a user may create (product decision; counts
        # organizations the user created, not ones joined by invitation).
        self.MAX_ORGANIZATIONS_PER_USER = int(os.environ.get("MAX_ORGANIZATIONS_PER_USER", "5"))

        # Invitation email limits (Flask-Limiter syntax). Only invitations
        # actually created (201) are counted. Per inviter (the account,
        # across all its organizations), per organization (all its
        # members together), and per organization+recipient address - none
        # of them can be used up by anyone outside that organization, so
        # no one can block a recipient from another organization's invites.
        self.INVITATION_RATE_LIMIT_PER_INVITER = os.environ.get(
            "INVITATION_RATE_LIMIT_PER_INVITER", "20 per hour;50 per day"
        )
        self.INVITATION_RATE_LIMIT_PER_ORGANIZATION = os.environ.get(
            "INVITATION_RATE_LIMIT_PER_ORGANIZATION", "30 per hour;100 per day"
        )
        self.INVITATION_RATE_LIMIT_PER_RECIPIENT = os.environ.get("INVITATION_RATE_LIMIT_PER_RECIPIENT", "3 per day")

        # Swagger UI + /openapi.json: on outside production by default.
        self.ENABLE_API_DOCS = os.environ.get("ENABLE_API_DOCS", "true").lower() == "true"

        self.CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
        self.CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/0")
        # How long Redis waits before handing a job a worker took but never
        # acknowledged to another worker (app.ai_jobs.queues).
        self.CELERY_VISIBILITY_TIMEOUT_SECONDS = float(os.environ.get("CELERY_VISIBILITY_TIMEOUT_SECONDS") or "3600")

        # F-05 (app/observability.py): log format, and optional error
        # tracking - off unless SENTRY_DSN is set.
        self.LOG_FORMAT = (os.environ.get("LOG_FORMAT") or "text").lower()
        self.LOG_LEVEL = (os.environ.get("LOG_LEVEL") or "INFO").upper()
        self.SENTRY_DSN = os.environ.get("SENTRY_DSN", "")
        self.SENTRY_TRACES_SAMPLE_RATE = float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE") or "0")
        self.APP_RELEASE = release_from_environment()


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
        # A separate fake server per app, so AI budget counters and
        # in-flight slots never leak from one test into the next.
        self.AI_LIMITS_REDIS = fakeredis.FakeStrictRedis(server=fakeredis.FakeServer())
        # AI jobs run inside the POST request in tests (no worker); tests
        # that need a job to stay queued set this to "manual".
        self.AI_JOB_DISPATCH = "inline"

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
        self.TURNSTILE_CHALLENGE_SECRET = ""

        # Most tests register and then log straight in; the email
        # verification tests (tests/test_auth_email_verification.py) turn
        # it on for their own app (app.config is read per request). With
        # it off, a sign-up that includes a name and password creates the
        # account immediately (still answering with the same uniform 202). Deliberately not read
        # from the environment, so a local .env can't switch it on for
        # the whole suite. Never allowed off in production
        # (app/__init__.py).
        self.EMAIL_VERIFICATION_REQUIRED = False

        # Never report a test run's errors to a real Sentry project.
        self.SENTRY_DSN = ""


class ProductionConfig(Config):
    def __init__(self):
        super().__init__()
        self.DEBUG = False
        self.SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "true").lower() == "true"
        self.ENABLE_API_DOCS = os.environ.get("ENABLE_API_DOCS", "false").lower() == "true"
        # Never run AI work in the request workers in production (F11).
        self.AI_JOB_DISPATCH = "celery"
        # One JSON object per line, for the log platform to search (F-05).
        self.LOG_FORMAT = (os.environ.get("LOG_FORMAT") or "json").lower()


CONFIG_BY_NAME = {
    "development": DevelopmentConfig,
    "testing": TestingConfig,
    "production": ProductionConfig,
}
