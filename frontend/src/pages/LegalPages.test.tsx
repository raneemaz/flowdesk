import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { createMemoryRouter, RouterProvider } from "react-router-dom";

import { AuthProvider } from "@/contexts/AuthContext";
import { PrivacyPolicyPage } from "@/pages/PrivacyPolicyPage";
import { RegisterPage } from "@/pages/RegisterPage";
import { TermsPage } from "@/pages/TermsPage";

function renderAt(path: string) {
  const router = createMemoryRouter(
    [
      { path: "/privacy", element: <PrivacyPolicyPage /> },
      { path: "/terms", element: <TermsPage /> },
      { path: "/register", element: <RegisterPage /> },
      { path: "/welcome", element: <div>Landing</div> },
      { path: "/login", element: <div>Login</div> },
    ],
    { initialEntries: [path] },
  );
  render(
    <AuthProvider>
      <RouterProvider router={router} />
    </AuthProvider>,
  );
  return router;
}

describe("legal pages", () => {
  it("shows the privacy policy with a contents list that links to each section", () => {
    renderAt("/privacy");

    expect(screen.getByRole("heading", { level: 1, name: "Privacy Policy" })).toBeInTheDocument();
    const contents = screen.getByRole("navigation", { name: "Contents" });
    const yourRights = screen.getByRole("link", { name: "Your rights" });
    expect(contents).toContainElement(yourRights);
    expect(yourRights).toHaveAttribute("href", "#your-rights");
    expect(document.getElementById("your-rights")).not.toBeNull();
    // Names the AI provider, since workspace figures are sent there.
    expect(screen.getAllByText(/Anthropic/).length).toBeGreaterThan(0);
  });

  it("gives a working email link for privacy requests", () => {
    renderAt("/privacy");
    const links = screen.getAllByRole("link", { name: "flowdesk.support.fd@gmail.com" });
    expect(links.length).toBeGreaterThan(0);
    expect(links[0]).toHaveAttribute("href", "mailto:flowdesk.support.fd@gmail.com");
  });

  it("links between the two documents", async () => {
    const router = renderAt("/terms");
    expect(screen.getByRole("heading", { level: 1, name: "Terms of Service" })).toBeInTheDocument();

    await userEvent.click(screen.getAllByRole("link", { name: "Privacy Policy" })[0]);
    expect(router.state.location.pathname).toBe("/privacy");
    expect(screen.getByRole("heading", { level: 1, name: "Privacy Policy" })).toBeInTheDocument();
  });

  it("opens at the top of the page, even when the link was clicked further down", async () => {
    const scrollTo = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    renderAt("/register");
    scrollTo.mockClear();

    await userEvent.click(screen.getAllByRole("link", { name: "Privacy Policy" })[0]);

    expect(await screen.findByRole("heading", { level: 1, name: "Privacy Policy" })).toBeInTheDocument();
    expect(scrollTo).toHaveBeenCalledWith(0, 0);
    scrollTo.mockRestore();
  });

  it("jumps to a section when the link names one", () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    renderAt("/privacy#your-rights");

    expect(scrollIntoView).toHaveBeenCalledTimes(1);
    expect(scrollIntoView.mock.contexts[0]).toBe(document.getElementById("your-rights"));
  });

  it("tells people signing up that they agree to the terms", () => {
    renderAt("/register");
    const notice = screen.getByText(/By creating an account, you agree to the/);
    expect(notice).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Terms of Service" })[0]).toHaveAttribute("href", "/terms");
    expect(screen.getAllByRole("link", { name: "Privacy Policy" })[0]).toHaveAttribute("href", "/privacy");
  });
});
