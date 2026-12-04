import { useCallback, useEffect, useState } from "react";

import { call, type ApiClient, type EngineStatus } from "./client";

/** The fake test engine is offered only in development builds. */
export const INCLUDE_TESTING_ENGINES = import.meta.env.DEV;

/** Engine statuses from the backend. `reload` re-probes them (it can take a few seconds). */
export function useEngines(client: ApiClient | null) {
  const [engines, setEngines] = useState<EngineStatus[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const reload = useCallback(async () => {
    if (!client) return;
    setLoading(true);
    setError(null);
    try {
      setEngines(
        await call(
          client.GET("/api/v1/engines", {
            params: { query: { include_testing: INCLUDE_TESTING_ENGINES } },
          }),
        ),
      );
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    setEngines(null);
    void reload();
  }, [reload]);

  return { engines, error, loading, reload };
}
