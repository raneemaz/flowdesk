"""Object-level RBAC checks (FD-015) - the "object-level checks" half of
the backlog line, complementing the role/permission gate in
app.authz.decorators. These are what stop a user from gaining access by
changing an ID in a URL, body, or query string (spec Section 7.3)."""

import uuid

from app.authz.permissions import Permission, PermissionScope, ROLE_PERMISSIONS
from app.errors import APIError
from app.extensions import db
from app.models import Membership, MembershipRole, MembershipStatus, User


def get_active_membership_or_404(user: User, organization_id: uuid.UUID) -> Membership:
    """The single place that answers "is this user currently a member of
    this organization?". A missing membership and a non-active one are
    deliberately indistinguishable to the caller - both return 404,
    never 403, matching the project's documented convention that
    cross-tenant/inaccessible records never confirm their own existence
    (docs/API.md). This also means an organization a user *used to*
    belong to behaves exactly like one they never did, once removed or
    deactivated - no information about history leaks through this
    check.
    """
    try:
        organization_id = uuid.UUID(str(organization_id))
    except (ValueError, AttributeError, TypeError):
        # A malformed organization_id can never be a real membership's
        # key - treat it exactly like "no membership found" rather than
        # letting it reach the DB as a bad filter value (which would
        # raise and surface as an undifferentiated 500, not this
        # function's intended, uniform 404). Keeps every "doesn't
        # resolve to an active membership" case - missing, cross-tenant,
        # inactive, or malformed - identical to the caller.
        raise APIError("Not found.", status_code=404, code="NOT_FOUND")

    membership = db.session.query(Membership).filter_by(organization_id=organization_id, user_id=user.id).first()
    if membership is None or membership.status != MembershipStatus.ACTIVE:
        raise APIError("Not found.", status_code=404, code="NOT_FOUND")
    return membership


def check_scope_allows(
    scope: PermissionScope,
    *,
    caller_id: uuid.UUID,
    owner_id: uuid.UUID | None = None,
    assignee_id: uuid.UUID | None = None,
) -> bool:
    """Whether a granted scope covers one specific record.

    FULL/LIMITED are gate-level grants the calling route/service must
    still apply its own field- or query-level restriction for - this
    function only encodes the *reach* a scope has over records, not
    which fields a LIMITED scope may see (that's resource-specific and
    decided when that resource is built). NONE never legitimately
    reaches here - app.authz.decorators.require_permission already
    rejects NONE with a 403 before any view runs, so a NONE scope
    arriving here indicates a bug in the caller, not a real
    authorization case.
    """
    if scope == PermissionScope.NONE:
        return False
    if scope in (PermissionScope.FULL, PermissionScope.LIMITED):
        return True
    if scope == PermissionScope.OWN:
        return owner_id is not None and owner_id == caller_id
    if scope == PermissionScope.ASSIGNED:
        return assignee_id is not None and assignee_id == caller_id
    raise ValueError(f"Unhandled PermissionScope: {scope!r}")  # pragma: no cover


def can_view_financial_reports(role: MembershipRole) -> bool:
    """Whether `role` may see organization-wide finance figures
    (invoiced/collected/outstanding totals, revenue by day, invoice
    distribution, recent payments) anywhere they are exposed - the
    `/analytics/finance` JSON/CSV/PDF endpoints, the money fields of
    `/analytics/overview` and its export, and the AI assistant's
    finance tools. Resolves spec Section 35 #9 for finance analytics:
    only roles granted `Permission.FINANCIAL_REPORTS_VIEW` (Owner and
    Accountant in the matrix) qualify; `ANALYTICS_VIEW` alone is not
    enough, so a Manager keeps every other analytics category but not
    the money totals.

    `role` must come from the caller's own server-resolved membership,
    never from request input."""
    return ROLE_PERMISSIONS[role][Permission.FINANCIAL_REPORTS_VIEW] != PermissionScope.NONE


# The set of roles a Manager's LIMITED MEMBERSHIP_MANAGE scope reaches -
# shared between can_assign_role (changing an existing member's role,
# or removing/restoring their access) and can_invite_with_role (FD-016:
# inviting a new member with a role, or cancelling such an invitation).
# Accountant is deliberately NOT in it (product owner, 2026-12-25, spec
# Section 35 #9): the Accountant role carries full financial access, so
# only an Owner may grant it, take it away, or remove/restore an
# Accountant's access. A Manager can therefore neither invite an
# Accountant, promote anyone to Accountant, nor touch an existing
# Accountant's role or access.
_MANAGER_ASSIGNABLE_ROLES = {MembershipRole.EMPLOYEE, MembershipRole.CUSTOMER_SUPPORT}
# A Manager's LIMITED EMPLOYEE_MANAGE reach (job title/department/
# manager on the employee profile) still includes Accountants - those
# fields grant no access. Changing an Accountant's profile *status*
# (deactivating them) is Owner-only, see can_change_employee_status.
_MANAGER_PROFILE_EDITABLE_ROLES = {MembershipRole.EMPLOYEE, MembershipRole.ACCOUNTANT, MembershipRole.CUSTOMER_SUPPORT}


