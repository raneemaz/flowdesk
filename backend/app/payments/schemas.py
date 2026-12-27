from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.limits import FREE_TEXT_MAX_LENGTH


class CreatePaymentRequest(BaseModel):
    """FD-043: body for POST .../invoices/{invoice_id}/payments.
    `idempotency_key` is required, not optional - an idempotency
    scheme only works if every caller actually participates in it (see
    Payment.idempotency_key's own model docstring). `amount` must be
    strictly positive - a zero or negative "payment" isn't one."""

    model_config = ConfigDict(extra="forbid")

    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    payment_date: date
    method: str = Field(min_length=1, max_length=50)
    reference: str | None = Field(default=None, max_length=255)
    notes: str | None = Field(default=None, max_length=FREE_TEXT_MAX_LENGTH)
    idempotency_key: str = Field(min_length=1, max_length=255)


class ListPaymentsQuery(BaseModel):
    """Query-string params for GET .../invoices/{invoice_id}/payments."""

    model_config = ConfigDict(extra="forbid")

    page: int = Field(default=1, ge=1)
    per_page: int = Field(default=20, ge=1, le=100)


class VoidPaymentRequest(BaseModel):
    """F-03 (decision D2): body for POST .../payments/{payment_id}/void.
    The reason is required: a void must say why it happened."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_must_not_be_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("A reason is required to void a payment.")
        return stripped
