import { afterEach, describe, expect, it, vi } from "vitest";

import { apiFetch, apiFetchWithMeta, ApiError, onConnectionChange, onSessionLost } from "@/api/client";

function mockFetchOnce(body: unknown, status = 200) {
  vi.stubGlobal(
    "fetch",
    vi.fn().mockResolvedValue({
      status,
      json: () => Promise.resolve(body),
    }),
  );
}

describe("apiFetch", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns the unwrapped data on a success envelope", async () => {
    mockFetchOnce({ success: true, message: "ok", data: { id: "1" } });

    const result = await apiFetch<{ id: string }>("/whatever");

    expect(result).toEqual({ id: "1" });
  });

  it("throws an ApiError with the code/message/details from an error envelope", async () => {
    mockFetchOnce(
      { success: false, error: { code: "INVALID_CREDENTIALS", message: "Invalid email or password.", details: {} } },
      401,
    );

    await expect(apiFetch("/auth/login")).rejects.toMatchObject({
      name: "ApiError",
      status: 401,
      code: "INVALID_CREDENTIALS",
      message: "Invalid email or password.",
    });
  });

  it("sends the CSRF token header only when one is provided", async () => {
    mockFetchOnce({ success: true, message: "ok", data: null });

    await apiFetch("/auth/logout", { method: "POST", csrfToken: "abc123" });

    const [, options] = (fetch as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(options.headers["X-CSRF-Token"]).toBe("abc123");
  });

  it("sends FormData as-is without a JSON Content-Type", async () => {
    mockFetchOnce({ success: true, message: "ok", data: null });
    const body = new FormData();
    body.append("file", new Blob(["x"], { type: "image/png" }), "logo.png");

    await apiFetch("/organizations/org-1/logo", { method: "POST", body, csrfToken: "abc123" });

    const [, options] = (fetch as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(options.body).toBe(body);
    expect(options.headers["Content-Type"]).toBeUndefined();
    expect(options.headers["X-CSRF-Token"]).toBe("abc123");
  });

  it("sends credentials: include on every request", async () => {
    mockFetchOnce({ success: true, message: "ok", data: null });

    await apiFetch("/auth/me");

    const [, options] = (fetch as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(options.credentials).toBe("include");
  });

  it("is an instance of Error so it is catchable like any other exception", async () => {
    mockFetchOnce({ success: false, error: { code: "NOT_FOUND", message: "Not found.", details: {} } }, 404);

    try {
      await apiFetch("/nope");
      expect.unreachable();
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError);
      expect(error).toBeInstanceOf(Error);
    }
  });

  it("turns a request that exceeds its time limit into a TIMEOUT ApiError", async () => {
    // A fetch that never answers until its abort signal fires.
    vi.stubGlobal(
      "fetch",
      vi.fn(
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener("abort", () => reject(init.signal?.reason));
          }),
      ),
    );

    await expect(apiFetch("/slow", { timeoutMs: 20 })).rejects.toMatchObject({ code: "TIMEOUT", status: 0 });
  });

  it("attaches a time limit to every request by default", async () => {
    mockFetchOnce({ success: true, message: "ok", data: null });

    await apiFetch("/auth/me");

    const [, options] = (fetch as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(options.signal).toBeInstanceOf(AbortSignal);
  });
});

describe("apiFetchWithMeta", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("returns both data and meta from a paginated success envelope", async () => {
    mockFetchOnce({
      success: true,
      message: "ok",
      data: [{ id: "1" }],
      meta: { page: 1, per_page: 20, total: 1, total_pages: 1 },
    });

    const result = await apiFetchWithMeta<{ id: string }[], { page: number; per_page: number; total: number; total_pages: number }>(
      "/whatever",
    );

    expect(result.data).toEqual([{ id: "1" }]);
    expect(result.meta).toEqual({ page: 1, per_page: 20, total: 1, total_pages: 1 });
  });

  it("throws the same ApiError as apiFetch on an error envelope", async () => {
    mockFetchOnce({ success: false, error: { code: "NOT_FOUND", message: "Not found.", details: {} } }, 404);

    await expect(apiFetchWithMeta("/whatever")).rejects.toBeInstanceOf(ApiError);
  });
});

// F-09: a request refused because the session is gone tells the app,
// so it can sign the tab out instead of showing "Authentication
// required." in every panel.
describe("session loss", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it.each(["UNAUTHENTICATED", "SESSION_ENDED"])("reports a %s 401 to the session-lost listeners", async (code) => {
    const listener = vi.fn();
    const unsubscribe = onSessionLost(listener);
    mockFetchOnce({ success: false, error: { code, message: "Authentication required.", details: {} } }, 401);

    await expect(apiFetch("/organizations")).rejects.toMatchObject({ status: 401, code });

    expect(listener).toHaveBeenCalledTimes(1);
    unsubscribe();
  });

  it("does not report a wrong password (INVALID_CREDENTIALS) or a 403", async () => {
    const listener = vi.fn();
    const unsubscribe = onSessionLost(listener);
    mockFetchOnce({ success: false, error: { code: "INVALID_CREDENTIALS", message: "Invalid.", details: {} } }, 401);
    await expect(apiFetch("/auth/login")).rejects.toBeInstanceOf(ApiError);
    mockFetchOnce({ success: false, error: { code: "FORBIDDEN", message: "No.", details: {} } }, 403);
    await expect(apiFetch("/organizations/x")).rejects.toBeInstanceOf(ApiError);

    expect(listener).not.toHaveBeenCalled();
    unsubscribe();
  });
});

// F-10: an outage must not look like being logged out, and a proxy's
// HTML error page must not crash the JSON parse.
describe("server unreachable", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("turns a non-JSON reply (a proxy's 502 page) into a SERVER_UNAVAILABLE ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({ status: 502, json: () => Promise.reject(new SyntaxError("Unexpected token <")) }),
    );

    await expect(apiFetch("/organizations")).rejects.toMatchObject({ status: 502, code: "SERVER_UNAVAILABLE" });
  });

  it("turns a failed connection into a NETWORK_ERROR ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));

    await expect(apiFetch("/organizations")).rejects.toMatchObject({ status: 0, code: "NETWORK_ERROR" });
  });

  it("reports unreachable, then reachable again on the next reply", async () => {
    mockFetchOnce({ success: true, message: "ok", data: 1 });
    await apiFetch("/a"); // start from "reachable"
    const listener = vi.fn();
    const unsubscribe = onConnectionChange(listener);
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(apiFetch("/a")).rejects.toBeInstanceOf(ApiError);
    mockFetchOnce({ success: true, message: "ok", data: 1 });
    await apiFetch("/a");

    expect(listener.mock.calls.map((call) => call[0])).toEqual([false, true]);
    unsubscribe();
  });

  it("does not treat a 401 as the server being unreachable", async () => {
    const listener = vi.fn();
    const unsubscribe = onConnectionChange(listener);
    mockFetchOnce({ success: false, error: { code: "UNAUTHENTICATED", message: "x", details: {} } }, 401);
    await expect(apiFetch("/a")).rejects.toBeInstanceOf(ApiError);

    expect(listener).not.toHaveBeenCalledWith(false);
    unsubscribe();
  });
});

