import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { useCallback, useEffect, useRef, useState } from "react";

import { DebouncedSaver, type SaverStatus } from "@/lib/saver";

import { call, type ApiClient, type Settings } from "./client";

const SAVE_DELAY_MS = 600;

/**
 * Saves settings on their own, shortly after the last change. A waiting change is saved
 * at once when the screen goes away (switching screens), the page is hidden or the
 * window is closed. `onSaved` gets what the backend stored, unless a newer change waits.
 */
export function useSettingsAutosave(client: ApiClient, onSaved?: (settings: Settings) => void) {
  const [status, setStatus] = useState<SaverStatus<Settings>>({ state: "idle", error: null });
  const saverRef = useRef<DebouncedSaver<Settings> | null>(null);
  const onSavedRef = useRef(onSaved);
  useEffect(() => {
    onSavedRef.current = onSaved;
  });

  useEffect(() => {
    const saver = new DebouncedSaver<Settings>(
      (body) => call(client.PUT("/api/v1/settings", { body })),
      SAVE_DELAY_MS,
      (next) => {
        setStatus(next);
        if (next.saved) onSavedRef.current?.(next.saved);
      },
    );
    saverRef.current = saver;
    const flush = () => void saver.flush();
    const onHidden = () => {
      if (document.visibilityState === "hidden") flush();
    };
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", onHidden);
    // The window waits for the handler, so the last change is stored before it closes.
    let unlistenClose: (() => void) | undefined;
    let disposed = false;
    if (isTauri()) {
      void getCurrentWindow()
        .onCloseRequested(() => saver.flush())
        .then((unlisten) => {
          if (disposed) unlisten();
          else unlistenClose = unlisten;
        });
    }
    return () => {
      disposed = true;
      unlistenClose?.();
      window.removeEventListener("pagehide", flush);
      document.removeEventListener("visibilitychange", onHidden);
      saver.dispose();
      if (saverRef.current === saver) saverRef.current = null;
    };
  }, [client]);

  const schedule = useCallback((settings: Settings) => saverRef.current?.schedule(settings), []);
  return { status, schedule };
}
