import { forwardRef, useEffect, useImperativeHandle, useRef } from "react";

// Cloudflare Turnstile bot check. Off unless VITE_TURNSTILE_SITE_KEY is
// set (it must be in production) - the backend's TURNSTILE_SECRET must
// be set alongside it, since the server redeems the token
// (app/auth/turnstile.py). Tokens are single-use, so callers reset the
// widget after every submit attempt that doesn't navigate away.
//
// Two widgets: the base one (Invisible / Non-interactive in Cloudflare)
// for sign-up, login, resend and password reset, and a separate Managed
// one (VITE_TURNSTILE_CHALLENGE_SITE_KEY) only for the login challenge
// after repeated failed logins, so that challenge costs more to solve.

export const TURNSTILE_SITE_KEY: string = import.meta.env.VITE_TURNSTILE_SITE_KEY ?? "";
// Outside production the backend accepts base-widget tokens for the
// challenge when no challenge secret is set, so fall back to the base key.
export const TURNSTILE_CHALLENGE_SITE_KEY: string =
  import.meta.env.VITE_TURNSTILE_CHALLENGE_SITE_KEY || TURNSTILE_SITE_KEY;

interface TurnstileApi {
  render: (el: HTMLElement, options: Record<string, unknown>) => string;
  reset: (widgetId: string) => void;
  remove: (widgetId: string) => void;
}
declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

const SCRIPT_SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
let scriptPromise: Promise<TurnstileApi> | null = null;

function loadScript(): Promise<TurnstileApi> {
  if (window.turnstile) return Promise.resolve(window.turnstile);
  if (!scriptPromise) {
    scriptPromise = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = SCRIPT_SRC;
      script.async = true;
      script.defer = true;
      script.onload = () => (window.turnstile ? resolve(window.turnstile) : reject(new Error("Turnstile unavailable")));
      script.onerror = () => {
        scriptPromise = null;
        reject(new Error("Turnstile failed to load"));
      };
      document.head.appendChild(script);
    });
  }
  return scriptPromise;
}

export interface TurnstileHandle {
  reset: () => void;
}

interface TurnstileProps {
  /** Must match the backend's expected action ("signup", "login", "login-challenge", "resend-verification", "password-reset"). */
  action: string;
  /** Which widget: defaults to the base one; pass TURNSTILE_CHALLENGE_SITE_KEY for the login challenge. */
  siteKey?: string;
  /** Called with a fresh token, or null when it expires or errors. */
  onToken: (token: string | null) => void;
}

export const Turnstile = forwardRef<TurnstileHandle, TurnstileProps>(function Turnstile({ action, onToken, siteKey = TURNSTILE_SITE_KEY }, ref) {
  const containerRef = useRef<HTMLDivElement>(null);
  const widgetIdRef = useRef<string | null>(null);
  const onTokenRef = useRef(onToken);
  onTokenRef.current = onToken;

  useImperativeHandle(ref, () => ({
    reset: () => {
      if (widgetIdRef.current && window.turnstile) window.turnstile.reset(widgetIdRef.current);
      onTokenRef.current(null);
    },
  }));

  useEffect(() => {
    let cancelled = false;
    loadScript()
      .then((api) => {
        if (cancelled || !containerRef.current) return;
        widgetIdRef.current = api.render(containerRef.current, {
          sitekey: siteKey,
          action,
          theme: "light",
          callback: (token: string) => onTokenRef.current(token),
          "expired-callback": () => onTokenRef.current(null),
          "error-callback": () => onTokenRef.current(null),
        });
      })
      .catch(() => onTokenRef.current(null));
    return () => {
      cancelled = true;
      if (widgetIdRef.current && window.turnstile) window.turnstile.remove(widgetIdRef.current);
      widgetIdRef.current = null;
    };
  }, [action, siteKey]);

  return <div ref={containerRef} className="min-h-[65px]" data-testid="turnstile" />;
});
