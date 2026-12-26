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

AI_TASK_ROUTES = {
    RUN_AI_JOB_TASK: {"queue": AI_INTERACTIVE_QUEUE},
    WEEKLY_SWEEP_TASK: {"queue": AI_SCHEDULED_QUEUE},
    WEEKLY_ORGANIZATION_TASK: {"queue": AI_SCHEDULED_QUEUE},
}
