import { useRef, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";

import { ApiError } from "@/api/client";
import { Logo } from "@/components/Logo";
import {
  Turnstile,
  TURNSTILE_CHALLENGE_SITE_KEY,
  TURNSTILE_SITE_KEY,
  type TurnstileHandle,
} from "@/components/Turnstile";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/contexts/AuthContext";
import { LegalLinks } from "@/features/legal/LegalDocument";
import { loginSchema, type LoginFormValues } from "@/features/auth/schemas";

interface LocationState {
  from?: { pathname: string; search?: string };
  /** Set by the /verify-email page after a sign-up was confirmed. */
  emailVerified?: boolean;
  /** Set by the /reset-password page after a new password was set. */
  passwordReset?: boolean;
  email?: string;
}

export function LoginPage() {
  const { login, status, sessionEnded } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [formError, setFormError] = useState<string | null>(null);
  const [botToken, setBotToken] = useState<string | null>(null);
  // Several failed logins for this email (from anywhere): the backend
  // now wants a token from the separate, Managed challenge widget
  // (LOGIN_CHALLENGE_REQUIRED). It is never a lockout - solving it with
  // the right password always gets in (after at most a 30 s wait,
  // LOGIN_TOO_SOON).
  const [challenge, setChallenge] = useState(false);
  // An account whose address was never confirmed (EMAIL_NOT_VERIFIED):
  // a password reset sends a link to the inbox and confirms it.
  const [unverified, setUnverified] = useState(false);
  const turnstileRef = useRef<TurnstileHandle>(null);

  const locationState = location.state as LocationState | null;
  const {
    register: registerField,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: locationState?.email ?? "", password: "" },
  });

  // Where to go once signed in. Keeps the query string: an invitation
  // link (?token=...) must survive the detour through this page.
  const from = locationState?.from;
  const redirectTo = from?.pathname ? `${from.pathname}${from.search ?? ""}` : "/";

  const emailVerified = locationState?.emailVerified ?? false;
  const passwordReset = locationState?.passwordReset ?? false;

  // Already logged in (e.g. navigated here directly with a live
  // session) - no reason to show the form again. Also reached right
  // after a successful login below, before its navigate() runs, so it
  // must go to the same place.
  if (status === "authenticated") {
    return <Navigate to={redirectTo} replace />;
  }

  const onSubmit = async (values: LoginFormValues) => {
    setFormError(null);
    setUnverified(false);
    if (TURNSTILE_SITE_KEY && !botToken) {
      setFormError("Please complete the security check first.");
      return;
    }
    try {
      await login(values.email, values.password, botToken ?? undefined);
      navigate(redirectTo, { replace: true });
    } catch (error) {
      // The backend deliberately returns the identical 401 for an
      // unknown email and a wrong password (docs/API.md) - this just
      // surfaces that message as-is rather than guessing at something
      // more specific.
      setFormError(error instanceof ApiError ? error.message : "Something went wrong. Please try again.");
      if (error instanceof ApiError && error.code === "LOGIN_CHALLENGE_REQUIRED") {
        // Swaps the widget for one solved for the challenge action
        // (re-rendered via its key); its token arrives via onToken.
        if (challenge) {
          turnstileRef.current?.reset();
        } else {
          setChallenge(true);
          setBotToken(null);
        }
        return;
      }
      if (error instanceof ApiError && error.code === "EMAIL_NOT_VERIFIED") {
        setUnverified(true);
      }
      // Turnstile tokens are single-use: get a fresh one for the retry.
      turnstileRef.current?.reset();
    }
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-8 bg-background px-4 py-10 text-foreground">
      <Link to="/welcome" aria-label="FlowDesk home">
        <Logo size={36} />
      </Link>
      <div className="w-full max-w-sm rounded-md border border-border bg-card p-4 sm:p-6 shadow-sm">
        <h1 className="mb-6 text-xl font-semibold">Log in to FlowDesk</h1>

        {sessionEnded && (
          <p role="status" className="mb-4 rounded-md border border-border bg-card px-3 py-2 text-sm">
            Your session ended. Log in again to pick up where you left off.
          </p>
        )}
        {emailVerified && (
          <p className="mb-4 rounded-md bg-success/10 px-3 py-2 text-sm text-success">
            Account created. Log in to continue.
          </p>
        )}
        {locationState?.from?.pathname === "/invitations/accept" && (
          <p className="mb-4 rounded-md border border-border bg-card px-3 py-2 text-sm">
            Log in to accept your invitation. New to FlowDesk? Create an account with the address the invitation was sent
            to; the invitation will be waiting on your home screen.
          </p>
        )}
        {passwordReset && (
          <p className="mb-4 rounded-md bg-success/10 px-3 py-2 text-sm text-success">
            Password changed. Log in with your new password.
          </p>
        )}

        <form className="flex flex-col gap-4" onSubmit={handleSubmit(onSubmit)} noValidate>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="email">Email</Label>
            <Input
              id="email"
              type="email"
              autoComplete="email"
              aria-invalid={errors.email ? "true" : "false"}
              {...registerField("email")}
            />
            {errors.email && <p className="text-sm text-destructive">{errors.email.message}</p>}
          </div>

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              type="password"
              autoComplete="current-password"
              aria-invalid={errors.password ? "true" : "false"}
              {...registerField("password")}
            />
            {errors.password && <p className="text-sm text-destructive">{errors.password.message}</p>}
          </div>

          {formError && (
            <p role="alert" className="text-sm text-destructive">
              {formError}
            </p>
          )}

          {challenge && !TURNSTILE_CHALLENGE_SITE_KEY && (
            <p className="text-sm text-destructive">
              The security check isn&apos;t available right now. Please try again later.
            </p>
          )}
          {TURNSTILE_SITE_KEY && (
            <Turnstile
              key={challenge ? "login-challenge" : "login"}
              ref={turnstileRef}
              action={challenge ? "login-challenge" : "login"}
              siteKey={challenge ? TURNSTILE_CHALLENGE_SITE_KEY : TURNSTILE_SITE_KEY}
              onToken={setBotToken}
            />
          )}

          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting ? "Logging in…" : "Log in"}
          </Button>

          <Link to="/forgot-password" className="text-sm font-medium text-primary hover:underline">
            {unverified ? "Reset your password to confirm your email" : "Forgot your password?"}
          </Link>
        </form>

        <p className="mt-6 text-sm text-foreground/70">
          Don&apos;t have an account?{" "}
          <Link to="/register" className="font-medium text-primary hover:underline">
            Register
          </Link>
        </p>
      </div>
      <LegalLinks className="text-xs text-foreground/60" />
    </main>
  );
}
