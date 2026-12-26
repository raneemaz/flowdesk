from datetime import datetime, timezone

from sqlalchemy import DateTime, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, validates

from app.extensions import db
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class PendingRegistration(UUIDPrimaryKeyMixin, TimestampMixin, db.Model):
    """A sign-up waiting for its email link to be confirmed (Section 35
    open decision #2: email verification required before use).

    Email-first: sign-up takes only the address. The name and password
    are chosen on the confirmation page, by whoever opens the link - which
    can only be someone with access to the inbox. So every link that
    reaches an inbox is one its owner can use, whoever asked for it.

    At most one row per address (unique email). While it is valid, asking
    again (sign-up or resend, by anyone) re-sends the SAME link instead of
    minting a new one, so nobody can use up or invalidate the owner's
    link. The emailed token is derived from token_seed with the app's
    SECRET_KEY (app/auth/email_tokens.py); only its SHA-256 is used for
    lookup, so a database dump alone yields no usable link. Confirming
    deletes the row (single use); it expires after
    EMAIL_VERIFICATION_TOKEN_HOURS.
    """

    __tablename__ = "pending_registrations"
    __table_args__ = (
        UniqueConstraint("email", name="uq_pending_registrations_email"),
        UniqueConstraint("token_hash", name="uq_pending_registrations_token_hash"),
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False)
    # SHA-256 hex of the emailed token - never the token itself.
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    # Random per-row value the token is derived from (with SECRET_KEY),
    # so the same link can be re-sent without storing it.
    token_seed: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)

    @validates("email")
    def _normalize_email(self, key, value):
        normalized = (value or "").strip().lower()
        if not normalized:
            raise ValueError("email must not be empty")
        return normalized

    @property
    def is_expired(self) -> bool:
        return self.expires_at <= datetime.now(timezone.utc)

    def __repr__(self) -> str:
        return f"<PendingRegistration {self.email}>"
