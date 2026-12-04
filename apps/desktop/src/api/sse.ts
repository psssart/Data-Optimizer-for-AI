/**
 * Server-sent events over `fetch`.
 *
 * `EventSource` cannot send an `Authorization` header, and the local API requires one, so the
 * stream is read with `fetch` and parsed here (https://html.spec.whatwg.org/#event-stream-interpretation).
 */

export interface SseMessage {
  event: string;
  data: string;
  id: string | null;
}

/** Incremental parser: feed decoded text in any chunking, get complete messages back. */
export class SseParser {
  private buffer = "";
  private event = "";
  private data: string[] = [];
  private id: string | null = null;
  private lastId: string | null = null;

  push(chunk: string): SseMessage[] {
    this.buffer += chunk;
    const messages: SseMessage[] = [];
    for (;;) {
      const match = /\r\n|\r|\n/.exec(this.buffer);
      if (!match) break;
      // A trailing "\r" might be the first half of "\r\n": wait for more input.
      if (match[0] === "\r" && match.index === this.buffer.length - 1) break;
      const line = this.buffer.slice(0, match.index);
      this.buffer = this.buffer.slice(match.index + match[0].length);
      const message = this.line(line);
      if (message) messages.push(message);
    }
    return messages;
  }

  /** The id of the last dispatched message, for resuming. */
  get lastEventId(): string | null {
    return this.lastId;
  }

  private line(line: string): SseMessage | null {
    if (line === "") return this.dispatch();
    if (line.startsWith(":")) return null; // comment (heartbeat)
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") this.event = value;
    else if (field === "data") this.data.push(value);
    else if (field === "id" && !value.includes("\0")) this.id = value;
    return null;
  }

  private dispatch(): SseMessage | null {
    if (this.id !== null) this.lastId = this.id;
    const hadData = this.data.length > 0;
    const message = { event: this.event || "message", data: this.data.join("\n"), id: this.lastId };
    this.event = "";
    this.data = [];
    this.id = null;
    return hadData ? message : null;
  }
}

export type StreamState = "connecting" | "open" | "closed";

export interface StreamOptions {
  url: string;
  token: string;
  signal: AbortSignal;
  onMessage: (message: SseMessage) => void;
  onState?: (state: StreamState, error?: string) => void;
  /** Delays before reconnecting, in ms; the last one repeats. */
  retryDelays?: number[];
}

const DEFAULT_RETRY_DELAYS = [500, 1000, 2000, 5000];

/** Read an event stream until `signal` aborts, reconnecting with backoff when it drops. */
export async function streamEvents(options: StreamOptions): Promise<void> {
  const { url, token, signal, onMessage, onState } = options;
  const delays = options.retryDelays ?? DEFAULT_RETRY_DELAYS;
  let failures = 0;
  while (!signal.aborted) {
    onState?.("connecting");
    let error: string | undefined;
    try {
      const response = await fetch(url, {
        headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
        cache: "no-store",
        signal,
      });
      if (!response.ok || !response.body) {
        throw new Error(`HTTP ${response.status}`);
      }
      onState?.("open");
      failures = 0;
      const parser = new SseParser();
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        for (const message of parser.push(value)) onMessage(message);
      }
      error = "The event stream ended.";
    } catch (exc) {
      if (signal.aborted) break;
      error = exc instanceof Error ? exc.message : String(exc);
    }
    onState?.("closed", error);
    const delay = delays[Math.min(failures, delays.length - 1)] ?? 1000;
    failures += 1;
    await sleep(delay, signal);
  }
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done, { once: true });
    function done() {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    }
  });
}
