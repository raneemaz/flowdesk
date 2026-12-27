import { useInfiniteQuery, type QueryKey } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import type { PaginationMeta } from "@/types/employee";

/**
 * F-02: a list read a page at a time, with "Show more" for the rest.
 * Replaces single fetches of "page 1, 100 per page", which silently
 * dropped everything after the 100th item (for oldest-first lists such
 * as comments, that meant the newest ones).
 */
export function usePagedList<T>(
  queryKey: QueryKey,
  fetchPage: (page: number) => Promise<{ items: T[]; meta: PaginationMeta }>,
  enabled: boolean,
) {
  const query = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.meta.page < last.meta.total_pages ? last.meta.page + 1 : undefined),
    enabled,
  });
  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  const total = query.data?.pages[0]?.meta.total ?? 0;
  return { ...query, items, total };
}

export function ShowMoreButton({
  list,
  noun,
}: {
  list: { hasNextPage: boolean; isFetchingNextPage: boolean; fetchNextPage: () => unknown; items: unknown[]; total: number };
  noun: string;
}) {
  if (!list.hasNextPage) return null;
  return (
    <Button
      type="button"
      variant="outline"
      size="sm"
      className="self-start"
      onClick={() => void list.fetchNextPage()}
      disabled={list.isFetchingNextPage}
    >
      {list.isFetchingNextPage ? "Loading…" : `Show more ${noun} (${list.items.length} of ${list.total})`}
    </Button>
  );
}
