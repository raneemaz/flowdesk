// Emailed links (/verify-email, /reset-password) carry their token in
// the URL fragment (#token=...), which the browser never sends to the
// server hosting the page, so it stays out of access logs. ?token= is
// accepted too, in case a mail client rewrites links.
export function readLinkToken(hash: string, search: string): string {
  const fromHash = new URLSearchParams(hash.startsWith("#") ? hash.slice(1) : hash).get("token");
  return fromHash ?? new URLSearchParams(search).get("token") ?? "";
}
