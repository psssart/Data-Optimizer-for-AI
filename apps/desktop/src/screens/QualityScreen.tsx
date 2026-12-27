import { open, save } from "@tauri-apps/plugin-dialog";
import {
  AlertTriangle,
  ChevronRight,
  Columns2,
  Copy,
  FolderOpen,
  Loader2,
  RefreshCw,
  RotateCw,
  Save,
  Square,
} from "lucide-react";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  call,
  describeError,
  type ApiClient,
  type CheckStatus,
  type CheckTotals,
  type FileQuality,
  type FolderQualityReport,
  type QualityReport,
} from "@/api/client";
import { resultKey, resultLabel } from "@/api/useResults";
import { useTokenizers } from "@/api/useTokenizers";
import { useBackend } from "@/backend/BackendContext";
import { FindingsList } from "@/components/FindingsList";
import { QualityBadge, statusTextClass } from "@/components/QualityBadge";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import { useJobs } from "@/jobs/JobsContext";
import { isNumbered, plural, unitCount, unitTotals } from "@/lib/format";
import {
  defaultReportPath,
  filterFiles,
  findingsOf,
  sortWorstFirst,
  STATUS_ORDER,
  staleFiles,
  type FileFilter,
} from "@/lib/quality";
import { effectiveTokenizer } from "@/lib/tokens";
import { cn } from "@/lib/utils";
import { TokensSection } from "@/quality/TokensSection";

const STATUS_LABEL: Record<CheckStatus, string> = {
  fail: "Fail",
  warn: "Warn",
  unverifiable: "Unverifiable",
  pass: "Pass",
};

const STATUS_NOTE: Record<CheckStatus, string> = {
  fail: "substantial content missing",
  warn: "worth a look",
  unverifiable: "no text layer to compare with",
  pass: "the checks found nothing",
};

