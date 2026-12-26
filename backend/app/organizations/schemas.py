from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.currencies import normalize_currency
from app.limits import FREE_TEXT_MAX_LENGTH
from app.models import MembershipRole, MembershipStatus


class CreateOrganizationRequest(BaseModel):
    # Makes "no escalation via extra fields" (role, user_id, organization_id,
    # slug) an explicit, enforced 422 rather than relying on pydantic's
    # default silent-drop behavior for fields we didn't declare.
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    # Retired: logo URLs are refused (422) - upload the image with
    # POST /organizations/{id}/logo. Kept declared so the refusal names
    # the field instead of a generic "extra field" error.
    logo: str | None = Field(default=None, max_length=2048)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=FREE_TEXT_MAX_LENGTH)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    timezone: str | None = Field(default=None, max_length=64)
    date_format: str | None = Field(default=None, max_length=32)

    @field_validator("currency")
    @classmethod
    def _currency_must_be_iso_4217(cls, value: str | None) -> str | None:
        # F-17: a real ISO 4217 code, not just three letters.
        return None if value is None else normalize_currency(value)


class UpdateOrganizationRequest(BaseModel):
    """PATCH /organizations/{id} - the Settings page's organization
    profile. Every field optional (only what's sent changes); unknown
    fields such as slug or id are a 422, never silently ignored. Which
    of these a caller may change depends on their scope - see
    app.organizations.settings.update_organization."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    # Only `null` is accepted (removes the logo); a URL string is a 422 -
    # see app.organizations.logo.reject_logo_url.
    logo: str | None = Field(default=None, max_length=2048)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=50)
    address: str | None = Field(default=None, max_length=FREE_TEXT_MAX_LENGTH)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    timezone: str | None = Field(default=None, max_length=64)
    date_format: str | None = Field(default=None, max_length=32)


class UpdateMemberRequest(BaseModel):
    """PATCH /organizations/{id}/members/{membership_id}: change a
    member's role, and/or remove or restore their access (status)."""

    model_config = ConfigDict(extra="forbid")

    role: MembershipRole | None = None
    status: MembershipStatus | None = None
