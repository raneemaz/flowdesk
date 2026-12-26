import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { lookupResetLink, resetPassword } from "@/api/auth";
import { ApiError } from "@/api/client";
import { Logo } from "@/components/Logo";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { readLinkToken } from "@/features/auth/linkToken";
import { useLinkAddress } from "@/features/auth/useLinkAddress";
import { resetPasswordSchema, type ResetPasswordFormValues } from "@/features/auth/schemas";
import { LegalLinks } from "@/features/legal/LegalDocument";

// The emailed reset link (/reset-password#token=...). Setting the new
// password signs out every device signed in to the account
// (POST /auth/reset-password).
export function ResetPasswordPage() {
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
  const address = useLinkAddress(token, lookupResetLink, "INVALID_RESET_LINK");

  const {
    register: registerField,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<ResetPasswordFormValues>({ resolver: zodResolver(resetPasswordSchema) });

  const onSubmit = async (values: ResetPasswordFormValues) => {
    setFormError(null);
    try {
      const result = await resetPassword({ token, new_password: values.password });
      navigate("/login", { replace: true, state: { passwordReset: true, email: result.email } });
    } catch (error) {
      if (error instanceof ApiError && error.code === "INVALID_RESET_LINK") {
        setLinkInvalid(true);
      } else if (error instanceof ApiError && error.code === "VALIDATION_ERROR" && error.details.new_password) {
        setError("password", { message: error.details.new_password });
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
        <h1 className="mb-4 text-xl font-semibold">Choose a new password</h1>

        {linkInvalid || address.status === "invalid" ? (
          <div className="flex flex-col gap-4">
            <p role="alert" className="text-sm text-destructive">
              This password reset link is invalid or has expired, or was already used.
            </p>
            <Link to="/forgot-password" className="text-sm font-medium text-primary hover:underline">
              Ask for a new link
            </Link>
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
                You&apos;re choosing a new password for the FlowDesk account{" "}
                <span className="break-all font-semibold text-foreground" data-testid="link-address">
                  {address.email}
                </span>
              </p>
              <p className="font-medium text-foreground">Not your address? Don&apos;t continue.</p>
            </div>
            <p className="text-sm leading-6 text-foreground/70">
              Setting a new password signs out every device that is signed in to your account.
            </p>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="password">New password</Label>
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
              <Label htmlFor="confirmPassword">Confirm new password</Label>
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
              {isSubmitting ? "Saving…" : "Set new password"}
            </Button>
          </form>
        )}
      </div>
      <LegalLinks className="text-xs text-foreground/60" />
    </main>
  );
}
