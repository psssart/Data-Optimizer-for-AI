import { cn } from "@/lib/utils";

/** How a pane shows its document: laid out, or the text it is written in. */
export type ViewMode = "rendered" | "source";

const MODES: ViewMode[] = ["rendered", "source"];

export function ModeSwitch({
  mode,
  onChange,
  label,
}: {
  mode: ViewMode;
  onChange: (mode: ViewMode) => void;
  /** What is switched, for screen readers: both panes can have one. */
  label: string;
}) {
  return (
    <div className="flex rounded-md border" role="group" aria-label={label}>
      {MODES.map((m) => (
        <button
          key={m}
          type="button"
          aria-pressed={mode === m}
          onClick={() => onChange(m)}
          className={cn(
            "px-2 py-0.5 capitalize",
            mode === m ? "bg-muted text-foreground" : "hover:text-foreground",
          )}
        >
          {m}
        </button>
      ))}
    </div>
  );
}
