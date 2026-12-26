import { describe, expect, it } from "vitest";

import { formatMoney } from "@/lib/money";

describe("formatMoney", () => {
  it("shows the currency and thousands separators", () => {
    expect(formatMoney("15431446.50", "USD", "en-US")).toBe("$15,431,446.50");
    expect(formatMoney("383.5", "EUR", "en-US")).toBe("€383.50");
  });

  it("accepts numbers as well as decimal strings", () => {
    expect(formatMoney(1000, "GBP", "en-US")).toBe("£1,000.00");
  });

  it("keeps the stored cents even for a currency usually shown without decimals", () => {
    expect(formatMoney("1000.50", "JPY", "en-US")).toBe("¥1,000.50");
  });

  it("falls back to the code for a currency Intl doesn't know", () => {
    expect(formatMoney("12.5", "XYZ1", "en-US")).toBe("XYZ1 12.50");
  });

  it("never hides a malformed amount", () => {
    expect(formatMoney("abc", "USD", "en-US")).toBe("abc USD");
  });
});
