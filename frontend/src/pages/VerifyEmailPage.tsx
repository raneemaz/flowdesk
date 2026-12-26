import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { lookupVerificationLink, verifyEmail } from "@/api/auth";
import { ApiError } from "@/api/client";
import { Logo } from "@/components/Logo";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { newAccountSchema, type NewAccountFormValues } from "@/features/auth/schemas";
import { LegalLinks } from "@/features/legal/LegalDocument";
import { readLinkToken } from "@/features/auth/linkToken";
import { useLinkAddress } from "@/features/auth/useLinkAddress";

// Email-first sign-up, step 2 (POST /auth/verify-email): whoever opens
// the emailed link - which takes access to the inbox - chooses the
// account's name and password here. So a link someone else asked for is
// one the inbox's owner can use, and nobody else can.
export function VerifyEmailPage() {
  const location = useLocation();
  const navigate = useNavigate();
  // Read the token once and keep it in state, then take it out of the
  // address bar so it doesn't linger in history, screenshots or a shared
  // URL. history.state is kept so the router's bookkeeping stays intact.
  const [token] = useState(() => readLinkToken(location.hash, location.search));
  useEffect(() => {
    if (window.location.hash || window.location.search) {
      window.history.replaceState(window.history.state, "", window.location.pathname);
    }
  }, []);
  const [formError, setFormError] = useState<string | null>(null);
  const [linkInvalid, setLinkInvalid] = useState(!token);
  const address = useLinkAddress(token, lookupVerificationLink, "INVALID_VERIFICATION_LINK");

  const {
    register: registerField,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<NewAccountFormValues>({ resolver: zodResolver(newAccountSchema) });

  const onSubmit = async (values: NewAccountFormValues) => {
    setFormError(null);
    try {
      const result = await verifyEmail({ token, name: values.name, password: values.password });
      navigate("/login", { replace: true, state: { emailVerified: true, email: result.email } });
    } catch (error) {
      if (error instanceof ApiError && error.code === "INVALID_VERIFICATION_LINK") {
        setLinkInvalid(true);
      } else if (error instanceof ApiError && error.code === "VALIDATION_ERROR" && error.details.password) {
        setError("password", { message: String(error.details.password) });
      } else {
        setFormError(error instanceof ApiError ? error.message : "Something went wrong. Please try again.");
      }
    }
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-8 bg-background px-4 py-10 text-foreground">
      <Link to="/welcome" aria-label="FlowDesk home">
        <Logo size={36} />
      </Link>
      <div className="w-full max-w-sm rounded-md border border-border bg-card p-4 sm:p-6 shadow-sm">
        <h1 className="mb-4 text-xl font-semibold">Create your FlowDesk account</h1>

        {linkInvalid || address.status === "invalid" ? (
          <div className="flex flex-col gap-4">
            <p role="alert" className="text-sm text-destructive">
              This confirmation link is invalid or has expired, or was already used.
            </p>
            <p className="text-sm text-foreground/70">
              <Link to="/register" className="font-medium text-primary hover:underline">
                Sign up again
              </Link>{" "}
              to get a new link, or{" "}
              <Link to="/login" className="font-medium text-primary hover:underline">
                log in
              </Link>{" "}
              if you already have an account.
            </p>
          </div>
        ) : address.status === "loading" ? (
          <p className="text-sm text-foreground/70">Checking your link…</p>
        ) : address.status === "error" ? (
          <p role="alert" className="text-sm text-destructive">
            {address.message}
          </p>
        ) : (
          <form className="flex flex-col gap-4" onSubmit={handleSubmit(onSubmit)} noValidate>
            <div className="rounded-md border border-border bg-muted/40 p-3 text-sm leading-6">
              <p>
                You&apos;re creating a FlowDesk account for{" "}
                <span className="break-all font-semibold text-foreground" data-testid="link-address">
                  {address.email}
                </span>
              </p>
              <p className="font-medium text-foreground">Not your address? Don&apos;t continue.</p>
            </div>
            <p className="text-sm leading-6 text-foreground/80">
              Choose your name and a password to finish.
            </p>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="name">Name</Label>
              <Input id="name" autoComplete="name" aria-invalid={errors.name ? "true" : "false"} {...registerField("name")} />
              {errors.name && <p className="text-sm text-destructive">{errors.name.message}</p>}
            </div>

            <div className="flex flex-col gap-1.5">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                autoComplete="new-password"
                aria-invalid={errors.password ? "true" : "false"}
                {...registerField("password")}
              />
              {errors.password && <p className="text-sm text-destructive">{errors.password.message}</p>}
            </div>

            <div className="flex flex-col gap-1.5">
              <Label htmlFor="confirmPassword">Confirm password</Label>
              <Input
                id="confirmPassword"
                type="password"
                autoComplete="new-password"
                aria-invalid={errors.confirmPassword ? "true" : "false"}
                {...registerField("confirmPassword")}
              />
              {errors.confirmPassword && <p className="text-sm text-destructive">{errors.confirmPassword.message}</p>}
            </div>

            {formError && (
              <p role="alert" className="text-sm text-destructive">
                {formError}
              </p>
            )}

            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Creating account…" : "Create account"}
            </Button>

            <p className="text-xs leading-5 text-muted-foreground">
              By creating an account, you agree to the{" "}
              <Link to="/terms" className="text-primary underline">
                Terms of Service
              </Link>{" "}
              and confirm you have read the{" "}
              <Link to="/privacy" className="text-primary underline">
                Privacy Policy
              </Link>
              .
            </p>
          </form>
        )}
      </div>
      <LegalLinks className="text-xs text-foreground/60" />
    </main>
  );
}
