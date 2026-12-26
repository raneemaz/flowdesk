import { describe, expect, it } from "vitest";

import { todayInTimezone } from "@/lib/dates";

describe("todayInTimezone", () => {
  const instant = new Date("2026-12-26T23:30:00Z");

  it("uses the organization's calendar date, not UTC's", () => {
    expect(todayInTimezone("UTC", instant)).toBe("2026-12-26");
    expect(todayInTimezone("Pacific/Kiritimati", instant)).toBe("2026-12-27");
    expect(todayInTimezone("Pacific/Pago_Pago", instant)).toBe("2026-12-26");
  });

  it("falls back instead of throwing on an unknown zone", () => {
    expect(todayInTimezone("Not/AZone", instant)).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });
});
