import { describe, expect, it } from "vitest";

import type { ManifestEntry, MarkdownSegment, ResultSummary } from "@/api/client";

import { assetPath, columnLetters, freshness, sectionLabel, segmentForPage } from "./preview";

describe("assetPath", () => {
  it("keeps relative paths inside the result", () => {
    expect(assetPath("images/page_0_image_1.jpg")).toBe("images/page_0_image_1.jpg");
    expect(assetPath("./images/fig%201.png?x=1")).toBe("images/fig 1.png");
    expect(assetPath("_page_1_Picture_2.jpeg")).toBe("_page_1_Picture_2.jpeg");
  });

  it("refuses everything else", () => {
    for (const src of [
      undefined,
      "",
      "https://example.com/a.png",
      "data:image/png;base64,AAAA",
      "file:///etc/passwd",
      "C:/x.png",
      "/abs.png",
      "../other/raw.md",
      "images/%2e%2e/x.png",
      "a\\b.png",
      "%zz",
    ]) {
      expect(assetPath(src)).toBeNull();
    }
  });
});

describe("freshness", () => {
  const result = {
    source_size_bytes: 100,
    source_modified_at: "2026-12-04T10:00:00.123456Z",
  } as ResultSummary;
  const entry = (size: number, modified: string) =>
    ({ size_bytes: size, modified_at: modified }) as ManifestEntry;

  it("compares size and modification time", () => {
    expect(freshness(result, entry(100, "2026-12-04T10:00:00.123+00:00"))).toBe("current");
    expect(freshness(result, entry(101, "2026-12-04T10:00:00.123Z"))).toBe("outdated");
    expect(freshness(result, entry(100, "2026-12-04T10:05:00Z"))).toBe("outdated");
  });
});

describe("segmentForPage", () => {
  const segments = [null, 1, 3, 4].map((page) => ({ page, markdown: "" })) as MarkdownSegment[];

  it("finds the page or the closest earlier one", () => {
    expect(segmentForPage(segments, 1)).toBe(1);
    expect(segmentForPage(segments, 2)).toBe(1);
    expect(segmentForPage(segments, 4)).toBe(3);
    expect(segmentForPage(segments, 9)).toBe(3);
  });

  it("falls back to the first segment", () => {
    expect(segmentForPage([{ page: null, markdown: "x" }], 2)).toBe(0);
    expect(segmentForPage([], 2)).toBeNull();
  });
});

describe("columnLetters", () => {
  it("names columns as spreadsheets do", () => {
    expect([1, 26, 27, 52, 53, 702, 703, 16384].map(columnLetters)).toEqual([
      "A",
      "Z",
      "AA",
      "AZ",
      "BA",
      "ZZ",
      "AAA",
      "XFD",
    ]);
  });
});

describe("sectionLabel", () => {
  it("names a book's section by its number and heading", () => {
    const section = { number: 3, title: "The Trial", auxiliary: false, problem: null };
    expect(sectionLabel(section)).toBe("3. The Trial");
    expect(sectionLabel({ ...section, title: null })).toBe("Section 3");
    expect(sectionLabel({ ...section, auxiliary: true })).toBe("3. The Trial (auxiliary)");
    expect(sectionLabel({ ...section, title: null, problem: "missing" })).toBe(
      "Section 3 (can't be read)",
    );
  });
});
