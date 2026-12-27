// F-05: optional error reporting with Sentry. Off unless VITE_SENTRY_DSN
// is set, and then the SDK is loaded as its own chunk, so builds without
// a DSN don't ship it.
//
// Reports carry the user's ID and the active organization's ID and
// nothing else about the person: no IP address, no cookies, no query
// strings or fragments (reset, invitation and verification links put
// tokens there), no headers but the user agent, and email addresses are
// masked wherever text is kept.
import type { Breadcrumb, BrowserOptions, ErrorEvent } from "@sentry/react";

type SentryModule = typeof import("@sentry/react");

let sentry: SentryModule | null = null;

const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
export const EMAIL_MASK = "[email]";

export function maskEmails(text: string): string {
  return text.replace(EMAIL, EMAIL_MASK);
}

/** The address without its query string or fragment. */
export function stripUrl(url: string): string {
  return url.split(/[?#]/, 1)[0];
}

export function scrubEvent(event: ErrorEvent): ErrorEvent {
  if (event.request) {
    if (event.request.url) event.request.url = stripUrl(event.request.url);
    delete event.request.query_string;
    delete event.request.cookies;
    delete event.request.data;
    const userAgent = event.request.headers?.["User-Agent"];
    event.request.headers = userAgent ? { "User-Agent": userAgent } : {};
  }
  if (event.user) event.user = event.user.id ? { id: event.user.id } : {};
  if (event.message) event.message = maskEmails(event.message);
  for (const exception of event.exception?.values ?? []) {
    if (exception.value) exception.value = maskEmails(exception.value);
  }
  if (event.breadcrumbs) {
    event.breadcrumbs = event.breadcrumbs.map(scrubBreadcrumb).filter((b): b is Breadcrumb => b !== null);
  }
  return event;
}

const URL_KEYS = new Set(["url", "from", "to"]);

export function scrubBreadcrumb(breadcrumb: Breadcrumb): Breadcrumb | null {
  if (breadcrumb.message) breadcrumb.message = maskEmails(stripUrlsIn(breadcrumb.message));
  if (breadcrumb.data) {
    const data: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(breadcrumb.data)) {
      if (typeof value !== "string") data[key] = value;
      else data[key] = maskEmails(URL_KEYS.has(key) ? stripUrl(value) : value);
    }
    breadcrumb.data = data;
  }
  return breadcrumb;
}

function stripUrlsIn(text: string): string {
  return text.replace(/(https?:\/\/|\/)[^\s?#"']*[?#][^\s"']*/g, (url) => stripUrl(url));
}

// SDK v11's replacement for sendDefaultPii: collect no user details,
// cookies, bodies or query strings, and only the user agent header.
export const SENTRY_DATA_COLLECTION: NonNullable<BrowserOptions["dataCollection"]> = {
  userInfo: false,
  cookies: false,
  httpHeaders: { request: { allow: ["User-Agent"] }, response: false },
  httpBodies: [],
  urlQueryParams: false,
};

export async function initErrorTracking(dsn: string = import.meta.env.VITE_SENTRY_DSN ?? ""): Promise<boolean> {
  if (!dsn) return false;
  const module = await import("@sentry/react");
  module.init({
    dsn,
    environment: import.meta.env.MODE,
    release: import.meta.env.VITE_APP_RELEASE || undefined,
    dataCollection: SENTRY_DATA_COLLECTION,
    beforeSend: scrubEvent,
    beforeBreadcrumb: scrubBreadcrumb,
  });
  sentry = module;
  return true;
}

/** Reports an error React Router or a boundary caught (the SDK sees
 * only errors nothing caught). No-op while tracking is off. */
export function reportError(error: unknown): void {
  sentry?.captureException(error);
}

export function setErrorTrackingUser(userId: string | null): void {
  sentry?.setUser(userId ? { id: userId } : null);
}

export function setErrorTrackingOrganization(organizationId: string | null): void {
  sentry?.setTag("organization_id", organizationId ?? undefined);
}
