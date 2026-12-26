"""AI spending and capacity limits (Section 35 open decisions #11 and
#12, decided by the product owner; security findings F5, F11, F12, F13).

**Monthly budgets** (`reserve_ai_call` / `settle_ai_call` /
`refund_ai_call`). Every call actually sent to Anthropic - each attempt,
retries and assistant tool rounds included, from the weekly job or from
an interactive AI job - is metered twice, per calendar month (UTC):
one *request* unit, and its *tokens* (the reply's input + output token
usage). Each call draws on several buckets at once, and is refused if
any of them would go over:

- **member** - the asking member's share of their organization's budget
  (`AI_MEMBER_BUDGET_SHARE_PERCENT`, default 20%). Interactive calls
  only. One member - whatever their role - can therefore never spend
  the whole organization budget and lock everyone else out.
- **organization** - `AI_ORG_MONTHLY_REQUEST_BUDGET` /
  `AI_ORG_MONTHLY_TOKEN_BUDGET`. Only that organization's own calls
  spend it, so one tenant never uses up another tenant's AI.
- **creator** (the *account budget*, per owner of record) - every
  organization whose owner of record is the same account shares
  `AI_CREATOR_MONTHLY_REQUEST_BUDGET` / `AI_CREATOR_MONTHLY_TOKEN_BUDGET`
  (default twice the organization budget), so creating, or being handed,
  many organizations does not multiply what one account can spend.
- **deployment** - `AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING` /
  `AI_DEPLOYMENT_MONTHLY_TOKEN_CEILING`, a safety net for the whole
  bill. Reaching it stops AI for everyone until the month ends, which is
  why it sits far above normal use and why the buckets above exist.

**Headroom for the weekly report**: interactive calls may only use
`100 - AI_WEEKLY_REPORT_RESERVED_PERCENT` percent (default 90%) of the
organization and creator buckets and `100 -
AI_DEPLOYMENT_SCHEDULED_RESERVED_PERCENT` percent (default 80%) of the
deployment ceiling; the rest is left for the scheduled weekly report,
which may use the whole bucket.

**How a call is charged.** Before sending, `reserve_ai_call` takes one
request unit and an *estimate* of the call's tokens (prompt length / 3
plus `max_tokens`) from every bucket with an atomic Redis `INCRBY`; if
any bucket goes over, everything it took is given back at once and the
call is refused (`AIBudgetExhaustedError`), so a refused call costs
nothing and concurrent calls can never push a counter past its limit.
When the reply arrives, `settle_ai_call` replaces the estimate with the
real usage the provider reported. An attempt that provably never left
this server (`AIProviderConnectionError`) is refunded in full
(`refund_ai_call`); any other failure keeps its estimate charged, since
the provider may have billed it.

**In-flight slots** (`acquire_ai_slots` / `release_ai_slots`).
Interactive AI work runs as background jobs on the Celery worker
(`app.ai_jobs`), never inside the gunicorn request workers. A job holds
one slot for its user (`AI_MAX_IN_FLIGHT_PER_USER`, default 1) and one
for its organization (`AI_MAX_IN_FLIGHT_PER_ORGANIZATION`, default 3)
from the moment it is queued until it finishes - Redis `SET NX EX` keys
that expire on their own if a worker dies. Because one member holds at
most one organization slot, a single member can't fill the
organization's slots. Releasing is an atomic compare-and-delete
(`WATCH`/`MULTI`), so a slot that expired and was taken by another job
is never deleted by the job that used to hold it.

**Deadline** (`AIDeadline` + `MeteredProvider` + `limit_statement_time`):
an AI job gets one overall time limit (`AI_JOB_DEADLINE_SECONDS`), and
each weekly report its own (`AI_SCHEDULED_REPORT_DEADLINE_SECONDS`). The
database work that prepares the AI input - the report's metrics
snapshot, the assistant's tool queries - runs under a transaction-local
PostgreSQL `statement_timeout` for the time left; every provider
attempt's timeout is clamped to the time left, and
`app.ai.providers._send_anthropic_request` enforces it across all reads.

**Preparation charge** (`charge_ai_preparation`): building a snapshot or
running an assistant tool costs `AI_PREPARATION_TOKEN_CHARGE` tokens
(no request unit) up front, never refunded, so a job that does the
database work and then fails is not free.

**Account budget** (the `creator` bucket, `AI_CREATOR_MONTHLY_*`) is per
*owner of record* (`owner_of_record_id`): the organization's creator
while still an active Owner, otherwise its longest-standing active
Owner, otherwise none. Each account's owned-of-record organizations
share one account budget.

Redis errors fail closed (`AILimitsUnavailableError`): with no way to
check a budget, no paid call is made."""

