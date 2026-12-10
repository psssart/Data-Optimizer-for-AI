import type {
  ConversionDefaults,
  EngineConversionSettings,
  EngineSettingsSchema,
  EngineStatus,
  SettingChoice,
  SettingField,
} from "@/api/client";

/**
 * An engine's conversion settings, evaluated against its schema from the backend. Mirrors
 * `normalize` in `dataopt/core/engines/conversion_settings.py`: fields in this order, a rule
 * applies when the fields it names have one of its values, and limits a field's choices or
 * adds a note. A value that is no longer allowed becomes the default, or the first allowed
 * choice.
 */
export const SETTING_FIELDS: readonly SettingField[] = ["profile", "ocr", "images", "device"];

export type ResolvedChoice = SettingChoice & {
  /** Why the choice cannot be picked now; `null` when it can. */
  disabled: string | null;
};

export type ResolvedField = {
  value: string;
  choices: ResolvedChoice[];
  /** Why choices are greyed out, or the value cannot be used now: shown as warnings. */
  warnings: string[];
  /** Notes of the rules that apply to the field without limiting it. */
  notes: string[];
  /** Fewer than two choices can be picked: the control is shown disabled. */
  locked: boolean;
};

export type ResolvedSettings = {
  values: EngineConversionSettings;
  fields: Record<SettingField, ResolvedField>;
};

const CHOICES: Record<SettingField, keyof EngineSettingsSchema> = {
  profile: "profiles",
  ocr: "ocr",
  images: "images",
  device: "devices",
};

export function resolveSettings(
  schema: EngineSettingsSchema,
  stored: Partial<EngineConversionSettings> | null | undefined,
  { devices }: { devices?: readonly string[] | null } = {},
): ResolvedSettings {
  const values: Record<string, string> = { ...schema.defaults, ...(stored ?? {}) };
  const defaults: Record<string, string> = { ...schema.defaults };
  const fields = {} as Record<SettingField, ResolvedField>;
  for (const field of SETTING_FIELDS) {
    const disabled = new Map<string, string>();
    const warnings: string[] = [];
    const notes: string[] = [];
    for (const rule of schema.rules ?? []) {
      if (rule.field !== field) continue;
      const applies = Object.entries(rule.when ?? {}).every(([name, accepted]) =>
        accepted.includes(values[name] ?? ""),
      );
      if (!applies) continue;
      if (rule.allow == null) {
        notes.push(rule.reason);
        continue;
      }
      warnings.push(rule.reason);
      for (const choice of schema[CHOICES[field]] as SettingChoice[]) {
        if (!rule.allow.includes(choice.value) && !disabled.has(choice.value)) {
          disabled.set(choice.value, rule.reason);
        }
      }
    }
    const allowed = (schema[CHOICES[field]] as SettingChoice[])
      .map((c) => c.value)
      .filter((v) => !disabled.has(v));
    const current = values[field] ?? "";
    if (!allowed.includes(current)) {
      const fallback = defaults[field] ?? "";
      values[field] = allowed.includes(fallback) ? fallback : (allowed[0] ?? current);
    }
    // A device the engine did not find can't be picked, but a stored one is kept: the GPU
    // may be back next time, and the engine falls back to the CPU with a warning meanwhile.
    if (field === "device" && devices) {
      for (const choice of schema.devices) {
        if (choice.value !== "auto" && !devices.includes(choice.value)) {
          disabled.set(choice.value, "Not found on this computer.");
        }
      }
      if (disabled.has(values.device ?? "")) {
        warnings.push("This device was not found now; the engine will use the CPU.");
      }
    }
    const choices = (schema[CHOICES[field]] as SettingChoice[]).map((choice) => ({
      ...choice,
      disabled: disabled.get(choice.value) ?? null,
    }));
    fields[field] = {
      value: values[field] ?? "",
      choices,
      warnings,
      notes,
      locked: choices.filter((c) => c.disabled === null).length < 2,
    };
  }
  return { values: values as EngineConversionSettings, fields };
}

/** The fields whose value differs between two settings. */
export function changedFields(
  before: EngineConversionSettings,
  after: EngineConversionSettings,
): SettingField[] {
  return SETTING_FIELDS.filter((field) => before[field] !== after[field]);
}

/**
 * An engine's settings as a job uses them: the stored ones, made valid for its schema.
 * Without a schema (the engine list is not loaded), the stored ones as they are; the
 * backend normalizes stored settings, so those are valid too.
 */
export function engineSettingsFor(
  conversion: ConversionDefaults,
  engineId: string,
  engine: EngineStatus | undefined,
): EngineConversionSettings | null {
  const stored = conversion.engine_settings?.[engineId];
  if (engine) return resolveSettings(engine.settings, stored).values;
  return stored ?? null;
}
