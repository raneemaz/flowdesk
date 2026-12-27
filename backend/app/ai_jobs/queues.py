"""Celery queue names and task routes for AI work (finding F11), shared
by the worker app (`app.celery_app`) and the web process's sending
client (`app.ai_jobs.service._celery_client`). Celery picks the queue on
the *sending* side, so both must use the same mapping - otherwise a job
lands on the default `celery` queue that no documented worker reads.
Plain constants, no Celery import."""

AI_INTERACTIVE_QUEUE = "ai_interactive"
AI_SCHEDULED_QUEUE = "ai_scheduled"

RUN_AI_JOB_TASK = "run_ai_job"
WEEKLY_SWEEP_TASK = "generate_weekly_reports_task"
WEEKLY_ORGANIZATION_TASK = "generate_weekly_report_for_organization"
# F-07: hourly reminder sweep (not AI work). It goes to the scheduled
# queue, which the documented worker already consumes, so deploying it
# needs no new worker or queue.
REMINDER_SWEEP_TASK = "send_daily_reminders"

AI_TASK_ROUTES = {
    RUN_AI_JOB_TASK: {"queue": AI_INTERACTIVE_QUEUE},
    WEEKLY_SWEEP_TASK: {"queue": AI_SCHEDULED_QUEUE},
    WEEKLY_ORGANIZATION_TASK: {"queue": AI_SCHEDULED_QUEUE},
    REMINDER_SWEEP_TASK: {"queue": AI_SCHEDULED_QUEUE},
}

# --- worker time limits and delivery guarantees ------------------------
# Kept here, not in app.celery_app (which builds its own Flask app when
# imported), so tests can check them.

SWEEP_TIME_LIMITS = (120.0, 150.0)
# The reminder sweep does database work only, for every organization in
# one task.
REMINDER_TIME_LIMITS = (300.0, 360.0)


def ai_job_time_limits(config) -> tuple[float, float]:
    """(soft, hard) for run_ai_job: the job enforces
    AI_JOB_DEADLINE_SECONDS itself; these are the backstop."""
    deadline = float(config["AI_JOB_DEADLINE_SECONDS"])
    return deadline + 10, deadline + 20


def scheduled_report_time_limits(config) -> tuple[float, float]:
    deadline = float(config["AI_SCHEDULED_REPORT_DEADLINE_SECONDS"])
    return deadline + 15, deadline + 30


def longest_task_seconds(config) -> float:
    return max(
        ai_job_time_limits(config)[1],
        scheduled_report_time_limits(config)[1],
        SWEEP_TIME_LIMITS[1],
        REMINDER_TIME_LIMITS[1],
    )


def worker_reliability_settings(config) -> dict:
    """Celery settings that keep a job from being lost when a worker dies
    mid-task (audit Phase 18). Safe because every task here is
    idempotent: run_ai_job runs only a queued job and claims it in Redis
    first, the weekly report holds a per-organization, per-week lock
    and refuses a second report for the same week, and a reminder is
    inserted at most once per recipient and key (F-07).

    - acks_late: the message is acknowledged after the task finishes, so
      a crash hands it back to the queue instead of losing it.
    - reject_on_worker_lost: the same when the child process is killed
      (out of memory, hard time limit).
    - prefetch 1: a worker holds one waiting job at a time, so a slow job
      can't strand others behind it.
    - visibility_timeout: how long Redis waits before handing an
      unacknowledged job to another worker. It must exceed the longest
      task, or a job still running would be started a second time.
    """
    visibility = float(config["CELERY_VISIBILITY_TIMEOUT_SECONDS"])
    longest = longest_task_seconds(config)
    if visibility <= longest:
        raise RuntimeError(
            f"CELERY_VISIBILITY_TIMEOUT_SECONDS ({visibility:g}) must be longer than the longest task "
            f"({longest:g} s), or running jobs would be delivered twice."
        )
    return {
        "task_acks_late": True,
        "task_reject_on_worker_lost": True,
        "worker_prefetch_multiplier": 1,
        "broker_transport_options": {"visibility_timeout": visibility},
    }
