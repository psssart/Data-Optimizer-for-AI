import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";

import { call, type ApiClient, type FolderTokenReport, type TokenizerStatus } from "@/api/client";
import { resultKey, resultLabel } from "@/api/useResults";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { plural } from "@/lib/format";
import { formatTokens, methodLabel, savedText, usableTokenizers } from "@/lib/tokens";

/**
 * Estimated tokens of every converted file in an output folder, with a chosen tokenizer.
 * The numbers are never measured API usage; the backend's note says why.
 */
export function TokensSection({
  client,
  output,
  tokenizers,
  tokenizer,
  onTokenizer,
  version,
}: {
  client: ApiClient;
  output: string;
  tokenizers: TokenizerStatus[];
  tokenizer: string;
  onTokenizer: (tokenizer: string) => void;
  /** Changes when files in the folder were converted or checked again. */
  version: string;
}) {
  const [report, setReport] = useState<FolderTokenReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError(null);
    call(client.GET("/api/v1/results/tokens", { params: { query: { output, tokenizer } } }))
      .then(
        (next) => current && setReport(next),
        (exc: Error) => {
          if (!current) return;
          setReport(null);
          setError(exc.message);
        },
      )
      .finally(() => current && setLoading(false));
    return () => {
      current = false;
    };
  }, [client, output, tokenizer, version]);

  const t = report?.totals;
  const rows: [string, string, string?][] = t
    ? [
        [
          "Source (PDF text layer)",
          t.source_files ? formatTokens(t.source) : "—",
          `${plural(t.source_files, "file")}` +
            (t.source_pages_without_text
              ? `; ${plural(t.source_pages_without_text, "page")} without text left out`
              : ""),
        ],
        ["Converted Markdown", formatTokens(t.raw), "raw engine output"],
        [
          "Exported Markdown",
          formatTokens(t.exported),
          `${plural(t.optimized_files, "file")} optimized`,
        ],
        ["Saved by optimization", savedText(t.saved, t.reduction_percent)],
      ]
    : [];

  return (
    <section className="grid gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold">Token estimates</h2>
        {loading && <Loader2 className="size-4 animate-spin text-muted-foreground" />}
        <div className="ml-auto flex items-center gap-2">
          <Label htmlFor="report-tokenizer" className="text-xs text-muted-foreground">
            Tokenizer
          </Label>
          <Select value={tokenizer} onValueChange={onTokenizer}>
            <SelectTrigger id="report-tokenizer" size="sm" className="w-56">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {usableTokenizers(tokenizers).map((s) => (
                <SelectItem key={s.id} value={s.id}>
                  {s.name}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
      </div>
      {error && (
        <p className="text-sm text-red-700 dark:text-red-400">Cannot count tokens: {error}</p>
      )}
      {report && t && (
        <>
          <p className="text-xs text-muted-foreground">
            {report.tokenizer_name} ({methodLabel(report.method)}). {report.note}
          </p>
          {t.files === 0 ? (
            <p className="text-sm text-muted-foreground">No file could be counted.</p>
          ) : (
            <div className="overflow-hidden rounded-lg border">
              <table className="w-full text-sm">
                <tbody>
                  {rows.map(([label, value, note]) => (
                    <tr key={label} className="border-t first:border-t-0">
                      <td className="px-3 py-1.5">{label}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{value}</td>
                      <td className="px-3 py-1.5 text-xs text-muted-foreground">{note}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {report.not_counted > 0 && (
            <p className="text-xs text-amber-700 dark:text-amber-400">
              {plural(report.not_counted, "file")} could not be counted and are left out.
            </p>
          )}
          {report.files.length > 0 && (
            <details className="text-sm">
              <summary className="cursor-pointer text-xs text-muted-foreground">
                Per file ({report.files.length})
              </summary>
              <div className="mt-2 overflow-x-auto rounded-lg border">
                <table className="w-full text-sm">
                  <thead className="bg-muted/50 text-left text-xs text-muted-foreground">
                    <tr>
                      <th className="px-3 py-2 font-medium">File</th>
                      <th className="px-3 py-2 text-right font-medium">Source</th>
                      <th className="px-3 py-2 text-right font-medium">Converted</th>
                      <th className="px-3 py-2 text-right font-medium">Exported</th>
                      <th className="px-3 py-2 text-right font-medium">Saved</th>
                    </tr>
                  </thead>
                  <tbody className="tabular-nums">
                    {report.files.map((file) => {
                      const c = file.counts;
                      return (
                        <tr key={resultKey(file.relative_path, file.variant)} className="border-t">
                          <td className="px-3 py-1.5 font-mono text-xs break-all">
                            {resultLabel(file.relative_path, file.variant)}
                          </td>
                          {c ? (
                            <>
                              <td className="px-3 py-1.5 text-right">
                                {c.source == null ? "—" : formatTokens(c.source)}
                              </td>
                              <td className="px-3 py-1.5 text-right">{formatTokens(c.raw)}</td>
                              <td className="px-3 py-1.5 text-right">{formatTokens(c.exported)}</td>
                              <td className="px-3 py-1.5 text-right">
                                {savedText(c.saved, c.reduction_percent)}
                              </td>
                            </>
                          ) : (
                            <td
                              colSpan={4}
                              className="px-3 py-1.5 text-right text-amber-700 dark:text-amber-400"
                              title={file.error ?? undefined}
                            >
                              not counted
                            </td>
                          )}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </>
      )}
    </section>
  );
}
