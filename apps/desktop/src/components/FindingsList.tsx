import type { QualityReport } from "@/api/client";
import { statusTextClass } from "@/components/QualityBadge";
import { plural } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * What each check of one file found, by source page; `onPage` opens a page. Without it
 * (a source that is one unit as a whole) findings show no page.
 */
export function FindingsList({
  checks,
  onPage,
  onlyFlagged = false,
}: {
  checks: QualityReport["checks"];
  onPage?: (page: number) => void;
  /** Leave out checks without findings. */
  onlyFlagged?: boolean;
}) {
  const shown = onlyFlagged
    ? checks.filter((check) => check.findings.length + check.findings_truncated > 0)
    : checks;
  return (
    <>
      {shown.map((check) => (
        <section key={check.id} className="grid gap-1">
          <h3 className={cn("font-medium", statusTextClass(check.status))}>
            {check.title}: {check.status}
            {onlyFlagged && (
              <span className="font-normal text-muted-foreground"> · {check.summary}</span>
            )}
          </h3>
          {check.findings.length === 0 ? (
            <p className="text-muted-foreground">No findings.</p>
          ) : (
            <CheckFindings check={check} onPage={onPage} />
          )}
        </section>
      ))}
    </>
  );
}

/** The findings of one check, each with a link to its source page. */
export function CheckFindings({
  check,
  onPage,
}: {
  check: QualityReport["checks"][number];
  onPage?: (page: number) => void;
}) {
  return (
    <>
      <ul className="grid gap-1">
        {check.findings.map((finding, index) => (
          <li key={index} className="flex gap-2">
            {!onPage ? null : finding.page != null ? (
              <button
                type="button"
                onClick={() => onPage(finding.page!)}
                className="shrink-0 font-mono text-primary hover:underline"
                title="Show this page"
              >
                p. {finding.page}
              </button>
            ) : (
              <span className="shrink-0 font-mono text-muted-foreground">—</span>
            )}
            <div className="min-w-0">
              <p className={statusTextClass(finding.status)}>{finding.message}</p>
              {finding.excerpt && (
                <p className="line-clamp-2 text-muted-foreground italic">“{finding.excerpt}”</p>
              )}
            </div>
          </li>
        ))}
      </ul>
      {check.findings_truncated > 0 && (
        <p className="text-muted-foreground">
          …and {plural(check.findings_truncated, "more finding")} not shown.
        </p>
      )}
    </>
  );
}
