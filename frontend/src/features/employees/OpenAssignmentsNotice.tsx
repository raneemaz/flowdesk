import { Link } from "react-router-dom";

import { Button } from "@/components/ui/button";
import type { OpenAssignments } from "@/types/employee";

function plural(count: number, word: string) {
  return `${count.toLocaleString()} open ${word}${count === 1 ? "" : "s"}`;
}

// Shown after someone is deactivated while work is still assigned to
// them. Nothing is reassigned automatically: the spec keeps historical
// ownership with the inactive employee, so the person who deactivated
// them decides who takes over. The links open the task and request
// lists filtered to that person.
export function OpenAssignmentsNotice({
  name,
  membershipId,
  counts,
  onDismiss,
}: {
  name: string;
  membershipId: string;
  counts: OpenAssignments;
  onDismiss?: () => void;
}) {
  if (counts.open_tasks === 0 && counts.open_requests === 0) return null;
  const parts = [
    counts.open_tasks > 0 ? plural(counts.open_tasks, "task") : null,
    counts.open_requests > 0 ? plural(counts.open_requests, "request") : null,
  ].filter(Boolean);
  const assignee = encodeURIComponent(membershipId);
  return (
    <div role="status" className="flex flex-col gap-2 rounded-md border border-border bg-muted/40 p-4 text-sm">
      <p>
        <span className="font-medium">{name}</span> still has {parts.join(" and ")}. They stay assigned to {name} until
        you reassign them.
      </p>
      <div className="flex flex-wrap items-center gap-2">
        {counts.open_tasks > 0 && (
          <Button asChild variant="outline" size="sm">
            <Link to={`/tasks?assignee=${assignee}`}>Review their tasks</Link>
          </Button>
        )}
        {counts.open_requests > 0 && (
          <Button asChild variant="outline" size="sm">
            <Link to={`/requests?assignee=${assignee}`}>Review their requests</Link>
          </Button>
        )}
        {onDismiss && (
          <Button type="button" variant="outline" size="sm" onClick={onDismiss}>
            Dismiss
          </Button>
        )}
      </div>
    </div>
  );
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// The `?assignee=` a notice link carries, if it's a well-formed id.
export function assigneeFromSearch(searchParams: URLSearchParams): string {
  const value = searchParams.get("assignee") ?? "";
  return UUID.test(value) ? value : "";
}
