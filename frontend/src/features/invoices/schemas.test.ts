import { describe, expect, it } from "vitest";

import { createPaymentSchema, lineItemSchema } from "./schemas";

const item = (overrides: Record<string, string>) => ({
  description: "Widget",
  quantity: "1",
  unit_price: "5.00",
  tax_rate: "",
  ...overrides,
});

describe("invoice number fields", () => {
  it("accepts whole numbers and up to 2 decimal places", () => {
    expect(lineItemSchema.safeParse(item({ quantity: "1.5", unit_price: "100", tax_rate: "7.25" })).success).toBe(true);
  });

  it("rejects more than 2 decimal places, as the server does", () => {
    const result = lineItemSchema.safeParse(item({ quantity: "0.001" }));
    expect(result.success).toBe(false);
    expect(result.error?.issues[0].message).toBe("Quantity must be a number with at most 2 decimal places.");
    expect(lineItemSchema.safeParse(item({ unit_price: "5.005" })).success).toBe(false);
    expect(lineItemSchema.safeParse(item({ tax_rate: "7.125" })).success).toBe(false);
  });

  it("rejects text and negative numbers", () => {
    expect(lineItemSchema.safeParse(item({ quantity: "abc" })).success).toBe(false);
    expect(lineItemSchema.safeParse(item({ unit_price: "-5" })).success).toBe(false);
  });

  it("applies the same rule to payment amounts", () => {
    const payment = { amount: "10.005", payment_date: "2026-01-15", method: "cash", reference: "", notes: "" };
    expect(createPaymentSchema.safeParse(payment).success).toBe(false);
    expect(createPaymentSchema.safeParse({ ...payment, amount: "10.05" }).success).toBe(true);
  });
});
