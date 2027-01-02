import { useCallback, useState } from "react";

import { api } from "../api/client";
import type { JobRecord } from "../api/types";
import { i18n } from "../i18n";
import { sleep } from "../utils/format";

const ACTIVE_STATUSES = new Set([
  "pending",
  "queued",
  "running",
  "starting",
  "in_progress",
]);

const FAILED_STATUSES = new Set(["failed", "error", "cancelled", "canceled"]);

export class JobRunError extends Error {
  job: JobRecord;

  constructor(message: string, job: JobRecord) {
    super(message);
    this.name = "JobRunError";
    this.job = job;
  }
}

export interface JobHandle {
  runJob: (kind: string, target?: unknown) => Promise<JobRecord>;
  pollJob: (id: string) => Promise<JobRecord>;
  job: JobRecord | null;
  running: boolean;
  reset: () => void;
}

export function useJob(pollIntervalMs = 900): JobHandle {
  const [job, setJob] = useState<JobRecord | null>(null);
  const [running, setRunning] = useState(false);

  const pollJob = useCallback(async (id: string): Promise<JobRecord> => {
    let current = await api.getJob(id);
    setJob(current);
    while (ACTIVE_STATUSES.has(String(current.status))) {
      await sleep(pollIntervalMs);
      current = await api.getJob(id);
      setJob(current);
    }
    if (current.error || FAILED_STATUSES.has(String(current.status))) {
      throw new JobRunError(
        current.error || i18n.t("common:job.failed", { kind: current.kind }),
        current,
      );
    }
    return current;
  }, [pollIntervalMs]);

  const runJob = useCallback(
    async (kind: string, target?: unknown): Promise<JobRecord> => {
      setRunning(true);
      setJob(null);
      try {
        const created = await api.createJob(kind, target ?? null);
        const jobId = created.id;
        return await pollJob(jobId);
      } finally {
        setRunning(false);
      }
    },
    [pollJob],
  );

  const reset = useCallback(() => setJob(null), []);

  return { runJob, pollJob, job, running, reset };
}
