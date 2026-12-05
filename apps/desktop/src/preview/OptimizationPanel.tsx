import type { OptimizationRecord } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { plural } from "@/lib/format";
import { changesByRule, showWhitespace } from "@/lib/optimization";
import { OPTIMIZATION_MODES } from "@/screens/ConversionScreen";

/** Changes listed per rule; the full list stays in `optimization.json`. */
const SHOWN_PER_RULE = 200;

/**
 * What the optimization changed in the raw Markdown, and whether the result was verified.
 *
 * The raw conversion is never changed: a verified result is what was exported, a failed
 * one was discarded and the raw Markdown exported instead.
 */
export function OptimizationPanel({
  record,
  onPage,
}: {
  record: OptimizationRecord;
  onPage: (page: number) => void;
}) {
  const verified = record.verification.status === "verified";
  const groups = changesByRule(record.changes);
  const total = groups.reduce((n, g) => n + g.lines, 0);
  const mode = OPTIMIZATION_MODES[record.mode]?.label ?? record.mode;

  return (
    <details className="group text-xs" open={!verified || undefined}>
      <summary className="flex cursor-pointer list-none items-center gap-2">
        <Badge
          className={verified ? "bg-emerald-600 text-white" : "bg-destructive text-white"}
          title={record.verification.message}
        >
          {verified ? "verified" : "not verified"}
        </Badge>
        <span className="text-muted-foreground">
          {mode}:{" "}
          {verified
            ? total
              ? `${plural(total, "line")} changed, exported.`
              : "nothing to change."
            : `${record.verification.message} The raw Markdown was exported.`}
        </span>
        {total > 0 && (
          <span className="text-muted-foreground underline decoration-dotted underline-offset-2">
            {plural(record.changes.length, "change")}
          </span>
        )}
      </summary>
      <div className="mt-2 grid max-h-56 gap-3 overflow-auto rounded-md border p-2">
        {groups.map((group) => (
          <div key={group.rule} className="grid gap-1">
            <div className="font-medium">
              {group.title}{" "}
              <span className="font-normal text-muted-foreground">
                ({plural(group.lines, "line")})
              </span>
            </div>
            <ul className="grid gap-0.5">
              {group.changes.slice(0, SHOWN_PER_RULE).map((change, index) => (
                <li key={index} className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-muted-foreground tabular-nums">line {change.line}</span>
                  {change.page != null && (
                    <button
                      type="button"
                      className="text-muted-foreground underline underline-offset-2 hover:text-foreground"
                      onClick={() => onPage(change.page as number)}
                    >
                      p. {change.page}
                    </button>
                  )}
                  <span>{change.message}</span>
                  {change.before != null && change.after != null && (
                    <code className="font-mono text-muted-foreground">
                      {showWhitespace(change.before)} ⟶ {showWhitespace(change.after)}
                    </code>
                  )}
                </li>
              ))}
              {group.changes.length > SHOWN_PER_RULE && (
                <li className="text-muted-foreground">
                  …and {group.changes.length - SHOWN_PER_RULE} more (see optimization.json).
                </li>
              )}
            </ul>
          </div>
        ))}
        <p className="text-muted-foreground">
          {record.verification.message} Optimized {new Date(record.optimized_at).toLocaleString()};
          the raw conversion is kept unchanged.
        </p>
      </div>
    </details>
  );
}
