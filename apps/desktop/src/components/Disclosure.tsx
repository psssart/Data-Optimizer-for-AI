import { ChevronRight } from "lucide-react";

import { cn } from "@/lib/utils";

/**
 * A collapsible section: a chevron, a title and a one-line summary that stay visible,
 * and the details below them once opened.
 */
export function Disclosure({
  title,
  summary,
  actions,
  defaultOpen,
  className,
  children,
}: {
  title: React.ReactNode;
  summary?: React.ReactNode;
  /** Controls at the end of the summary line; clicking them does not toggle the section. */
  actions?: React.ReactNode;
  defaultOpen?: boolean;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <details
      className={cn("group/disclosure rounded-md border text-xs", className)}
      open={defaultOpen || undefined}
    >
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 hover:bg-muted/50 [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-4 shrink-0 text-muted-foreground transition-transform group-open/disclosure:rotate-90" />
        <span className="shrink-0 text-sm font-medium">{title}</span>
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-2">{summary}</span>
        {actions && (
          <span
            className="flex shrink-0 items-center gap-1"
            onClick={(e) => e.preventDefault()}
            onKeyDown={(e) => e.stopPropagation()}
          >
            {actions}
          </span>
        )}
      </summary>
      <div className="grid gap-3 border-t px-3 py-2">{children}</div>
    </details>
  );
}
