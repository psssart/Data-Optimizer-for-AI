import { describe, expect, it } from "vitest";

import type { FileQuality } from "@/api/client";

import { defaultReportPath, filterFiles, findingsOf, sortWorstFirst, staleFiles } from "./quality";

function file(path: string, extra: Partial<FileQuality> = {}): FileQuality {
  return {
    relative_path: path,
    output_relative_path: path.replace(/\.pdf$/, ".md"),
    engine_id: "fake",
    page_count: 1,
    unit: "page",
    converted_at: "2026-12-01T09:30:00Z",
    status: "pass",
    qa_version: 5,
    outdated: false,
    checks: { text_coverage: "pass", numbers: "pass" },
    findings: {},
    ...extra,
  };
}

const FILES = [
  file("a.pdf"),
  file("b.pdf", {
    status: "warn",
    checks: { text_coverage: "pass", numbers: "warn" },
    findings: { numbers: 1 },
  }),
  file("c.pdf", { status: null, qa_version: null, checks: {} }),
  file("d.pdf", {
    status: "fail",
    checks: { text_coverage: "fail" },
    findings: { text_coverage: 2 },
  }),
  file("Math/e.pdf", { status: "unverifiable", outdated: true, qa_version: 3 }),
  file("f.pdf", { status: "warn", findings: { numbers: 2, tables: 3 } }),
];

describe("quality helpers", () => {
  it("sorts worst first, then by findings and path", () => {
    expect(sortWorstFirst(FILES).map((f) => f.relative_path)).toEqual([
      "d.pdf",
      "f.pdf",
      "b.pdf",
      "c.pdf",
      "Math/e.pdf",
      "a.pdf",
    ]);
    expect(findingsOf(FILES[5]!)).toBe(5);
  });

  it("filters by status, check and search", () => {
    const paths = (filter: Parameters<typeof filterFiles>[1], search = "") =>
      filterFiles(FILES, filter, search).map((f) => f.relative_path);
    expect(paths({ kind: "review" })).toEqual(["b.pdf", "d.pdf", "f.pdf"]);
    expect(paths({ kind: "status", status: "unverifiable" })).toEqual(["Math/e.pdf"]);
    expect(paths({ kind: "not_checked" })).toEqual(["c.pdf"]);
    expect(paths({ kind: "outdated" })).toEqual(["Math/e.pdf"]);
    expect(paths({ kind: "check", check: "numbers" })).toEqual(["b.pdf"]);
    expect(paths({ kind: "all" }, " MATH/")).toEqual(["Math/e.pdf"]);
    expect(paths({ kind: "all" }, "e.md")).toEqual(["Math/e.pdf"]);
  });

  it("finds files to check again", () => {
    expect(staleFiles(FILES).map((f) => f.relative_path)).toEqual(["c.pdf", "Math/e.pdf"]);
  });

  it("suggests a report path in the output folder", () => {
    expect(defaultReportPath("/home/me/University_MD/")).toBe(
      "/home/me/University_MD/quality-report.md",
    );
    expect(defaultReportPath("C:\\Docs\\Out", "json")).toBe("C:\\Docs\\Out\\quality-report.json");
  });
});