import json
import math
import secrets
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

import redis
from flask import current_app

from app.ai.providers import (
    AICompletionRequest,
    AICompletionResponse,
    AIDeadlineExceededError,
    AIProvider,
    AIProviderConnectionError,
    AIToolCompletionResponse,
    AIToolDefinition,
)
from app.errors import APIError

_KEY_PREFIX = "flowdesk:ai"
# Counters outlive their month by a little, then Redis drops them.
_BUDGET_KEY_TTL_SECONDS = 40 * 24 * 3600
# Don't start a provider attempt with less time than this left.
_MIN_ATTEMPT_SECONDS = 1.0
# Token estimate for a call before its real usage is known: roughly one
# token per 3 characters of prompt (JSON and English both average more
# characters per token than that), plus the reply's own max_tokens.
_ESTIMATE_CHARS_PER_TOKEN = 3
_ESTIMATE_OVERHEAD_TOKENS = 50

SCOPE_MEMBER = "member"
SCOPE_ORGANIZATION = "organization"
SCOPE_CREATOR = "creator"
SCOPE_DEPLOYMENT = "deployment"

_EXHAUSTED_MESSAGES = {
    SCOPE_MEMBER: "You have used your share of this organization's AI allowance for this month.",
    SCOPE_ORGANIZATION: "This organization has used all of its AI allowance for this month.",
    SCOPE_CREATOR: (
        "The organizations owned by this organization's owner have used all of their AI allowance "
        "for this month."
    ),
    SCOPE_DEPLOYMENT: "FlowDesk has reached its AI capacity for this month.",
}


class AILimitError(Exception):
    """Base class. Deliberately NOT an `AIProviderError`: the report and
    assistant services only wrap provider errors, so a limit refusal
    propagates unchanged to the job runner or weekly job, which reports
    it as such."""

    def __init__(self, message: str, *, scope: str):
        super().__init__(message)
        self.message = message
        self.scope = scope


class AIBudgetExhaustedError(AILimitError):
    """`scope` is "member", "organization", "creator" or "deployment"."""


class AIRequestInProgressError(AILimitError):
    """`scope` is "user" or "organization"."""


class AILimitsUnavailableError(AILimitError):
    """Redis (or the job queue) could not be reached; nothing was sent
    to the provider."""


def _redis():
    return current_app.config["AI_LIMITS_REDIS"]


