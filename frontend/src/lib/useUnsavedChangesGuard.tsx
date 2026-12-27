import { useCallback, useEffect, useRef } from "react";
import { useBlocker } from "react-router-dom";

import { ConfirmDialog } from "@/components/ConfirmDialog";

/**
 * F-23: while `hasUnsavedChanges`, leaving the page (a link, Back, the
 * sidebar) asks first, and a reload or tab close gets the browser's own
 * warning. Call `allowLeave()` right before navigating away after a
 * successful save, so that navigation isn't held up.
 */
export function useUnsavedChangesGuard(hasUnsavedChanges: boolean) {
  const allowLeaveRef = useRef(false);
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) =>
      hasUnsavedChanges && !allowLeaveRef.current && currentLocation.pathname !== nextLocation.pathname,
  );

  useEffect(() => {
    if (!hasUnsavedChanges) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      // Older browsers need returnValue set to show the prompt.
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [hasUnsavedChanges]);

  const allowLeave = useCallback(() => {
    allowLeaveRef.current = true;
  }, []);

  const dialog = (
    <ConfirmDialog
      open={blocker.state === "blocked"}
      onOpenChange={(open) => {
        if (!open && blocker.state === "blocked") blocker.reset();
      }}
      title="Leave without saving?"
      description="Your changes on this page haven't been saved and will be lost."
      confirmLabel="Leave page"
      destructive
      onConfirm={async () => {
        if (blocker.state === "blocked") blocker.proceed();
      }}
    />
  );

  return { allowLeave, dialog };
}
