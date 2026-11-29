import { ExternalLink, FileText, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";

import { ContactEmail } from "@/features/legal/LegalDocument";
import { LEGAL_UPDATED } from "@/features/legal/legal";

const DOCUMENTS = [
  {
    to: "/privacy",
    title: "Privacy Policy",
    description: "What data FlowDesk collects, who it’s shared with, how long it’s kept, and your rights.",
    Icon: ShieldCheck,
  },
  {
    to: "/terms",
    title: "Terms of Service",
    description: "The rules for using FlowDesk, and what you can expect from us.",
    Icon: FileText,
  },
];

// Settings > Legal - available to every role. The documents open in a new
// tab so the reader keeps their place in the app.
export function LegalSettings() {
  return (
    <section className="flex flex-col gap-5 rounded-md border border-border bg-card p-4 sm:p-6" aria-labelledby="legal-heading">
      <div>
        <h2 id="legal-heading" className="text-lg font-medium">
          Privacy and terms
        </h2>
        <p className="text-sm text-muted-foreground">Last updated {LEGAL_UPDATED}.</p>
      </div>

      <ul className="flex flex-col divide-y divide-border rounded-md border border-border">
        {DOCUMENTS.map(({ to, title, description, Icon }) => (
          <li key={to}>
            <Link
              to={to}
              target="_blank"
              rel="noopener noreferrer"
              className="group flex items-start gap-3 p-4 hover:bg-muted/60 focus-visible:bg-muted/60"
            >
              <Icon className="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="flex items-center gap-1.5 font-medium group-hover:underline">
                  {title}
                  <ExternalLink className="size-3.5 text-muted-foreground" aria-hidden="true" />
                  <span className="sr-only">(opens in a new tab)</span>
                </span>
                <span className="text-sm text-muted-foreground">{description}</span>
              </span>
            </Link>
          </li>
        ))}
      </ul>

      <p className="text-sm text-muted-foreground [&_a]:text-primary [&_a]:underline">
        To ask for a copy of your data, have it corrected or deleted, or for any privacy question, email <ContactEmail />.
      </p>
    </section>
  );
}
