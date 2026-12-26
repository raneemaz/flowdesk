import { apiFetch } from "@/api/client";
import { waitForAIJob, type WaitForAIJobOptions } from "@/api/aiJobs";
import type { AIJob } from "@/types/aiJob";

// POST .../ai-assistant/ask queues an AI job (202); the answer is the
// finished job's result. No assistant screen exists yet - this is the
// client call a future one uses.
export function startAssistantQuestion(organizationId: string, question: string, csrfToken: string): Promise<AIJob> {
  return apiFetch<AIJob>(`/organizations/${organizationId}/ai-assistant/ask`, {
    method: "POST",
    body: { question },
    csrfToken,
  });
}

export async function askAssistant(
  organizationId: string,
  question: string,
  csrfToken: string,
  options?: WaitForAIJobOptions,
): Promise<string> {
  const job = await startAssistantQuestion(organizationId, question, csrfToken);
  const finished = await waitForAIJob(organizationId, job, options);
  return finished.result?.answer ?? "";
}
