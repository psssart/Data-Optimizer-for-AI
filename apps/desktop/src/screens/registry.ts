import {
  ClipboardCheck,
  Columns2,
  FileInput,
  LayoutDashboard,
  Settings,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";

export type ScreenId = "dashboard" | "explorer" | "conversion" | "preview" | "quality" | "settings";

export interface ScreenInfo {
  id: ScreenId;
  title: string;
  icon: LucideIcon;
}

/** The main screens, top of the sidebar. */
export const SCREENS: ScreenInfo[] = [
  { id: "dashboard", title: "Dashboard", icon: LayoutDashboard },
  { id: "explorer", title: "Convert", icon: FileInput },
  { id: "conversion", title: "Conversion Settings", icon: SlidersHorizontal },
  { id: "preview", title: "Preview & Validate", icon: Columns2 },
];

/** Screens for setup and advanced use, at the bottom of the sidebar. */
export const FOOTER_SCREENS: ScreenInfo[] = [
  { id: "settings", title: "Settings", icon: Settings },
  { id: "quality", title: "Quality Report", icon: ClipboardCheck },
];
