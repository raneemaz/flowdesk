import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider, useLocation } from "react-router-dom";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import { ForgotPasswordPage } from "@/pages/ForgotPasswordPage";
import { ResetPasswordPage } from "@/pages/ResetPasswordPage";

function LoginProbe() {
  const location = useLocation();
  const state = location.state as { passwordReset?: boolean; email?: string } | null;
  return (
    <div>
      Login page {state?.passwordReset ? "reset" : ""} {state?.email}
    </div>
  );
}

function renderAt(entry: string) {
  const router = createMemoryRouter(
    [
      { path: "/forgot-password", element: <ForgotPasswordPage /> },
      { path: "/reset-password", element: <ResetPasswordPage /> },
      { path: "/login", element: <LoginProbe /> },
    ],
    { initialEntries: [entry] },
  );
  render(<RouterProvider router={router} />);
}

describe("ForgotPasswordPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("asks for a reset link and answers without saying whether the account exists", async () => {
    const requestSpy = vi.spyOn(authApi, "requestPasswordReset").mockResolvedValue(null);
    const user = userEvent.setup();
    renderAt("/forgot-password");

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(await screen.findByRole("status")).toHaveTextContent("If ada@example.com has a FlowDesk account");
    expect(requestSpy).toHaveBeenCalledWith({ email: "ada@example.com", turnstile_token: undefined });
  });

  it("checks the email before calling the API", async () => {
    const requestSpy = vi.spyOn(authApi, "requestPasswordReset");
    const user = userEvent.setup();
    renderAt("/forgot-password");

    await user.type(screen.getByLabelText("Email"), "nope");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(await screen.findByText("Enter a valid email address.")).toBeInTheDocument();
    expect(requestSpy).not.toHaveBeenCalled();
  });

  it("surfaces a backend error", async () => {
    vi.spyOn(authApi, "requestPasswordReset").mockRejectedValue(
      new ApiError(429, "TOO_MANY_REQUESTS", "Too many requests.", {}),
    );
    const user = userEvent.setup();
    renderAt("/forgot-password");

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Too many requests.");
  });
});

describe("ResetPasswordPage", () => {
  let lookupSpy: ReturnType<typeof vi.spyOn>;
  beforeEach(() => {
    lookupSpy = vi.spyOn(authApi, "lookupResetLink").mockResolvedValue({ email: "ada@example.com" });
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows the full address of the account the link resets, with a warning", async () => {
    lookupSpy.mockResolvedValue({ email: "someone.else@example.org" });
    renderAt("/reset-password#token=reset-abc");

    expect(await screen.findByTestId("link-address")).toHaveTextContent("someone.else@example.org");
    expect(screen.getByText(/new password for the FlowDesk account/)).toBeInTheDocument();
    expect(screen.getByText("Not your address? Don't continue.")).toBeInTheDocument();
    expect(lookupSpy).toHaveBeenCalledWith({ token: "reset-abc" });
  });

  it("shows no form until the address is known, and the invalid-link message if the lookup refuses it", async () => {
    lookupSpy.mockRejectedValue(new ApiError(400, "INVALID_RESET_LINK", "invalid", {}));
    renderAt("/reset-password#token=expired");

    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or has expired");
    expect(screen.queryByLabelText("New password")).not.toBeInTheDocument();
  });

  async function choose(user: ReturnType<typeof userEvent.setup>, password: string, confirm = password) {
    await user.type(await screen.findByLabelText("New password"), password);
    await user.type(screen.getByLabelText("Confirm new password"), confirm);
    await user.click(screen.getByRole("button", { name: "Set new password" }));
  }

  it("sets the new password with the token from the link, then goes to log in", async () => {
    const resetSpy = vi.spyOn(authApi, "resetPassword").mockResolvedValue({ email: "ada@example.com" });
    const user = userEvent.setup();
    renderAt("/reset-password#token=reset-abc");

    await choose(user, "a brand new passphrase");

    await waitFor(() => expect(screen.getByText(/Login page reset ada@example.com/)).toBeInTheDocument());
    expect(resetSpy).toHaveBeenCalledWith({ token: "reset-abc", new_password: "a brand new passphrase" });
  });

  it("takes the token out of the address bar but still uses it", async () => {
    const resetSpy = vi.spyOn(authApi, "resetPassword").mockResolvedValue({ email: "ada@example.com" });
    window.history.replaceState(null, "", "/reset-password#token=reset-abc");
    const user = userEvent.setup();
    renderAt("/reset-password#token=reset-abc");

    await waitFor(() => expect(window.location.hash).toBe(""));
    expect(window.location.pathname).toBe("/reset-password");
    await choose(user, "a brand new passphrase");

    await waitFor(() => expect(resetSpy).toHaveBeenCalledWith({ token: "reset-abc", new_password: "a brand new passphrase" }));
    window.history.replaceState(null, "", "/");
  });

  it("checks the new password before calling the API", async () => {
    const resetSpy = vi.spyOn(authApi, "resetPassword");
    const user = userEvent.setup();
    renderAt("/reset-password#token=reset-abc");

    await choose(user, "short");
    expect(await screen.findByText("Password must be at least 8 characters.")).toBeInTheDocument();
    expect(resetSpy).not.toHaveBeenCalled();
  });

  it("rejects a mismatched confirmation", async () => {
    const resetSpy = vi.spyOn(authApi, "resetPassword");
    const user = userEvent.setup();
    renderAt("/reset-password#token=reset-abc");

    await choose(user, "a brand new passphrase", "something else");
    expect(await screen.findByText("Passwords do not match.")).toBeInTheDocument();
    expect(resetSpy).not.toHaveBeenCalled();
  });

  it("explains an invalid or expired link and offers a new one", async () => {
    vi.spyOn(authApi, "resetPassword").mockRejectedValue(
      new ApiError(400, "INVALID_RESET_LINK", "This password reset link is invalid or has expired.", {}),
    );
    const user = userEvent.setup();
    renderAt("/reset-password#token=used");

    await choose(user, "a brand new passphrase");

    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or has expired");
    expect(screen.getByRole("link", { name: "Ask for a new link" })).toHaveAttribute("href", "/forgot-password");
  });

  it("shows the invalid-link message straight away when the link has no token", async () => {
    renderAt("/reset-password");

    expect(await screen.findByRole("alert")).toHaveTextContent("invalid or has expired");
  });
});
