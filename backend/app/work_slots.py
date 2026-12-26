"""Admission control for CPU-heavy request work: invoice PDF renders and
logo image processing (security report F4/F16).

Production runs 2 sync gunicorn workers (backend/Dockerfile). Heavy work
must never occupy both, and no single user or organization may make it
unavailable to other tenants. Three mechanisms, all in Redis (the same
instance as sessions, so counts are shared by every worker):

1. **Slots.** Before heavy work a request takes one slot in each pool it
   names; if any pool is full it is refused at once (it never waits,
   which would itself hold a worker). Pools used:
   - `global` - HEAVY_WORK_MAX_CONCURRENT slots (default 1), shared by
     PDF renders and logo processing. With 2 workers and 1 slot, at least
     one worker is always free for the rest of the API.
   - `pdf-user:<id>` / `pdf-org:<id>` - 1 slot each: one user, or one
     organization, renders at most one PDF at a time.
   - `logo-user:<id>` - 1 slot: one logo processed at a time per user.
   A slot is a key set with NX and an expiry (HEAVY_WORK_SLOT_SECONDS,
   above the render timeout and gunicorn's 60 s), so a worker killed
   mid-job frees it when the key expires. Release is an atomic
   compare-and-delete (a Lua script; a WATCH/MULTI transaction where the
   server has no Lua, e.g. fakeredis without lupa in tests), so a late
   release can never delete a slot that expired and was taken by someone
   else.
2. **Heavy-work-seconds budget**, shared by PDF renders and logo
   processing. Each user and each organization may spend at most
   INVOICE_PDF_RENDER_BUDGET_SECONDS (default 60) of wall-clock heavy
   work per INVOICE_PDF_RENDER_BUDGET_WINDOW_SECONDS (default 600); the
   names are historical, the budget covers both kinds of work. With one
   global slot, a single user or organization can therefore hold it for
   at most ~10% of the time (plus one job's overshoot), however they loop
   or alternate between renders and uploads - a job that hits its time
   limit costs its full duration, so slow inputs exhaust the budget
   fastest. Refused with 429 PDF_RENDER_BUDGET_EXCEEDED or
   LOGO_PROCESSING_BUDGET_EXCEEDED.
3. **A hard time limit per job** - both run in a killable child process
   (app.child_process): render_html_to_pdf after
   INVOICE_PDF_RENDER_TIMEOUT_SECONDS, logo processing after
   ORG_LOGO_PROCESS_TIMEOUT_SECONDS.

Accepted residual risk: the budget is per account and per organization,
so about ten coordinated accounts in ten organizations, each spending its
own ~10%, could keep the single global slot busy and make PDFs and logo
uploads answer 503 for everyone else (the rest of the API is unaffected:
the second worker stays free). Required email verification and Turnstile
on sign-up make each extra account cost something; raising
HEAVY_WORK_MAX_CONCURRENT with more workers, or moving rendering to a
queue, removes it. The analytics PDF exports (app/analytics/export.py,
pre-existing finding F15) still render in-process and are not covered by
this module.
"""

import math
import secrets
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from flask import current_app
from redis.exceptions import ResponseError, WatchError

from app.errors import APIError

_SLOT_KEY_PREFIX = "flowdesk:heavy-slot:"
_BUDGET_KEY_PREFIX = "flowdesk:render-seconds:"

_RELEASE_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


@dataclass(frozen=True)
class SlotPool:
    name: str
    size: int
    busy_error: Callable[[], APIError]


def _redis():
    return current_app.config["SESSION_REDIS"]


def _text(value) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def slot_ttl_seconds() -> int:
    ttl = int(current_app.config.get("HEAVY_WORK_SLOT_SECONDS", 75))
    timeout = max(
        float(current_app.config.get("INVOICE_PDF_RENDER_TIMEOUT_SECONDS", 20)),
        float(current_app.config.get("ORG_LOGO_PROCESS_TIMEOUT_SECONDS", 10)),
    )
    return max(ttl, math.ceil(timeout) + 30)


def global_pool(busy_error: Callable[[], APIError]) -> SlotPool:
    size = max(1, int(current_app.config.get("HEAVY_WORK_MAX_CONCURRENT", 1)))
    return SlotPool("global", size, busy_error)


def release_slot(client, key: str, token: str) -> None:
    """Deletes `key` only if it still holds `token`, atomically."""
    try:
        client.eval(_RELEASE_LUA, 1, key, token)
        return
    except (ResponseError, ImportError, NotImplementedError):
        pass  # no Lua on this server: same compare-and-delete as a transaction
    with client.pipeline() as pipe:
        try:
            pipe.watch(key)
            current = pipe.get(key)
            if current is not None and _text(current) == token:
                pipe.multi()
                pipe.delete(key)
                pipe.execute()
            else:
                pipe.unwatch()
        except WatchError:
            pass  # the key changed under us, so it is no longer ours


