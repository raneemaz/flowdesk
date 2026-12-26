import { useRef, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm } from "react-hook-form";
import { Link, Navigate } from "react-router-dom";

import { ApiError } from "@/api/client";
import { Logo } from "@/components/Logo";
import { Turnstile, TURNSTILE_SITE_KEY, type TurnstileHandle } from "@/components/Turnstile";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/contexts/AuthContext";
import { ResendVerification } from "@/features/auth/ResendVerification";
import { LegalLinks } from "@/features/legal/LegalDocument";
import { registerSchema, type RegisterFormValues } from "@/features/auth/schemas";

export function RegisterPage() {
  const { register: registerAccount, status } = useAuth();
  const [formError, setFormError] = useState<string | null>(null);
  // Set once the sign-up was accepted: the page then shows the "check
  // your email" step instead of the form.
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [botToken, setBotToken] = useState<string | null>(null);
  const turnstileRef = useRef<TurnstileHandle>(null);

  const {
    register: registerField,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<RegisterFormValues>({ resolver: zodResolver(registerSchema) });

  if (status === "authenticated") {
    return <Navigate to="/" replace />;
  }

  const onSubmit = async (values: RegisterFormValues) => {
    setFormError(null);
    if (TURNSTILE_SITE_KEY && !botToken) {
      setFormError("Please complete the security check first.");
      return;
    }
    try {
      await registerAccount(values.email, botToken ?? undefined);
      // The backend answers the same way whether or not the address
      // already has an account (docs/API.md), so this step never says
      // which - the email itself does.
      setSentTo(values.email);
    } catch (error) {
      setFormError(error instanceof ApiError ? error.message : "Something went wrong. Please try again.");
      turnstileRef.current?.reset();
    }
  };

  if (sentTo) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-8 bg-background px-4 py-10 text-foreground">
        <Link to="/welcome" aria-label="FlowDesk home">
          <Logo size={36} />
        </Link>
        <div className="w-full max-w-sm rounded-md border border-border bg-card p-4 sm:p-6 shadow-sm">
          <h1 className="mb-4 text-xl font-semibold">Check your email</h1>
          <p className="mb-3 text-sm leading-6 text-foreground/80">
            We sent an email to <span className="font-medium text-foreground">{sentTo}</span>. Open the link in it to
            confirm your address, then choose your name and password to finish creating your account. The email
            says how long the link stays valid.
          </p>
          <p className="mb-6 text-sm leading-6 text-foreground/70">
            Can&apos;t find it? Check your spam folder, or send it again.
          </p>
          <ResendVerification email={sentTo} />
          <p className="mt-6 text-sm text-foreground/70">
            Already confirmed?{" "}
            <Link to="/login" className="font-medium text-primary hover:underline">
              Log in
            </Link>
          </p>
        </div>
        <LegalLinks className="text-xs text-foreground/60" />
      </main>
    );
  }

  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-8 bg-background px-4 py-10 text-foreground">
      <Link to="/welcome" aria-label="FlowDesk home">
        <Logo size={36} />
      </Link>
      <div className="w-full max-w-sm rounded-md border border-border bg-card p-4 sm:p-6 shadow-sm">
        <h1 className="mb-6 text-xl font-semibold">Create your FlowDesk account</h1>

        <form className="flex flex-col gap-4" onSubmit={handleSubmit(onSubmit)} noValidate>
          <p className="text-sm leading-6 text-foreground/70">
            Enter your email address. We&apos;ll send you a link to confirm it and choose your name and password.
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

          {TURNSTILE_SITE_KEY && <Turnstile ref={turnstileRef} action="signup" onToken={setBotToken} />}

          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting ? "Sending…" : "Continue"}
          </Button>

          <p className="text-xs leading-5 text-muted-foreground">
            By continuing, you agree to the{" "}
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

        <p className="mt-6 text-sm text-foreground/70">
          Already have an account?{" "}
          <Link to="/login" className="font-medium text-primary hover:underline">
            Log in
          </Link>
        </p>
      </div>
      <LegalLinks className="text-xs text-foreground/60" />
    </main>
  );
}
