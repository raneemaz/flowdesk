import * as React from "react";

import { cn } from "@/lib/utils";

// F-13: the server refuses free text longer than this (app/limits.py).
export const FREE_TEXT_MAX_LENGTH = 10_000;

export const Textarea = React.forwardRef<HTMLTextAreaElement, React.TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, maxLength = FREE_TEXT_MAX_LENGTH, ...props }, ref) => {
    return (
      <textarea
        className={cn(
          "flex min-h-20 w-full rounded-md border border-border bg-card px-3 py-2 text-sm text-foreground",
          "placeholder:text-foreground/50",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
          "disabled:cursor-not-allowed disabled:opacity-50",
          "aria-invalid:border-destructive",
          className,
        )}
        ref={ref}
        maxLength={maxLength}
        {...props}
      />
    );
  },
);
Textarea.displayName = "Textarea";
