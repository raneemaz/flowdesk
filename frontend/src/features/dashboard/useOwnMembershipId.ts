import { useQuery } from "@tanstack/react-query";

import { useAuth } from "@/contexts/AuthContext";
import { listAllEmployees } from "@/features/employees/useEmployeeDirectory";

// The caller's own membership id. GET /organizations returns it on each
// membership; callers pass it as `knownMembershipId`, so normally no
// request is needed. The directory lookup by
// email is only a fallback for a membership without it, and searches
// the whole directory (F-02: it used to search only the first 100, so
// anyone past the 100th employee was never found).
export function useOwnMembershipId(
  organizationId: string,
  enabled: boolean,
  knownMembershipId?: string,
): { data: string | null | undefined } {
  const { user } = useAuth();
  const lookup = useQuery({
    queryKey: ["own-membership-id", organizationId, user?.email],
    queryFn: async () => {
      const employees = await listAllEmployees(organizationId);
      return employees.find((employee) => employee.email === user?.email)?.membership_id ?? null;
    },
    enabled: enabled && !knownMembershipId && Boolean(organizationId) && Boolean(user),
  });
  return { data: knownMembershipId ?? lookup.data };
}
