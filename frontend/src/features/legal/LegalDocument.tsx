import { useEffect, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";

import { Logo } from "@/components/Logo";
import { LEGAL_CONTACT_EMAIL } from "@/features/legal/legal";

export type LegalSection = { id: string; heading: string; body: ReactNode };

// Shared frame for the Privacy Policy and Terms: a contents list (the
// sections really are a reading order, so they're numbered) and a
// readable single column. Public pages - no sign-in needed.
export function LegalDocument({
  title,
  updated,
  intro,
  sections,
  other,
}: {
  title: string;
  updated: string;
  intro: ReactNode;
  sections: LegalSection[];
  other: { to: string; label: string };
}) {
  const { pathname, hash } = useLocation();

  // The links to these pages sit at the bottom of the landing page and the
  // sign-up form, and the browser keeps that scroll position across a
  // client-side navigation - so start each document at its top. A link to
  // a specific section (/privacy#your-rights) jumps to that section instead.
  useEffect(() => {
    if (hash) {
      document.getElementById(hash.slice(1))?.scrollIntoView();
    } else {
      window.scrollTo(0, 0);
    }
  }, [pathname, hash]);

  useEffect(() => {
    const previous = document.title;
    document.title = `${title} · FlowDesk`;
    return () => {
      document.title = previous;
    };
  }, [title]);

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="border-b border-border">
        <div className="mx-auto flex max-w-3xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
          <Link to="/welcome" aria-label="FlowDesk home">
            <Logo />
          </Link>
          <Link to={other.to} className="text-sm font-medium text-primary hover:underline">
            {other.label}
          </Link>
        </div>
      </header>

      <main className="mx-auto max-w-3xl px-4 py-10 sm:px-6 sm:py-14">
        <h1 className="text-3xl font-bold tracking-[-0.02em] sm:text-4xl">{title}</h1>
        <p className="mt-2 text-sm text-muted-foreground">Last updated {updated}</p>
        <div className="mt-6 max-w-prose space-y-4 leading-7 text-foreground/85">{intro}</div>

        <nav aria-label="Contents" className="mt-8 rounded-md border border-border bg-card p-4 sm:p-5">
          <h2 className="text-sm font-semibold">Contents</h2>
          <ol className="mt-3 list-decimal gap-x-8 pl-5 text-sm sm:columns-2 [&>li]:mb-1.5 [&>li]:break-inside-avoid">
            {sections.map((section) => (
              <li key={section.id}>
                <a href={`#${section.id}`} className="text-primary hover:underline">
                  {section.heading}
                </a>
              </li>
            ))}
          </ol>
        </nav>

        <ol className="mt-10 space-y-10">
          {sections.map((section, index) => (
            <li key={section.id} id={section.id} className="scroll-mt-6">
              <h2 className="text-xl font-semibold tracking-[-0.01em]">
                <span className="mr-2 text-muted-foreground">{index + 1}.</span>
                {section.heading}
              </h2>
              <div className="mt-3 max-w-prose space-y-3 leading-7 text-foreground/85 [&_a]:text-primary [&_a]:underline [&_li]:pl-1 [&_ul]:list-disc [&_ul]:space-y-1.5 [&_ul]:pl-5">
                {section.body}
              </div>
            </li>
          ))}
        </ol>
      </main>

      <footer className="border-t border-border">
        <div className="mx-auto flex max-w-3xl flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-6 text-sm text-foreground/60 sm:px-6">
          <span>© {new Date().getFullYear()} FlowDesk</span>
          <LegalLinks />
        </div>
      </footer>
    </div>
  );
}

export function LegalLinks({ className = "" }: { className?: string }) {
  return (
    <span className={`flex gap-4 ${className}`}>
      <Link to="/privacy" className="hover:text-foreground hover:underline">
        Privacy Policy
      </Link>
      <Link to="/terms" className="hover:text-foreground hover:underline">
        Terms
      </Link>
    </span>
  );
}

export function ContactEmail() {
  if (!LEGAL_CONTACT_EMAIL) {
    // Visible on purpose: a policy without a working contact isn't ready to publish.
    return <strong>[contact email not set: VITE_LEGAL_CONTACT_EMAIL]</strong>;
  }
  return <a href={`mailto:${LEGAL_CONTACT_EMAIL}`}>{LEGAL_CONTACT_EMAIL}</a>;
}
