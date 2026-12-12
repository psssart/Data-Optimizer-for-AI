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

/** Whether a result's source can be drawn next to its Markdown (only PDFs, for now). */
export function isPreviewable(
  sourceFormat: string | null | undefined,
  formats: readonly FormatInfo[] | null,
): boolean {
  // Before the list loads, and for results converted before formats existed, a PDF is assumed:
  // that was the only format then.
  if (!sourceFormat) return true;
  if (!formats) return sourceFormat === "pdf";
  return formats.find((f) => f.id === sourceFormat)?.previewable ?? false;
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
