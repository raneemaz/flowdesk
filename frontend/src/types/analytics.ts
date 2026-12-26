// Mirrors backend/openapi.yaml's OverviewAnalyticsPublic/
// EmployeePerformancePublic/DepartmentAnalyticsPublic/
// FinancialAnalyticsPublic schemas exactly (FD-052). Money fields are
// decimal strings, never numbers - same convention as types/invoice.ts -
// except where a chart genuinely needs to plot one as a number (see
// features/analytics/charts.tsx), which is a display-only parse, never
// something submitted back to the API.
import type { CurrencyTotals } from "@/types/invoice";
import type { PaymentWithCurrency } from "@/types/payment";

export type AnalyticsPeriod = "last_7_days" | "last_30_days" | "last_90_days" | "current_month" | "previous_month" | "custom";

export interface OverviewAnalyticsPublic {
  period_start: string;
  period_end: string;
  employee_count: number;
  active_tasks: number;
  completed_tasks: number;
  overdue_tasks: number;
  open_requests: number;
  // null for a caller without FINANCIAL_REPORTS_VIEW (Manager) - the
  // backend withholds money totals from them (spec Section 35 #9).
  // Also null when the period has money in more than one currency;
  // money_by_currency has the per-currency figures (F-01).
  monthly_invoiced: string | null;
  monthly_collected: string | null;
  /** Null for a caller without FINANCIAL_REPORTS_VIEW. */
  money_by_currency: MoneyByCurrency[] | null;
}

export interface MoneyByCurrency {
  currency: string;
  invoiced: string;
  collected: string;
}

export interface EmployeePerformancePublic {
  membership_id: string;
  name: string;
  assigned_tasks: number;
  completed_tasks: number;
  overdue_tasks: number;
  completion_rate: number | null;
  avg_completion_time_hours: number | null;
}

export interface DepartmentAnalyticsPublic {
  department_id: string | null;
  department_name: string | null;
  active_tasks: number;
  completed_tasks: number;
  overdue_tasks: number;
  request_volume: number;
}

export interface RevenueByDayEntry {
  date: string;
  currency: string;
  amount: string;
}

export interface FinancialAnalyticsPublic {
  currency: string | null;
  total_invoiced: string | null;
  total_collected: string | null;
  outstanding_balance: string | null;
  overdue_invoice_count: number;
  period_start: string;
  period_end: string;
  monthly_revenue_collected: string | null;
  currency_totals: CurrencyTotals[];
  recent_payments: PaymentWithCurrency[];
  revenue_by_day: RevenueByDayEntry[];
  invoice_distribution: Record<string, number>;
}
