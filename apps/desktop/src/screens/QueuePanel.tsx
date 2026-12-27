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
  type ImageMode,
  type Job,
  type JobFile,
  type JobFileStatus,
  type JobStatus,
  type OcrMode,
  type PageUnit,
} from "@/api/client";
import { useFormats } from "@/api/useFormats";
import { resultLabel } from "@/api/useResults";
import { useBackend } from "@/backend/BackendContext";
import { InfoPopover } from "@/components/InfoPopover";
import { QualityBadge } from "@/components/QualityBadge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Progress } from "@/components/ui/progress";
import { useJobs } from "@/jobs/JobsContext";
import { isActive, processedFiles, skipText } from "@/jobs/state";
import { baseName, formatDuration, plural, unitCount, unitTotals } from "@/lib/format";
import { formatOfPath } from "@/lib/formats";
import { cn } from "@/lib/utils";

import { OPTIMIZATION_MODES, PROFILE_LABELS } from "./ConversionScreen";

const JOB_STATUS: Record<JobStatus, { label: string; className: string }> = {
  queued: { label: "queued", className: "bg-secondary text-secondary-foreground" },
  running: { label: "running", className: "bg-sky-600 text-white" },
  completed: { label: "completed", className: "bg-emerald-600 text-white" },
  cancelled: { label: "cancelled", className: "bg-muted text-muted-foreground" },
  failed: { label: "failed", className: "bg-destructive text-white" },
  interrupted: { label: "interrupted", className: "bg-amber-500 text-white" },
};

/** The jobs, newest first: shown beside the files on the Convert screen. */
type PreviewFile = (file: string, variant?: string | null) => void;

export function QueuePanel({
  onPreview,
}: {
  onPreview: (output: string, file: string, variant?: string | null) => void;
}) {
  const { client } = useBackend();
  const { jobs, seq, connection, connectionError } = useJobs();
  const waiting = jobs.some((j) => j.status === "queued");
  const active = jobs.filter((j) => isActive(j.status)).length;

  return (
    // Paths in messages have no spaces (nor, on Windows, any place to break): they wrap anywhere.
    <section className="flex min-w-0 flex-col gap-3 wrap-anywhere">
      <div className="flex items-center gap-2">
        <h2 className="text-sm font-semibold">Queue</h2>
        {client && connection !== "open" && (
          <Badge variant="outline" className="gap-1" title={connectionError ?? undefined}>
            <WifiOff className="size-3" /> reconnecting…
          </Badge>
        )}
      </div>
      {waiting && active > 1 && (
        <p className="text-xs text-muted-foreground">Jobs run one at a time, in order.</p>
      )}
      {!client && <p className="text-sm text-muted-foreground">Waiting for the backend…</p>}
      {client && seq < 0 && jobs.length === 0 && (
        <Loader2 className="animate-spin text-muted-foreground" />
      )}
      {client && seq >= 0 && jobs.length === 0 && (
        <p className="text-sm text-muted-foreground">No jobs yet.</p>
      )}
      {client &&
        jobs.map((job) => <JobCard key={job.id} job={job} client={client} onPreview={onPreview} />)}
    </section>
  );
}

function JobCard({
  job,
  client,
  onPreview,
}: {
  job: Job;
  client: ApiClient;
  onPreview: (output: string, file: string, variant?: string | null) => void;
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
    <Card className="min-w-0 gap-2 py-3">
      <CardHeader className="grid grid-cols-[minmax(0,1fr)] gap-1 px-3">
        <div className="flex items-center gap-2">
          <Badge className={status.className}>
            {job.cancel_requested && active ? "cancelling…" : status.label}
          </Badge>
          <span
            className="min-w-0 flex-1 truncate text-sm font-medium"
            title={`${job.input_root} → ${job.output_root}`}
          >
            {baseName(job.input_root)}
          </span>
          {active ? (
            <Button
              variant="ghost"
              size="icon"
              className="size-7"
              onClick={cancel}
              disabled={busy || job.cancel_requested}
              title="Cancel"
            >
              <Ban />
            </Button>
          ) : (
            <Button
              variant="ghost"
              size="icon"
              className="size-7"
              onClick={remove}
              disabled={busy}
              title="Remove from history (files are kept)"
            >
              <Trash2 />
            </Button>
          )}
        </div>
        <div className="flex items-center gap-1 text-xs text-muted-foreground">
          <span className="min-w-0 truncate">
            {options.engine}
            {" · "}
            {PROFILE_LABELS[options.convert.profile]}
          </span>
          <JobInfo job={job} />
        </div>
      </CardHeader>
      <CardContent className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-2 px-3 text-sm">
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
            <span
              className="ml-auto max-w-3/5 shrink-0 truncate tabular-nums"
              title={job.current.total ? undefined : (job.current.message ?? undefined)}
            >
              {job.current.total
                ? `page ${job.current.current} / ${job.current.total}`
                : (job.current.message ?? "")}
            </span>
          </div>
        )}

        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
          <Count
            n={s.converted}
            label="converted"
            className="text-emerald-600 dark:text-emerald-400"
          />
          <Count n={s.skipped} label="skipped" />
          <Count n={s.failed} label="failed" className="text-destructive" />
          <Count n={s.cancelled} label="cancelled" />
          <Count
            n={s.fallbacks}
            label="used a fallback engine"
            className="text-amber-600 dark:text-amber-400"
          />
          {(s.pages > 0 || s.slides > 0 || s.sheets > 0 || s.sections > 0) && (
            <span className="text-muted-foreground">
              {unitTotals(s.pages, s.slides, s.sheets, s.sections)}
            </span>
          )}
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

        <Button
          variant="ghost"
          size="xs"
          onClick={() => setExpanded(!expanded)}
          aria-expanded={expanded}
          className="-mx-1.5 justify-start text-muted-foreground"
        >
          <Chevron className="size-3.5" />
          Files
        </Button>
        {expanded && (
          <JobFiles
            job={job}
            client={client}
            onPreview={(file, variant) => onPreview(job.output_root, file, variant)}
          />
        )}
      </CardContent>
    </Card>
  );
}

