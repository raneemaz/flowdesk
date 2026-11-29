import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Check, ChevronDown, Copy, Mail } from "lucide-react";

import { LEGAL_CONTACT_EMAIL } from "@/features/legal/legal";
import { cn } from "@/lib/utils";

// Clicking the address always opens a new email to it: Gmail's compose
// window in a new tab. A plain mailto: link only works when the device has
// a default email app set up - on many computers clicking it does nothing
// at all. The arrow beside the address offers the other ways: Outlook on
// the web, the device's email app, or copying the address.
export function ContactEmail({ subject = "FlowDesk privacy request" }: { subject?: string }) {
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState<"idle" | "done" | "failed">("idle");
  const [position, setPosition] = useState<{ top: number; left: number } | null>(null);
  const wrapperRef = useRef<HTMLSpanElement>(null);
  const menuRef = useRef<HTMLSpanElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);

  const to = encodeURIComponent(LEGAL_CONTACT_EMAIL);
  const su = encodeURIComponent(subject);
  const gmailHref = `https://mail.google.com/mail/?view=cm&fs=1&to=${to}&su=${su}`;
  const options = [
    { label: "Outlook", href: `https://outlook.live.com/mail/0/deeplink/compose?to=${to}&subject=${su}`, external: true },
    { label: "Default email app", href: `mailto:${LEGAL_CONTACT_EMAIL}?subject=${su}`, external: false },
  ];

  // Close on a click outside or Escape (returning focus to the button).
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!wrapperRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  // Placed under the arrow but kept inside the screen: on a phone the
  // address often sits near the right edge, and an overhanging menu would
  // make the page scroll sideways. It follows the arrow on scroll/resize.
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      if (!buttonRef.current) return;
      const rect = buttonRef.current.getBoundingClientRect();
      const width = menuRef.current?.offsetWidth ?? 224;
      const left = Math.min(rect.right - width, window.innerWidth - width - 8);
      setPosition({ top: rect.bottom + 4, left: Math.max(8, left) });
    };
    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
    };
  }, [open]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(LEGAL_CONTACT_EMAIL);
      setCopied("done");
    } catch {
      setCopied("failed");
    }
    window.setTimeout(() => setCopied("idle"), 2000);
  };

  const itemClass =
    "flex w-full items-center gap-2 rounded px-3 py-2 text-left text-sm text-foreground! no-underline! hover:bg-muted focus-visible:bg-muted focus-visible:outline-none";

  return (
    <span ref={wrapperRef}>
      <a
        href={gmailHref}
        target="_blank"
        rel="noopener noreferrer"
        title="Write an email in Gmail"
        className="font-medium text-primary underline underline-offset-2 [overflow-wrap:anywhere]"
      >
        {LEGAL_CONTACT_EMAIL}
        <span className="sr-only"> (opens a new email in Gmail, in a new tab)</span>
      </a>
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="Other ways to email us"
        title="Other ways to email us"
        onClick={() => setOpen((value) => !value)}
        className="ml-0.5 inline-flex cursor-pointer items-center rounded p-0.5 align-middle text-primary hover:bg-muted"
      >
        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden="true" />
      </button>
      {open && (
        <span
          ref={menuRef}
          role="menu"
          aria-label={`Email ${LEGAL_CONTACT_EMAIL}`}
          style={position ?? { visibility: "hidden" }}
          className="fixed z-50 flex w-56 flex-col rounded-md border border-border bg-card p-1 shadow-lg"
        >
          <span className="px-3 pb-1 pt-1.5 text-xs text-muted-foreground">Other ways to email us</span>
          {options.map((option) => (
            <a
              key={option.label}
              role="menuitem"
              href={option.href}
              {...(option.external ? { target: "_blank", rel: "noopener noreferrer" } : {})}
              onClick={() => setOpen(false)}
              className={itemClass}
            >
              <Mail className="size-4 text-muted-foreground" aria-hidden="true" />
              {option.label}
            </a>
          ))}
          <span className="my-1 border-t border-border" />
          <button type="button" role="menuitem" onClick={copy} className={itemClass}>
            {copied === "done" ? (
              <Check className="size-4 text-success" aria-hidden="true" />
            ) : (
              <Copy className="size-4 text-muted-foreground" aria-hidden="true" />
            )}
            {copied === "done" ? "Copied" : copied === "failed" ? "Couldn’t copy – select the address" : "Copy address"}
          </button>
        </span>
      )}
    </span>
  );
}
