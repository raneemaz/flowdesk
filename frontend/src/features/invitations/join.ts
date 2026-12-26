import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";

import { ApiError } from "@/api/client";
import { ORGANIZATIONS_QUERY_KEY, useOrganization } from "@/contexts/OrganizationContext";
import type { MembershipPublic } from "@/types/organization";

export const MY_INVITATIONS_QUERY_KEY = ["invitations", "mine"] as const;

/** After an invitation is accepted: reload the organization list, open
 * the new organization and go to its overview. */
export function useOpenJoinedOrganization() {
  const queryClient = useQueryClient();
  const { switchOrganization } = useOrganization();
  const navigate = useNavigate();

  return useCallback(
    async (membership: MembershipPublic) => {
      await queryClient.invalidateQueries({ queryKey: ORGANIZATIONS_QUERY_KEY });
      await queryClient.invalidateQueries({ queryKey: MY_INVITATIONS_QUERY_KEY });
      switchOrganization(membership.organization.id);
      navigate("/", { replace: true });
    },
    [queryClient, switchOrganization, navigate],
  );
}

/** Plain-language reason an invitation couldn't be accepted, and what
 * to do about it. */
export function invitationErrorMessage(error: unknown, signedInEmail?: string): string {
  if (!(error instanceof ApiError)) return "Something went wrong. Please try again.";
  switch (error.code) {
    case "INVITATION_EMAIL_MISMATCH":
      return `This invitation was sent to a different email address${
        signedInEmail ? ` than ${signedInEmail}` : ""
      }. Log out, then sign in with the address the invitation was sent to.`;
    case "INVITATION_EXPIRED":
      return "This invitation has expired. Ask the person who invited you to send a new one.";
    case "INVITATION_CANCELLED":
      return "This invitation was cancelled. Ask the person who invited you if you should still join.";
    case "INVITATION_ALREADY_ACCEPTED":
      return "This invitation has already been accepted.";
    case "ALREADY_A_MEMBER":
      return "You're already a member of this organization.";
    case "INVITATION_NOT_FOUND":
      return "This invitation link isn't valid. Check that you opened the whole link from the email.";
    default:
      return error.message;
  }
}
