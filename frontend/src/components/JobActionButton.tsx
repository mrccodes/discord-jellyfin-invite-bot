import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { JobRecord } from "../api/types";
import { JobRunError, useJob } from "../hooks/useJob";
import { errorToMessage } from "../utils/format";
import { useToast } from "./ToastProvider";

interface JobActionButtonProps {
  kind: string;
  target?: unknown;
  label: string;
  successMessage?: string;
  disabled?: boolean;
  className?: string;
  inlineError?: boolean;
  onComplete?: (job: JobRecord) => void;
}

export function JobActionButton({
  kind,
  target,
  label,
  successMessage,
  disabled = false,
  className = "btn btn-secondary",
  inlineError = true,
  onComplete,
}: JobActionButtonProps) {
  const { t } = useTranslation("common");
  const { runJob, job, running } = useJob();
  const { pushToast } = useToast();
  const [lastError, setLastError] = useState<string | null>(null);

  const onClick = async () => {
    setLastError(null);
    try {
      const result = await runJob(kind, target);
      pushToast(successMessage || t("job.action.completed", { label }), "success");
      onComplete?.(result);
    } catch (caught) {
      const message = errorToMessage(caught);
      if (caught instanceof JobRunError) {
        onComplete?.(caught.job);
      }
      if (inlineError) setLastError(message);
      pushToast(message, "error");
    }
  };

  const progress =
    typeof job?.progress === "number"
      ? job.progress <= 1
        ? Math.round(job.progress * 100)
        : Math.round(job.progress)
      : null;
  const statusText = job?.status || t("job.action.working");

  return (
    <span className="job-action">
      <button type="button" className={className} onClick={onClick} disabled={disabled || running}>
        {running ? t("job.action.running", { label }) : label}
      </button>
      {running && (
        <span className="job-status" role="status">
          {progress !== null
            ? t("job.action.statusWithProgress", { status: statusText, progress })
            : statusText}
        </span>
      )}
      {lastError && (
        <span className="field-error" role="alert">
          {lastError}
        </span>
      )}
    </span>
  );
}
