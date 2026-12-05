import { open } from "@tauri-apps/plugin-dialog";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  Columns2,
  FileText,
  Folder,
  FolderOpen,
  Loader2,
  Play,
  ScanSearch,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import {
  call,
  type ApiClient,
  type JobRequest,
  type Manifest,
  type ManifestEntry,
  type ResultSummary,
  type Settings,
  type SkippedPath,
} from "@/api/client";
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
import { baseName, humanSize, plural, suggestOutputDir } from "@/lib/format";
import { freshness } from "@/lib/preview";
import { buildTree, countDirs, filePaths, type TreeDir, type TreeNode } from "@/lib/tree";
import { cn } from "@/lib/utils";
import { OPTIMIZATION_MODES } from "@/screens/ConversionScreen";

export function useExplorerState() {
  const [input, setInput] = useState("");
  const [output, setOutput] = useState("");
  const [manifest, setManifestState] = useState<Manifest | null>(null);
  /** Relative paths the user unticked; everything else in the manifest is selected. */
  const [deselected, setDeselected] = useState<ReadonlySet<string>>(new Set());
  const setManifest = (next: Manifest | null) => {
    setManifestState(next);
    setDeselected(new Set());
  };
  return { input, setInput, output, setOutput, manifest, setManifest, deselected, setDeselected };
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
  onPreview: (file: string) => void;
}

