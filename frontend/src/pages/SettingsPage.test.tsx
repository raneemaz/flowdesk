import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider } from "react-router-dom";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import * as organizationsApi from "@/api/organizations";
import * as settingsApi from "@/api/settings";
import { AuthProvider } from "@/contexts/AuthContext";
import { OrganizationProvider } from "@/contexts/OrganizationContext";
import { SettingsPage } from "@/pages/SettingsPage";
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

const MEMBERS: settingsApi.MemberPublic[] = [
  { membership_id: "m1", user_id: "u1", name: "Ada", email: "ada@example.com", role: "owner", status: "active", joined_at: "now" },
  { membership_id: "m2", user_id: "u2", name: "Bea", email: "bea@example.com", role: "employee", status: "active", joined_at: "now" },
  { membership_id: "m3", user_id: "u3", name: "Cy", email: "cy@example.com", role: "manager", status: "active", joined_at: "now" },
];

function renderPage(initial = "/settings") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter([{ path: "/settings", element: <SettingsPage /> }], { initialEntries: [initial] });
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

function mockAuthenticated(role: MembershipPublic["role"]) {
  vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
  vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([
    { organization: ORG, role, status: "active", joined_at: "now" },
  ]);
  sessionStorage.setItem("flowdesk:csrf_token", "csrf-abc");
}

