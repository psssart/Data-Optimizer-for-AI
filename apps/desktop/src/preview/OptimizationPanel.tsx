import type { OptimizationRecord } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { plural } from "@/lib/format";
import { changesByRule, flagsByRule, showWhitespace } from "@/lib/optimization";
import { OPTIMIZATION_MODES } from "@/screens/ConversionScreen";

/** Changes listed per rule; the full list stays in `optimization.json`. */
const SHOWN_PER_RULE = 200;

function PageLink({ page, onPage }: { page: number | null; onPage: (page: number) => void }) {
  if (page == null) return null;
  return (
    <button
      type="button"
      className="text-muted-foreground underline underline-offset-2 hover:text-foreground"
      onClick={() => onPage(page)}
    >
      p. {page}
    </button>
  );
}

/**
 * What the optimization changed in the raw Markdown, and whether the result was verified.
 *
 * The raw conversion is never changed: a verified result is what was exported, a failed
 * one was discarded and the raw Markdown exported instead. Flags are what the rule-based
 * mode found but left in place for a person to decide.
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
  const flagGroups = flagsByRule(record.flags ?? []);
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
        {flagGroups.length > 0 && (
          <Badge
            variant="outline"
            className="border-amber-500 text-amber-700 dark:text-amber-400"
            title="Found but kept: for you to review"
          >
            {(record.flags ?? []).length} flagged
          </Badge>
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
                  <PageLink page={change.page} onPage={onPage} />
                  <span>{change.message}</span>
                  {change.before != null && change.after != null && (
                    <code className="font-mono text-muted-foreground">
                      {showWhitespace(change.before)} ⟶ {showWhitespace(change.after)}
                    </code>
                  )}
                  {change.effect === "remove_line" && change.before != null && (
                    <code className="font-mono text-muted-foreground line-through">
                      {change.before}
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
        {flagGroups.length > 0 && (
          <div className="grid gap-2 border-t pt-2">
            <div className="font-medium">For review: found, nothing changed</div>
            {flagGroups.map((group) => (
              <div key={group.rule} className="grid gap-1">
                <div>
                  {group.title}{" "}
                  <span className="text-muted-foreground">({group.flags.length})</span>
                </div>
                <ul className="grid gap-0.5">
                  {group.flags.slice(0, SHOWN_PER_RULE).map((flag, index) => (
                    <li key={index} className="flex flex-wrap items-baseline gap-x-2">
                      <span className="text-muted-foreground tabular-nums">line {flag.line}</span>
                      <PageLink page={flag.page} onPage={onPage} />
                      <span>{flag.message}</span>
                      {flag.text && (
                        <code className="font-mono text-muted-foreground">{flag.text}</code>
                      )}
                    </li>
                  ))}
                  {group.flags.length > SHOWN_PER_RULE && (
                    <li className="text-muted-foreground">
                      …and {group.flags.length - SHOWN_PER_RULE} more (see optimization.json).
                    </li>
                  )}
                </ul>
              </div>
            ))}
          </div>
        )}
        <p className="text-muted-foreground">
          {record.verification.message} Optimized {new Date(record.optimized_at).toLocaleString()};
          the raw conversion is kept unchanged.
        </p>
      </div>
    </details>
  );
}
