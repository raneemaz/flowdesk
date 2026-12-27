import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import { ConnectionBanner } from "@/components/ConnectionBanner";

// F-10: while the server can't be reached, say so instead of leaving
// panels to fail one by one.
describe("ConnectionBanner", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("appears while the server is unreachable and goes once it answers", async () => {
    render(<ConnectionBanner />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await act(async () => {
      await apiFetch("/a").catch(() => {});
    });
    expect(screen.getByRole("status")).toHaveTextContent("Can't reach FlowDesk. Retrying…");

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ status: 200, json: () => Promise.resolve({ success: true, message: "ok", data: 1 }) }),
    );
    await act(async () => {
      await apiFetch("/a");
    });
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });
});
