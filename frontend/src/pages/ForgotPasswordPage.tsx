import { useRef, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { Link } from "react-router-dom";

import { requestPasswordReset } from "@/api/auth";
import { ApiError } from "@/api/client";
import { Logo } from "@/components/Logo";
import { Turnstile, TURNSTILE_SITE_KEY, type TurnstileHandle } from "@/components/Turnstile";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { forgotPasswordSchema, type ForgotPasswordFormValues } from "@/features/auth/schemas";
import { LegalLinks } from "@/features/legal/LegalDocument";

// POST /auth/request-password-reset. The backend answers the same way
// whether or not the address has an account, so the confirmation here is
// deliberately conditional.
export function ForgotPasswordPage() {
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [botToken, setBotToken] = useState<string | null>(null);
  const turnstileRef = useRef<TurnstileHandle>(null);

  const {
    register: registerField,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ForgotPasswordFormValues>({ resolver: zodResolver(forgotPasswordSchema) });

  const onSubmit = async (values: ForgotPasswordFormValues) => {
    setFormError(null);
    if (TURNSTILE_SITE_KEY && !botToken) {
      setFormError("Please complete the security check first.");
      return;
    }
    try {
      await requestPasswordReset({ email: values.email, turnstile_token: botToken ?? undefined });
      setSentTo(values.email);
    } catch (error) {
      setFormError(error instanceof ApiError ? error.message : "Something went wrong. Please try again.");
      turnstileRef.current?.reset();
    }
  };

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-8 bg-background px-4 py-10 text-foreground">
      <Link to="/welcome" aria-label="FlowDesk home">
        <Logo size={36} />
      </Link>
      <div className="w-full max-w-sm rounded-md border border-border bg-card p-4 sm:p-6 shadow-sm">
        {sentTo ? (
          <>
            <h1 className="mb-4 text-xl font-semibold">Check your email</h1>
            <p role="status" className="mb-6 text-sm leading-6 text-foreground/80">
              If <span className="font-medium text-foreground">{sentTo}</span> has a FlowDesk account, we&apos;ve sent it
              a link to reset the password. The email says how long the link stays valid.
            </p>
            <Link to="/login" className="text-sm font-medium text-primary hover:underline">
              Back to log in
            </Link>
          </>
        ) : (
          <>
            <h1 className="mb-6 text-xl font-semibold">Reset your password</h1>
            <form className="flex flex-col gap-4" onSubmit={handleSubmit(onSubmit)} noValidate>
              <p className="text-sm leading-6 text-foreground/70">
                Enter your account&apos;s email address and we&apos;ll send you a link to choose a new password.
              </p>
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

              {formError && (
                <p role="alert" className="text-sm text-destructive">
                  {formError}
                </p>
              )}

              {TURNSTILE_SITE_KEY && <Turnstile ref={turnstileRef} action="password-reset" onToken={setBotToken} />}

              <Button type="submit" disabled={isSubmitting}>
                {isSubmitting ? "Sending…" : "Send reset link"}
              </Button>
            </form>
            <p className="mt-6 text-sm text-foreground/70">
              Remembered it?{" "}
              <Link to="/login" className="font-medium text-primary hover:underline">
                Log in
              </Link>
            </p>
          </>
        )}
      </div>
      <LegalLinks className="text-xs text-foreground/60" />
    </main>
  );
}
