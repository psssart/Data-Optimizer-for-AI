import { describe, expect, it } from "vitest";

import { SseParser } from "./sse";

describe("SseParser", () => {
  it("parses named events with ids", () => {
    const parser = new SseParser();
    const messages = parser.push('id: 3\nevent: job_updated\ndata: {"a":1}\n\n');
    expect(messages).toEqual([{ event: "job_updated", data: '{"a":1}', id: "3" }]);
    expect(parser.lastEventId).toBe("3");
  });

  it("handles any chunking, CRLF and multi-line data", () => {
    const text = "event: x\r\ndata: one\r\ndata: two\r\n\r\ndata: three\n\n";
    const parser = new SseParser();
    const messages = [...text].flatMap((char) => parser.push(char));
    expect(messages).toEqual([
      { event: "x", data: "one\ntwo", id: null },
      { event: "message", data: "three", id: null },
    ]);
  });

  it("ignores comments and messages without data", () => {
    const parser = new SseParser();
    expect(parser.push(": ping\n\nevent: empty\n\n")).toEqual([]);
    expect(parser.push("data:no-space\n\n")).toEqual([
      { event: "message", data: "no-space", id: null },
    ]);
  });

  it("keeps the last id for later messages", () => {
    const parser = new SseParser();
    parser.push("id: 7\ndata: a\n\n");
    expect(parser.push("data: b\n\n")).toEqual([{ event: "message", data: "b", id: "7" }]);
  });

  it("waits for the rest of an incomplete message", () => {
    const parser = new SseParser();
    expect(parser.push("data: part")).toEqual([]);
    expect(parser.push("ial\n")).toEqual([]);
    expect(parser.push("\n")).toEqual([{ event: "message", data: "partial", id: null }]);
  });
});
