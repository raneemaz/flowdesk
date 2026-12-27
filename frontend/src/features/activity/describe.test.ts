import { describe, expect, it } from "vitest";

import { describeActivity } from "@/features/activity/describe";
import type { ActivityLogPublic } from "@/types/activity";

function entry(overrides: Partial<ActivityLogPublic>): ActivityLogPublic {
  return {
    id: "a1",
    organization_id: "org-1",
    actor_membership_id: "m1",
    action: "payment_voided",
    entity_type: "payment",
    entity_id: "p1",
    metadata: {},
    created_at: "2026-01-20T10:00:00Z",
    amounts_hidden: false,
    ...overrides,
  };
}

describe("describeActivity: payment_voided (F-03)", () => {
  it("names the amount and reason and links to the invoice", () => {
    const described = describeActivity(
      entry({ metadata: { amount: "40.00", invoice_id: "i1", reason: "Duplicate entry" } }),
      () => "Ada",
    );
    expect(described).toEqual({ text: "Ada voided a payment of 40.00 (Duplicate entry)", link: "/invoices/i1" });
  });

  it("leaves the amount out when it was withheld for the viewer's role", () => {
    const described = describeActivity(entry({ metadata: { invoice_id: "i1", reason: "Duplicate entry" } }), () => "Ada");
    expect(described.text).toBe("Ada voided a payment (Duplicate entry)");
  });
});
