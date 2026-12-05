import type { OptimizationChange } from "@/api/client";

/** Titles of the lossless formatting rules, in the order they are applied (backend `RULES`). */
export const RULE_TITLES: Record<string, string> = {
  byte_order_mark: "Byte order mark removed",
  line_endings: "Line endings converted to LF",
  heading_spacing: "One space after heading markers",
  trailing_whitespace: "Trailing whitespace removed",
  blank_lines: "Repeated blank lines reduced to one",
  block_spacing: "Blank line around headings and code blocks",
  edge_blank_lines: "Blank lines at the start or end removed",
  final_newline: "Newline added at the end",
};

/** Whitespace made visible, so a change that only moves spaces can be seen: `·` space, `→` tab. */
export function showWhitespace(text: string): string {
  return text.replace(/ /g, "·").replace(/\t/g, "→");
}

/** Changes grouped by rule, rules in the order they are applied, unknown rules last. */
export function changesByRule(
  changes: OptimizationChange[],
): { rule: string; title: string; changes: OptimizationChange[]; lines: number }[] {
  const groups = new Map<string, OptimizationChange[]>();
  for (const change of changes) {
    const group = groups.get(change.rule);
    if (group) group.push(change);
    else groups.set(change.rule, [change]);
  }
  const order = Object.keys(RULE_TITLES);
  const rank = (rule: string) => (order.includes(rule) ? order.indexOf(rule) : order.length);
  return [...groups.entries()]
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([rule, list]) => ({
      rule,
      title: RULE_TITLES[rule] ?? rule,
      changes: list,
      lines: list.reduce((n, c) => n + (c.count ?? 1), 0),
    }));
}
