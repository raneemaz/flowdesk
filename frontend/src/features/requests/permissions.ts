import type { MembershipRole } from "@/types/organization";
import type { RequestStatus } from "@/types/customerRequest";

// UI-ONLY hints mirroring backend/app/customer_requests/service.py's
// permission design (CUSTOMER_REQUEST_MANAGE: full for Owner/Manager/
// CustomerSupport, assigned for Employee, none for Accountant) -
// NEVER the real authorization boundary (spec Section 7.3/32). The
// backend independently re-derives and re-enforces every one of these
// rules on every request.
//
// `canManageRequests` mirrors the `full`-scope-only checks
// (`_require_full_scope`) the backend applies inline to create/assign
// - CUSTOMER_REQUEST_MANAGE has no separate create-only permission the
// way Task's TASK_CREATE_ASSIGN does, so this is the frontend's own
// equivalent of that same boundary.
export function canManageRequests(viewerRole: MembershipRole): boolean {
  return viewerRole === "owner" || viewerRole === "manager" || viewerRole === "customer_support";
}

// Whether this role can reach the request queue/detail views at all
// (`assigned` or `full` scope - everyone except Accountant, whose
// CUSTOMER_REQUEST_MANAGE is `none`).
export function canAccessRequests(viewerRole: MembershipRole): boolean {
  return viewerRole !== "accountant";
}

// Mirrors app/customer_requests/service.py's _REQUEST_TRANSITIONS:
// FR-019's chain plus the four moves of decision D3 (F-04) - resolve
// straight from in progress, resume when the customer replies, reopen
// a resolved request, and close a new/assigned one with a reason.
// Closed stays terminal.
const STATUS_TRANSITIONS: Record<RequestStatus, RequestStatus[]> = {
  new: ["assigned", "closed"],
  assigned: ["in_progress", "closed"],
  in_progress: ["waiting_for_customer", "resolved"],
  waiting_for_customer: ["in_progress", "resolved"],
  resolved: ["in_progress", "closed"],
  closed: [],
};

// Mirrors _ASSIGNEE_ALLOWED_TRANSITIONS: an assignee starts work, waits
// on the customer and resumes. Resolving, closing and reopening are
// full-scope only.
const ASSIGNEE_ALLOWED_TRANSITIONS = new Set<string>([
  "assigned->in_progress",
  "in_progress->waiting_for_customer",
  "waiting_for_customer->in_progress",
]);

// Mirrors _CLOSE_NEEDS_REASON: closing a request nobody worked on.
export function needsCloseReason(current: RequestStatus, next: RequestStatus): boolean {
  return next === "closed" && (current === "new" || current === "assigned");
}

// The button text for a move, where the target status alone would
// mislead (resolved -> "In Progress" is really a reopen).
export function transitionLabel(current: RequestStatus, next: RequestStatus, statusLabel: string): string {
  if (current === "resolved" && next === "in_progress") return "Reopen";
  if (current === "waiting_for_customer" && next === "in_progress") return "Customer replied";
  if (needsCloseReason(current, next)) return "Close without resolving";
  return statusLabel;
}

export function legalNextStatuses(current: RequestStatus): RequestStatus[] {
  return STATUS_TRANSITIONS[current];
}

// `isFullScope` - the viewer's own canManageRequests() result.
export function statusOptionsFor(current: RequestStatus, isFullScope: boolean): RequestStatus[] {
  const legal = legalNextStatuses(current);
  if (isFullScope) return legal;
  return legal.filter((next) => ASSIGNEE_ALLOWED_TRANSITIONS.has(`${current}->${next}`));
}
