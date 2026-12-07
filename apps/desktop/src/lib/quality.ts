import type { CheckStatus, FileQuality } from "@/api/client";

/** Most severe first. Files never checked come after those with warnings: unknown, not fine. */
export const STATUS_ORDER: readonly CheckStatus[] = ["fail", "warn", "unverifiable", "pass"];

export type FileFilter =
  | { kind: "all" }
  | { kind: "review" }
  | { kind: "status"; status: CheckStatus }
  | { kind: "not_checked" }
  | { kind: "outdated" }
  /** Files this check failed or warned about. */
  | { kind: "check"; check: string };

function rank(status: CheckStatus | null): number {
  if (status === null) return 2;
  const index = STATUS_ORDER.indexOf(status);
  return index < 2 ? index : index + 1;
}

export function findingsOf(file: FileQuality): number {
  return Object.values(file.findings).reduce((n, count) => n + count, 0);
}

/** Worst status first, then most findings, then by path. */
export function sortWorstFirst(files: readonly FileQuality[]): FileQuality[] {
  return [...files].sort(
    (a, b) =>
      rank(a.status) - rank(b.status) ||
      findingsOf(b) - findingsOf(a) ||
      a.relative_path.localeCompare(b.relative_path) ||
      (a.variant ?? "").localeCompare(b.variant ?? ""),
  );
}

export function matchesFilter(file: FileQuality, filter: FileFilter): boolean {
  switch (filter.kind) {
    case "all":
      return true;
    case "review":
      return file.status === "fail" || file.status === "warn";
    case "status":
      return file.status === filter.status;
    case "not_checked":
      return file.status === null;
    case "outdated":
      return file.outdated;
    case "check": {
      const status = file.checks[filter.check];
      return status === "fail" || status === "warn";
    }
  }
}

/** Filtered by `filter` and a case-insensitive search of the source and Markdown paths. */
export function filterFiles(
  files: readonly FileQuality[],
  filter: FileFilter,
  search: string,
): FileQuality[] {
  const needle = search.trim().toLowerCase();
  return files.filter(
    (file) =>
      matchesFilter(file, filter) &&
      (!needle ||
        file.relative_path.toLowerCase().includes(needle) ||
        file.output_relative_path.toLowerCase().includes(needle)),
  );
}

/** Files whose stored results are missing or from an older version of the checks. */
export function staleFiles(files: readonly FileQuality[]): FileQuality[] {
  return files.filter((file) => file.status === null || file.outdated);
}

/** Where "Save report…" suggests writing: inside the output folder, in its path style. */
export function defaultReportPath(output: string, extension: "md" | "json" = "md"): string {
  const trimmed = output.replace(/[\\/]+$/, "");
  const separator = trimmed.includes("\\") && !trimmed.includes("/") ? "\\" : "/";
  return `${trimmed}${separator}quality-report.${extension}`;
}
