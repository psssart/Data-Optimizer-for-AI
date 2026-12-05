import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  CircleDashed,
  Columns2,
  Loader2,
  SkipForward,
  Trash2,
  WifiOff,
  XCircle,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import {
  call,
  describeError,
  type ApiClient,
  type Job,
  type JobFile,
  type JobFileStatus,
  type JobStatus,
} from "@/api/client";
import { useBackend } from "@/backend/BackendContext";
import { QualityBadge } from "@/components/QualityBadge";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { useJobs } from "@/jobs/JobsContext";
import { isActive, processedFiles } from "@/jobs/state";
import { baseName, formatDuration, plural } from "@/lib/format";
import { cn } from "@/lib/utils";

import { PROFILES } from "./ConversionScreen";

const JOB_STATUS: Record<JobStatus, { label: string; className: string }> = {
  queued: { label: "queued", className: "bg-secondary text-secondary-foreground" },
  running: { label: "running", className: "bg-sky-600 text-white" },
  completed: { label: "completed", className: "bg-emerald-600 text-white" },
  cancelled: { label: "cancelled", className: "bg-muted text-muted-foreground" },
  failed: { label: "failed", className: "bg-destructive text-white" },
  interrupted: { label: "interrupted", className: "bg-amber-500 text-white" },
};

export function QueueScreen({ onPreview }: { onPreview: (output: string, file: string) => void }) {
  const { client } = useBackend();
  const { jobs, seq, connection, connectionError } = useJobs();
  const active = jobs.filter((j) => isActive(j.status)).length;

  return (
    <div className="flex max-w-4xl flex-col gap-4">
      <ScreenHeader
        title="Processing Queue"
        description={
          jobs.length === 0
            ? "Jobs run one at a time, in order."
            : `${plural(jobs.length, "job")}, ${active} active. Jobs run one at a time, in order.`
        }
        actions={
          client &&
          connection !== "open" && (
            <Badge variant="outline" className="gap-1" title={connectionError ?? undefined}>
              <WifiOff className="size-3" /> reconnecting…
            </Badge>
          )
        }
      />
      {!client && <p className="text-sm text-muted-foreground">Waiting for the backend…</p>}
      {client && seq < 0 && <Loader2 className="animate-spin text-muted-foreground" />}
      {client && seq >= 0 && jobs.length === 0 && (
        <p className="text-sm text-muted-foreground">
          No jobs yet. Scan a folder in File Explorer and press Convert.
        </p>
      )}
      {client &&
        jobs.map((job) => <JobCard key={job.id} job={job} client={client} onPreview={onPreview} />)}
    </div>
  );
}

