import { useQuery } from "@tanstack/react-query";

import { listEmployees, type ListEmployeesFilters } from "@/api/employees";
import type { EmployeePublic } from "@/types/employee";

// Kept apart from api/employees.ts so it calls listEmployees through the
// module export (tests can stub that one function).
// F-02: every employee matching the filters, fetched a page at a time
// (the API serves at most 100 per page). Used where the whole directory
// is needed - name lookups and assignee/manager pickers - so nobody past
// the 100th is silently left out.
const ALL_EMPLOYEES_PAGE_SIZE = 100;

export async function listAllEmployees(
  organizationId: string,
  filters: Omit<ListEmployeesFilters, "page" | "perPage"> = {},
): Promise<EmployeePublic[]> {
  const first = await listEmployees(organizationId, { ...filters, page: 1, perPage: ALL_EMPLOYEES_PAGE_SIZE });
  const rest = await Promise.all(
    Array.from({ length: Math.max(first.meta.total_pages - 1, 0) }, (_, i) =>
      listEmployees(organizationId, { ...filters, page: i + 2, perPage: ALL_EMPLOYEES_PAGE_SIZE }),
    ),
  );
  return [first, ...rest].flatMap((result) => result.employees);
}

/**
 * F-02: the organization's whole employee directory, shared by every page
 * that shows employee names or offers an employee picker. Replaces the
 * per-page `listEmployees({ perPage: 100 })` calls, which silently left
 * out everyone past the 100th.
 */
export function useEmployeeDirectory(organizationId: string, enabled = true) {
  const query = useQuery({
    queryKey: ["employee-directory", organizationId],
    queryFn: () => listAllEmployees(organizationId),
    enabled: enabled && Boolean(organizationId),
    staleTime: 60_000,
  });
  const employees = query.data ?? [];
  const nameById = new Map(employees.map((employee) => [employee.membership_id, employee.name]));
  return { ...query, employees, nameById };
}
