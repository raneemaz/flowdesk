import type { MembershipRole } from "@/types/organization";

// UI-ONLY hints for which buttons/forms to show, mirroring
// backend/app/authz/permissions.py's EMPLOYEE_MANAGE/DEPARTMENT_MANAGE
// scopes and app/authz/service.py's can_manage_employee_profile -
// NEVER the real authorization boundary (spec Section 7.3/32: "never
// trust frontend role checks as authorization"; ProtectedRoute.tsx
// documents the same principle for whole pages). The backend
// independently re-derives and re-enforces every one of these rules
// on every request; if this ever drifts out of sync with the backend,
// the worst case is a button that 403s when clicked, not a security
// hole.
//
// Roles a Manager may grant, change or remove (backend
// _MANAGER_ASSIGNABLE_ROLES). Accountant is Owner-only since 2026-12-25
// (spec Section 35 #9): it carries full financial access.
const MANAGER_ASSIGNABLE_ROLES = new Set<MembershipRole>(["employee", "customer_support"]);
// Whose employee profile (job title, department, manager) a Manager may
// edit (backend _MANAGER_PROFILE_EDITABLE_ROLES) - still includes
// Accountants; only their employment status is Owner-only.
const MANAGER_PROFILE_EDITABLE_ROLES = new Set<MembershipRole>(["employee", "accountant", "customer_support"]);

export function canManageEmployeeProfile(viewerRole: MembershipRole, targetRole: MembershipRole): boolean {
  if (viewerRole === "owner") return true;
  if (viewerRole === "manager") return MANAGER_PROFILE_EDITABLE_ROLES.has(targetRole);
  return false;
}

// Mirrors can_change_employee_status: a Manager may not change an
// Accountant's employment status.
export function canChangeEmployeeStatus(viewerRole: MembershipRole, targetRole: MembershipRole): boolean {
  if (viewerRole === "owner") return true;
  if (viewerRole === "manager") return MANAGER_ASSIGNABLE_ROLES.has(targetRole);
  return false;
}

// Mirrors can_assign_role (role changes and removing/restoring access on
// the Members settings page), minus the "not yourself" rule the caller
// applies.
export function canAssignMemberRole(viewerRole: MembershipRole, targetRole: MembershipRole): boolean {
  if (viewerRole === "owner") return true;
  if (viewerRole === "manager") return MANAGER_ASSIGNABLE_ROLES.has(targetRole);
  return false;
}

export function canManageDepartments(viewerRole: MembershipRole): boolean {
  return viewerRole === "owner" || viewerRole === "manager";
}

const ALL_ROLES: MembershipRole[] = ["owner", "manager", "employee", "accountant", "customer_support"];

// Mirrors app/authz/service.py's can_invite_with_role exactly: Owner
// may invite any role; Manager only the MANAGER_ASSIGNABLE_ROLES above
// (never a new Owner, Manager or Accountant); everyone else may not
// invite at all.
export function canInviteEmployees(viewerRole: MembershipRole): boolean {
  return viewerRole === "owner" || viewerRole === "manager";
}

export function invitableRoles(viewerRole: MembershipRole): MembershipRole[] {
  if (viewerRole === "owner") return ALL_ROLES;
  if (viewerRole === "manager") return [...MANAGER_ASSIGNABLE_ROLES];
  return [];
}
