import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import * as authApi from "@/api/auth";
import { apiFetch, ApiError } from "@/api/client";
import { AuthProvider, useAuth } from "@/contexts/AuthContext";
import { queryClient } from "@/lib/queryClient";
import type { UserPublic } from "@/types/user";

const USER: UserPublic = { id: "u1", name: "Ada", email: "ada@example.com", status: "active", created_at: "now" };
const OTHER_USER: UserPublic = { id: "u2", name: "Bea", email: "bea@example.com", status: "active", created_at: "now" };

function Probe() {
  const { user, status, csrfToken, login, logout, sessionEnded } = useAuth();
  return (
    <div>
      <span data-testid="status">{status}</span>
      <span data-testid="session-ended">{String(sessionEnded)}</span>
      <span data-testid="user">{user?.email ?? "none"}</span>
      <span data-testid="csrf">{csrfToken ?? "none"}</span>
      <button onClick={() => void login(OTHER_USER.email, "made-up-password")}>login</button>
      <button onClick={() => void logout()}>logout</button>
    </div>
  );
}

// Every auth call these tests make is mocked; any real request is a bug.
function forbidNetwork() {
  const fetchStub = vi.fn(() => Promise.reject(new Error("no network in this test")));
  vi.stubGlobal("fetch", fetchStub);
  return fetchStub;
}

// Per-recipient data the previous user's dashboard would have cached.
function seedPreviousUsersCache() {
  queryClient.setQueryData(["dashboard-notifications", "org-1"], [{ id: "n1", title: "Ada's private notification" }]);
  queryClient.setQueryData(["notifications-unread-count", "org-1"], 3);
}

describe("AuthProvider", () => {
  beforeEach(() => {
    sessionStorage.clear();
    queryClient.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("starts in loading state, then becomes unauthenticated when there is no session", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    expect(screen.getByTestId("status").textContent).toBe("loading");

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("unauthenticated"));
    expect(screen.getByTestId("user").textContent).toBe("none");
  });

  it("becomes authenticated and rehydrates a previously-stored CSRF token when a session already exists", async () => {
    sessionStorage.setItem("flowdesk:csrf_token", "stored-token");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    expect(screen.getByTestId("user").textContent).toBe("ada@example.com");
    expect(screen.getByTestId("csrf").textContent).toBe("stored-token");
  });

  it("does not fetch a CSRF token when this tab already has one", async () => {
    sessionStorage.setItem("flowdesk:csrf_token", "stored-token");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    const fetchToken = vi.spyOn(authApi, "getCsrfToken");

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    expect(fetchToken).not.toHaveBeenCalled();
  });

  it("fetches and stores the CSRF token when a signed-in tab has none (e.g. a new tab)", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(authApi, "getCsrfToken").mockResolvedValue("fetched-token");

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    expect(screen.getByTestId("csrf").textContent).toBe("fetched-token");
    expect(sessionStorage.getItem("flowdesk:csrf_token")).toBe("fetched-token");
  });

  it("stays signed in without a token if fetching it fails", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(authApi, "getCsrfToken").mockRejectedValue(new Error("network down"));
    vi.spyOn(console, "error").mockImplementation(() => {});

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    expect(screen.getByTestId("csrf").textContent).toBe("none");
  });

  it("logout clears user/csrf state and calls the logout endpoint with the session's token from the server", async () => {
    sessionStorage.setItem("flowdesk:csrf_token", "stored-token");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(authApi, "getCsrfToken").mockResolvedValue("server-token");
    const logoutSpy = vi.spyOn(authApi, "logout").mockResolvedValue(null);

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));

    await act(async () => {
      screen.getByRole("button", { name: "logout" }).click();
    });

    expect(logoutSpy).toHaveBeenCalledWith("server-token");
    expect(screen.getByTestId("status").textContent).toBe("unauthenticated");
    expect(screen.getByTestId("user").textContent).toBe("none");
    expect(sessionStorage.getItem("flowdesk:csrf_token")).toBeNull();
  });

  it("logout still ends the server session in a tab with no stored CSRF token", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(authApi, "getCsrfToken").mockResolvedValue("server-token");
    const logoutSpy = vi.spyOn(authApi, "logout").mockResolvedValue(null);

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    // Nothing was stored in this tab; the token came from the server.
    expect(screen.getByTestId("csrf").textContent).toBe("server-token");

    await act(async () => {
      screen.getByRole("button", { name: "logout" }).click();
    });

    expect(logoutSpy).toHaveBeenCalledWith("server-token");
    expect(screen.getByTestId("status").textContent).toBe("unauthenticated");
  });

  it("logout keeps the user signed in and rejects if the server call fails", async () => {
    sessionStorage.setItem("flowdesk:csrf_token", "stored-token");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(authApi, "getCsrfToken").mockResolvedValue("server-token");
    vi.spyOn(authApi, "logout").mockRejectedValue(new ApiError(500, "INTERNAL_ERROR", "boom", {}));
    let rejection: unknown = null;

    function RejectionProbe() {
      const { status, logout } = useAuth();
      return (
        <div>
          <span data-testid="status">{status}</span>
          <button
            onClick={() =>
              void logout().catch((error: unknown) => {
                rejection = error;
              })
            }
          >
            logout
          </button>
        </div>
      );
    }

    render(
      <AuthProvider>
        <RejectionProbe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));

    await act(async () => {
      screen.getByRole("button", { name: "logout" }).click();
    });

    expect(rejection).toBeInstanceOf(ApiError);
    expect(screen.getByTestId("status").textContent).toBe("authenticated");
    expect(sessionStorage.getItem("flowdesk:csrf_token")).toBe("stored-token");
  });

  it("logout treats a 401 as an already-ended session and signs out locally", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(authApi, "getCsrfToken").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    const logoutSpy = vi.spyOn(authApi, "logout").mockResolvedValue(null);

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));

    await act(async () => {
      screen.getByRole("button", { name: "logout" }).click();
    });

    expect(logoutSpy).not.toHaveBeenCalled();
    expect(screen.getByTestId("status").textContent).toBe("unauthenticated");
  });

  it("logout drops the React Query cache so the next user of this tab never sees the previous user's data", async () => {
    const fetchStub = forbidNetwork();
    sessionStorage.setItem("flowdesk:csrf_token", "stored-token");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(authApi, "getCsrfToken").mockResolvedValue("stored-token");
    vi.spyOn(authApi, "logout").mockResolvedValue(null);

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    seedPreviousUsersCache();

    await act(async () => {
      screen.getByRole("button", { name: "logout" }).click();
    });

    expect(screen.getByTestId("status").textContent).toBe("unauthenticated");
    expect(queryClient.getQueryData(["dashboard-notifications", "org-1"])).toBeUndefined();
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(fetchStub).not.toHaveBeenCalled();
  });

  it("logout drops the React Query cache when the session had already ended (401)", async () => {
    // With F18 a failed logout keeps the user signed in (tested above), so
    // the cache-clearing case to check is the one that does sign out.
    const fetchStub = forbidNetwork();
    sessionStorage.setItem("flowdesk:csrf_token", "stored-token");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    vi.spyOn(authApi, "getCsrfToken").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    seedPreviousUsersCache();

    await act(async () => {
      screen.getByRole("button", { name: "logout" }).click();
    });

    expect(screen.getByTestId("status").textContent).toBe("unauthenticated");
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(fetchStub).not.toHaveBeenCalled();
  });

  it("login drops whatever an earlier session left in the React Query cache before the new user is signed in", async () => {
    const fetchStub = forbidNetwork();
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    const loginSpy = vi.spyOn(authApi, "login").mockResolvedValue({ user: OTHER_USER, csrf_token: "made-up-csrf" });

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("unauthenticated"));
    seedPreviousUsersCache();

    await act(async () => {
      screen.getByRole("button", { name: "login" }).click();
    });

    expect(loginSpy).toHaveBeenCalled();
    expect(screen.getByTestId("status").textContent).toBe("authenticated");
    expect(screen.getByTestId("user").textContent).toBe(OTHER_USER.email);
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
    expect(fetchStub).not.toHaveBeenCalled();
  });
});

