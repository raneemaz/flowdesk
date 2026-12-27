import { useId, useState, type FormEvent, type ReactNode } from "react";

import { Button } from "@/components/ui/button";

// F-22: on a phone the list filters took a whole screen before the first
// result. Below the md breakpoint they sit behind a "Filters" button
// (with the number of filters in use); from md up the form is always
// shown, exactly as before.

const FORM_LAYOUT = "gap-3 rounded-md border border-border bg-card p-4";

export function countActiveFilters(filters: object): number {
  return Object.values(filters).filter((value) => value !== "" && value !== null && value !== undefined).length;
}

interface FilterPanelProps {
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
  activeCount: number;
  children: ReactNode;
}

export function FilterPanel({ onSubmit, activeCount, children }: FilterPanelProps) {
  const [open, setOpen] = useState(false);
  const formId = useId();

  const submit = (event: FormEvent<HTMLFormElement>) => {
    onSubmit(event);
    setOpen(false); // show the results on a phone
  };

  return (
    <div className="flex flex-col gap-2">
      <Button
        type="button"
        variant="outline"
        className="self-start md:hidden"
        aria-expanded={open}
        aria-controls={formId}
        onClick={() => setOpen((value) => !value)}
      >
        {activeCount > 0 ? `Filters (${activeCount})` : "Filters"}
      </Button>
      <form
        id={formId}
        aria-label="Filters"
        className={
          open
            ? `grid grid-cols-1 ${FORM_LAYOUT} sm:flex sm:flex-wrap sm:items-end`
            : `hidden ${FORM_LAYOUT} md:flex md:flex-wrap md:items-end`
        }
        onSubmit={submit}
      >
        {children}
      </form>
    </div>
  );
}