def _try_acquire(client, pool: SlotPool, token: str, ttl: int) -> str | None:
    for index in range(pool.size):
        key = f"{_SLOT_KEY_PREFIX}{pool.name}:{index}"
        if client.set(key, token, nx=True, ex=ttl):
            return key
    return None


@contextmanager
def heavy_work_slots(pools: list[SlotPool]):
    """Takes one slot in every pool (in order) or raises the first full
    pool's error, releasing whatever was already taken."""
    client = _redis()
    token = secrets.token_hex(16)
    ttl = slot_ttl_seconds()
    held: list[str] = []
    try:
        for pool in pools:
            key = _try_acquire(client, pool, token, ttl)
            if key is None:
                raise pool.busy_error()
            held.append(key)
        yield
    finally:
        for key in reversed(held):
            release_slot(client, key, token)


def _budget_window() -> tuple[int, int]:
    window = max(1, int(current_app.config.get("INVOICE_PDF_RENDER_BUDGET_WINDOW_SECONDS", 600)))
    return window, int(time.time() // window)


def _budget_key(scope: str, window_index: int) -> str:
    return f"{_BUDGET_KEY_PREFIX}{scope}:{window_index}"


def render_budget_remaining(scope: str) -> float:
    budget = float(current_app.config.get("INVOICE_PDF_RENDER_BUDGET_SECONDS", 60))
    _, index = _budget_window()
    spent = _redis().get(_budget_key(scope, index))
    return budget - (float(_text(spent)) if spent is not None else 0.0)


def charge_render_seconds(scope: str, seconds: float) -> None:
    window, index = _budget_window()
    key = _budget_key(scope, index)
    client = _redis()
    client.incrbyfloat(key, max(0.0, seconds))
    client.expire(key, window * 2)


def _check_budget(scopes: list[str], code: str, what: str) -> None:
    for scope in scopes:
        if render_budget_remaining(scope) <= 0:
            window, _ = _budget_window()
            raise APIError(
                f"{what} is paused for a few minutes because of how much PDF generation and logo "
                f"processing was done recently. Try again within {window // 60} minutes.",
                status_code=429,
                code=code,
            )


@contextmanager
def _charged(scopes: list[str]):
    started = time.monotonic()
    try:
        yield
    finally:
        elapsed = time.monotonic() - started
        for scope in scopes:
            charge_render_seconds(scope, elapsed)


@contextmanager
def pdf_render_admission(user_id, organization_id):
    """Budget check, then the user/org/global slots; on exit (success,
    timeout or error) the elapsed wall-clock time is charged to both the
    user's and the organization's budget, then the slots are released."""
    scopes = [f"user:{user_id}", f"org:{organization_id}"]
    _check_budget(scopes, "PDF_RENDER_BUDGET_EXCEEDED", "PDF generation")

    pools = [
        SlotPool(
            f"pdf-user:{user_id}",
            1,
            lambda: APIError(
                "Your previous PDF is still being generated. Try again in a few seconds.",
                status_code=429,
                code="PDF_RENDER_IN_PROGRESS",
            ),
        ),
        SlotPool(
            f"pdf-org:{organization_id}",
            1,
            lambda: APIError(
                "Another PDF for this organization is being generated. Try again in a few seconds.",
                status_code=503,
                code="PDF_RENDER_BUSY",
            ),
        ),
        global_pool(
            lambda: APIError(
                "PDF generation is busy right now. Try again in a few seconds.",
                status_code=503,
                code="PDF_RENDER_BUSY",
            )
        ),
    ]
    with heavy_work_slots(pools), _charged(scopes):
        yield


@contextmanager
def logo_processing_admission(user_id, organization_id):
    """Budget check (the same per-user/per-organization heavy-work budget
    as PDF renders), then one logo at a time per user plus the shared
    global slot; the elapsed time is charged to both budgets on exit."""
    scopes = [f"user:{user_id}", f"org:{organization_id}"]
    _check_budget(scopes, "LOGO_PROCESSING_BUDGET_EXCEEDED", "Logo uploading")
    busy = lambda: APIError(  # noqa: E731
        "Another upload is being processed right now. Try again in a few seconds.",
        status_code=503,
        code="LOGO_PROCESSING_BUSY",
    )
    with heavy_work_slots([SlotPool(f"logo-user:{user_id}", 1, busy), global_pool(busy)]), _charged(scopes):
        yield
