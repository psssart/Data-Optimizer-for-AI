import { describe, expect, it } from "vitest";

import { describeError } from "./client";

describe("describeError", () => {
  it("reads the API error envelope", () => {
    expect(describeError({ error: { code: "invalid_directories", message: "Nope" } })).toBe("Nope");
  });

  it("summarizes validation errors", () => {
    const body = { detail: [{ loc: ["body", "input"], msg: "Field required" }] };
    expect(describeError(body)).toBe("input: Field required");
  });

  it("explains network failures", () => {
    expect(describeError(new TypeError("Failed to fetch"))).toMatch(/Cannot reach the backend/);
  });
});
