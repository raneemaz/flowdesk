import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { acceptInvitationToken } from "@/api/invitations";
import { ApiError } from "@/api/client";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/contexts/AuthContext";
import { invitationErrorMessage, useOpenJoinedOrganization } from "@/features/invitations/join";

/** Where the invitation email's link lands (/invitations/accept?token=...).
 * Protected: a signed-out visitor is sent to log in and brought back here
 * with the token intact. Accepting is a button press, never automatic on
 * page load. */
export function AcceptInvitationPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const { user, csrfToken, logout } = useAuth();
  const openJoined = useOpenJoinedOrganization();
  const navigate = useNavigate();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const accept = async () => {
    if (!csrfToken) return;
    setSubmitting(true);
    setError(null);
    try {
      const membership = await acceptInvitationToken(token, csrfToken);
      await openJoined(membership);
    } catch (caught) {
      setError(caught);
      setSubmitting(false);
    }
  };

  const wrongAccount = error instanceof ApiError && error.code === "INVITATION_EMAIL_MISMATCH";
  // Errors that pressing Accept again can't fix.
  const finished = error instanceof ApiError && error.status !== 403 && error.status >= 400 && error.status < 500;

  const switchAccount = async () => {
    try {
      await logout();
    } catch {
      setError(new Error("Logging out didn't work. Please try again."));
      return;
    }
    // Back through login, then here again with the same link.
    navigate("/login", { replace: true, state: { from: { pathname: "/invitations/accept", search: `?token=${token}` } } });
  };

  return (
    <div className="flex max-w-xl flex-col gap-4 px-6 py-8 lg:px-10">
      <h1 className="text-2xl font-semibold">Join an organization</h1>

      {!token ? (
        <p className="text-sm text-foreground/70">
          This link is missing its invitation code. Open the link from your invitation email again, or check the{" "}
          <Link to="/" className="font-medium text-primary hover:underline">
            home screen
          </Link>{" "}
          for invitations sent to your address.
        </p>
      ) : (
        <div className="flex flex-col gap-3 rounded-md border border-border bg-card p-4 sm:p-6">
          <p className="text-sm">
            You&apos;ve been invited to join an organization on FlowDesk.
            {user && (
              <>
                {" "}
                You&apos;re signed in as <span className="font-medium">{user.email}</span>.
              </>
            )}
          </p>
          {error !== null && (
            <p role="alert" className="text-sm text-destructive">
              {error instanceof ApiError ? invitationErrorMessage(error, user?.email) : (error as Error).message}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {wrongAccount ? (
              <Button onClick={() => void switchAccount()}>Log out and switch account</Button>
            ) : finished ? null : (
              <Button onClick={() => void accept()} disabled={submitting}>
                {submitting ? "Joining…" : "Accept invitation"}
              </Button>
            )}
            <Button asChild variant={finished ? "default" : "outline"}>
              <Link to="/">Go to home</Link>
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
