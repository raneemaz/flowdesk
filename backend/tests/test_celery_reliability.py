"""Celery delivery guarantees (audit Phase 18): a worker that dies
mid-task hands the job back instead of losing it, and the time the
broker waits before redelivering is longer than any task can run."""

import pytest

from app.ai_jobs.queues import (
    ai_job_time_limits,
    longest_task_seconds,
    scheduled_report_time_limits,
    worker_reliability_settings,
)


def test_jobs_are_acknowledged_only_after_they_finish(app):
    settings = worker_reliability_settings(app.config)
    assert settings["task_acks_late"] is True
    assert settings["task_reject_on_worker_lost"] is True
    assert settings["worker_prefetch_multiplier"] == 1


def test_redelivery_waits_longer_than_the_longest_task(app):
    settings = worker_reliability_settings(app.config)
    assert settings["broker_transport_options"]["visibility_timeout"] > longest_task_seconds(app.config)


def test_a_visibility_timeout_shorter_than_a_task_is_refused(app):
    app.config["CELERY_VISIBILITY_TIMEOUT_SECONDS"] = ai_job_time_limits(app.config)[1]
    with pytest.raises(RuntimeError, match="CELERY_VISIBILITY_TIMEOUT_SECONDS"):
        worker_reliability_settings(app.config)


def test_longer_ai_deadlines_raise_the_bar(app):
    app.config["AI_SCHEDULED_REPORT_DEADLINE_SECONDS"] = 4000
    assert longest_task_seconds(app.config) == scheduled_report_time_limits(app.config)[1] == 4030
    with pytest.raises(RuntimeError):
        worker_reliability_settings(app.config)


def test_a_redelivered_ai_job_that_already_started_is_not_run_again(app, monkeypatch):
    """What makes acks_late safe for AI jobs: a second delivery of a job
    that is no longer queued returns without calling the AI."""
    from app.ai_jobs import service

    calls = []
    monkeypatch.setattr(service, "_load", lambda job_id: {"id": job_id, "status": service.STATUS_RUNNING})
    monkeypatch.setattr(service, "_RUNNERS", {k: (lambda *a, **kw: calls.append(a)) for k in service._RUNNERS})
    with app.app_context():
        service.run_ai_job("job-redelivered")
    assert calls == []
