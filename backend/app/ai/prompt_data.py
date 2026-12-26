"""What of an organization's metrics is allowed into an AI prompt
(security finding F19: prompt injection through member-typed text, and
unbounded data making each paid call larger).

Two consumers: the weekly report (`app.ai.service`, via
`build_prompt_snapshot`) and the assistant's tool results
(`app.ai_assistant.tools`, via `revenue_series_for_prompt`,
`cap_rows_by_activity` and `clip_text`). Neither changes what is
stored or what the analytics API returns - only what the model sees.

Rules:
- **Member-typed text stays out of the weekly-report prompt.**
  Employee and department names become labels ("Employee #1",
  "Department #2"); `app.ai.service` maps the labels back to the real
  names in the finished report. Payment method and reference are
  dropped. What free text remains (the organization's name) goes into
  a delimited data block the system prompt marks as untrusted.
- **Rows are capped.** At most `MAX_EMPLOYEE_ROWS` employees and
  `MAX_DEPARTMENT_ROWS` departments (the most active ones), with an
  "omitted" summary carrying the count and the summed figures of the
  rest, so totals stay right.
- **Revenue over long periods is bucketed.** Daily up to
  `DAILY_MAX_SPAN_DAYS`, weekly up to `WEEKLY_MAX_SPAN_DAYS`, monthly
  beyond, then at most `MAX_REVENUE_BUCKETS` buckets (the most recent),
  with the count and amount of the older ones summed. A custom period
  of any length therefore yields a bounded prompt."""

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

MAX_EMPLOYEE_ROWS = 50
MAX_DEPARTMENT_ROWS = 50
MAX_REVENUE_BUCKETS = 60
MAX_RECENT_PAYMENTS = 10
MAX_NAME_CHARS = 100
DAILY_MAX_SPAN_DAYS = 62
WEEKLY_MAX_SPAN_DAYS = 728  # 104 weeks

_EMPLOYEE_COUNT_FIELDS = ("assigned_tasks", "completed_tasks", "overdue_tasks")
_DEPARTMENT_COUNT_FIELDS = ("active_tasks", "completed_tasks", "overdue_tasks", "request_volume")


def clip_text(value: Any, limit: int = MAX_NAME_CHARS) -> Any:
    if not isinstance(value, str):
        return value
    return value if len(value) <= limit else value[: limit - 1] + "\u2026"


def _as_date(value) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _as_decimal(value) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _activity(row: dict, fields: tuple[str, ...]) -> int:
    return sum(int(row.get(field) or 0) for field in fields)


def cap_rows_by_activity(rows: list[dict], limit: int, fields: tuple[str, ...]) -> tuple[list[dict], dict | None]:
    """Keeps the `limit` most active rows (stable for ties) and returns a
    summary of the rest - `{"count": n, <field>: sum, ...}` - or None."""
    if len(rows) <= limit:
        return list(rows), None
    ranked = sorted(rows, key=lambda row: _activity(row, fields), reverse=True)
    kept, rest = ranked[:limit], ranked[limit:]
    omitted: dict[str, Any] = {"count": len(rest)}
    for field in fields:
        omitted[field] = sum(int(row.get(field) or 0) for row in rest)
    return kept, omitted


def _bucket_start(day: date, granularity: str) -> date:
    if granularity == "day":
        return day
    if granularity == "week":
        offset = day.weekday()
        return day - timedelta(days=offset) if day.toordinal() - offset >= 1 else date.min
    return day.replace(day=1)


def revenue_series_for_prompt(rows: list[dict], period_start, period_end) -> dict[str, Any]:
    """`rows` are `{"date", "amount"}` (date objects or ISO strings,
    Decimal or string amounts), one per day that had a payment."""
    start, end = _as_date(period_start), _as_date(period_end)
    span_days = (end - start).days + 1
    if span_days <= DAILY_MAX_SPAN_DAYS:
        granularity = "day"
    elif span_days <= WEEKLY_MAX_SPAN_DAYS:
        granularity = "week"
    else:
        granularity = "month"

    buckets: dict[date, Decimal] = {}
    for row in rows:
        key = _bucket_start(_as_date(row["date"]), granularity)
        buckets[key] = buckets.get(key, Decimal("0")) + _as_decimal(row["amount"])

    ordered = sorted(buckets.items())
    older, recent = ordered[:-MAX_REVENUE_BUCKETS], ordered[-MAX_REVENUE_BUCKETS:]
    return {
        "granularity": granularity,
        "buckets": [{"period_start": key.isoformat(), "amount": str(amount)} for key, amount in recent],
        "older_buckets_omitted": len(older),
        "older_buckets_amount": str(sum((amount for _, amount in older), Decimal("0"))),
    }


