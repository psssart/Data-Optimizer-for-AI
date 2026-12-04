import { RotateCw } from "lucide-react";

import { useBackend } from "@/backend/BackendContext";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { SCREENS, type ScreenId } from "@/screens/registry";

export function Sidebar({
  active,
  onSelect,
}: {
  active: ScreenId;
  onSelect: (id: ScreenId) => void;
}) {
  return (
    <aside className="flex w-60 shrink-0 flex-col border-r bg-muted/40">
      <div className="px-4 py-5">
        <div className="text-sm font-semibold tracking-tight">Data Optimizer for AI</div>
        <div className="text-xs text-muted-foreground">PDF → Markdown</div>
      </div>
      <nav className="flex flex-1 flex-col gap-0.5 px-2">
        {SCREENS.map(({ id, title, icon: Icon, plannedFor }) => (
          <button
            key={id}
            type="button"
            onClick={() => onSelect(id)}
            aria-current={active === id ? "page" : undefined}
            className={cn(
              "flex items-center gap-2.5 rounded-md px-3 py-2 text-left text-sm transition-colors",
              active === id
                ? "bg-background font-medium shadow-sm"
                : "text-muted-foreground hover:bg-background/60 hover:text-foreground",
            )}
          >
            <Icon className="size-4 shrink-0" />
            <span className="flex-1">{title}</span>
            {plannedFor && <span className="text-[10px] uppercase opacity-60">soon</span>}
          </button>
        ))}
      </nav>
      <BackendIndicator />
    </aside>
  );
}

function BackendIndicator() {
  const { status, restart } = useBackend();
  const [dot, label] =
    status.state === "ready"
      ? ["bg-emerald-500", "Backend ready"]
      : status.state === "starting"
        ? ["bg-amber-500 animate-pulse", "Backend starting…"]
        : ["bg-red-500", "Backend unavailable"];
  return (
    <div className="flex items-center gap-2 border-t px-4 py-3 text-xs">
      <span className={cn("size-2 rounded-full", dot)} />
      <span className="flex-1 text-muted-foreground">{label}</span>
      {status.state === "failed" && (
        <Button variant="ghost" size="icon" className="size-6" onClick={restart} title="Restart">
          <RotateCw className="size-3.5" />
        </Button>
      )}
    </div>
  );
}
