import { analyticsExportUrl, type AnalyticsExportSection, type PeriodFilter } from "@/api/analytics";
import { Button } from "@/components/ui/button";

// F-14 (FR-035): CSV and PDF downloads of one Analytics section, for the
// period on screen. Rendered only where that section itself is shown,
// so the links follow the same role gates; the backend checks again.
export function ExportLinks({
  organizationId,
  section,
  filter,
  label,
}: {
  organizationId: string;
  section: AnalyticsExportSection;
  filter: PeriodFilter | null;
  label: string;
}) {
  // A half-entered custom range has no period to export yet.
  if (!organizationId || filter === null) return null;
  return (
    <div className="flex gap-2">
      <Button asChild variant="outline" size="sm">
        <a href={analyticsExportUrl(organizationId, section, filter, "csv")} download aria-label={`Export ${label} as CSV`}>
          Export CSV
        </a>
      </Button>
      <Button asChild variant="outline" size="sm">
        <a href={analyticsExportUrl(organizationId, section, filter, "pdf")} download aria-label={`Export ${label} as PDF`}>
          Export PDF
        </a>
      </Button>
    </div>
  );
}
