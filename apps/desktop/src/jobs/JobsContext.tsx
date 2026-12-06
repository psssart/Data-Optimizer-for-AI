import { createContext, useContext, useEffect, useMemo, useReducer, useState } from "react";

import { call, type Job, type JobStreamEvent } from "@/api/client";
import { streamEvents, type StreamState } from "@/api/sse";
import { useBackend } from "@/backend/BackendContext";

import { applyEvent, applyList, initialJobsState, type JobsState } from "./state";

interface JobsContextValue extends JobsState {
  /** Whether live updates are arriving. */
  connection: StreamState;
  /** Why the stream last dropped, if it did. */
  connectionError: string | null;
}

const JobsContext = createContext<JobsContextValue | null>(null);

type Action =
  { type: "event"; event: JobStreamEvent } | { type: "list"; jobs: Job[] } | { type: "reset" };

function reducer(state: JobsState, action: Action): JobsState {
  switch (action.type) {
    case "reset":
      return initialJobsState;
    case "list":
      return applyList(state, action.jobs);
    case "event":
      return applyEvent(state, action.event);
  }
}

/** Follows `/jobs/events` while the backend is ready; every screen reads jobs from here. */
export function JobsProvider({ children }: { children: React.ReactNode }) {
  const { status, client } = useBackend();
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
    // Shows the jobs at once; the stream's snapshot replaces them when it arrives.
    if (client) {
      call(client.GET("/api/v1/jobs", { params: { query: { limit: 50 } } })).then(
        (jobs) => !controller.signal.aborted && dispatch({ type: "list", jobs }),
        () => undefined,
      );
    }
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
  }, [baseUrl, token, client]);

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
