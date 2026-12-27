"""Interactive AI work as background jobs (security finding F11).

The assistant (`POST .../ai-assistant/ask`) and on-demand AI reports
(`POST .../ai-reports/generate`) used to call Anthropic inside the
gunicorn request worker - and there are only two sync workers, so two
accounts could keep the whole API busy. Now the route only validates
the request, checks the budgets, takes the in-flight slots, stores a job
in Redis and hands its id to the Celery worker; it answers `202` with
the job at once. The client polls `GET .../ai-jobs/<job_id>`.

**Who can read a job**: only the member who started it, in the
organization it belongs to (`get_ai_job_for_requester`); anyone else -
another member, another organization - gets the same `404` as for an id
that never existed. Job ids are random UUIDs, and finished jobs expire
after `AI_JOB_RESULT_TTL_SECONDS`.

**Limits**: the user and organization in-flight slots are taken when
the job is queued and released when it finishes (or expire on their
own), so they count queued and running jobs alike. The worker re-checks
the requester's membership and role before doing anything, runs the
whole job - every model round, retry and tool call - under one
`AI_JOB_DEADLINE_SECONDS` deadline (the Celery task is also killed
shortly after it), and a job that waited in the queue longer than
`AI_JOB_MAX_QUEUE_SECONDS` fails without calling the AI.

`run_ai_job` is a plain function so it can be tested without Celery;
`app.celery_app` wraps it in the `run_ai_job` task."""

import json
import time
import uuid
from datetime import date, datetime, timezone

import redis
from flask import current_app

from app.ai.limits import (
    AIDeadline,
    AILimitError,
    AILimitsUnavailableError,
    AISlots,
    AIUsageContext,
    acquire_ai_slots,
    ai_limit_error_body,
    ai_slot_ttl_seconds,
    REPORT_AI_CALLS,
    check_ai_budget_available,
    release_ai_slots,
)
from app.ai_jobs.queues import AI_INTERACTIVE_QUEUE, AI_TASK_ROUTES, RUN_AI_JOB_TASK
from app.authz.permissions import Permission, PermissionScope, ROLE_PERMISSIONS
from app.observability import get_request_id
from app.authz.service import get_active_membership_or_404
from app.errors import APIError
from app.extensions import db
from app.models import User, UserStatus

KIND_ASSISTANT = "assistant_answer"
KIND_REPORT = "ai_report"

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
_FINISHED = (STATUS_SUCCEEDED, STATUS_FAILED)

_KEY_PREFIX = "flowdesk:ai:job"

CELERY_TASK_NAME = RUN_AI_JOB_TASK


def _redis():
    return current_app.config["AI_LIMITS_REDIS"]


def _job_key(job_id: str) -> str:
    return f"{_KEY_PREFIX}:{job_id}"


def _input_key(job_id: str) -> str:
    return f"{_KEY_PREFIX}:{job_id}:input"


def _claim_key(job_id: str) -> str:
    return f"{_KEY_PREFIX}:{job_id}:claim"


def _now() -> float:
    return time.time()


