import type { CheckStatus } from "@/api/client";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

const STYLES: Record<CheckStatus, { label: string; className: string; title: string }> = {
  pass: {
    label: "quality: pass",
    className: "border-emerald-600/40 text-emerald-700 dark:text-emerald-400",
    title: "The checks found nothing missing or changed.",
  },
  warn: {
    label: "quality: warn",
    className: "border-amber-500/50 text-amber-700 dark:text-amber-400",
    title: "Something may be missing or changed: worth a look.",
  },
  fail: {
    label: "quality: fail",
    className: "border-red-600/50 text-red-700 dark:text-red-400",
    title: "The checks found substantial missing content.",
  },
  unverifiable: {
    label: "quality: unverifiable",
    className: "text-muted-foreground",
    title:
      "Some or all of the file could not be checked, for example scanned pages without a " +
      "text layer to compare with.",
  },
};

/** The overall quality status of a file; ``null`` means it was never checked. */
export function QualityBadge({
  status,
  className,
}: {
  status: CheckStatus | null | undefined;
  className?: string;
}) {
  if (!status) {
    return (
      <Badge variant="outline" className={cn("text-muted-foreground", className)}>
        quality: not checked
      </Badge>
    );
  }
  const style = STYLES[status];
  return (
    <Badge variant="outline" title={style.title} className={cn(style.className, className)}>
      {style.label}
    </Badge>
  );
}

export function statusTextClass(status: CheckStatus): string {
  return status === "fail"
    ? "text-red-700 dark:text-red-400"
    : status === "warn"
      ? "text-amber-700 dark:text-amber-400"
      : status === "pass"
        ? "text-emerald-700 dark:text-emerald-400"
        : "text-muted-foreground";
}

export function statusDotClass(status: CheckStatus): string {
  return status === "fail"
    ? "bg-red-500"
    : status === "warn"
      ? "bg-amber-500"
      : status === "pass"
        ? "bg-emerald-500"
        : "bg-muted-foreground/50";
}
