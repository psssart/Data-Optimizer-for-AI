import { useCallback, useEffect, useState } from "react";

import { useJobs } from "@/jobs/JobsContext";

import { call, type ApiClient, type ResultSummary } from "./client";

/**
 * The key of a result in {@link useResults}: the source path, plus the engine for a
 * conversion kept side by side as `Name (engine).md`. A plain source path is the key of
 * the `Name.md` result.
 */
export function resultKey(file: string, variant?: string | null): string {
  return variant ? `${file}\u0000${variant}` : file;
}

/** How a result is named in lists: `Math/Calculus.pdf (marker)` for a variant. */
export function resultLabel(file: string, variant?: string | null): string {
  return variant ? `${file} (${variant})` : file;
}

/**
 * Converted files in an output folder, by {@link resultKey}. Reloads when a job finishes a file,
 * so explorer badges and the preview list follow conversions.
 */
export function useResults(client: ApiClient | null, output: string | null) {
  const { jobs } = useJobs();
  const [results, setResults] = useState<ReadonlyMap<string, ResultSummary> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);
  const progress = jobs
    .filter((job) => job.output_root === output)
    .map((job) => `${job.id}:${job.summary.converted}`)
    .join(",");

  useEffect(() => {
    if (!client || !output) {
      setResults(null);
      return;
    }
    let cancelled = false;
    call(client.GET("/api/v1/results", { params: { query: { output } } })).then(
      (list) => {
        if (cancelled) return;
        setResults(
          new Map(list.map((result) => [resultKey(result.relative_path, result.variant), result])),
        );
        setError(null);
      },
      (exc: Error) => {
        if (cancelled) return;
        setResults(null);
        setError(exc.message);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [client, output, progress, reloads]);

  const reload = useCallback(() => setReloads((n) => n + 1), []);
  return { results, error, reload };
}
