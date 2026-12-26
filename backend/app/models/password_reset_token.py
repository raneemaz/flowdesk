import uuid
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class PasswordResetToken(UUIDPrimaryKeyMixin, TimestampMixin, db.Model):
    """An emailed password-reset link (POST /auth/request-password-reset).

    One row per user at most. While it is valid, asking again re-sends
    the SAME link (derived from token_seed with SECRET_KEY, like
    PendingRegistration), so repeated requests by anyone can't invalidate
    the link already in the owner's inbox. Only the SHA-256 of the token
    is used for lookup. Using it deletes the row (single use); it
    expires after PASSWORD_RESET_TOKEN_MINUTES (60 by default).
    """

    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_password_reset_tokens_user_id"),
        UniqueConstraint("token_hash", name="uq_password_reset_tokens_token_hash"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    token_seed: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)

    @property
    def is_expired(self) -> bool:
        return self.expires_at <= datetime.now(timezone.utc)

    def __repr__(self) -> str:
        return f"<PasswordResetToken user={self.user_id}>"
