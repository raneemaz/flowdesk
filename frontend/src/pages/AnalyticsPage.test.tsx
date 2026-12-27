import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import * as analyticsApi from "@/api/analytics";
import * as authApi from "@/api/auth";
import * as organizationsApi from "@/api/organizations";
import { AuthProvider } from "@/contexts/AuthContext";
import { OrganizationProvider } from "@/contexts/OrganizationContext";
import { AnalyticsPage } from "@/pages/AnalyticsPage";
import type { MembershipPublic, OrganizationPublic } from "@/types/organization";
import type { UserPublic } from "@/types/user";

const USER: UserPublic = { id: "u1", name: "Ada", email: "ada@example.com", status: "active", created_at: "now" };
const ORG: OrganizationPublic = {
  id: "org-1",
  name: "Acme Inc",
  slug: "acme-inc",
  logo: null,
  email: null,
  phone: null,
  address: null,
  currency: "USD",
  timezone: "UTC",
  date_format: null,
  created_at: "now",
};

function membership(role: MembershipPublic["role"]): MembershipPublic {
  return { organization: ORG, role, status: "active", joined_at: "now" };
}

function renderPage(role: MembershipPublic["role"]) {
  vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
  vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([membership(role)]);
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <OrganizationProvider>
          <MemoryRouter>
            <AnalyticsPage />
          </MemoryRouter>
        </OrganizationProvider>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

const OVERVIEW = {
  period_start: "2026-01-01",
  period_end: "2026-01-31",
  employee_count: 3,
  active_tasks: 5,
  completed_tasks: 2,
  overdue_tasks: 1,
  open_requests: 0,
  monthly_invoiced: "0",
  monthly_collected: "0",
  money_by_currency: [{ currency: "USD", invoiced: "0", collected: "0" }],
};

describe("AnalyticsPage", () => {
  afterEach(() => vi.restoreAllMocks());

  it("shows Overview, Departments, and Finance sections to an Owner, gated by features/analytics/permissions.ts", async () => {
    vi.spyOn(analyticsApi, "getOverviewAnalytics").mockResolvedValue(OVERVIEW);
    vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([]);
    vi.spyOn(analyticsApi, "getDepartmentAnalytics").mockResolvedValue([]);
    vi.spyOn(analyticsApi, "getFinancialAnalytics").mockResolvedValue({
      total_invoiced: "0",
      total_collected: "0",
      outstanding_balance: "0",
      overdue_invoice_count: 0,
      period_start: "2026-01-01",
      period_end: "2026-01-31",
      monthly_revenue_collected: "0",
      currency: "USD",
      currency_totals: [
        { currency: "USD", total_invoiced: "0", total_collected: "0", outstanding_balance: "0", monthly_revenue_collected: "0" },
      ],
      recent_payments: [],
      revenue_by_day: [],
      invoice_distribution: {},
    });

    renderPage("owner");

    expect(await screen.findByText("Overview")).toBeInTheDocument();
    expect(screen.getByText("Departments")).toBeInTheDocument();
    expect(screen.getByText("Finance")).toBeInTheDocument();
    expect(screen.getByText("Employee performance")).toBeInTheDocument();
  });

  it("hides the Finance section and the overview's money cards from a Manager", async () => {
    // Spec Section 35 #9: only Owner/Accountant see finance analytics.
    // The backend sends null money totals to a Manager and 403s the
    // finance endpoint; the page must neither request it nor render
    // the null values.
    vi.spyOn(analyticsApi, "getOverviewAnalytics").mockResolvedValue({
      ...OVERVIEW,
      monthly_invoiced: null,
      monthly_collected: null,
      money_by_currency: null,
    });
    vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([]);
    vi.spyOn(analyticsApi, "getDepartmentAnalytics").mockResolvedValue([]);
    const financeSpy = vi.spyOn(analyticsApi, "getFinancialAnalytics");

    renderPage("manager");

    expect(await screen.findByText("Employees")).toBeInTheDocument();
    expect(screen.getByText("Departments")).toBeInTheDocument();
    expect(screen.queryByText("Finance")).not.toBeInTheDocument();
    expect(screen.queryByText("Invoiced")).not.toBeInTheDocument();
    expect(screen.queryByText("Collected")).not.toBeInTheDocument();
    expect(financeSpy).not.toHaveBeenCalled();
  });

  it("only shows the Employee performance section to an Employee", async () => {
    vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([
      { membership_id: "m1", name: "Ada", assigned_tasks: 1, completed_tasks: 0, overdue_tasks: 0, completion_rate: 0, avg_completion_time_hours: null },
    ]);

    renderPage("employee");

    expect(await screen.findByText("Employee performance")).toBeInTheDocument();
    expect(screen.queryByText("Overview")).not.toBeInTheDocument();
    expect(screen.queryByText("Departments")).not.toBeInTheDocument();
    expect(screen.queryByText("Finance")).not.toBeInTheDocument();
  });

  it("waits for both custom-range bounds before firing any request", async () => {
    const overviewSpy = vi.spyOn(analyticsApi, "getOverviewAnalytics").mockResolvedValue(OVERVIEW);
    vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([]);
    vi.spyOn(analyticsApi, "getDepartmentAnalytics").mockResolvedValue([]);
    vi.spyOn(analyticsApi, "getFinancialAnalytics").mockResolvedValue({
      total_invoiced: "0",
      total_collected: "0",
      outstanding_balance: "0",
      overdue_invoice_count: 0,
      period_start: "2026-01-01",
      period_end: "2026-01-31",
      monthly_revenue_collected: "0",
      currency: "USD",
      currency_totals: [
        { currency: "USD", total_invoiced: "0", total_collected: "0", outstanding_balance: "0", monthly_revenue_collected: "0" },
      ],
      recent_payments: [],
      revenue_by_day: [],
      invoice_distribution: {},
    });
    const user = userEvent.setup();

    renderPage("owner");
    await screen.findByText("Overview");
    overviewSpy.mockClear();

    await user.selectOptions(screen.getByLabelText("Period"), "custom");

    expect(screen.getByText("Choose a start and end date for the custom range.")).toBeInTheDocument();
    expect(overviewSpy).not.toHaveBeenCalled();
    // A disabled query (no bounds yet) is still "pending" in
    // TanStack Query v5 terms - every section must suppress its own
    // Loading indicator in this state rather than showing one forever
    // for a request that was never actually sent.
    expect(screen.queryByText("Loading…")).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("From"), "2026-02-01");
    expect(overviewSpy).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText("To"), "2026-02-10");
    await waitFor(() => expect(overviewSpy).toHaveBeenCalledWith("org-1", { period: "custom", periodStart: "2026-02-01", periodEnd: "2026-02-10" }));
  });

  describe("exports (F-14)", () => {
    const FINANCE = {
      total_invoiced: "0",
      total_collected: "0",
      outstanding_balance: "0",
      overdue_invoice_count: 0,
      period_start: "2026-01-01",
      period_end: "2026-01-31",
      monthly_revenue_collected: "0",
      currency: "USD",
      currency_totals: [
        { currency: "USD", total_invoiced: "0", total_collected: "0", outstanding_balance: "0", monthly_revenue_collected: "0" },
      ],
      recent_payments: [],
      revenue_by_day: [],
      invoice_distribution: {},
    };

    function exportLinks() {
      return screen.queryAllByRole("link", { name: /^Export .* as (CSV|PDF)$/ }).map((link) => link.getAttribute("href"));
    }

    it("gives an Owner CSV and PDF links for every section, for the period on screen", async () => {
      vi.spyOn(analyticsApi, "getOverviewAnalytics").mockResolvedValue(OVERVIEW);
      vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([]);
      vi.spyOn(analyticsApi, "getDepartmentAnalytics").mockResolvedValue([]);
      vi.spyOn(analyticsApi, "getFinancialAnalytics").mockResolvedValue(FINANCE);

      renderPage("owner");
      await screen.findByText("Overview");

      const base = "/api/v1/organizations/org-1/analytics";
      expect(exportLinks().sort()).toEqual(
        ["overview", "departments", "employees", "finance"]
          .flatMap((section) => ["csv", "pdf"].map((format) => `${base}/${section}/export?period=current_month&format=${format}`))
          .sort(),
      );
      const csv = screen.getByRole("link", { name: "Export financial report as CSV" });
      expect(csv).toHaveAttribute("download");
    });

    it("gives a Manager no finance export", async () => {
      vi.spyOn(analyticsApi, "getOverviewAnalytics").mockResolvedValue({ ...OVERVIEW, money_by_currency: null });
      vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([]);
      vi.spyOn(analyticsApi, "getDepartmentAnalytics").mockResolvedValue([]);

      renderPage("manager");
      await screen.findByText("Overview");
      expect(exportLinks().some((href) => href?.includes("/finance/"))).toBe(false);
      expect(exportLinks()).toHaveLength(6);
    });

    it("gives an Employee only the employee performance export", async () => {
      vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([]);

      renderPage("employee");
      // The section itself shows before the organization loads; the
      // links wait for it.
      await waitFor(() =>
        expect(exportLinks()).toEqual([
          "/api/v1/organizations/org-1/analytics/employees/export?period=current_month&format=csv",
          "/api/v1/organizations/org-1/analytics/employees/export?period=current_month&format=pdf",
        ]),
      );
    });

    it.each(["accountant", "customer_support"] as const)(
      "neither asks for nor shows employee performance (or its export) to %s, whom the backend refuses",
      async (role) => {
        const employeesSpy = vi.spyOn(analyticsApi, "getEmployeeAnalytics");
        vi.spyOn(analyticsApi, "getFinancialAnalytics").mockResolvedValue(FINANCE);

        renderPage(role);
        const membershipsSpy = vi.mocked(organizationsApi.listOrganizations);
        // Wait until the role has loaded: before that nothing role-gated
        // renders, so a check made earlier would pass for any rule.
        await waitFor(() => expect(membershipsSpy).toHaveBeenCalled());
        await expect(
          waitFor(() => expect(employeesSpy).toHaveBeenCalled(), { timeout: 600 }),
        ).rejects.toThrow();

        expect(screen.queryByText("Employee performance")).not.toBeInTheDocument();
        expect(exportLinks().some((href) => href?.includes("/employees/"))).toBe(false);
        if (role === "accountant") {
          await waitFor(() => expect(exportLinks()).toHaveLength(2));
        } else {
          expect(exportLinks()).toEqual([]);
        }
      },
    );

    it("hides the links until a custom range is complete, then exports that range", async () => {
      vi.spyOn(analyticsApi, "getOverviewAnalytics").mockResolvedValue(OVERVIEW);
      vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([]);
      vi.spyOn(analyticsApi, "getDepartmentAnalytics").mockResolvedValue([]);
      vi.spyOn(analyticsApi, "getFinancialAnalytics").mockResolvedValue(FINANCE);
      const user = userEvent.setup();

      renderPage("owner");
      await screen.findByText("Overview");
      await user.selectOptions(screen.getByLabelText("Period"), "custom");
      expect(exportLinks()).toEqual([]);

      await user.type(screen.getByLabelText("From"), "2026-02-01");
      expect(exportLinks()).toEqual([]);
      await user.type(screen.getByLabelText("To"), "2026-02-10");

      await waitFor(() => expect(exportLinks()).toHaveLength(8));
      expect(screen.getByRole("link", { name: "Export overview as PDF" })).toHaveAttribute(
        "href",
        "/api/v1/organizations/org-1/analytics/overview/export?period=custom&period_start=2026-02-01&period_end=2026-02-10&format=pdf",
      );
    });
  });
});
