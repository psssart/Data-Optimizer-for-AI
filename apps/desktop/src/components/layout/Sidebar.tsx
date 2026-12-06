import { Monitor, Moon, RotateCw, Sun, type LucideIcon } from "lucide-react";

import { useBackend } from "@/backend/BackendContext";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { FOOTER_SCREENS, SCREENS, type ScreenId, type ScreenInfo } from "@/screens/registry";
import { useTheme } from "@/theme/ThemeContext";
import type { ThemePreference } from "@/theme/theme";

export function Sidebar({
  active,
  onSelect,
}: {
  active: ScreenId;
  onSelect: (id: ScreenId) => void;
}) {
  return (
    <aside className="flex w-56 shrink-0 flex-col border-r bg-muted/40 pt-4">
      <nav className="flex flex-1 flex-col gap-0.5 px-2">
        {SCREENS.map((screen) => (
          <NavItem key={screen.id} screen={screen} active={active} onSelect={onSelect} />
        ))}
      </nav>
      <nav className="flex flex-col gap-0.5 px-2 pb-2">
        {FOOTER_SCREENS.map((screen) => (
          <NavItem key={screen.id} screen={screen} active={active} onSelect={onSelect} />
        ))}
      </nav>
      <div className="flex items-center gap-2 border-t px-3 py-2">
        <BackendIndicator />
        <ThemeToggle />
      </div>
    </aside>
  );
}

function NavItem({
  screen: { id, title, icon: Icon },
  active,
  onSelect,
}: {
  screen: ScreenInfo;
  active: ScreenId;
  onSelect: (id: ScreenId) => void;
}) {
  return (
    <button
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
    </button>
  );
}

const THEMES: { value: ThemePreference; label: string; icon: LucideIcon }[] = [
  { value: "system", label: "System theme", icon: Monitor },
  { value: "light", label: "Light theme", icon: Sun },
  { value: "dark", label: "Dark theme", icon: Moon },
];

function ThemeToggle() {
  const { preference, setPreference } = useTheme();
  return (
    <div role="radiogroup" aria-label="Theme" className="flex rounded-md bg-background/60 p-0.5">
      {THEMES.map(({ value, label, icon: Icon }) => (
        <button
          key={value}
          type="button"
          role="radio"
          aria-checked={preference === value}
          aria-label={label}
          title={label}
          onClick={() => setPreference(value)}
          className={cn(
            "rounded p-1 text-muted-foreground transition-colors hover:text-foreground",
            preference === value && "bg-background text-foreground shadow-sm",
          )}
        >
          <Icon className="size-3.5" />
        </button>
      ))}
    </div>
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
    <div className="flex flex-1 items-center gap-2 px-1 text-xs" title={label}>
      <span role="status" aria-label={label} className={cn("size-2 rounded-full", dot)} />
      {status.state !== "ready" && (
        <span className="flex-1 truncate text-muted-foreground">{label}</span>
      )}
      {status.state === "failed" && (
        <Button variant="ghost" size="icon" className="size-6" onClick={restart} title="Restart">
          <RotateCw className="size-3.5" />
        </Button>
      )}
    </div>
  );
}
