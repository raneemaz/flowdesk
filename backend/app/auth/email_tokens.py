"""Emailed one-time links (sign-up confirmation, password reset).

Each link's token is derived from a random per-row seed with the app's
SECRET_KEY:

    token = HMAC-SHA256(SECRET_KEY, "<purpose>:" + seed)   (url-safe base64)

and only SHA-256(token) is stored for lookup. That lets the server
re-send the SAME still-valid link when someone asks again, instead of
minting a new one - so repeated requests by a stranger can never use up
or invalidate the link already sitting in the address owner's inbox -
while a database dump on its own yields no usable link.

If SECRET_KEY changes, re-deriving no longer matches the stored hash;
callers then issue a fresh seed (rotate()).
"""

import base64
import hashlib
import hmac
import math
import secrets
from datetime import datetime, timezone

from flask import current_app


def describe_expiry(expires_at: datetime) -> str:
    """How long a link that is being (re-)sent stays valid, from its
    real expiry - a re-sent link keeps its original expiry, so a fixed
    "expires in 24 hours" would overstate it. E.g. "expires in about 3
    hours (at 14:05 UTC on 25 December 2026)"."""
    if expires_at.tzinfo is None:  # stored as UTC
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    expires_at = expires_at.astimezone(timezone.utc)
    seconds = max(0.0, (expires_at - datetime.now(timezone.utc)).total_seconds())
    if seconds >= 2 * 3600:
        remaining = f"about {math.floor(seconds / 3600)} hours"
    elif seconds >= 3600:
        remaining = "about an hour"
    else:
        minutes = max(1, math.ceil(seconds / 60))
        remaining = f"{minutes} minute{'s' if minutes != 1 else ''}"
    when = f"{expires_at:%H:%M} UTC on {expires_at.day} {expires_at:%B %Y}"
    return f"expires in {remaining} (at {when})"


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode()).hexdigest()


def new_seed() -> str:
    return secrets.token_hex(32)


def derive_token(purpose: str, seed: str) -> str:
    key = (current_app.config.get("SECRET_KEY") or "").encode()
    mac = hmac.new(key, f"{purpose}:{seed}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode()


def token_for(row, purpose: str) -> str:
    """The row's link token. Re-seeds the row (caller commits) if the
    stored hash no longer matches, e.g. after a SECRET_KEY rotation."""
    token = derive_token(purpose, row.token_seed)
    if not hmac.compare_digest(hash_token(token), row.token_hash):
        rotate(row, purpose)
        token = derive_token(purpose, row.token_seed)
    return token


def rotate(row, purpose: str) -> None:
    row.token_seed = new_seed()
    row.token_hash = hash_token(derive_token(purpose, row.token_seed))
