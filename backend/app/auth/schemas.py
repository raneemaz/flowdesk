from pydantic import BaseModel, ConfigDict, EmailStr, Field


class RegisterRequest(BaseModel):
    """POST /auth/register. Email-first: only the address is needed; the
    name and password are chosen when the emailed link is opened
    (VerifyEmailRequest). name/password are accepted only while
    EMAIL_VERIFICATION_REQUIRED is off (the test suite), where they
    create the account directly - the route rejects them otherwise."""

    email: EmailStr
    name: str | None = Field(default=None, min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UpdateProfileRequest(BaseModel):
    """PATCH /auth/me - Settings > My account. Email isn't changeable
    here: it's the login identity, and changing it safely needs an
    email-verification flow this app doesn't have yet."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class VerifyEmailRequest(BaseModel):
    """POST /auth/verify-email: the token from the emailed link, plus the
    name and password the person confirming chooses now."""

    token: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=8, max_length=128)


class LinkLookupRequest(BaseModel):
    """POST /auth/verify-email/lookup and /auth/reset-password/lookup:
    just the token from the emailed link (in the body, never the URL)."""

    token: str = Field(min_length=1, max_length=256)


class ResendVerificationRequest(BaseModel):
    email: EmailStr


class RequestPasswordResetRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)
