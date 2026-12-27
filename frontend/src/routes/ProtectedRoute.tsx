import { Navigate, Outlet, useLocation } from "react-router-dom";

import { useAuth } from "@/contexts/AuthContext";

// Route visibility is never the real security boundary (spec Section
// 7's "hiding a button in the UI is never a security control", applied
// here to whole pages) - every protected page's own data still comes
// from endpoints the backend independently authenticates and
// authorizes. This component only spares a logged-out user from seeing
// a page that would just immediately 401 anyway.
export function ProtectedRoute() {
  const { status } = useAuth();
  const location = useLocation();

  if (status === "loading") {
    return (
      <main className="flex min-h-screen items-center justify-center bg-background text-foreground">
        <p className="text-sm text-foreground/70">Loading…</p>
      </main>
    );
  }

  if (status === "unreachable") {
    // F-10: the server didn't answer, so whether there's a session is
    // unknown. AuthProvider keeps checking; don't send them to log in.
    return (
      <main className="flex min-h-screen items-center justify-center bg-background px-4 text-foreground">
        <p role="status" className="max-w-sm text-center text-sm text-foreground/80">
          Can't reach FlowDesk. Retrying… Check your connection; this page will continue once the server answers.
        </p>
      </main>
    );
  }

  if (status === "unauthenticated") {
    // A signed-out visit to the front door shows the public landing page;
    // any deeper link goes to login and comes back afterwards.
    if (location.pathname === "/") return <Navigate to="/welcome" replace />;
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  return <Outlet />;
}