describe("AuthProvider when the session ends while the app is open (F-09)", () => {
  beforeEach(() => {
    sessionStorage.clear();
    queryClient.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("signs the tab out, drops its cache and token, and remembers why", async () => {
    sessionStorage.setItem("flowdesk:csrf_token", "stored-token");
    vi.spyOn(authApi, "getCurrentUser").mockResolvedValue(USER);
    seedPreviousUsersCache();
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"));
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        status: 401,
        json: () =>
          Promise.resolve({ success: false, error: { code: "UNAUTHENTICATED", message: "Authentication required.", details: {} } }),
      }),
    );

    await act(async () => {
      await expect(apiFetch("/organizations/org-1/tasks")).rejects.toBeInstanceOf(ApiError);
    });

    expect(screen.getByTestId("status").textContent).toBe("unauthenticated");
    expect(screen.getByTestId("user").textContent).toBe("none");
    expect(screen.getByTestId("csrf").textContent).toBe("none");
    expect(screen.getByTestId("session-ended").textContent).toBe("true");
    expect(sessionStorage.getItem("flowdesk:csrf_token")).toBeNull();
    expect(queryClient.getQueryCache().getAll()).toHaveLength(0);
  });

  it("ignores the 401 a logged-out visitor's start-up check gets", async () => {
    vi.spyOn(authApi, "getCurrentUser").mockRejectedValue(new ApiError(401, "UNAUTHENTICATED", "nope", {}));
    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("unauthenticated"));
    expect(screen.getByTestId("session-ended").textContent).toBe("false");
  });
});

describe("AuthProvider when the server can't be reached at start-up (F-10)", () => {
  beforeEach(() => {
    sessionStorage.clear();
    queryClient.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("reports unreachable instead of logged out, and checks again", async () => {
    const getCurrentUser = vi
      .spyOn(authApi, "getCurrentUser")
      .mockRejectedValueOnce(new ApiError(0, "NETWORK_ERROR", "Can't reach FlowDesk.", {}))
      .mockResolvedValueOnce(USER);
    sessionStorage.setItem("flowdesk:csrf_token", "stored-token");

    render(
      <AuthProvider>
        <Probe />
      </AuthProvider>,
    );

    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("unreachable"));
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("authenticated"), { timeout: 8000 });
    expect(getCurrentUser).toHaveBeenCalledTimes(2);
  }, 10_000);
});

