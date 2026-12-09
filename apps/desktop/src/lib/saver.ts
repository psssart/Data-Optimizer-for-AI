export type SaveState = "idle" | "pending" | "saving" | "saved" | "error";

export interface SaverStatus<T> {
  state: SaveState;
  error: string | null;
  /** What the last save returned, given only when no newer change is waiting. */
  saved?: T;
}

/**
 * Saves the latest value a short while after the last change.
 *
 * Saves run one after another, so an older value never lands after a newer one.
 * `flush` saves a waiting change at once (leaving the screen, closing the window);
 * after `dispose` the change still goes out but nothing is reported.
 */
export class DebouncedSaver<T> {
  private pending: { value: T; change: number } | null = null;
  /** Counts changes, so only the save of the latest one reports its result. */
  private changes = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  private queue: Promise<void> = Promise.resolve();
  private disposed = false;

  constructor(
    private readonly save: (value: T) => Promise<T>,
    private readonly delayMs: number,
    private readonly report: (status: SaverStatus<T>) => void,
  ) {}

  schedule(value: T): void {
    this.changes += 1;
    this.pending = { value, change: this.changes };
    clearTimeout(this.timer);
    this.timer = setTimeout(() => void this.flush(), this.delayMs);
    this.notify({ state: "pending", error: null });
  }

  /** Save the waiting change now; resolves when every save so far has finished. */
  flush(): Promise<void> {
    clearTimeout(this.timer);
    this.timer = undefined;
    const pending = this.pending;
    if (pending) {
      this.pending = null;
      this.notify({ state: "saving", error: null });
      this.queue = this.queue.then(async () => {
        try {
          const saved = await this.save(pending.value);
          if (pending.change === this.changes) this.notify({ state: "saved", error: null, saved });
        } catch (exc) {
          this.notify({ state: "error", error: exc instanceof Error ? exc.message : String(exc) });
        }
      });
    }
    return this.queue;
  }

  dispose(): void {
    this.disposed = true;
    void this.flush();
  }

  private notify(status: SaverStatus<T>): void {
    if (!this.disposed) this.report(status);
  }
}
