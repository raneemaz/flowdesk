import { apiFetch, ApiError } from "@/api/client";
import type { AIJob } from "@/types/aiJob";

export function getAIJob(organizationId: string, jobId: string): Promise<AIJob> {
  return apiFetch<AIJob>(`/organizations/${organizationId}/ai-jobs/${jobId}`);
}

export interface WaitForAIJobOptions {
  /** Delay between polls (default 1500 ms). */
  intervalMs?: number;
  /** Give up after this long (default 3 minutes - longer than the
   * backend's queue limit plus job deadline). */
  timeoutMs?: number;
  /** For tests. */
  sleep?: (ms: number) => Promise<void>;
}

export const AI_JOB_TIMEOUT_MESSAGE = "The AI request is taking too long. Please try again.";

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

// AI work runs as a background job on the server (finding F11): poll the
// job until it finishes. A failed job becomes the same ApiError the
// request would have thrown when the work ran inside it, so callers show
// job.error.message exactly like any other API error.
export async function waitForAIJob(
  organizationId: string,
  job: AIJob,
  { intervalMs = 1500, timeoutMs = 180_000, sleep = defaultSleep }: WaitForAIJobOptions = {},
): Promise<AIJob> {
  let current = job;
  let waited = 0;
  while (current.status === "queued" || current.status === "running") {
    if (waited >= timeoutMs) {
      throw new ApiError(0, "AI_JOB_TIMEOUT", AI_JOB_TIMEOUT_MESSAGE, {});
    }
    await sleep(intervalMs);
    waited += intervalMs;
    current = await getAIJob(organizationId, current.id);
  }
  if (current.status === "failed") {
    const error = current.error;
    throw new ApiError(
      error?.status_code ?? 0,
      error?.code ?? "AI_JOB_FAILED",
      error?.message ?? "The AI request failed. Please try again.",
      error?.details ?? {},
    );
  }
  return current;
}
