import type { BookSection, ManifestEntry, MarkdownSegment, ResultSummary } from "@/api/client";

/**
 * The path of an image linked from raw Markdown, relative to the result's raw directory,
 * or `null` for links the preview never loads (remote URLs, `data:`, absolute paths,
 * anything leaving the directory). The backend checks the path again.
 */
export function assetPath(src: string | undefined): string | null {
  if (!src) return null;
  const trimmed = src.trim();
  if (/^[a-z][a-z0-9+.-]*:/i.test(trimmed) || trimmed.startsWith("/") || trimmed.startsWith("\\")) {
    return null;
  }
  let decoded: string;
  try {
    decoded = decodeURIComponent(trimmed.split(/[?#]/)[0] ?? "");
  } catch {
    return null;
  }
  const parts = decoded.split("/").filter((part) => part !== "" && part !== ".");
  if (parts.length === 0 || parts.some((part) => part === ".." || part.includes("\\"))) {
    return null;
  }
  return parts.join("/");
}

export type Freshness = "current" | "outdated";

/** Whether the scanned PDF still looks like the one that was converted (size and mtime). */
export function freshness(result: ResultSummary, entry: ManifestEntry): Freshness {
  if (result.source_size_bytes != null && result.source_size_bytes !== entry.size_bytes) {
    return "outdated";
  }
  return Date.parse(result.source_modified_at) === Date.parse(entry.modified_at)
    ? "current"
    : "outdated";
}

/** Index of the segment that shows `page`: its own, or the last one before it. */
export function segmentForPage(segments: MarkdownSegment[], page: number): number | null {
  let found: number | null = null;
  for (const [index, segment] of segments.entries()) {
    if (segment.page == null) continue;
    if (segment.page > page) break;
    found = index;
  }
  return found ?? (segments.length > 0 ? 0 : null);
}

/** A spreadsheet column's letters by its 1-based number: 1 → `A`, 27 → `AA`. */
export function columnLetters(column: number): string {
  let letters = "";
  for (let n = column; n > 0; n = Math.floor((n - 1) / 26)) {
    letters = String.fromCharCode(65 + ((n - 1) % 26)) + letters;
  }
  return letters;
}

/** A book's section in a list: `3. The Trial`, or `Section 3` without a heading. */
export function sectionLabel(section: BookSection): string {
  const name = section.title ? `${section.number}. ${section.title}` : `Section ${section.number}`;
  if (section.problem) return `${name} (can't be read)`;
  return section.auxiliary ? `${name} (auxiliary)` : name;
}
