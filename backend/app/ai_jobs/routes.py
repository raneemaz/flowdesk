"""`GET /organizations/<organization_id>/ai-jobs/<job_id>`: the status
and, once finished, the result of an AI job started by
`POST .../ai-assistant/ask` or `POST .../ai-reports/generate`
(`app.ai_jobs.service`).

Requires an active membership in the organization (`404` otherwise,
like every organization route) and returns the job only to the member
who started it - for anyone else, and for an unknown or expired id, the
answer is the same `404`. Polling is rate limited per account
(`AI_JOB_STATUS_RATE_LIMIT`)."""

from flask import Blueprint, current_app, g, jsonify

from app.ai_jobs.service import get_ai_job_for_requester
from app.auth.decorators import login_required
from app.authz.service import get_active_membership_or_404
from app.extensions import current_user_key, limiter

ai_jobs_bp = Blueprint("ai_jobs", __name__)


@ai_jobs_bp.route("/organizations/<uuid:organization_id>/ai-jobs/<uuid:job_id>", methods=["GET"])
@login_required
@limiter.limit(lambda: current_app.config["AI_JOB_STATUS_RATE_LIMIT"], key_func=current_user_key)
def get_ai_job(organization_id, job_id):
    get_active_membership_or_404(g.current_user, organization_id)
    job = get_ai_job_for_requester(organization_id, g.current_user.id, job_id)
    body = {"success": True, "message": "AI job retrieved", "data": job}
    return jsonify(body), 200
