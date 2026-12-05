import type { TokenizerStatus, TokenMethod, TokenTotals } from "@/api/client";

/** Shown wherever a token number is: these are never measured API usage. */
export const ESTIMATE_NOTE =
  "Estimates made locally on the text alone, not usage measured by a provider's API: a " +
  "request adds instructions and message formatting, and providers may count differently.";

/** Exact count with thousands separators: `12,345`. */
export function formatTokens(count: number): string {
  return count.toLocaleString("en-US");
}

/** Short count for cards: `950`, `12.3k`, `4.5M`. */
export function compactTokens(count: number): string {
  const size = Math.abs(count);
  if (size < 10_000) return formatTokens(count);
  if (size < 1_000_000) return `${(count / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return `${(count / 1_000_000).toFixed(1).replace(/\.0$/, "")}M`;
}

/** Tokens saved by optimization with the share of the converted Markdown: `1,234 (5.2 %)`;
 * a negative saving (the exported Markdown is longer) reads `+12 (0.1 %) more`. */
export function savedText(saved: number, percent: number): string {
  if (saved < 0) return `+${formatTokens(-saved)} (${Math.abs(percent)} %) more`;
  return `${formatTokens(saved)} (${percent} %)`;
}

export function methodLabel(method: TokenMethod): string {
  return method === "approximation" ? "approximation" : "local tokenizer";
}

/**
 * The history totals to show: those of the preferred tokenizer when it counted any file,
 * else those that counted the most files (the backend lists them by file count).
 */
export function pickTotals(totals: TokenTotals[], preferred: string | null): TokenTotals | null {
  return totals.find((t) => t.tokenizer === preferred) ?? totals[0] ?? null;
}

/** Tokenizers that can count right now, in registry order. */
export function usableTokenizers(statuses: TokenizerStatus[]): TokenizerStatus[] {
  return statuses.filter((s) => s.state === "available");
}

/** The tokenizer to count with: `wanted` if usable, else the approximation, else the first usable. */
export function effectiveTokenizer(statuses: TokenizerStatus[], wanted: string): string | null {
  const usable = usableTokenizers(statuses);
  return (
    usable.find((s) => s.id === wanted)?.id ??
    usable.find((s) => s.method === "approximation")?.id ??
    usable[0]?.id ??
    null
  );
}
