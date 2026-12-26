import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { RevenueByDayChart } from "@/features/analytics/charts";

describe("RevenueByDayChart", () => {
  it("draws one chart per currency, never one line across currencies (F-01)", () => {
    render(
      <RevenueByDayChart
        data={[
          { date: "2026-03-10", currency: "EUR", amount: "100.00" },
          { date: "2026-03-10", currency: "USD", amount: "250.00" },
        ]}
      />,
    );

    expect(screen.getByRole("heading", { name: "EUR" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "USD" })).toBeInTheDocument();
  });

  it("adds no currency heading when there is only one currency", () => {
    render(<RevenueByDayChart data={[{ date: "2026-03-10", currency: "USD", amount: "250.00" }]} />);

    expect(screen.queryByRole("heading")).not.toBeInTheDocument();
  });
});
