import type { ReactNode } from "react";

import { formatMoney } from "@/lib/money";

export interface PerCurrencyItem<Row> {
  label: string;
  value: (row: Row) => string;
}

/** Money stats grouped by currency (F-01). One set of stats per
 * currency, headed by the currency code when there is more than one,
 * so amounts in different currencies are never shown as one figure. */
export function PerCurrencyStats<Row extends { currency: string }>({
  rows,
  items,
  renderStat,
  gridClassName,
  extra,
}: {
  rows: Row[];
  items: PerCurrencyItem<Row>[];
  renderStat: (label: string, value: string, key: string) => ReactNode;
  gridClassName: string;
  /** Rendered once after the currency groups (e.g. a count that has no currency). */
  extra?: ReactNode;
}) {
  const several = rows.length > 1;
  return (
    <div className="flex flex-col gap-3">
      {rows.map((row) => (
        <div key={row.currency} className="flex flex-col gap-2" aria-label={several ? `Amounts in ${row.currency}` : undefined} role={several ? "group" : undefined}>
          {several && <h4 className="text-xs font-semibold text-foreground/70">{row.currency}</h4>}
          <div className={gridClassName}>
            {items.map((item) => renderStat(item.label, formatMoney(item.value(row), row.currency), `${row.currency}-${item.label}`))}
          </div>
        </div>
      ))}
      {extra}
    </div>
  );
}
