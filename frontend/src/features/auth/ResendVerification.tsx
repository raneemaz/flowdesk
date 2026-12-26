import { useRef, useState } from "react";

import { resendVerification } from "@/api/auth";
import { ApiError } from "@/api/client";
import { Turnstile, TURNSTILE_SITE_KEY, type TurnstileHandle } from "@/components/Turnstile";
import { Button } from "@/components/ui/button";

interface ResendVerificationProps {
  email: string;
}

// "Send the link again" for a sign-up waiting on email confirmation
// (POST /auth/resend-verification). The backend re-sends the same
// still-valid link (never a new one while it is valid) and answers the
// same way for every address.
export function ResendVerification({ email }: ResendVerificationProps) {
  const [botToken, setBotToken] = useState<string | null>(null);
  const [status, setStatus] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState<string | null>(null);
  const turnstileRef = useRef<TurnstileHandle>(null);

  const onResend = async () => {
    setError(null);
    if (TURNSTILE_SITE_KEY && !botToken) {
      setError("Please complete the security check first.");
      return;
    }
    setStatus("sending");
    try {
      await resendVerification({ email, turnstile_token: botToken ?? undefined });
      setStatus("sent");
    } catch (caught) {
      setStatus("idle");
      setError(caught instanceof ApiError ? caught.message : "Something went wrong. Please try again.");
    } finally {
      turnstileRef.current?.reset();
    }
  };

  if (status === "sent") {
    return (
      <p role="status" className="text-sm text-foreground/70">
        We&apos;ve sent the email again. It contains the same link as before - any of them works.
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-3">
      {TURNSTILE_SITE_KEY && <Turnstile ref={turnstileRef} action="resend-verification" onToken={setBotToken} />}
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <Button type="button" variant="outline" onClick={onResend} disabled={status === "sending"}>
        {status === "sending" ? "Sending…" : "Send the link again"}
      </Button>
    </div>
  );
}
