"""app/ai/limits.py: monthly AI budgets (requests and tokens, per
member / organization / creator / deployment), in-flight slots, the
deadline and the metering wrapper (findings F5, F11, F12, F13). Runs
against the per-app fakeredis server TestingConfig sets as
AI_LIMITS_REDIS, so nothing here touches a real Redis or the network."""

import uuid
from datetime import datetime, timezone

import pytest
import redis

from app.ai.limits import (
    AIBudgetExhaustedError,
    AIDeadline,
    AILimitsUnavailableError,
    AIRequestInProgressError,
    AIUsageContext,
    MeteredProvider,
    acquire_ai_slots,
    ai_budget_usage,
    ai_limit_api_error,
    budget_resets_at,
    charge_ai_preparation,
    check_ai_budget_available,
    refund_ai_call,
    release_ai_slots,
    reserve_ai_call,
    settle_ai_call,
)
from app.ai.providers import (
    AICompletionRequest,
    AICompletionResponse,
    AIDeadlineExceededError,
    AIProvider,
    AIProviderConnectionError,
    AIProviderTimeoutError,
    AIToolCompletionResponse,
    complete_with_retries,
)


class _CountingProvider(AIProvider):
    def __init__(self, error=None, input_tokens=1, output_tokens=1):
        self.calls = 0
        self.timeouts = []
        self._error = error
        self._tokens = (input_tokens, output_tokens)

    def complete(self, request, *, timeout_seconds):
        self.calls += 1
        self.timeouts.append(timeout_seconds)
        if self._error is not None:
            raise self._error
        return AICompletionResponse(
            text="ok", model="m", input_tokens=self._tokens[0], output_tokens=self._tokens[1]
        )

    def complete_with_tools(self, messages, *, system_prompt, tools, max_tokens, timeout_seconds):
        self.calls += 1
        return AIToolCompletionResponse(
            text="ok", tool_uses=[], model="m", input_tokens=self._tokens[0], output_tokens=self._tokens[1]
        )


_REQUEST = AICompletionRequest(system_prompt="s", user_prompt="u", max_tokens=10)


class _Org:
    def __init__(self, creator=None):
        self.id = uuid.uuid4()
        self.created_by_user_id = creator


@pytest.fixture(autouse=True)
def _creator_is_the_owner_of_record(monkeypatch):
    """These unit tests use stand-in organizations with no database rows,
    so the creator is taken as the owner of record here; the rule itself
    (`owner_of_record_id`) is tested against real rows in
    test_ai_reports_tasks.py."""
    monkeypatch.setattr("app.ai.limits.owner_of_record_id", lambda organization: organization.created_by_user_id)


def _configure(
    app,
    *,
    org_requests=100,
    org_tokens=10_000_000,
    member_percent=100,
    creator_requests=100_000,
    creator_tokens=100_000_000,
    ceiling=100_000,
    token_ceiling=1_000_000_000,
    weekly_reserve=0,
    deployment_reserve=0,
):
    app.config.update(
        AI_ORG_MONTHLY_REQUEST_BUDGET=org_requests,
        AI_ORG_MONTHLY_TOKEN_BUDGET=org_tokens,
        AI_MEMBER_BUDGET_SHARE_PERCENT=member_percent,
        AI_CREATOR_MONTHLY_REQUEST_BUDGET=creator_requests,
        AI_CREATOR_MONTHLY_TOKEN_BUDGET=creator_tokens,
        AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING=ceiling,
        AI_DEPLOYMENT_MONTHLY_TOKEN_CEILING=token_ceiling,
        AI_WEEKLY_REPORT_RESERVED_PERCENT=weekly_reserve,
        AI_DEPLOYMENT_SCHEDULED_RESERVED_PERCENT=deployment_reserve,
    )


def _used(usage, scope):
    return next(row for row in ai_budget_usage(usage) if row["scope"] == scope)


# --- request budgets ----------------------------------------------------------


