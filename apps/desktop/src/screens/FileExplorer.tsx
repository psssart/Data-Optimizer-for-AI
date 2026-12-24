import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { open } from "@tauri-apps/plugin-dialog";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Columns2,
  FileText,
  Folder,
  FolderOpen,
  Link2,
  Loader2,
  Play,
  ScanSearch,
  Upload,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  call,
  type ApiClient,
  type ConversionDefaults,
  type ConvertOptions,
  type EngineStatus,
  type JobRequest,
  type FormatInfo,
  type Manifest,
  type ManifestEntry,
  type ResultSummary,
  type Settings,
  type SkippedPath,
} from "@/api/client";
import { useEngines } from "@/api/useEngines";
import { useFormats } from "@/api/useFormats";
import { useResults } from "@/api/useResults";
import { useBackend } from "@/backend/BackendContext";
import { QualityBadge } from "@/components/QualityBadge";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { engineSettingsFor } from "@/lib/engineSettings";
import { baseName, humanSize, plural, suggestOutputDir } from "@/lib/format";
import { fileCountText, formatNames, pickerFilters } from "@/lib/formats";
import { freshness } from "@/lib/preview";
import { buildTree, countDirs, filePaths, type TreeDir, type TreeNode } from "@/lib/tree";
import { cn } from "@/lib/utils";
import { OPTIMIZATION_MODES, PROFILE_LABELS } from "@/screens/ConversionScreen";
import { QueuePanel } from "@/screens/QueuePanel";

export function useExplorerState() {
  const [input, setInput] = useState("");
  const [output, setOutput] = useState("");
  const [manifest, setManifestState] = useState<Manifest | null>(null);
  /** What was scanned: a folder or one document. Jobs convert from it. */
  const [scanInput, setScanInput] = useState("");
  /** Relative paths the user unticked; everything else in the manifest is selected. */
  const [deselected, setDeselected] = useState<ReadonlySet<string>>(new Set());
  const setManifest = (next: Manifest | null, scanned = "") => {
    setManifestState(next);
    setScanInput(scanned);
    setDeselected(new Set());
  };
  return {
    input,
    setInput,
    output,
    setOutput,
    manifest,
    scanInput,
    setManifest,
    deselected,
    setDeselected,
  };
}

type ExplorerState = ReturnType<typeof useExplorerState>;

const SKIP_REASONS: Record<SkippedPath["reason"], string> = {
  symlink: "symbolic link (not followed)",
  symlink_loop: "symbolic link loop",
  hidden: "hidden",
  output_directory: "output folder",
  permission_denied: "permission denied",
  unreadable: "unreadable",
};

interface Selection {
  deselected: ReadonlySet<string>;
  /** Select or deselect the given files. */
  set: (paths: string[], selected: boolean) => void;
}

/** What earlier jobs already converted into the output folder. */
interface Outputs {
  results: ReadonlyMap<string, ResultSummary> | null;
  /** Conversions by other engines kept as `Name (engine).md`, by source path. */
  variants: ReadonlyMap<string, ResultSummary[]>;
  onPreview: (file: string, variant?: string | null) => void;
  /** Converts one file; absent until the settings are loaded. */
  onConvert?: (file: string) => void;
}