def revenue_series_by_currency(rows: list[dict], period_start, period_end) -> dict[str, dict[str, Any]]:
    """F-01: `revenue_series_for_prompt` per currency. `rows` carry a
    `"currency"` key; amounts in different currencies are never put in
    the same bucket."""
    by_currency: dict[str, list[dict]] = {}
    for row in rows:
        by_currency.setdefault(row.get("currency") or "UNKNOWN", []).append(row)
    return {
        currency: revenue_series_for_prompt(currency_rows, period_start, period_end)
        for currency, currency_rows in sorted(by_currency.items())
    }


def _pseudonymize_employees(rows: list[dict], labels: dict[str, str]) -> tuple[list[dict], dict | None]:
    kept, omitted = cap_rows_by_activity(rows, MAX_EMPLOYEE_ROWS, _EMPLOYEE_COUNT_FIELDS)
    result = []
    for index, row in enumerate(kept, start=1):
        label = f"Employee #{index}"
        if isinstance(row.get("name"), str):
            labels[label] = clip_text(row["name"], MAX_NAME_CHARS)
        result.append(
            {
                "employee": label,
                "assigned_tasks": row.get("assigned_tasks"),
                "completed_tasks": row.get("completed_tasks"),
                "overdue_tasks": row.get("overdue_tasks"),
                "completion_rate": row.get("completion_rate"),
                "avg_completion_time_hours": row.get("avg_completion_time_hours"),
            }
        )
    return result, omitted


def _pseudonymize_departments(rows: list[dict], labels: dict[str, str]) -> tuple[list[dict], dict | None]:
    kept, omitted = cap_rows_by_activity(rows, MAX_DEPARTMENT_ROWS, _DEPARTMENT_COUNT_FIELDS)
    result = []
    counter = 0
    for row in kept:
        if row.get("department_id") is None:
            label = "No department"
        else:
            counter += 1
            label = f"Department #{counter}"
            if isinstance(row.get("department_name"), str):
                labels[label] = clip_text(row["department_name"], MAX_NAME_CHARS)
        result.append({"department": label, **{field: row.get(field) for field in _DEPARTMENT_COUNT_FIELDS}})
    return result, omitted


def _finance_for_prompt(finance: dict) -> dict:
    prompt = {key: value for key, value in finance.items() if key not in ("recent_payments", "revenue_by_day")}
    if isinstance(finance.get("recent_payments"), list):
        prompt["recent_payments"] = [
            {
                "payment_date": payment.get("payment_date"),
                "amount": payment.get("amount"),
                "currency": payment.get("currency"),
            }
            for payment in finance["recent_payments"][:MAX_RECENT_PAYMENTS]
        ]
    if isinstance(finance.get("revenue_by_day"), list) and finance.get("period_start") and finance.get("period_end"):
        prompt["revenue_over_time_by_currency"] = revenue_series_by_currency(
            finance["revenue_by_day"], finance["period_start"], finance["period_end"]
        )
    return prompt


def build_prompt_snapshot(metrics_snapshot: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Returns (what the weekly-report model may see, label -> real name).
    Keys this module doesn't know are passed through unchanged."""
    labels: dict[str, str] = {}
    prompt = dict(metrics_snapshot)

    if isinstance(metrics_snapshot.get("employees"), list):
        prompt["employees"], omitted = _pseudonymize_employees(metrics_snapshot["employees"], labels)
        if omitted:
            prompt["employees_omitted"] = omitted
    if isinstance(metrics_snapshot.get("departments"), list):
        prompt["departments"], omitted = _pseudonymize_departments(metrics_snapshot["departments"], labels)
        if omitted:
            prompt["departments_omitted"] = omitted
    if isinstance(metrics_snapshot.get("finance"), dict):
        prompt["finance"] = _finance_for_prompt(metrics_snapshot["finance"])

    return prompt, labels
