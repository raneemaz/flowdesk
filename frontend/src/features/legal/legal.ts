// The one address published on the Privacy Policy, Terms and Settings >
// Legal for privacy requests and legal questions. It's public, so it lives
// here rather than only in deployment settings; VITE_LEGAL_CONTACT_EMAIL
// overrides it for a different deployment.
export const LEGAL_CONTACT_EMAIL = import.meta.env.VITE_LEGAL_CONTACT_EMAIL || "flowdesk.support.fd@gmail.com";

// Bump when either document changes in substance.
export const LEGAL_UPDATED = "28 November 2026";
