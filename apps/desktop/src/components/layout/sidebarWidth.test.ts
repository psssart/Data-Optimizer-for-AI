import { afterEach, describe, expect, it, vi } from "vitest";

import {
  COMPACT_WIDTH,
  DEFAULT_WIDTH,
  MAX_WIDTH,
  MIN_LABELED_WIDTH,
  isCompact,
  readWidth,
  SIDEBAR_STORAGE_KEY,
  snapWidth,
} from "./sidebarWidth";

describe("snapWidth", () => {
  it("keeps widths in the labeled range", () => {
    expect(snapWidth(250)).toBe(250);
    expect(snapWidth(250.4)).toBe(250);
  });

  it("clamps to the maximum", () => {
    expect(snapWidth(2000)).toBe(MAX_WIDTH);
  });

  it("holds the labeled minimum until halfway to compact", () => {
    expect(snapWidth(MIN_LABELED_WIDTH - 10)).toBe(MIN_LABELED_WIDTH);
    expect(snapWidth(100)).toBe(COMPACT_WIDTH);
    expect(snapWidth(0)).toBe(COMPACT_WIDTH);
    expect(isCompact(snapWidth(0))).toBe(true);
    expect(isCompact(snapWidth(MIN_LABELED_WIDTH))).toBe(false);
  });

  it("falls back to the default for nonsense", () => {
    expect(snapWidth(Number.NaN)).toBe(DEFAULT_WIDTH);
  });
});

describe("readWidth", () => {
  const storage = new Map<string, string>();
  afterEach(() => {
    storage.clear();
    vi.unstubAllGlobals();
  });

  function stubStorage() {
    vi.stubGlobal("window", {
      localStorage: {
        getItem: (k: string) => storage.get(k) ?? null,
        setItem: (k: string, v: string) => storage.set(k, v),
      },
    });
  }

  it("is the default when nothing is stored", () => {
    stubStorage();
    expect(readWidth()).toBe(DEFAULT_WIDTH);
  });

  it("snaps a stored value", () => {
    stubStorage();
    storage.set(SIDEBAR_STORAGE_KEY, "9999");
    expect(readWidth()).toBe(MAX_WIDTH);
    storage.set(SIDEBAR_STORAGE_KEY, "garbage");
    expect(readWidth()).toBe(DEFAULT_WIDTH);
  });
});
