import { Loader2, RotateCw } from "lucide-react";

import type { QualityReport } from "@/api/client";
import { FindingsList } from "@/components/FindingsList";
import { QualityBadge } from "@/components/QualityBadge";
import { Button } from "@/components/ui/button";
import { plural } from "@/lib/format";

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
          <FindingsList checks={report.checks} onPage={onPage} />
          <p className="text-muted-foreground">
            Checked {new Date(report.checked_at).toLocaleString()} against the PDF's own text layer.
            Pages without one cannot be verified.
          </p>
        </div>
      )}
    </details>
  );
}
