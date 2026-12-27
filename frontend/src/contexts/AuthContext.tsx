import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";

import * as authApi from "@/api/auth";
import { ApiError, isUnreachableError, onSessionLost } from "@/api/client";
import { setErrorTrackingUser } from "@/lib/errorTracking";
import { queryClient } from "@/lib/queryClient";
import type { UserPublic } from "@/types/user";

// The CSRF token is returned in POST /auth/login's response body
// (docs/API.md), and GET /auth/csrf-token hands the same token out again.
// Without persisting it somewhere JS can read, a page
// refresh would leave an otherwise-valid session (the HttpOnly cookie
// survives refreshes just fine) unable to make any state-changing
// request until the user logs in again.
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
// session's token from GET /auth/csrf-token before reporting itself
// authenticated. Logout always asks the server (see logout below).
const CSRF_STORAGE_KEY = "flowdesk:csrf_token";

// "unreachable" (F-10): the start-up check couldn't reach the server, so
// whether there's a session is unknown. It is retried until it answers.
type AuthStatus = "loading" | "authenticated" | "unauthenticated" | "unreachable";

const RECHECK_UNREACHABLE_MS = 5_000;

interface AuthContextValue {
  user: UserPublic | null;
  status: AuthStatus;
  csrfToken: string | null;
  /** F-09: true once a signed-in tab found its session gone; cleared by the next login. */
  sessionEnded: boolean;
  login: (email: string, password: string, turnstileToken?: string) => Promise<void>;
  /** Email-first sign-up: only the address (name and password are chosen when the emailed link is opened). */
  register: (email: string, turnstileToken?: string) => Promise<void>;
  /** Rejects, leaving the user signed in, if the server could not end the session. */
  logout: () => Promise<void>;
  /** Swap in the user record a profile update returned (Settings > My account). */
  replaceUser: (updated: UserPublic) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserPublic | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [csrfToken, setCsrfToken] = useState<string | null>(null);
  const [sessionEnded, setSessionEnded] = useState(false);
  const statusRef = useRef<AuthStatus>("loading");
  statusRef.current = status;

  // F-09: the session ended while the app was open (expired, signed out
  // on another device, or ended by the server). Sign this tab out the
  // same way logout does; ProtectedRoute then sends the user to the
  // log-in page, which brings them back here afterwards.
  useEffect(
    () =>
      onSessionLost(() => {
        if (statusRef.current !== "authenticated") return;
        statusRef.current = "unauthenticated";
        sessionStorage.removeItem(CSRF_STORAGE_KEY);
        queryClient.clear();
        setCsrfToken(null);
        setUser(null);
        setSessionEnded(true);
        setStatus("unauthenticated");
      }),
    [],
  );

  useEffect(() => {
    let isMounted = true;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;

    const checkSession = () => {
      authApi
        .getCurrentUser()
        .then(async (currentUser) => {
          let token = sessionStorage.getItem(CSRF_STORAGE_KEY);
          if (!token) {
            try {
              token = await authApi.getCsrfToken();
              sessionStorage.setItem(CSRF_STORAGE_KEY, token);
            } catch (error) {
              // Still signed in for reading; saving will fail until the
              // user logs in again in this tab.
              console.error("Couldn't fetch the CSRF token for this tab.", error);
            }
          }
          if (!isMounted) return;
          setUser(currentUser);
          setCsrfToken(token);
          setStatus("authenticated");
        })
        .catch((error) => {
          if (!isMounted) return;
          if (isUnreachableError(error)) {
            // F-10: not the same as having no session - don't send the
            // user to the log-in page; try again shortly.
            setStatus("unreachable");
            retryTimer = setTimeout(checkSession, RECHECK_UNREACHABLE_MS);
            return;
          }
          setUser(null);
          setStatus("unauthenticated");
        });
    };
    checkSession();

    return () => {
      isMounted = false;
      clearTimeout(retryTimer);
    };
  }, []);

  const login = useCallback(async (email: string, password: string, turnstileToken?: string) => {
    const result = await authApi.login({ email, password, turnstile_token: turnstileToken });
    // Most query keys are scoped by organization only, not by user, so a
    // previous session's responses in this tab's (app-wide) React Query
    // cache would otherwise be rendered to the new user before their own
    // refetch replaces them. Dropped before the new user is set.
    queryClient.clear();
    setSessionEnded(false);
    sessionStorage.setItem(CSRF_STORAGE_KEY, result.csrf_token);
    setCsrfToken(result.csrf_token);
    setUser(result.user);
    setStatus("authenticated");
  }, []);

  const register = useCallback(async (email: string, turnstileToken?: string) => {
    // Does not log in - registration never starts a session, and the
    // account only exists once the emailed link is confirmed
    // (backend/docs/API.md). The caller shows the "check your email" step.
    await authApi.register({ email, turnstile_token: turnstileToken });
  }, []);

  const logout = useCallback(async () => {
    try {
      // Asked from the server rather than read from this tab's
      // sessionStorage: a tab opened after login, or after a browser
      // restart, has no copy, and a copy from an earlier session no longer
      // matches. Either way the server would refuse the logout and keep
      // the session (and its cookie) alive.
      const token = await authApi.getCsrfToken();
      await authApi.logout(token);
    } catch (error) {
      // A 401 here means the session was already gone server-side
      // (expired, or revoked elsewhere) - nothing left to destroy, so
      // this isn't a failure from the user's point of view. Any other
      // error (403, timeout, 5xx, network) means the session may still
      // be alive: stay signed in and let the caller report it, rather
      // than show a sign-out that did not happen.
      if (!(error instanceof ApiError && error.status === 401)) {
        throw error;
      }
    }
    sessionStorage.removeItem(CSRF_STORAGE_KEY);
    // Logout is an SPA navigation (no page reload), so this user's
    // cached API responses must not outlive their session in this tab.
    queryClient.clear();
    setCsrfToken(null);
    setUser(null);
    setStatus("unauthenticated");
  }, []);

  const replaceUser = useCallback((updated: UserPublic) => setUser(updated), []);

  // Error reports name the signed-in user by ID only (F-05).
  useEffect(() => setErrorTrackingUser(user?.id ?? null), [user]);

  const value = useMemo(
    () => ({ user, status, csrfToken, sessionEnded, login, register, logout, replaceUser }),
    [user, status, csrfToken, sessionEnded, login, register, logout, replaceUser],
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
