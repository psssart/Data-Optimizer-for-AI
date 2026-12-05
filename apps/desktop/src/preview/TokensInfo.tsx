import { useEffect, useState } from "react";

import { call, type ApiClient, type TokenCounts } from "@/api/client";
import { plural } from "@/lib/format";
import { ESTIMATE_NOTE, formatTokens, methodLabel, savedText } from "@/lib/tokens";

interface Loaded {
  counts: TokenCounts;
  /** Why the settings' tokenizer was not used, when the approximation stands in. */
  fallback: string | null;
}

/**
 * Estimated tokens of one converted file, with the settings' tokenizer, or the
 * approximation when that one cannot count (for example, not downloaded).
 */
export function TokensInfo({
  client,
  output,
  file,
  version,
}: {
  client: ApiClient;
  output: string;
  file: string;
  /** Changes when the file was converted again. */
  version: string | undefined;
}) {
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    setLoaded(null);
    setError(null);
    const get = (tokenizer?: string) =>
      call(
        client.GET("/api/v1/results/file/tokens", {
          params: { query: { output, file, tokenizer } },
        }),
      );
    get()
      .then(
        (counts): Promise<Loaded> | Loaded => ({ counts, fallback: null }),
        (exc: Error) => get("approx").then((counts) => ({ counts, fallback: exc.message })),
      )
      .then(
        (next) => current && setLoaded(next),
        (exc: Error) => current && setError(exc.message),
      );
    return () => {
      current = false;
    };
  }, [client, output, file, version]);

  if (error) return <p className="text-xs text-muted-foreground">Tokens not counted: {error}</p>;
  if (!loaded) return null;
  const { counts, fallback } = loaded;

  return (
    <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
      <span title={ESTIMATE_NOTE} className="underline decoration-dotted underline-offset-2">
        Estimated tokens ({counts.tokenizer}, {methodLabel(counts.method)}):
      </span>
      <span className="tabular-nums">
        converted {formatTokens(counts.raw)}
        {counts.optimized != null && (
          <>
            {" "}
            → exported {formatTokens(counts.exported)}, saved{" "}
            {savedText(counts.saved, counts.reduction_percent)}
          </>
        )}
      </span>
      {counts.source != null && (
        <span
          className="tabular-nums"
          title="The PDF's own text layer, before conversion. Pages without one (scanned pages) add nothing."
        >
          · PDF text layer {formatTokens(counts.source)}
          {counts.source_pages_without_text > 0 &&
            ` (${plural(counts.source_pages_without_text, "page")} without text left out)`}
        </span>
      )}
      {fallback && (
        <span className="text-amber-700" title={fallback}>
          · approximation used: the chosen tokenizer cannot count
        </span>
      )}
    </div>
  );
}
