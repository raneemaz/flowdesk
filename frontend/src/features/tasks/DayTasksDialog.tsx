import { useInfiniteQuery } from "@tanstack/react-query";

import { ApiError } from "@/api/client";
import { listTasks } from "@/api/tasks";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { STATUS_LABELS } from "@/features/tasks/constants";
import type { TaskPublic } from "@/types/task";

const PAGE_SIZE = 50;

interface DayTasksDialogProps {
  organizationId: string;
  /** The day shown, as YYYY-MM-DD; null closes the dialog. */
  day: string | null;
  /** The day's full count from the calendar, shown before the list loads. */
  total: number;
  onClose: () => void;
  onOpenTask: (task: TaskPublic) => void;
}

// F-02: every task due on one day, a page at a time. The calendar cell
// only has room for a few, so "+N more" opens this.
export function DayTasksDialog({ organizationId, day, total, onClose, onOpenTask }: DayTasksDialogProps) {
  const query = useInfiniteQuery({
    queryKey: ["tasks", organizationId, "day", day],
    queryFn: ({ pageParam }) =>
      listTasks(organizationId, { dueDateFrom: day!, dueDateTo: day!, page: pageParam, perPage: PAGE_SIZE }),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.meta.page < last.meta.total_pages ? last.meta.page + 1 : undefined),
    enabled: Boolean(organizationId && day),
  });
  const tasks = query.data?.pages.flatMap((page) => page.tasks) ?? [];
  const count = query.data?.pages[0]?.meta.total ?? total;
  const dayLabel = day
    ? new Date(`${day}T00:00:00`).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })
    : "";

  return (
    <Dialog open={day !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Tasks due {dayLabel}</DialogTitle>
          <DialogDescription>
            {count} {count === 1 ? "task" : "tasks"}
            {tasks.length > 0 && tasks.length < count ? `, showing ${tasks.length}` : ""}
          </DialogDescription>
        </DialogHeader>
        {query.isPending && <p className="text-sm text-foreground/70">Loading tasks…</p>}
        {query.isError && (
          <p role="alert" className="text-sm text-destructive">
            {query.error instanceof ApiError ? query.error.message : "Something went wrong loading the tasks."}
          </p>
        )}
        <ul className="flex flex-col gap-1.5">
          {tasks.map((task) => (
            <li key={task.id}>
              <button
                type="button"
                onClick={() => onOpenTask(task)}
                className="flex w-full cursor-pointer items-center justify-between gap-3 rounded-md border border-border px-3 py-2 text-left text-sm hover:bg-card"
              >
                <span className={task.status === "cancelled" ? "line-through opacity-70" : ""}>{task.title}</span>
                <span className="shrink-0 text-xs text-foreground/70">{STATUS_LABELS[task.status]}</span>
              </button>
            </li>
          ))}
        </ul>
        {query.hasNextPage && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void query.fetchNextPage()}
            disabled={query.isFetchingNextPage}
          >
            {query.isFetchingNextPage ? "Loading…" : "Show more"}
          </Button>
        )}
      </DialogContent>
    </Dialog>
  );
}
