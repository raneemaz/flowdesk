import type { ErrorEvent } from "@sentry/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const sentryMock = vi.hoisted(() => ({
  init: vi.fn(),
  captureException: vi.fn(),
  setUser: vi.fn(),
  setTag: vi.fn(),
}));
vi.mock("@sentry/react", () => sentryMock);

import {
  EMAIL_MASK,
  initErrorTracking,
  reportError,
  scrubBreadcrumb,
  scrubEvent,
  setErrorTrackingUser,
} from "@/lib/errorTracking";

afterEach(() => vi.clearAllMocks());

describe("error tracking (F-05)", () => {
  it("stays off without a DSN and reports nothing", async () => {
    expect(await initErrorTracking("")).toBe(false);
    reportError(new Error("x"));
    setErrorTrackingUser("u1");
    expect(sentryMock.init).not.toHaveBeenCalled();
    expect(sentryMock.captureException).not.toHaveBeenCalled();
    expect(sentryMock.setUser).not.toHaveBeenCalled();
  });

  it("starts with personal data off and the scrubbers in place when a DSN is set", async () => {
    expect(await initErrorTracking("https://key@o1.ingest.example.invalid/2")).toBe(true);
    const options = sentryMock.init.mock.calls[0][0];
    expect(options.dataCollection).toEqual({
      userInfo: false,
      cookies: false,
      httpHeaders: { request: { allow: ["User-Agent"] }, response: false },
      httpBodies: [],
      urlQueryParams: false,
    });
    expect(options.beforeSend).toBe(scrubEvent);
    expect(options.beforeBreadcrumb).toBe(scrubBreadcrumb);

    const error = new Error("boom");
    reportError(error);
    expect(sentryMock.captureException).toHaveBeenCalledWith(error);
    setErrorTrackingUser("user-1");
    expect(sentryMock.setUser).toHaveBeenCalledWith({ id: "user-1" });
  });

  it("removes tokens, cookies, headers and email addresses from a report", () => {
    const event = {
      message: "failed for ana@example.com",
      request: {
        url: "https://app.example.com/reset-password?token=secret-token#x",
        query_string: "token=secret-token",
        cookies: { session: "secret-cookie" },
        headers: { "User-Agent": "Firefox", Referer: "https://app.example.com/invitations/accept?token=secret-invite" },
      },
      user: { id: "user-1", email: "ana@example.com", ip_address: "203.0.113.9" },
      exception: { values: [{ type: "Error", value: "no account for ana@example.com" }] },
      breadcrumbs: [
        { category: "navigation", data: { from: "/verify-email?token=secret-verify", to: "/login" } },
        { category: "fetch", data: { url: "/api/v1/things?q=secret-search", method: "GET" } },
        { category: "console", message: "loaded /accept?token=secret-console for bob@example.com" },
      ],
    } as unknown as ErrorEvent;

    const text = JSON.stringify(scrubEvent(event));
    for (const secret of ["secret-token", "secret-cookie", "secret-invite", "secret-verify", "secret-search",
      "secret-console", "ana@example.com", "bob@example.com", "203.0.113.9"]) {
      expect(text).not.toContain(secret);
    }
    expect(event.request?.url).toBe("https://app.example.com/reset-password");
    expect(event.request?.headers).toEqual({ "User-Agent": "Firefox" });
    expect(event.user).toEqual({ id: "user-1" });
    expect(text).toContain(EMAIL_MASK);
  });
});
