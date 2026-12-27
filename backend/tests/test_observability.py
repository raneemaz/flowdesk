"""F-05: request IDs, log format and optional error tracking
(app/observability.py)."""

import json
import logging
import re
from types import SimpleNamespace

import pytest
import sentry_sdk
from flask import current_app, g
from sentry_sdk.transport import Transport

from app import create_app
from app.observability import (
    EMAIL_MASK,
    JsonLogFormatter,
    _FlowDeskHandler,
    configure_logging,
    init_error_tracking,
    request_id_from_task,
)

HEX_ID = re.compile(r"^[0-9a-f]{32}$")
ORG_ID = "6f1c1d2e-0000-4000-8000-000000000001"
USER_ID = "7a2b3c4d-0000-4000-8000-000000000002"


def _add_test_routes(app):
    def log_line():
        current_app.logger.warning("inside the request")
        return {"ok": True}

    def boom(organization_id):
        g.current_user = SimpleNamespace(id=USER_ID)
        # Addresses built at run time: the report includes a few lines of
        # source around each frame, and the check is about runtime data.
        current_app.logger.warning("about to email %s", "someone" + "@example.com")
        raise ValueError("cannot bill " + "owner" + "@example.com")

    app.add_url_rule("/api/v1/_test/log", view_func=log_line)
    app.add_url_rule("/api/v1/organizations/<organization_id>/_test/boom", view_func=boom, methods=["POST"])


@pytest.fixture
def obs_client(app):
    _add_test_routes(app)
    return app.test_client()


# --- request IDs -------------------------------------------------------


def test_every_response_carries_a_new_request_id(obs_client):
    first = obs_client.get("/api/v1/health").headers["X-Request-ID"]
    second = obs_client.get("/api/v1/health").headers["X-Request-ID"]
    assert HEX_ID.match(first) and HEX_ID.match(second)
    assert first != second


def test_a_safe_incoming_request_id_is_kept(obs_client):
    response = obs_client.get("/api/v1/health", headers={"X-Request-ID": "edge-7f3a:01.b_2"})
    assert response.headers["X-Request-ID"] == "edge-7f3a:01.b_2"


@pytest.mark.parametrize("bad", ["has space", 'quote"d', "x" * 129, "line\\nbreak", ""])
def test_an_unsafe_incoming_request_id_is_replaced(obs_client, bad):
    response = obs_client.get("/api/v1/health", headers={"X-Request-ID": bad})
    assert HEX_ID.match(response.headers["X-Request-ID"])


def test_error_responses_carry_the_request_id_too(obs_client):
    response = obs_client.get("/api/v1/no-such-route", headers={"X-Request-ID": "trace-404"})
    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "trace-404"


def test_log_lines_written_during_a_request_carry_its_id(obs_client, caplog):
    caplog.set_level(logging.INFO)
    obs_client.get("/api/v1/_test/log", headers={"X-Request-ID": "trace-log-1"})
    record = next(r for r in caplog.records if r.getMessage() == "inside the request")
    assert record.request_id == "trace-log-1"


def test_an_unhandled_error_is_logged_with_the_request_id(obs_client, caplog):
    caplog.set_level(logging.INFO)
    response = obs_client.post(f"/api/v1/organizations/{ORG_ID}/_test/boom", headers={"X-Request-ID": "trace-500"})
    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "trace-500"
    record = next(r for r in caplog.records if r.getMessage() == "Unhandled exception")
    assert record.request_id == "trace-500"


def test_log_lines_outside_a_request_have_a_placeholder_id(app, caplog):
    caplog.set_level(logging.INFO)
    logging.getLogger("flowdesk.test").info("no request here")
    record = next(r for r in caplog.records if r.getMessage() == "no request here")
    assert record.request_id == "-"


def test_the_id_does_not_leak_into_the_next_request(obs_client, caplog):
    caplog.set_level(logging.INFO)
    obs_client.get("/api/v1/_test/log", headers={"X-Request-ID": "first-one"})
    caplog.clear()
    logging.getLogger("flowdesk.test").info("between requests")
    assert caplog.records[-1].request_id == "-"


# --- Celery ------------------------------------------------------------


def test_a_task_logs_with_the_id_its_sender_passed():
    assert request_id_from_task(SimpleNamespace(request_id="trace-9", headers=None, id="t1")) == "trace-9"
    assert request_id_from_task(SimpleNamespace(headers={"request_id": "trace-10"}, id="t1")) == "trace-10"


def test_a_task_without_a_sender_id_uses_its_own_task_id():
    assert request_id_from_task(SimpleNamespace(headers=None, id="abc-123")) == "task-abc-123"
    assert request_id_from_task(SimpleNamespace(request_id="bad id", headers=None, id="abc")) == "task-abc"


def test_queuing_an_ai_job_sends_the_request_id(app, monkeypatch):
    from app.ai_jobs import service

    sent = {}

    class FakeClient:
        def send_task(self, name, **kwargs):
            sent.update(kwargs)

    app.config["AI_JOB_DISPATCH"] = "celery"
    monkeypatch.setattr(service, "_celery_client", lambda: FakeClient())
    with app.test_request_context(headers={"X-Request-ID": "trace-job"}):
        app.preprocess_request()
        service._dispatch("job-1")
    assert sent["headers"] == {"request_id": "trace-job"}