describe("SettingsPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    sessionStorage.clear();
    localStorage.clear();
  });

  it("shows Organization, Members and My account to an owner", async () => {
    mockAuthenticated("owner");
    renderPage();

    expect(await screen.findByRole("button", { name: "Members" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "My account" })).toBeInTheDocument();
    expect(screen.getByLabelText("Name")).toHaveValue("Acme Inc");
  });

  it("links to the Privacy Policy and Terms from a Legal section, for every role", async () => {
    mockAuthenticated("employee");
    renderPage("/settings?section=legal");

    expect(await screen.findByRole("heading", { name: "Privacy and terms" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Legal" })).toHaveAttribute("aria-current", "page");
    const privacy = screen.getByRole("link", { name: /Privacy Policy/ });
    expect(privacy).toHaveAttribute("href", "/privacy");
    expect(privacy).toHaveAttribute("target", "_blank");
    expect(screen.getByRole("link", { name: /Terms of Service/ })).toHaveAttribute("href", "/terms");
  });

  it("shows an employee a read-only organization profile and no Members section", async () => {
    mockAuthenticated("employee");
    renderPage();

    expect(await screen.findByLabelText("Name")).toBeDisabled();
    expect(screen.getByLabelText("Phone")).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Members" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();
  });

  it("sends only the fields the owner changed", async () => {
    mockAuthenticated("owner");
    const updateSpy = vi.spyOn(settingsApi, "updateOrganization").mockResolvedValue({ ...ORG, phone: "+1 555 0100" });
    const user = userEvent.setup();
    renderPage();

    await user.type(await screen.findByLabelText("Phone"), "+1 555 0100");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith("org-1", { phone: "+1 555 0100" }, "csrf-abc"));
    expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
  });

  it("lets a manager edit contact details but not owner-only fields", async () => {
    mockAuthenticated("manager");
    const updateSpy = vi.spyOn(settingsApi, "updateOrganization").mockResolvedValue({ ...ORG, address: "1 Main St" });
    const user = userEvent.setup();
    renderPage();

    expect(await screen.findByLabelText("Name")).toBeDisabled();
    expect(screen.getByLabelText("Currency")).toBeDisabled();
    await user.type(screen.getByLabelText("Address"), "1 Main St");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith("org-1", { address: "1 Main St" }, "csrf-abc"));
  });

  it("changes a member's role", async () => {
    mockAuthenticated("owner");
    vi.spyOn(settingsApi, "listMembers").mockResolvedValue(MEMBERS);
    const updateSpy = vi.spyOn(settingsApi, "updateMember").mockResolvedValue({ ...MEMBERS[1], role: "accountant" });
    const user = userEvent.setup();
    renderPage("/settings?section=members");

    await user.selectOptions(await screen.findByLabelText("Role for Bea"), "accountant");

    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith("org-1", "m2", { role: "accountant" }, "csrf-abc"));
    // Your own row is never editable.
    expect(screen.queryByLabelText("Role for Ada")).not.toBeInTheDocument();
  });

  it("removes a member's access only after confirming", async () => {
    mockAuthenticated("owner");
    vi.spyOn(settingsApi, "listMembers").mockResolvedValue(MEMBERS);
    const updateSpy = vi.spyOn(settingsApi, "updateMember").mockResolvedValue({ ...MEMBERS[1], status: "inactive" });
    const user = userEvent.setup();
    renderPage("/settings?section=members");

    const beaRow = (await screen.findByText("bea@example.com")).closest("li")!;
    await user.click(within(beaRow).getByRole("button", { name: "Remove access" }));
    expect(updateSpy).not.toHaveBeenCalled();
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove access" }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith("org-1", "m2", { status: "inactive" }, "csrf-abc"));
  });

  it("after removing access, names the open work left with them and links to it", async () => {
    mockAuthenticated("owner");
    vi.spyOn(settingsApi, "listMembers").mockResolvedValue(MEMBERS);
    vi.spyOn(settingsApi, "updateMember").mockResolvedValue({
      ...MEMBERS[1],
      status: "inactive",
      open_assignments: { open_tasks: 3, open_requests: 1 },
    });
    const user = userEvent.setup();
    renderPage("/settings?section=members");

    const beaRow = (await screen.findByText("bea@example.com")).closest("li")!;
    await user.click(within(beaRow).getByRole("button", { name: "Remove access" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove access" }));

    const notice = await screen.findByRole("status");
    expect(notice).toHaveTextContent("Bea still has 3 open tasks and 1 open request.");
    expect(within(notice).getByRole("link", { name: "Review their tasks" })).toHaveAttribute("href", "/tasks?assignee=m2");
    expect(within(notice).getByRole("link", { name: "Review their requests" })).toHaveAttribute("href", "/requests?assignee=m2");

    await user.click(within(notice).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows no notice when the removed member had no open work", async () => {
    mockAuthenticated("owner");
    vi.spyOn(settingsApi, "listMembers").mockResolvedValue(MEMBERS);
    const updateSpy = vi.spyOn(settingsApi, "updateMember").mockResolvedValue({
      ...MEMBERS[1],
      status: "inactive",
      open_assignments: { open_tasks: 0, open_requests: 0 },
    });
    const user = userEvent.setup();
    renderPage("/settings?section=members");

    const beaRow = (await screen.findByText("bea@example.com")).closest("li")!;
    await user.click(within(beaRow).getByRole("button", { name: "Remove access" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove access" }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("shows why a role change was refused", async () => {
    mockAuthenticated("owner");
    vi.spyOn(settingsApi, "listMembers").mockResolvedValue(MEMBERS);
    vi.spyOn(settingsApi, "updateMember").mockRejectedValue(
      new ApiError(409, "LAST_OWNER", "The organization must keep at least one active owner.", {}),
    );
    const user = userEvent.setup();
    renderPage("/settings?section=members");

    await user.selectOptions(await screen.findByLabelText("Role for Cy"), "employee");

    expect(await screen.findByRole("alert")).toHaveTextContent("at least one active owner");
  });

  it("does not let a manager change an owner or another manager", async () => {
    mockAuthenticated("manager");
    vi.spyOn(settingsApi, "listMembers").mockResolvedValue([
      MEMBERS[0],
      MEMBERS[1],
      { ...MEMBERS[2], user_id: "u9", name: "Dee", email: "dee@example.com", membership_id: "m9" },
    ]);
    renderPage("/settings?section=members");

    expect(await screen.findByLabelText("Role for Bea")).toBeInTheDocument();
    expect(screen.queryByLabelText("Role for Ada")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Role for Dee")).not.toBeInTheDocument();
  });

  it("does not let a manager grant, change or remove the Accountant role", async () => {
    mockAuthenticated("manager");
    vi.spyOn(settingsApi, "listMembers").mockResolvedValue([
      MEMBERS[0],
      MEMBERS[1],
      { membership_id: "m4", user_id: "u4", name: "Eve", email: "eve@example.com", role: "accountant", status: "active", joined_at: "now" },
    ]);
    const user = userEvent.setup();
    renderPage("/settings?section=members");

    const bea = await screen.findByLabelText("Role for Bea");
    const options = Array.from((bea as HTMLSelectElement).options).map((option) => option.value);
    expect(options).toEqual(["employee", "customer_support"]);
    // An existing Accountant is read-only for a manager: no role picker,
    // no Remove access.
    expect(screen.queryByLabelText("Role for Eve")).not.toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Remove access" })).toHaveLength(1);

    // The invite dialog offers no Accountant either.
    await user.click(screen.getByRole("button", { name: "+ Invite employee" }));
    const inviteRole = await screen.findByLabelText("Role", { exact: true });
    expect(Array.from((inviteRole as HTMLSelectElement).options).map((option) => option.value)).not.toContain("accountant");
  });

  it("updates the signed-in user's name", async () => {
    mockAuthenticated("employee");
    const updateSpy = vi.spyOn(settingsApi, "updateProfile").mockResolvedValue({ ...USER, name: "Ada Lovelace" });
    const user = userEvent.setup();
    renderPage("/settings?section=account");

    const name = await screen.findByLabelText("Your name");
    await user.clear(name);
    await user.type(name, "Ada Lovelace");
    await user.click(screen.getByRole("button", { name: "Save name" }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledWith({ name: "Ada Lovelace" }, "csrf-abc"));
    expect(await screen.findByText("Name saved.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toBeDisabled();
  });

  it("changes the password and reports a wrong current password", async () => {
    mockAuthenticated("employee");
    const changeSpy = vi
      .spyOn(settingsApi, "changePassword")
      .mockRejectedValueOnce(
        new ApiError(400, "INVALID_CURRENT_PASSWORD", "Your current password is incorrect.", {
          current_password: "Incorrect password.",
        }),
      )
      .mockResolvedValueOnce(null);
    const user = userEvent.setup();
    renderPage("/settings?section=account");

    await user.type(await screen.findByLabelText("Current password"), "wrong one");
    await user.type(screen.getByLabelText("New password"), "brand new password");
    await user.type(screen.getByLabelText("Confirm new password"), "brand new password");
    await user.click(screen.getByRole("button", { name: "Change password" }));
    expect(await screen.findByText("That's not your current password.")).toBeInTheDocument();

    const current = screen.getByLabelText("Current password");
    await user.clear(current);
    await user.type(current, "right one");
    await user.click(screen.getByRole("button", { name: "Change password" }));

    await waitFor(() =>
      expect(changeSpy).toHaveBeenLastCalledWith(
        { current_password: "right one", new_password: "brand new password" },
        "csrf-abc",
      ),
    );
    expect(await screen.findByText("Password changed.")).toBeInTheDocument();
  });

  it("checks that the two new passwords match before sending", async () => {
    mockAuthenticated("employee");
    const changeSpy = vi.spyOn(settingsApi, "changePassword").mockResolvedValue(null);
    const user = userEvent.setup();
    renderPage("/settings?section=account");

    await user.type(await screen.findByLabelText("Current password"), "current one");
    await user.type(screen.getByLabelText("New password"), "brand new password");
    await user.type(screen.getByLabelText("Confirm new password"), "different password");
    await user.click(screen.getByRole("button", { name: "Change password" }));

    expect(await screen.findByText("The two new passwords don't match.")).toBeInTheDocument();
    expect(changeSpy).not.toHaveBeenCalled();
  });
  it("uploads a logo and shows it from the API", async () => {
    mockAuthenticated("owner");
    const withLogo = { ...ORG, logo: "/api/v1/organizations/org-1/logo?v=abc" };
    const uploadSpy = vi.spyOn(settingsApi, "uploadOrganizationLogo").mockResolvedValue(withLogo);
    const user = userEvent.setup();
    renderPage();

    const file = new File(["png-bytes"], "logo.png", { type: "image/png" });
    await user.upload(await screen.findByLabelText("Upload logo"), file);

    await waitFor(() => expect(uploadSpy).toHaveBeenCalledWith("org-1", file, "csrf-abc"));
    expect(await screen.findByText("Logo updated.")).toBeInTheDocument();
  });

  it("refuses a non-PNG/JPEG file before uploading", async () => {
    mockAuthenticated("owner");
    const uploadSpy = vi.spyOn(settingsApi, "uploadOrganizationLogo");
    const user = userEvent.setup({ applyAccept: false });
    renderPage();

    const file = new File(["<svg/>"], "logo.svg", { type: "image/svg+xml" });
    await user.upload(await screen.findByLabelText("Upload logo"), file);

    expect(await screen.findByText("Choose a PNG or JPEG image.")).toBeInTheDocument();
    expect(uploadSpy).not.toHaveBeenCalled();
  });

  it("shows the stored logo with replace and remove for an owner", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([
      { organization: { ...ORG, logo: "/api/v1/organizations/org-1/logo?v=abc" }, role: "owner", status: "active", joined_at: "now" },
    ]);
    sessionStorage.setItem("flowdesk:csrf_token", "csrf-abc");
    const removeSpy = vi.spyOn(settingsApi, "removeOrganizationLogo").mockResolvedValue(ORG);
    const user = userEvent.setup();
    renderPage();

    const image = await screen.findByRole("img", { name: "Acme Inc logo" });
    expect(image).toHaveAttribute("src", "/api/v1/organizations/org-1/logo?v=abc");
    expect(screen.getByRole("button", { name: "Replace logo" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove" }));

    await waitFor(() => expect(removeSpy).toHaveBeenCalledWith("org-1", "csrf-abc"));
  });

  it("tells the owner to re-upload a logo that was only a link, without loading it", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(organizationsApi, "listOrganizations").mockResolvedValue([
      {
        organization: { ...ORG, legacy_logo_url: "https://old.example.com/logo.png" },
        role: "owner",
        status: "active",
        joined_at: "now",
      },
    ]);
    sessionStorage.setItem("flowdesk:csrf_token", "csrf-abc");
    renderPage();

    expect(await screen.findByText(/Logo links are no longer used on invoices/)).toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  it("does not offer logo controls to an employee", async () => {
    mockAuthenticated("employee");
    renderPage();

    expect(await screen.findByText("No logo")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload logo" })).not.toBeInTheDocument();
  });
});
