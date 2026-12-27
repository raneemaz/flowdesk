import { useEffect, useState } from "react";

import { onConnectionChange } from "@/api/client";
import { queryClient } from "@/lib/queryClient";

const RETRY_EVERY_MS = 10_000;

// F-10: one notice while the server isn't answering, instead of every
// panel failing on its own. Retries the page's data until a reply comes
// back, then disappears.
export function ConnectionBanner() {
  const [reachable, setReachable] = useState(true);

  useEffect(() => onConnectionChange(setReachable), []);

  useEffect(() => {
    if (reachable) return;
    const timer = setInterval(() => {
      void queryClient.refetchQueries({ type: "active" });
    }, RETRY_EVERY_MS);
    return () => clearInterval(timer);
  }, [reachable]);

  if (reachable) return null;
  return (
    <div role="status" className="border-b border-warning/40 bg-warning/10 px-4 py-2 text-center text-sm text-foreground">
      Can't reach FlowDesk. Retrying…
    </div>
  );
}
