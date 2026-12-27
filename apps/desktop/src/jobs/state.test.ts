import { describe, expect, it } from "vitest";

import type { Job, JobStatus } from "@/api/client";

import { applyEvent, applyList, initialJobsState, processedFiles, skipText } from "./state";

function job(id: string, status: JobStatus = "queued"): Job {
  return {
    id,
    status,
    created_at: "2026-01-01T00:00:00Z",
    input_root: "/in",
    output_root: "/out",
    cancel_requested: false,
    options: {
      engine: "fake",
      fallback_engines: [],
      fallback_convert: {},
      existing_output: "skip",
      optimization: "none",
      tokenizer: "approx",
      min_chars_per_page: 20,
      convert: {
        profile: "balanced",
        ocr: "auto",
        images: "files",
        device: "auto",
        languages: [],
        engine_options: {},
      },
    },
    summary: {
      total: 2,
      converted: 0,
      skipped: 0,
      failed: 0,
      cancelled: 0,
      fallbacks: 0,
      pages: 0,
      slides: 0,
      sheets: 0,
      sections: 0,
    },
  };
}

describe("applyList", () => {
  it("shows listed jobs until the first snapshot, then is ignored", () => {
    const listed = applyList(initialJobsState, [job("a")]);
    expect(listed.jobs.map((j) => j.id)).toEqual(["a"]);
    expect(listed.seq).toBe(-1);
    const snapshot = applyEvent(listed, { type: "snapshot", seq: 0, jobs: [job("b")] });
    expect(applyList(snapshot, [job("c")]).jobs.map((j) => j.id)).toEqual(["b"]);
  });
});

describe("applyEvent", () => {
  it("replaces everything on a snapshot", () => {
    const before = { jobs: [job("old")], seq: 40, historyVersion: 2 };
    const after = applyEvent(before, { type: "snapshot", seq: 3, jobs: [job("a")] });
    expect(after.jobs.map((j) => j.id)).toEqual(["a"]);
    expect(after.seq).toBe(3);
    expect(after.historyVersion).toBe(3);
  });

  it("adds new jobs first and updates known ones in place", () => {
    let state = applyEvent(initialJobsState, { type: "snapshot", seq: 0, jobs: [job("a")] });
    state = applyEvent(state, { type: "job_updated", seq: 1, job: job("b") });
    state = applyEvent(state, { type: "job_updated", seq: 2, job: job("a", "running") });
    expect(state.jobs.map((j) => `${j.id}:${j.status}`)).toEqual(["b:queued", "a:running"]);
  });

  it("counts history changes when jobs finish or are removed", () => {
    let state = applyEvent(initialJobsState, { type: "snapshot", seq: 0, jobs: [job("a")] });
    const version = state.historyVersion;
    state = applyEvent(state, { type: "job_updated", seq: 1, job: job("a", "running") });
    expect(state.historyVersion).toBe(version);
    state = applyEvent(state, { type: "job_updated", seq: 2, job: job("a", "completed") });
    expect(state.historyVersion).toBe(version + 1);
    state = applyEvent(state, { type: "job_removed", seq: 3, job_id: "a" });
    expect(state.jobs).toEqual([]);
    expect(state.historyVersion).toBe(version + 2);
  });

  it("ignores stale events", () => {
    const state = applyEvent(initialJobsState, { type: "snapshot", seq: 5, jobs: [job("a")] });
    expect(applyEvent(state, { type: "job_removed", seq: 5, job_id: "a" })).toBe(state);
  });

  it("counts processed files", () => {
    const j = job("a");
    j.summary = { ...j.summary, converted: 3, failed: 1, skipped: 2, cancelled: 1 };
    expect(processedFiles(j)).toBe(7);
  });
});

describe("skipText", () => {
  it("explains known reasons and passes others through", () => {
    expect(skipText("output_exists")).toContain("Overwrite");
    expect(skipText("variant_name_taken")).toContain("another source file");
    expect(skipText("something new")).toBe("something new");
  });
});
