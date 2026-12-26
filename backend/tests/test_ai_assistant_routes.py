import uuid

import pytest

from app.extensions import db
from app.models import Membership, MembershipRole, MembershipStatus, Organization, User


@pytest.fixture(autouse=True)
def _clean(app):
    yield
    with app.app_context():
        db.session.query(Membership).delete()
        db.session.query(Organization).delete()
        db.session.query(User).delete()
        db.session.commit()


def _login(client, email, password="correct horse battery"):
    login_response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return login_response.get_json()["data"]["csrf_token"]


def _register_and_login(client, email, name="Test User", password="correct horse battery"):
    client.post("/api/v1/auth/register", json={"name": name, "email": email, "password": password})
    return _login(client, email, password)


def _create_org(client, csrf_token, name="Org One"):
    return client.post("/api/v1/organizations", json={"name": name}, headers={"X-CSRF-Token": csrf_token}).get_json()[
        "data"
    ]


def _ask(client, organization_id, csrf_token, question="how many tasks are there?"):
    """POST the question (an AI job, run inline in tests) and read the
    job back the way the frontend does."""
    response = client.post(
        f"/api/v1/organizations/{organization_id}/ai-assistant/ask",
        json={"question": question},
        headers={"X-CSRF-Token": csrf_token},
    )
    if response.status_code != 202:
        return response, None
    job_id = response.get_json()["data"]["id"]
    job = client.get(f"/api/v1/organizations/{organization_id}/ai-jobs/{job_id}").get_json()["data"]
    return response, job


def _give_role(app, organization_id, email, role, status=MembershipStatus.ACTIVE):
    with app.app_context():
        user = db.session.query(User).filter_by(email=email.lower()).one()
        membership = Membership(organization_id=organization_id, user_id=user.id, role=role, status=status)
        db.session.add(membership)
        db.session.commit()
        return str(membership.id)


def test_unauthenticated_ask_request_returns_401(client):
    response = client.post(
        "/api/v1/organizations/00000000-0000-0000-0000-000000000000/ai-assistant/ask", json={"question": "hi"}
    )
    assert response.status_code == 401


def test_a_non_member_cannot_ask_a_foreign_organizations_assistant(client, app):
    owner_a_csrf = _register_and_login(client, "owner-assistant-a@example.com")
    org_a = _create_org(client, owner_a_csrf, name="Org A")
    owner_b_csrf = _register_and_login(client, "owner-assistant-b@example.com")
    _create_org(client, owner_b_csrf, name="Org B")

    response = client.post(
        f"/api/v1/organizations/{org_a['id']}/ai-assistant/ask",
        json={"question": "hi"},
        headers={"X-CSRF-Token": owner_b_csrf},
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    "role", [MembershipRole.MANAGER, MembershipRole.EMPLOYEE, MembershipRole.ACCOUNTANT, MembershipRole.CUSTOMER_SUPPORT]
)
def test_every_role_can_reach_the_endpoint_and_gets_a_clean_failure_without_an_api_key(client, app, role):
    """Every role has a non-NONE ANALYTICS_VIEW scope, so the route
    itself never 403s any role - confirmed here for all four non-Owner
    roles. No ANTHROPIC_API_KEY is configured in the test environment,
    so every role's job fails the same clean way (502 recorded on the
    job), proving the route-level gate passed before the AI call
    itself failed."""
    csrf_token = _register_and_login(client, f"owner-assistant-role-{role.value}@example.com")
    org = _create_org(client, csrf_token)
    other_email = f"other-assistant-role-{role.value}@example.com"
    other_csrf = _register_and_login(client, other_email)
    _give_role(app, org["id"], other_email, role)

    response, job = _ask(client, org["id"], other_csrf)

    assert response.status_code == 202
    assert job["status"] == "failed"
    assert job["error"]["status_code"] == 502
    assert job["error"]["code"] == "AI_ASSISTANT_FAILED"
    assert job["error"]["details"] == {"reason": "upstream_provider_error"}