function JobCard({
  job,
  client,
  onPreview,
}: {
  job: Job;
  client: ApiClient;
  onPreview: (output: string, file: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const status = JOB_STATUS[job.status];
  const s = job.summary;
  const done = processedFiles(job);
  const active = isActive(job.status);
  const options = job.options;
  const Chevron = expanded ? ChevronDown : ChevronRight;

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setBusy(false);
    }
  }

  const cancel = () =>
    act(() =>
      call(client.POST("/api/v1/jobs/{job_id}/cancel", { params: { path: { job_id: job.id } } })),
    );
  const remove = () =>
    act(async () => {
      const { error, response } = await client.DELETE("/api/v1/jobs/{job_id}", {
        params: { path: { job_id: job.id } },
      });
      if (!response.ok) {
        throw new Error(error ? describeError(error) : `HTTP ${response.status}`);
      }
    });

  return (
    <Card className="gap-3 py-4">
      <CardHeader className="flex flex-wrap items-center gap-2 px-4">
        <Badge className={status.className}>
          {job.cancel_requested && active ? "cancelling…" : status.label}
        </Badge>
        <span className="font-medium" title={`${job.input_root} → ${job.output_root}`}>
          {baseName(job.input_root)}
          <span className="font-normal text-muted-foreground"> → {baseName(job.output_root)}</span>
        </span>
        <span className="text-xs text-muted-foreground">
          {options.engine}
          {options.fallback_engines.length > 0 &&
            ` (fallback: ${options.fallback_engines.join(", ")})`}
          {" · "}
          {PROFILES[options.convert.profile].label}
          {" · "}
          {formatTime(job.created_at)}
        </span>
        <div className="ml-auto flex gap-2">
          {active && (
            <Button
              variant="outline"
              size="sm"
              onClick={cancel}
              disabled={busy || job.cancel_requested}
            >
              <Ban />
              Cancel
            </Button>
          )}
          {!active && (
            <Button
              variant="ghost"
              size="sm"
              onClick={remove}
              disabled={busy}
              title="Remove from history (files are kept)"
            >
              <Trash2 />
              Remove
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="grid gap-2 px-4 text-sm">
        <div className="flex items-center gap-3">
          <Progress value={s.total ? (done / s.total) * 100 : 0} className="flex-1" />
          <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
            {done} / {s.total}
          </span>
        </div>

        {job.current && job.status === "running" && (
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="size-3 shrink-0 animate-spin" />
            <span className="truncate font-mono">{job.current.relative_path}</span>
            {job.current.engine_id && job.current.engine_id !== options.engine && (
              <Badge variant="outline">{job.current.engine_id}</Badge>
            )}
            <span className="ml-auto shrink-0 tabular-nums">
              {job.current.total
                ? `page ${job.current.current} / ${job.current.total}`
                : (job.current.message ?? "")}
            </span>
          </div>
        )}

        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
          <Count n={s.converted} label="converted" className="text-emerald-600" />
          <Count n={s.skipped} label="skipped" />
          <Count n={s.failed} label="failed" className="text-destructive" />
          <Count n={s.cancelled} label="cancelled" />
          <Count n={s.fallbacks} label="used a fallback engine" className="text-amber-600" />
          {s.pages > 0 && <span className="text-muted-foreground">{plural(s.pages, "page")}</span>}
          {job.finished_at && job.started_at && (
            <span className="text-muted-foreground">
              {formatDuration(Date.parse(job.finished_at) - Date.parse(job.started_at))}
            </span>
          )}
        </div>

        {job.error && (
          <Alert variant={job.status === "failed" ? "destructive" : "default"}>
            <AlertTriangle />
            <AlertTitle>
              {job.status === "interrupted" ? "Interrupted" : "The job could not run"}
            </AlertTitle>
            <AlertDescription className="whitespace-pre-wrap">{job.error}</AlertDescription>
          </Alert>
        )}
        {error && <p className="text-xs text-destructive">{error}</p>}
        {job.report_path && (
          <p className="truncate text-xs text-muted-foreground" title={job.report_path}>
            Report: <span className="font-mono select-text">{job.report_path}</span>
          </p>
        )}

        <button
          type="button"
          onClick={() => setExpanded(!expanded)}
          className="flex w-fit items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
        >
          <Chevron className="size-3.5" />
          Files
        </button>
        {expanded && (
          <JobFiles
            job={job}
            client={client}
            onPreview={(file) => onPreview(job.output_root, file)}
          />
        )}
      </CardContent>
    </Card>
  );
}

function Count({ n, label, className }: { n: number; label: string; className?: string }) {
  if (n === 0) return null;
  return (
    <span className={cn("text-muted-foreground", className)}>
      {n} {label}
    </span>
  );
}

const FILE_ICONS: Record<JobFileStatus, React.ReactNode> = {
  pending: <CircleDashed className="size-4 text-muted-foreground" />,
  running: <Loader2 className="size-4 animate-spin text-sky-600" />,
  converted: <CheckCircle2 className="size-4 text-emerald-600" />,
  skipped: <SkipForward className="size-4 text-muted-foreground" />,
  failed: <XCircle className="size-4 text-destructive" />,
  cancelled: <Ban className="size-4 text-muted-foreground" />,
};

/** Loads the job's files and reloads them (at most once a second) while the job changes. */
function JobFiles({
  job,
  client,
  onPreview,
}: {
  job: Job;
  client: ApiClient;
  onPreview: (file: string) => void;
}) {
  const [files, setFiles] = useState<JobFile[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const lastLoad = useRef(0);
  const version = `${job.status}:${processedFiles(job)}:${job.current?.index ?? ""}`;

  useEffect(() => {
    let cancelled = false;
    const load = () => {
      lastLoad.current = Date.now();
      call(client.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: job.id } } })).then(
        (detail) => {
          if (!cancelled) {
            setFiles(detail.files);
            setError(null);
          }
        },
        (exc: Error) => !cancelled && setError(exc.message),
      );
    };
    const wait = Math.max(0, lastLoad.current + 1000 - Date.now());
    const timer = setTimeout(load, wait);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [client, job.id, version]);

  if (error) return <p className="text-xs text-destructive">{error}</p>;
  if (!files) return <Loader2 className="size-4 animate-spin text-muted-foreground" />;
  return (
    <ul className="grid gap-0.5 rounded-md border p-2 text-xs">
      {files.map((file) => (
        <FileRow key={file.index} file={file} onPreview={onPreview} />
      ))}
    </ul>
  );
}

