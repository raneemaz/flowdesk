import { render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider } from "react-router-dom";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import * as invitationsApi from "@/api/invitations";
import * as organizationsApi from "@/api/organizations";
import { AuthProvider } from "@/contexts/AuthContext";
import { OrganizationProvider } from "@/contexts/OrganizationContext";
import { AcceptInvitationPage } from "@/pages/AcceptInvitationPage";
import type { MembershipPublic } from "@/types/organization";
import type { UserPublic } from "@/types/user";

const USER: UserPublic = { id: "u1", name: "Ada", email: "ada@example.com", status: "active", created_at: "now" };

const MEMBERSHIP: MembershipPublic = {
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

function renderAt(url: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(
    [
      { path: "/invitations/accept", element: <AcceptInvitationPage /> },
      { path: "/", element: <div>Home page</div> },
      { path: "/login", element: <div>Login page</div> },
    ],
    { initialEntries: [url] },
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
  return router;
}

describe("AcceptInvitationPage", () => {
  beforeEach(() => {
    sessionStorage.setItem("flowdesk:csrf_token", "tok");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([]);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
  });

  it("accepts only when the button is pressed, then opens the new organization", async () => {
    const accept = vi.spyOn(invitationsApi, "acceptInvitationToken").mockResolvedValue(MEMBERSHIP);

    renderAt("/invitations/accept?token=abc123");

    const button = await screen.findByRole("button", { name: "Accept invitation" });
    expect(screen.getByText("ada@example.com")).toBeInTheDocument();
    expect(accept).not.toHaveBeenCalled();
    button.click();

    await waitFor(() => expect(accept).toHaveBeenCalledWith("abc123", "tok"));
    expect(await screen.findByText("Home page")).toBeInTheDocument();
    expect(localStorage.getItem("flowdesk:active_org:u1")).toBe("org-1");
  });

  it("offers to switch account when the invitation was sent to another address", async () => {
    vi.spyOn(invitationsApi, "acceptInvitationToken").mockRejectedValue(
      new ApiError(403, "INVITATION_EMAIL_MISMATCH", "This invitation was issued to a different email address.", {}),
    );
    vi.spyOn(authApi, "getCsrfToken").mockResolvedValue("tok");
    const logout = vi.spyOn(authApi, "logout").mockResolvedValue(null);

    const router = renderAt("/invitations/accept?token=abc123");

    (await screen.findByRole("button", { name: "Accept invitation" })).click();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This invitation was sent to a different email address than ada@example.com.",
    );
    screen.getByRole("button", { name: "Log out and switch account" }).click();

    expect(await screen.findByText("Login page")).toBeInTheDocument();
    expect(logout).toHaveBeenCalled();
    expect(router.state.location.state).toEqual({ from: { pathname: "/invitations/accept", search: "?token=abc123" } });
  });

  it("explains an expired invitation", async () => {
    vi.spyOn(invitationsApi, "acceptInvitationToken").mockRejectedValue(
      new ApiError(409, "INVITATION_EXPIRED", "This invitation can no longer be accepted.", {}),
    );

    renderAt("/invitations/accept?token=abc123");

    (await screen.findByRole("button", { name: "Accept invitation" })).click();
    expect(await screen.findByRole("alert")).toHaveTextContent("This invitation has expired.");
    // Pressing Accept again can't help.
    expect(screen.queryByRole("button", { name: "Accept invitation" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to home" })).toBeInTheDocument();
  });

  it("says so when the link has no token", async () => {
    renderAt("/invitations/accept");

    expect(await screen.findByText(/This link is missing its invitation code/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Accept invitation" })).not.toBeInTheDocument();
  });
});
