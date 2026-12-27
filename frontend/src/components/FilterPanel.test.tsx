import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { countActiveFilters, FilterPanel } from "./FilterPanel";

// jsdom applies no CSS, so these check the classes and ARIA state that
// hide the form below md; the layout itself is checked in the browser.
function renderPanel(activeCount = 0, onSubmit = vi.fn((event) => event.preventDefault())) {
  render(
    <FilterPanel onSubmit={onSubmit} activeCount={activeCount}>
      <button type="submit">Search</button>
    </FilterPanel>,
  );
  return { onSubmit, toggle: screen.getByRole("button", { name: /^Filters/ }) };
}

describe("FilterPanel (F-22)", () => {
  it("starts collapsed on small screens and always shows from md up", () => {
    const { toggle } = renderPanel();
    const form = screen.getByRole("form", { name: "Filters" });

    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveAttribute("aria-controls", form.id);
    expect(toggle).toHaveClass("md:hidden");
    expect(form).toHaveClass("hidden", "md:flex");
  });

  it("opens on click, and closes again after searching", () => {
    const { toggle, onSubmit } = renderPanel();
    const form = screen.getByRole("form", { name: "Filters" });

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(form).not.toHaveClass("hidden");

    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(form).toHaveClass("hidden");
  });

  it("shows how many filters are in use", () => {
    renderPanel(2);
    expect(screen.getByRole("button", { name: "Filters (2)" })).toBeInTheDocument();
  });

  it("counts only filled-in values", () => {
    expect(countActiveFilters({ status: "", priority: "high", from: "2026-01-01", to: undefined })).toBe(2);
    expect(countActiveFilters({})).toBe(0);
  });
});
