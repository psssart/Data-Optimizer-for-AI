import { useCallback, useEffect, useRef, useState } from "react";

import { call, type ApiClient, type EngineStatus } from "./client";

/** The fake test engine is offered only in development builds. */
export const INCLUDE_TESTING_ENGINES = import.meta.env.DEV;

/**
 * Engine statuses from the backend. The list comes at once, without starting any engine:
 * installed engines are `unchecked` until their own check (a few seconds each, run in
 * parallel) answers. `reload` does it all again; `loading` is true until every check is in.
 *
 * With `probe: false` the checks are skipped: installed engines stay `unchecked`, and no
 * engine process is started.
 */
export function useEngines(client: ApiClient | null, { probe = true }: { probe?: boolean } = {}) {
  const [engines, setEngines] = useState<EngineStatus[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  /** Answers from an older reload are dropped. */
  const generation = useRef(0);

  const reload = useCallback(async () => {
    if (!client) return;
    const current = ++generation.current;
    const stale = () => current !== generation.current;
    setLoading(true);
    setError(null);
    try {
      const quick = await call(
        client.GET("/api/v1/engines", {
          params: { query: { include_testing: INCLUDE_TESTING_ENGINES, probe: false } },
        }),
      );
      if (stale()) return;
      setEngines(quick);
      if (!probe) return;
      await Promise.all(
        quick
          .filter((engine) => engine.state === "unchecked")
          .map(async (engine) => {
            let status: EngineStatus;
            try {
              status = await call(
                client.GET("/api/v1/engines/{engine_id}", {
                  params: { path: { engine_id: engine.id } },
                }),
              );
            } catch (exc) {
              status = {
                ...engine,
                state: "broken",
                error: `Could not check the engine: ${exc instanceof Error ? exc.message : String(exc)}`,
              };
            }
            if (stale()) return;
            setEngines((list) => list?.map((e) => (e.id === status.id ? status : e)) ?? list);
          }),
      );
    } catch (exc) {
      if (!stale()) setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      if (!stale()) setLoading(false);
    }
  }, [client, probe]);

  useEffect(() => {
    setEngines(null);
    void reload();
  }, [reload]);

  return { engines, error, loading, reload };
}