export function FileExplorer({
  state,
  onOpenConversionSettings,
  onOpenSettings,
  onPreview,
}: {
  state: ExplorerState;
  onOpenConversionSettings: () => void;
  onOpenSettings: () => void;
  onPreview: (output: string, file: string, variant?: string | null) => void;
}) {
  const { client } = useBackend();
  const { input, setInput, output, setOutput, manifest, setManifest } = state;
  const { results } = useResults(client, manifest?.output_root ?? null);
  const variants = useMemo(() => {
    const byFile = new Map<string, ResultSummary[]>();
    for (const result of results?.values() ?? []) {
      if (!result.variant) continue;
      byFile.set(result.relative_path, [...(byFile.get(result.relative_path) ?? []), result]);
    }
    return byFile;
  }, [results]);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Installed or not is enough for the picker: no engine process is started here.
  const engines = useEngines(client, { probe: false });
  const formats = useFormats(client);
  const kinds = formatNames(formats);
  const converter = useConverter(client, manifest, state.scanInput, engines.engines);
  const canConvert =
    !!converter.engine &&
    (engines.engines === null ||
      engines.engines.some((e) => e.id === converter.engine && e.state !== "not_installed"));

  async function scan(inputPath = input, outputPath = output) {
    if (!client || !inputPath.trim() || !outputPath.trim()) return;
    setScanning(true);
    setError(null);
    try {
      const scanned = inputPath.trim();
      setManifest(
        await call(
          client.POST("/api/v1/scan", { body: { input: scanned, output: outputPath.trim() } }),
        ),
        scanned,
      );
    } catch (exc) {
      setManifest(null);
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setScanning(false);
    }
  }

  /** A new input: suggests an output folder if there is none yet, then scans. */
  function chooseInput(path: string) {
    setInput(path);
    const out = output.trim() || suggestOutputDir(path, formats);
    if (!output.trim()) setOutput(out);
    void scan(path, out);
  }

  async function pick(which: "folder" | "file" | "output") {
    const current = which === "output" ? output : input;
    const selected = await open({
      directory: which !== "file",
      multiple: false,
      defaultPath: current || undefined,
      title:
        which === "folder"
          ? "Select a folder with documents"
          : which === "file"
            ? `Select a ${kinds} file`
            : "Select the output folder",
      filters: which === "file" ? pickerFilters(formats) : undefined,
    });
    if (typeof selected !== "string") return;
    if (which === "output") setOutput(selected);
    else chooseInput(selected);
  }

  const dragging = useFileDrop(chooseInput);

  return (
    <div className="flex flex-col gap-4">
      <ScreenHeader title="Convert" />
      <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="flex min-w-0 flex-col gap-4">
          <Card
            className={cn(
              "relative transition-colors",
              dragging && "border-primary ring-2 ring-primary",
            )}
          >
            <CardContent className="grid gap-4">
              <div className="grid gap-1.5">
                <Label htmlFor="input-path">Input</Label>
                <div className="flex gap-2">
                  <Input
                    id="input-path"
                    value={input}
                    placeholder={`A folder or a ${kinds} file, or drop one here`}
                    spellCheck={false}
                    onChange={(e) => setInput(e.target.value)}
                    className="font-mono text-sm"
                  />
                  <Button variant="outline" onClick={() => pick("folder")} title="Choose a folder">
                    <FolderOpen />
                    Folder
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() => pick("file")}
                    title={`Choose a ${kinds} file`}
                  >
                    <FileText />
                    File
                  </Button>
                </div>
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="output-dir">Output folder</Label>
                <div className="flex gap-2">
                  <Input
                    id="output-dir"
                    value={output}
                    placeholder="/path/to/University_MD"
                    spellCheck={false}
                    onChange={(e) => setOutput(e.target.value)}
                    className="font-mono text-sm"
                  />
                  <Button variant="outline" onClick={() => pick("output")}>
                    <FolderOpen />
                    Browse
                  </Button>
                </div>
              </div>
              <div className="flex items-center gap-3">
                <Button
                  onClick={() => scan()}
                  disabled={!client || scanning || !input.trim() || !output.trim()}
                >
                  {scanning ? <Loader2 className="animate-spin" /> : <ScanSearch />}
                  Scan
                </Button>
                {!client && (
                  <span className="text-sm text-muted-foreground">Waiting for the backend…</span>
                )}
              </div>
            </CardContent>
            {dragging && (
              <div className="pointer-events-none absolute inset-0 flex items-center justify-center rounded-xl bg-background/90 text-sm font-medium text-primary">
                <Upload className="mr-2 size-4" />
                Drop a {kinds} file or a folder to scan it
              </div>
            )}
          </Card>

          {error && (
            <Alert variant="destructive">
              <AlertTriangle />
              <AlertTitle>Scan failed</AlertTitle>
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}

          {!manifest && !error && (
            <button
              type="button"
              onClick={() => pick("folder")}
              className={cn(
                "flex flex-col items-center gap-2 rounded-xl border-2 border-dashed py-10 text-sm transition-colors",
                "border-foreground/25 bg-muted/60 text-foreground/80 hover:border-primary/60 hover:bg-muted",
                dragging && "border-primary bg-primary/10 text-primary",
              )}
            >
              <span className="flex size-10 items-center justify-center rounded-full bg-background shadow-sm">
                <Upload className="size-5" />
              </span>
              <span className="font-medium">Drop a {kinds} file or a folder here</span>
              <span className="text-xs text-muted-foreground">or click to choose a folder</span>
            </button>
          )}

          {manifest && (
            <ScanResult
              manifest={manifest}
              formats={formats}
              onOpenSettings={onOpenSettings}
              outputs={{
                results,
                variants,
                onPreview: (file, variant) => onPreview(manifest.output_root, file, variant),
                onConvert: canConvert ? (file) => converter.submit([file]) : undefined,
              }}
              selection={{
                deselected: state.deselected,
                set: (paths, selected) => {
                  const next = new Set(state.deselected);
                  for (const path of paths) {
                    if (selected) next.delete(path);
                    else next.add(path);
                  }
                  state.setDeselected(next);
                },
              }}
            />
          )}
          {manifest && client && (manifest.entries ?? []).length > 0 && (
            <ConvertBar
              converter={converter}
              engines={engines.engines}
              selected={(manifest.entries ?? [])
                .filter((e) => !state.deselected.has(e.relative_path))
                .map((e) => e.relative_path)}
              onOpenConversionSettings={onOpenConversionSettings}
            />
          )}
        </div>
        <aside className="min-w-0 lg:sticky lg:top-0 lg:max-h-[calc(100vh-4rem)] lg:overflow-x-hidden lg:overflow-y-auto">
          <QueuePanel onPreview={onPreview} />
        </aside>
      </div>
    </div>
  );
}