def _iso(timestamp: float | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()


def _save(job: dict, ttl: int) -> None:
    _redis().set(_job_key(job["id"]), json.dumps(job), ex=ttl)


def _load(job_id: str) -> dict | None:
    raw = _redis().get(_job_key(job_id))
    return json.loads(raw) if raw else None


def public_job(job: dict) -> dict:
    """The job as the API shows it (never its input or slot token). A
    job past the longest it could still be running - its worker died -
    is shown as failed."""
    status = job["status"]
    error = job.get("error")
    if status not in _FINISHED:
        limit = (
            job["created_at"]
            + current_app.config["AI_JOB_MAX_QUEUE_SECONDS"]
            + current_app.config["AI_JOB_DEADLINE_SECONDS"]
            + 30
        )
        if _now() > limit:
            status = STATUS_FAILED
            error = {
                "status_code": 504,
                "code": "AI_JOB_TIMED_OUT",
                "message": "The AI request did not finish in time. Please try again.",
                "details": {},
            }
    return {
        "id": job["id"],
        "kind": job["kind"],
        "status": status,
        "created_at": _iso(job["created_at"]),
        "started_at": _iso(job.get("started_at")),
        "finished_at": _iso(job.get("finished_at")),
        "result": job.get("result") if status == STATUS_SUCCEEDED else None,
        "error": error if status == STATUS_FAILED else None,
    }


def _celery_client():
    client = current_app.extensions.get("ai_jobs_celery")
    if client is None:
        from celery import Celery

        client = Celery("flowdesk-web", broker=current_app.config["CELERY_BROKER_URL"])
        client.conf.broker_transport_options = {"socket_timeout": 3, "socket_connect_timeout": 3}
        client.conf.task_routes = dict(AI_TASK_ROUTES)
        current_app.extensions["ai_jobs_celery"] = client
    return client


def _dispatch(job_id: str) -> None:
    mode = current_app.config["AI_JOB_DISPATCH"]
    if mode == "inline":
        run_ai_job(job_id)
    elif mode == "manual":
        return
    else:
        _celery_client().send_task(
            CELERY_TASK_NAME,
            args=[job_id],
            queue=AI_INTERACTIVE_QUEUE,
            # F-05: the worker logs with this request's ID.
            headers={"request_id": get_request_id()},
            retry=True,
            retry_policy={"max_retries": 1, "interval_start": 0, "interval_step": 0.5, "interval_max": 0.5},
        )


def create_ai_job(kind: str, *, organization, user_id: uuid.UUID, payload: dict) -> dict:
    """Queues an AI job for `user_id` in `organization`, or raises an
    `AILimitError` having queued nothing: `AIBudgetExhaustedError` when a
    budget the job would draw on is already used up,
    `AIRequestInProgressError` when a slot is full,
    `AILimitsUnavailableError` when Redis or the queue is down. Returns
    the public job."""
    calls = REPORT_AI_CALLS if kind == KIND_REPORT else 1
    check_ai_budget_available(AIUsageContext.for_member(organization, user_id), min_requests=calls)
    slots = acquire_ai_slots(user_id, organization.id)
    job_id = str(uuid.uuid4())
    ttl = ai_slot_ttl_seconds()
    job = {
        "id": job_id,
        "kind": kind,
        "status": STATUS_QUEUED,
        "organization_id": str(organization.id),
        "user_id": str(user_id),
        "created_at": _now(),
        "slot_token": slots.token,
        "slot_keys": slots.keys,
    }
    try:
        _redis().set(_input_key(job_id), json.dumps(payload, default=str), ex=ttl)
        _save(job, ttl)
    except redis.RedisError as exc:
        release_ai_slots(slots)
        raise AILimitsUnavailableError("AI jobs could not be queued.", scope="deployment") from exc
    try:
        _dispatch(job_id)
    except Exception as exc:  # the broker could not take the job
        current_app.logger.warning("AI job %s could not be queued: %s", job_id, exc)
        release_ai_slots(slots)
        try:
            _redis().delete(_job_key(job_id), _input_key(job_id))
        except redis.RedisError:
            pass
        raise AILimitsUnavailableError("AI jobs could not be queued.", scope="deployment") from exc
    return public_job(_load(job_id) or job)


def get_ai_job_for_requester(organization_id: uuid.UUID, user_id: uuid.UUID, job_id: uuid.UUID) -> dict:
    """The public job, only for the member who started it in this
    organization; `404` otherwise, indistinguishable from a job that
    doesn't exist or has expired."""
    try:
        job = _load(str(job_id))
    except redis.RedisError as exc:
        raise APIError(
            "AI features are temporarily unavailable. Try again shortly.",
            status_code=503,
            code="AI_LIMITS_UNAVAILABLE",
        ) from exc
    if job is None or job["organization_id"] != str(organization_id) or job["user_id"] != str(user_id):
        raise APIError("Not found.", status_code=404, code="NOT_FOUND")
    return public_job(job)


def _finish(job: dict, *, result: dict | None = None, error: dict | None = None) -> None:
    job["status"] = STATUS_SUCCEEDED if error is None else STATUS_FAILED
    job["finished_at"] = _now()
    job["result"] = result
    job["error"] = error
    job.pop("slot_token", None)
    job.pop("slot_keys", None)
    try:
        _save(job, int(current_app.config["AI_JOB_RESULT_TTL_SECONDS"]))
    except redis.RedisError:
        current_app.logger.warning("AI job %s finished but its result could not be stored", job["id"])


def _error(status_code: int, code: str, message: str, details: dict | None = None) -> dict:
    return {"status_code": status_code, "code": code, "message": message, "details": details or {}}


def _run_assistant(job: dict, payload: dict, organization, membership, user_id, deadline: AIDeadline) -> dict:
    from app.ai_assistant.service import ask_assistant

    scope = ROLE_PERMISSIONS[membership.role][Permission.ANALYTICS_VIEW]
    if scope == PermissionScope.NONE:
        raise APIError("You do not have permission to do this.", status_code=403, code="FORBIDDEN")
    answer = ask_assistant(
        organization,
        scope,
        membership.role,
        membership.id,
        payload["question"],
        deadline=deadline,
        usage=AIUsageContext.for_member(organization, user_id),
    )
    return {"answer": answer}


def _run_report(job: dict, payload: dict, organization, membership, user_id, deadline: AIDeadline) -> dict:
    from app.ai_reports.service import generate_and_store_report, public_ai_report_dict
    from app.authz.service import can_view_financial_reports

    scope = ROLE_PERMISSIONS[membership.role][Permission.ANALYTICS_VIEW]
    if scope != PermissionScope.FULL:
        raise APIError("You do not have permission to do this.", status_code=403, code="FORBIDDEN")
    report = generate_and_store_report(
        organization,
        period_start=date.fromisoformat(payload["period_start"]),
        period_end=date.fromisoformat(payload["period_end"]),
        deadline=deadline,
        usage=AIUsageContext.for_member(organization, user_id),
    )
    # Same per-viewer rule as the list and detail responses (spec Section
    # 35 #9): the requester's role, checked when the job runs, decides
    # whether the finance parts are included.
    return {"report": public_ai_report_dict(report, include_finance=can_view_financial_reports(membership.role))}


_RUNNERS = {KIND_ASSISTANT: _run_assistant, KIND_REPORT: _run_report}


def run_ai_job(job_id: str) -> None:
    """Runs one queued job to completion (the Celery worker's entry
    point). Never raises: every outcome is stored on the job."""
    from app.ai.service import AIReportGenerationError
    from app.ai_assistant.service import AIAssistantError

    client = _redis()
    try:
        job = _load(job_id)
        if job is None or job["status"] != STATUS_QUEUED:
            return
        # At most one worker runs a job, even if the broker delivers it twice.
        if not client.set(_claim_key(job_id), "1", nx=True, ex=ai_slot_ttl_seconds()):
            return
        raw_input = client.get(_input_key(job_id))
    except redis.RedisError:
        current_app.logger.exception("AI job %s could not be loaded", job_id)
        return

    slots = AISlots(token=job.get("slot_token", ""), keys=list(job.get("slot_keys", [])))
    config = current_app.config
    try:
        if raw_input is None or _now() - job["created_at"] > config["AI_JOB_MAX_QUEUE_SECONDS"]:
            _finish(
                job,
                error=_error(
                    503,
                    "AI_JOB_EXPIRED",
                    "The AI request waited too long to start. Please try again.",
                ),
            )
            return
        payload = json.loads(raw_input)
        job["status"] = STATUS_RUNNING
        job["started_at"] = _now()
        _save(job, ai_slot_ttl_seconds())

        deadline = AIDeadline.for_ai_job()
        user = db.session.get(User, uuid.UUID(job["user_id"]))
        if user is None:
            raise APIError("Not found.", status_code=404, code="NOT_FOUND")
        # Re-checked when the job runs, not only when it was queued: an
        # account deactivated or suspended in between gets no AI work.
        if user.status != UserStatus.ACTIVE:
            raise APIError("Authentication required.", status_code=401, code="UNAUTHENTICATED")
        membership = get_active_membership_or_404(user, uuid.UUID(job["organization_id"]))
        result = _RUNNERS[job["kind"]](job, payload, membership.organization, membership, user.id, deadline)
        _finish(job, result=result)
    except AILimitError as exc:
        db.session.rollback()
        status_code, code, message, details = ai_limit_error_body(exc)
        _finish(job, error=_error(status_code, code, message, details))
    except AIAssistantError as exc:
        current_app.logger.warning("AI assistant job %s failed: %s", job_id, exc)
        db.session.rollback()
        _finish(
            job,
            error=_error(
                502,
                "AI_ASSISTANT_FAILED",
                "The assistant could not answer that question.",
                {"reason": "upstream_provider_error"},
            ),
        )
    except AIReportGenerationError as exc:
        current_app.logger.warning("AI report job %s failed: %s", job_id, exc)
        db.session.rollback()
        _finish(
            job,
            error=_error(
                502,
                "AI_GENERATION_FAILED",
                "The AI report could not be generated.",
                {"reason": "upstream_provider_error"},
            ),
        )
    except APIError as exc:
        db.session.rollback()
        _finish(job, error=_error(exc.status_code, exc.code, exc.message, exc.details))
    except Exception as exc:  # includes Celery's SoftTimeLimitExceeded and DB statement timeouts
        current_app.logger.exception("AI job %s failed unexpectedly", job_id)
        db.session.rollback()
        if type(exc).__name__ == "SoftTimeLimitExceeded":
            error = _error(504, "AI_JOB_TIMED_OUT", "The AI request did not finish in time. Please try again.")
        else:
            error = _error(500, "INTERNAL_SERVER_ERROR", "The AI request failed. Please try again.")
        _finish(job, error=error)
    finally:
        release_ai_slots(slots)
        try:
            client.delete(_input_key(job_id))
        except redis.RedisError:
            pass
