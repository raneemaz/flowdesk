// Thin wrapper around fetch for the hybrid envelope every FlowDesk
// endpoint uses (see docs/API.md):
//   success: {"success": true, "message": "...", "data": {...}}
//   error:   {"success": false, "error": {"code", "message", "details"}}
//
// Dev requests go through Vite's dev-server proxy (see vite.config.ts)
// rather than straight to the backend's own origin: the backend runs on
// a different port than the Vite dev server, and the session cookie is
// HttpOnly + not SameSite=None, so a real browser (unlike curl/pytest,
// which don't enforce any of this) would not reliably send/receive it
// across those two origins without CORS-with-credentials configured on
// the backend. Proxying makes every request same-origin from the
// browser's point of view, which needs no backend change at all. This
// only covers local development - the real cross-origin setup for
// production (frontend on Vercel, backend on Render) is still an open
// question per Section 35 decision #13 (see backend/README.md).
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api/v1";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, string>;

  constructor(status: number, code: string, message: string, details: Record<string, string>) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

interface SuccessEnvelope<T> {
  success: true;
  message: string;
  data: T;
  // Only present on paginated list endpoints (docs/API.md's Pagination
  // section) - untyped here since apiFetch's own callers never need it
  // (they only ever want `data`); apiFetchWithMeta below is the one
  // that cares, and types it properly for its own caller.
  meta?: unknown;
}

interface ErrorEnvelope {
  success: false;
  error: { code: string; message: string; details: Record<string, string> };
}

export interface ApiRequestOptions {
  method?: "GET" | "POST" | "DELETE" | "PATCH";
  body?: unknown;
  csrfToken?: string | null;
  /** Give up after this long (default DEFAULT_TIMEOUT_MS). */
  timeoutMs?: number;
}

// Without a cap, a request on a dropped or very weak connection can sit
// "loading" forever. 30s sits well above any normal response and below
// the server's own 60s worker timeout; AI generation passes a longer
// cap of its own (it waits on the AI provider, with retries).
export const DEFAULT_TIMEOUT_MS = 30_000;

export const TIMEOUT_MESSAGE = "The server took too long to respond. Check your connection and try again.";

// Turns an API path the backend returns (e.g. an organization's
// `logo`, "/api/v1/organizations/{id}/logo?v=...") into a URL on the
// configured API base, so it also works when the API is on another origin.
export function apiUrl(path: string): string {
  const relative = path.startsWith("/api/v1/") ? path.slice("/api/v1".length) : path;
  return `${API_BASE_URL}${relative}`;
}

// F-09: the codes the backend uses when a request needs a session and
// has none (expired, signed out elsewhere, or ended after too many
// wrong-password attempts). A wrong password at login is
// INVALID_CREDENTIALS and does not count.
const SESSION_LOST_CODES = new Set(["UNAUTHENTICATED", "SESSION_ENDED"]);
const sessionLostListeners = new Set<() => void>();

/** Called whenever a request comes back refused for want of a session. Returns an unsubscribe. */
export function onSessionLost(listener: () => void): () => void {
  sessionLostListeners.add(listener);
  return () => {
    sessionLostListeners.delete(listener);
  };
}

// F-10: whether the server is answering at all. A failed connection or
// a reply that isn't our JSON (a proxy's 502/504 page, the dev proxy
// with the backend stopped) means "unreachable" - never "logged out".
export const UNREACHABLE_MESSAGE = "Can't reach FlowDesk right now. Check your connection and try again in a moment.";
const UNREACHABLE_CODES = new Set(["NETWORK_ERROR", "SERVER_UNAVAILABLE"]);
let serverReachable = true;
const connectionListeners = new Set<(reachable: boolean) => void>();

/** Called with false when the server stops answering and true when it answers again. */
export function onConnectionChange(listener: (reachable: boolean) => void): () => void {
  connectionListeners.add(listener);
  return () => {
    connectionListeners.delete(listener);
  };
}

function setServerReachable(reachable: boolean) {
  if (reachable === serverReachable) return;
  serverReachable = reachable;
  connectionListeners.forEach((listener) => listener(reachable));
}

/** True for errors that mean the server couldn't be reached (not a refusal). */
export function isUnreachableError(error: unknown): boolean {
  return error instanceof ApiError && UNREACHABLE_CODES.has(error.code);
}

async function request<T>(path: string, options: ApiRequestOptions = {}): Promise<SuccessEnvelope<T>> {
  // FormData (file uploads) sets its own multipart Content-Type with the
  // boundary; everything else is JSON.
  const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers: Record<string, string> = isFormData ? {} : { "Content-Type": "application/json" };
  if (options.csrfToken) {
    headers["X-CSRF-Token"] = options.csrfToken;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: options.method ?? "GET",
      headers,
      credentials: "include",
      body: isFormData ? (options.body as FormData) : options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: AbortSignal.timeout(options.timeoutMs ?? DEFAULT_TIMEOUT_MS),
    });
  } catch (error) {
    if ((error as { name?: string } | null)?.name === "TimeoutError") {
      throw new ApiError(0, "TIMEOUT", TIMEOUT_MESSAGE, {});
    }
    // fetch rejects (TypeError) only when no reply arrived at all.
    setServerReachable(false);
    throw new ApiError(0, "NETWORK_ERROR", UNREACHABLE_MESSAGE, {});
  }

  // Every response from this API is JSON (see docs/API.md) - including
  // errors. Anything else came from something in front of it.
  let body: SuccessEnvelope<T> | ErrorEnvelope;
  try {
    body = (await response.json()) as SuccessEnvelope<T> | ErrorEnvelope;
  } catch {
    setServerReachable(false);
    throw new ApiError(response.status, "SERVER_UNAVAILABLE", UNREACHABLE_MESSAGE, {});
  }
  setServerReachable(true);

  if (!body.success) {
    if (response.status === 401 && SESSION_LOST_CODES.has(body.error.code)) {
      sessionLostListeners.forEach((listener) => listener());
    }
    throw new ApiError(response.status, body.error.code, body.error.message, body.error.details);
  }

  return body;
}

export async function apiFetch<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
  const body = await request<T>(path, options);
  return body.data;
}

// For the one family of endpoints that return a `meta` sibling to
// `data` (paginated lists, docs/API.md's Pagination section) - a
// separate function rather than overloading apiFetch's return type for
// every caller that never needs `meta`.
export async function apiFetchWithMeta<T, M>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<{ data: T; meta: M }> {
  const body = await request<T>(path, options);
  return { data: body.data, meta: body.meta as M };
}
