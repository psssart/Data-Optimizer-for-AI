import { Loader2, RotateCw } from "lucide-react";

import type { QualityReport } from "@/api/client";
import { QualityBadge, statusTextClass } from "@/components/QualityBadge";
import { Button } from "@/components/ui/button";
import { plural } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * The quality checks of one conversion: what each check found, by source page.
 *
 * Findings are for people to review. Nothing here changes the Markdown.
 */
export function QualityPanel({
  report,
  checking,
  error,
  onRecheck,
  onPage,
}: {
  report: QualityReport | null;
  checking: boolean;
  error: string | null;
  onRecheck: () => void;
  onPage: (page: number) => void;
}) {
  const findings = report?.checks.reduce(
    (n, check) => n + check.findings.length + check.findings_truncated,
    0,
  );

  return (
    <details className="group text-xs" open={report?.status === "fail" || undefined}>
      <summary className="flex cursor-pointer list-none items-center gap-2">
        <QualityBadge status={report?.status} />
        <span className="text-muted-foreground">
          {report
            ? report.checks.map((check) => check.summary).join(" ")
            : "Converted before quality checks existed. Check it to see what may be missing."}
        </span>
        {findings ? (
          <span className="text-muted-foreground underline decoration-dotted underline-offset-2">
            {plural(findings, "finding")}
          </span>
        ) : null}
        <Button
          variant="ghost"
          size="sm"
          className="ml-auto h-6 px-2 text-xs"
          disabled={checking}
          onClick={(e) => {
            e.preventDefault();
            onRecheck();
          }}
          title="Run the quality checks again on the stored conversion"
        >
          {checking ? <Loader2 className="animate-spin" /> : <RotateCw />}
          {report ? "Re-check" : "Check"}
        </Button>
      </summary>
      {error && <p className="mt-1 text-red-700">Quality checks failed: {error}</p>}
      {report && (
        <div className="mt-2 grid max-h-56 gap-3 overflow-auto rounded-md border p-2">
          {report.checks.map((check) => (
            <section key={check.id} className="grid gap-1">
              <h3 className={cn("font-medium", statusTextClass(check.status))}>
                {check.title}: {check.status}
              </h3>
              {check.findings.length === 0 ? (
                <p className="text-muted-foreground">No findings.</p>
              ) : (
                <ul className="grid gap-1">
                  {check.findings.map((finding, index) => (
                    <li key={index} className="flex gap-2">
                      {finding.page != null ? (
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
                          <p className="line-clamp-2 text-muted-foreground italic">
                            “{finding.excerpt}”
                          </p>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
              {check.findings_truncated > 0 && (
                <p className="text-muted-foreground">
                  …and {plural(check.findings_truncated, "more finding")} not shown.
                </p>
              )}
            </section>
          ))}
          <p className="text-muted-foreground">
            Checked {new Date(report.checked_at).toLocaleString()} against the PDF's own text layer.
            Pages without one cannot be verified.
          </p>
        </div>
      )}
    </details>
  );
}
