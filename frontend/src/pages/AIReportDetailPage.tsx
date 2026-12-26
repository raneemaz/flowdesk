import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";

import { ApiError } from "@/api/client";
import { getAIReport } from "@/api/aiReports";
import { Button } from "@/components/ui/button";
import { useOrganization } from "@/contexts/OrganizationContext";
import type { AIReportPublic } from "@/types/aiReport";

// Plain text, not PDF - every figure in this report already comes
// from `report.summary`'s own real-data narrative (FR-042), so this
// just renders the same facts/recommendations split the page itself
// shows, as a file the viewer can save or forward. No new backend
// endpoint or dependency needed for it.
const NARRATIVE_WITHHELD_TEXT =
  "This report was written before financial figures were kept in a separate section, so its narrative is only available to roles with access to financial reports.";

// Sections the backend withheld from this viewer arrive as null (see
// types/aiReport.ts) and are left out rather than shown blank.
function reportSections(report: AIReportPublic): { title: string; text: string }[] {
  const sections: { title: string; text: string | null }[] = [
    { title: "Business overview", text: report.summary.business_overview },
    { title: "Employee productivity", text: report.summary.employee_productivity },
    { title: "Financial overview", text: report.finance_redacted ? null : report.summary.financial_overview },
    { title: "Operational problems", text: report.summary.operational_problems },
  ];
  return sections.filter((section): section is { title: string; text: string } => section.text !== null);
}

function missingData(report: AIReportPublic): string[] {
  return [...report.summary.missing_data, ...(report.finance_redacted ? [] : (report.summary.financial_missing_data ?? []))];
}

function allRecommendations(report: AIReportPublic): string[] {
  return [...report.recommendations, ...(report.finance_redacted ? [] : (report.summary.financial_recommendations ?? []))];
}

function buildReportText(report: AIReportPublic): string {
  const lines = [
    `FlowDesk AI Report: ${report.period_start} to ${report.period_end}`,
    `Generated ${report.generated_at} (${report.model})`,
    "",
  ];
  if (report.narrative_withheld) {
    lines.push(NARRATIVE_WITHHELD_TEXT, "");
  }
  for (const section of reportSections(report)) {
    lines.push(section.title.toUpperCase(), section.text, "");
  }
  const missing = missingData(report);
  if (missing.length > 0) {
    lines.push("MISSING DATA", ...missing.map((item) => `- ${item}`), "");
  }
  const recommendations = allRecommendations(report);
  if (!report.narrative_withheld) {
    lines.push(
      "RECOMMENDATIONS (AI-generated suggestions, not verified facts - review before acting on them)",
      ...(recommendations.length > 0 ? recommendations.map((item) => `- ${item}`) : ["No recommendations for this period."]),
    );
  }
  return lines.join("\n");
}

function downloadReport(report: AIReportPublic) {
  const blob = new Blob([buildReportText(report)], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `flowdesk-ai-report-${report.period_start}-to-${report.period_end}.txt`;
  link.click();
  URL.revokeObjectURL(url);
}

// FD-060. FR-042's reliability requirements, directly satisfied by
// this page's own layout rather than left to chance: "always show the
// reporting period" (the header below), "identify missing data" (the
// callout, rendered only when the AI actually named a gap - never a
// fabricated "nothing missing"), and "clearly separate facts from
// AI-generated recommendations" - the four factual sections render as
// plain prose; Recommendations gets its own visually distinct,
// explicitly labeled "AI-generated suggestions, not verified facts"
// section, so a reader never has to guess which half of the page is
// an opinion.
export function AIReportDetailPage() {
  const { reportId } = useParams<{ reportId: string }>();
  const { activeMembership } = useOrganization();
  const organizationId = activeMembership?.organization.id ?? "";

  const { data: report, isPending, isError, error } = useQuery({
    queryKey: ["ai-report", organizationId, reportId],
    queryFn: () => getAIReport(organizationId, reportId!),
    enabled: Boolean(organizationId && reportId),
  });

  if (isPending) {
    return (
      <div className="px-4 py-6 sm:px-6 sm:py-8 lg:px-10">
        <p className="text-sm text-foreground/70">Loading report…</p>
      </div>
    );
  }

  if (isError || !report) {
    return (
      <div className="px-4 py-6 sm:px-6 sm:py-8 lg:px-10">
        <div className="flex max-w-3xl flex-col gap-4">
          <p role="alert" className="text-sm text-destructive">
            {error instanceof ApiError ? error.message : "AI report not found."}
          </p>
          <Link to="/ai-reports" className="text-sm font-medium text-primary hover:underline">
            Back to AI Reports
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="px-4 py-6 sm:px-6 sm:py-8 lg:px-10">
      <div className="flex max-w-3xl flex-col gap-6">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <div>
            <h1 className="text-2xl font-semibold">
              {report.period_start} to {report.period_end}
            </h1>
            <p className="text-sm text-foreground/70">
              Generated {report.generated_at} · {report.model}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <Button type="button" variant="outline" size="sm" onClick={() => downloadReport(report)}>
              Download
            </Button>
            <Link to="/ai-reports" className="text-sm font-medium text-primary hover:underline">
              All reports
            </Link>
          </div>
        </div>

        {report.narrative_withheld && (
          <p role="note" className="rounded-md border border-border bg-card p-4 text-sm text-foreground/70">
            {NARRATIVE_WITHHELD_TEXT}
          </p>
        )}

        {reportSections(report).map((section) => (
          <ReportSection key={section.title} title={section.title} text={section.text} />
        ))}

        {missingData(report).length > 0 && (
          <section className="flex flex-col gap-2 rounded-md border border-border bg-card p-4">
            <h2 className="text-sm font-medium text-foreground/70">Missing data</h2>
            <ul className="list-inside list-disc text-sm text-foreground/70">
              {missingData(report).map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ul>
          </section>
        )}

        {!report.narrative_withheld && <section className="flex flex-col gap-2 rounded-md border-2 border-dashed border-primary/50 bg-primary/5 p-4">
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold">Recommendations</h2>
            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">
              Advisory
            </span>
          </div>
          <p className="text-xs text-foreground/60">
            These are the AI's own suggested actions, not verified facts - review before acting on them.
          </p>
          {allRecommendations(report).length === 0 ? (
            <p className="text-sm text-foreground/70">No recommendations for this period.</p>
          ) : (
            <ul className="list-inside list-disc text-sm">
              {allRecommendations(report).map((recommendation, index) => (
                <li key={index}>{recommendation}</li>
              ))}
            </ul>
          )}
        </section>}
      </div>
    </div>
  );
}

function ReportSection({ title, text }: { title: string; text: string }) {
  return (
    <section className="flex flex-col gap-1 rounded-md border border-border bg-card p-4">
      <h2 className="text-sm font-medium text-foreground/70">{title}</h2>
      <p className="text-sm">{text}</p>
    </section>
  );
}
