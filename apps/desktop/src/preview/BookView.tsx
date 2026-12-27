import { ChevronLeft, ChevronRight, Loader2 } from "lucide-react";
import { useEffect, useImperativeHandle, useRef, useState, type Ref } from "react";

import { describeError, type BookSection, type PagePreview } from "@/api/client";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { sectionLabel } from "@/lib/preview";

import type { ViewMode } from "./ModeSwitch";
import { PageView } from "./PageView";
import type { PageScroller } from "./PdfView";

/** Scrolling through the Markdown passes sections by: only one it rests on is loaded. */
const LOAD_DELAY_MS = 150;
/** Sections kept: each has its pictures in it. */
const KEPT_SECTIONS = 8;

/**
 * A book, one section at a time, each shown as a web page is (`PageView`). A section is a page
 * of the Markdown, so the choice follows it. Sections are loaded when shown; the last
 * few are kept.
 */
export function BookView({
  sections,
  load,
  initialSection,
  onSectionChange,
  mode,
  onModeChange,
  ref,
}: {
  sections: BookSection[];
  /** Fetches a section by its number. */
  load: (section: number) => Promise<PagePreview>;
  initialSection?: number;
  /** The section the user picked, by its number (its page in the Markdown). */
  onSectionChange?: (section: number) => void;
  mode: ViewMode;
  onModeChange: (mode: ViewMode) => void;
  ref?: Ref<PageScroller>;
}) {
  const [index, setIndex] = useState(() =>
    Math.max(
      0,
      sections.findIndex((s) => s.number === initialSection),
    ),
  );
  const [pages, setPages] = useState<ReadonlyMap<number, PagePreview>>(new Map());
  const [error, setError] = useState<string | null>(null);
  // Only the sections decide what to load: a new function for the same book changes nothing.
  const loadRef = useRef(load);
  loadRef.current = load;
  useImperativeHandle(
    ref,
    () => ({
      scrollToPage: (page) => {
        const found = sections.findIndex((s) => s.number === page);
        if (found >= 0) setIndex(found);
      },
    }),
    [sections],
  );

  const section = sections[index];
  const number = section?.number;
  const problem = section?.problem;
  const page = number === undefined ? undefined : pages.get(number);
  const loaded = page !== undefined;
  useEffect(() => {
    setError(null);
    if (number === undefined || problem || loaded) return;
    let cancelled = false;
    const timer = setTimeout(() => {
      loadRef.current(number).then(
        (next) =>
          !cancelled &&
          setPages((known) => new Map([...known].slice(1 - KEPT_SECTIONS)).set(number, next)),
        (exc: unknown) => !cancelled && setError(describeError(exc)),
      );
    }, LOAD_DELAY_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [number, problem, loaded]);

  function pick(next: number) {
    const chosen = sections[next];
    if (!chosen) return;
    setIndex(next);
    onSectionChange?.(chosen.number);
  }

  const failure = problem ? `This section can't be read: ${problem}.` : error;
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-1 border-b px-2 py-1">
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Previous section"
          disabled={index === 0}
          onClick={() => pick(index - 1)}
        >
          <ChevronLeft />
        </Button>
        <Select value={String(index)} onValueChange={(value) => pick(Number(value))}>
          <SelectTrigger size="sm" aria-label="Section" className="min-w-0 flex-1 text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {sections.map((s, i) => (
              <SelectItem key={s.number} value={String(i)} className="text-xs">
                {sectionLabel(s)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Next section"
          disabled={index >= sections.length - 1}
          onClick={() => pick(index + 1)}
        >
          <ChevronRight />
        </Button>
      </div>
      <div className="min-h-0 flex-1">
        {page ? (
          // A new frame per section, so each starts at its top.
          <PageView key={number} page={page} mode={mode} onModeChange={onModeChange} />
        ) : failure ? (
          <p className="p-4 text-sm text-muted-foreground">{failure}</p>
        ) : (
          <Loader2 className="m-4 size-5 animate-spin text-muted-foreground" />
        )}
      </div>
    </div>
  );
}
