import { open } from "@tauri-apps/plugin-dialog";
import { AlertTriangle, FolderOpen, Loader2, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import {
  call,
  describeError,
  type BookSection,
  type PagePreview,
  type ResultDetail,
  type SheetGrid,
} from "@/api/client";
import { useFormats } from "@/api/useFormats";
import { resultKey, resultLabel, useResults } from "@/api/useResults";
import { useBackend } from "@/backend/BackendContext";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { isNumbered, plural } from "@/lib/format";
import { sourceViewer } from "@/lib/formats";
import { cn } from "@/lib/utils";
import { AIPanel } from "@/preview/AIPanel";
import { BookView } from "@/preview/BookView";
import { DocxView } from "@/preview/DocxView";
import { MarkdownView } from "@/preview/MarkdownView";
import { ModeSwitch, type ViewMode } from "@/preview/ModeSwitch";
import { PageView } from "@/preview/PageView";
import { PdfView, type PageScroller } from "@/preview/PdfView";
import { OptimizationPanel } from "@/preview/OptimizationPanel";
import { QualityPanel } from "@/preview/QualityPanel";
import { SheetView } from "@/preview/SheetView";

import { PROFILE_LABELS } from "./ConversionScreen";

export interface PreviewTarget {
  output: string;
  file: string | null;
  /** The engine of a `Name (engine).md` result; none for `Name.md`. */
  variant?: string | null;
  /** Source page to show first, for example the page of a quality finding. */
  page?: number;
}

type Pane = "source" | "markdown";

/**
 * Original document next to the raw Markdown of one converted file: a PDF aligned by source
 * page, a workbook by sheet and a book by section, a Word document or web page side by side. A
 * source the app cannot draw (a presentation) leaves the Markdown on its own.
 */
export function PreviewScreen({
  target,
  onTargetChange,
  onOpenSettings,
}: {
  target: PreviewTarget;
  onTargetChange: (target: PreviewTarget) => void;
  /** Opens the application settings, where AI providers are set up. */
  onOpenSettings: () => void;
}) {
  const { client } = useBackend();
  const [outputDraft, setOutputDraft] = useState(target.output);
  const output = target.output || null;
  const { results, error: listError, reload } = useResults(client, output);
  const formats = useFormats(client);
  const [detail, setDetail] = useState<ResultDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [source, setSource] = useState<Uint8Array | null>(null);
  // A workbook is drawn from the cells the backend reads, not from its bytes.
  const [sheets, setSheets] = useState<SheetGrid[] | null>(null);
  // A web page is drawn from the safe version the backend makes of it.
  const [webPage, setWebPage] = useState<PagePreview | null>(null);
  // So are a book's sections, one by one as they are shown.
  const [sections, setSections] = useState<BookSection[] | null>(null);
  const [sourceError, setSourceError] = useState<string | null>(null);
  const [mode, setMode] = useState<ViewMode>("rendered");
  // The same choice for the pane of a web page or book.
  const [pageMode, setPageMode] = useState<ViewMode>("rendered");
  // An optimized result shows what was exported unless the raw conversion is asked for.
  const [showRaw, setShowRaw] = useState(false);
  const [sync, setSync] = useState(true);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);
  const sourceRef = useRef<PageScroller>(null);
  const markdownRef = useRef<PageScroller>(null);
  // The pane the user scrolls drives the other, so programmatic scrolls never echo back.
  const driver = useRef<Pane>("source");

  useEffect(() => setOutputDraft(target.output), [target.output]);

  // The Markdown pane follows the requested page once the result is shown; the source pane
  // starts on it itself (a PDF once its pages are laid out).
  const startPage = target.page;
  const optimized = detail?.optimized_segments ?? null;
  const segments = optimized && !showRaw ? optimized : detail?.segments;
  useEffect(() => {
    if (!segments || !startPage) return;
    const frame = requestAnimationFrame(() => markdownRef.current?.scrollToPage(startPage));
    return () => cancelAnimationFrame(frame);
  }, [segments, startPage]);

  // Choose the first result when none (or one that is gone) is selected.
  const targetKey = target.file ? resultKey(target.file, target.variant) : null;
  useEffect(() => {
    if (!results || !output) return;
    if (targetKey && results.has(targetKey)) return;
    const first = results.values().next().value;
    const firstFile = first?.relative_path ?? null;
    if (firstFile !== target.file || (first?.variant ?? null) !== (target.variant ?? null)) {
      onTargetChange({ output, file: first?.relative_path ?? null, variant: first?.variant });
    }
  }, [results, output, targetKey, target.file, target.variant, onTargetChange]);

  const selected = targetKey ? results?.get(targetKey) : undefined;
  const file = selected?.relative_path ?? null;
  const variant = selected?.variant ?? null;
  const loadedAt = selected?.converted_at;

  useEffect(() => {
    setDetail(null);
    setDetailError(null);
    setSource(null);
    setSheets(null);
    setWebPage(null);
    setSections(null);
    setSourceError(null);
    setCheckError(null);
    if (!client || !output || !file) return;
    let cancelled = false;
    const query = { output, file, variant };
    call(client.GET("/api/v1/results/file", { params: { query } })).then(
      (next) => !cancelled && setDetail(next),
      (exc: Error) => !cancelled && setDetailError(exc.message),
    );
    return () => {
      cancelled = true;
    };
    // `loadedAt` reloads the file after it was converted again.
  }, [client, output, file, variant, loadedAt]);

  // The source is fetched only when it can be drawn, and once per loaded result (a
  // rechecked report replaces `detail` but not its source).
  const viewer = sourceViewer(detail?.source_format, formats);
  const previewable = viewer !== null;
  // A PDF has pages to follow, a workbook sheets and a book sections: a Word document or web page
  // is one unit.
  const paged = viewer === "pdf" || viewer === "xlsx" || viewer === "epub";
  const sourceState = detail?.source_state;
  const sourceKey = detail
    ? `${detail.relative_path}\0${detail.variant ?? ""}\0${detail.converted_at}`
    : null;
  useEffect(() => {
    if (!client || !output || !detail || !previewable) return;
    if (sourceState === "missing" || sourceState === "unknown") return;
    let cancelled = false;
    const query = { output, file: detail.relative_path, variant: detail.variant };
    if (viewer === "xlsx") {
      call(client.GET("/api/v1/results/source/sheets", { params: { query } })).then(
        (next) => !cancelled && setSheets(next),
        (exc: unknown) => !cancelled && setSourceError(describeError(exc)),
      );
      return () => {
        cancelled = true;
      };
    }
    if (viewer === "html") {
      call(client.GET("/api/v1/results/source/page", { params: { query } })).then(
        (next) => !cancelled && setWebPage(next),
        (exc: unknown) => !cancelled && setSourceError(describeError(exc)),
      );
      return () => {
        cancelled = true;
      };
    }
    if (viewer === "epub") {
      call(client.GET("/api/v1/results/source/sections", { params: { query } })).then(
        (next) => !cancelled && setSections(next),
        (exc: unknown) => !cancelled && setSourceError(describeError(exc)),
      );
      return () => {
        cancelled = true;
      };
    }
    client
      .GET("/api/v1/results/source", { params: { query }, parseAs: "arrayBuffer" })
      .then(({ data, error, response }) => {
        if (cancelled) return;
        if (data instanceof ArrayBuffer) setSource(new Uint8Array(data));
        else setSourceError(error ? describeError(error) : `HTTP ${response.status}`);
      })
      .catch((exc: unknown) => !cancelled && setSourceError(describeError(exc)));
    return () => {
      cancelled = true;
    };
    // `sourceKey` stands for `detail`: a rechecked report must not fetch the source again.
  }, [client, output, sourceKey, viewer, previewable, sourceState]);

  async function browse() {
    const selected = await open({
      directory: true,
      multiple: false,
      defaultPath: outputDraft || undefined,
      title: "Select an output folder",
    });
    if (typeof selected === "string") {
      setOutputDraft(selected);
      onTargetChange({ output: selected, file: null });
    }
  }

  async function recheck() {
    if (!client || !output || !detail) return;
    const query = { output, file: detail.relative_path, variant: detail.variant };
    setChecking(true);
    setCheckError(null);
    try {
      const report = await call(client.POST("/api/v1/results/quality", { params: { query } }));
      setDetail((current) =>
        current?.relative_path === query.file && current.variant === query.variant
          ? { ...current, quality_report: report }
          : current,
      );
      reload();
    } catch (exc) {
      setCheckError(describeError(exc));
    } finally {
      setChecking(false);
    }
  }

  function showPage(page: number) {
    sourceRef.current?.scrollToPage(page);
    markdownRef.current?.scrollToPage(page);
  }

  /** Page links in the panels; none for a source that is one unit as a whole. */
  const pageLinks = detail && !isNumbered(detail.unit ?? "page") ? undefined : showPage;

  function follow(from: Pane, page: number) {
    if (!sync || driver.current !== from) return;
    (from === "source" ? markdownRef : sourceRef).current?.scrollToPage(page);
  }

  const drive = (pane: Pane) => ({
    onWheel: () => (driver.current = pane),
    onPointerDown: () => (driver.current = pane),
    onKeyDown: () => (driver.current = pane),
  });

  return (
    <div className="flex h-full min-h-0 flex-col gap-3">
      <div className="flex flex-wrap items-end gap-3">
        <div className="grid min-w-72 flex-1 gap-1.5">
          <Label htmlFor="preview-output">Output folder</Label>
          <div className="flex gap-2">
            <Input
              id="preview-output"
              value={outputDraft}
              placeholder="/path/to/University_MD"
              spellCheck={false}
              className="font-mono text-sm"
              onChange={(e) => setOutputDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") onTargetChange({ output: outputDraft.trim(), file: null });
              }}
              onBlur={() => {
                if (outputDraft.trim() !== target.output) {
                  onTargetChange({ output: outputDraft.trim(), file: null });
                }
              }}
            />
            <Button variant="outline" onClick={browse}>
              <FolderOpen />
              Browse…
            </Button>
            <Button variant="outline" size="icon" aria-label="Reload" onClick={reload}>
              <RefreshCw />
            </Button>
          </div>
        </div>
        <div className="grid min-w-72 flex-1 gap-1.5">
          <Label>Converted file</Label>
          <Select
            value={selected ? (targetKey ?? "") : ""}
            onValueChange={(key) => {
              const next = results?.get(key);
              if (output && next) {
                onTargetChange({ output, file: next.relative_path, variant: next.variant });
              }
            }}
            disabled={!results || results.size === 0}
          >
            <SelectTrigger className="w-full font-mono text-sm">
              <SelectValue
                placeholder={
                  results ? plural(results.size, "converted file") : "Choose an output folder"
                }
              />
            </SelectTrigger>
            <SelectContent>
              {[...(results?.entries() ?? [])].map(([key, result]) => (
                <SelectItem key={key} value={key} className="font-mono text-sm">
                  {resultLabel(result.relative_path, result.variant)}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>

      {!client && <p className="text-sm text-muted-foreground">Waiting for the backend…</p>}
      {listError && <ErrorAlert title="Cannot list results" message={listError} />}
      {results && results.size === 0 && (
        <p className="text-sm text-muted-foreground">
          Nothing converted into this folder yet. Converted files appear here after a job.
        </p>
      )}
      {detailError && <ErrorAlert title="Cannot load the result" message={detailError} />}
      {file && !detail && !detailError && (
        <Loader2 className="size-5 animate-spin text-muted-foreground" />
      )}

      {detail && output && client && (
        <>
          <ResultInfo
            detail={detail}
            formatName={formats?.find((f) => f.id === detail.source_format)?.name ?? null}
            previewable={previewable}
          />
          {detail.optimization_record && (
            <OptimizationPanel record={detail.optimization_record} onPage={pageLinks} />
          )}
          <AIPanel
            client={client}
            output={output}
            file={detail.relative_path}
            variant={detail.variant}
            version={detail.converted_at}
            onPage={pageLinks}
            onOpenSettings={onOpenSettings}
          />
          <QualityPanel
            report={detail.quality_report ?? null}
            checking={checking}
            error={checkError}
            onRecheck={recheck}
            onPage={pageLinks}
          />
          <div
            className={cn(
              "grid min-h-0 flex-1 overflow-hidden rounded-lg border",
              previewable ? "grid-cols-2" : "grid-cols-1",
            )}
          >
            {previewable && (
              <div className="min-h-0 border-r" {...drive("source")}>
                {viewer === "xlsx" ? (
                  sheets ? (
                    <SheetView
                      ref={sourceRef}
                      sheets={sheets}
                      initialSheet={startPage}
                      onSheetChange={(sheet) => follow("source", sheet)}
                    />
                  ) : (
                    <SourceUnavailable detail={detail} error={sourceError} />
                  )
                ) : viewer === "html" ? (
                  webPage ? (
                    <PageView page={webPage} mode={pageMode} onModeChange={setPageMode} />
                  ) : (
                    <SourceUnavailable detail={detail} error={sourceError} />
                  )
                ) : viewer === "epub" ? (
                  sections ? (
                    <BookView
                      ref={sourceRef}
                      sections={sections}
                      load={(section) =>
                        call(
                          client.GET("/api/v1/results/source/section", {
                            params: {
                              query: {
                                output,
                                file: detail.relative_path,
                                variant: detail.variant,
                                section,
                              },
                            },
                          }),
                        )
                      }
                      initialSection={startPage}
                      onSectionChange={(section) => follow("source", section)}
                      mode={pageMode}
                      onModeChange={setPageMode}
                    />
                  ) : (
                    <SourceUnavailable detail={detail} error={sourceError} />
                  )
                ) : !source ? (
                  <SourceUnavailable detail={detail} error={sourceError} />
                ) : viewer === "docx" ? (
                  <DocxView data={source} />
                ) : (
                  <PdfView
                    ref={sourceRef}
                    data={source}
                    initialPage={startPage}
                    onPageChange={(page) => follow("source", page)}
                  />
                )}
              </div>
            )}
            <div className="flex min-h-0 flex-col" {...drive("markdown")}>
              <div className="flex items-center gap-3 border-b px-2 py-1 text-xs text-muted-foreground">
                <ModeSwitch mode={mode} onChange={setMode} label="Markdown view" />
                {optimized && (
                  <div
                    className="flex rounded-md border"
                    title="The optimized Markdown that was exported, or the raw conversion it came from"
                  >
                    {([false, true] as const).map((raw) => (
                      <button
                        key={String(raw)}
                        type="button"
                        onClick={() => setShowRaw(raw)}
                        className={cn(
                          "px-2 py-0.5",
                          showRaw === raw ? "bg-muted text-foreground" : "hover:text-foreground",
                        )}
                      >
                        {raw ? "Raw" : "Optimized"}
                      </button>
                    ))}
                  </div>
                )}
                {paged && (
                  <label className="ml-auto flex cursor-pointer items-center gap-1.5">
                    <Switch checked={sync} onCheckedChange={setSync} size="sm" />
                    Sync scrolling
                  </label>
                )}
              </div>
              <div className="min-h-0 flex-1">
                <MarkdownView
                  ref={markdownRef}
                  segments={segments ?? detail.segments}
                  mode={mode}
                  assets={{ client, output, file: detail.relative_path, variant: detail.variant }}
                  onPageChange={(page) => follow("markdown", page)}
                  unit={detail.unit}
                  onPageClick={paged ? (page) => sourceRef.current?.scrollToPage(page) : undefined}
                />
              </div>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

function ErrorAlert({ title, message }: { title: string; message: string }) {
  return (
    <Alert variant="destructive">
      <AlertTriangle />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>{message}</AlertDescription>
    </Alert>
  );
}

function ResultInfo({
  detail,
  formatName,
  previewable,
}: {
  detail: ResultDetail;
  /** The source format's name, once the formats are loaded. */
  formatName: string | null;
  previewable: boolean;
}) {
  const unit = detail.unit ?? "page";
  const warnings = [
    ...detail.pipeline_warnings.map((w) => w.message),
    ...detail.engine_warnings.map(
      (w) => (w.page != null && isNumbered(unit) ? `${unit} ${w.page}: ` : "") + w.message,
    ),
  ];
  const profile = detail.profile
    ? (PROFILE_LABELS[detail.profile as keyof typeof PROFILE_LABELS] ?? detail.profile)
    : null;

  return (
    <div className="grid gap-2 text-xs">
      <div className="flex flex-wrap items-center gap-2 text-muted-foreground">
        <Badge variant="secondary">
          {detail.engine_id} {detail.engine_version}
        </Badge>
        {detail.fallback_used && (
          <Badge variant="outline" className="text-amber-600 dark:text-amber-400">
            fallback for {detail.requested_engine}
          </Badge>
        )}
        {profile && <Badge variant="secondary">{profile}</Badge>}
        {isNumbered(unit) && <span>{plural(detail.page_count, unit)} ·</span>}
        <span>converted {new Date(detail.converted_at).toLocaleString()}</span>
      </div>
      {detail.source_state === "modified" && (
        <p className="text-amber-700 dark:text-amber-400">
          The source file has changed since it was converted
          {previewable
            ? `: the ${isNumbered(unit) ? `${unit}s` : "document"} shown may not match this Markdown`
            : ""}
          . Convert it again to refresh.
        </p>
      )}
      {!previewable && (
        <p className="text-muted-foreground">
          {formatName ? `${formatName} files` : "Files of this format"} cannot be shown here yet:
          the Markdown is shown on its own{isNumbered(unit) ? `, split by ${unit}` : ""}.
        </p>
      )}
      {detail.export_state !== "same" && (
        <p className="text-muted-foreground">
          {detail.export_state === "missing"
            ? `The exported ${detail.output_relative_path} no longer exists. `
            : `The exported ${detail.output_relative_path} no longer matches the stored conversion. `}
          This preview shows the stored conversion output.
        </p>
      )}
      {warnings.length > 0 && (
        <details className="text-amber-700 dark:text-amber-400">
          <summary className="cursor-pointer">{plural(warnings.length, "warning")}</summary>
          <ul className="mt-1 list-disc pl-5">
            {warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function SourceUnavailable({ detail, error }: { detail: ResultDetail; error: string | null }) {
  let message: string | null = error;
  if (detail.source_state === "missing") {
    message = `The source file no longer exists: ${detail.source_path ?? detail.relative_path}`;
  } else if (detail.source_state === "unknown") {
    message = "The job report of this conversion is missing, so its source file is unknown.";
  }
  return (
    <div className="flex h-full items-center justify-center p-6 text-center text-sm text-muted-foreground">
      {message ?? <Loader2 className="size-5 animate-spin" />}
    </div>
  );
}