def _month_label(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime("%Y-%m")


def budget_resets_at(now: datetime | None = None) -> datetime:
    """Start of the next calendar month in UTC, when every budget resets."""
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if current.month == 12:
        return datetime(current.year + 1, 1, 1, tzinfo=timezone.utc)
    return datetime(current.year, current.month + 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class AIUsageContext:
    """Whose budgets a call draws on. `interactive` calls (AI jobs a
    member started) also draw on that member's share and leave the
    weekly-report headroom alone; scheduled calls (the weekly job) may
    use the whole organization, creator and deployment buckets."""

    organization_id: uuid.UUID
    account_user_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    interactive: bool = False

    @classmethod
    def scheduled(cls, organization) -> "AIUsageContext":
        return cls(
            organization_id=organization.id,
            account_user_id=owner_of_record_id(organization),
            interactive=False,
        )

    @classmethod
    def for_member(cls, organization, user_id: uuid.UUID | None) -> "AIUsageContext":
        return cls(
            organization_id=organization.id,
            account_user_id=owner_of_record_id(organization),
            user_id=user_id,
            interactive=True,
        )


def owner_of_record_id(organization) -> uuid.UUID | None:
    """The account whose account budget (the `creator` bucket,
    `AI_CREATOR_MONTHLY_*`) this organization's AI draws on - its *owner
    of record*:

    1. its creator, while that account is an active user with an active
       Owner membership in it;
    2. otherwise its longest-standing active Owner who is an active user
       (earliest `joined_at`, then membership id);
    3. otherwise none - the organization uses only its own, member and
       deployment buckets.

    So a creator who has left (or been demoted, or deactivated) no
    longer shares a bucket with the organization, and handing ownership
    to another account just moves the organization into that account's
    bucket: however many organizations one account owns of record, they
    share one account budget."""
    from app.extensions import db
    from app.models import Membership, MembershipRole, MembershipStatus, User, UserStatus

    active_owners = (
        db.session.query(Membership.user_id)
        .join(User, User.id == Membership.user_id)
        .filter(
            Membership.organization_id == organization.id,
            Membership.role == MembershipRole.OWNER,
            Membership.status == MembershipStatus.ACTIVE,
            User.status == UserStatus.ACTIVE,
        )
    )
    creator_id = getattr(organization, "created_by_user_id", None)
    if creator_id is not None and active_owners.filter(Membership.user_id == creator_id).first() is not None:
        return creator_id
    first_owner = active_owners.order_by(Membership.joined_at.asc(), Membership.id.asc()).first()
    return first_owner[0] if first_owner is not None else None


@dataclass(frozen=True)
class _Bucket:
    scope: str
    key_base: str
    request_limit: int
    token_limit: int

    @property
    def request_key(self) -> str:
        return f"{self.key_base}:requests"

    @property
    def token_key(self) -> str:
        return f"{self.key_base}:tokens"


def _share(limit: int, percent: float) -> int:
    return max(int(math.floor(limit * percent / 100.0)), 0)


def _buckets(usage: AIUsageContext, month: str) -> list[_Bucket]:
    config = current_app.config
    org_requests = int(config["AI_ORG_MONTHLY_REQUEST_BUDGET"])
    org_tokens = int(config["AI_ORG_MONTHLY_TOKEN_BUDGET"])
    interactive_part = 100.0 - float(config["AI_WEEKLY_REPORT_RESERVED_PERCENT"])
    deployment_part = 100.0 - float(config["AI_DEPLOYMENT_SCHEDULED_RESERVED_PERCENT"])

    def part(limit: int, percent: float) -> int:
        return _share(limit, percent) if usage.interactive else limit

    buckets: list[_Bucket] = []
    if usage.interactive and usage.user_id is not None:
        member_percent = float(config["AI_MEMBER_BUDGET_SHARE_PERCENT"])
        buckets.append(
            _Bucket(
                SCOPE_MEMBER,
                f"{_KEY_PREFIX}:budget:member:{usage.organization_id}:{usage.user_id}:{month}",
                _share(org_requests, member_percent),
                _share(org_tokens, member_percent),
            )
        )
    buckets.append(
        _Bucket(
            SCOPE_ORGANIZATION,
            f"{_KEY_PREFIX}:budget:org:{usage.organization_id}:{month}",
            part(org_requests, interactive_part),
            part(org_tokens, interactive_part),
        )
    )
    if usage.account_user_id is not None:
        buckets.append(
            _Bucket(
                SCOPE_CREATOR,
                f"{_KEY_PREFIX}:budget:creator:{usage.account_user_id}:{month}",
                part(int(config["AI_CREATOR_MONTHLY_REQUEST_BUDGET"]), interactive_part),
                part(int(config["AI_CREATOR_MONTHLY_TOKEN_BUDGET"]), interactive_part),
            )
        )
    buckets.append(
        _Bucket(
            SCOPE_DEPLOYMENT,
            f"{_KEY_PREFIX}:budget:deployment:{month}",
            part(int(config["AI_DEPLOYMENT_MONTHLY_REQUEST_CEILING"]), deployment_part),
            part(int(config["AI_DEPLOYMENT_MONTHLY_TOKEN_CEILING"]), deployment_part),
        )
    )
    return buckets


@dataclass
class AIReservation:
    """What `reserve_ai_call` took, so it can be settled or refunded."""

    month: str
    estimated_tokens: int
    requests: int = 1
    request_keys: list[str] = field(default_factory=list)
    token_keys: list[str] = field(default_factory=list)


def _exhausted(scope: str) -> AIBudgetExhaustedError:
    return AIBudgetExhaustedError(_EXHAUSTED_MESSAGES[scope], scope=scope)


def _give_back(client, request_keys: list[str], token_keys: list[str], tokens: int, requests: int = 1) -> None:
    for key in request_keys:
        if requests and client.decrby(key, requests) < 0:
            client.set(key, 0, keepttl=True)
    for key in token_keys:
        if tokens and client.decrby(key, tokens) < 0:
            client.set(key, 0, keepttl=True)


def reserve_ai_call(
    usage: AIUsageContext, estimated_tokens: int, *, requests: int = 1, now: datetime | None = None
) -> AIReservation:
    """Takes `requests` request units (one per Anthropic call; zero for a
    preparation charge) and `estimated_tokens` from every bucket `usage`
    draws on, or raises `AIBudgetExhaustedError` having taken nothing
    (see the module docstring)."""
    month = _month_label(now)
    estimated_tokens = max(int(estimated_tokens), 0)
    reservation = AIReservation(month=month, estimated_tokens=estimated_tokens, requests=requests)
    client = _redis()
    try:
        for bucket in _buckets(usage, month):
            requests_used = client.incrby(bucket.request_key, requests)
            client.expire(bucket.request_key, _BUDGET_KEY_TTL_SECONDS)
            reservation.request_keys.append(bucket.request_key)
            tokens_used = client.incrby(bucket.token_key, estimated_tokens)
            client.expire(bucket.token_key, _BUDGET_KEY_TTL_SECONDS)
            reservation.token_keys.append(bucket.token_key)
            if requests_used > bucket.request_limit or tokens_used > bucket.token_limit:
                _give_back(client, reservation.request_keys, reservation.token_keys, estimated_tokens, requests)
                raise _exhausted(bucket.scope)
    except redis.RedisError as exc:
        try:
            _give_back(client, reservation.request_keys, reservation.token_keys, estimated_tokens, requests)
        except redis.RedisError:
            pass
        raise AILimitsUnavailableError("AI usage limits could not be checked.", scope=SCOPE_DEPLOYMENT) from exc
    return reservation


def settle_ai_call(reservation: AIReservation, actual_tokens: int) -> None:
    """Replaces the reservation's token estimate with the real usage.
    A reply that reported no usage keeps the estimate. Best effort: a
    Redis failure here leaves the estimate charged."""
    if actual_tokens <= 0:
        return
    delta = int(actual_tokens) - reservation.estimated_tokens
    if delta == 0:
        return
    client = _redis()
    for key in reservation.token_keys:
        try:
            if client.incrby(key, delta) < 0:
                client.set(key, 0, keepttl=True)
        except redis.RedisError:
            pass


def refund_ai_call(reservation: AIReservation) -> None:
    """Gives back everything a reservation took, for an attempt that
    was never sent. Best effort."""
    try:
        _give_back(
            _redis(),
            reservation.request_keys,
            reservation.token_keys,
            reservation.estimated_tokens,
            reservation.requests,
        )
    except redis.RedisError:
        pass


# A report is two Anthropic calls: the finance section, then the
# finance-free rest (spec Section 35 #9).
REPORT_AI_CALLS = 2


def check_ai_budget_available(
    usage: AIUsageContext, *, min_requests: int = 1, min_tokens: int | None = None
) -> None:
    """Raises `AIBudgetExhaustedError` (taking nothing) when a bucket
    `usage` draws on has fewer than `min_requests` requests left or
    fewer than `min_tokens` tokens left (default `AI_MAX_TOKENS` per
    request) - the cheap check made before queueing an AI job and
    before each weekly report. A report passes `REPORT_AI_CALLS`, so a
    budget with room for only its first call is refused up front rather
    than paying for the finance call and then failing."""
    if min_tokens is None:
        min_tokens = int(current_app.config["AI_MAX_TOKENS"]) * min_requests
    client = _redis()
    try:
        for bucket in _buckets(usage, _month_label()):
            requests_used = int(client.get(bucket.request_key) or 0)
            tokens_used = int(client.get(bucket.token_key) or 0)
            if bucket.request_limit - requests_used < min_requests or bucket.token_limit - tokens_used < min_tokens:
                raise _exhausted(bucket.scope)
    except redis.RedisError as exc:
        raise AILimitsUnavailableError("AI usage limits could not be checked.", scope=SCOPE_DEPLOYMENT) from exc


def ai_budget_usage(usage: AIUsageContext) -> list[dict]:
    """Used and limit per bucket this month (for tests, logs and
    operators' alerting)."""
    client = _redis()
    rows = []
    for bucket in _buckets(usage, _month_label()):
        rows.append(
            {
                "scope": bucket.scope,
                "requests_used": int(client.get(bucket.request_key) or 0),
                "request_limit": bucket.request_limit,
                "tokens_used": int(client.get(bucket.token_key) or 0),
                "token_limit": bucket.token_limit,
            }
        )
    return rows


def charge_ai_preparation(usage: AIUsageContext) -> None:
    """Charges the fixed `AI_PREPARATION_TOKEN_CHARGE` tokens (no
    request unit) for the database work done to prepare AI input - a
    report's metrics snapshot or one assistant tool call - before any
    Anthropic call is made, so a job that does that work and then fails
    or times out is not free. Never refunded. Raises
    `AIBudgetExhaustedError` (charging nothing) when it doesn't fit."""
    reserve_ai_call(usage, int(current_app.config["AI_PREPARATION_TOKEN_CHARGE"]), requests=0)


# --- in-flight slots -------------------------------------------------------


@dataclass
class AISlots:
    token: str
    keys: list[str]


def _try_acquire(client, base_key: str, slots: int, token: str, ttl: int) -> str | None:
    for index in range(max(slots, 1)):
        key = f"{base_key}:{index}"
        if client.set(key, token, nx=True, ex=ttl):
            return key
    return None


def _compare_and_delete(client, key: str, token: str) -> None:
    """Deletes `key` only if it still holds `token`, atomically: WATCH
    makes the MULTI/EXEC fail if the key changed after it was read. (The
    same guarantee as a Lua compare-and-delete script, and it also runs
    on fakeredis without the optional Lua runtime.)"""
    with client.pipeline() as pipe:
        for _ in range(5):
            try:
                pipe.watch(key)
                if pipe.get(key) not in (token, token.encode()):
                    pipe.unwatch()
                    return
                pipe.multi()
                pipe.delete(key)
                pipe.execute()
                return
            except redis.WatchError:
                continue


def release_ai_slots(slots: AISlots | None) -> None:
    if slots is None:
        return
    client = _redis()
    for key in slots.keys:
        try:
            _compare_and_delete(client, key, slots.token)
        except redis.RedisError:
            pass  # the key expires on its own


def acquire_weekly_report_lock(organization_id, period_start) -> AISlots | None:
    """One generation at a time per (organization, period): a Redis
    `SET NX EX` lock that expires after the scheduled-report deadline
    plus 60 s even if the worker dies. Returns the lock (release it with
    `release_ai_slots`), or None when another run already holds it.
    Raises `AILimitsUnavailableError` when Redis can't be reached."""
    key = f"{_KEY_PREFIX}:weekly-report-lock:{organization_id}:{period_start.isoformat()}"
    token = secrets.token_hex(16)
    ttl = int(current_app.config["AI_SCHEDULED_REPORT_DEADLINE_SECONDS"]) + 60
    try:
        if not _redis().set(key, token, nx=True, ex=ttl):
            return None
    except redis.RedisError as exc:
        raise AILimitsUnavailableError("AI usage limits could not be checked.", scope=SCOPE_DEPLOYMENT) from exc
    return AISlots(token=token, keys=[key])


def ai_slot_ttl_seconds() -> int:
    """How long a slot (and an unfinished job record) lives: the longest
    a job may wait in the queue plus its deadline plus a margin, so a
    dead worker's slot frees itself."""
    config = current_app.config
    return int(config["AI_JOB_MAX_QUEUE_SECONDS"] + config["AI_JOB_DEADLINE_SECONDS"] + 30)


def acquire_ai_slots(user_id: uuid.UUID, organization_id: uuid.UUID) -> AISlots:
    """Takes one in-flight slot for the user and one for the
    organization, or raises `AIRequestInProgressError` holding nothing."""
    config = current_app.config
    ttl = ai_slot_ttl_seconds()
    slots = AISlots(token=secrets.token_hex(16), keys=[])
    client = _redis()
    try:
        user_key = _try_acquire(
            client, f"{_KEY_PREFIX}:inflight:user:{user_id}", config["AI_MAX_IN_FLIGHT_PER_USER"], slots.token, ttl
        )
        if user_key is None:
            raise AIRequestInProgressError("You already have an AI request running.", scope="user")
        slots.keys.append(user_key)
        org_key = _try_acquire(
            client,
            f"{_KEY_PREFIX}:inflight:org:{organization_id}",
            config["AI_MAX_IN_FLIGHT_PER_ORGANIZATION"],
            slots.token,
            ttl,
        )
        if org_key is None:
            raise AIRequestInProgressError(
                "This organization already has the maximum number of AI requests running.", scope="organization"
            )
        slots.keys.append(org_key)
    except AIRequestInProgressError:
        release_ai_slots(slots)
        raise
    except redis.RedisError as exc:
        release_ai_slots(slots)
        raise AILimitsUnavailableError("AI usage limits could not be checked.", scope=SCOPE_DEPLOYMENT) from exc
    return slots


# --- deadline and metering -------------------------------------------------


class AIDeadline:
    """One overall time limit for an AI job."""

    def __init__(self, seconds: float, *, clock=time.monotonic):
        self._clock = clock
        self._expires_at = clock() + seconds

    def remaining(self) -> float:
        return self._expires_at - self._clock()

    def expired(self) -> bool:
        return self.remaining() < _MIN_ATTEMPT_SECONDS

    @classmethod
    def for_ai_job(cls) -> "AIDeadline":
        return cls(current_app.config["AI_JOB_DEADLINE_SECONDS"])

    @classmethod
    def for_scheduled_report(cls) -> "AIDeadline":
        return cls(current_app.config["AI_SCHEDULED_REPORT_DEADLINE_SECONDS"])


# Statement timeout for database work done while a deadline runs out,
# and the fixed one used to store a result once the AI call is done.
_RESULT_STATEMENT_TIMEOUT_MS = 10_000


def _set_local_statement_timeout(milliseconds: int) -> None:
    from sqlalchemy import text

    from app.extensions import db

    if db.engine.dialect.name != "postgresql":
        return
    # set_config(..., true) is SET LOCAL: it ends with the current
    # transaction and never leaks to a pooled connection's next user.
    db.session.execute(
        text("SELECT set_config('statement_timeout', :value, true)"), {"value": f"{max(int(milliseconds), 1)}ms"}
    )


def limit_statement_time(deadline: "AIDeadline | None") -> None:
    """Keeps the database work that follows (in this transaction) inside
    `deadline`: snapshot queries, assistant tool queries. Raises
    `AIDeadlineExceededError` if the time is already up."""
    if deadline is None:
        return
    remaining = deadline.remaining()
    if remaining < _MIN_ATTEMPT_SECONDS:
        raise AIDeadlineExceededError("The AI request ran out of time.")
    _set_local_statement_timeout(int(remaining * 1000))


def allow_result_statement_time() -> None:
    """Lets the final write (storing a generated report) run even if the
    deadline is nearly spent - bounded at a fixed 10 seconds."""
    _set_local_statement_timeout(_RESULT_STATEMENT_TIMEOUT_MS)


def _estimate_tokens(char_count: int, max_tokens: int) -> int:
    return int(math.ceil(char_count / _ESTIMATE_CHARS_PER_TOKEN)) + int(max_tokens) + _ESTIMATE_OVERHEAD_TOKENS


def _tool_definitions_chars(tools: list[AIToolDefinition]) -> int:
    return sum(len(t.name) + len(t.description) + len(json.dumps(t.input_schema)) for t in tools)


class MeteredProvider(AIProvider):
    """Wraps the real provider so that every attempt - including each of
    the retries and each assistant tool round - first checks the
    deadline (if any), then reserves one request and the call's
    estimated tokens from every bucket `usage` draws on, and settles the
    real token usage afterwards. Applied wherever FlowDesk builds its
    default provider for a real organization (`app.ai.service`,
    `app.ai_assistant.service`), so the weekly job and AI jobs share the
    same budgets."""

    def __init__(self, inner: AIProvider, *, usage: AIUsageContext, deadline: AIDeadline | None = None):
        self._inner = inner
        self._usage = usage
        self._deadline = deadline

    def _prepare(self, timeout_seconds: float, estimated_tokens: int) -> tuple[float, AIReservation]:
        if self._deadline is not None:
            remaining = self._deadline.remaining()
            if remaining < _MIN_ATTEMPT_SECONDS:
                raise AIDeadlineExceededError("The AI request ran out of time.")
            timeout_seconds = min(timeout_seconds, remaining)
        reservation = reserve_ai_call(self._usage, estimated_tokens)
        return timeout_seconds, reservation

    def complete(self, request: AICompletionRequest, *, timeout_seconds: float) -> AICompletionResponse:
        estimate = _estimate_tokens(len(request.system_prompt) + len(request.user_prompt), request.max_tokens)
        timeout, reservation = self._prepare(timeout_seconds, estimate)
        try:
            response = self._inner.complete(request, timeout_seconds=timeout)
        except AIProviderConnectionError:
            refund_ai_call(reservation)
            raise
        settle_ai_call(reservation, response.input_tokens + response.output_tokens)
        return response

    def complete_with_tools(
        self,
        messages: list[dict],
        *,
        system_prompt: str,
        tools: list[AIToolDefinition],
        max_tokens: int,
        timeout_seconds: float,
    ) -> AIToolCompletionResponse:
        chars = len(system_prompt) + len(json.dumps(messages, default=str)) + _tool_definitions_chars(tools)
        timeout, reservation = self._prepare(timeout_seconds, _estimate_tokens(chars, max_tokens))
        try:
            response = self._inner.complete_with_tools(
                messages, system_prompt=system_prompt, tools=tools, max_tokens=max_tokens, timeout_seconds=timeout
            )
        except AIProviderConnectionError:
            refund_ai_call(reservation)
            raise
        settle_ai_call(reservation, response.input_tokens + response.output_tokens)
        return response


def ai_limit_error_body(exc: AILimitError) -> tuple[int, str, str, dict]:
    """(HTTP status, code, message, details) for a limit refusal - used
    both for an immediate refusal when queueing a job and for a job that
    failed on a limit."""
    if isinstance(exc, AIRequestInProgressError):
        return 429, "AI_REQUEST_IN_PROGRESS", exc.message, {"scope": exc.scope}
    if isinstance(exc, AIBudgetExhaustedError):
        return (
            429,
            "AI_BUDGET_EXHAUSTED",
            exc.message,
            {"scope": exc.scope, "resets_at": budget_resets_at().isoformat()},
        )
    return 503, "AI_LIMITS_UNAVAILABLE", "AI features are temporarily unavailable. Try again shortly.", {}


def ai_limit_api_error(exc: AILimitError) -> APIError:
    status_code, code, message, details = ai_limit_error_body(exc)
    return APIError(message, status_code=status_code, code=code, details=details or None)
