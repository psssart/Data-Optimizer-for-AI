import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DebouncedSaver, type SaverStatus } from "./saver";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("DebouncedSaver", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("saves only the latest value once the changes stop", async () => {
    const save = vi.fn(async (v: number) => v);
    const statuses: SaverStatus<number>[] = [];
    const saver = new DebouncedSaver(save, 500, (s) => statuses.push(s));
    saver.schedule(1);
    await vi.advanceTimersByTimeAsync(300);
    saver.schedule(2);
    await vi.advanceTimersByTimeAsync(300);
    expect(save).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(200);
    expect(save).toHaveBeenCalledExactlyOnceWith(2);
    expect(statuses.at(-1)).toEqual({ state: "saved", error: null, saved: 2 });
  });

  it("flushes a waiting change at once, even after dispose", async () => {
    const save = vi.fn(async (v: number) => v);
    const report = vi.fn();
    const saver = new DebouncedSaver(save, 500, report);
    saver.schedule(7);
    report.mockClear();
    saver.dispose();
    await vi.runAllTimersAsync();
    expect(save).toHaveBeenCalledExactlyOnceWith(7);
    expect(report).not.toHaveBeenCalled();
  });

  it("does nothing when no change is waiting", async () => {
    const save = vi.fn(async (v: number) => v);
    const saver = new DebouncedSaver(save, 500, () => {});
    await saver.flush();
    expect(save).not.toHaveBeenCalled();
  });

  it("runs saves in order and reports only the newest result", async () => {
    const first = deferred<number>();
    const save = vi.fn((v: number) => (v === 1 ? first.promise : Promise.resolve(v)));
    const statuses: SaverStatus<number>[] = [];
    const saver = new DebouncedSaver(save, 500, (s) => statuses.push(s));
    saver.schedule(1);
    void saver.flush();
    saver.schedule(2);
    const done = saver.flush();
    await vi.advanceTimersByTimeAsync(0);
    expect(save).toHaveBeenCalledTimes(1);
    first.resolve(1);
    await done;
    expect(save.mock.calls).toEqual([[1], [2]]);
    expect(statuses.filter((s) => s.state === "saved")).toEqual([
      { state: "saved", error: null, saved: 2 },
    ]);
  });

  it("reports a failed save", async () => {
    const saver = new DebouncedSaver<number>(
      () => Promise.reject(new Error("invalid")),
      500,
      (s) => statuses.push(s),
    );
    const statuses: SaverStatus<number>[] = [];
    saver.schedule(1);
    await saver.flush();
    expect(statuses.at(-1)).toEqual({ state: "error", error: "invalid" });
  });
});
