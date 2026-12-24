import { EyeOff, Loader2 } from "lucide-react";
import { useImperativeHandle, useState, type Ref } from "react";

import type { SheetGrid } from "@/api/client";
import { plural } from "@/lib/format";
import { columnLetters } from "@/lib/preview";
import { cn } from "@/lib/utils";

import type { PageScroller } from "./PdfView";

/**
 * A workbook's sheets as plain grids of the cells the backend reads (the values the
 * baseline has, as Excel displays them): one sheet at a time behind tabs, columns lettered
 * and rows numbered as in Excel. Only rows with a value are listed, so a jump in the row
 * numbers is a run of empty rows. Hidden sheets, rows and columns are shown greyed: the
 * conversion reads them too. A sheet is a page of the Markdown, so the tabs follow it.
 */
export function SheetView({
  sheets,
  initialSheet,
  onSheetChange,
  ref,
}: {
  sheets: SheetGrid[];
  initialSheet?: number;
  /** The sheet the user picked, by its number (its page in the Markdown). */
  onSheetChange?: (sheet: number) => void;
  ref?: Ref<PageScroller>;
}) {
  const [current, setCurrent] = useState(() =>
    sheets.some((s) => s.number === initialSheet) ? initialSheet! : (sheets[0]?.number ?? 1),
  );
  useImperativeHandle(
    ref,
    () => ({
      scrollToPage: (page) => {
        if (sheets.some((s) => s.number === page)) setCurrent(page);
      },
    }),
    [sheets],
  );
  const sheet = sheets.find((s) => s.number === current);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-1 overflow-x-auto border-b px-2 py-1 text-xs text-muted-foreground">
        {sheets.map((s) => (
          <button
            key={s.number}
            type="button"
            title={s.hidden ? "Hidden sheet" : undefined}
            onClick={() => {
              setCurrent(s.number);
              onSheetChange?.(s.number);
            }}
            className={cn(
              "flex shrink-0 items-center gap-1 rounded px-2 py-0.5",
              s.number === current ? "bg-muted text-foreground" : "hover:text-foreground",
              s.hidden && "italic opacity-60",
            )}
          >
            {s.hidden && <EyeOff className="size-3" />}
            {s.name}
          </button>
        ))}
      </div>
      <div className="min-h-0 flex-1 overflow-auto">
        {sheet ? <Grid sheet={sheet} /> : <Loader2 className="m-4 size-5 animate-spin" />}
      </div>
    </div>
  );
}

function Grid({ sheet }: { sheet: SheetGrid }) {
  if (sheet.chart || sheet.rows.length === 0) {
    return (
      <p className="p-4 text-sm text-muted-foreground">
        {sheet.chart ? "A chart sheet: it has no cells." : "This sheet has no values."}
      </p>
    );
  }
  const columns = Array.from({ length: sheet.column_count }, (_, i) => sheet.first_column + i);
  const hiddenColumns = new Set(sheet.hidden_columns);
  const cutRows = sheet.total_rows - sheet.rows.length;
  const cutColumns = sheet.total_columns - sheet.column_count;
  const greyed = "bg-muted/70 text-muted-foreground";

  return (
    <>
      {sheet.hidden && (
        <p className="border-b px-2 py-1 text-xs text-muted-foreground">
          A hidden sheet: the conversion reads it too.
        </p>
      )}
      {(cutRows > 0 || cutColumns > 0) && (
        <p className="border-b px-2 py-1 text-xs text-amber-700 dark:text-amber-400">
          Showing the first {plural(sheet.rows.length, "row")} of {sheet.total_rows}
          {cutColumns > 0 &&
            ` and ${plural(sheet.column_count, "column")} of ${sheet.total_columns}`}
          ; the Markdown has them all.
        </p>
      )}
      <table className="border-separate border-spacing-0 font-mono text-xs">
        <thead>
          <tr>
            <th className="sticky top-0 left-0 z-20 border-r border-b bg-muted px-1" />
            {columns.map((column) => (
              <th
                key={column}
                title={hiddenColumns.has(column) ? "Hidden column" : undefined}
                className={cn(
                  "sticky top-0 z-10 border-r border-b bg-muted px-2 font-normal text-muted-foreground",
                  hiddenColumns.has(column) && "italic",
                )}
              >
                {columnLetters(column)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sheet.rows.map((row) => (
            <tr key={row.number} title={row.hidden ? "Hidden row" : undefined}>
              <th
                className={cn(
                  "sticky left-0 z-10 border-r border-b bg-muted px-1 text-right font-normal text-muted-foreground tabular-nums",
                  row.hidden && "italic",
                )}
              >
                {row.number}
              </th>
              {columns.map((column, index) => (
                <td
                  key={column}
                  className={cn(
                    "max-w-80 truncate border-r border-b px-2 py-0.5 whitespace-nowrap",
                    (row.hidden || hiddenColumns.has(column)) && greyed,
                  )}
                  title={row.cells[index] || undefined}
                >
                  {row.cells[index] ?? ""}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
