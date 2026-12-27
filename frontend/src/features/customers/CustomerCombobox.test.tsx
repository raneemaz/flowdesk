import { useState } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as customersApi from "@/api/customers";
import { CustomerCombobox } from "@/features/customers/CustomerCombobox";
import type { CustomerPublic } from "@/types/customer";

function customer(n: number, overrides: Partial<CustomerPublic> = {}): CustomerPublic {
  return {
    id: `c${n}`,
    organization_id: "org-1",
    name: `Customer ${n}`,
    email: null,
    phone: null,
    company: null,
    address: null,
    notes: null,
    status: "active",
    created_at: "now",
    ...overrides,
  };
}

function Harness({ onChange }: { onChange: (id: string, name: string) => void }) {
  const [value, setValue] = useState("");
  const [name, setName] = useState("");
  return (
    <>
      <label htmlFor="cust">Customer</label>
      <CustomerCombobox
        organizationId="org-1"
        id="cust"
        value={value}
        selectedName={name}
        status="active"
        onChange={(id, label) => {
          setValue(id);
          setName(label);
          onChange(id, label);
        }}
      />
    </>
  );
}

function renderHarness(onChange = vi.fn()) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <Harness onChange={onChange} />
    </QueryClientProvider>,
  );
  return onChange;
}

describe("CustomerCombobox (F-02)", () => {
  afterEach(() => vi.restoreAllMocks());

  it("finds a customer past the first 100 by searching the server", async () => {
    const spy = vi.spyOn(customersApi, "listCustomers").mockImplementation(async (_org, filters) => {
      if (filters?.search === "Customer 2999") {
        return { customers: [customer(2999)], meta: { page: 1, per_page: 20, total: 1, total_pages: 1 } };
      }
      return {
        customers: Array.from({ length: 20 }, (_, i) => customer(i + 1)),
        meta: { page: 1, per_page: 20, total: 3003, total_pages: 151 },
      };
    });
    const onChange = renderHarness();
    const user = userEvent.setup();

    await user.click(screen.getByRole("combobox", { name: "Customer" }));
    expect(await screen.findByText("Showing 20 of 3003. Keep typing to narrow it down.")).toBeInTheDocument();

    await user.type(screen.getByRole("combobox"), "Customer 2999");
    await user.click(await screen.findByRole("option", { name: "Customer 2999" }));

    expect(onChange).toHaveBeenCalledWith("c2999", "Customer 2999");
    expect(screen.getByRole("combobox")).toHaveValue("Customer 2999");
    expect(spy).toHaveBeenCalledWith("org-1", expect.objectContaining({ search: "Customer 2999", status: "active" }));
  });

  it("picks with the keyboard and clears the choice", async () => {
    vi.spyOn(customersApi, "listCustomers").mockResolvedValue({
      customers: [customer(1), customer(2)],
      meta: { page: 1, per_page: 20, total: 2, total_pages: 1 },
    });
    const onChange = renderHarness();
    const user = userEvent.setup();

    await user.click(screen.getByRole("combobox"));
    await screen.findByRole("option", { name: "Customer 1" });
    await user.keyboard("{ArrowDown}{Enter}");
    expect(onChange).toHaveBeenLastCalledWith("c2", "Customer 2");

    await user.click(screen.getByRole("button", { name: "Clear customer" }));
    expect(onChange).toHaveBeenLastCalledWith("", "");
    await waitFor(() => expect(screen.getByRole("combobox")).toHaveValue(""));
  });

  it("says when nothing matches", async () => {
    vi.spyOn(customersApi, "listCustomers").mockResolvedValue({
      customers: [],
      meta: { page: 1, per_page: 20, total: 0, total_pages: 0 },
    });
    renderHarness();
    const user = userEvent.setup();

    await user.type(screen.getByRole("combobox"), "zzz");

    expect(await screen.findByText("No customers match.")).toBeInTheDocument();
  });
});