def test_an_organization_budget_refuses_the_call_after_the_limit(app):
    _configure(app, org_requests=1)
    org = _Org()
    inner = _CountingProvider()
    with app.app_context():
        metered = MeteredProvider(inner, usage=AIUsageContext.scheduled(org))
        metered.complete(_REQUEST, timeout_seconds=5)
        with pytest.raises(AIBudgetExhaustedError) as exc_info:
            metered.complete(_REQUEST, timeout_seconds=5)

        assert exc_info.value.scope == "organization"
        assert inner.calls == 1


def test_a_refused_call_takes_nothing_from_any_bucket(app):
    _configure(app, org_requests=1)
    org = _Org(creator=uuid.uuid4())
    usage = AIUsageContext.scheduled(org)
    with app.app_context():
        reserve_ai_call(usage, 10)
        with pytest.raises(AIBudgetExhaustedError):
            reserve_ai_call(usage, 10)

        assert _used(usage, "organization")["requests_used"] == 1
        assert _used(usage, "creator")["requests_used"] == 1
        assert _used(usage, "deployment")["requests_used"] == 1
        assert _used(usage, "deployment")["tokens_used"] == 10


def test_one_organization_cannot_spend_another_organizations_budget(app):
    _configure(app, org_requests=2)
    attacker, victim = _Org(), _Org()
    with app.app_context():
        for _ in range(2):
            reserve_ai_call(AIUsageContext.scheduled(attacker), 1)
        with pytest.raises(AIBudgetExhaustedError):
            reserve_ai_call(AIUsageContext.scheduled(attacker), 1)

        reserve_ai_call(AIUsageContext.scheduled(victim), 1)


def test_the_deployment_ceiling_applies_across_organizations(app):
    _configure(app, ceiling=2)
    with app.app_context():
        reserve_ai_call(AIUsageContext.scheduled(_Org()), 1)
        reserve_ai_call(AIUsageContext.scheduled(_Org()), 1)
        with pytest.raises(AIBudgetExhaustedError) as exc_info:
            reserve_ai_call(AIUsageContext.scheduled(_Org()), 1)

        assert exc_info.value.scope == "deployment"


def test_budgets_are_per_calendar_month(app):
    _configure(app, org_requests=1)
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        reserve_ai_call(usage, 1, now=datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc))
        reserve_ai_call(usage, 1, now=datetime(2026, 12, 1, 0, 30, tzinfo=timezone.utc))
        with pytest.raises(AIBudgetExhaustedError):
            reserve_ai_call(usage, 1, now=datetime(2026, 12, 15, tzinfo=timezone.utc))


def test_budget_resets_at_is_the_start_of_next_month():
    assert budget_resets_at(datetime(2026, 12, 25, tzinfo=timezone.utc)) == datetime(2027, 1, 1, tzinfo=timezone.utc)
    assert budget_resets_at(datetime(2026, 3, 1, tzinfo=timezone.utc)) == datetime(2026, 4, 1, tzinfo=timezone.utc)


# --- member share, creator budget, weekly headroom ------------------------------


def test_one_member_can_spend_only_their_share_of_the_organization_budget(app):
    _configure(app, org_requests=10, member_percent=20)
    org = _Org()
    greedy, other = uuid.uuid4(), uuid.uuid4()
    with app.app_context():
        for _ in range(2):
            reserve_ai_call(AIUsageContext.for_member(org, greedy), 1)
        with pytest.raises(AIBudgetExhaustedError) as exc_info:
            reserve_ai_call(AIUsageContext.for_member(org, greedy), 1)
        assert exc_info.value.scope == "member"

        # Another member, and the weekly report, still have budget.
        reserve_ai_call(AIUsageContext.for_member(org, other), 1)
        reserve_ai_call(AIUsageContext.scheduled(org), 1)


def test_interactive_use_leaves_the_weekly_report_headroom(app):
    _configure(app, org_requests=10, weekly_reserve=20)
    org = _Org()
    with app.app_context():
        for _ in range(8):
            reserve_ai_call(AIUsageContext.for_member(org, None), 1)
        with pytest.raises(AIBudgetExhaustedError):
            reserve_ai_call(AIUsageContext.for_member(org, None), 1)

        reserve_ai_call(AIUsageContext.scheduled(org), 1)
        reserve_ai_call(AIUsageContext.scheduled(org), 1)
        with pytest.raises(AIBudgetExhaustedError):
            reserve_ai_call(AIUsageContext.scheduled(org), 1)


