import {
  ClipboardCheck,
  Columns2,
  FolderTree,
  LayoutDashboard,
  ListOrdered,
  Settings,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";

export type ScreenId =
  "dashboard" | "explorer" | "conversion" | "queue" | "preview" | "quality" | "settings";

export interface ScreenInfo {
  id: ScreenId;
  title: string;
  icon: LucideIcon;
  /** Shown on screens that are not built yet. */
  plannedFor?: string;
}

export const SCREENS: ScreenInfo[] = [
  { id: "dashboard", title: "Dashboard", icon: LayoutDashboard },
  { id: "explorer", title: "File Explorer", icon: FolderTree },
  {
    id: "conversion",
    title: "Conversion Settings",
    icon: SlidersHorizontal,
    plannedFor: "Phase 2–3: engines (Docling, MinerU, Marker), availability and profiles.",
  },
  {
    id: "queue",
    title: "Processing Queue",
    icon: ListOrdered,
    plannedFor: "Phase 3: queued jobs, progress, cancellation and errors.",
  },
  {
    id: "preview",
    title: "Preview",
    icon: Columns2,
    plannedFor: "Phase 3: original PDF and generated Markdown side by side.",
  },
  {
    id: "quality",
    title: "Quality Report",
    icon: ClipboardCheck,
    plannedFor: "Phase 4–5: formula, numeric, table and text-coverage checks; token statistics.",
  },
  { id: "settings", title: "Settings", icon: Settings },
];
