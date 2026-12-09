import { useCallback, useEffect, useRef, useState } from "react";

export const SIDEBAR_STORAGE_KEY = "dataopt.sidebarWidth";
/** Icons only. */
export const COMPACT_WIDTH = 56;
/** The narrowest sidebar that still shows the screen names. */
export const MIN_LABELED_WIDTH = 160;
export const MAX_WIDTH = 360;
export const DEFAULT_WIDTH = 224;
const SAVE_DELAY_MS = 300;

/**
 * The width to show for a requested one: between the labeled minimum and the maximum,
 * or compact when dragged below the halfway point to compact.
 */
export function snapWidth(requested: number): number {
  if (!Number.isFinite(requested)) return DEFAULT_WIDTH;
  if (requested < (COMPACT_WIDTH + MIN_LABELED_WIDTH) / 2) return COMPACT_WIDTH;
  return Math.round(Math.min(MAX_WIDTH, Math.max(MIN_LABELED_WIDTH, requested)));
}

export function isCompact(width: number): boolean {
  return width < MIN_LABELED_WIDTH;
}

export function readWidth(): number {
  try {
    const stored = window.localStorage.getItem(SIDEBAR_STORAGE_KEY);
    return stored === null ? DEFAULT_WIDTH : snapWidth(Number(stored));
  } catch {
    return DEFAULT_WIDTH;
  }
}

function storeWidth(width: number): void {
  try {
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(width));
  } catch {
    // Not stored: the width lasts until the app closes.
  }
}

/**
 * The sidebar width, stored a moment after the last change, and at once when the
 * page goes away.
 */
export function useSidebarWidth(): [number, (requested: number) => void] {
  const [width, setWidthState] = useState(readWidth);
  const pending = useRef<number | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const flush = useCallback(() => {
    clearTimeout(timer.current);
    if (pending.current !== null) storeWidth(pending.current);
    pending.current = null;
  }, []);

  const setWidth = useCallback(
    (requested: number) => {
      const next = snapWidth(requested);
      setWidthState(next);
      pending.current = next;
      clearTimeout(timer.current);
      timer.current = setTimeout(flush, SAVE_DELAY_MS);
    },
    [flush],
  );

  useEffect(() => {
    window.addEventListener("pagehide", flush);
    return () => {
      window.removeEventListener("pagehide", flush);
      flush();
    };
  }, [flush]);

  return [width, setWidth];
}
