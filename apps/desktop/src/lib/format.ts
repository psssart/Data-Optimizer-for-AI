import type { FormatInfo, PageUnit } from "@/api/client";

import { isDocumentPath } from "./formats";

const UNITS = ["B", "KB", "MB", "GB", "TB"];

export function humanSize(bytes: number): string {
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return unit === 0 ? `${value} B` : `${value.toFixed(1)} ${UNITS[unit]}`;
}

export function plural(count: number, singular: string, pluralForm = `${singular}s`): string {
  return `${count} ${count === 1 ? singular : pluralForm}`;
}

/**
 * Whether a source's units have numbers worth showing. A format without stored pages
 * (`document`) is one unit as a whole: its "page 1" is the file.
 */
export function isNumbered(unit: PageUnit): boolean {
  return unit !== "document";
}

/** `3 pages` or `1 slide`; `null` for a unit that is the whole file. */
export function unitCount(count: number, unit: PageUnit): string | null {
  return isNumbered(unit) ? plural(count, unit) : null;
}

/**
 * Pages, slides, sheets and sections of many files: `12 pages, 30 slides`, leaving out a
 * kind there is none of (`0 pages` when there is none of any). Word documents have no
 * numbered units.
 */
export function unitTotals(pages: number, slides: number, sheets = 0, sections = 0): string {
  const counts: [number, string][] = [
    [pages, "page"],
    [slides, "slide"],
    [sheets, "sheet"],
    [sections, "section"],
  ];
  const parts = counts.filter(([count]) => count > 0).map(([count, noun]) => plural(count, noun));
  return parts.length > 0 ? parts.join(", ") : plural(0, "page");
}

/** Last path component, for both POSIX and Windows paths. */
export function baseName(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, "");
  return trimmed.split(/[\\/]/).pop() ?? trimmed;
}

/**
 * Suggested output folder next to the input one: `University` → `University_MD`. A single
 * document (of one of `formats`) goes next to its folder's Markdown twin: `Docs/a.pdf` →
 * `Docs_MD`.
 */
export function suggestOutputDir(input: string, formats: readonly FormatInfo[] | null): string {
  let trimmed = input.trim().replace(/[\\/]+$/, "");
  if (isDocumentPath(trimmed, formats)) trimmed = trimmed.replace(/[\\/][^\\/]*$/, "");
  return trimmed ? `${trimmed}_MD` : "";
}

/** Short human duration: `850 ms`, `12.3 s`, `4 min 5 s`, `2 h 3 min`. */
export function formatDuration(ms: number): string {
  const seconds = ms / 1000;
  if (seconds < 1) return `${Math.round(ms)} ms`;
  if (seconds < 60) return `${seconds.toFixed(1)} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ${Math.floor(seconds % 60)} s`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}
