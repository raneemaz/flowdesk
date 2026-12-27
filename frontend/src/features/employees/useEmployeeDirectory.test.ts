import { afterEach, describe, expect, it, vi } from "vitest";

import * as client from "@/api/client";
import { listAllEmployees } from "@/features/employees/useEmployeeDirectory";

function employee(n: number) {
  return { membership_id: `m${n}`, name: `Employee ${n}` };
}

describe("listAllEmployees (F-02)", () => {
  afterEach(() => vi.restoreAllMocks());

  it("fetches every page, so the 150th employee is included", async () => {
    const spy = vi.spyOn(client, "apiFetchWithMeta").mockImplementation(async (path: string) => {
      const page = Number(new URL(`http://x${path}`).searchParams.get("page"));
      const start = (page - 1) * 100 + 1;
      const count = page === 1 ? 100 : 50;
      return {
        data: Array.from({ length: count }, (_, i) => employee(start + i)),
        meta: { page, per_page: 100, total: 150, total_pages: 2 },
      } as never;
    });

    const employees = await listAllEmployees("org-1", { status: "active" });

    expect(employees).toHaveLength(150);
    expect(employees[149].name).toBe("Employee 150");
    expect(spy).toHaveBeenCalledTimes(2);
    expect(spy.mock.calls[1][0]).toContain("status=active");
    expect(spy.mock.calls[1][0]).toContain("page=2");
  });

  it("makes one request when everyone fits on the first page", async () => {
    const spy = vi.spyOn(client, "apiFetchWithMeta").mockResolvedValue({
      data: [employee(1)],
      meta: { page: 1, per_page: 100, total: 1, total_pages: 1 },
    } as never);

    expect(await listAllEmployees("org-1")).toHaveLength(1);
    expect(spy).toHaveBeenCalledTimes(1);
  });
});
