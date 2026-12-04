import { invoke, isTauri } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { createApiClient, type ApiClient } from "@/api/client";

/** Mirrors `BackendStatus` in `src-tauri/src/backend.rs`. */
export type BackendStatus =
  | { state: "starting"; command: string }
  | { state: "ready"; base_url: string; token: string; pid: number }
  | { state: "failed"; message: string };

interface BackendContextValue {
  status: BackendStatus;
  /** Present only while the backend is ready. */
  client: ApiClient | null;
  restart: () => Promise<void>;
}

const STATUS_EVENT = "backend-status";

const BackendContext = createContext<BackendContextValue | null>(null);

export function BackendProvider({ children }: { children: React.ReactNode }) {
  const [status, setStatus] = useState<BackendStatus>(() =>
    isTauri()
      ? { state: "starting", command: "" }
      : {
          state: "failed",
          message: "Not running inside the desktop app. Start it with `npm run tauri dev`.",
        },
  );

  useEffect(() => {
    if (!isTauri()) return;
    let cancelled = false;
    const unlisten = listen<BackendStatus>(STATUS_EVENT, (event) => setStatus(event.payload));
    // The backend may have reported before this listener existed.
    invoke<BackendStatus | null>("backend_status").then((current) => {
      if (!cancelled && current) setStatus(current);
    });
    return () => {
      cancelled = true;
      void unlisten.then((stop) => stop());
    };
  }, []);

  const restart = useCallback(async () => {
    try {
      await invoke("restart_backend");
    } catch (exc) {
      setStatus({ state: "failed", message: String(exc) });
    }
  }, []);

  const client = useMemo(
    () => (status.state === "ready" ? createApiClient(status.base_url, status.token) : null),
    [status],
  );

  const value = useMemo(() => ({ status, client, restart }), [status, client, restart]);
  return <BackendContext.Provider value={value}>{children}</BackendContext.Provider>;
}

export function useBackend(): BackendContextValue {
  const value = useContext(BackendContext);
  if (!value) throw new Error("useBackend must be used inside <BackendProvider>");
  return value;
}
