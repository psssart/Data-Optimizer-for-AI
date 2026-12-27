import type { FormatInfo } from "@/api/client";

/**
 * Helpers over the source formats the backend lists (`GET /formats`). The app names no
 * format itself: a format added in the backend shows up in pickers and labels unchanged.
 */

/** The format a file name's extension belongs to (any letter case), or `null`. */
export function formatOfPath(
  path: string,
  formats: readonly FormatInfo[] | null,
): FormatInfo | null {
  const name = (path.trim().split(/[\\/]/).pop() ?? "").toLowerCase();
  return (
    formats?.find((f) =>
      f.extensions.some((ext) => name.endsWith(ext) && name.length > ext.length),
    ) ?? null
  );
}

/** Whether the path names a document of a listed format rather than a folder. */
export function isDocumentPath(path: string, formats: readonly FormatInfo[] | null): boolean {
  return formatOfPath(path, formats) !== null;
}

/** The formats' names for sentences: `PDF`, `PDF or PowerPoint`, `PDF, Word or PowerPoint`. */
export function formatNames(formats: readonly FormatInfo[] | null, conjunction = "or"): string {
  const names = (formats ?? []).map((f) => f.name);
  const last = names.pop();
  if (last === undefined) return "document";
  return names.length ? `${names.join(", ")} ${conjunction} ${last}` : last;
}

/** Every extension the formats have, for a list: `.pdf, .docx, .xlsx, .xlsm`. */
export function extensionList(formats: readonly FormatInfo[]): string {
  return formats.flatMap((f) => f.extensions).join(", ");
}

/**
 * A file dialog filter for every listed format, or `undefined` (no filter) while the list
 * is not loaded. Extensions are given in both cases: some dialogs match them exactly.
 */
export function pickerFilters(
  formats: readonly FormatInfo[] | null,
): { name: string; extensions: string[] }[] | undefined {
  if (!formats || formats.length === 0) return undefined;
  const extensions = formats.flatMap((f) => f.extensions.map((ext) => ext.replace(/^\./, "")));
  return [
    {
      name: formatNames(formats, "and"),
      extensions: [...new Set(extensions.flatMap((ext) => [ext, ext.toUpperCase()]))],
    },
  ];
}

/** A source path without its extension: `Math/Calculus.pdf` → `Math/Calculus`. */
export function withoutExtension(path: string): string {
  return path.replace(/\.[^./\\]+$/, "");
}

/**
 * How the Preview screen draws a source: pdf.js, docx-preview, a grid of the cells the
 * backend reads from a workbook (`GET /results/source/sheets`), or a sandboxed frame with the
 * page the backend made safe: a web page (`GET /results/source/page`) or a section of a book
 * (`GET /results/source/section`).
 */
export type SourceViewer = "pdf" | "docx" | "xlsx" | "html" | "epub";

/** Viewers by the media type of the formats they draw. */
const VIEWERS: Record<string, SourceViewer> = {
  "application/pdf": "pdf",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
  "text/html": "html",
  "application/epub+zip": "epub",
};

/**
 * The viewer that draws a result's source next to its Markdown, or `null`: only formats the
 * backend marks previewable and the app has a viewer for.
 */
export function sourceViewer(
  sourceFormat: string | null | undefined,
  formats: readonly FormatInfo[] | null,
): SourceViewer | null {
  // Before the list loads, and for results converted before formats existed, a PDF is assumed:
  // that was the only format then.
  if (!sourceFormat) return "pdf";
  if (!formats) return sourceFormat === "pdf" ? "pdf" : null;
  const format = formats.find((f) => f.id === sourceFormat);
  return format?.previewable ? (VIEWERS[format.media_type] ?? null) : null;
}

/** How many files there are, by format: `3 files (2 PDF, 1 PowerPoint)`, `2 PDF files`. */
export function fileCountText(
  paths: readonly string[],
  formats: readonly FormatInfo[] | null,
): string {
  const counts = new Map<string, number>();
  for (const path of paths) {
    const name = formatOfPath(path, formats)?.name ?? "other";
    counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  const files = `${paths.length} ${paths.length === 1 ? "file" : "files"}`;
  if (counts.size === 0 || !formats) return files;
  const [only] = counts.keys();
  if (counts.size === 1) return `${paths.length} ${only} ${paths.length === 1 ? "file" : "files"}`;
  return `${files} (${[...counts].map(([name, n]) => `${n} ${name}`).join(", ")})`;
}
