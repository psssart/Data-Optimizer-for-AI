import { open } from "@tauri-apps/plugin-dialog";
import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  FileText,
  Folder,
  FolderOpen,
  Loader2,
  ScanSearch,
} from "lucide-react";
import { useMemo, useState } from "react";

import { call, type Manifest, type ManifestEntry, type SkippedPath } from "@/api/client";
import { useBackend } from "@/backend/BackendContext";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { baseName, humanSize, plural, suggestOutputDir } from "@/lib/format";
import { buildTree, countDirs, type TreeDir, type TreeNode } from "@/lib/tree";
import { cn } from "@/lib/utils";

export function useExplorerState() {
  const [input, setInput] = useState("");
  const [output, setOutput] = useState("");
  const [manifest, setManifest] = useState<Manifest | null>(null);
  return { input, setInput, output, setOutput, manifest, setManifest };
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

export function FileExplorer({ state }: { state: ExplorerState }) {
  const { client } = useBackend();
  const { input, setInput, output, setOutput, manifest, setManifest } = state;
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

      {manifest && <ScanResult manifest={manifest} />}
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

function ScanResult({ manifest }: { manifest: Manifest }) {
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
        <CardHeader>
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
                <TreeRow key={node.path} node={node} depth={0} />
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

function TreeRow({ node, depth }: { node: TreeNode<ManifestEntry>; depth: number }) {
  const indent = { paddingLeft: `${depth * 1.25 + 0.25}rem` };
  if (node.kind === "file") return <FileRow entry={node.item} name={node.name} style={indent} />;
  return <DirRow dir={node} depth={depth} style={indent} />;
}

function DirRow({
  dir,
  depth,
  style,
}: {
  dir: TreeDir<ManifestEntry>;
  depth: number;
  style: React.CSSProperties;
}) {
  const [expanded, setExpanded] = useState(depth < 2);
  const Chevron = expanded ? ChevronDown : ChevronRight;
  return (
    <li role="treeitem" aria-expanded={expanded}>
      <button
        type="button"
        onClick={() => setExpanded(!expanded)}
        className="flex w-full items-center gap-1.5 rounded py-1 pr-2 text-left hover:bg-muted"
        style={style}
      >
        <Chevron className="size-3.5 text-muted-foreground" />
        <Folder className="size-4 text-sky-600" />
        <span className="font-medium">{dir.name}</span>
        <span className="text-xs text-muted-foreground">{plural(dir.fileCount, "file")}</span>
      </button>
      {expanded && (
        <ul role="group">
          {dir.children.map((child) => (
            <TreeRow key={child.path} node={child} depth={depth + 1} />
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
}: {
  entry: ManifestEntry;
  name: string;
  style: React.CSSProperties;
}) {
  const collision = (entry.issues ?? []).includes("output_collision");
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
      <span className="size-3.5" />
      <FileText className="size-4 text-red-500" />
      <span className="truncate">{name}</span>
      <span className="truncate text-xs text-muted-foreground">
        → {baseName(entry.output_relative_path)}
      </span>
      {collision && <Badge variant="destructive">collision</Badge>}
      <span className="ml-auto shrink-0 text-xs tabular-nums text-muted-foreground">
        {humanSize(entry.size_bytes)}
      </span>
    </li>
  );
}
