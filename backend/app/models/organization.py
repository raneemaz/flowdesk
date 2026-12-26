import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.config import API_PREFIX
from app.extensions import db
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, db.Model):
    """A business workspace. Required-field policy per Section 35 open
    decision #1: name and slug are always required; currency and
    timezone are required but default to USD/UTC so creation is never
    blocked by them; everything else is optional and fillable later in
    settings (logo, contact info, date format).

    The logo is an uploaded image (`logo_image`, an OrganizationLogo
    row), never a URL. The old free-text logo URL column is kept, renamed
    to `legacy_logo_url`, only so an owner can see what they had set and
    re-upload it: nothing renders or fetches it (security report F4/F16).
    """

    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    # Auto-generation from name (with collision handling) is FD-013's
    # job (business logic for creating an org) - this model only
    # enforces the column's own data-integrity invariants: normalized
    # format and uniqueness.
    slug: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    # Read-only leftover of the retired "logo URL" setting (migration
    # 3c9e5b7a1d42). Never rendered, never fetched; cleared when the
    # organization uploads or removes a logo.
    legacy_logo_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="USD", server_default="USD")
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC", server_default="UTC")
    date_format: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Who created the organization - what the per-user organization cap
    # (MAX_ORGANIZATIONS_PER_USER) counts, rather than Owner memberships,
    # which invitations and role changes can also grant. Also groups
    # organizations for the weekly AI job's fair-share order. Internal:
    # not part of to_public_dict(). SET NULL keeps the organization if
    # the account is ever deleted.
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # passive_deletes=True: let the DB's ON DELETE CASCADE (migration)
    # handle removing memberships when an org is deleted, instead of
    # SQLAlchemy loading every child row first just to delete it one by
    # one. cascade="all, delete-orphan" still applies for explicit
    # in-session manipulation (e.g. removing an item from the list).
    memberships = relationship(
        "Membership", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    invitations = relationship(
        "Invitation", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    departments = relationship(
        "Department", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    employee_profiles = relationship(
        "EmployeeProfile", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    tasks = relationship("Task", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True)
    customers = relationship(
        "Customer", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    customer_requests = relationship(
        "CustomerRequest", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    invoices = relationship(
        "Invoice", back_populates="organization", cascade="all, delete-orphan", passive_deletes=True
    )
    # selectin: one extra small query per batch of organizations (never a
    # join, so no FOR UPDATE / outer-join interaction); the image bytes
    # themselves are a deferred column and are only read by the PDF
    # renderer and the GET .../logo endpoint.
    logo_image = relationship(
        "OrganizationLogo", uselist=False, lazy="selectin", cascade="all, delete-orphan", passive_deletes=True
    )

    @validates("name")
    def _normalize_name(self, key, value):
        normalized = (value or "").strip()
        if not normalized:
            raise ValueError("name must not be empty")
        return normalized

    @validates("slug")
    def _normalize_slug(self, key, value):
        normalized = (value or "").strip().lower()
        if not normalized:
            raise ValueError("slug must not be empty")
        if not all(c.isalnum() or c == "-" for c in normalized):
            raise ValueError("slug may only contain lowercase letters, digits, and hyphens")
        return normalized

    @validates("currency")
    def _normalize_currency(self, key, value):
        normalized = (value or "").strip().upper()
        if len(normalized) != 3:
            raise ValueError("currency must be a 3-letter ISO 4217 code")
        return normalized

    def to_public_dict(self) -> dict:
        return {
            "id": str(self.id),
            "name": self.name,
            "slug": self.slug,
            "logo": self.logo_path,
            "legacy_logo_url": self.legacy_logo_url,
            "email": self.email,
            "phone": self.phone,
            "address": self.address,
            "currency": self.currency,
            "timezone": self.timezone,
            "date_format": self.date_format,
            "created_at": self.created_at.isoformat(),
        }

    @property
    def logo_path(self) -> str | None:
        """API path of the stored logo (GET /organizations/{id}/logo), with
        a content-hash version so browsers can cache it safely, or None
        when no logo has been uploaded."""
        if self.logo_image is None:
            return None
        return f"{API_PREFIX}/organizations/{self.id}/logo?v={self.logo_image.sha256[:16]}"

    def __repr__(self) -> str:
        return f"<Organization {self.slug}>"
