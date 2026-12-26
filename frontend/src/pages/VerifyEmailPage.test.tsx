import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider, useLocation } from "react-router-dom";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import { VerifyEmailPage } from "@/pages/VerifyEmailPage";

function LoginProbe() {
  const location = useLocation();
  const state = location.state as { emailVerified?: boolean; email?: string } | null;
  return (
    <div>
      Login page {state?.emailVerified ? "verified" : ""} {state?.email}
    </div>
  );
}

function renderAt(entry: string) {
  const router = createMemoryRouter(
    [
      { path: "/verify-email", element: <VerifyEmailPage /> },
      { path: "/login", element: <LoginProbe /> },
      { path: "/register", element: <div>Register page</div> },
    ],
    { initialEntries: [entry] },
  );
  render(<RouterProvider router={router} />);
}

async function fillIn(user: ReturnType<typeof userEvent.setup>, password = "correct horse battery", confirm = password) {
  await user.type(await screen.findByLabelText("Name"), "Ada Lovelace");
  await user.type(screen.getByLabelText("Password"), password);
  await user.type(screen.getByLabelText("Confirm password"), confirm);
  await user.click(screen.getByRole("button", { name: "Create account" }));
}

describe("VerifyEmailPage", () => {
  let lookupSpy: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    lookupSpy = vi.spyOn(authApi, "lookupVerificationLink").mockResolvedValue({ email: "ada@example.com" });
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows the full address the link confirms, with a warning, before anything is set", async () => {
    lookupSpy.mockResolvedValue({ email: "someone.else@example.org" });
    renderAt("/verify-email#token=abc123");

    expect(await screen.findByTestId("link-address")).toHaveTextContent("someone.else@example.org");
    expect(screen.getByText(/creating a FlowDesk account for/)).toBeInTheDocument();
    expect(screen.getByText("Not your address? Don't continue.")).toBeInTheDocument();
    expect(lookupSpy).toHaveBeenCalledWith({ token: "abc123" });
  });

  it("shows no form until the address is known", async () => {
    lookupSpy.mockReturnValue(new Promise(() => {}));
    renderAt("/verify-email#token=abc123");

    expect(await screen.findByText("Checking your link…")).toBeInTheDocument();
    expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Create account" })).not.toBeInTheDocument();
  });

  it("shows the invalid-link message when the lookup refuses the link", async () => {
    const verifySpy = vi.spyOn(authApi, "verifyEmail");
    lookupSpy.mockRejectedValue(new ApiError(400, "INVALID_VERIFICATION_LINK", "invalid", {}));
    renderAt("/verify-email#token=expired");

    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or has expired");
    expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
    expect(verifySpy).not.toHaveBeenCalled();
  });

  it("creates the account with the token from the link and the chosen name and password", async () => {
    const verifySpy = vi.spyOn(authApi, "verifyEmail").mockResolvedValue({ email: "ada@example.com" });
    const user = userEvent.setup();
    renderAt("/verify-email#token=abc123");

    await fillIn(user);

    await waitFor(() => expect(screen.getByText(/Login page verified ada@example.com/)).toBeInTheDocument());
    expect(verifySpy).toHaveBeenCalledWith({ token: "abc123", name: "Ada Lovelace", password: "correct horse battery" });
  });

  it("takes the token out of the address bar but still uses it", async () => {
    const verifySpy = vi.spyOn(authApi, "verifyEmail").mockResolvedValue({ email: "ada@example.com" });
    window.history.replaceState(null, "", "/verify-email#token=abc123");
    const user = userEvent.setup();
    renderAt("/verify-email#token=abc123");

    await waitFor(() => expect(window.location.hash).toBe(""));
    expect(window.location.pathname).toBe("/verify-email");
    await fillIn(user);

    await waitFor(() => expect(verifySpy).toHaveBeenCalledWith(expect.objectContaining({ token: "abc123" })));
    window.history.replaceState(null, "", "/");
  });

  it("also accepts the token as a query parameter", async () => {
    const verifySpy = vi.spyOn(authApi, "verifyEmail").mockResolvedValue({ email: "ada@example.com" });
    const user = userEvent.setup();
    renderAt("/verify-email?token=from-query");

    await fillIn(user);

    await waitFor(() => expect(verifySpy).toHaveBeenCalledWith(expect.objectContaining({ token: "from-query" })));
  });

  it("checks the name and password before calling the API", async () => {
    const verifySpy = vi.spyOn(authApi, "verifyEmail");
    const user = userEvent.setup();
    renderAt("/verify-email#token=abc123");

    await user.click(await screen.findByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Name is required.")).toBeInTheDocument();

    await fillIn(user, "short");
    expect(await screen.findByText("Password must be at least 8 characters.")).toBeInTheDocument();
    expect(verifySpy).not.toHaveBeenCalled();
  });

  it("rejects mismatched password confirmation without calling the API", async () => {
    const verifySpy = vi.spyOn(authApi, "verifyEmail");
    const user = userEvent.setup();
    renderAt("/verify-email#token=abc123");

    await fillIn(user, "correct horse battery", "something else");

    expect(await screen.findByText("Passwords do not match.")).toBeInTheDocument();
    expect(verifySpy).not.toHaveBeenCalled();
  });

  it("explains an invalid or expired link and points to sign-up", async () => {
    vi.spyOn(authApi, "verifyEmail").mockRejectedValue(
      new ApiError(400, "INVALID_VERIFICATION_LINK", "This confirmation link is invalid or has expired.", {}),
    );
    const user = userEvent.setup();
    renderAt("/verify-email#token=used-token");

    await fillIn(user);

    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or has expired");
    expect(screen.getByRole("link", { name: "Sign up again" })).toHaveAttribute("href", "/register");
  });

  it("shows the invalid-link message straight away when the link has no token", async () => {
    const verifySpy = vi.spyOn(authApi, "verifyEmail");
    renderAt("/verify-email");

    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or has expired");
    expect(verifySpy).not.toHaveBeenCalled();
  });
});
