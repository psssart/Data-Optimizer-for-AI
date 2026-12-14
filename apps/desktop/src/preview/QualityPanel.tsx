import { ChevronRight, Loader2, RotateCw } from "lucide-react";

import type { QualityReport } from "@/api/client";
import { Disclosure } from "@/components/Disclosure";
import { CheckFindings } from "@/components/FindingsList";
import { QualityBadge, statusDotClass } from "@/components/QualityBadge";
import { Button } from "@/components/ui/button";
import { plural } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * The quality checks of one conversion: one line per check, opened to show what it found,
 * by source page. Findings are for people to review. Nothing here changes the Markdown.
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
  onPage?: (page: number) => void;
}) {
  const findings = report?.checks.reduce(
    (n, check) => n + check.findings.length + check.findings_truncated,
    0,
  );

  return (
    <Disclosure
      title="Quality"
      defaultOpen={report?.status === "fail"}
      summary={
        <>
          <QualityBadge status={report?.status} />
          {findings ? (
            <span className="text-muted-foreground">{plural(findings, "finding")}</span>
          ) : null}
        </>
      }
      actions={
        <Button
          variant="ghost"
          size="sm"
          className="h-6 px-2 text-xs"
          disabled={checking}
          onClick={onRecheck}
          title="Run the quality checks again on the stored conversion"
        >
          {checking ? <Loader2 className="animate-spin" /> : <RotateCw />}
          {report ? "Re-check" : "Check"}
        </Button>
      }
    >
      {error && <p className="text-red-700 dark:text-red-400">Quality checks failed: {error}</p>}
      {!report && (
        <p className="text-muted-foreground">
          Converted before quality checks existed. Check it to see what may be missing.
        </p>
      )}
      {report && (
        <ul className="grid max-h-64 gap-0.5 overflow-auto">
          {report.checks.map((check) => (
            <CheckRow key={check.id} check={check} onPage={onPage} />
          ))}
        </ul>
      )}
    </Disclosure>
  );
}

function CheckRow({
  check,
  onPage,
}: {
  check: QualityReport["checks"][number];
  onPage?: (page: number) => void;
}) {
  const line = (
    <>
      <span className={cn("size-2 shrink-0 rounded-full", statusDotClass(check.status))} />
      <span className="w-36 shrink-0 font-medium">{check.title}</span>
      <span className="min-w-0 flex-1 text-muted-foreground">{check.summary}</span>
    </>
  );
  if (check.findings.length === 0) {
    return <li className="flex items-baseline gap-2 py-1 pl-5">{line}</li>;
  }
  return (
    <li>
      <details className="group/check">
        <summary className="flex cursor-pointer list-none items-baseline gap-2 rounded py-1 hover:bg-muted/50 [&::-webkit-details-marker]:hidden">
          <ChevronRight className="size-3 shrink-0 self-center text-muted-foreground transition-transform group-open/check:rotate-90" />
          {line}
        </summary>
        <div className="grid gap-1 py-1 pl-9">
          <CheckFindings check={check} onPage={onPage} />
        </div>
      </details>
    </li>
  );
}