def can_invite_with_role(actor_membership: Membership, role: MembershipRole) -> bool:
    """Whether `actor_membership`'s role may send an invitation for
    `role` (FD-016). Governed by the same MEMBERSHIP_MANAGE scope as
    can_assign_role, applied to the role being offered rather than an
    existing target membership:
    - FULL (Owner): may invite any role.
    - LIMITED (Manager, "as granted"): may only invite
      Employee/CustomerSupport - can never invite a new Owner, Manager
      or Accountant.
    - NONE: may never invite anyone.
    """
    scope = ROLE_PERMISSIONS[actor_membership.role][Permission.MEMBERSHIP_MANAGE]
    if scope == PermissionScope.FULL:
        return True
    if scope == PermissionScope.LIMITED:
        return role in _MANAGER_ASSIGNABLE_ROLES
    return False


def can_assign_role(actor_membership: Membership, target_membership: Membership, new_role: MembershipRole) -> bool:
    """Section 13's mandatory security scenario ("Employee tries to
    change their own role -> 403") generalizes to every role here: no
    one may change their own role, no matter how much
    membership-management power they otherwise have - self-escalation
    (or a self-demotion that could leave an organization ownerless) is
    never allowed through this path.

    Beyond that, reach is governed by MEMBERSHIP_MANAGE's scope for the
    actor's role (see app.authz.permissions.ROLE_PERMISSIONS):
    - FULL (Owner): may assign any role to any other member.
    - LIMITED (Manager, "as granted"): may only act on a target whose
      *current* role is Employee/CustomerSupport, and may only assign a
      *new* role from that same set - can never touch, or create, an
      Owner, another Manager or an Accountant. The current-role check
      is what makes changing an existing Accountant's role, or
      removing/restoring their access (app.organizations.settings.
      update_member uses this same check), Owner-only.
    - NONE: may never change anyone's role.

    Defends itself against a cross-tenant mix-up rather than trusting
    the caller to have already matched both memberships to the same
    organization (found by tenant-security-reviewer during FD-015's own
    review: a route that fetches the actor correctly from the URL's
    organization_id but the target by a bare membership_id from the
    request body - an easy mistake - would otherwise let a Manager in
    one org silently change a member's role in a *different* org, since
    nothing here previously checked that both memberships even belong
    to the same organization).
    """
    if target_membership.organization_id != actor_membership.organization_id:
        return False
    if target_membership.user_id == actor_membership.user_id:
        return False

    scope = ROLE_PERMISSIONS[actor_membership.role][Permission.MEMBERSHIP_MANAGE]
    if scope == PermissionScope.FULL:
        return True
    if scope == PermissionScope.LIMITED:
        return target_membership.role in _MANAGER_ASSIGNABLE_ROLES and new_role in _MANAGER_ASSIGNABLE_ROLES
    return False


def can_manage_employee_profile(actor_membership: Membership, target_membership: Membership) -> bool:
    """FD-023: whether `actor_membership` may edit `target_membership`'s
    EmployeeProfile (job_title/department_id/manager_membership_id/
    status). Governed by EMPLOYEE_MANAGE's scope for the actor's role:
    - FULL (Owner): may edit any member's profile, including their own
      - unlike a role change, editing a job title/department/manager/
        status doesn't grant any extra system access, so there's no
        self-escalation risk to guard against here the way
        can_assign_role does.
    - LIMITED (Manager): may only edit a target whose role is Employee/
      Accountant/CustomerSupport (_MANAGER_PROFILE_EDITABLE_ROLES). A
      Manager's own role is never in that set, so this also rules out a
      Manager editing their own profile, or another Manager's, without a
      separate check. Changing the *status* field is narrower still -
      see can_change_employee_status.
    - NONE: may never edit anyone's profile.

    Same cross-tenant defense as can_assign_role: a target from a
    different organization is rejected outright, never trusted to have
    already been matched by the caller.
    """
    if target_membership.organization_id != actor_membership.organization_id:
        return False

    scope = ROLE_PERMISSIONS[actor_membership.role][Permission.EMPLOYEE_MANAGE]
    if scope == PermissionScope.FULL:
        return True
    if scope == PermissionScope.LIMITED:
        return target_membership.role in _MANAGER_PROFILE_EDITABLE_ROLES
    return False


def can_change_employee_status(actor_membership: Membership, target_membership: Membership) -> bool:
    """Whether `actor_membership` may change `target_membership`'s
    employee-profile status (e.g. deactivate them). Same as
    can_manage_employee_profile, except that a Manager may not do it to
    an Accountant: suspending an Accountant is Owner-only (product owner,
    2026-12-25), like removing their access in update_member."""
    if not can_manage_employee_profile(actor_membership, target_membership):
        return False
    scope = ROLE_PERMISSIONS[actor_membership.role][Permission.EMPLOYEE_MANAGE]
    return scope == PermissionScope.FULL or target_membership.role in _MANAGER_ASSIGNABLE_ROLES


def can_inviter_still_grant(inviter_membership: Membership | None, role: MembershipRole) -> bool:
    """Checked when an invitation is accepted, for roles only an Owner
    may grant (Owner, Manager, Accountant - everything outside
    _MANAGER_ASSIGNABLE_ROLES): the person who sent it must still hold
    an active membership that may invite that role. This stops a
    pending Accountant invitation a Manager sent before Accountant
    became Owner-only - or one from an Owner since demoted or removed -
    from granting the role. Roles a Manager may grant are not
    re-checked, so ordinary invitations keep working after their sender
    leaves."""
    if role in _MANAGER_ASSIGNABLE_ROLES:
        return True
    if inviter_membership is None or inviter_membership.status != MembershipStatus.ACTIVE:
        return False
    return can_invite_with_role(inviter_membership, role)
