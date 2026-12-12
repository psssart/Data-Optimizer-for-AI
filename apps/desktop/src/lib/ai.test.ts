import { describe, expect, it } from "vitest";

import type { AIRun } from "@/api/client";

import {
  configOf,
  defaultAIPath,
  draftErrors,
  editPrompt,
  emptyDraft,
  isLoopbackUrl,
  MAX_PROMPT_CHARS,
  runPercent,
  usageText,
} from "./ai";

const run = (done: number, total: number | null): AIRun => ({
  id: "r",
  output: "/out",
  file: "a.pdf",
  task: "compress",
  provider: "p",
  state: "running",
  done,
  total,
  created_at: "2026-01-01T00:00:00Z",
  counts: {},
});

describe("ai", () => {
  it("recognizes servers on this machine", () => {
    expect(isLoopbackUrl("http://127.0.0.1:11434/v1")).toBe(true);
    expect(isLoopbackUrl("http://localhost:8080/v1")).toBe(true);
    expect(isLoopbackUrl("http://[::1]:8080/v1")).toBe(true);
    expect(isLoopbackUrl("https://api.example.com/v1")).toBe(false);
    expect(isLoopbackUrl("http://10.0.0.5/v1")).toBe(false);
    expect(isLoopbackUrl("not a url")).toBe(false);
  });

  it("validates a provider like the backend", () => {
    const ok = { ...emptyDraft(), id: "ollama", model: "llama3.1" };
    expect(draftErrors(ok, [])).toEqual({});
    expect(draftErrors(ok, ["ollama"]).id).toBeDefined();
    expect(draftErrors({ ...ok, id: "Ollama" }, []).id).toBeDefined();
    expect(draftErrors({ ...ok, base_url: "ftp://x" }, []).base_url).toBeDefined();
    expect(draftErrors({ ...ok, base_url: "http://u:p@host/v1" }, []).base_url).toMatch(/creden/);
    expect(draftErrors({ ...ok, model: " " }, []).model).toBeDefined();
    expect(draftErrors({ ...ok, api_key_env: "MY-KEY" }, []).api_key_env).toBeDefined();
    expect(draftErrors({ ...ok, timeout_s: "0" }, []).timeout_s).toBeDefined();
    expect(draftErrors({ ...ok, max_output_tokens: "8.5" }, []).max_output_tokens).toBeDefined();
  });

  it("stores a draft without blanks or trailing slashes", () => {
    const config = configOf({
      ...emptyDraft(),
      id: "lm",
      base_url: "http://127.0.0.1:1234/v1/",
      model: " qwen ",
      api_key_env: " ",
    });
    expect(config).toMatchObject({
      base_url: "http://127.0.0.1:1234/v1",
      model: "qwen",
      api_key_env: null,
      timeout_s: 180,
      max_output_tokens: 2048,
    });
  });

  it("reports progress and usage", () => {
    expect(runPercent(run(0, null))).toBeNull();
    expect(runPercent(run(0, 0))).toBe(100);
    expect(runPercent(run(1, 3))).toBe(33);
    expect(usageText({})).toBeNull();
    expect(usageText({ prompt_tokens: 1200, completion_tokens: 300 })).toBe("1,200 in, 300 out");
    expect(usageText({ prompt_tokens: 5 })).toBe("5 in, ? out");
  });

  it("suggests a path next to the converted file", () => {
    expect(defaultAIPath("/out/", "Math/Calculus.pdf", "compress")).toBe(
      "/out/Math/Calculus.compress.md",
    );
    expect(defaultAIPath("C:\\out", "Math/Calc.PDF", "compress")).toBe(
      "C:\\out\\Math\\Calc.compress.md",
    );
    expect(defaultAIPath("/out", "Lecture1.pdf", "compress", "marker")).toBe(
      "/out/Lecture1 (marker).compress.md",
    );
    expect(defaultAIPath("/out", "Talks/Q3.pptx", "compress")).toBe("/out/Talks/Q3.compress.md");
  });
});

describe("editPrompt", () => {
  const base = { other: "Other prompt." };

  it("saves edited text as the task's custom prompt", () => {
    expect(editPrompt(base, "compress", "Default.", "Mine.")).toEqual({
      prompts: { other: "Other prompt.", compress: "Mine." },
    });
  });

  it("removes the custom prompt when the text equals the default", () => {
    expect(editPrompt({ ...base, compress: "Mine." }, "compress", "Default.", "Default.")).toEqual({
      prompts: base,
    });
  });

  it("refuses empty and too long text", () => {
    expect(editPrompt(base, "compress", "Default.", "  \n")).toHaveProperty("problem");
    const long = "x".repeat(MAX_PROMPT_CHARS + 1);
    expect(editPrompt(base, "compress", "Default.", long)).toHaveProperty("problem");
  });
});