def test_interactive_use_leaves_the_deployment_slice_for_weekly_reports(app):
    _configure(app, ceiling=10, deployment_reserve=50)
    with app.app_context():
        for _ in range(5):
            reserve_ai_call(AIUsageContext.for_member(_Org(), None), 1)
        with pytest.raises(AIBudgetExhaustedError) as exc_info:
            reserve_ai_call(AIUsageContext.for_member(_Org(), None), 1)
        assert exc_info.value.scope == "deployment"

        reserve_ai_call(AIUsageContext.scheduled(_Org()), 1)


def test_organizations_of_one_creator_share_the_creator_budget(app):
    _configure(app, org_requests=100, creator_requests=3)
    creator = uuid.uuid4()
    first, second = _Org(creator), _Org(creator)
    with app.app_context():
        reserve_ai_call(AIUsageContext.scheduled(first), 1)
        reserve_ai_call(AIUsageContext.scheduled(second), 1)
        reserve_ai_call(AIUsageContext.scheduled(second), 1)
        with pytest.raises(AIBudgetExhaustedError) as exc_info:
            reserve_ai_call(AIUsageContext.scheduled(first), 1)
        assert exc_info.value.scope == "creator"

        reserve_ai_call(AIUsageContext.scheduled(_Org(uuid.uuid4())), 1)


# --- token budgets --------------------------------------------------------------


def test_a_call_whose_token_estimate_does_not_fit_is_refused(app):
    _configure(app, org_tokens=1000)
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        reserve_ai_call(usage, 900)
        with pytest.raises(AIBudgetExhaustedError):
            reserve_ai_call(usage, 200)
        assert _used(usage, "organization")["tokens_used"] == 900


def test_settle_replaces_the_estimate_with_real_usage(app):
    _configure(app)
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        reservation = reserve_ai_call(usage, 500)
        settle_ai_call(reservation, 120)
        assert _used(usage, "organization")["tokens_used"] == 120
        assert _used(usage, "deployment")["tokens_used"] == 120

        reservation = reserve_ai_call(usage, 100)
        settle_ai_call(reservation, 0)  # no usage reported: the estimate stays
        assert _used(usage, "organization")["tokens_used"] == 220


def test_metered_provider_charges_the_real_token_usage(app):
    _configure(app)
    usage = AIUsageContext.scheduled(_Org())
    inner = _CountingProvider(input_tokens=300, output_tokens=45)
    with app.app_context():
        MeteredProvider(inner, usage=usage).complete(_REQUEST, timeout_seconds=5)
        MeteredProvider(inner, usage=usage).complete_with_tools(
            [{"role": "user", "content": "q"}], system_prompt="s", tools=[], max_tokens=10, timeout_seconds=5
        )
        row = _used(usage, "organization")
        assert (row["requests_used"], row["tokens_used"]) == (2, 690)


def test_check_budget_available_refuses_when_tokens_are_nearly_used(app):
    _configure(app, org_tokens=1000)
    app.config["AI_MAX_TOKENS"] = 200
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        check_ai_budget_available(usage)
        reserve_ai_call(usage, 850)
        with pytest.raises(AIBudgetExhaustedError):
            check_ai_budget_available(usage)
        assert _used(usage, "organization")["requests_used"] == 1


def test_check_budget_available_needs_room_for_every_call_of_a_report(app):
    """A report is two calls: one request left must refuse it up front,
    before the first (finance) call is paid for."""
    from app.ai.limits import REPORT_AI_CALLS

    _configure(app, org_requests=3)
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        check_ai_budget_available(usage, min_requests=REPORT_AI_CALLS)
        reserve_ai_call(usage, 10, requests=2)
        check_ai_budget_available(usage)  # one call still fits
        with pytest.raises(AIBudgetExhaustedError):
            check_ai_budget_available(usage, min_requests=REPORT_AI_CALLS)
        assert _used(usage, "organization")["requests_used"] == 2


