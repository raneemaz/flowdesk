import { useEffect, useId, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";

import { listCustomers } from "@/api/customers";
import { Input } from "@/components/ui/input";
import type { CustomerStatus } from "@/types/customer";

const RESULT_LIMIT = 20;
const SEARCH_DELAY_MS = 250;

interface CustomerComboboxProps {
  organizationId: string;
  id: string;
  /** The selected customer's id, or "" for none. */
  value: string;
  /** The selected customer's name, when known (e.g. an invoice being edited). */
  selectedName?: string | null;
  onChange: (customerId: string, customerName: string) => void;
  /** Only offer customers in this status, e.g. "active" when creating. */
  status?: CustomerStatus;
  placeholder?: string;
  invalid?: boolean;
}

// F-02: a typeahead over the whole customer list, searched on the server
// (`?search=` matches name, email, phone and company). Replaces the
// <select> of the first 100 customers, which left customer 101+ out.
export function CustomerCombobox({
  organizationId,
  id,
  value,
  selectedName,
  onChange,
  status,
  placeholder = "Search customers…",
  invalid = false,
}: CustomerComboboxProps) {
  const listboxId = useId();
  const [text, setText] = useState(selectedName ?? "");
  const [search, setSearch] = useState("");
  const [open, setOpen] = useState(false);
  const [highlighted, setHighlighted] = useState(0);
  const containerRef = useRef<HTMLDivElement>(null);

  // Keep the box in step with a selection made elsewhere (form reset).
  useEffect(() => {
    if (!open) setText(value ? (selectedName ?? "") : "");
  }, [value, selectedName, open]);

  useEffect(() => {
    const timer = setTimeout(() => setSearch(text.trim()), SEARCH_DELAY_MS);
    return () => clearTimeout(timer);
  }, [text]);

  const { data, isFetching, isError } = useQuery({
    queryKey: ["customer-search", organizationId, status ?? "", search],
    queryFn: () => listCustomers(organizationId, { search: search || undefined, status, perPage: RESULT_LIMIT }),
    enabled: open && Boolean(organizationId),
    staleTime: 30_000,
  });
  const results = data?.customers ?? [];
  const total = data?.meta.total ?? 0;

  const choose = (customerId: string, customerName: string) => {
    onChange(customerId, customerName);
    setText(customerName);
    setOpen(false);
  };

  const closeAndRestore = () => {
    setOpen(false);
    setText(value ? (selectedName ?? "") : "");
  };

  return (
    <div
      ref={containerRef}
      className="relative"
      onBlur={(event) => {
        if (!containerRef.current?.contains(event.relatedTarget as Node | null)) closeAndRestore();
      }}
    >
      <Input
        id={id}
        role="combobox"
        aria-expanded={open}
        aria-controls={listboxId}
        aria-autocomplete="list"
        aria-activedescendant={open && results[highlighted] ? `${listboxId}-${results[highlighted].id}` : undefined}
        aria-invalid={invalid ? "true" : "false"}
        autoComplete="off"
        placeholder={placeholder}
        value={text}
        className={value ? "pr-9" : undefined}
        onFocus={() => setOpen(true)}
        onChange={(event) => {
          setText(event.target.value);
          setHighlighted(0);
          setOpen(true);
        }}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown") {
            event.preventDefault();
            setOpen(true);
            setHighlighted((index) => Math.min(index + 1, Math.max(results.length - 1, 0)));
          } else if (event.key === "ArrowUp") {
            event.preventDefault();
            setHighlighted((index) => Math.max(index - 1, 0));
          } else if (event.key === "Enter" && open && results[highlighted]) {
            event.preventDefault();
            choose(results[highlighted].id, results[highlighted].name);
          } else if (event.key === "Escape") {
            closeAndRestore();
          }
        }}
      />
      {value && (
        <button
          type="button"
          aria-label="Clear customer"
          className="absolute right-2 top-1/2 flex h-6 w-6 -translate-y-1/2 cursor-pointer items-center justify-center rounded text-foreground/60 hover:bg-muted hover:text-foreground"
          onClick={() => {
            onChange("", "");
            setText("");
          }}
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      )}
      {open && (
        <div className="absolute z-20 mt-1 w-full overflow-hidden rounded-md border border-border bg-card shadow-md">
          <ul id={listboxId} role="listbox" aria-label="Customers" className="max-h-64 overflow-y-auto py-1">
            {results.map((customer, index) => (
              <li
                key={customer.id}
                id={`${listboxId}-${customer.id}`}
                role="option"
                aria-selected={customer.id === value}
                tabIndex={-1}
                className={`cursor-pointer px-3 py-2 text-sm ${index === highlighted ? "bg-muted" : ""}`}
                onMouseEnter={() => setHighlighted(index)}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(customer.id, customer.name)}
              >
                <span className="block">{customer.name}</span>
                {(customer.company || customer.email) && (
                  <span className="block text-xs text-foreground/60">{customer.company || customer.email}</span>
                )}
              </li>
            ))}
          </ul>
          <p className="border-t border-border px-3 py-1.5 text-xs text-foreground/60" aria-live="polite">
            {isError
              ? "Couldn't load customers. Try again."
              : isFetching && results.length === 0
                ? "Searching…"
                : results.length === 0
                  ? "No customers match."
                  : total > results.length
                    ? `Showing ${results.length} of ${total}. Keep typing to narrow it down.`
                    : `${total} ${total === 1 ? "customer" : "customers"}`}
          </p>
        </div>
      )}
    </div>
  );
}
