import type { Job, JobStatus, JobStreamEvent } from "@/api/client";

/** The jobs the UI knows about, kept in step with the backend's event stream. */
export interface JobsState {
  /** Newest first. */
  jobs: Job[];
  /** Sequence number of the last applied event; -1 before the first snapshot. */
  seq: number;
  /** Bumped whenever finished-job history may have changed (for statistics). */
  historyVersion: number;
}

export const initialJobsState: JobsState = { jobs: [], seq: -1, historyVersion: 0 };

const ACTIVE: ReadonlySet<JobStatus> = new Set(["queued", "running"]);

export function isActive(status: JobStatus): boolean {
  return ACTIVE.has(status);
}

/**
 * Jobs read with a plain request, shown until the stream's first snapshot arrives (a stream
 * can take a moment to open, a request does not). Ignored once a snapshot was applied.
 */
export function applyList(state: JobsState, jobs: Job[]): JobsState {
  return state.seq >= 0 ? state : { ...state, jobs };
}

/**
 * Apply one stream event. A snapshot replaces everything; other events older than the state
 * are ignored. File events change no job state here: screens that show files load them.
 */
export function applyEvent(state: JobsState, event: JobStreamEvent): JobsState {
  if (event.type === "snapshot") {
    return { jobs: event.jobs, seq: event.seq, historyVersion: state.historyVersion + 1 };
  }
  if (event.seq <= state.seq) return state;
  switch (event.type) {
    case "job_updated": {
      const job = event.job;
      const index = state.jobs.findIndex((j) => j.id === job.id);
      const previous = index === -1 ? undefined : state.jobs[index];
      const jobs =
        index === -1 ? [job, ...state.jobs] : state.jobs.map((j, i) => (i === index ? job : j));
      const finished = !isActive(job.status) && (!previous || isActive(previous.status));
      return {
        jobs,
        seq: event.seq,
        historyVersion: state.historyVersion + (finished ? 1 : 0),
      };
    }
    case "job_removed":
      return {
        jobs: state.jobs.filter((j) => j.id !== event.job_id),
        seq: event.seq,
        historyVersion: state.historyVersion + 1,
      };
    case "file_updated":
      return { ...state, seq: event.seq };
  }
}

/** Files the job has finished with (converted, skipped, failed or cancelled). */
export function processedFiles(job: Job): number {
  const s = job.summary;
  return s.converted + s.skipped + s.failed + s.cancelled;
}

/** Why a file was skipped, by the job's `skip_reason`. */
export const SKIP_REASONS: Record<string, string> = {
  output_exists: "this engine's Markdown is already there. Turn on Overwrite to convert it again.",
  output_exists_unknown_engine:
    "the Markdown is already there and the app has no record of which engine made it. " +
    "Turn on Overwrite to replace it.",
  variant_exists_unknown_engine:
    "the Markdown is already there from another engine, and so is a file with this " +
    "engine's name for its copy, which the app did not write.",
  variant_name_taken:
    "the Markdown is already there from another engine, and the name for this engine's " +
    "copy belongs to another source file.",
};

export function skipText(reason: string): string {
  return SKIP_REASONS[reason] ?? reason;
}