# --- log format --------------------------------------------------------


def test_json_log_lines_are_one_object_with_the_request_id():
    record = logging.LogRecord("flowdesk", logging.ERROR, __file__, 1, "failed %s", ("x",), None)
    record.request_id = "trace-json"
    line = JsonLogFormatter().format(record)
    payload = json.loads(line)
    assert payload["message"] == "failed x"
    assert payload["level"] == "ERROR"
    assert payload["request_id"] == "trace-json"
    assert "\n" not in line


@pytest.mark.parametrize("value", [None, ""])
def test_production_defaults_to_json_logs(monkeypatch, value):
    from app.config import ProductionConfig

    if value is None:
        monkeypatch.delenv("LOG_FORMAT", raising=False)
    else:  # an empty line copied from .env.example
        monkeypatch.setenv("LOG_FORMAT", value)
    assert ProductionConfig().LOG_FORMAT == "json"


def test_empty_settings_fall_back_to_their_defaults(monkeypatch):
    from app.config import DevelopmentConfig

    for name in ("LOG_FORMAT", "LOG_LEVEL", "SENTRY_TRACES_SAMPLE_RATE", "SENTRY_DSN"):
        monkeypatch.setenv(name, "")
    config = DevelopmentConfig()
    assert (config.LOG_FORMAT, config.LOG_LEVEL, config.SENTRY_TRACES_SAMPLE_RATE, config.SENTRY_DSN) == (
        "text", "INFO", 0.0, "")


def test_configure_logging_installs_one_handler_however_often_it_runs():
    root = logging.getLogger()
    before = list(root.handlers)
    level = root.level
    stub = SimpleNamespace(testing=False, config={"LOG_FORMAT": "json", "LOG_LEVEL": "INFO"})
    try:
        configure_logging(stub)
        configure_logging(stub)
        ours = [h for h in root.handlers if isinstance(h, _FlowDeskHandler)]
        assert len(ours) == 1
        assert isinstance(ours[0].formatter, JsonLogFormatter)
    finally:
        for handler in [h for h in root.handlers if h not in before]:
            root.removeHandler(handler)
        root.setLevel(level)


# --- error tracking ----------------------------------------------------


def test_error_tracking_stays_off_without_a_dsn(app):
    assert app.config["SENTRY_DSN"] == ""
    assert init_error_tracking(app) is False


def test_the_test_suite_never_reports_even_with_a_dsn_in_the_environment(monkeypatch):
    monkeypatch.setenv("SENTRY_DSN", "https://public@example.invalid/1")
    assert create_app("testing").config["SENTRY_DSN"] == ""


class _CaptureTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.events = []

    def capture_envelope(self, envelope):
        event = envelope.get_event()
        if event is not None:
            self.events.append(event)


@pytest.fixture
def captured_events(app, monkeypatch):
    transport = _CaptureTransport()
    real_init = sentry_sdk.init

    def init_with_capture(*args, **kwargs):
        kwargs["transport"] = transport
        return real_init(*args, **kwargs)

    monkeypatch.setattr(sentry_sdk, "init", init_with_capture)
    app.config["SENTRY_DSN"] = "https://public@example.invalid/1"
    assert init_error_tracking(app) is True
    yield transport.events
    sentry_sdk.get_client().close()
    real_init()  # back to a disabled client


def test_a_reported_error_carries_ids_but_nothing_personal(app, captured_events):
    _add_test_routes(app)
    client = app.test_client()
    client.set_cookie("session", "secret-session-cookie")
    client.post(
        f"/api/v1/organizations/{ORG_ID}/_test/boom?token=reset-secret",
        json={"email": "body@example.com", "password": "hunter2"},
        headers={"X-Request-ID": "trace-sentry", "X-CSRF-Token": "csrf-secret", "User-Agent": "pytest"},
    )
    sentry_sdk.flush()

    assert captured_events, "the error was not reported"
    event = captured_events[-1]
    serialized = json.dumps(event)
    secrets = ["secret-session-cookie", "reset-secret", "hunter2", "csrf-secret"]
    secrets += [name + "@example.com" for name in ("body", "owner", "someone")]
    for secret in secrets:
        assert secret not in serialized, secret

    assert event["user"] == {"id": USER_ID}
    assert event["tags"]["request_id"] == "trace-sentry"
    assert event["tags"]["organization_id"] == ORG_ID
    request = event.get("request", {})
    assert "data" not in request and "cookies" not in request and "query_string" not in request
    assert set(k.lower() for k in request.get("headers", {})) <= {"user-agent", "content-type", "x-request-id"}
    assert EMAIL_MASK in serialized  # the exception text and breadcrumb are kept, masked
    for exception in event["exception"]["values"]:
        for frame in exception.get("stacktrace", {}).get("frames", []):
            assert "vars" not in frame

