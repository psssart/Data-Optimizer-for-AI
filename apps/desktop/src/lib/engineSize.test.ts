import { describe, expect, it } from "vitest";

import { engineSizeLabel } from "./engineSize";

const GB = 1024 ** 3;

describe("engineSizeLabel", () => {
  it("shows the measured size once installed", () => {
    expect(engineSizeLabel({ estimate: 2 * GB, measured: 3 * GB })?.text).toBe("3.0 GB");
  });

  it("estimates before install, with a range when GPU support can be added", () => {
    expect(engineSizeLabel({ estimate: 2 * GB })?.text).toBe("≈ 2.0 GB");
    const range = engineSizeLabel({ estimate: 2 * GB, estimate_gpu: 7 * GB });
    expect(range?.text).toBe("≈ 2.0 GB – 7.0 GB");
    expect(range?.title).toContain("GPU");
  });

  it("shows nothing without a size", () => {
    expect(engineSizeLabel(undefined)).toBeNull();
    expect(engineSizeLabel({})).toBeNull();
  });
});
