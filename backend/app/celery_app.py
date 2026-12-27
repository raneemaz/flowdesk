"""FD-059: Celery app factory + the one scheduled job registration
(Section 14: "Weekly business/AI summary | Once per week, per
organization, in the org's own timezone"). Follows Flask's own
recommended Celery integration pattern (`celery_init_app`, Celery
5.3+'s `Task` subclassing) - every task runs inside a real Flask app
context, so `current_app`/`db`/config are always available the same
way they are in an HTTP request.

This is the Celery equivalent of `wsgi.py` - a separate entry point,
never imported by the Flask app itself (`app/__init__.py` never
imports this module, the same way `wsgi.py` is never imported by
anything either). Two separate long-running processes read it, read
by the `celery` CLI, not run directly:

    celery -A app.celery_app.celery_app worker -Q ai_interactive,ai_scheduled --concurrency=2 --loglevel=info
    celery -A app.celery_app.celery_app beat --loglevel=info

AI work is split over two queues (finding F11) so scheduled reports can
never starve members' interactive requests, or the other way round:
`run_ai_job` goes to `ai_interactive`, the weekly sweep and its
per-organization reports to `ai_scheduled`. Run one worker per queue
(`-Q ai_interactive` / `-Q ai_scheduled`), or one worker consuming both
with `--concurrency` of at least 2.

(see `backend/README.md`'s own "Running" section for the full setup,
including the "no real Redis in this dev environment" gap this
shares with every other FD-006-dependent feature in this project).

The actual per-organization logic (`run_due_weekly_reports`, Section
35 open decision #11's resolution) lives in `app.ai_reports.tasks` as
a plain, Celery-free function - this module only wraps it in the one
`@celery_app.task` Beat actually schedules, so that function stays
directly unit-testable with no Celery/broker involved at all, and so
no test ever needs to import *this* module (which eagerly builds its
own separate Flask app at import time - importing it from a test
process would create a second, differently-configured app and is
deliberately avoided everywhere in this codebase's test suite)."""

from celery import Celery, Task
from celery.schedules import crontab

from app import create_app
from app.observability import bind_request_id, get_request_id, request_id_from_task, unbind_request_id
from app.ai_jobs.queues import (
    AI_SCHEDULED_QUEUE,
    AI_TASK_ROUTES,
    REMINDER_SWEEP_TASK,
    REMINDER_TIME_LIMITS,
    RUN_AI_JOB_TASK,
    SWEEP_TIME_LIMITS,
    WEEKLY_ORGANIZATION_TASK,
    WEEKLY_SWEEP_TASK,
    ai_job_time_limits,
    scheduled_report_time_limits,
    worker_reliability_settings,
)


def celery_init_app(app) -> Celery:
    class FlaskTask(Task):
        def __call__(self, *args, **kwargs):
            # F-05: log with the ID of the request that queued this job.
            token = bind_request_id(request_id_from_task(self.request))
            try:
                with app.app_context():
                    return self.run(*args, **kwargs)
            finally:
                unbind_request_id(token)

    celery_app = Celery(app.name, task_cls=FlaskTask)
    celery_app.config_from_object(
        {
            "broker_url": app.config["CELERY_BROKER_URL"],
            "result_backend": app.config["CELERY_RESULT_BACKEND"],
            "task_ignore_result": True,
            "timezone": "UTC",
            # Shared with the web process's sending client (app.ai_jobs.queues).
            "task_routes": dict(AI_TASK_ROUTES),
            # Don't lose a job when a worker dies mid-task (see the function).
            **worker_reliability_settings(app.config),
            "beat_schedule": {
                "generate-weekly-ai-reports": {
                    "task": WEEKLY_SWEEP_TASK,
                    # Every hour, on the hour, in UTC - app.ai_reports.tasks
                    # checks each organization's own LOCAL time against
                    # Monday 06:00 itself; this single fixed-UTC cadence is
                    # what makes "per-organization timezone" scheduling
                    # work with one Beat entry (Section 35 open decision
                    # #11), rather than needing one schedule entry per
                    # timezone.
                    "schedule": crontab(minute=0),
                },
                # F-07: deadline, overdue and invoice reminders. Hourly in
                # UTC; app.reminders.service handles each organization at
                # or after 08:00 its own time and sends each reminder once.
                "send-daily-reminders": {
                    "task": REMINDER_SWEEP_TASK,
                    "schedule": crontab(minute=5),
                },
            },
        }
    )
    celery_app.set_default()
    app.extensions["celery"] = celery_app
    return celery_app


flask_app = create_app()
celery_app = celery_init_app(flask_app)


# The hourly sweep only plans (a cheap query) and queues one task per
# due organization, so one large organization can never hold the sweep
# or the organizations after it. Each per-organization report has its
# own AI_SCHEDULED_REPORT_DEADLINE_SECONDS (snapshot queries + AI calls);
# the Celery limits below are the backstop (app.ai_jobs.queues).


@celery_app.task(
    name=WEEKLY_SWEEP_TASK, soft_time_limit=SWEEP_TIME_LIMITS[0], time_limit=SWEEP_TIME_LIMITS[1], ignore_result=True
)
def generate_weekly_reports_task():
    from app.ai_reports.tasks import plan_due_weekly_reports

    for item in plan_due_weekly_reports():
        generate_weekly_report_for_organization_task.apply_async(
            args=[str(item["organization_id"]), item["period_start"].isoformat(), item["period_end"].isoformat()],
            queue=AI_SCHEDULED_QUEUE,
            headers={"request_id": get_request_id()},
        )


@celery_app.task(
    name=WEEKLY_ORGANIZATION_TASK,
    soft_time_limit=scheduled_report_time_limits(flask_app.config)[0],
    time_limit=scheduled_report_time_limits(flask_app.config)[1],
    ignore_result=True,
)
def generate_weekly_report_for_organization_task(organization_id, period_start, period_end):
    import uuid
    from datetime import date

    from app.ai_reports.tasks import run_weekly_report_for_organization

    run_weekly_report_for_organization(
        uuid.UUID(organization_id), date.fromisoformat(period_start), date.fromisoformat(period_end)
    )


@celery_app.task(
    name=REMINDER_SWEEP_TASK, soft_time_limit=REMINDER_TIME_LIMITS[0], time_limit=REMINDER_TIME_LIMITS[1], ignore_result=True
)
def send_daily_reminders_task():
    from app.reminders.service import run_daily_reminders

    run_daily_reminders()


# Interactive AI jobs (app.ai_jobs, finding F11): queued by
# POST .../ai-assistant/ask and POST .../ai-reports/generate, so AI work
# never ties up the gunicorn request workers. The job enforces its own
# AI_JOB_DEADLINE_SECONDS; these limits are the backstop - the soft
# limit raises inside the job (recorded as AI_JOB_TIMED_OUT), the hard
# limit kills the worker child, after which the job's slots and record
# expire on their own. With late acknowledgement a killed job is
# delivered again; run_ai_job then sees it is no longer queued and stops.


@celery_app.task(
    name=RUN_AI_JOB_TASK,
    soft_time_limit=ai_job_time_limits(flask_app.config)[0],
    time_limit=ai_job_time_limits(flask_app.config)[1],
    ignore_result=True,
)
def run_ai_job_task(job_id):
    from app.ai_jobs.service import run_ai_job

    run_ai_job(job_id)