/** Whether a file is dragged over the window; calls `onDrop` with the first dropped path. */
function useFileDrop(onDrop: (path: string) => void): boolean {
  const [over, setOver] = useState(false);
  const latest = useRef(onDrop);
  useEffect(() => {
    latest.current = onDrop;
  });
  useEffect(() => {
    if (!isTauri()) return;
    let cancelled = false;
    let unlisten: (() => void) | undefined;
    getCurrentWebview()
      .onDragDropEvent(({ payload }) => {
        if (payload.type === "enter" || payload.type === "over") setOver(true);
        else if (payload.type === "leave") setOver(false);
        else {
          setOver(false);
          const path = payload.paths[0];
          if (path) latest.current(path);
        }
      })
      .then(
        (fn) => (cancelled ? fn() : (unlisten = fn)),
        () => undefined,
      );
    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);
  return over;
}

interface Converter {
  settings: Settings | null;
  engine: string | null | undefined;
  submitting: boolean;
  error: string | null;
  submit: (files: string[]) => Promise<void>;
  /** Make `engine` the saved default engine. */
  setEngine: (engine: string) => Promise<void>;
}

/** Submits jobs with the default conversion settings. */
/** The options an engine converts with: its own settings from Conversion Settings. */
function convertOptions(
  conversion: ConversionDefaults,
  engineId: string,
  engines: EngineStatus[] | null,
): ConvertOptions {
  const values = engineSettingsFor(
    conversion,
    engineId,
    engines?.find((e) => e.id === engineId),
  );
  // Nothing stored and no schema loaded: the backend's defaults.
  return {
    ...(values ?? { profile: "balanced", ocr: "auto", images: "files", device: "auto" }),
    languages: [],
    engine_options: {},
  };
}

function useConverter(
  client: ApiClient | null,
  manifest: Manifest | null,
  scanInput: string,
  engines: EngineStatus[] | null,
): Converter {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!client) return;
    call(client.GET("/api/v1/settings")).then(setSettings, (exc: Error) => setError(exc.message));
  }, [client]);

  const defaults = settings?.conversion;
  const engine = defaults?.engine;

  async function submit(files: string[]) {
    if (!client || !manifest || !settings || !defaults || !engine) return;
    setSubmitting(true);
    setError(null);
    const body: JobRequest = {
      // The scanned file itself, so a single file does not rescan its whole folder.
      input: scanInput || manifest.input_root,
      output: manifest.output_root,
      // Always the exact files shown, even when all are selected: files added since the
      // scan are not converted silently, and removed ones are reported.
      files,
      options: {
        engine,
        fallback_engines: defaults.fallback_engines ?? [],
        existing_output: defaults.overwrite ? "overwrite" : "skip",
        optimization: defaults.optimization,
        tokenizer: settings.tokens.tokenizer,
        min_chars_per_page: settings.inspection.min_chars_per_page,
        // Each engine converts with its own settings, a fallback too.
        convert: convertOptions(defaults, engine, engines),
        fallback_convert: Object.fromEntries(
          (defaults.fallback_engines ?? []).map((id) => [
            id,
            convertOptions(defaults, id, engines),
          ]),
        ),
      },
    };
    try {
      await call(client.POST("/api/v1/jobs", { body }));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setSubmitting(false);
    }
  }

  async function setEngine(next: string) {
    if (!client) return;
    setError(null);
    try {
      // The saved settings, not ours: change the engine and nothing else.
      const saved = await call(client.GET("/api/v1/settings"));
      const conversion = {
        ...saved.conversion,
        engine: next,
        fallback_engines: (saved.conversion.fallback_engines ?? []).filter((id) => id !== next),
      };
      setSettings(await call(client.PUT("/api/v1/settings", { body: { ...saved, conversion } })));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }

  return { settings, engine, submitting, error, submit, setEngine };
}

