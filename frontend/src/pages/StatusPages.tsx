import { useEffect, type ReactNode } from "react";
import { isRouteErrorResponse, Link, useRouteError } from "react-router-dom";

import { Logo } from "@/components/Logo";
import { Button } from "@/components/ui/button";
import { reportError } from "@/lib/errorTracking";

// F-08: what an unknown URL or a page that crashed shows, in place of
// React Router's developer screen. Both work logged in or out: "/"
// sends a logged-out visitor on to the log-in page.

function StatusLayout({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-8 bg-background px-4 py-10 text-foreground">
      <Logo size={36} />
      <div className="w-full max-w-sm rounded-md border border-border bg-card p-4 shadow-sm sm:p-6">
        <h1 className="mb-3 text-xl font-semibold">{title}</h1>
        {children}
      </div>
    </main>
  );
}

export function NotFoundPage() {
  return (
    <StatusLayout title="Page not found">
      <p className="mb-6 text-sm leading-6 text-foreground/80">
        There's nothing at this address. The link may be mistyped, or the page may have moved.
      </p>
      <Link to="/" className="text-sm font-medium text-primary hover:underline">
        Go to FlowDesk
      </Link>
    </StatusLayout>
  );
}

export function RouteErrorPage() {
  const error = useRouteError();
  const isNotFound = isRouteErrorResponse(error) && error.status === 404;

  // The details go to the console and, when error tracking is on, to
  // Sentry (F-05); the page itself shows no stack or message. Errors a
  // route catches never reach the SDK's own global handler.
  useEffect(() => {
    if (isNotFound) return;
    console.error(error);
    reportError(error);
  }, [error, isNotFound]);

  if (isNotFound) return <NotFoundPage />;
  return (
    <StatusLayout title="Something went wrong">
      <p className="mb-6 text-sm leading-6 text-foreground/80">
        This page couldn't be shown. Reloading usually fixes it, especially right after FlowDesk was updated. Anything
        you saved is safe.
      </p>
      <div className="flex flex-wrap items-center gap-4">
        <Button type="button" onClick={() => window.location.reload()}>
          Reload the page
        </Button>
        <a href="/" className="text-sm font-medium text-primary hover:underline">
          Go to FlowDesk
        </a>
      </div>
    </StatusLayout>
  );
}
