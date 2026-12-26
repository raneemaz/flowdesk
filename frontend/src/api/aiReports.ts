import { apiFetch, apiFetchWithMeta } from "@/api/client";
import type { AIJob } from "@/types/aiJob";
import type { PaginationMeta } from "@/types/employee";
import type { AIReportPublic } from "@/types/aiReport";

export interface ListAIReportsFilters {
  page?: number;
  perPage?: number;
}

export interface AIReportListResult {
  reports: AIReportPublic[];
  meta: PaginationMeta;
}

export async function listAIReports(
  organizationId: string,
  filters: ListAIReportsFilters = {},
): Promise<AIReportListResult> {
  const params = new URLSearchParams();
  params.set("page", String(filters.page ?? 1));
  params.set("per_page", String(filters.perPage ?? 20));

  const { data, meta } = await apiFetchWithMeta<AIReportPublic[], PaginationMeta>(
    `/organizations/${organizationId}/ai-reports?${params.toString()}`,
  );
  return { reports: data, meta };
}

export function getAIReport(organizationId: string, reportId: string): Promise<AIReportPublic> {
  return apiFetch<AIReportPublic>(`/organizations/${organizationId}/ai-reports/${reportId}`);
}

export interface GenerateAIReportInput {
  period: "last_7_days" | "last_30_days" | "last_90_days" | "current_month" | "previous_month" | "custom";
  period_start?: string;
  period_end?: string;
}

// Manual, on-demand generation (backend/app/ai_reports/routes.py's
// POST .../generate) - alongside, not instead of, FD-059's own weekly
// scheduled job. The server queues the work as an AI job and answers
// 202 at once; a 409 (a report for that exact period already exists)
// or a 429 (busy, or an AI budget used up) is thrown right away, and a
// provider failure (502) arrives as the failed job's error - all as
// ApiError, surfaced by the caller. Poll the job with
// waitForAIJob (api/aiJobs.ts); its result.report is the new report.
export function startAIReportGeneration(
  organizationId: string,
  input: GenerateAIReportInput,
  csrfToken: string,
): Promise<AIJob> {
  return apiFetch<AIJob>(`/organizations/${organizationId}/ai-reports/generate`, {
    method: "POST",
    body: input,
    csrfToken,
  });
}
