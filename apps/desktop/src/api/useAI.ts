import { useCallback, useEffect, useRef, useState } from "react";

import { isActive } from "@/lib/ai";

import {
  call,
  describeError,
  type AIResult,
  type AIRun,
  type ApiClient,
  type ProviderStatus,
  type TaskInfo,
} from "./client";

const POLL_MS = 1000;

/** Configured providers and whether each can be used (reflects the saved settings). */
export function useProviders(client: ApiClient | null, version?: unknown) {
  const [providers, setProviders] = useState<ProviderStatus[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!client) return;
    try {
      setProviders(await call(client.GET("/api/v1/ai/providers")));
      setError(null);
    } catch (exc) {
      setError(describeError(exc));
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load, version]);

  return { providers, error, reload: load };
}

/** The AI tasks, with their default prompts. */
export function useAITasks(client: ApiClient | null) {
  const [tasks, setTasks] = useState<TaskInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!client) return;
    call(client.GET("/api/v1/ai/tasks")).then(setTasks, (exc: unknown) =>
      setError(describeError(exc)),
    );
  }, [client]);

  return { tasks, error };
}

/**
 * The stored result of an AI task on one converted file, and the run that makes it.
 *
 * The latest run of the task for the file is followed while it is queued or running
 * (polled about once a second); the result is read again once it has finished.
 */
export function useAITask(
  client: ApiClient | null,
  output: string,
  file: string,
  task: string,
  version?: string,
  /** The engine of a `Name (engine).md` result. */
  variant: string | null = null,
) {
  /** `undefined` while loading, `null` when the task has not been run on the file. */
  const [result, setResult] = useState<AIResult | null | undefined>(undefined);
  const [resultError, setResultError] = useState<string | null>(null);
  const [run, setRun] = useState<AIRun | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const current = useRef({ output, file, task, variant });
  current.current = { output, file, task, variant };

  const loadResult = useCallback(async () => {
    if (!client) return;
    const query = { output, file, variant, task };
    const { data, error, response } = await client
      .GET("/api/v1/results/file/ai", { params: { query } })
      .catch((exc: unknown) => ({ data: undefined, error: exc, response: null }));
    const same = current.current;
    if (
      same.output !== output ||
      same.file !== file ||
      same.task !== task ||
      same.variant !== variant
    ) {
      return;
    }
    if (data) {
      setResult(data);
      setResultError(null);
    } else if (response?.status === 404 && errorCode(error) === "no_ai_result") {
      setResult(null);
      setResultError(null);
    } else {
      setResult(null);
      setResultError(describeError(error ?? `HTTP ${response?.status}`));
    }
  }, [client, output, file, task, variant]);

  // The result, and the latest run of this task for the file (one may still be running
  // after the user looked at another file).
  useEffect(() => {
    setResult(undefined);
    setResultError(null);
    setRun(null);
    setRunError(null);
    if (!client) return;
    void loadResult();
    let cancelled = false;
    call(client.GET("/api/v1/ai/runs", { params: { query: { output, file, variant } } })).then(
      (runs) => !cancelled && setRun(runs.find((r) => r.task === task) ?? null),
      () => undefined,
    );
    return () => {
      cancelled = true;
    };
  }, [client, output, file, variant, task, version, loadResult]);

  const runId = run?.id;
  const active = run ? isActive(run.state) : false;
  useEffect(() => {
    if (!client || !runId || !active) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      call(client.GET("/api/v1/ai/runs/{run_id}", { params: { path: { run_id: runId } } })).then(
        (next) => {
          if (cancelled) return;
          setRun(next);
          if (!isActive(next.state)) void loadResult();
        },
        (exc: Error) => !cancelled && setRunError(exc.message),
      );
    }, POLL_MS);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [client, runId, active, loadResult]);

  const start = useCallback(
    async (provider: string | null, checkMeaning = false) => {
      if (!client) return;
      setStarting(true);
      setRunError(null);
      try {
        setRun(
          await call(
            client.POST("/api/v1/ai/runs", {
              body: {
                output,
                file,
                variant,
                task,
                provider,
                min_chars: 200,
                check_meaning: checkMeaning,
              },
            }),
          ),
        );
      } catch (exc) {
        setRunError(describeError(exc));
      } finally {
        setStarting(false);
      }
    },
    [client, output, file, variant, task],
  );

  const cancel = useCallback(async () => {
    if (!client || !runId) return;
    try {
      setRun(
        await call(
          client.POST("/api/v1/ai/runs/{run_id}/cancel", {
            params: { path: { run_id: runId } },
          }),
        ),
      );
    } catch (exc) {
      setRunError(describeError(exc));
    }
  }, [client, runId]);

  return { result, resultError, run, runError, starting, start, cancel };
}

function errorCode(error: unknown): string | null {
  if (error && typeof error === "object" && "error" in error) {
    const body = (error as { error?: { code?: unknown } }).error;
    if (body && typeof body.code === "string") return body.code;
  }
  return null;
}
