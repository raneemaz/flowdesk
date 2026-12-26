import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { acceptMyInvitation, listMyInvitations } from "@/api/invitations";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/contexts/AuthContext";
import { ROLE_LABELS } from "@/features/employees/constants";
import type { MyInvitation } from "@/types/invitation";

import { invitationErrorMessage, MY_INVITATIONS_QUERY_KEY, useOpenJoinedOrganization } from "./join";

function formatDate(iso: string): string {
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** Invitations sent to the signed-in person's email address, each with
 * an Accept button. Renders nothing when there are none, so it can sit
 * on the home screen for everyone. */
export function PendingInvitations() {
  const { user, csrfToken } = useAuth();
  const openJoined = useOpenJoinedOrganization();
  const [acceptingId, setAcceptingId] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});

  const { data: invitations = [] } = useQuery({
    queryKey: MY_INVITATIONS_QUERY_KEY,
    queryFn: listMyInvitations,
    enabled: Boolean(user),
  });

  if (invitations.length === 0) return null;

  const accept = async (invitation: MyInvitation) => {
    if (!csrfToken) return;
    setAcceptingId(invitation.id);
    setErrors((current) => ({ ...current, [invitation.id]: "" }));
    try {
      const membership = await acceptMyInvitation(invitation.id, csrfToken);
      await openJoined(membership);
    } catch (error) {
      setErrors((current) => ({ ...current, [invitation.id]: invitationErrorMessage(error, user?.email) }));
    } finally {
      setAcceptingId(null);
    }
  };

  return (
    <section aria-labelledby="pending-invitations-heading" className="rounded-md border border-border bg-card p-4 sm:p-6">
      <h2 id="pending-invitations-heading" className="text-lg font-semibold">
        {invitations.length === 1 ? "You've been invited to an organization" : "You've been invited to organizations"}
      </h2>
      <ul className="mt-3 flex flex-col divide-y divide-border">
        {invitations.map((invitation) => (
          <li key={invitation.id} className="flex flex-col gap-2 py-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="font-medium">{invitation.organization.name}</p>
              <p className="text-sm text-foreground/70">
                Join as {ROLE_LABELS[invitation.role] ?? invitation.role}. Expires {formatDate(invitation.expires_at)}.
              </p>
              {errors[invitation.id] && (
                <p role="alert" className="mt-1 text-sm text-destructive">
                  {errors[invitation.id]}
                </p>
              )}
            </div>
            <Button
              onClick={() => void accept(invitation)}
              disabled={acceptingId !== null}
              aria-label={`Accept invitation to ${invitation.organization.name}`}
            >
              {acceptingId === invitation.id ? "Joining…" : "Accept invitation"}
            </Button>
          </li>
        ))}
      </ul>
    </section>
  );
}
