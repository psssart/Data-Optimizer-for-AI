import type { OptimizationChange, OptimizationFlag } from "@/api/client";

/** Titles of the optimization rules, in the order they are applied (backend `RULES`). */
export const RULE_TITLES: Record<string, string> = {
  heading_levels: "Skipped heading levels closed",
  repeated_header_footer: "Repeated page headers and footers removed",
  byte_order_mark: "Byte order mark removed",
  line_endings: "Line endings converted to LF",
  heading_spacing: "One space after heading markers",
  trailing_whitespace: "Trailing whitespace removed",
  table_padding: "Padding removed from table cells",
  table_delimiter: "Table delimiter rows shortened",
  blank_lines: "Repeated blank lines reduced to one",
  block_spacing: "Blank line around headings and code blocks",
  edge_blank_lines: "Blank lines at the start or end removed",
  final_newline: "Newline added at the end",
};

/** Titles of what the rule-based mode finds but leaves for a person to decide (backend `FLAGS`). */
export const FLAG_TITLES: Record<string, string> = {
  header_footer_kept: "Possible page header or footer, kept",
  duplicate_paragraph: "Paragraph repeated",
};

/** Whitespace made visible, so a change that only moves spaces can be seen: `·` space, `→` tab. */
export function showWhitespace(text: string): string {
  return text.replace(/ /g, "·").replace(/\t/g, "→");
}

/** Items grouped by rule, rules in the order of `titles`, unknown rules last. */
function byRule<T extends { rule: string }>(
  items: T[],
  titles: Record<string, string>,
): { rule: string; title: string; items: T[] }[] {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const group = groups.get(item.rule);
    if (group) group.push(item);
    else groups.set(item.rule, [item]);
  }
  const order = Object.keys(titles);
  const rank = (rule: string) => (order.includes(rule) ? order.indexOf(rule) : order.length);
  return [...groups.entries()]
    .sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b))
    .map(([rule, list]) => ({ rule, title: titles[rule] ?? rule, items: list }));
}

/** Changes grouped by rule, rules in the order they are applied, unknown rules last. */
export function changesByRule(
  changes: OptimizationChange[],
): { rule: string; title: string; changes: OptimizationChange[]; lines: number }[] {
  return byRule(changes, RULE_TITLES).map(({ rule, title, items }) => ({
    rule,
    title,
    changes: items,
    lines: items.reduce((n, c) => n + (c.count ?? 1), 0),
  }));
}

/** Flags grouped by kind, known kinds first. */
export function flagsByRule(
  flags: OptimizationFlag[],
): { rule: string; title: string; flags: OptimizationFlag[] }[] {
  return byRule(flags, FLAG_TITLES).map(({ rule, title, items }) => ({
    rule,
    title,
    flags: items,
  }));
}
