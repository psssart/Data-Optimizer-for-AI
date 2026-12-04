import { createContext, useContext, useEffect, useMemo, useReducer, useState } from "react";

import type { JobStreamEvent } from "@/api/client";
import { streamEvents, type StreamState } from "@/api/sse";
import { useBackend } from "@/backend/BackendContext";

import { applyEvent, initialJobsState, type JobsState } from "./state";

interface JobsContextValue extends JobsState {
  /** Whether live updates are arriving. */
  connection: StreamState;
  /** Why the stream last dropped, if it did. */
  connectionError: string | null;
}

const JobsContext = createContext<JobsContextValue | null>(null);

type Action = { type: "event"; event: JobStreamEvent } | { type: "reset" };

function reducer(state: JobsState, action: Action): JobsState {
  return action.type === "reset" ? initialJobsState : applyEvent(state, action.event);
}

/** Follows `/jobs/events` while the backend is ready; every screen reads jobs from here. */
export function JobsProvider({ children }: { children: React.ReactNode }) {
  const { status } = useBackend();
  const [state, dispatch] = useReducer(reducer, initialJobsState);
  const [connection, setConnection] = useState<StreamState>("closed");
  const [connectionError, setConnectionError] = useState<string | null>(null);

  const baseUrl = status.state === "ready" ? status.base_url : null;
  const token = status.state === "ready" ? status.token : null;

  useEffect(() => {
    dispatch({ type: "reset" });
    if (!baseUrl || !token) {
      setConnection("closed");
      return;
    }
    const controller = new AbortController();
    void streamEvents({
      url: `${baseUrl}/api/v1/jobs/events`,
      token,
      signal: controller.signal,
      onMessage(message) {
        try {
          dispatch({ type: "event", event: JSON.parse(message.data) as JobStreamEvent });
        } catch (exc) {
          console.error("Bad job event", message, exc);
        }
      },
      onState(state, error) {
        setConnection(state);
        if (state === "open") setConnectionError(null);
        else if (error) setConnectionError(error);
      },
    });
    return () => controller.abort();
  }, [baseUrl, token]);

  const value = useMemo(
    () => ({ ...state, connection, connectionError }),
    [state, connection, connectionError],
  );
  return <JobsContext.Provider value={value}>{children}</JobsContext.Provider>;
}

export function useJobs(): JobsContextValue {
  const value = useContext(JobsContext);
  if (!value) throw new Error("useJobs must be used inside <JobsProvider>");
  return value;
}
