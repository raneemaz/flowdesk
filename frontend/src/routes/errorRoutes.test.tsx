import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { routes } from "@/routes/router";
import { RouteErrorPage } from "@/pages/StatusPages";

// F-08: unknown URLs and render errors used to show React Router's
// "Hey developer" screen.
describe("unknown URLs and render errors", () => {
  it("shows a friendly not-found page for an unknown URL", async () => {
    const router = createMemoryRouter(routes, { initialEntries: ["/this-page-does-not-exist"] });
    render(<RouterProvider router={router} />);

    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to FlowDesk" })).toHaveAttribute("href", "/");
    expect(screen.queryByText(/Hey developer/)).not.toBeInTheDocument();
  });

  it("shows a recoverable error screen when a page throws while rendering", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    function Broken(): never {
      throw new Error("boom");
    }
    const router = createMemoryRouter(
      [{ path: "/", errorElement: <RouteErrorPage />, children: [{ index: true, element: <Broken /> }] }],
      { initialEntries: ["/"] },
    );
    const reload = vi.fn();
    vi.stubGlobal("location", { ...window.location, reload });
    const user = userEvent.setup();

    render(<RouterProvider router={router} />);

    expect(await screen.findByRole("heading", { name: "Something went wrong" })).toBeInTheDocument();
    expect(screen.queryByText("boom")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to FlowDesk" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Reload the page" }));
    expect(reload).toHaveBeenCalled();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });
});
