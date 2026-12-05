import { describe, expect, it } from "vitest";

import type { TokenizerStatus, TokenTotals } from "@/api/client";

import { compactTokens, effectiveTokenizer, formatTokens, pickTotals, savedText } from "./tokens";

const totals = (tokenizer: string, files: number): TokenTotals => ({
  tokenizer,
  method: tokenizer === "approx" ? "approximation" : "tokenizer",
  files,
  raw: 100,
  exported: 90,
  saved: 10,
  reduction_percent: 10,
});

const status = (id: string, state: TokenizerStatus["state"]): TokenizerStatus => ({
  id,
  name: id,
  description: "",
  method: id === "approx" ? "approximation" : "tokenizer",
  state,
  downloadable: id !== "approx",
  source_url: null,
  license: null,
  path: null,
});

describe("tokens", () => {
  it("formats counts", () => {
    expect(formatTokens(1234567)).toBe("1,234,567");
    expect(compactTokens(9999)).toBe("9,999");
    expect(compactTokens(12_345)).toBe("12.3k");
    expect(compactTokens(40_000)).toBe("40k");
    expect(compactTokens(4_500_000)).toBe("4.5M");
  });

  it("formats savings, also negative ones", () => {
    expect(savedText(1234, 5.2)).toBe("1,234 (5.2 %)");
    expect(savedText(-12, -0.1)).toBe("+12 (0.1 %) more");
  });

  it("picks the preferred tokenizer's totals, else the most used", () => {
    const list = [totals("approx", 5), totals("o200k_base", 2)];
    expect(pickTotals(list, "o200k_base")?.tokenizer).toBe("o200k_base");
    expect(pickTotals(list, "cl100k_base")?.tokenizer).toBe("approx");
    expect(pickTotals([], "approx")).toBeNull();
  });

  it("falls back to the approximation when the wanted tokenizer is not downloaded", () => {
    const list = [status("approx", "available"), status("o200k_base", "not_downloaded")];
    expect(effectiveTokenizer(list, "o200k_base")).toBe("approx");
    expect(effectiveTokenizer(list, "approx")).toBe("approx");
    expect(effectiveTokenizer([status("o200k_base", "available")], "x")).toBe("o200k_base");
    expect(effectiveTokenizer([], "approx")).toBeNull();
  });
});
