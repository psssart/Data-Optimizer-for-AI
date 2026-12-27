import type { PagePreview } from "@/api/client";
import { plural } from "@/lib/format";
import { cn } from "@/lib/utils";

import { ModeSwitch, type ViewMode } from "./ModeSwitch";

/**
 * An HTML page, or a section of a book, laid out or as its source text.
 *
 * Laid out, it is in a frame without any permission: `sandbox=""` runs no script, submits no
 * form and opens nothing, and its origin is not the app's. The backend has already taken out
 * scripts and addresses and given the page a policy that loads nothing (`page_preview`), so
 * each of the two holds without the other. The source is the file as written, shown as text
 * only. It has no pages to follow: `BookView` switches between sections.
 */
export function PageView({
  page,
  mode,
  onModeChange,
}: {
  page: PagePreview;
  mode: ViewMode;
  onModeChange: (mode: ViewMode) => void;
}) {
  const source = mode === "source";
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-3 border-b px-2 py-1 text-xs text-muted-foreground">
        <ModeSwitch mode={mode} onChange={onModeChange} label="Web page view" />
        {source ? (
          <span>{page.source_truncated ? "HTML, only its beginning" : "HTML"}</span>
        ) : (
          <span title="Scripts, links and everything on the web are off, so the page can look plainer than in a browser.">
            Offline, without scripts
          </span>
        )}
        {!source && page.images_left_out > 0 && (
          <span className="ml-auto">{plural(page.images_left_out, "image")} not shown</span>
        )}
      </div>
      {source && (
        <pre className="min-h-0 flex-1 overflow-auto p-4 font-mono text-xs leading-relaxed wrap-anywhere whitespace-pre-wrap">
          {page.source}
        </pre>
      )}
      <iframe
        title="Source page"
        sandbox=""
        referrerPolicy="no-referrer"
        srcDoc={page.html}
        // Pages expect a browser's white background, whatever the app's theme. It stays
        // mounted behind the source text, so the page keeps its scroll position.
        className={cn("min-h-0 w-full flex-1 bg-white [color-scheme:light]", source && "hidden")}
      />
    </div>
  );
}
