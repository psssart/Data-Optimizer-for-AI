import { describe, expect, it } from "vitest";

import type { OptimizationChange } from "@/api/client";

import { changesByRule, showWhitespace } from "./optimization";

const change = (rule: string, line: number, count = 1): OptimizationChange => ({
  rule,
  line,
  page: null,
  count,
  message: "",
});

describe("optimization", () => {
  it("shows whitespace", () => {
    expect(showWhitespace("a b\t ")).toBe("a·b→·");
  });

  it("groups changes by rule in rule order", () => {
    const groups = changesByRule([
      change("blank_lines", 3, 2),
      change("trailing_whitespace", 1),
      change("future_rule", 9),
      change("blank_lines", 7, 4),
    ]);
    expect(groups.map((g) => [g.rule, g.changes.length, g.lines])).toEqual([
      ["trailing_whitespace", 1, 1],
      ["blank_lines", 2, 6],
      ["future_rule", 1, 1],
    ]);
    expect(groups[2]?.title).toBe("future_rule");
  });
});