# --- refunds and failures -------------------------------------------------------


def test_a_connection_failure_is_refunded_but_a_timeout_is_not(app):
    _configure(app)
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        with pytest.raises(AIProviderConnectionError):
            MeteredProvider(_CountingProvider(error=AIProviderConnectionError("refused")), usage=usage).complete(
                _REQUEST, timeout_seconds=5
            )
        assert _used(usage, "organization")["requests_used"] == 0
        assert _used(usage, "organization")["tokens_used"] == 0

        with pytest.raises(AIProviderTimeoutError):
            MeteredProvider(_CountingProvider(error=AIProviderTimeoutError("slow")), usage=usage).complete(
                _REQUEST, timeout_seconds=5
            )
        assert _used(usage, "organization")["requests_used"] == 1
        assert _used(usage, "organization")["tokens_used"] > 0


def test_refund_never_goes_below_zero(app):
    _configure(app)
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        reservation = reserve_ai_call(usage, 5)
        refund_ai_call(reservation)
        refund_ai_call(reservation)
        assert _used(usage, "organization")["requests_used"] == 0
        assert _used(usage, "organization")["tokens_used"] == 0


def test_redis_errors_fail_closed(app, monkeypatch):
    _configure(app)

    class _Broken:
        def __getattr__(self, name):
            def fail(*args, **kwargs):
                raise redis.ConnectionError("down")

            return fail

    app.config["AI_LIMITS_REDIS"] = _Broken()
    with app.app_context():
        with pytest.raises(AILimitsUnavailableError):
            reserve_ai_call(AIUsageContext.scheduled(_Org()), 1)
        with pytest.raises(AILimitsUnavailableError):
            check_ai_budget_available(AIUsageContext.scheduled(_Org()))
        with pytest.raises(AILimitsUnavailableError):
            acquire_ai_slots(uuid.uuid4(), uuid.uuid4())


# --- deadline -------------------------------------------------------------------


def test_metered_provider_clamps_each_attempt_to_the_time_left(app):
    _configure(app)
    clock = [100.0]
    deadline = AIDeadline(10, clock=lambda: clock[0])
    inner = _CountingProvider()
    with app.app_context():
        metered = MeteredProvider(inner, usage=AIUsageContext.scheduled(_Org()), deadline=deadline)
        clock[0] = 104.0
        metered.complete(_REQUEST, timeout_seconds=30)

        assert inner.timeouts == [6.0]


def test_an_expired_deadline_is_not_retried_and_sends_nothing(app):
    _configure(app)
    clock = [0.0]
    deadline = AIDeadline(5, clock=lambda: clock[0])
    usage = AIUsageContext.scheduled(_Org())
    inner = _CountingProvider()
    with app.app_context():
        metered = MeteredProvider(inner, usage=usage, deadline=deadline)
        clock[0] = 5.0
        with pytest.raises(AIDeadlineExceededError):
            complete_with_retries(metered, _REQUEST, max_retries=2, sleep_fn=lambda _: None)

        assert inner.calls == 0
        assert _used(usage, "deployment")["requests_used"] == 0


# --- in-flight slots ------------------------------------------------------------


def test_a_user_holds_one_slot_at_a_time(app):
    user_id = uuid.uuid4()
    with app.app_context():
        acquire_ai_slots(user_id, uuid.uuid4())
        with pytest.raises(AIRequestInProgressError) as exc_info:
            acquire_ai_slots(user_id, uuid.uuid4())
        assert exc_info.value.scope == "user"


def test_one_member_cannot_fill_the_organizations_slots(app):
    app.config["AI_MAX_IN_FLIGHT_PER_ORGANIZATION"] = 3
    org_id = uuid.uuid4()
    busy_member = uuid.uuid4()
    with app.app_context():
        acquire_ai_slots(busy_member, org_id)
        with pytest.raises(AIRequestInProgressError):
            acquire_ai_slots(busy_member, org_id)
        # Two other members still get in.
        acquire_ai_slots(uuid.uuid4(), org_id)
        acquire_ai_slots(uuid.uuid4(), org_id)
        with pytest.raises(AIRequestInProgressError) as exc_info:
            acquire_ai_slots(uuid.uuid4(), org_id)
        assert exc_info.value.scope == "organization"