def test_owner_can_reach_the_endpoint_and_gets_a_clean_failure_without_an_api_key(client, app):
    csrf_token = _register_and_login(client, "owner-assistant-clean@example.com")
    org = _create_org(client, csrf_token)

    response, job = _ask(client, org["id"], csrf_token)

    assert response.status_code == 202
    assert job["error"]["code"] == "AI_ASSISTANT_FAILED"


def test_ask_rejects_an_empty_question(client, app):
    csrf_token = _register_and_login(client, "owner-assistant-empty@example.com")
    org = _create_org(client, csrf_token)

    response = client.post(
        f"/api/v1/organizations/{org['id']}/ai-assistant/ask",
        json={"question": ""},
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 422


def test_ask_rejects_a_missing_question_field(client, app):
    csrf_token = _register_and_login(client, "owner-assistant-missing@example.com")
    org = _create_org(client, csrf_token)

    response = client.post(
        f"/api/v1/organizations/{org['id']}/ai-assistant/ask",
        json={},
        headers={"X-CSRF-Token": csrf_token},
    )

    assert response.status_code == 422


def test_ask_requires_csrf_token(client, app):
    csrf_token = _register_and_login(client, "owner-assistant-csrf@example.com")
    org = _create_org(client, csrf_token)

    response = client.post(f"/api/v1/organizations/{org['id']}/ai-assistant/ask", json={"question": "hi"})

    assert response.status_code == 403


class _AnsweringProvider:
    """Built lazily so the import stays inside the test, like the others."""

    @staticmethod
    def build():
        from app.ai.providers import AIProvider, AIToolCompletionResponse

        class _Provider(AIProvider):
            def complete(self, request, *, timeout_seconds):
                raise NotImplementedError

            def complete_with_tools(self, messages, *, system_prompt, tools, max_tokens, timeout_seconds):
                return AIToolCompletionResponse(
                    text="You have 0 active tasks this month.",
                    tool_uses=[],
                    model="claude-haiku-5-5",
                    input_tokens=1,
                    output_tokens=1,
                )

        return _Provider()


def test_ask_answers_for_real_with_a_fake_provider_end_to_end(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    csrf_token = _register_and_login(client, "owner-assistant-e2e@example.com")
    org = _create_org(client, csrf_token)

    response, job = _ask(client, org["id"], csrf_token, "how many active tasks do we have?")

    assert response.status_code == 202
    assert response.headers["Location"].endswith(f"/organizations/{org['id']}/ai-jobs/{job['id']}")
    assert job["kind"] == "assistant_answer"
    assert job["status"] == "succeeded"
    assert job["result"] == {"answer": "You have 0 active tasks this month."}
    assert job["error"] is None


# --- F11: the answer comes from a background job ------------------------------


def test_ask_queues_a_job_and_answers_202_without_calling_the_ai(client, app, monkeypatch):
    calls = []

    def _build():
        calls.append(1)
        return _AnsweringProvider.build()

    monkeypatch.setattr("app.ai.providers.build_default_provider", _build)
    app.config["AI_JOB_DISPATCH"] = "manual"
    csrf_token = _register_and_login(client, "owner-assistant-queued@example.com")
    org = _create_org(client, csrf_token)

    response, job = _ask(client, org["id"], csrf_token)

    assert response.status_code == 202
    assert job["status"] == "queued"
    assert job["result"] is None
    assert calls == []

    from app.ai_jobs.service import run_ai_job

    with app.app_context():
        run_ai_job(job["id"])
    finished = client.get(f"/api/v1/organizations/{org['id']}/ai-jobs/{job['id']}").get_json()["data"]
    assert finished["status"] == "succeeded"
    assert calls == [1]


def test_a_queued_job_counts_against_the_users_in_flight_limit(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    app.config["AI_JOB_DISPATCH"] = "manual"
    csrf_token = _register_and_login(client, "owner-assistant-busy@example.com")
    org = _create_org(client, csrf_token)

    first, _ = _ask(client, org["id"], csrf_token)
    second, _ = _ask(client, org["id"], csrf_token)

    assert first.status_code == 202
    assert second.status_code == 429
    assert second.get_json()["error"]["code"] == "AI_REQUEST_IN_PROGRESS"
    assert second.get_json()["error"]["details"] == {"scope": "user"}


def test_the_slot_is_released_when_the_job_finishes(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    csrf_token = _register_and_login(client, "owner-assistant-release@example.com")
    org = _create_org(client, csrf_token)

    first, _ = _ask(client, org["id"], csrf_token)
    second, job = _ask(client, org["id"], csrf_token)

    assert (first.status_code, second.status_code) == (202, 202)
    assert job["status"] == "succeeded"


def test_one_member_does_not_block_the_rest_of_the_organization(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    app.config["AI_JOB_DISPATCH"] = "manual"
    owner_csrf = _register_and_login(client, "owner-assistant-share@example.com")
    org = _create_org(client, owner_csrf)
    employee_email = "employee-assistant-share@example.com"
    employee_csrf = _register_and_login(client, employee_email)
    _give_role(app, org["id"], employee_email, MembershipRole.EMPLOYEE)

    employee_first, _ = _ask(client, org["id"], employee_csrf)
    employee_second, _ = _ask(client, org["id"], employee_csrf)
    owner_csrf = _login(client, "owner-assistant-share@example.com")
    owner_response, _ = _ask(client, org["id"], owner_csrf)

    assert employee_first.status_code == 202
    assert employee_second.status_code == 429
    assert owner_response.status_code == 202


def test_only_the_requester_can_read_a_job(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    owner_csrf = _register_and_login(client, "owner-assistant-private@example.com")
    org = _create_org(client, owner_csrf)
    colleague_email = "colleague-assistant-private@example.com"
    _register_and_login(client, colleague_email)
    _give_role(app, org["id"], colleague_email, MembershipRole.MANAGER)
    outsider_csrf = _register_and_login(client, "outsider-assistant-private@example.com")
    outsider_org = _create_org(client, outsider_csrf, name="Outsider")

    owner_csrf = _login(client, "owner-assistant-private@example.com")
    _, job = _ask(client, org["id"], owner_csrf)
    url = f"/api/v1/organizations/{org['id']}/ai-jobs/{job['id']}"
    assert client.get(url).status_code == 200

    _login(client, colleague_email)
    assert client.get(url).status_code == 404  # same organization, not the requester

    _login(client, "outsider-assistant-private@example.com")
    assert client.get(url).status_code == 404  # not a member
    # Nor through the outsider's own organization.
    assert client.get(f"/api/v1/organizations/{outsider_org['id']}/ai-jobs/{job['id']}").status_code == 404


def test_an_unknown_job_is_404_and_status_requires_login(client, app):
    csrf_token = _register_and_login(client, "owner-assistant-unknown@example.com")
    org = _create_org(client, csrf_token)

    assert client.get(f"/api/v1/organizations/{org['id']}/ai-jobs/{uuid.uuid4()}").status_code == 404
    client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token})
    assert client.get(f"/api/v1/organizations/{org['id']}/ai-jobs/{uuid.uuid4()}").status_code == 401


def test_a_finished_job_expires(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    csrf_token = _register_and_login(client, "owner-assistant-expiry@example.com")
    org = _create_org(client, csrf_token)

    _, job = _ask(client, org["id"], csrf_token)

    redis_client = app.config["AI_LIMITS_REDIS"]
    ttl = redis_client.ttl(f"flowdesk:ai:job:{job['id']}")
    assert 0 < ttl <= app.config["AI_JOB_RESULT_TTL_SECONDS"]
    redis_client.delete(f"flowdesk:ai:job:{job['id']}")
    assert client.get(f"/api/v1/organizations/{org['id']}/ai-jobs/{job['id']}").status_code == 404


def test_a_job_that_waited_too_long_fails_without_calling_the_ai(client, app, monkeypatch):
    calls = []
    monkeypatch.setattr("app.ai.providers.build_default_provider", lambda: calls.append(1))
    app.config["AI_JOB_DISPATCH"] = "manual"
    csrf_token = _register_and_login(client, "owner-assistant-stale@example.com")
    org = _create_org(client, csrf_token)
    _, job = _ask(client, org["id"], csrf_token)

    import app.ai_jobs.service as jobs

    real_now = jobs._now
    monkeypatch.setattr(jobs, "_now", lambda: real_now() + app.config["AI_JOB_MAX_QUEUE_SECONDS"] + 1)
    with app.app_context():
        jobs.run_ai_job(job["id"])
    monkeypatch.setattr(jobs, "_now", real_now)

    finished = client.get(f"/api/v1/organizations/{org['id']}/ai-jobs/{job['id']}").get_json()["data"]
    assert finished["status"] == "failed"
    assert finished["error"]["code"] == "AI_JOB_EXPIRED"
    assert calls == []


def test_a_job_is_run_only_once(client, app, monkeypatch):
    calls = []

    def _build():
        calls.append(1)
        return _AnsweringProvider.build()

    monkeypatch.setattr("app.ai.providers.build_default_provider", _build)
    app.config["AI_JOB_DISPATCH"] = "manual"
    csrf_token = _register_and_login(client, "owner-assistant-once@example.com")
    org = _create_org(client, csrf_token)
    _, job = _ask(client, org["id"], csrf_token)

    from app.ai_jobs.service import run_ai_job

    with app.app_context():
        run_ai_job(job["id"])
        run_ai_job(job["id"])

    assert calls == [1]


def test_a_member_removed_before_the_job_runs_gets_nothing(client, app, monkeypatch):
    calls = []
    monkeypatch.setattr("app.ai.providers.build_default_provider", lambda: calls.append(1))
    app.config["AI_JOB_DISPATCH"] = "manual"
    owner_csrf = _register_and_login(client, "owner-assistant-removed@example.com")
    org = _create_org(client, owner_csrf)
    employee_email = "employee-assistant-removed@example.com"
    employee_csrf = _register_and_login(client, employee_email)
    membership_id = _give_role(app, org["id"], employee_email, MembershipRole.EMPLOYEE)
    _, job = _ask(client, org["id"], employee_csrf)

    with app.app_context():
        membership = db.session.get(Membership, uuid.UUID(membership_id))
        membership.status = MembershipStatus.INACTIVE
        db.session.commit()

        from app.ai_jobs.service import run_ai_job

        run_ai_job(job["id"])
        stored = app.config["AI_LIMITS_REDIS"].get(f"flowdesk:ai:job:{job['id']}")

    assert b'"status": "failed"' in stored
    assert b'"NOT_FOUND"' in stored
    assert calls == []


def test_an_account_suspended_before_the_job_runs_gets_nothing(client, app, monkeypatch):
    from app.models import UserStatus

    calls = []
    monkeypatch.setattr("app.ai.providers.build_default_provider", lambda: calls.append(1))
    app.config["AI_JOB_DISPATCH"] = "manual"
    email = "owner-assistant-suspended@example.com"
    csrf_token = _register_and_login(client, email)
    org = _create_org(client, csrf_token)
    _, job = _ask(client, org["id"], csrf_token)

    with app.app_context():
        user = db.session.query(User).filter_by(email=email).one()
        user.status = UserStatus.SUSPENDED
        db.session.commit()

        from app.ai_jobs.service import run_ai_job

        run_ai_job(job["id"])
        stored = app.config["AI_LIMITS_REDIS"].get(f"flowdesk:ai:job:{job['id']}")

    assert b'"status": "failed"' in stored
    assert b'"UNAUTHENTICATED"' in stored
    assert calls == []


def test_queueing_fails_closed_when_the_broker_is_down(client, app, monkeypatch):
    import app.ai_jobs.service as jobs

    def _broken(job_id):
        raise ConnectionError("broker down")

    monkeypatch.setattr(jobs, "_dispatch", _broken)
    csrf_token = _register_and_login(client, "owner-assistant-broker@example.com")
    org = _create_org(client, csrf_token)

    first, _ = _ask(client, org["id"], csrf_token)
    monkeypatch.undo()
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    second, job = _ask(client, org["id"], csrf_token)

    assert first.status_code == 503
    assert first.get_json()["error"]["code"] == "AI_LIMITS_UNAVAILABLE"
    assert second.status_code == 202  # the failed attempt released its slot
    assert job["status"] == "succeeded"


# --- F13: budgets on the assistant --------------------------------------------


def _whole_budget_for_one_member(app, requests):
    app.config["AI_ORG_MONTHLY_REQUEST_BUDGET"] = requests
    app.config["AI_MEMBER_BUDGET_SHARE_PERCENT"] = 100
    app.config["AI_WEEKLY_REPORT_RESERVED_PERCENT"] = 0


def test_ask_is_refused_once_the_organization_budget_is_used_up(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    _whole_budget_for_one_member(app, 1)
    csrf_token = _register_and_login(client, "owner-assistant-budget@example.com")
    org = _create_org(client, csrf_token)

    first, first_job = _ask(client, org["id"], csrf_token, "hi")
    second, _ = _ask(client, org["id"], csrf_token, "hi again")

    assert first.status_code == 202
    assert first_job["status"] == "succeeded"
    assert second.status_code == 429
    assert second.get_json()["error"]["code"] == "AI_BUDGET_EXHAUSTED"


def test_one_member_cannot_spend_the_whole_organization_budget(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    app.config["AI_ORG_MONTHLY_REQUEST_BUDGET"] = 10
    app.config["AI_MEMBER_BUDGET_SHARE_PERCENT"] = 20
    owner_csrf = _register_and_login(client, "owner-assistant-member-share@example.com")
    org = _create_org(client, owner_csrf)
    employee_email = "employee-assistant-member-share@example.com"
    employee_csrf = _register_and_login(client, employee_email)
    _give_role(app, org["id"], employee_email, MembershipRole.EMPLOYEE)

    results = [_ask(client, org["id"], employee_csrf)[0] for _ in range(3)]
    owner_csrf = _login(client, "owner-assistant-member-share@example.com")
    owner_response, owner_job = _ask(client, org["id"], owner_csrf)

    assert [r.status_code for r in results] == [202, 202, 429]
    assert results[2].get_json()["error"]["details"]["scope"] == "member"
    assert owner_response.status_code == 202
    assert owner_job["status"] == "succeeded"


def test_one_organization_using_up_its_budget_does_not_affect_another(client, app, monkeypatch):
    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    _whole_budget_for_one_member(app, 1)
    attacker_csrf = _register_and_login(client, "owner-assistant-spender@example.com")
    attacker_org = _create_org(client, attacker_csrf, name="Spender")
    for _ in range(3):
        _ask(client, attacker_org["id"], attacker_csrf, "hi")

    victim_csrf = _register_and_login(client, "owner-assistant-victim@example.com")
    victim_org = _create_org(client, victim_csrf, name="Victim")
    response, job = _ask(client, victim_org["id"], victim_csrf, "hi")

    assert response.status_code == 202
    assert job["status"] == "succeeded"


def test_an_invalid_question_is_refused_without_spending_budget_or_a_slot(client, app, monkeypatch):
    from app.ai.limits import AIUsageContext, ai_budget_usage

    monkeypatch.setattr("app.ai.providers.build_default_provider", _AnsweringProvider.build)
    app.config["AI_JOB_DISPATCH"] = "manual"
    csrf_token = _register_and_login(client, "owner-assistant-invalid@example.com")
    org = _create_org(client, csrf_token)

    response = client.post(
        f"/api/v1/organizations/{org['id']}/ai-assistant/ask", json={}, headers={"X-CSRF-Token": csrf_token}
    )
    follow_up, _ = _ask(client, org["id"], csrf_token)

    assert response.status_code == 422
    assert follow_up.status_code == 202
    with app.app_context():
        organization = db.session.get(Organization, uuid.UUID(org["id"]))
        rows = ai_budget_usage(AIUsageContext.scheduled(organization))
        assert all(row["requests_used"] == 0 for row in rows)