function ScanResult({
  manifest,
  formats,
  selection,
  outputs,
  onOpenSettings,
}: {
  manifest: Manifest;
  formats: FormatInfo[] | null;
  selection: Selection;
  outputs: Outputs;
  onOpenSettings: () => void;
}) {
  const entries = manifest.entries ?? [];
  const skipped = manifest.skipped ?? [];
  const links = useMemo(
    () => new Map((manifest.links ?? []).map((l) => [l.relative_path, l.target])),
    [manifest.links],
  );
  const tree = useMemo(() => buildTree(entries, (e) => e.relative_path), [entries]);
  const totalSize = entries.reduce((sum, e) => sum + e.size_bytes, 0);
  const collisions = entries.filter((e) => (e.issues ?? []).includes("output_collision")).length;

  return (
    <>
      <div className="flex flex-wrap gap-2 text-sm">
        <Badge variant="secondary">
          {fileCountText(
            entries.map((e) => e.relative_path),
            formats,
          )}
        </Badge>
        <Badge variant="secondary">{plural(countDirs(tree), "folder")}</Badge>
        <Badge variant="secondary">{humanSize(totalSize)}</Badge>
        {collisions > 0 && (
          <Badge variant="destructive">{plural(collisions, "output collision")}</Badge>
        )}
        {skipped.length > 0 && <Badge variant="outline">{skipped.length} skipped</Badge>}
      </div>

      {collisions > 0 && (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>Output name collisions</AlertTitle>
          <AlertDescription>
            Some files would produce the same output path on case-insensitive file systems (for
            example <code>a.pdf</code> and <code>a.PDF</code>). They are flagged, never renamed
            automatically.
          </AlertDescription>
        </Alert>
      )}

      <Card className="gap-3">
        <CardHeader className="flex items-center gap-2">
          {entries.length > 0 && (
            <Checkbox
              aria-label="Select all files"
              checked={checkState(entries.length, entries.length - selection.deselected.size)}
              onCheckedChange={() =>
                selection.set(
                  entries.map((e) => e.relative_path),
                  selection.deselected.size > 0,
                )
              }
            />
          )}
          <CardTitle className="text-base">
            {baseName(manifest.input_root)}
            <span className="font-normal text-muted-foreground">
              {" "}
              → {baseName(manifest.output_root)}
            </span>
          </CardTitle>
        </CardHeader>
        <CardContent>
          {entries.length === 0 ? (
            <p className="text-sm text-muted-foreground">No {formatNames(formats)} files found.</p>
          ) : (
            <ul role="tree" className="text-sm">
              {tree.children.map((node) => (
                <TreeRow
                  key={node.path}
                  node={node}
                  depth={0}
                  selection={selection}
                  outputs={outputs}
                  links={links}
                />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      {skipped.length > 0 && (
        <Card className="gap-3">
          <CardHeader className="flex items-baseline justify-between gap-2">
            <CardTitle className="text-base">Skipped</CardTitle>
            {skipped.some((s) => s.reason === "symlink") && (
              <button
                type="button"
                className="text-xs text-muted-foreground underline underline-offset-2 hover:text-foreground"
                onClick={onOpenSettings}
              >
                Follow links in Settings
              </button>
            )}
          </CardHeader>
          <CardContent>
            <ul className="space-y-1 text-sm">
              {skipped.map((s) => (
                <li key={s.path} className="flex gap-2">
                  <span className="truncate font-mono text-xs">{s.path}</span>
                  <span className="shrink-0 text-muted-foreground">
                    — {SKIP_REASONS[s.reason]}
                    {s.detail ? ` (${s.detail})` : ""}
                  </span>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}
    </>
  );
}

/** Followed symbolic links: relative path of the link → its real target. */
type Links = ReadonlyMap<string, string>;

function LinkMark({ target }: { target?: string }) {
  if (!target) return null;
  return (
    <Link2
      className="size-3.5 shrink-0 text-muted-foreground"
      aria-label={`Symbolic link to ${target}`}
    >
      <title>{`Symbolic link → ${target}`}</title>
    </Link2>
  );
}

function checkState(total: number, selected: number): boolean | "indeterminate" {
  return selected === total ? true : selected === 0 ? false : "indeterminate";
}

function TreeRow({
  node,
  depth,
  selection,
  outputs,
  links,
}: {
  node: TreeNode<ManifestEntry>;
  depth: number;
  selection: Selection;
  outputs: Outputs;
  links: Links;
}) {
  const indent = { paddingLeft: `${depth * 1.25 + 0.25}rem` };
  if (node.kind === "file") {
    return (
      <FileRow
        entry={node.item}
        name={node.name}
        style={indent}
        selection={selection}
        outputs={outputs}
        link={links.get(node.path)}
      />
    );
  }
  return (
    <DirRow
      dir={node}
      depth={depth}
      style={indent}
      selection={selection}
      outputs={outputs}
      links={links}
    />
  );
}

function DirRow({
  dir,
  depth,
  style,
  selection,
  outputs,
  links,
}: {
  dir: TreeDir<ManifestEntry>;
  depth: number;
  style: React.CSSProperties;
  selection: Selection;
  outputs: Outputs;
  links: Links;
}) {
  const [expanded, setExpanded] = useState(depth < 2);
  const paths = useMemo(() => filePaths(dir), [dir]);
  const selected = paths.filter((p) => !selection.deselected.has(p)).length;
  const Chevron = expanded ? ChevronDown : ChevronRight;
  return (
    <li role="treeitem" aria-expanded={expanded}>
      <div className="flex items-center gap-1.5 rounded pr-2 hover:bg-muted" style={style}>
        <Checkbox
          aria-label={`Select ${dir.name}`}
          checked={checkState(paths.length, selected)}
          onCheckedChange={() => selection.set(paths, selected < paths.length)}
        />
        <button
          type="button"
          onClick={() => setExpanded(!expanded)}
          className="flex flex-1 items-center gap-1.5 py-1 text-left"
        >
          <Chevron className="size-3.5 text-muted-foreground" />
          <Folder className="size-4 text-sky-600 dark:text-sky-400" />
          <span className="font-medium">{dir.name}</span>
          <LinkMark target={links.get(dir.path)} />
          <span className="text-xs text-muted-foreground">
            {selected === paths.length
              ? plural(dir.fileCount, "file")
              : `${selected} of ${plural(dir.fileCount, "file")}`}
          </span>
        </button>
      </div>
      {expanded && (
        <ul role="group">
          {dir.children.map((child) => (
            <TreeRow
              key={child.path}
              node={child}
              depth={depth + 1}
              selection={selection}
              outputs={outputs}
              links={links}
            />
          ))}
        </ul>
      )}
    </li>
  );
}

function FileRow({
  entry,
  name,
  style,
  selection,
  outputs,
  link,
}: {
  entry: ManifestEntry;
  name: string;
  style: React.CSSProperties;
  selection: Selection;
  outputs: Outputs;
  link?: string;
}) {
  const collision = (entry.issues ?? []).includes("output_collision");
  const result = outputs.results?.get(entry.relative_path);
  const state = result && freshness(result, entry);
  const selected = !selection.deselected.has(entry.relative_path);
  return (
    <li
      role="treeitem"
      className={cn(
        "group flex items-center gap-1.5 rounded py-1 pr-2 hover:bg-muted",
        collision && "bg-destructive/5",
      )}
      style={style}
      title={entry.source_path}
    >
      <Checkbox
        aria-label={`Select ${name}`}
        checked={selected}
        onCheckedChange={() => selection.set([entry.relative_path], !selected)}
      />
      <span className="size-3.5" />
      <FileText className="size-4 text-red-500" />
      <span className="truncate">{name}</span>
      <LinkMark target={link} />
      {collision && <Badge variant="destructive">collision</Badge>}
      {result &&
        (state === "current" ? (
          <Badge
            variant="secondary"
            title={`Converted ${new Date(result.converted_at).toLocaleString()}`}
          >
            converted · {result.engine_id}
          </Badge>
        ) : (
          <Badge
            variant="outline"
            className="text-amber-600 dark:text-amber-400"
            title="The source file changed after it was converted. Convert it again to refresh."
          >
            outdated · {result.engine_id}
          </Badge>
        ))}
      {result?.quality && <QualityBadge status={result.quality.status} />}
      {outputs.variants.get(entry.relative_path)?.map((variant) => (
        <button
          key={variant.variant}
          type="button"
          onClick={() => outputs.onPreview(entry.relative_path, variant.variant)}
          title={
            `${variant.output_relative_path}, converted ` +
            `${new Date(variant.converted_at).toLocaleString()}` +
            (freshness(variant, entry) === "current" ? "" : ". The source file changed since.") +
            " Click to preview."
          }
          className={cn(
            "shrink-0 cursor-pointer rounded-md border px-1.5 text-xs leading-5 hover:bg-background",
            freshness(variant, entry) === "current"
              ? "text-muted-foreground hover:text-foreground"
              : "text-amber-600 dark:text-amber-400",
          )}
        >
          + {variant.variant}
        </button>
      ))}
      {result && (
        <Button
          variant="ghost"
          size="sm"
          className="h-6 px-2 text-xs"
          onClick={() => outputs.onPreview(entry.relative_path)}
        >
          <Columns2 />
          Preview
        </Button>
      )}
      <span className="ml-auto shrink-0 text-xs tabular-nums text-muted-foreground">
        {humanSize(entry.size_bytes)}
      </span>
      {outputs.onConvert && (
        <Button
          variant="ghost"
          size="icon"
          className="size-6 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
          title={`Convert ${name}`}
          aria-label={`Convert ${name}`}
          onClick={() => outputs.onConvert?.(entry.relative_path)}
        >
          <Play className="size-3.5" />
        </Button>
      )}
    </li>
  );
}

function ConvertBar({
  converter,
  engines,
  selected,
  onOpenConversionSettings,
}: {
  converter: Converter;
  engines: EngineStatus[] | null;
  selected: string[];
  onOpenConversionSettings: () => void;
}) {
  const { settings, engine, submitting, error } = converter;
  const defaults = settings?.conversion;
  const installed = (engines ?? []).filter((e) => e.state !== "not_installed");
  // The engine's own profile: each engine stores its settings.
  const profile =
    defaults && engine
      ? engineSettingsFor(
          defaults,
          engine,
          engines?.find((e) => e.id === engine),
        )?.profile
      : undefined;
  /** The saved engine is gone (uninstalled, or unknown to this version). */
  const engineMissing = engines !== null && !!engine && !installed.some((e) => e.id === engine);
  const settingsLink = (label: string) => (
    <button
      type="button"
      className="underline underline-offset-2 hover:text-foreground"
      onClick={onOpenConversionSettings}
    >
      {label}
    </button>
  );

  return (
    <Card className="sticky bottom-0 py-4">
      <CardContent className="flex flex-wrap items-center gap-3 px-4">
        <Button
          onClick={() => converter.submit(selected)}
          disabled={!engine || engineMissing || submitting || selected.length === 0}
        >
          {submitting ? <Loader2 className="animate-spin" /> : <Play />}
          Convert {plural(selected.length, "file")}
        </Button>
        {settings && engines && installed.length === 0 && (
          <span className="text-sm text-muted-foreground">
            No engine installed yet. {settingsLink("Open Conversion Settings")}
          </span>
        )}
        {defaults && installed.length > 0 && (
          <>
            <Select value={engine ?? ""} onValueChange={(id) => void converter.setEngine(id)}>
              <SelectTrigger size="sm" className="min-w-36" aria-label="Engine">
                <SelectValue placeholder="Choose an engine" />
              </SelectTrigger>
              <SelectContent>
                {installed.map((e) => (
                  <SelectItem key={e.id} value={e.id}>
                    {e.name}
                  </SelectItem>
                ))}
                {engineMissing && (
                  <SelectItem value={engine}>
                    {engine} <span className="text-muted-foreground">(not installed)</span>
                  </SelectItem>
                )}
              </SelectContent>
            </Select>
            <span className="text-sm text-muted-foreground">
              {profile && `${PROFILE_LABELS[profile].toLowerCase()} · `}
              {defaults.optimization !== "none" &&
                `${OPTIMIZATION_MODES[defaults.optimization].label.toLowerCase()} · `}
              {settingsLink("settings")}
            </span>
          </>
        )}
        {engineMissing && (
          <p className="w-full text-sm text-amber-600 dark:text-amber-400">
            The chosen engine is not installed. Pick another one or install it in Conversion
            Settings.
          </p>
        )}
        {error && <p className="w-full text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}
