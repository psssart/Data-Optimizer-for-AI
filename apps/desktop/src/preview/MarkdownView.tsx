import "katex/dist/katex.min.css";

import { ImageOff } from "lucide-react";
import { memo, useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";
import Markdown, { type Components } from "react-markdown";
import rehypeKatex from "rehype-katex";
import rehypeRaw from "rehype-raw";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

import type { ApiClient, MarkdownSegment, PageUnit } from "@/api/client";
import { isNumbered } from "@/lib/format";
import { assetPath, segmentForPage } from "@/lib/preview";
import { cn } from "@/lib/utils";

import type { PageScroller } from "./PdfView";

export type MarkdownMode = "rendered" | "source";

interface AssetSource {
  client: ApiClient;
  output: string;
  file: string;
  variant?: string | null;
}

/**
 * The raw Markdown of a result, split by source page. Rendered mode sanitizes any HTML the
 * engine emitted (after parsing it), then typesets math with KaTeX; source mode shows the
 * text exactly as written to `raw.md`.
 */
export function MarkdownView({
  segments,
  mode,
  assets,
  onPageChange,
  onPageClick,
  unit = "page",
  ref,
}: {
  segments: MarkdownSegment[];
  mode: MarkdownMode;
  assets: AssetSource;
  onPageChange: (page: number) => void;
  /** Shows the page in the source; without it page markers are plain labels. */
  onPageClick?: (page: number) => void;
  /** What the source's numbered units are called. */
  unit?: PageUnit;
  ref?: Ref<PageScroller>;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const sectionRefs = useRef<(HTMLElement | null)[]>([]);
  const currentRef = useRef<number | null>(null);

  useImperativeHandle(ref, () => ({
    scrollToPage(page: number) {
      const index = segmentForPage(segments, page);
      const element = index == null ? null : sectionRefs.current[index];
      const container = containerRef.current;
      if (element && container) container.scrollTo({ top: element.offsetTop });
    },
  }));

  function updateCurrent() {
    const container = containerRef.current;
    if (!container) return;
    const line = container.scrollTop + container.clientHeight * 0.25;
    let page: number | null = null;
    for (const [index, element] of sectionRefs.current.entries()) {
      if (!element || element.offsetTop > line) break;
      page = segments[index]?.page ?? page;
    }
    if (page != null && page !== currentRef.current) {
      currentRef.current = page;
      onPageChange(page);
    }
  }

  return (
    <div ref={containerRef} onScroll={updateCurrent} className="relative h-full overflow-auto">
      {segments.map((segment, index) => (
        <section
          key={index}
          ref={(element) => {
            sectionRefs.current[index] = element;
          }}
          className="px-4 pb-2"
        >
          {isNumbered(unit) && <PageMarker page={segment.page} unit={unit} onClick={onPageClick} />}
          {mode === "source" ? (
            <pre className="font-mono text-xs leading-relaxed whitespace-pre-wrap">
              {segment.markdown}
            </pre>
          ) : (
            <RenderedSegment markdown={segment.markdown} assets={assets} />
          )}
        </section>
      ))}
    </div>
  );
}

function PageMarker({
  page,
  unit,
  onClick,
}: {
  page: number | null;
  unit: PageUnit;
  onClick?: (page: number) => void;
}) {
  if (page == null) {
    return <div className="py-2 text-[11px] text-muted-foreground">Not matched to a {unit}</div>;
  }
  return (
    <div className="flex items-center gap-2 py-2 text-[11px] text-muted-foreground">
      {onClick ? (
        <button
          type="button"
          onClick={() => onClick(page)}
          className="shrink-0 rounded border px-1.5 hover:bg-muted hover:text-foreground"
          title={`Show ${unit} ${page} in the source`}
        >
          {unit} {page}
        </button>
      ) : (
        <span className="shrink-0 rounded border px-1.5">
          {unit} {page}
        </span>
      )}
      <span className="h-px flex-1 bg-border" />
    </div>
  );
}

const RenderedSegment = memo(function RenderedSegment({
  markdown,
  assets,
}: {
  markdown: string;
  assets: AssetSource;
}) {
  const components: Components = {
    img: ({ src, alt }) => (
      <AssetImage src={typeof src === "string" ? src : undefined} alt={alt} source={assets} />
    ),
    // Never navigate the app window away; show where a link points instead.
    a: ({ href, children }) => (
      <a
        href={href}
        title={href}
        onClick={(event) => event.preventDefault()}
        className="cursor-default"
      >
        {children}
      </a>
    ),
  };
  return (
    <div className="markdown-body">
      <Markdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[
          rehypeRaw,
          rehypeSanitize,
          [rehypeKatex, { throwOnError: false, strict: "ignore", trust: false }],
        ]}
        components={components}
      >
        {markdown}
      </Markdown>
    </div>
  );
});

/** Images are fetched through the API (it needs the token) and shown from a blob URL. */
function AssetImage({
  src,
  alt,
  source,
}: {
  src: string | undefined;
  alt: string | undefined;
  source: AssetSource;
}) {
  const path = assetPath(src);
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!path) return;
    let objectUrl: string | null = null;
    let cancelled = false;
    setFailed(false);
    source.client
      .GET("/api/v1/results/asset", {
        params: {
          query: { output: source.output, file: source.file, variant: source.variant, path },
        },
        parseAs: "blob",
      })
      .then(({ data, response }) => {
        if (cancelled) return;
        if (!response.ok || !(data instanceof Blob)) {
          setFailed(true);
          return;
        }
        objectUrl = URL.createObjectURL(data);
        setUrl(objectUrl);
      })
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [path, source.client, source.output, source.file, source.variant]);

  if (!path || failed) {
    return (
      <span
        className={cn(
          "inline-flex items-center gap-1 rounded border border-dashed px-2 py-1 text-xs",
          "text-muted-foreground",
        )}
        title={src}
      >
        <ImageOff className="size-3.5" />
        {path ? "image not found" : "external image not loaded"}: {alt || src}
      </span>
    );
  }
  return url ? <img src={url} alt={alt ?? ""} /> : <span className="text-xs">…</span>;
}
