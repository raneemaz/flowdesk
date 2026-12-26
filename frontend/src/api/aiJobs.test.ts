import { afterEach, describe, expect, it, vi } from "vitest";

import { askAssistant } from "@/api/aiAssistant";
import { AI_JOB_TIMEOUT_MESSAGE, waitForAIJob } from "@/api/aiJobs";
import type { AIJob } from "@/types/aiJob";

const QUEUED: AIJob = {
  id: "job-1",
  kind: "assistant_answer",
  status: "queued",
  created_at: "2026-01-12T06:00:00Z",
  started_at: null,
  finished_at: null,
  result: null,
  error: null,
};

function envelope(data: unknown, status = 200) {
  return { status, json: () => Promise.resolve({ success: true, message: "ok", data }) };
}

const noSleep = () => Promise.resolve();

describe("waitForAIJob", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("polls the job until it succeeds and returns it", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(envelope({ ...QUEUED, status: "running" }))
      .mockResolvedValueOnce(envelope({ ...QUEUED, status: "succeeded", result: { answer: "42" } }));
    vi.stubGlobal("fetch", fetchMock);

    const job = await waitForAIJob("org-1", QUEUED, { sleep: noSleep });

    expect(job.result).toEqual({ answer: "42" });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toContain("/organizations/org-1/ai-jobs/job-1");
  });

  it("does not poll a job that has already finished", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const job = await waitForAIJob("org-1", { ...QUEUED, status: "succeeded", result: { answer: "done" } });

    expect(job.result?.answer).toBe("done");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("throws the failed job's error as an ApiError", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        envelope({
          ...QUEUED,
          status: "failed",
          error: {
            status_code: 502,
            code: "AI_ASSISTANT_FAILED",
            message: "The assistant could not answer that question.",
            details: { reason: "upstream_provider_error" },
          },
        }),
      ),
    );

    await expect(waitForAIJob("org-1", QUEUED, { sleep: noSleep })).rejects.toMatchObject({
      name: "ApiError",
      status: 502,
      code: "AI_ASSISTANT_FAILED",
      message: "The assistant could not answer that question.",
    });
  });

  it("gives up after the timeout", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(envelope(QUEUED)));

    await expect(
      waitForAIJob("org-1", QUEUED, { sleep: noSleep, intervalMs: 1000, timeoutMs: 3000 }),
    ).rejects.toMatchObject({ code: "AI_JOB_TIMEOUT", message: AI_JOB_TIMEOUT_MESSAGE });
  });
});

describe("askAssistant", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("queues the question and returns the finished job's answer", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(envelope(QUEUED, 202))
      .mockResolvedValueOnce(envelope({ ...QUEUED, status: "succeeded", result: { answer: "3 tasks." } }));
    vi.stubGlobal("fetch", fetchMock);

    const answer = await askAssistant("org-1", "How many tasks?", "csrf-abc", { sleep: noSleep });

    expect(answer).toBe("3 tasks.");
    const [url, options] = fetchMock.mock.calls[0];
    expect(url).toContain("/organizations/org-1/ai-assistant/ask");
    expect(options.method).toBe("POST");
    expect(options.headers["X-CSRF-Token"]).toBe("csrf-abc");
    expect(JSON.parse(options.body)).toEqual({ question: "How many tasks?" });
  });
});
