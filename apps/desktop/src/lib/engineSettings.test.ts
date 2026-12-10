import { describe, expect, it } from "vitest";

import type { ConversionDefaults, EngineSettingsSchema, EngineStatus } from "@/api/client";

import { changedFields, engineSettingsFor, resolveSettings } from "./engineSettings";

const choice = (value: string) => ({ value, label: value, hint: `${value} hint` });

/** Like Marker's: High accuracy needs OCR, image files are never offered, a note on Never. */
const SCHEMA: EngineSettingsSchema = {
  profiles: [choice("fast"), choice("high_accuracy")],
  ocr: [choice("auto"), choice("force"), choice("off")],
  images: [choice("files"), choice("placeholder"), choice("off")],
  devices: [choice("auto"), choice("cpu"), choice("cuda")],
  defaults: { profile: "fast", ocr: "auto", images: "placeholder", device: "auto" },
  rules: [
    {
      field: "ocr",
      when: { profile: ["high_accuracy"] },
      allow: ["auto", "force"],
      reason: "needs OCR",
    },
    { field: "images", when: {}, allow: ["placeholder", "off"], reason: "no image files" },
    { field: "images", when: { ocr: ["off"] }, allow: null, reason: "few pictures" },
  ],
};

describe("resolveSettings", () => {
  it("uses the defaults when nothing is stored", () => {
    expect(resolveSettings(SCHEMA, undefined).values).toEqual(SCHEMA.defaults);
  });

  it("disables what the profile rules out, with the reason", () => {
    const { values, fields } = resolveSettings(SCHEMA, {
      profile: "high_accuracy",
      ocr: "off",
      images: "files",
      device: "cpu",
    });
    expect(values).toEqual({
      profile: "high_accuracy",
      ocr: "auto",
      images: "placeholder",
      device: "cpu",
    });
    expect(fields.ocr.choices.find((c) => c.value === "off")?.disabled).toBe("needs OCR");
    expect(fields.ocr.warnings).toEqual(["needs OCR"]);
    expect(fields.ocr.notes).toEqual([]);
    expect(fields.ocr.locked).toBe(false);
    expect(fields.images.choices.map((c) => c.disabled)).toEqual(["no image files", null, null]);
    expect(fields.images.warnings).toEqual(["no image files"]);
    // The note on Never no longer applies once OCR was changed to Automatic.
    expect(fields.images.notes).toEqual([]);
  });

  it("keeps what an earlier choice allows, and adds its notes", () => {
    const { values, fields } = resolveSettings(SCHEMA, { ...SCHEMA.defaults, ocr: "off" });
    expect(values.ocr).toBe("off");
    expect(fields.images.notes).toEqual(["few pictures"]);
  });

  it("locks a field with a single choice left", () => {
    const schema = {
      ...SCHEMA,
      rules: [{ field: "images" as const, when: {}, allow: ["off"], reason: "only off" }],
    };
    const { values, fields } = resolveSettings(schema, SCHEMA.defaults);
    expect(values.images).toBe("off");
    expect(fields.images.locked).toBe(true);
  });

  it("disables devices that were not found, but keeps a stored one", () => {
    const stored = { ...SCHEMA.defaults, device: "cuda" };
    const { values, fields } = resolveSettings(SCHEMA, stored, { devices: ["cpu"] });
    expect(values.device).toBe("cuda");
    expect(fields.device.choices.map((c) => c.disabled === null)).toEqual([true, true, false]);
    expect(fields.device.warnings[0]).toContain("CPU");
    expect(resolveSettings(SCHEMA, stored).fields.device.warnings).toEqual([]);
  });
});

describe("changedFields", () => {
  it("lists the fields that differ", () => {
    expect(changedFields(SCHEMA.defaults, { ...SCHEMA.defaults, ocr: "off" })).toEqual(["ocr"]);
  });
});

describe("engineSettingsFor", () => {
  const conversion = {
    engine: "marker",
    engine_settings: { marker: { ...SCHEMA.defaults, images: "files" } },
  } as unknown as ConversionDefaults;
  const marker = { id: "marker", settings: SCHEMA } as EngineStatus;

  it("makes the stored settings valid for the engine", () => {
    expect(engineSettingsFor(conversion, "marker", marker)?.images).toBe("placeholder");
  });

  it("uses the engine's defaults for an engine without stored settings", () => {
    expect(engineSettingsFor(conversion, "other", { ...marker, id: "other" })).toEqual(
      SCHEMA.defaults,
    );
  });

  it("returns the stored settings when the engine is unknown", () => {
    expect(engineSettingsFor(conversion, "marker", undefined)?.images).toBe("files");
    expect(engineSettingsFor(conversion, "other", undefined)).toBeNull();
  });
});
