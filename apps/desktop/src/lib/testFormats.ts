import type { FormatInfo } from "@/api/client";

/** `GET /formats` as the backend answers it, for tests. */
export const FORMATS: FormatInfo[] = [
  {
    id: "pdf",
    name: "PDF",
    extensions: [".pdf"],
    media_type: "application/pdf",
    unit: "page",
    previewable: true,
  },
  {
    id: "pptx",
    name: "PowerPoint",
    extensions: [".pptx"],
    media_type: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    unit: "slide",
    previewable: false,
  },
  {
    id: "docx",
    name: "Word",
    extensions: [".docx"],
    media_type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    unit: "document",
    previewable: true,
  },
  {
    id: "xlsx",
    name: "Excel",
    extensions: [".xlsx", ".xlsm"],
    media_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    unit: "sheet",
    previewable: true,
  },
  {
    id: "html",
    name: "HTML",
    extensions: [".html", ".htm", ".xhtml"],
    media_type: "text/html",
    unit: "document",
    previewable: true,
  },
  {
    id: "epub",
    name: "EPUB",
    extensions: [".epub"],
    media_type: "application/epub+zip",
    unit: "section",
    previewable: false,
  },
];
