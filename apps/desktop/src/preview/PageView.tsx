import type { PagePreview } from "@/api/client";
import { plural } from "@/lib/format";

/**
 * An HTML page in a frame without any permission: `sandbox=""` runs no script, submits no
 * form and opens nothing, and its origin is not the app's. The backend has already taken out
 * scripts and addresses and given the page a policy that loads nothing (`page_preview`), so
 * each of the two holds without the other. The page is one unit: it has no page to follow.
 */
export function PageView({ page }: { page: PagePreview }) {
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div
        className="flex items-center gap-1 border-b px-2 py-1 text-xs text-muted-foreground"
        title="Scripts, links and everything on the web are off, so the page can look plainer than in a browser."
      >
        <span>Web page, offline and without scripts</span>
        {page.images_left_out > 0 && (
          <span className="ml-auto">{plural(page.images_left_out, "image")} not shown</span>
        )}
      </div>
      <iframe
        title="Source page"
        sandbox=""
        referrerPolicy="no-referrer"
        srcDoc={page.html}
        // Pages expect a browser's white background, whatever the app's theme.
        className="min-h-0 w-full flex-1 bg-white [color-scheme:light]"
      />
    </div>
  );
}
