"""F-05: request IDs, log format and optional error tracking.

Request IDs
    Every request gets an ID: the caller's `X-Request-ID` when it is a
    plain token of at most 128 characters (a proxy or the frontend may
    already have one), otherwise a new random one. It is echoed in the
    response's `X-Request-ID`, put on every log line written while the
    request runs, and passed to Celery with each job the request
    queues, so one ID follows a user's action from the browser through
    the API to the worker.

Log format
    `LOG_FORMAT=json` (the default in production) writes one JSON object
    per line, which log platforms (Render, Datadog, ...) can search by
    field; `text` (the default elsewhere) is the readable form.

Error tracking
    Off unless `SENTRY_DSN` is set. When on, events carry the request
    ID, the user's ID and the organization ID from the URL, and nothing
    else about the person: no cookies, request bodies, query strings,
    headers beyond a short allow-list, local variables or IP address,
    and email addresses are masked in messages and breadcrumbs.
"""

from __future__ import annotations

import contextvars
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone

from flask import g, has_request_context, request

REQUEST_ID_HEADER = "X-Request-ID"
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("flowdesk_request_id", default=None)

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
EMAIL_MASK = "[email]"


def get_request_id() -> str | None:
    return _request_id.get()


def bind_request_id(value: str | None) -> contextvars.Token:
    """Sets the ID for the current request or Celery task; returns the
    token to pass to `unbind_request_id` when it ends."""
    return _request_id.set(value)


def unbind_request_id(token: contextvars.Token) -> None:
    _request_id.reset(token)


def accept_request_id(value: str | None) -> str:
    """The caller's ID if it is a safe token, otherwise a new one. The
    check keeps log lines unforgeable (no spaces, quotes or newlines)."""
    if value and _VALID_REQUEST_ID.match(value):
        return value
    return uuid.uuid4().hex


def request_id_from_task(task_request) -> str:
    """The ID a Celery task should log with: the one its sender passed
    in the message headers, or one derived from the task's own ID (for
    jobs Beat starts, which have no request behind them)."""
    value = getattr(task_request, "request_id", None)
    if not value:
        headers = getattr(task_request, "headers", None) or {}
        value = headers.get("request_id")
    if value and _VALID_REQUEST_ID.match(str(value)):
        return str(value)
    task_id = getattr(task_request, "id", None)
    return f"task-{task_id}" if task_id else uuid.uuid4().hex


def mask_emails(text: str) -> str:
    return _EMAIL.sub(EMAIL_MASK, text) if text else text


# --- logging -----------------------------------------------------------

_record_factory_installed = False


def _install_record_factory() -> None:
    """Adds `request_id` to every log record, whichever handler (ours,
    gunicorn's, pytest's) ends up writing it. Installed once per
    process."""
    global _record_factory_installed
    if _record_factory_installed:
        return
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs):
        record = previous(*args, **kwargs)
        record.request_id = _request_id.get() or "-"
        return record

    logging.setLogRecordFactory(factory)
    _record_factory_installed = True


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


TEXT_LOG_FORMAT = "%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s"


class _FlowDeskHandler(logging.StreamHandler):
    """Marker class, so a second create_app() in one process replaces
    the handler instead of adding another."""


def configure_logging(app) -> None:
    _install_record_factory()
    if app.testing:
        # pytest captures logs itself; records still carry request_id.
        return
    handler = _FlowDeskHandler()
    if app.config["LOG_FORMAT"] == "json":
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(logging.Formatter(TEXT_LOG_FORMAT))
    root = logging.getLogger()
    for existing in [h for h in root.handlers if isinstance(h, _FlowDeskHandler)]:
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(app.config["LOG_LEVEL"])


# --- request IDs on HTTP requests -------------------------------------


def init_request_ids(app) -> None:
    @app.before_request
    def _assign_request_id():
        request_id = accept_request_id(request.headers.get(REQUEST_ID_HEADER))
        g.request_id = request_id
        g._request_id_token = bind_request_id(request_id)

    @app.after_request
    def _echo_request_id(response):
        request_id = g.get("request_id")
        if request_id:
            response.headers[REQUEST_ID_HEADER] = request_id
        return response

    @app.teardown_request
    def _release_request_id(_exc):
        token = g.pop("_request_id_token", None)
        if token is not None:
            unbind_request_id(token)


# --- error tracking ----------------------------------------------------

_HEADER_ALLOWLIST = ["user-agent", "content-type", "x-request-id"]
# Redis keys can hold session IDs (the session cookie's value).
_DROPPED_BREADCRUMB_CATEGORIES = {"redis"}

