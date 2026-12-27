import { describe, expect, it } from "vitest";

import {
  extensionList,
  fileCountText,
  formatNames,
  formatOfPath,
  isDocumentPath,
  sourceViewer,
  pickerFilters,
  withoutExtension,
} from "./formats";
import { FORMATS } from "./testFormats";

describe("source formats", () => {
  it("finds a file's format by extension, in any case", () => {
    expect(formatOfPath("/a/Talk.PPTX", FORMATS)?.id).toBe("pptx");
    expect(formatOfPath("C:\\a\\b.pdf ", FORMATS)?.id).toBe("pdf");
    expect(formatOfPath("/a/Thesis.DOCX", FORMATS)?.unit).toBe("document");
    expect(formatOfPath("/a/old.doc", FORMATS)).toBeNull();
    expect(formatOfPath("/a/.pdf", FORMATS)).toBeNull();
    expect(formatOfPath("/a/notes.txt", FORMATS)).toBeNull();
    expect(isDocumentPath("/a/folder", FORMATS)).toBe(false);
    expect(isDocumentPath("/a/b.pdf", null)).toBe(false);
  });

  it("names the formats for sentences", () => {
    expect(formatNames(FORMATS)).toBe("PDF, PowerPoint, Word, Excel, HTML or EPUB");
    expect(formatNames(FORMATS.slice(0, 1))).toBe("PDF");
    expect(formatNames(FORMATS.slice(0, 2), "and")).toBe("PDF and PowerPoint");
    expect(formatNames(null)).toBe("document");
  });

  it("lists every extension", () => {
    expect(extensionList(FORMATS)).toBe(FORMATS.flatMap((f) => f.extensions).join(", "));
    expect(extensionList(FORMATS.slice(0, 2))).toBe(".pdf, .pptx");
  });

  it("builds a file dialog filter from the list", () => {
    expect(pickerFilters(FORMATS)).toEqual([
      {
        name: "PDF, PowerPoint, Word, Excel, HTML and EPUB",
        extensions: FORMATS.flatMap((f) => f.extensions).flatMap((ext) => [
          ext.slice(1),
          ext.slice(1).toUpperCase(),
        ]),
      },
    ]);
    expect(pickerFilters(null)).toBeUndefined();
  });

  it("drops a source path's extension", () => {
    expect(withoutExtension("Math/Calculus.pdf")).toBe("Math/Calculus");
    expect(withoutExtension("v1.2/Talk.pptx")).toBe("v1.2/Talk");
    expect(withoutExtension("v1.2/README")).toBe("v1.2/README");
  });

  it("counts files by format", () => {
    expect(fileCountText(["a.pdf", "b/c.PDF"], FORMATS)).toBe("2 PDF files");
    expect(fileCountText(["a.pptx"], FORMATS)).toBe("1 PowerPoint file");
    expect(fileCountText(["a.pdf", "b.pptx", "c.pdf", "d.docx"], FORMATS)).toBe(
      "4 files (2 PDF, 1 PowerPoint, 1 Word)",
    );
    expect(fileCountText(["a.xlsx", "b.XLSM"], FORMATS)).toBe("2 Excel files");
    expect(fileCountText([], FORMATS)).toBe("0 files");
    expect(fileCountText(["a.pdf"], null)).toBe("1 file");
  });

  it("draws only previewable formats the app has a viewer for", () => {
    expect(sourceViewer("pdf", FORMATS)).toBe("pdf");
    expect(sourceViewer("docx", FORMATS)).toBe("docx");
    expect(sourceViewer("docx", [{ ...FORMATS[2]!, previewable: false }])).toBeNull();
    expect(sourceViewer("pptx", [{ ...FORMATS[1]!, previewable: true }])).toBeNull();
    expect(sourceViewer("pptx", null)).toBeNull();
    expect(sourceViewer("xlsx", FORMATS)).toBe("xlsx");
    expect(sourceViewer("xlsx", [{ ...FORMATS[3]!, previewable: false }])).toBeNull();
    expect(sourceViewer("html", FORMATS)).toBe("html");
    expect(sourceViewer("epub", FORMATS)).toBe("epub");
    expect(sourceViewer(null, FORMATS)).toBe("pdf");
  });
});
