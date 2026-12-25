import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import * as authApi from "@/api/auth";
import { ApiError } from "@/api/client";
import type { UserPublic } from "@/types/user";

// The CSRF token comes back in POST /auth/login's response body, and
// GET /auth/csrf-token hands the same token out again to a signed-in
// tab. It's kept in sessionStorage so a page refresh doesn't need that
// extra request.
//
// sessionStorage, not localStorage: it's cleared when the tab closes,
// matching how long a "page session" should reasonably keep this value
// around, and it's deliberately not the kind of long-lived storage
// NFR's "avoid tokens in localStorage" guidance was written to avoid -
// that guidance is about long-lived *auth* tokens replacing the
// HttpOnly session cookie (e.g. a JWT), not a CSRF token that is
// useless without that cookie (which JS can never read) alongside it.
// A tab opened after login (a bookmark, a new window) is signed in by
// the cookie but starts with empty sessionStorage, so it fetches the
// token from GET /auth/csrf-token before reporting itself authenticated.
const CSRF_STORAGE_KEY = "flowdesk:csrf_token";

type AuthStatus = "loading" | "authenticated" | "unauthenticated";

interface AuthContextValue {
  user: UserPublic | null;
  status: AuthStatus;
  csrfToken: string | null;
  login: (email: string, password: string, turnstileToken?: string) => Promise<void>;
  register: (name: string, email: string, password: string, turnstileToken?: string) => Promise<void>;
  logout: () => Promise<void>;
  /** Swap in the user record a profile update returned (Settings > My account). */
  replaceUser: (updated: UserPublic) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserPublic | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [csrfToken, setCsrfToken] = useState<string | null>(null);

  useEffect(() => {
    let isMounted = true;

    authApi
      .getCurrentUser()
      .then(async (currentUser) => {
        let token = sessionStorage.getItem(CSRF_STORAGE_KEY);
        if (!token) {
          try {
            token = (await authApi.getCsrfToken()).csrf_token;
            sessionStorage.setItem(CSRF_STORAGE_KEY, token);
          } catch (error) {
            // Still signed in for reading; saving will fail until the
            // user logs in again in this tab, as it did before.
            console.error("Couldn't fetch the CSRF token for this tab.", error);
          }
        }
        if (!isMounted) return;
        setUser(currentUser);
        setCsrfToken(token);
        setStatus("authenticated");
      })
      .catch(() => {
        if (!isMounted) return;
        setUser(null);
        setStatus("unauthenticated");
      });

    return () => {
      isMounted = false;
    };
  }, []);

  const login = useCallback(async (email: string, password: string, turnstileToken?: string) => {
    const result = await authApi.login({ email, password, turnstile_token: turnstileToken });
    sessionStorage.setItem(CSRF_STORAGE_KEY, result.csrf_token);
    setCsrfToken(result.csrf_token);
    setUser(result.user);
    setStatus("authenticated");
  }, []);

  const register = useCallback(async (name: string, email: string, password: string, turnstileToken?: string) => {
    // Does not log in - registration never starts a session
    // (backend/docs/API.md). The caller is responsible for navigating
    // to the login page afterward.
    await authApi.register({ name, email, password, turnstile_token: turnstileToken });
  }, []);

  const logout = useCallback(async () => {
    try {
      if (csrfToken) {
        await authApi.logout(csrfToken);
      }
    } catch (error) {
      // A 401 here means the session was already gone server-side
      // (expired, or revoked elsewhere) - nothing left to destroy, so
      // this isn't a failure from the user's point of view. Any other
      // error still clears local state below rather than leaving the
      // UI stuck showing a now-useless session.
      if (!(error instanceof ApiError && error.status === 401)) {
        console.error("Logout request failed; clearing local session state anyway.", error);
      }
    } finally {
      sessionStorage.removeItem(CSRF_STORAGE_KEY);
      setCsrfToken(null);
      setUser(null);
      setStatus("unauthenticated");
    }
  }, [csrfToken]);

  const replaceUser = useCallback((updated: UserPublic) => setUser(updated), []);

  const value = useMemo(
    () => ({ user, status, csrfToken, login, register, logout, replaceUser }),
    [user, status, csrfToken, login, register, logout, replaceUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider.");
  }
  return context;
}
