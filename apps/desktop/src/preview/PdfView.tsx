import { Loader2, Minus, Plus } from "lucide-react";
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";

import { Button } from "@/components/ui/button";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

/** Bundled with the app (see `pdfjsResources` in vite.config.ts): nothing is downloaded. */
const resource = (dir: string) => new URL(`pdfjs/${dir}/`, document.baseURI).href;

export interface PageScroller {
  scrollToPage: (page: number) => void;
}

interface PageSize {
  width: number;
  height: number;
}

const ZOOMS = [0.5, 0.75, 1, 1.25, 1.5, 2, 3];
const GAP = 12;

/**
 * A PDF rendered with pdf.js. Pages are drawn on canvases only while near the viewport,
 * so long documents stay light. `onPageChange` reports the page at the top of the view;
 * `initialPage` is scrolled to once the pages are laid out.
 */
export function PdfView({
  data,
  onPageChange,
  initialPage,
  ref,
}: {
  data: Uint8Array;
  onPageChange: (page: number) => void;
  initialPage?: number;
  ref?: Ref<PageScroller>;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const pageRefs = useRef<(HTMLDivElement | null)[]>([]);
  const [doc, setDoc] = useState<pdfjs.PDFDocumentProxy | null>(null);
  const [sizes, setSizes] = useState<PageSize[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [width, setWidth] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [near, setNear] = useState<ReadonlySet<number>>(new Set());
  const [current, setCurrent] = useState(1);

  useEffect(() => {
    setDoc(null);
    setSizes([]);
    setError(null);
    // pdf.js takes ownership of the buffer it gets: give it a copy.
    const task = pdfjs.getDocument({
      data: data.slice(),
      cMapUrl: resource("cmaps"),
      cMapPacked: true,
      iccUrl: resource("iccs"),
      standardFontDataUrl: resource("standard_fonts"),
      wasmUrl: resource("wasm"),
    });
    let cancelled = false;
    (async () => {
      const loaded = await task.promise;
      const all: PageSize[] = [];
      for (let n = 1; n <= loaded.numPages; n++) {
        const viewport = (await loaded.getPage(n)).getViewport({ scale: 1 });
        all.push({ width: viewport.width, height: viewport.height });
      }
      if (!cancelled) {
        setDoc(loaded);
        setSizes(all);
      }
    })().catch((exc: unknown) => {
      if (!cancelled) setError(exc instanceof Error ? exc.message : String(exc));
    });
    return () => {
      cancelled = true;
      void task.destroy();
    };
  }, [data]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const observer = new ResizeObserver(([entry]) => {
      // Rounded so small layout changes do not redraw every page.
      if (entry) setWidth(Math.floor((entry.contentRect.width - 2 * GAP) / 8) * 8);
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const container = containerRef.current;
    if (!container || sizes.length === 0) return;
    const observer = new IntersectionObserver(
      (entries) =>
        setNear((previous) => {
          const next = new Set(previous);
          for (const entry of entries) {
            const page = Number((entry.target as HTMLElement).dataset.page);
            if (entry.isIntersecting) next.add(page);
            else next.delete(page);
          }
          return next;
        }),
      { root: container, rootMargin: "100% 0px" },
    );
    for (const element of pageRefs.current) if (element) observer.observe(element);
    return () => observer.disconnect();
  }, [sizes]);

  const currentRef = useRef(1);

  // Once per document, when the pages have their sizes at the container's width.
  const initialRef = useRef(initialPage);
  useEffect(() => {
    initialRef.current = initialPage;
  }, [data, initialPage]);
  useEffect(() => {
    const page = initialRef.current;
    const element = page ? pageRefs.current[page - 1] : null;
    const container = containerRef.current;
    if (!element || !container || width === 0) return;
    initialRef.current = undefined;
    container.scrollTo({ top: element.offsetTop - GAP });
  }, [sizes, width]);

  function updateCurrent() {
    const container = containerRef.current;
    if (!container) return;
    const line = container.scrollTop + container.clientHeight * 0.25;
    let page = 1;
    for (const [index, element] of pageRefs.current.entries()) {
      if (element && element.offsetTop <= line) page = index + 1;
      else break;
    }
    if (page !== currentRef.current) {
      currentRef.current = page;
      setCurrent(page);
      onPageChange(page);
    }
  }

  useImperativeHandle(ref, () => ({
    scrollToPage(page: number) {
      const element = pageRefs.current[page - 1];
      const container = containerRef.current;
      if (element && container) container.scrollTo({ top: element.offsetTop - GAP });
    },
  }));

  const pageWidth = Math.max(100, width * zoom);
  const zoomIndex = ZOOMS.indexOf(zoom);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-1 border-b px-2 py-1 text-xs text-muted-foreground">
        <span className="tabular-nums">
          {sizes.length > 0 ? `Page ${current} of ${sizes.length}` : "PDF"}
        </span>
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
        onScroll={updateCurrent}
        className="relative min-h-0 flex-1 overflow-auto bg-muted/60"
      >
        {error && <p className="p-4 text-sm text-destructive">Cannot open the PDF: {error}</p>}
        {!error && !doc && <Loader2 className="m-4 size-5 animate-spin text-muted-foreground" />}
        {doc && width > 0 && (
          <div className="flex flex-col items-center" style={{ gap: GAP, padding: GAP }}>
            {sizes.map((size, index) => (
              <div
                key={index}
                ref={(element) => {
                  pageRefs.current[index] = element;
                }}
                data-page={index + 1}
                className="relative shrink-0 bg-white shadow-sm"
                style={{ width: pageWidth, height: (pageWidth * size.height) / size.width }}
              >
                {near.has(index + 1) && (
                  <PdfPage doc={doc} pageNumber={index + 1} cssWidth={pageWidth} size={size} />
                )}
                <span className="absolute right-1 bottom-1 rounded bg-black/40 px-1 text-[10px] text-white">
                  {index + 1}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}

function PdfPage({
  doc,
  pageNumber,
  cssWidth,
  size,
}: {
  doc: pdfjs.PDFDocumentProxy;
  pageNumber: number;
  cssWidth: number;
  size: PageSize;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let task: pdfjs.RenderTask | null = null;
    doc
      .getPage(pageNumber)
      .then((page) => {
        const canvas = canvasRef.current;
        if (cancelled || !canvas) return;
        const ratio = window.devicePixelRatio || 1;
        const viewport = page.getViewport({ scale: (cssWidth / size.width) * ratio });
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        task = page.render({ canvas, viewport });
        return task.promise;
      })
      .catch((exc: unknown) => {
        if (!cancelled && !(exc instanceof pdfjs.RenderingCancelledException)) {
          setError(exc instanceof Error ? exc.message : String(exc));
        }
      });
    return () => {
      cancelled = true;
      task?.cancel();
    };
  }, [doc, pageNumber, cssWidth, size]);

  if (error) {
    return (
      <p className="p-2 text-xs text-destructive">
        Page {pageNumber}: {error}
      </p>
    );
  }
  return <canvas ref={canvasRef} className="size-full" />;
}
