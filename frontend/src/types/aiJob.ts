import type { AIReportPublic } from "@/types/aiReport";

// Mirrors backend/openapi.yaml's AIJob schema. POST .../ai-assistant/ask
// and POST .../ai-reports/generate answer 202 with one of these; the
// result is read from GET .../ai-jobs/{job_id} (backend/app/ai_jobs).
export type AIJobStatus = "queued" | "running" | "succeeded" | "failed";

export interface AIJobError {
  status_code: number;
  code: string;
  message: string;
  details: Record<string, string>;
}

export interface AIJob<TResult = AIJobResult> {
  id: string;
  kind: "assistant_answer" | "ai_report";
  status: AIJobStatus;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  result: TResult | null;
  error: AIJobError | null;
}

export interface AIJobResult {
  answer?: string;
  report?: AIReportPublic;
}
