import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider } from "react-router-dom";

import * as analyticsApi from "@/api/analytics";
import * as authApi from "@/api/auth";
import * as invitationsApi from "@/api/invitations";
import * as organizationsApi from "@/api/organizations";
import { AuthProvider } from "@/contexts/AuthContext";
import { OrganizationProvider } from "@/contexts/OrganizationContext";
import { HomePage } from "@/pages/HomePage";
import { ApiError } from "@/api/client";
import type { MembershipPublic } from "@/types/organization";
import type { UserPublic } from "@/types/user";

const ACME_EMPLOYEE: MembershipPublic = {
  membership_id: "m-1",
  organization: {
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
  },
  role: "employee",
  status: "active",
  joined_at: "now",
};

const USER: UserPublic = { id: "u1", name: "Ada", email: "ada@example.com", status: "active", created_at: "now" };

function renderHome() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [
      { path: "/", element: <HomePage /> },
      { path: "/organizations/new", element: <div>Create organization page</div> },
    ],
    { initialEntries: ["/"] },
  );

  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <OrganizationProvider>
          <RouterProvider router={router} />
        </OrganizationProvider>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("HomePage", () => {
  beforeEach(() => {
    sessionStorage.setItem("flowdesk:csrf_token", "tok");
    vi.spyOn(invitationsApi, "listMyInvitations").mockResolvedValue([]);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
  });

  it("prompts a user with no organizations to create their first one", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([]);

    renderHome();

    expect(await screen.findByText("You don't belong to an organization yet.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Create your first organization" })).toBeInTheDocument();
  });

  it("shows invitations sent to the user's address and joins the organization on Accept", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    const listOrganizations = vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([]);
    vi.spyOn(invitationsApi, "listMyInvitations").mockResolvedValue([
      {
        id: "inv-1",
        organization: { id: "org-1", name: "Acme Inc" },
        role: "employee",
        expires_at: "2027-01-02T00:00:00+00:00",
        created_at: "2026-12-26T00:00:00+00:00",
      },
    ]);
    const accept = vi.spyOn(invitationsApi, "acceptMyInvitation").mockImplementation(async () => {
      listOrganizations.mockResolvedValue([ACME_EMPLOYEE]);
      return ACME_EMPLOYEE;
    });

    renderHome();

    expect(await screen.findByText("You've been invited to an organization")).toBeInTheDocument();
    expect(screen.getByText(/Join as Employee\./)).toBeInTheDocument();
    screen.getByRole("button", { name: "Accept invitation to Acme Inc" }).click();

    await waitFor(() => expect(accept).toHaveBeenCalledWith("inv-1", "tok"));
    expect(await screen.findByTestId("active-organization")).toHaveTextContent("Acme Inc");
  });

  it("explains why an invitation couldn't be accepted", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([]);
    vi.spyOn(invitationsApi, "listMyInvitations").mockResolvedValue([
      {
        id: "inv-1",
        organization: { id: "org-1", name: "Acme Inc" },
        role: "employee",
        expires_at: "2027-01-02T00:00:00+00:00",
        created_at: "2026-12-26T00:00:00+00:00",
      },
    ]);
    vi.spyOn(invitationsApi, "acceptMyInvitation").mockRejectedValue(
      new ApiError(409, "INVITATION_EXPIRED", "This invitation can no longer be accepted.", {}),
    );

    renderHome();

    (await screen.findByRole("button", { name: "Accept invitation to Acme Inc" })).click();

    expect(await screen.findByRole("alert")).toHaveTextContent("This invitation has expired.");
  });

  it("shows the active organization's name/role and dispatches to that role's own dashboard", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([
      {
        organization: {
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
        },
        role: "owner",
        status: "active",
        joined_at: "now",
      },
    ]);
    vi.spyOn(analyticsApi, "getOverviewAnalytics").mockResolvedValue({
      period_start: "2026-01-01",
      period_end: "2026-01-31",
      employee_count: 1,
      active_tasks: 0,
      completed_tasks: 0,
      overdue_tasks: 0,
      open_requests: 0,
      monthly_invoiced: "0",
      monthly_collected: "0",
      money_by_currency: [{ currency: "USD", invoiced: "0", collected: "0" }],
    });
    vi.spyOn(analyticsApi, "getEmployeeAnalytics").mockResolvedValue([]);

    renderHome();

    await waitFor(() => expect(screen.getByTestId("active-organization")).toHaveTextContent("Viewing Acme Inc as Owner"));
    // The dispatched OwnerDashboard's own section headings, proving
    // HomePage actually rendered RoleDashboard rather than stopping at
    // the header.
    expect(await screen.findByText("Business stats")).toBeInTheDocument();
    expect(screen.getByText("Financial overview (this month)")).toBeInTheDocument();
  });
});
