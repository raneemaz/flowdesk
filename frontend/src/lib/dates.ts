/** Today's date ("YYYY-MM-DD") in the given IANA timezone - an
 * organization's own calendar date, which can differ from the
 * browser's. Falls back to the browser's date for an unknown zone. */
export function todayInTimezone(timeZone: string, now: Date = new Date()): string {
  try {
    // en-CA formats dates as YYYY-MM-DD.
    return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
  } catch {
    return new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit" }).format(now);
  }
}
