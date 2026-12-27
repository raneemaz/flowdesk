import type { MembershipRole } from "@/types/organization";

// UI-ONLY hints mirroring backend/app/analytics/service.py's own
// per-endpoint scope rules (FD-051/FD-052) - NEVER the real
// authorization boundary (spec Section 7.3/32). The backend
// independently re-derives and re-enforces every one of these on
// every request; a widget shown to the wrong role here would just
// 403 when fetched.
//
// GET .../analytics/employees: Owner/Manager get `full`, Employee gets
// `own` (silently forced to themselves). Accountant and Customer
// Support hold only `limited` analytics (finance, and customers and
// requests), which this endpoint refuses with 403.
export function canViewEmployeeAnalytics(viewerRole: MembershipRole): boolean {
  return viewerRole === "owner" || viewerRole === "manager" || viewerRole === "employee";
}

export function canViewOverviewAnalytics(viewerRole: MembershipRole): boolean {
  return viewerRole === "owner" || viewerRole === "manager";
}

export function canViewDepartmentAnalytics(viewerRole: MembershipRole): boolean {
  return viewerRole === "owner" || viewerRole === "manager";
}

// Mirrors FINANCIAL_REPORTS_VIEW (spec Section 35 #9): only Owner and
// Accountant see finance analytics. Manager has full ANALYTICS_VIEW but
// gets a 403 from .../analytics/finance and null money totals from
// .../analytics/overview, so the finance section and the overview's
// Invoiced/Collected cards are hidden for them.
export function canViewFinancialAnalytics(viewerRole: MembershipRole): boolean {
  return viewerRole === "owner" || viewerRole === "accountant";
}
