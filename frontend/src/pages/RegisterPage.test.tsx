import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider } from "react-router-dom";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import { AuthProvider } from "@/contexts/AuthContext";
import { RegisterPage } from "@/pages/RegisterPage";

function renderRegisterPage() {
  const router = createMemoryRouter(
    [
      { path: "/register", element: <RegisterPage /> },
      { path: "/login", element: <div>Login page</div> },
    ],
    { initialEntries: ["/register"] },
  );

  render(
    <AuthProvider>
      <RouterProvider router={router} />
    </AuthProvider>,
  );
}

async function openForm() {
  vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
  renderRegisterPage();
  await waitFor(() =>
    expect(screen.getByRole("heading", { name: "Create your FlowDesk account" })).toBeInTheDocument(),
  );
}

describe("RegisterPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("asks only for the email - no name or password fields", async () => {
    await openForm();

    expect(screen.getByLabelText("Email")).toBeInTheDocument();
    expect(screen.queryByLabelText("Name")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Password")).not.toBeInTheDocument();
  });

  it("rejects an invalid email without calling the API", async () => {
    const registerSpy = vi.spyOn(authApi, "register");
    const user = userEvent.setup();
    await openForm();

    await user.type(screen.getByLabelText("Email"), "not-an-email");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByText("Enter a valid email address.")).toBeInTheDocument();
    expect(registerSpy).not.toHaveBeenCalled();
  });

  it("sends only the email and shows the check-your-email step, without starting a session", async () => {
    const registerSpy = vi.spyOn(authApi, "register").mockResolvedValue(null);
    const loginSpy = vi.spyOn(authApi, "login");
    const user = userEvent.setup();
    await openForm();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
    expect(screen.getByText("ada@example.com")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Log in" })).toHaveAttribute("href", "/login");
    expect(registerSpy).toHaveBeenCalledWith({ email: "ada@example.com", turnstile_token: undefined });
    expect(loginSpy).not.toHaveBeenCalled();
  });

  it("can send the email again from the check-your-email step", async () => {
    vi.spyOn(authApi, "register").mockResolvedValue(null);
    const resendSpy = vi.spyOn(authApi, "resendVerification").mockResolvedValue(null);
    const user = userEvent.setup();
    await openForm();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.click(screen.getByRole("button", { name: "Continue" }));
    await user.click(await screen.findByRole("button", { name: "Send the link again" }));

    expect(resendSpy).toHaveBeenCalledWith({ email: "ada@example.com", turnstile_token: undefined });
    expect(await screen.findByRole("status")).toHaveTextContent("same link");
  });

  it("surfaces an error from the backend and stays on the form", async () => {
    vi.spyOn(authApi, "register").mockRejectedValue(
      new ApiError(422, "VALIDATION_ERROR", "Validation failed", { email: "value is not a valid email address" }),
    );
    const user = userEvent.setup();
    await openForm();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.click(screen.getByRole("button", { name: "Continue" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Validation failed");
    expect(screen.queryByRole("heading", { name: "Check your email" })).not.toBeInTheDocument();
  });
});
