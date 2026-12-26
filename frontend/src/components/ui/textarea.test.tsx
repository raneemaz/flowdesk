import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FREE_TEXT_MAX_LENGTH, Textarea } from "@/components/ui/textarea";

describe("Textarea", () => {
  it("is capped at the server's free-text limit by default (F-13)", () => {
    render(<Textarea aria-label="Notes" />);
    expect(screen.getByLabelText("Notes")).toHaveAttribute("maxLength", String(FREE_TEXT_MAX_LENGTH));
    expect(FREE_TEXT_MAX_LENGTH).toBe(10_000);
  });

  it("lets a caller set a different limit", () => {
    render(<Textarea aria-label="Question" maxLength={2000} />);
    expect(screen.getByLabelText("Question")).toHaveAttribute("maxLength", "2000");
  });
});
