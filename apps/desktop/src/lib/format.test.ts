import { describe, expect, it } from "vitest";

import {
  baseName,
  formatDuration,
  humanSize,
  isNumbered,
  plural,
  suggestOutputDir,
  unitCount,
  unitTotals,
} from "./format";
import { FORMATS } from "./testFormats";

describe("format helpers", () => {
  it("counts numbered units only", () => {
    expect(unitCount(1, "page")).toBe("1 page");
    expect(unitCount(3, "slide")).toBe("3 slides");
    expect(unitCount(2, "sheet")).toBe("2 sheets");
    expect(unitCount(1, "document")).toBeNull();
    expect([isNumbered("page"), isNumbered("slide"), isNumbered("document")]).toEqual([
      true,
      true,
      false,
    ]);
  });

  it("totals pages, slides and sheets apart", () => {
    expect(unitTotals(3, 12)).toBe("3 pages, 12 slides");
    expect(unitTotals(0, 1)).toBe("1 slide");
    expect(unitTotals(1, 0)).toBe("1 page");
    expect(unitTotals(0, 0)).toBe("0 pages");
    expect(unitTotals(2, 0, 5)).toBe("2 pages, 5 sheets");
    expect(unitTotals(0, 3, 1)).toBe("3 slides, 1 sheet");
    expect(unitTotals(0, 0, 1, 24)).toBe("1 sheet, 24 sections");
  });

  it("formats sizes", () => {
    expect(humanSize(512)).toBe("512 B");
    expect(humanSize(1536)).toBe("1.5 KB");
    expect(humanSize(5 * 1024 ** 3)).toBe("5.0 GB");
  });

  it("pluralizes", () => {
    expect(plural(1, "file")).toBe("1 file");
    expect(plural(0, "file")).toBe("0 files");
  });

  it("suggests a sibling output folder", () => {
    expect(suggestOutputDir("/home/me/University/", FORMATS)).toBe("/home/me/University_MD");
    expect(suggestOutputDir("C:\\Docs\\University", FORMATS)).toBe("C:\\Docs\\University_MD");
    expect(suggestOutputDir("/home/me/Docs/Lecture.PDF", FORMATS)).toBe("/home/me/Docs_MD");
    expect(suggestOutputDir("C:\\Docs\\a.pdf", FORMATS)).toBe("C:\\Docs_MD");
    expect(suggestOutputDir("/home/me/Docs/Talk.pptx", FORMATS)).toBe("/home/me/Docs_MD");
    // A folder with a dot in its name is still a folder.
    expect(suggestOutputDir("/home/me/v1.2", FORMATS)).toBe("/home/me/v1.2_MD");
    expect(suggestOutputDir("  ", FORMATS)).toBe("");
  });

  it("takes base names of POSIX and Windows paths", () => {
    expect(baseName("/a/b/University/")).toBe("University");
    expect(baseName("C:\\Docs\\Uni")).toBe("Uni");
  });

  it("formats durations", () => {
    expect(formatDuration(850)).toBe("850 ms");
    expect(formatDuration(12_340)).toBe("12.3 s");
    expect(formatDuration(245_900)).toBe("4 min 5 s");
    expect(formatDuration(7_380_000)).toBe("2 h 3 min");
  });
});