/** The folder report; reloads when a job converts a file into the folder. */
function useFolderQuality(client: ApiClient | null, output: string | null) {
  const { jobs } = useJobs();
  const [report, setReport] = useState<FolderQualityReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [reloads, setReloads] = useState(0);
  const progress = jobs
    .filter((job) => job.output_root === output)
    .map((job) => `${job.id}:${job.summary.converted}`)
    .join(",");

  useEffect(() => {
    if (!client || !output) {
      setReport(null);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    call(client.GET("/api/v1/results/report", { params: { query: { output } } }))
      .then(
        (next) => {
          if (cancelled) return;
          setReport(next);
          setError(null);
        },
        (exc: Error) => {
          if (cancelled) return;
          setReport(null);
          setError(exc.message);
        },
      )
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [client, output, progress, reloads]);

  const reload = useCallback(() => setReloads((n) => n + 1), []);
  return { report, error, loading, reload };
}

interface RecheckProgress {
  done: number;
  total: number;
  current: string | null;
  failures: string[];
}

/**
 * Quality checks of every converted file in an output folder: totals by status and by
 * check, the files worst first, and each file's findings with links to its pages.
 *
 * Built from the stored check results; nothing is checked again unless asked.
 */
export function QualityScreen({
  output,
  onOutputChange,
  onOpen,
}: {
  output: string;
  onOutputChange: (output: string) => void;
  onOpen: (output: string, file: string, variant?: string | null, page?: number) => void;
}) {
  const { client } = useBackend();
  const [draft, setDraft] = useState(output);
  const folder = output.trim() || null;
  const { report, error, loading, reload } = useFolderQuality(client, folder);
  const [filter, setFilter] = useState<FileFilter>({ kind: "all" });
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set());
  const [recheck, setRecheck] = useState<RecheckProgress | null>(null);
  const [running, setRunning] = useState(false);
  const cancelRef = useRef(false);
  const [notice, setNotice] = useState<{ text: string; error?: boolean } | null>(null);
  const { tokenizers } = useTokenizers(client);
  const [preferred, setPreferred] = useState<string | null>(null);

  useEffect(() => {
    if (!client) return;
    call(client.GET("/api/v1/settings")).then(
      (settings) => setPreferred((current) => current ?? settings.tokens.tokenizer),
      () => undefined,
    );
  }, [client]);
  // The settings' tokenizer, or the approximation while it is not downloaded. Copy and
  // Save use the same one, so a saved report has the numbers shown here.
  const tokenizer = tokenizers ? effectiveTokenizer(tokenizers, preferred ?? "") : null;

  useEffect(() => setDraft(output), [output]);
  useEffect(() => {
    setFilter({ kind: "all" });
    setExpanded(new Set());
    setRecheck(null);
    setNotice(null);
  }, [folder]);

  const files = useMemo(
    () => (report ? filterFiles(sortWorstFirst(report.files), filter, search) : []),
    [report, filter, search],
  );
  const stale = report ? staleFiles(report.files) : [];

  function commit(next: string) {
    if (next.trim() !== output.trim()) onOutputChange(next.trim());
  }

  async function browse() {
    const selected = await open({
      directory: true,
      multiple: false,
      defaultPath: draft || undefined,
      title: "Select an output folder",
    });
    if (typeof selected === "string") {
      setDraft(selected);
      onOutputChange(selected);
    }
  }

  async function recheckStale() {
    if (!client || !folder || stale.length === 0) return;
    cancelRef.current = false;
    setRunning(true);
    const queue = stale.map((file) => ({ file: file.relative_path, variant: file.variant }));
    const progress: RecheckProgress = { done: 0, total: queue.length, current: null, failures: [] };
    setRecheck({ ...progress });
    for (const { file, variant } of queue) {
      if (cancelRef.current) break;
      progress.current = resultLabel(file, variant);
      setRecheck({ ...progress });
      try {
        await call(
          client.POST("/api/v1/results/quality", {
            params: { query: { output: folder, file, variant } },
          }),
        );
      } catch (exc) {
        progress.failures.push(`${resultLabel(file, variant)}: ${describeError(exc)}`);
      }
      progress.done += 1;
      setRecheck({ ...progress });
    }
    progress.current = null;
    setRecheck({ ...progress });
    setRunning(false);
    setExpanded(new Set());
    reload();
  }

  async function copyMarkdown() {
    if (!client || !folder) return;
    setNotice(null);
    try {
      const { data, error, response } = await client.GET("/api/v1/results/report/markdown", {
        params: { query: { output: folder, tokenizer: tokenizer ?? undefined } },
        parseAs: "text",
      });
      if (typeof data !== "string" || !response.ok) {
        throw new Error(errorText(error) ?? `HTTP ${response.status}`);
      }
      await navigator.clipboard.writeText(data);
      setNotice({ text: "Report copied as Markdown." });
    } catch (exc) {
      setNotice({ text: `Cannot copy the report: ${describeError(exc)}`, error: true });
    }
  }

  async function saveReport() {
    if (!client || !folder) return;
    setNotice(null);
    const path = await save({
      title: "Save the quality report",
      defaultPath: defaultReportPath(folder),
      filters: [
        { name: "Markdown", extensions: ["md"] },
        { name: "JSON", extensions: ["json"] },
      ],
    });
    if (!path) return;
    try {
      const saved = await call(
        client.POST("/api/v1/results/report/export", {
          body: { output: folder, path, tokenizer },
        }),
      );
      setNotice({ text: `Report saved to ${saved.path}` });
    } catch (exc) {
      setNotice({ text: `Cannot save the report: ${describeError(exc)}`, error: true });
    }
  }

  function toggle(path: string) {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });
  }

  const hasFiles = report !== null && report.files.length > 0;

  return (
    <div className="grid gap-4">
      <ScreenHeader
        title="Quality Report"
        description="Converted files compared with their source text. A pass is not proof of a lossless conversion."
      />

      <div className="grid gap-1.5">
        <Label htmlFor="quality-output">Output folder</Label>
        <div className="flex gap-2">
          <Input
            id="quality-output"
            value={draft}
            placeholder="/path/to/University_MD"
            spellCheck={false}
            className="font-mono text-sm"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && commit(draft)}
            onBlur={() => commit(draft)}
          />
          <Button variant="outline" onClick={browse}>
            <FolderOpen />
            Browse…
          </Button>
          <Button variant="outline" size="icon" aria-label="Reload" onClick={reload}>
            {loading ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          </Button>
        </div>
      </div>

      {!client && <p className="text-sm text-muted-foreground">Waiting for the backend…</p>}
      {error && (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>Cannot load the quality report</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {!folder && client && (
        <p className="text-sm text-muted-foreground">
          Choose an output folder to see the quality checks of the files converted into it.
        </p>
      )}
      {report && report.files.length === 0 && (
        <p className="text-sm text-muted-foreground">
          Nothing has been converted into this folder yet.
        </p>
      )}

      {report && hasFiles && (
        <>
          <StatusCards report={report} filter={filter} onFilter={setFilter} />

          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted-foreground">
              {plural(report.files.length, "converted file")},{" "}
              {unitTotals(report.pages, report.slides, report.sheets, report.sections)},{" "}
              {plural(report.findings, "finding")}
            </span>
            <div className="ml-auto flex flex-wrap gap-2">
              {running ? (
                <Button variant="outline" onClick={() => (cancelRef.current = true)}>
                  <Square />
                  Stop checking
                </Button>
              ) : (
                <Button
                  variant="outline"
                  disabled={stale.length === 0}
                  onClick={recheckStale}
                  title={
                    "Check the files never checked, or checked by an older version of the " +
                    "checks, against their source files again"
                  }
                >
                  <RotateCw />
                  Check {stale.length > 0 ? plural(stale.length, "stale file") : "stale files"}
                </Button>
              )}
              <Button variant="outline" onClick={copyMarkdown} disabled={running}>
                <Copy />
                Copy as Markdown
              </Button>
              <Button variant="outline" onClick={saveReport} disabled={running}>
                <Save />
                Save report…
              </Button>
            </div>
          </div>

          {recheck && <RecheckStatus progress={recheck} running={running} />}
          {notice && (
            <p
              className={cn(
                "text-sm",
                notice.error ? "text-red-700 dark:text-red-400" : "text-muted-foreground",
              )}
            >
              {notice.text}
            </p>
          )}

          {report.checks.length > 0 && (
            <ChecksTable checks={report.checks} filter={filter} onFilter={setFilter} />
          )}

          <section className="grid gap-2">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-sm font-semibold">Files</h2>
              <FilterLabel filter={filter} checks={report.checks} />
              {filter.kind === "all" &&
                (report.statuses.fail ?? 0) + (report.statuses.warn ?? 0) > 0 && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-xs"
                    onClick={() => setFilter({ kind: "review" })}
                  >
                    Only failures and warnings
                  </Button>
                )}
              {filter.kind !== "all" && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-6 px-2 text-xs"
                  onClick={() => setFilter({ kind: "all" })}
                >
                  Show all
                </Button>
              )}
              <Input
                value={search}
                placeholder="Search paths"
                className="ml-auto h-8 w-60 text-sm"
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            <div className="overflow-hidden rounded-lg border">
              <table className="w-full text-sm">
                <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                  <tr>
                    <th className="px-3 py-2 font-medium">File</th>
                    <th className="px-3 py-2 font-medium">Status</th>
                    <th className="px-3 py-2 font-medium">Checks</th>
                    <th className="px-3 py-2 text-right font-medium">Findings</th>
                    <th className="w-10" />
                  </tr>
                </thead>
                <tbody>
                  {files.map((file) => {
                    const key = resultKey(file.relative_path, file.variant);
                    return (
                      <Fragment key={key}>
                        <FileRow
                          file={file}
                          checks={report.checks}
                          open={expanded.has(key)}
                          onToggle={() => toggle(key)}
                          onPreview={() =>
                            folder && onOpen(folder, file.relative_path, file.variant)
                          }
                        />
                        {expanded.has(key) && client && folder && (
                          <tr className="border-t bg-muted/20">
                            <td colSpan={5} className="px-3 py-2">
                              <FileFindings
                                client={client}
                                output={folder}
                                file={file}
                                onPage={
                                  isNumbered(file.unit)
                                    ? (page) =>
                                        onOpen(folder, file.relative_path, file.variant, page)
                                    : undefined
                                }
                              />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                  {files.length === 0 && (
                    <tr>
                      <td colSpan={5} className="px-3 py-6 text-center text-muted-foreground">
                        No files match.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          {client && folder && tokenizers && tokenizer && (
            <TokensSection
              client={client}
              output={folder}
              tokenizers={tokenizers}
              tokenizer={tokenizer}
              onTokenizer={setPreferred}
              version={report.generated_at}
            />
          )}

          <p className="text-xs text-muted-foreground">Checks version {report.qa_version}.</p>
        </>
      )}
    </div>
  );
}

function errorText(error: unknown): string | null {
  if (typeof error !== "string") return error === undefined ? null : describeError(error);
  try {
    return describeError(JSON.parse(error));
  } catch {
    return error || null;
  }
}

function StatusCards({
  report,
  filter,
  onFilter,
}: {
  report: FolderQualityReport;
  filter: FileFilter;
  onFilter: (filter: FileFilter) => void;
}) {
  const cards: { key: string; label: string; count: number; note: string; filter: FileFilter }[] = [
    ...STATUS_ORDER.map((status) => ({
      key: status,
      label: STATUS_LABEL[status],
      count: report.statuses[status] ?? 0,
      note: STATUS_NOTE[status],
      filter: { kind: "status", status } as FileFilter,
    })),
    {
      key: "not_checked",
      label: "Not checked",
      count: report.not_checked,
      note: report.outdated
        ? `${report.outdated} more checked by an older version`
        : "converted before the checks existed",
      filter:
        report.not_checked || !report.outdated ? { kind: "not_checked" } : { kind: "outdated" },
    },
  ];
  const active = (card: FileFilter) => JSON.stringify(card) === JSON.stringify(filter);

  return (
    <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
      {cards.map((card) => (
        <button
          key={card.key}
          type="button"
          disabled={card.count === 0 && !(card.key === "not_checked" && report.outdated)}
          onClick={() => onFilter(active(card.filter) ? { kind: "all" } : card.filter)}
          className={cn(
            "rounded-lg border p-3 text-left transition-colors hover:bg-muted/50 disabled:pointer-events-none",
            active(card.filter) && "border-primary bg-muted/50",
          )}
        >
          <div
            className={cn(
              "text-xs font-medium",
              card.key in STATUS_LABEL && card.count > 0
                ? statusTextClass(card.key as CheckStatus)
                : "text-muted-foreground",
            )}
          >
            {card.label}
          </div>
          <div className="mt-1 text-2xl font-semibold tabular-nums">{card.count}</div>
          <div className="mt-1 text-xs text-muted-foreground">{card.note}</div>
        </button>
      ))}
    </div>
  );
}

function ChecksTable({
  checks,
  filter,
  onFilter,
}: {
  checks: CheckTotals[];
  filter: FileFilter;
  onFilter: (filter: FileFilter) => void;
}) {
  return (
    <section className="grid gap-2">
      <h2 className="text-sm font-semibold">Checks</h2>
      <div className="overflow-hidden rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Check</th>
              {STATUS_ORDER.map((status) => (
                <th key={status} className="px-3 py-2 text-right font-medium">
                  {STATUS_LABEL[status]}
                </th>
              ))}
              <th className="px-3 py-2 text-right font-medium">Findings</th>
              <th className="px-3 py-2 font-medium">Most common</th>
            </tr>
          </thead>
          <tbody>
            {checks.map((check) => {
              const flagged = (check.files.fail ?? 0) + (check.files.warn ?? 0);
              const active = filter.kind === "check" && filter.check === check.id;
              return (
                <tr
                  key={check.id}
                  className={cn(
                    "border-t",
                    flagged > 0 && "cursor-pointer hover:bg-muted/40",
                    active && "bg-muted/50",
                  )}
                  title={flagged > 0 ? "Show the files this check flagged" : undefined}
                  onClick={() =>
                    flagged > 0 &&
                    onFilter(active ? { kind: "all" } : { kind: "check", check: check.id })
                  }
                >
                  <td className="px-3 py-2 font-medium">{check.title}</td>
                  {STATUS_ORDER.map((status) => {
                    const count = check.files[status] ?? 0;
                    return (
                      <td
                        key={status}
                        className={cn(
                          "px-3 py-2 text-right tabular-nums",
                          count > 0 && status !== "pass"
                            ? statusTextClass(status)
                            : "text-muted-foreground",
                        )}
                      >
                        {count}
                      </td>
                    );
                  })}
                  <td className="px-3 py-2 text-right tabular-nums">{check.findings}</td>
                  <td className="px-3 py-2 font-mono text-xs text-muted-foreground">
                    {Object.entries(check.codes)
                      .slice(0, 3)
                      .map(([code, count]) => `${code} ×${count}`)
                      .join(", ") || "—"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function FilterLabel({ filter, checks }: { filter: FileFilter; checks: CheckTotals[] }) {
  let text: string | null = null;
  if (filter.kind === "review") text = "needing review";
  else if (filter.kind === "status") text = `with status ${filter.status}`;
  else if (filter.kind === "not_checked") text = "never checked";
  else if (filter.kind === "outdated") text = "checked by an older version";
  else if (filter.kind === "check") {
    const title = checks.find((c) => c.id === filter.check)?.title ?? filter.check;
    text = `flagged by ${title}`;
  }
  return text ? <span className="text-xs text-muted-foreground">{text}</span> : null;
}

function FileRow({
  file,
  checks,
  open,
  onToggle,
  onPreview,
}: {
  file: FileQuality;
  checks: CheckTotals[];
  open: boolean;
  onToggle: () => void;
  onPreview: () => void;
}) {
  const findings = findingsOf(file);
  const expandable = file.status !== null;
  return (
    <tr className="border-t align-top">
      <td className="px-3 py-2">
        <button
          type="button"
          disabled={!expandable}
          onClick={onToggle}
          className="flex items-start gap-1 text-left font-mono text-xs disabled:cursor-default"
        >
          <ChevronRight
            className={cn(
              "mt-px size-3.5 shrink-0 text-muted-foreground transition-transform",
              open && "rotate-90",
              !expandable && "invisible",
            )}
          />
          <span className="break-all">{resultLabel(file.relative_path, file.variant)}</span>
        </button>
        <div className="mt-0.5 pl-[18px] text-xs text-muted-foreground">
          {[unitCount(file.page_count, file.unit), file.engine_id].filter(Boolean).join(" · ")}
        </div>
      </td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap items-center gap-1">
          <QualityBadge status={file.status} />
          {file.outdated && (
            <span
              className="text-xs text-amber-700 dark:text-amber-400"
              title={`Checked by version ${file.qa_version} of the checks; results may differ now`}
            >
              outdated
            </span>
          )}
        </div>
      </td>
      <td className="px-3 py-2">
        <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-xs">
          {checks.map((check) => {
            const status = file.checks[check.id];
            if (!status) return null;
            return (
              <span
                key={check.id}
                className={status === "pass" ? "text-muted-foreground" : statusTextClass(status)}
                title={`${check.title}: ${status}`}
              >
                {check.title}
                {status !== "pass" && `: ${status}`}
              </span>
            );
          })}
        </div>
      </td>
      <td className="px-3 py-2 text-right tabular-nums">{findings || "—"}</td>
      <td className="px-2 py-1.5">
        <Button
          variant="ghost"
          size="icon"
          className="size-7"
          aria-label="Open in Preview"
          title="Open in Preview"
          onClick={onPreview}
        >
          <Columns2 />
        </Button>
      </td>
    </tr>
  );
}

function FileFindings({
  client,
  output,
  file,
  onPage,
}: {
  client: ApiClient;
  output: string;
  file: FileQuality;
  /** Opens a page of the source; without it findings show no page. */
  onPage?: (page: number) => void;
}) {
  const [report, setReport] = useState<QualityReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    call(
      client.GET("/api/v1/results/quality", {
        params: { query: { output, file: file.relative_path, variant: file.variant } },
      }),
    ).then(
      (next) => !cancelled && setReport(next),
      (exc: Error) => !cancelled && setError(exc.message),
    );
    return () => {
      cancelled = true;
    };
  }, [client, output, file.relative_path, file.variant, file.qa_version]);

  if (error)
    return (
      <p className="text-xs text-red-700 dark:text-red-400">Cannot load the findings: {error}</p>
    );
  if (!report) return <Loader2 className="size-4 animate-spin text-muted-foreground" />;
  const flagged = report.checks.some((c) => c.findings.length + c.findings_truncated > 0);
  return (
    <div className="grid gap-3 text-xs">
      {flagged ? (
        <FindingsList checks={report.checks} onPage={onPage} onlyFlagged />
      ) : (
        <p className="text-muted-foreground">
          {report.checks.map((check) => check.summary).join(" ")}
        </p>
      )}
      <p className="text-muted-foreground">
        Checked {new Date(report.checked_at).toLocaleString()}. Click a page to open it in the
        Preview.
      </p>
    </div>
  );
}

function RecheckStatus({ progress, running }: { progress: RecheckProgress; running: boolean }) {
  return (
    <div className="grid gap-1.5 text-sm">
      {running ? (
        <>
          <Progress value={(100 * progress.done) / Math.max(1, progress.total)} />
          <p className="text-muted-foreground">
            Checking {progress.done + 1} of {progress.total}
            {progress.current && (
              <>
                : <span className="font-mono text-xs">{progress.current}</span>
              </>
            )}
          </p>
        </>
      ) : (
        <p className="text-muted-foreground">
          Checked {progress.done} of {plural(progress.total, "file")}
          {progress.done < progress.total && " (stopped)"}.
        </p>
      )}
      {progress.failures.length > 0 && (
        <ul className="list-disc pl-5 text-red-700 dark:text-red-400">
          {progress.failures.map((failure) => (
            <li key={failure}>{failure}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
