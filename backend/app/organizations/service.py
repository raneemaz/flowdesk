import re
import secrets

from flask import current_app
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app.errors import APIError
from app.extensions import db
from app.models import Membership, MembershipRole, Organization, User

_MAX_SLUG_ATTEMPTS = 5

# How many sequential candidates (base, base-2, ..., base-N) the slug
# search considers, all checked in a single query. Past that, a random
# suffix is used instead of walking further: an unbounded
# one-query-per-candidate walk let anyone pre-seed a long base-2..base-N
# chain (e.g. orgs named "org 2" ... "org 50000") and make every later
# creation on that base run tens of thousands of sequential queries.
_MAX_SEQUENTIAL_SLUG_CANDIDATES = 100


def _slug_base(name: str) -> str:
    lowered = name.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", lowered).strip("-")
    return slug or "org"


def _generate_unique_slug(name: str) -> str:
    """Checked, not guaranteed - see the retry loop in create_organization
    for what actually closes the race between this check and the insert.
    Bounded to one query whatever the database holds: the first free
    candidate of base, base-2, ..., base-N, else base-<random hex>."""
    base = _slug_base(name)
    candidates = [base] + [f"{base}-{suffix}" for suffix in range(2, _MAX_SEQUENTIAL_SLUG_CANDIDATES + 1)]
    taken = {
        slug for (slug,) in db.session.query(Organization.slug).filter(Organization.slug.in_(candidates)).all()
    }
    for candidate in candidates:
        if candidate not in taken:
            return candidate
    return f"{base}-{secrets.token_hex(3)}"


def _ensure_below_organization_limit(creator: User) -> None:
    """Product decision (findings F3/F5/F12/F13): a user may create at
    most MAX_ORGANIZATIONS_PER_USER organizations. Counts organizations
    this user created (`Organization.created_by_user_id`) - never
    organizations they joined through an invitation or were promoted to
    Owner in. The creator's own users row is locked first, so two
    concurrent requests from one account can't both pass the count;
    the lock ends with the transaction (commit or rollback)."""
    limit = current_app.config["MAX_ORGANIZATIONS_PER_USER"]
    db.session.query(User.id).filter(User.id == creator.id).with_for_update().one()
    created = (
        db.session.query(func.count(Organization.id)).filter(Organization.created_by_user_id == creator.id).scalar()
    )
    if created >= limit:
        db.session.rollback()
        raise APIError(
            f"You can create at most {limit} organizations.",
            status_code=403,
            code="ORGANIZATION_LIMIT_REACHED",
            details={"limit": limit},
        )


def create_organization(creator: User, name: str, **optional_fields) -> Organization:
    """Creates an Organization and makes `creator` its Owner, atomically -
    both rows commit together or neither persists. Refused with 403
    ORGANIZATION_LIMIT_REACHED once `creator` has created
    MAX_ORGANIZATIONS_PER_USER organizations. Retries slug
    generation on a uniqueness race (two concurrent requests computing
    the same slug before either commits), same pattern as FD-009's
    email-uniqueness handling.
    """
    last_error = None

    for attempt in range(_MAX_SLUG_ATTEMPTS):
        # Re-checked on every attempt: a rollback below releases the lock.
        _ensure_below_organization_limit(creator)
        slug = _generate_unique_slug(name)
        if attempt > 0:
            # A prior attempt's pre-check already lost a race once;
            # disambiguate further instead of recomputing the same
            # candidate and colliding again immediately.
            slug = f"{slug}-{secrets.token_hex(3)}"

        organization = Organization(name=name, slug=slug, created_by_user_id=creator.id, **optional_fields)
        db.session.add(organization)
        try:
            db.session.flush()  # assign organization.id without committing yet
        except IntegrityError:
            db.session.rollback()
            last_error = "slug collision on insert"
            continue

        membership = Membership(organization_id=organization.id, user_id=creator.id, role=MembershipRole.OWNER)
        db.session.add(membership)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            last_error = "slug collision on commit"
            continue

        return organization

    raise RuntimeError(f"Could not generate a unique organization slug after {_MAX_SLUG_ATTEMPTS} attempts: {last_error}")


def list_user_memberships(user: User) -> list[Membership]:
    """Always scoped to `user` - the caller's own memberships, never
    another user's. There is no cross-tenant risk here by construction:
    this never takes an organization_id or another user_id as input."""
    return (
        db.session.query(Membership)
        .filter_by(user_id=user.id)
        .options(joinedload(Membership.organization))
        .order_by(Membership.joined_at.asc())
        .all()
    )