function FileRow({ file, onPreview }: { file: JobFile; onPreview: (file: string) => void }) {
  const result = file.result;
  const warnings = (result?.warnings.length ?? 0) + (result?.engine_warnings.length ?? 0);
  return (
    <li className="grid gap-0.5 rounded px-1 py-0.5 hover:bg-muted">
      <div className="flex items-center gap-2">
        {FILE_ICONS[file.status]}
        <span className="truncate font-mono" title={file.relative_path}>
          {file.relative_path}
        </span>
        {result?.fallback_used && (
          <Badge variant="outline" className="text-amber-600">
            fallback: {result.engine_id}
          </Badge>
        )}
        {warnings > 0 && (
          <Badge variant="outline" className="text-amber-600">
            {plural(warnings, "warning")}
          </Badge>
        )}
        {result?.quality && <QualityBadge status={result.quality.status} />}
        <span className="ml-auto shrink-0 tabular-nums text-muted-foreground">
          {result?.page_count != null && plural(result.page_count, "page")}
          {result && result.duration_s > 0 && ` · ${formatDuration(result.duration_s * 1000)}`}
        </span>
        {file.status === "converted" && (
          <Button
            variant="ghost"
            size="sm"
            className="h-5 px-1.5 text-xs"
            onClick={() => onPreview(file.relative_path)}
          >
            <Columns2 />
            Preview
          </Button>
        )}
      </div>
      {result?.skip_reason && (
        <p className="pl-6 text-muted-foreground">Skipped: {result.skip_reason}</p>
      )}
      {result?.error && (
        <details className="pl-6 text-destructive">
          <summary className="cursor-pointer">
            {result.error.stage}: {result.error.message}
          </summary>
          {result.error.details && (
            <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap text-muted-foreground">
              {result.error.details}
            </pre>
          )}
        </details>
      )}
      {warnings > 0 && (
        <details className="pl-6 text-amber-700">
          <summary className="cursor-pointer">Warnings</summary>
          <ul className="mt-1 list-disc pl-4">
            {result?.warnings.map((w, i) => (
              <li key={`p${i}`}>{w.message}</li>
            ))}
            {result?.engine_warnings.map((w, i) => (
              <li key={`e${i}`}>
                {w.page != null && `page ${w.page}: `}
                {w.message}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

function formatTime(iso: string): string {
  const date = new Date(iso);
  const sameDay = date.toDateString() === new Date().toDateString();
  return sameDay
    ? date.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })
    : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
