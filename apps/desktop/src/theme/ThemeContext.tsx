import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { createContext, useContext, useEffect, useState } from "react";

import {
  applyTheme,
  mediaTheme,
  readPreference,
  resolveTheme,
  storePreference,
  type Theme,
  type ThemePreference,
} from "@/theme/theme";

interface ThemeContextValue {
  preference: ThemePreference;
  /** What is shown: the preference, or the system's theme for "system". */
  theme: Theme;
  setPreference: (preference: ThemePreference) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [preference, setPreferenceState] = useState<ThemePreference>(readPreference);
  const [system, setSystem] = useState<Theme | null>(mediaTheme);
  const theme = resolveTheme(preference, system);

  useEffect(() => applyTheme(theme), [theme]);

  // The window's theme is the operating system's: more reliable than the webview's
  // media query on Linux. Without either, the theme is dark.
  useEffect(() => {
    const media =
      typeof window.matchMedia === "function"
        ? window.matchMedia("(prefers-color-scheme: dark)")
        : null;
    const onMedia = () => setSystem(mediaTheme());
    media?.addEventListener("change", onMedia);
    let unlisten: (() => void) | undefined;
    let cancelled = false;
    if (isTauri()) {
      const win = getCurrentWindow();
      win.theme().then(
        (t) => !cancelled && t && setSystem(t),
        () => undefined,
      );
      win
        .onThemeChanged(({ payload }) => setSystem(payload))
        .then(
          (fn) => (cancelled ? fn() : (unlisten = fn)),
          () => undefined,
        );
    }
    return () => {
      cancelled = true;
      media?.removeEventListener("change", onMedia);
      unlisten?.();
    };
  }, []);

  const setPreference = (next: ThemePreference) => {
    storePreference(next);
    setPreferenceState(next);
  };

  return (
    <ThemeContext.Provider value={{ preference, theme, setPreference }}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme(): ThemeContextValue {
  const value = useContext(ThemeContext);
  if (!value) throw new Error("useTheme needs a ThemeProvider");
  return value;
}