export function FileExplorer({
  state,
  onConverting,
  onOpenConversionSettings,
  onPreview,
}: {
  state: ExplorerState;
  /** Called after a job was submitted. */
  onConverting: () => void;
  onOpenConversionSettings: () => void;
  onPreview: (output: string, file: string) => void;
}) {
  const { client } = useBackend();
  const { input, setInput, output, setOutput, manifest, setManifest } = state;
  const { results } = useResults(client, manifest?.output_root ?? null);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function pick(which: "input" | "output") {
    const current = which === "input" ? input : output;
    const selected = await open({
      directory: true,
      multiple: false,
      defaultPath: current || undefined,
      title: which === "input" ? "Select the folder with PDFs" : "Select the output folder",
    });
    if (typeof selected !== "string") return;
    if (which === "input") {
      setInput(selected);
      if (!output) setOutput(suggestOutputDir(selected));
    } else {
      setOutput(selected);
    }
  }

  async function scan() {
    if (!client) return;
    setScanning(true);
    setError(null);
    try {
      setManifest(
        await call(
          client.POST("/api/v1/scan", { body: { input: input.trim(), output: output.trim() } }),
        ),
      );
    } catch (exc) {
      setManifest(null);
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setScanning(false);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <ScreenHeader
        title="File Explorer"
        description="Choose a folder of PDFs and where the Markdown should go. Originals are never modified."
      />

      <Card>
        <CardContent className="grid gap-4">
          <FolderField
            id="input-dir"
            label="Input folder"
            value={input}
            placeholder="/path/to/University"
            onChange={setInput}
            onBrowse={() => pick("input")}
          />
          <FolderField
            id="output-dir"
            label="Output folder"
            value={output}
            placeholder="/path/to/University_MD"
            onChange={setOutput}
            onBrowse={() => pick("output")}
          />
          <div className="flex items-center gap-3">
            <Button
              onClick={scan}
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
      </Card>

      {error && (
        <Alert variant="destructive">
          <AlertTriangle />
          <AlertTitle>Scan failed</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {manifest && (
        <ScanResult
          manifest={manifest}
          outputs={{
            results,
            onPreview: (file) => onPreview(manifest.output_root, file),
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
          client={client}
          manifest={manifest}
          deselected={state.deselected}
          onConverting={onConverting}
          onOpenConversionSettings={onOpenConversionSettings}
        />
      )}
    </div>
  );
}

function FolderField(props: {
  id: string;
  label: string;
  value: string;
  placeholder: string;
  onChange: (value: string) => void;
  onBrowse: () => void;
}) {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={props.id}>{props.label}</Label>
      <div className="flex gap-2">
        <Input
          id={props.id}
          value={props.value}
          placeholder={props.placeholder}
          spellCheck={false}
          onChange={(e) => props.onChange(e.target.value)}
          className="font-mono text-sm"
        />
        <Button variant="outline" onClick={props.onBrowse}>
          <FolderOpen />
          Browse…
        </Button>
      </div>
    </div>
  );
}

function ScanResult({
  manifest,
  selection,
  outputs,
}: {
  manifest: Manifest;
  selection: Selection;
  outputs: Outputs;
}) {
  const entries = manifest.entries ?? [];
  const skipped = manifest.skipped ?? [];
  const tree = useMemo(() => buildTree(entries, (e) => e.relative_path), [entries]);
  const totalSize = entries.reduce((sum, e) => sum + e.size_bytes, 0);
  const collisions = entries.filter((e) => (e.issues ?? []).includes("output_collision")).length;

  return (
    <>
      <div className="flex flex-wrap gap-2 text-sm">
        <Badge variant="secondary">{plural(entries.length, "PDF file")}</Badge>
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
            <p className="text-sm text-muted-foreground">No PDF files found.</p>
          ) : (
            <ul role="tree" className="text-sm">
              {tree.children.map((node) => (
                <TreeRow
                  key={node.path}
                  node={node}
                  depth={0}
                  selection={selection}
                  outputs={outputs}
                />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      {skipped.length > 0 && (
        <Card className="gap-3">
          <CardHeader>
            <CardTitle className="text-base">Skipped</CardTitle>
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

function checkState(total: number, selected: number): boolean | "indeterminate" {
  return selected === total ? true : selected === 0 ? false : "indeterminate";
}

function TreeRow({
  node,
  depth,
  selection,
  outputs,
}: {
  node: TreeNode<ManifestEntry>;
  depth: number;
  selection: Selection;
  outputs: Outputs;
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
      />
    );
  }
  return <DirRow dir={node} depth={depth} style={indent} selection={selection} outputs={outputs} />;
}

function DirRow({
  dir,
  depth,
  style,
  selection,
  outputs,
}: {
  dir: TreeDir<ManifestEntry>;
  depth: number;
  style: React.CSSProperties;
  selection: Selection;
  outputs: Outputs;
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
          <Folder className="size-4 text-sky-600" />
          <span className="font-medium">{dir.name}</span>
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
}: {
  entry: ManifestEntry;
  name: string;
  style: React.CSSProperties;
  selection: Selection;
  outputs: Outputs;
}) {
  const collision = (entry.issues ?? []).includes("output_collision");
  const result = outputs.results?.get(entry.relative_path);
  const state = result && freshness(result, entry);
  const selected = !selection.deselected.has(entry.relative_path);
  return (
    <li
      role="treeitem"
      className={cn(
        "flex items-center gap-1.5 rounded py-1 pr-2 hover:bg-muted",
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
      <span className="truncate text-xs text-muted-foreground">
        → {baseName(entry.output_relative_path)}
      </span>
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
            className="text-amber-600"
            title="The PDF changed after it was converted. Convert it again to refresh."
          >
            outdated · {result.engine_id}
          </Badge>
        ))}
      {result?.quality && <QualityBadge status={result.quality.status} />}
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
    </li>
  );
}

function ConvertBar({
  client,
  manifest,
  deselected,
  onConverting,
  onOpenConversionSettings,
}: {
  client: ApiClient;
  manifest: Manifest;
  deselected: ReadonlySet<string>;
  onConverting: () => void;
  onOpenConversionSettings: () => void;
}) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const entries = manifest.entries ?? [];
  const selected = entries.filter((e) => !deselected.has(e.relative_path));

  useEffect(() => {
    call(client.GET("/api/v1/settings")).then(setSettings, (exc: Error) => setError(exc.message));
  }, [client]);

  const defaults = settings?.conversion;
  const engine = defaults?.engine;

  async function convert() {
    if (!settings || !defaults || !engine) return;
    setSubmitting(true);
    setError(null);
    const body: JobRequest = {
      input: manifest.input_root,
      output: manifest.output_root,
      // Always the exact files shown, even when all are selected: files added since the
      // scan are not converted silently, and removed ones are reported.
      files: selected.map((e) => e.relative_path),
      options: {
        engine,
        fallback_engines: defaults.fallback_engines ?? [],
        existing_output: defaults.overwrite ? "overwrite" : "skip",
        optimization: defaults.optimization,
        tokenizer: settings.tokens.tokenizer,
        min_chars_per_page: settings.inspection.min_chars_per_page,
        convert: {
          profile: defaults.profile,
          ocr: defaults.ocr,
          device: defaults.device,
          languages: [],
          engine_options: {},
        },
      },
    };
    try {
      await call(client.POST("/api/v1/jobs", { body }));
      onConverting();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Card className="sticky bottom-0 py-4">
      <CardContent className="flex flex-wrap items-center gap-3 px-4">
        <Button onClick={convert} disabled={!engine || submitting || selected.length === 0}>
          {submitting ? <Loader2 className="animate-spin" /> : <Play />}
          Convert {plural(selected.length, "file")}
        </Button>
        {settings && !engine && (
          <span className="text-sm text-muted-foreground">
            No engine chosen yet.{" "}
            <button
              type="button"
              className="underline underline-offset-2 hover:text-foreground"
              onClick={onOpenConversionSettings}
            >
              Open Conversion Settings
            </button>
          </span>
        )}
        {defaults && engine && (
          <span className="text-sm text-muted-foreground">
            {engine} · {defaults.profile.replace("_", " ")} · OCR {defaults.ocr} ·{" "}
            {defaults.overwrite ? "overwrite existing" : "skip existing"}
            {defaults.optimization !== "none" &&
              ` · ${OPTIMIZATION_MODES[defaults.optimization].label.toLowerCase()}`}{" "}
            <button
              type="button"
              className="underline underline-offset-2 hover:text-foreground"
              onClick={onOpenConversionSettings}
            >
              change
            </button>
          </span>
        )}
        {error && <p className="w-full text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}
