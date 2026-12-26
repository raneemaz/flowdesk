import uuid

from sqlalchemy import CheckConstraint, ForeignKey, Integer, LargeBinary, String
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.extensions import db
from app.models.base import TimestampMixin

# The only image types an organization logo can be stored as. Uploads are
# decoded and re-encoded into one of these by app.organizations.logo, so
# nothing else (SVG, GIF, WebP, ...) ever reaches the PDF renderer.
LOGO_CONTENT_TYPES = ("image/png", "image/jpeg")


class OrganizationLogo(TimestampMixin, db.Model):
    """An organization's invoice logo, stored once at upload time.

    Invoice PDFs used to fetch a tenant-set URL on every render (security
    report findings F4/F16): a slow or hostile host could hold a worker
    for the whole fetch. The logo is now uploaded, validated and
    re-encoded once (app.organizations.logo.process_logo_upload) and the
    PDF embeds these bytes as a data: URI - no network access at render
    time.

    One row per organization (the organization id is the primary key), so
    replacing a logo is an update and removing it is a delete. `data` is
    deferred: listing organizations loads the small metadata columns
    (Organization.logo_image is selectin-loaded) but never the bytes."""

    __tablename__ = "organization_logos"
    __table_args__ = (
        CheckConstraint("content_type IN ('image/png', 'image/jpeg')", name="content_type_allowed"),
        CheckConstraint("byte_size > 0", name="byte_size_positive"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    content_type: Mapped[str] = mapped_column(String(32), nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    def __repr__(self) -> str:
        return f"<OrganizationLogo {self.organization_id} {self.content_type} {self.width}x{self.height}>"
