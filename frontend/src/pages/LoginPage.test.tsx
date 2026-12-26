import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider, useLocation } from "react-router-dom";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import { AuthProvider } from "@/contexts/AuthContext";
import { LoginPage } from "@/pages/LoginPage";

function InvitationProbe() {
  const location = useLocation();
  return <div>Invitation page {location.search}</div>;
}

function renderLoginPage(state?: Record<string, unknown>) {
  const router = createMemoryRouter(
    [
      { path: "/login", element: <LoginPage /> },
      { path: "/", element: <div>Home page</div> },
      { path: "/invitations/accept", element: <InvitationProbe /> },
    ],
    { initialEntries: [{ pathname: "/login", state }] },
  );

  render(
    <AuthProvider>
      <RouterProvider router={router} />
    </AuthProvider>,
  );
}

describe("LoginPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows validation errors without calling the API when fields are empty", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    const loginSpy = vi.spyOn(authApi, "login");
    const user = userEvent.setup();

    renderLoginPage();
    await waitFor(() => expect(screen.getByRole("heading", { name: "Log in to FlowDesk" })).toBeInTheDocument());

    await user.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByText("Email is required")).toBeInTheDocument();
    expect(loginSpy).not.toHaveBeenCalled();
  });

  it("navigates to / on a successful login", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    vi.spyOn(authApi, "login").mockResolvedValue({
      user: { id: "u1", name: "Ada", email: "ada@example.com", status: "active", created_at: "now" },
      csrf_token: "token",
    });
    const user = userEvent.setup();

    renderLoginPage();
    await waitFor(() => expect(screen.getByRole("heading", { name: "Log in to FlowDesk" })).toBeInTheDocument());

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Log in" }));

    await waitFor(() => expect(screen.getByText("Home page")).toBeInTheDocument());
  });

  it("returns to an invitation link with its token after logging in", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    vi.spyOn(authApi, "login").mockResolvedValue({
      user: { id: "u1", name: "Ada", email: "ada@example.com", status: "active", created_at: "now" },
      csrf_token: "token",
    });
    const user = userEvent.setup();

    renderLoginPage({ from: { pathname: "/invitations/accept", search: "?token=abc123" } });
    expect(await screen.findByText(/Log in to accept your invitation/)).toBeInTheDocument();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByText("Invitation page ?token=abc123")).toBeInTheDocument();
  });

  it("surfaces the backend's error message on invalid credentials", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    vi.spyOn(authApi, "login").mockRejectedValue(
      new ApiError(401, "INVALID_CREDENTIALS", "Invalid email or password.", {}),
    );
    const user = userEvent.setup();

    renderLoginPage();
    await waitFor(() => expect(screen.getByRole("heading", { name: "Log in to FlowDesk" })).toBeInTheDocument());

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "wrong password");
    await user.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password.");
  });

  it("points an unverified account to a password reset", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    vi.spyOn(authApi, "login").mockRejectedValue(
      new ApiError(403, "EMAIL_NOT_VERIFIED", "Confirm your email address before logging in.", {}),
    );
    const user = userEvent.setup();

    renderLoginPage();
    await waitFor(() => expect(screen.getByRole("heading", { name: "Log in to FlowDesk" })).toBeInTheDocument());

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Confirm your email address before logging in.");
    expect(screen.getByRole("link", { name: "Reset your password to confirm your email" })).toHaveAttribute(
      "href",
      "/forgot-password",
    );
  });

  it("always offers a forgotten-password link", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));

    renderLoginPage();

    expect(await screen.findByRole("link", { name: "Forgot your password?" })).toHaveAttribute("href", "/forgot-password");
  });

  it("shows the wait message when logins for the account come too soon", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    vi.spyOn(authApi, "login").mockRejectedValue(
      new ApiError(429, "LOGIN_TOO_SOON", "Wait 4 seconds, then try again.", { retry_after: "4" }),
    );
    const user = userEvent.setup();

    renderLoginPage();
    await waitFor(() => expect(screen.getByRole("heading", { name: "Log in to FlowDesk" })).toBeInTheDocument());
    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Wait 4 seconds");
  });

  it("confirms a just-created account and prefills its email", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));

    renderLoginPage({ emailVerified: true, email: "ada@example.com" });

    expect(await screen.findByText("Account created. Log in to continue.")).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toHaveValue("ada@example.com");
  });

  it("confirms a password reset", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));

    renderLoginPage({ passwordReset: true, email: "ada@example.com" });

    expect(await screen.findByText("Password changed. Log in with your new password.")).toBeInTheDocument();
  });
});
