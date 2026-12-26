// One formatter for every money amount on screen (F-01, F-21). Amounts
// arrive from the API as decimal strings; they are parsed here only to
// display them, never to calculate or to send back.

const formatters = new Map<string, Intl.NumberFormat>();

function formatterFor(currency: string, locale?: string): Intl.NumberFormat | null {
  const key = `${locale ?? ""}|${currency}`;
  const cached = formatters.get(key);
  if (cached) return cached;
  try {
    // Always two decimals: amounts are stored to the cent in every
    // currency, so a currency Intl shows without decimals (JPY) must not
    // round away a stored .50.
    const formatter = new Intl.NumberFormat(locale, {
      style: "currency",
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
    formatters.set(key, formatter);
    return formatter;
  } catch {
    // Not a currency code Intl knows (older invoices may carry one).
    return null;
  }
}

/** `1234.5, "EUR"` → `"€1,234.50"` (in an English locale). Always shows
 * which currency an amount is in, so amounts in different currencies
 * can't be mistaken for one another. */
export function formatMoney(amount: string | number, currency: string, locale?: string): string {
  const value = typeof amount === "number" ? amount : Number(amount);
  if (!Number.isFinite(value)) return `${amount} ${currency}`;
  const formatter = formatterFor(currency, locale);
  if (formatter) return formatter.format(value);
  const plain = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(value);
  return `${currency} ${plain}`;
}