def test_a_refused_slot_request_holds_nothing(app):
    app.config["AI_MAX_IN_FLIGHT_PER_ORGANIZATION"] = 1
    org_id = uuid.uuid4()
    user_id = uuid.uuid4()
    with app.app_context():
        acquire_ai_slots(uuid.uuid4(), org_id)
        with pytest.raises(AIRequestInProgressError):
            acquire_ai_slots(user_id, org_id)
        # The user's own slot was given back when the org slot was refused.
        acquire_ai_slots(user_id, uuid.uuid4())


def test_released_slots_can_be_taken_again(app):
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    with app.app_context():
        slots = acquire_ai_slots(user_id, org_id)
        release_ai_slots(slots)
        acquire_ai_slots(user_id, org_id)


def test_release_never_deletes_a_slot_now_held_by_someone_else(app):
    user_id, org_id = uuid.uuid4(), uuid.uuid4()
    with app.app_context():
        stale = acquire_ai_slots(user_id, org_id)
        client = app.config["AI_LIMITS_REDIS"]
        for key in stale.keys:  # the stale holder's slots expired...
            client.delete(key)
        fresh = acquire_ai_slots(user_id, org_id)  # ...and a new job took them
        release_ai_slots(stale)

        for key in fresh.keys:
            assert client.get(key) == fresh.token.encode()
        with pytest.raises(AIRequestInProgressError):
            acquire_ai_slots(user_id, uuid.uuid4())


def test_slots_expire_on_their_own(app):
    user_id = uuid.uuid4()
    with app.app_context():
        slots = acquire_ai_slots(user_id, uuid.uuid4())
        ttl = app.config["AI_LIMITS_REDIS"].ttl(slots.keys[0])
        assert 0 < ttl <= app.config["AI_JOB_MAX_QUEUE_SECONDS"] + app.config["AI_JOB_DEADLINE_SECONDS"] + 30


# --- HTTP mapping ---------------------------------------------------------------


def test_limit_errors_map_to_documented_api_errors(app):
    with app.app_context():
        busy = ai_limit_api_error(AIRequestInProgressError("busy", scope="user"))
        exhausted = ai_limit_api_error(AIBudgetExhaustedError("used up", scope="member"))
        unavailable = ai_limit_api_error(AILimitsUnavailableError("down", scope="deployment"))

    assert (busy.status_code, busy.code, busy.details) == (429, "AI_REQUEST_IN_PROGRESS", {"scope": "user"})
    assert (exhausted.status_code, exhausted.code) == (429, "AI_BUDGET_EXHAUSTED")
    assert exhausted.details["scope"] == "member"
    assert "resets_at" in exhausted.details
    assert (unavailable.status_code, unavailable.code) == (503, "AI_LIMITS_UNAVAILABLE")


# --- preparation charge --------------------------------------------------------


def test_the_preparation_charge_takes_tokens_but_no_request(app):
    _configure(app)
    app.config["AI_PREPARATION_TOKEN_CHARGE"] = 500
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        charge_ai_preparation(usage)

        assert _used(usage, "organization")["requests_used"] == 0
        assert _used(usage, "organization")["tokens_used"] == 500


def test_the_preparation_charge_is_refused_once_the_tokens_are_used_up(app):
    _configure(app, org_tokens=600)
    app.config["AI_PREPARATION_TOKEN_CHARGE"] = 500
    usage = AIUsageContext.scheduled(_Org())
    with app.app_context():
        charge_ai_preparation(usage)
        with pytest.raises(AIBudgetExhaustedError) as exc_info:
            charge_ai_preparation(usage)

        assert exc_info.value.scope == "organization"
        assert _used(usage, "organization")["tokens_used"] == 500