const OCR_LABELS: Record<OcrMode, string> = { auto: "Automatic", force: "Always", off: "Never" };

const IMAGE_LABELS: Record<ImageMode, string> = {
  files: "Image files",
  placeholder: "Placeholders",
  off: "Leave out",
};

/** When the job was created and the settings it converts with. */
function JobInfo({ job }: { job: Job }) {
  const { convert, fallback_engines: fallbacks, optimization } = job.options;
  const rows: [string, string][] = [
    ["Optimization", OPTIMIZATION_MODES[optimization].label],
    ["OCR", OCR_LABELS[convert.ocr]],
    ["Images", IMAGE_LABELS[convert.images]],
    ["Device", convert.device === "auto" ? "Automatic" : convert.device.toUpperCase()],
  ];
  if (fallbacks.length > 0) rows.push(["Fallback", fallbacks.join(", ")]);
  return (
    <InfoPopover label="Job details" className="w-64 p-3 text-xs">
      <p className="text-sm font-medium">{formatTime(job.created_at)}</p>
      <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1">
        {rows.map(([name, value]) => (
          <div key={name} className="contents">
            <dt className="text-muted-foreground">{name}</dt>
            <dd className="text-right">{value}</dd>
          </div>
        ))}
      </dl>
    </InfoPopover>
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
  running: <Loader2 className="size-4 animate-spin text-sky-600 dark:text-sky-400" />,
  converted: <CheckCircle2 className="size-4 text-emerald-600 dark:text-emerald-400" />,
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
  onPreview: PreviewFile;
}) {
  const formats = useFormats(client);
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
    <ul className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-0.5 rounded-md border p-2 text-xs">
      {files.map((file) => (
        <FileRow
          key={file.index}
          file={file}
          unit={formatOfPath(file.relative_path, formats ?? [])?.unit ?? "page"}
          onPreview={onPreview}
        />
      ))}
    </ul>
  );
}

function FileRow({
  file,
  unit,
  onPreview,
}: {
  file: JobFile;
  unit: PageUnit;
  onPreview: PreviewFile;
}) {
  const result = file.result;
  const warnings = (result?.warnings.length ?? 0) + (result?.engine_warnings.length ?? 0);
  const details = [
    result?.page_count != null ? unitCount(result.page_count, unit) : null,
    result && result.duration_s > 0 ? formatDuration(result.duration_s * 1000) : null,
  ]
    .filter(Boolean)
    .join(" · ");
  return (
    <li className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-0.5 rounded px-1 py-0.5 hover:bg-muted">
      <div className="flex min-w-0 items-center gap-2">
        {FILE_ICONS[file.status]}
        <span
          className="min-w-0 flex-1 truncate font-mono"
          title={result?.variant ? result.output_relative_path : file.relative_path}
        >
          {resultLabel(file.relative_path, result?.variant)}
        </span>
        {file.status === "converted" && (
          <Button
            variant="ghost"
            size="icon"
            className="size-5 shrink-0"
            title="Preview"
            aria-label={`Preview ${file.relative_path}`}
            onClick={() => onPreview(file.relative_path, result?.variant)}
          >
            <Columns2 className="size-3.5" />
          </Button>
        )}
      </div>
      {(details || result?.quality || result?.fallback_used || warnings > 0) && (
        <div className="flex flex-wrap items-center gap-1.5 pl-6 text-muted-foreground">
          {result?.quality && <QualityBadge status={result.quality.status} />}
          {result?.fallback_used && (
            <Badge variant="outline" className="text-amber-600 dark:text-amber-400">
              fallback: {result.engine_id}
            </Badge>
          )}
          {warnings > 0 && (
            <Badge variant="outline" className="text-amber-600 dark:text-amber-400">
              {plural(warnings, "warning")}
            </Badge>
          )}
          {details && <span className="tabular-nums">{details}</span>}
        </div>
      )}
      {result?.skip_reason && (
        <p className="pl-6 text-muted-foreground">Skipped: {skipText(result.skip_reason)}</p>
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
        <details className="pl-6 text-amber-700 dark:text-amber-400">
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
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}
