import { render, screen, within } from "@testing-library/react";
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
  it("says that deleting a task leaves its title in the activity record (F-15)", () => {
    renderAt("/privacy");

    const retention = document.getElementById("retention");
    expect(retention).not.toBeNull();
    expect(retention).toHaveTextContent(
      "removes it permanently, but the activity record keeps an entry saying who deleted it and when, including its title.",
    );
  });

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

  it("opens a new email to the support address when it is clicked", () => {
    renderAt("/privacy");
    const link = screen.getAllByRole("link", { name: /flowdesk\.support\.fd@gmail\.com/ })[0];
    const href = new URL(link.getAttribute("href")!);
    expect(href.origin).toBe("https://mail.google.com");
    expect(href.searchParams.get("view")).toBe("cm");
    expect(href.searchParams.get("to")).toBe("flowdesk.support.fd@gmail.com");
    expect(link).toHaveAttribute("target", "_blank");
  });

  it("offers other ways to email from the arrow beside the address", async () => {
    renderAt("/privacy");
    await userEvent.click(screen.getAllByRole("button", { name: "Other ways to email us" })[0]);

    const menu = screen.getByRole("menu");
    expect(within(menu).getByRole("menuitem", { name: "Default email app" })).toHaveAttribute(
      "href",
      "mailto:flowdesk.support.fd@gmail.com?subject=FlowDesk%20privacy%20request",
    );
    expect(within(menu).getByRole("menuitem", { name: "Outlook" })).toHaveAttribute("target", "_blank");
    expect(within(menu).getByRole("menuitem", { name: "Copy address" })).toBeInTheDocument();

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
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
    const notice = screen.getByText(/By continuing, you agree to the/);
    expect(notice).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Terms of Service" })[0]).toHaveAttribute("href", "/terms");
    expect(screen.getAllByRole("link", { name: "Privacy Policy" })[0]).toHaveAttribute("href", "/privacy");
  });
});
