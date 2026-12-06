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

/** Last path component, for both POSIX and Windows paths. */
export function baseName(path: string): string {
  const trimmed = path.replace(/[\\/]+$/, "");
  return trimmed.split(/[\\/]/).pop() ?? trimmed;
}

/** Suggested output folder next to the input one: `University` → `University_MD`. */
export function suggestOutputDir(input: string): string {
  let trimmed = input.trim().replace(/[\\/]+$/, "");
  // A single document goes next to its folder's Markdown twin: `Docs/a.pdf` → `Docs_MD`.
  if (isDocumentPath(trimmed)) trimmed = trimmed.replace(/[\\/][^\\/]*$/, "");
  return trimmed ? `${trimmed}_MD` : "";
}

/** Whether the path names a PDF rather than a folder. */
export function isDocumentPath(path: string): boolean {
  return /\.pdf$/i.test(path.trim());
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
