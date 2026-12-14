import { Loader2, Minus, Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

const ZOOMS = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];
/** Prefix of docx-preview's class names and of the style rules it writes. */
const CLASS_NAME = "dataopt-docx";

/**
 * A Word document laid out as HTML by docx-preview (loaded only when one is shown). It is
 * one unit, so it reports no page to follow. The document is untrusted: links never
 * navigate, embedded HTML parts (`altChunk`) are left out, and images and fonts become
 * `data:` URLs, so nothing is fetched (the app's CSP blocks other sources anyway).
 */
export function DocxView({ data }: { data: Uint8Array }) {
  const containerRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const styleRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // Width of the widest page at 100%, measured once it is laid out.
  const [pageWidth, setPageWidth] = useState(0);
  const [width, setWidth] = useState(0);
  const [zoom, setZoom] = useState(1);

  useEffect(() => {
    const body = bodyRef.current;
    const style = styleRef.current;
    if (!body || !style) return;
    setError(null);
    setLoading(true);
    setPageWidth(0);
    setZoom(1);
    let cancelled = false;
    (async () => {
      const { renderAsync } = await import("docx-preview");
      if (cancelled) return;
      await renderAsync(data.slice(), body, style, {
        className: CLASS_NAME,
        inWrapper: true,
        breakPages: true,
        ignoreLastRenderedPageBreak: true,
        renderHeaders: true,
        renderFooters: true,
        renderFootnotes: true,
        renderEndnotes: true,
        // The final view, as the conversion reads it.
        renderChanges: false,
        renderComments: false,
        renderAltChunks: false,
        useBase64URL: true,
      });
      if (cancelled) return;
      const pages = body.querySelectorAll<HTMLElement>(`section.${CLASS_NAME}`);
      setPageWidth(Math.max(0, ...[...pages].map((page) => page.offsetWidth)));
    })()
      .catch((exc: unknown) => {
        if (!cancelled) setError(exc instanceof Error ? exc.message : String(exc));
      })
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
      body.replaceChildren();
      style.replaceChildren();
    };
  }, [data]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.floor(entry.contentRect.width / 8) * 8);
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  // 100% fits the page to the pane, never wider than the page itself.
  const fit = pageWidth > 0 && width > 0 ? Math.min(1, (width - 24) / pageWidth) : 1;
  const zoomIndex = ZOOMS.indexOf(zoom);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-1 border-b px-2 py-1 text-xs text-muted-foreground">
        <span>Word document</span>
        <div className="ml-auto flex items-center gap-1">
          <Button
            variant="ghost"
            size="icon"
            className="size-6"
            aria-label="Zoom out"
            disabled={zoomIndex <= 0}
            onClick={() => setZoom(ZOOMS[zoomIndex - 1] ?? zoom)}
          >
            <Minus />
          </Button>
          <button
            type="button"
            className="w-12 tabular-nums hover:text-foreground"
            title="Fit width"
            onClick={() => setZoom(1)}
          >
            {Math.round(zoom * 100)}%
          </button>
          <Button
            variant="ghost"
            size="icon"
            className="size-6"
            aria-label="Zoom in"
            disabled={zoomIndex >= ZOOMS.length - 1}
            onClick={() => setZoom(ZOOMS[zoomIndex + 1] ?? zoom)}
          >
            <Plus />
          </Button>
        </div>
      </div>
      <div
        ref={containerRef}
        className="relative min-h-0 flex-1 overflow-auto bg-muted/60"
        // Links in the document never navigate the app.
        onClickCapture={(event) => {
          if ((event.target as Element).closest("a")) event.preventDefault();
        }}
      >
        {error && (
          <p className="p-4 text-sm text-destructive">Cannot open the Word document: {error}</p>
        )}
        {loading && <Loader2 className="m-4 size-5 animate-spin text-muted-foreground" />}
        <div ref={styleRef} hidden />
        <div
          ref={bodyRef}
          className="dataopt-docx-body"
          style={{ zoom: fit * zoom, visibility: loading ? "hidden" : undefined }}
        />
      </div>
    </div>
  );
}