SENTRY_DATA_COLLECTION = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {"request": {"mode": "allowlist", "terms": _HEADER_ALLOWLIST}},
    "http_bodies": [],
    "url_query_params": {"mode": "off"},
    "gen_ai": {"inputs": False, "outputs": False},
    "database_query_data": False,
    "stack_frame_variables": False,
}


def scrub_event(event: dict, _hint=None) -> dict:
    """Last line of defence before an event leaves the process: drops
    anything personal the SDK settings might still have let through,
    masks email addresses, and adds the request, user and organization
    IDs."""
    req = event.get("request")
    if isinstance(req, dict):
        for key in ("data", "cookies", "query_string", "env"):
            req.pop(key, None)
        headers = req.get("headers")
        if isinstance(headers, dict):
            req["headers"] = {k: v for k, v in headers.items() if k.lower() in _HEADER_ALLOWLIST}
        if isinstance(req.get("url"), str):
            req["url"] = req["url"].split("?", 1)[0]

    event.pop("user", None)
    tags = event.setdefault("tags", {})
    request_id = get_request_id()
    if request_id:
        tags["request_id"] = request_id
    if has_request_context():
        user = g.get("current_user")
        if user is not None and getattr(user, "id", None):
            event["user"] = {"id": str(user.id)}
        organization_id = (request.view_args or {}).get("organization_id")
        if organization_id:
            tags["organization_id"] = str(organization_id)

    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        for key in ("message", "formatted"):
            if isinstance(logentry.get(key), str):
                logentry[key] = mask_emails(logentry[key])
        if logentry.get("params"):
            logentry["params"] = [mask_emails(p) if isinstance(p, str) else p for p in logentry["params"]]
    if isinstance(event.get("message"), str):
        event["message"] = mask_emails(event["message"])
    for exception in (event.get("exception") or {}).get("values") or []:
        if isinstance(exception.get("value"), str):
            exception["value"] = mask_emails(exception["value"])
        for frame in (exception.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    breadcrumbs = event.get("breadcrumbs")
    if isinstance(breadcrumbs, dict) and breadcrumbs.get("values"):
        breadcrumbs["values"] = [c for c in breadcrumbs["values"] if scrub_breadcrumb(c) is not None]
    return event


def scrub_breadcrumb(crumb: dict, _hint=None) -> dict | None:
    if crumb.get("category") in _DROPPED_BREADCRUMB_CATEGORIES:
        return None
    if isinstance(crumb.get("message"), str):
        crumb["message"] = mask_emails(crumb["message"])
    data = crumb.get("data")
    if isinstance(data, dict):
        for key, value in list(data.items()):
            if isinstance(value, str):
                data[key] = mask_emails(value.split("?", 1)[0] if key == "url" else value)
    return crumb


def init_error_tracking(app) -> bool:
    """Starts Sentry when SENTRY_DSN is set; returns whether it did."""
    dsn = app.config.get("SENTRY_DSN")
    if not dsn:
        return False
    import sentry_sdk
    from sentry_sdk.integrations.flask import FlaskIntegration
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=dsn,
        environment=app.config["ENV_NAME"],
        release=app.config.get("APP_RELEASE") or None,
        # The app's 500 handler (app/errors.py) logs the exception and
        # answers with the JSON envelope instead of re-raising, so Flask's
        # own hook never sees it; error-level log lines are what get
        # reported (SDK 3.x reports none by default). Lower levels are kept
        # as breadcrumbs on the next report.
        integrations=[
            FlaskIntegration(),
            LoggingIntegration(level=logging.INFO, event_level=logging.ERROR),
            CeleryIntegration(),
        ],
        # Only the integrations listed above. The ones the SDK would
        # otherwise switch on by itself record more than we want: the
        # Redis one puts keys in breadcrumbs, and session keys contain
        # the session cookie, which is a login credential.
        auto_enabling_integrations=False,
        data_collection=SENTRY_DATA_COLLECTION,
        max_request_body_size="never",
        traces_sample_rate=app.config["SENTRY_TRACES_SAMPLE_RATE"],
        before_send=scrub_event,
        before_breadcrumb=scrub_breadcrumb,
    )
    return True


def release_from_environment() -> str:
    """The deployed commit, where the platform tells us (Render sets
    RENDER_GIT_COMMIT); used to tie errors to a release."""
    return os.environ.get("APP_RELEASE") or os.environ.get("RENDER_GIT_COMMIT", "")
