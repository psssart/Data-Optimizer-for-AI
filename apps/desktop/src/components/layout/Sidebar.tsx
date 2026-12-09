import { Monitor, Moon, RotateCw, Sun, type LucideIcon } from "lucide-react";

import { useBackend } from "@/backend/BackendContext";
import {
  COMPACT_WIDTH,
  DEFAULT_WIDTH,
  isCompact,
  useSidebarWidth,
} from "@/components/layout/sidebarWidth";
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
  const [width, setWidth] = useSidebarWidth();
  const compact = isCompact(width);
  const item = (screen: ScreenInfo) => (
    <NavItem
      key={screen.id}
      screen={screen}
      active={active}
      onSelect={onSelect}
      compact={compact}
    />
  );
  return (
    <aside className="relative flex shrink-0 flex-col border-r bg-muted/40 pt-4" style={{ width }}>
      <nav className="flex flex-1 flex-col gap-0.5 px-2">{SCREENS.map(item)}</nav>
      <nav className="flex flex-col gap-0.5 px-2 pb-2">{FOOTER_SCREENS.map(item)}</nav>
      {compact ? (
        <div className="flex flex-col items-center gap-1 border-t py-2">
          <BackendIndicator compact />
          <ThemeCycle />
        </div>
      ) : (
        <div className="flex items-center gap-2 border-t px-3 py-2">
          <BackendIndicator />
          <ThemeToggle />
        </div>
      )}
      <ResizeHandle width={width} setWidth={setWidth} />
    </aside>
  );
}

/** The sidebar's right edge: drag it, use the arrow keys, or double-click to fold. */
function ResizeHandle({ width, setWidth }: { width: number; setWidth: (w: number) => void }) {
  const toggle = () => setWidth(isCompact(width) ? DEFAULT_WIDTH : COMPACT_WIDTH);

  function onPointerDown(event: React.PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    event.preventDefault();
    const handle = event.currentTarget;
    const startX = event.clientX;
    const startWidth = width;
    handle.setPointerCapture(event.pointerId);
    const body = document.body.style;
    const previous = { cursor: body.cursor, userSelect: body.userSelect };
    body.cursor = "col-resize";
    body.userSelect = "none";

    const move = (e: PointerEvent) => setWidth(startWidth + e.clientX - startX);
    const end = () => {
      body.cursor = previous.cursor;
      body.userSelect = previous.userSelect;
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", end);
      handle.removeEventListener("pointercancel", end);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLDivElement>) {
    const step = event.shiftKey ? 48 : 16;
    if (event.key === "ArrowLeft") setWidth(width - step);
    else if (event.key === "ArrowRight") setWidth(Math.max(width, 160) + step);
    else if (event.key === "Enter") toggle();
    else return;
    event.preventDefault();
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize sidebar"
      aria-valuenow={width}
      tabIndex={0}
      title="Drag to resize, double-click to fold"
      onPointerDown={onPointerDown}
      onDoubleClick={toggle}
      onKeyDown={onKeyDown}
      className="absolute inset-y-0 -right-1 z-10 w-2 cursor-col-resize touch-none outline-none after:absolute after:inset-y-0 after:left-1/2 after:w-px after:-translate-x-1/2 after:transition-colors hover:after:bg-primary/40 focus-visible:after:bg-primary"
    />
  );
}

function NavItem({
  screen: { id, title, icon: Icon },
  active,
  onSelect,
  compact,
}: {
  screen: ScreenInfo;
  active: ScreenId;
  onSelect: (id: ScreenId) => void;
  compact: boolean;
}) {
  return (
    <button
      type="button"
      onClick={() => onSelect(id)}
      aria-current={active === id ? "page" : undefined}
      aria-label={compact ? title : undefined}
      title={compact ? title : undefined}
      className={cn(
        "flex items-center gap-2.5 rounded-md py-2 text-left text-sm transition-colors",
        compact ? "justify-center" : "px-3",
        active === id
          ? "bg-background font-medium shadow-sm"
          : "text-muted-foreground hover:bg-background/60 hover:text-foreground",
      )}
    >
      <Icon className="size-4 shrink-0" />
      {!compact && <span className="flex-1 truncate">{title}</span>}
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

/** One button that steps through the themes, for the compact sidebar. */
function ThemeCycle() {
  const { preference, setPreference } = useTheme();
  const index = Math.max(
    0,
    THEMES.findIndex((t) => t.value === preference),
  );
  const { label, icon: Icon } = THEMES[index]!;
  const next = THEMES[(index + 1) % THEMES.length]!;
  return (
    <button
      type="button"
      aria-label={`${label}. Switch to ${next.label.toLowerCase()}`}
      title={`${label} (click for ${next.label.toLowerCase()})`}
      onClick={() => setPreference(next.value)}
      className="rounded p-1.5 text-muted-foreground transition-colors hover:bg-background/60 hover:text-foreground"
    >
      <Icon className="size-4" />
    </button>
  );
}

/** The backend's state. Compact, it shows only while the backend is not ready. */
function BackendIndicator({ compact = false }: { compact?: boolean }) {
  const { status, restart } = useBackend();
  if (compact && status.state === "ready") return null;
  const [dot, label] =
    status.state === "ready"
      ? ["bg-emerald-500", "Backend ready"]
      : status.state === "starting"
        ? ["bg-amber-500 animate-pulse", "Backend starting…"]
        : ["bg-red-500", "Backend unavailable"];
  return (
    <div
      className={cn("flex items-center gap-2 text-xs", compact ? "flex-col" : "flex-1 px-1")}
      title={label}
    >
      <span role="status" aria-label={label} className={cn("size-2 rounded-full", dot)} />
      {!compact && status.state !== "ready" && (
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
