"""AI work is routed to the two documented Celery queues (finding F11).
Celery picks the queue on the sending side, so the web process's client
must route `run_ai_job` to `ai_interactive` itself. Never imports
`app.celery_app` (it builds its own Flask app at import time): the worker
app's routes are checked through the shared mapping and its source."""

import uuid
from datetime import date
from pathlib import Path

import pytest

from app.ai_jobs.queues import (
    AI_INTERACTIVE_QUEUE,
    AI_SCHEDULED_QUEUE,
    AI_TASK_ROUTES,
    RUN_AI_JOB_TASK,
    WEEKLY_ORGANIZATION_TASK,
    WEEKLY_SWEEP_TASK,
)


class _RecordingClient:
    def __init__(self):
        self.calls = []

    def send_task(self, name, **kwargs):
        self.calls.append((name, kwargs))


def test_an_ai_job_is_sent_to_the_interactive_queue(app, monkeypatch):
    import app.ai_jobs.service as jobs

    client = _RecordingClient()
    monkeypatch.setattr(jobs, "_celery_client", lambda: client)
    app.config["AI_JOB_DISPATCH"] = "celery"
    with app.app_context():
        jobs._dispatch("job-1")

    assert len(client.calls) == 1
    name, kwargs = client.calls[0]
    assert name == "run_ai_job"
    assert kwargs["queue"] == "ai_interactive"
    assert kwargs["args"] == ["job-1"]


def test_the_sending_client_carries_the_shared_routes(app):
    import app.ai_jobs.service as jobs

    with app.app_context():
        app.extensions.pop("ai_jobs_celery", None)
        try:
            client = jobs._celery_client()
            assert client.conf.task_routes == AI_TASK_ROUTES
        finally:
            app.extensions.pop("ai_jobs_celery", None)


def test_the_routes_put_interactive_and_scheduled_work_on_their_own_queues():
    assert AI_INTERACTIVE_QUEUE == "ai_interactive"
    assert AI_SCHEDULED_QUEUE == "ai_scheduled"
    assert AI_TASK_ROUTES[RUN_AI_JOB_TASK] == {"queue": "ai_interactive"}
    assert AI_TASK_ROUTES[WEEKLY_SWEEP_TASK] == {"queue": "ai_scheduled"}
    assert AI_TASK_ROUTES[WEEKLY_ORGANIZATION_TASK] == {"queue": "ai_scheduled"}
    assert (RUN_AI_JOB_TASK, WEEKLY_SWEEP_TASK, WEEKLY_ORGANIZATION_TASK) == (
        "run_ai_job",
        "generate_weekly_reports_task",
        "generate_weekly_report_for_organization",
    )


def test_the_worker_app_uses_the_shared_routes_and_task_names():
    source = (Path(__file__).resolve().parents[1] / "app" / "celery_app.py").read_text(encoding="utf-8")

    assert '"task_routes": dict(AI_TASK_ROUTES)' in source
    assert "name=RUN_AI_JOB_TASK" in source
    assert "name=WEEKLY_SWEEP_TASK" in source
    assert "name=WEEKLY_ORGANIZATION_TASK" in source
    assert "queue=AI_SCHEDULED_QUEUE" in source


def test_the_snapshot_stops_at_an_expired_deadline():
    from app.ai.limits import AIDeadline
    from app.ai.providers import AIDeadlineExceededError
    from app.ai.snapshot import build_weekly_metrics_snapshot

    with pytest.raises(AIDeadlineExceededError):
        build_weekly_metrics_snapshot(
            uuid.uuid4(), "UTC", period_start=date(2026, 1, 1), period_end=date(2026, 1, 7), deadline=AIDeadline(0)
        )
