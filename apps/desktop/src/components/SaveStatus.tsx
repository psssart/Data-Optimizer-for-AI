import { Check, Loader2 } from "lucide-react";

import type { SaverStatus } from "@/lib/saver";

/** "Saving…", "Saved" or why the save failed; nothing before the first change. */
export function SaveStatus({ status }: { status: SaverStatus<unknown> }) {
  if (status.state === "error") {
    return <p className="text-sm text-destructive">Not saved: {status.error}</p>;
  }
  if (status.state === "pending" || status.state === "saving") {
    return (
      <span className="flex items-center gap-1 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" /> Saving…
      </span>
    );
  }
  if (status.state === "saved") {
    return (
      <span className="flex items-center gap-1 text-sm text-emerald-600 dark:text-emerald-400">
        <Check className="size-4" /> Saved
      </span>
    );
  }
  return null;
}
