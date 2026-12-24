import {
  AlertTriangle,
  Ban,
  ChevronRight,
  CircleArrowUp,
  Download,
  Info,
  Loader2,
  RefreshCw,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  call,
  type ApiClient,
  type Capabilities,
  type ConversionDefaults,
  type ConversionProfile,
  type EngineInstallRun,
  type EngineRemoval,
  type EngineRemoved,
  type EngineConversionSettings,
  type EngineStatus,
  type OptimizationMode,
  type SettingField,
  type Settings,
} from "@/api/client";
import { useEngines } from "@/api/useEngines";
import { useSettingsAutosave } from "@/api/useSettingsAutosave";
import { useBackend } from "@/backend/BackendContext";
import { SaveStatus } from "@/components/SaveStatus";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import {
  changedFields,
  resolveSettings,
  SETTING_FIELDS,
  type ResolvedField,
  type ResolvedSettings,
} from "@/lib/engineSettings";
import { engineSizeLabel } from "@/lib/engineSize";
import { humanSize } from "@/lib/format";
import { cn } from "@/lib/utils";

/** Profile names, for jobs and results: what each one does depends on the engine. */
export const PROFILE_LABELS: Record<ConversionProfile, string> = {
  fast: "Fast",
  balanced: "Balanced",
  high_accuracy: "High accuracy",
  mathematics: "Mathematics",
};

export const OPTIMIZATION_MODES: Record<OptimizationMode, { label: string; hint: string }> = {
  none: { label: "None", hint: "Export the engine's Markdown as converted." },
  lossless: {
    label: "Lossless formatting",
    hint:
      "Whitespace, line endings, heading markers and table padding only; code and " +
      "mathematics untouched. " +
      "Every result is verified and every change recorded; the raw output is always kept.",
  },
  rules: {
    label: "Rule-based",
    hint:
      "Lossless formatting, plus page headers and footers removed where the PDF confirms " +
      "them and skipped heading levels closed. Duplicates and unconfirmed headers are " +
      "flagged, not removed. Verified and recorded; the raw output is always kept.",
  },
};

const STATES: Record<EngineStatus["state"], { label: string; className: string }> = {
  available: { label: "available", className: "bg-emerald-600 text-white" },
  unavailable: { label: "unavailable", className: "bg-amber-500 text-white" },
  not_installed: { label: "not installed", className: "bg-muted text-muted-foreground" },
  outdated: { label: "outdated", className: "bg-amber-500 text-white" },
  broken: { label: "broken", className: "bg-destructive text-white" },
  unchecked: { label: "checking…", className: "bg-muted text-muted-foreground" },
};

/** Shown with a "recommended" badge: a good default for most PDFs. */
const RECOMMENDED_ENGINE = "docling";

/** Engines listed most accurate first; any other engine follows in the backend's order. */
const ENGINE_ORDER = ["mineru", "docling", "marker"];

function byAccuracy(engines: EngineStatus[] | null): EngineStatus[] | null {
  if (!engines) return engines;
  const rank = (id: string) => {
    const index = ENGINE_ORDER.indexOf(id);
    return index === -1 ? ENGINE_ORDER.length : index;
  };
  return [...engines].sort((a, b) => rank(a.id) - rank(b.id));
}

export function ConversionScreen() {
  const { client } = useBackend();
  const loaded = useEngines(client);
  const sorted = useMemo(() => byAccuracy(loaded.engines), [loaded.engines]);
  const engines = { ...loaded, engines: sorted };
  const installs = useInstalls(client, engines.reload);
  const [removed, setRemoved] = useState<EngineRemoved | null>(null);
  return (
    <div className="flex max-w-3xl flex-col gap-4">
      <ScreenHeader title="Conversion Settings" />
      {!client && <p className="text-sm text-muted-foreground">Waiting for the backend…</p>}
      {client && (
        <DefaultsForm
          client={client}
          engines={engines.engines}
          installRuns={installs.runs}
          removed={removed}
        />
      )}
      {client && (
        <EnginesCard {...engines} client={client} installs={installs} onRemoved={setRemoved} />
      )}
    </div>
  );
}

function DefaultsForm({
  client,
  engines,
  installRuns,
  removed,
}: {
  client: ApiClient;
  engines: EngineStatus[] | null;
  installRuns: ReadonlyMap<string, EngineInstallRun>;
  removed: EngineRemoved | null;
}) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { status, schedule } = useSettingsAutosave(client, setSettings);

  useEffect(() => {
    call(client.GET("/api/v1/settings")).then(setSettings, (exc: Error) => setError(exc.message));
  }, [client]);

  // The backend makes the first usable engine the default after its install. Show that
  // here without dropping the user's unsaved changes to the other fields.
  const adopted = useRef<ReadonlySet<string>>(new Set());
  useEffect(() => {
    for (const run of installRuns.values()) {
      const key = `${run.engine_id} ${run.started_at}`;
      if (!run.selected_as_default || adopted.current.has(key)) continue;
      adopted.current = new Set([...adopted.current, key]);
      setSettings(
        (current) =>
          current && {
            ...current,
            conversion: {
              ...current.conversion,
              engine: run.engine_id,
              fallback_engines: (current.conversion.fallback_engines ?? []).filter(
                (id) => id !== run.engine_id,
              ),
            },
          },
      );
    }
  }, [installRuns]);

  // Likewise after an engine is deleted: the backend dropped it from the fallbacks and, if it
  // was the default, chose another one.
  useEffect(() => {
    if (!removed) return;
    setSettings((current) => {
      if (!current) return current;
      const conversion = current.conversion;
      return {
        ...current,
        conversion: {
          ...conversion,
          engine:
            conversion.engine === removed.engine_id ? removed.default_engine : conversion.engine,
          fallback_engines: (conversion.fallback_engines ?? []).filter(
            (id) => id !== removed.engine_id && id !== removed.default_engine,
          ),
        },
      };
    });
  }, [removed]);

  if (error && !settings) {
    return (
      <Alert variant="destructive">
        <AlertTriangle />
        <AlertTitle>Cannot load settings</AlertTitle>
        <AlertDescription>{error}</AlertDescription>
      </Alert>
    );
  }
  if (!settings) return <Loader2 className="animate-spin text-muted-foreground" />;

  const defaults = settings.conversion;
  const update = (change: Partial<ConversionDefaults>) => {
    const next = { ...settings, conversion: { ...defaults, ...change } };
    setSettings(next);
    schedule(next);
  };
  const selected = engines?.find((e) => e.id === defaults.engine);
  const fallbackChoices = (engines ?? []).filter((e) => e.id !== defaults.engine);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Defaults</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-5">
        <Field label="Engine" htmlFor="engine">
          <Select
            value={defaults.engine ?? ""}
            onValueChange={(engine) =>
              update({
                engine,
                fallback_engines: (defaults.fallback_engines ?? []).filter((id) => id !== engine),
              })
            }
          >
            <SelectTrigger id="engine" className="w-72">
              <SelectValue placeholder={engines ? "Choose an engine" : "Loading engines…"} />
            </SelectTrigger>
            <SelectContent>
              {(engines ?? []).map((engine) => (
                <SelectItem key={engine.id} value={engine.id}>
                  {engine.name}
                  {engine.state !== "available" && (
                    <span className="text-muted-foreground"> ({STATES[engine.state].label})</span>
                  )}
                </SelectItem>
              ))}
              {defaults.engine && engines && !selected && (
                <SelectItem value={defaults.engine}>{defaults.engine} (unknown)</SelectItem>
              )}
            </SelectContent>
          </Select>
          {selected && selected.state !== "available" && selected.state !== "unchecked" && (
            <p className="text-xs text-amber-600 dark:text-amber-400">
              This engine is {STATES[selected.state].label}; jobs will fail until it is usable.
            </p>
          )}
        </Field>

        {fallbackChoices.length > 0 && (
          <details className="group grid gap-2">
            <summary className="flex w-fit cursor-pointer list-none items-center gap-1 text-sm font-medium [&::-webkit-details-marker]:hidden">
              <ChevronRight className="size-4 text-muted-foreground transition-transform group-open:rotate-90" />
              Fallback engines
              {(defaults.fallback_engines ?? []).length > 0 && (
                <span className="font-normal text-muted-foreground">
                  : {(defaults.fallback_engines ?? []).join(", ")}
                </span>
              )}
            </summary>
            <p className="mt-2 text-xs text-muted-foreground">
              Tried in order when the engine fails on a file.
            </p>
            <div className="mt-2 flex flex-wrap gap-4">
              {fallbackChoices.map((engine) => {
                const checked = (defaults.fallback_engines ?? []).includes(engine.id);
                return (
                  <label key={engine.id} className="flex cursor-pointer items-center gap-2 text-sm">
                    <Checkbox
                      checked={checked}
                      onCheckedChange={(value) => {
                        const current = defaults.fallback_engines ?? [];
                        update({
                          fallback_engines:
                            value === true
                              ? [...current, engine.id]
                              : current.filter((id) => id !== engine.id),
                        });
                      }}
                    />
                    {engine.name}
                  </label>
                );
              })}
            </div>
          </details>
        )}

        <Field
          label="Optimization"
          htmlFor="optimization"
          hint={OPTIMIZATION_MODES[defaults.optimization].hint}
        >
          <Select
            value={defaults.optimization}
            onValueChange={(optimization) =>
              update({ optimization: optimization as OptimizationMode })
            }
          >
            <SelectTrigger id="optimization" className="w-72">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {Object.entries(OPTIMIZATION_MODES).map(([id, mode]) => (
                <SelectItem key={id} value={id}>
                  {mode.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        <div className="flex items-center justify-between gap-4">
          <div>
            <Label htmlFor="overwrite" className="cursor-pointer">
              Overwrite existing Markdown
            </Label>
            <p className="text-xs text-muted-foreground">
              Off: files whose output already exists are skipped and reported.
            </p>
          </div>
          <Switch
            id="overwrite"
            checked={defaults.overwrite}
            onCheckedChange={(overwrite) => update({ overwrite })}
          />
        </div>

        <EngineSettings
          engines={engines}
          conversion={defaults}
          onChange={(engineId, values) =>
            update({ engine_settings: { ...defaults.engine_settings, [engineId]: values } })
          }
        />

        {error && <p className="text-sm text-destructive">{error}</p>}
        <SaveStatus status={status} />
      </CardContent>
    </Card>
  );
}

const FIELD_LABELS: Record<SettingField, string> = {
  profile: "Profile",
  ocr: "OCR (extract text from images)",
  images: "Images",
  device: "Device",
};

/** Fields another choice just changed, shown for a moment so the change is not missed. */
type Adjusted = { engineId: string; fields: SettingField[]; cause: string };

/**
 * Profile, OCR, images and device for each engine, stored per engine. The choices and their
 * hints come from the engine's schema; a choice the engine cannot honour with the current
 * profile is greyed out, with the reason under the field.
 */
function EngineSettings({
  engines,
  conversion,
  onChange,
}: {
  engines: EngineStatus[] | null;
  conversion: ConversionDefaults;
  onChange: (engineId: string, values: EngineConversionSettings) => void;
}) {
  // Only installed engines: the others have nothing to convert with yet.
  const list = useMemo(() => (engines ?? []).filter((e) => e.state !== "not_installed"), [engines]);
  const [tab, setTab] = useState<string | null>(null);
  const engine =
    list.find((e) => e.id === tab) ?? list.find((e) => e.id === conversion.engine) ?? list[0];
  const stored = engine ? conversion.engine_settings?.[engine.id] : undefined;
  const devices = engine?.info?.devices;
  const resolved = useMemo(
    () => engine && resolveSettings(engine.settings, stored, { devices }),
    [engine, stored, devices],
  );
  const [adjusted, setAdjusted] = useState<Adjusted | null>(null);
  useEffect(() => {
    if (!adjusted) return;
    const timer = setTimeout(() => setAdjusted(null), 4000);
    return () => clearTimeout(timer);
  }, [adjusted]);

  if (!engine || !resolved) {
    return (
      <Section title="Engine settings">
        <p className="text-sm text-muted-foreground">
          {engines ? "Install an engine below to set it up here." : "Loading engines…"}
        </p>
      </Section>
    );
  }

  const fallbacks = conversion.fallback_engines ?? [];
  const role = (id: string) =>
    id === conversion.engine ? "default" : fallbacks.includes(id) ? "fallback" : null;

  const change = (field: SettingField, value: string) => {
    const before = resolved.values;
    const after = resolveSettings(
      engine.settings,
      { ...before, [field]: value },
      { devices },
    ).values;
    const others = changedFields(before, after).filter((f) => f !== field);
    const label = resolved.fields[field].choices.find((c) => c.value === value)?.label ?? value;
    setAdjusted(others.length ? { engineId: engine.id, fields: others, cause: label } : null);
    onChange(engine.id, after);
  };
  const defaults = resolveSettings(engine.settings, null, { devices }).values;
  const isDefault = changedFields(resolved.values, defaults).length === 0;

  const moveTab = (event: React.KeyboardEvent, index: number) => {
    const step = event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    event.preventDefault();
    const next = list[(index + step + list.length) % list.length];
    if (!next) return;
    setTab(next.id);
    document.getElementById(`engine-tab-${next.id}`)?.focus();
  };

  return (
    <Section title="Engine settings">
      <p className="-mt-1 text-xs text-muted-foreground">
        Each engine keeps its own settings. A fallback engine uses its own when it takes over a
        file.
      </p>
      <div
        role="tablist"
        aria-label="Engine"
        className="flex w-fit flex-wrap gap-1 rounded-lg bg-muted p-1"
      >
        {list.map((e, index) => {
          const active = e.id === engine.id;
          const marker = role(e.id);
          return (
            <button
              key={e.id}
              id={`engine-tab-${e.id}`}
              type="button"
              role="tab"
              aria-selected={active}
              aria-controls="engine-settings-panel"
              tabIndex={active ? 0 : -1}
              onClick={() => setTab(e.id)}
              onKeyDown={(event) => moveTab(event, index)}
              className={cn(
                "flex items-center gap-1.5 rounded-md px-3 py-1 text-sm transition-colors",
                "focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
                active
                  ? "bg-background font-medium text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {e.name}
              {marker && (
                <span
                  className={cn(
                    "rounded px-1 text-[10px] uppercase tracking-wide",
                    marker === "default"
                      ? "bg-primary/10 text-primary"
                      : "bg-muted-foreground/10 text-muted-foreground",
                  )}
                >
                  {marker}
                </span>
              )}
            </button>
          );
        })}
      </div>

      <div
        id="engine-settings-panel"
        role="tabpanel"
        aria-labelledby={`engine-tab-${engine.id}`}
        className="grid gap-5"
      >
        {SETTING_FIELDS.map((field) => (
          <SettingSelect
            key={`${engine.id}-${field}`}
            id={`${engine.id}-${field}`}
            field={field}
            resolved={resolved}
            adjustedBy={
              adjusted?.engineId === engine.id && adjusted.fields.includes(field)
                ? adjusted.cause
                : null
            }
            onChange={(value) => change(field, value)}
          />
        ))}
        <Button
          variant="ghost"
          size="sm"
          className="w-fit"
          disabled={isDefault}
          onClick={() => {
            setAdjusted(null);
            onChange(engine.id, defaults);
          }}
        >
          <RotateCcw />
          Reset {engine.name} to defaults
        </Button>
      </div>
    </Section>
  );
}

function SettingSelect({
  id,
  field,
  resolved,
  adjustedBy,
  onChange,
}: {
  id: string;
  field: SettingField;
  resolved: ResolvedSettings;
  adjustedBy: string | null;
  onChange: (value: string) => void;
}) {
  const state: ResolvedField = resolved.fields[field];
  const selected = state.choices.find((c) => c.value === state.value);
  const hint =
    selected?.hint || (field === "device" ? "Automatic uses a GPU when the engine finds one." : "");
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{FIELD_LABELS[field]}</Label>
      <Select value={state.value} onValueChange={onChange} disabled={state.locked}>
        <SelectTrigger
          id={id}
          className={cn(
            "w-72 transition-shadow duration-500",
            adjustedBy && "ring-2 ring-amber-400/70",
          )}
        >
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {state.choices.map((choice) => (
            <SelectItem key={choice.value} value={choice.value} disabled={!!choice.disabled}>
              {choice.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {adjustedBy && (
        <p className="text-xs text-amber-600 dark:text-amber-400">
          Changed to {selected?.label ?? state.value} for {adjustedBy}.
        </p>
      )}
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      {state.warnings.map((warning) => (
        <p
          key={warning}
          className="flex w-fit items-start gap-1.5 rounded-md border border-amber-300/70 bg-amber-50 px-2 py-1 text-xs text-amber-800 dark:border-amber-400/30 dark:bg-amber-400/10 dark:text-amber-300"
        >
          <AlertTriangle className="mt-px size-3.5 shrink-0" />
          {warning}
        </p>
      ))}
      {state.notes.map((note) => (
        <p key={note} className="flex items-start gap-1.5 text-xs text-muted-foreground">
          <Info className="mt-px size-3.5 shrink-0" />
          {note}
        </p>
      ))}
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="grid gap-4 border-t pt-5">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}

function Field(props: {
  label: string;
  htmlFor?: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={props.htmlFor}>{props.label}</Label>
      {props.children}
      {props.hint && <p className="text-xs text-muted-foreground">{props.hint}</p>}
    </div>
  );
}

/**
 * What each engine suits and where it is weak, in a line each. From the projects' published
 * benchmarks, independent comparisons and our own tests: compare them on your documents.
 */
const SUMMARIES: Record<string, { summary: React.ReactNode; weak?: string }> = {
  docling: {
    summary: (
      <>
        The{" "}
        <strong className="font-medium text-foreground/80">
          best balance of speed and accuracy
        </strong>
        . Faithful document structure and tables, on CPU too. Good default for reports, manuals and
        office-style PDFs.
      </>
    ),
    weak:
      "Fast and Balanced do not recognize formulas; long derivations and very small print " +
      "can be misread; weaker on scanned papers; OCR is slow on CPU.",
  },
  mineru: {
    summary: (
      <>
        <strong className="font-medium text-foreground/80">Most accurate</strong>, built for
        scientific papers and textbooks: formulas as LaTeX, multi-column layouts, scans. Fastest
        with an NVIDIA GPU.
      </>
    ),
    weak:
      "The slowest, especially without a GPU, and needs the most memory; very long PDFs " +
      "can run out of it. Merged table cells and tables split across pages can lose values.",
  },
  marker: {
    summary: (
      <>
        <strong className="font-medium text-foreground/80">Fastest</strong>, with clean, readable
        Markdown from books and articles, formulas and tables. Model weights are free for research,
        personal and small-business use only.
      </>
    ),
    weak: "Does not export images; nested tables and merged cells can come out wrong; weaker on scans.",
  },
  fake: { summary: "Writes placeholder Markdown, for testing the app." },
};

/**
 * The kinds of content an engine handles, as tags on its card, from its declared
 * capabilities. Only what it supports is shown; bounding boxes and page numbers are internal.
 */
const CAPABILITY_TAGS: { key: keyof Capabilities; label: string; title: string }[] = [
  { key: "formulas", label: "Formulas", title: "Recognizes formulas and writes them as LaTeX" },
  { key: "tables", label: "Tables", title: "Recognizes table structure" },
  {
    key: "images",
    label: "Images",
    title: "Saves pictures as image files and links them from the Markdown",
  },
  { key: "ocr", label: "Scans (OCR)", title: "Reads pages without a text layer" },
  { key: "layout", label: "Multi-column", title: "Detects multi-column layout and reading order" },
  { key: "gpu", label: "GPU", title: "Can run on a GPU" },
];

function EnginesCard({
  engines,
  error,
  loading,
  reload,
  client,
  installs,
  onRemoved,
}: {
  engines: EngineStatus[] | null;
  error: string | null;
  loading: boolean;
  reload: () => Promise<void>;
  client: ApiClient;
  installs: ReturnType<typeof useInstalls>;
  onRemoved: (removed: EngineRemoved) => void;
}) {
  const [deleting, setDeleting] = useState<EngineStatus | null>(null);
  const outdated = (engines ?? []).filter(
    (engine) => engine.state === "outdated" && installs.runs.get(engine.id)?.state !== "running",
  );
  return (
    <Card>
      <CardHeader className="flex items-center justify-between gap-4">
        <CardTitle className="text-base">Engines</CardTitle>
        <div className="flex items-center gap-1">
          {outdated.length > 0 && (
            <Button
              variant="ghost"
              size="icon"
              className="text-amber-600 hover:text-amber-700 dark:text-amber-400 dark:hover:text-amber-300"
              onClick={() => outdated.forEach((engine) => installs.update(engine.id))}
              title={`Update all outdated engines: ${outdated.map((engine) => engine.name).join(", ")} (the models are kept)`}
              aria-label="Update all outdated engines"
            >
              <CircleArrowUp />
            </Button>
          )}
          <Button
            variant="ghost"
            size="icon"
            onClick={reload}
            disabled={loading}
            title="Check again"
            aria-label="Check engines again"
          >
            <RefreshCw className={loading ? "animate-spin" : undefined} />
          </Button>
        </div>
      </CardHeader>
      <CardContent className="grid gap-3">
        {error && <p className="text-sm text-destructive">{error}</p>}
        {installs.error && <p className="text-sm text-destructive">{installs.error}</p>}
        {!engines && !error && <Loader2 className="animate-spin text-muted-foreground" />}
        {engines?.map((engine) => (
          <EngineRow
            key={engine.id}
            engine={engine}
            run={installs.runs.get(engine.id)}
            onInstall={() => installs.start(engine.id)}
            onPrepare={() => installs.prepare(engine.id)}
            onUpdate={() => installs.update(engine.id)}
            onCancel={() => installs.cancel(engine.id)}
            onDelete={() => setDeleting(engine)}
          />
        ))}
      </CardContent>
      {deleting && (
        <DeleteEngineDialog
          client={client}
          engine={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={(removed) => {
            setDeleting(null);
            onRemoved(removed);
            void reload();
          }}
        />
      )}
    </Card>
  );
}

/** Engine installs and model downloads running in the backend; polled every second while one
 * runs. */
function useInstalls(client: ApiClient | null, onFinished: () => Promise<void>) {
  const [runs, setRuns] = useState<ReadonlyMap<string, EngineInstallRun>>(new Map());
  const [error, setError] = useState<string | null>(null);
  const running = [...runs.values()].some((r) => r.state === "running");

  const load = useCallback(async () => {
    if (!client) return;
    try {
      const list = await call(client.GET("/api/v1/engines/installs"));
      setRuns(new Map(list.map((r) => [r.engine_id, r])));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => void load(), 1000);
    return () => clearInterval(timer);
  }, [running, load]);

  // Re-probe the engines once an install finishes.
  const wasRunning = useRef<ReadonlySet<string>>(new Set());
  const finished = useRef(onFinished);
  useEffect(() => {
    finished.current = onFinished;
  });
  useEffect(() => {
    const now = new Set(
      [...runs.values()].filter((r) => r.state === "running").map((r) => r.engine_id),
    );
    const done = [...wasRunning.current].some((id) => !now.has(id));
    wasRunning.current = now;
    if (done) void finished.current();
  }, [runs]);

  async function act(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      await load();
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    }
  }

  return {
    runs,
    error,
    start: (id: string) =>
      client &&
      act(() =>
        call(
          client.POST("/api/v1/engines/{engine_id}/install", {
            params: { path: { engine_id: id } },
          }),
        ),
      ),
    prepare: (id: string) =>
      client &&
      act(() =>
        call(
          client.POST("/api/v1/engines/{engine_id}/prepare", {
            params: { path: { engine_id: id } },
          }),
        ),
      ),
    update: (id: string) =>
      client &&
      act(() =>
        call(
          client.POST("/api/v1/engines/{engine_id}/update", {
            params: { path: { engine_id: id } },
          }),
        ),
      ),
    cancel: (id: string) =>
      client &&
      act(() =>
        call(
          client.POST("/api/v1/engines/{engine_id}/install/cancel", {
            params: { path: { engine_id: id } },
          }),
        ),
      ),
  };
}

function EngineRow({
  engine,
  run,
  onInstall,
  onPrepare,
  onUpdate,
  onCancel,
  onDelete,
}: {
  engine: EngineStatus;
  run: EngineInstallRun | undefined;
  onInstall: () => void;
  onPrepare: () => void;
  onUpdate: () => void;
  onCancel: () => void;
  onDelete: () => void;
}) {
  const info = engine.info;
  const state = STATES[engine.state];
  const summary = SUMMARIES[engine.id];
  const tags = CAPABILITY_TAGS.filter((tag) => engine.capabilities[tag.key]);
  const installing = run?.state === "running";
  const canInstall = engine.state === "not_installed" || engine.state === "broken";
  const needsModels = engine.state === "unavailable" && info?.models_ready === false;
  const hasDetails = Boolean(info || engine.location || engine.error_details);
  const size = engineSizeLabel(engine.size);
  // Only what the application installed can be deleted; an engine found elsewhere is the
  // user's own.
  const canDelete = engine.location?.source === "managed" && !installing;
  return (
    <div className="grid gap-2 rounded-md border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{engine.name}</span>
        {info && <span className="text-xs text-muted-foreground">{info.version}</span>}
        <Badge className={state.className}>
          {engine.state === "unchecked" && <Loader2 className="animate-spin" />}
          {state.label}
        </Badge>
        {engine.id === RECOMMENDED_ENGINE && (
          <Badge className="bg-sky-600 text-white" title="The best balance of speed and accuracy.">
            recommended
          </Badge>
        )}
        {engine.testing && <Badge variant="outline">testing only</Badge>}
        <div className="ml-auto flex items-center gap-3">
          {size && (
            <span className="text-xs text-muted-foreground tabular-nums" title={size.title}>
              {size.text}
            </span>
          )}
          {installing ? (
            <Button variant="outline" size="sm" onClick={onCancel}>
              <Ban />
              Cancel
            </Button>
          ) : canInstall ? (
            <Button size="sm" onClick={onInstall}>
              <Download />
              {engine.state === "broken" ? "Reinstall" : "Install"}
            </Button>
          ) : (
            needsModels && (
              <Button size="sm" onClick={onPrepare}>
                <Download />
                Download models
              </Button>
            )
          )}
          {engine.state === "outdated" && !installing && (
            <Button
              variant="ghost"
              size="icon-sm"
              className="text-amber-600 hover:text-amber-700 dark:text-amber-400 dark:hover:text-amber-300"
              title={`Update ${engine.name} for this version of the app (the models are kept)`}
              aria-label={`Update ${engine.name}`}
              onClick={onUpdate}
            >
              <CircleArrowUp />
            </Button>
          )}
          {canDelete && (
            <Button
              variant="ghost"
              size="icon-sm"
              className="text-muted-foreground hover:text-destructive"
              title={`Delete ${engine.name} and its models`}
              aria-label={`Delete ${engine.name}`}
              onClick={onDelete}
            >
              <Trash2 />
            </Button>
          )}
        </div>
      </div>
      {tags.length > 0 && (
        <div className="flex flex-wrap gap-1" aria-label="Supported content">
          {tags.map((tag) => (
            <Badge key={tag.key} variant="secondary" title={tag.title}>
              {tag.label}
            </Badge>
          ))}
        </div>
      )}
      {summary && <p className="text-xs text-muted-foreground">{summary.summary}</p>}
      {summary?.weak && (
        <p className="text-xs text-muted-foreground">
          <span className="font-medium text-foreground/80">Weak spots: </span>
          {summary.weak}
        </p>
      )}
      {run && <InstallProgress run={run} />}
      {info?.problems.map((problem) => (
        <p key={problem} className="text-xs text-amber-600 dark:text-amber-400">
          {problem}
        </p>
      ))}
      {engine.error && (
        <p
          className={
            engine.state === "outdated"
              ? "text-xs text-amber-600 dark:text-amber-400"
              : "text-xs text-destructive"
          }
        >
          {engine.error}
        </p>
      )}
      {hasDetails && (
        <details className="group text-xs text-muted-foreground">
          <summary className="flex w-fit cursor-pointer list-none items-center gap-1 hover:text-foreground [&::-webkit-details-marker]:hidden">
            <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />
            Details
          </summary>
          <div className="mt-1 grid gap-1 pl-4.5">
            {info && <div>License: {info.license}</div>}
            {info && info.model_licenses.length > 0 && (
              <div>Models: {info.model_licenses.join(", ")}</div>
            )}
            {info && info.devices.length > 0 && <div>Devices: {info.devices.join(", ")}</div>}
            {info?.homepage && <div className="select-text">{info.homepage}</div>}
            {engine.location && (
              <div className="truncate font-mono select-text" title={engine.location.python}>
                {engine.location.python}
              </div>
            )}
            {engine.error_details && (
              <pre className="max-h-48 overflow-auto whitespace-pre-wrap">
                {engine.error_details}
              </pre>
            )}
          </div>
        </details>
      )}
    </div>
  );
}

function DeleteEngineDialog({
  client,
  engine,
  onClose,
  onDeleted,
}: {
  client: ApiClient;
  engine: EngineStatus;
  onClose: () => void;
  onDeleted: (removed: EngineRemoved) => void;
}) {
  const [removal, setRemoval] = useState<EngineRemoval | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const path = { params: { path: { engine_id: engine.id } } };

  useEffect(() => {
    const params = { path: { engine_id: engine.id } };
    call(client.GET("/api/v1/engines/{engine_id}/removal", { params })).then(
      setRemoval,
      (exc: Error) => setError(exc.message),
    );
  }, [client, engine.id]);

  async function remove() {
    setDeleting(true);
    setError(null);
    try {
      onDeleted(await call(client.DELETE("/api/v1/engines/{engine_id}", path)));
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
      setDeleting(false);
    }
  }

  return (
    <AlertDialog open onOpenChange={(open) => !open && !deleting && onClose()}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Delete {engine.name}?</AlertDialogTitle>
          <AlertDialogDescription>
            Its environment and downloaded models are removed. Your PDFs and converted files are not
            touched, and you can install it again later.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <div className="grid gap-1 text-sm">
          {!removal && !error && (
            <span className="flex items-center gap-2 text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
              Measuring how much space it frees…
            </span>
          )}
          {removal && <span>Frees about {humanSize(removal.space_freed)}.</span>}
          {removal?.blocked && (
            <span className="text-amber-600 dark:text-amber-400">{removal.blocked}</span>
          )}
          {error && <span className="text-destructive">{error}</span>}
        </div>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={deleting}>Cancel</AlertDialogCancel>
          <Button
            variant="destructive"
            disabled={Boolean(removal?.blocked) || deleting}
            onClick={remove}
          >
            {deleting ? <Loader2 className="animate-spin" /> : <Trash2 />}
            Delete
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

const RUN_TEXTS: Record<
  EngineInstallRun["action"],
  { running: string; succeeded: string; cancelled: string; failed: string }
> = {
  install: {
    running: "Installing…",
    succeeded: "Installed.",
    cancelled: "Installation cancelled.",
    failed: "Installation failed",
  },
  prepare: {
    running: "Downloading models…",
    succeeded: "Models downloaded.",
    cancelled: "Model download cancelled.",
    failed: "Model download failed",
  },
  update: {
    running: "Updating…",
    succeeded: "Updated.",
    cancelled: "Update cancelled.",
    failed: "Update failed",
  },
};

function InstallProgress({ run }: { run: EngineInstallRun }) {
  const texts = RUN_TEXTS[run.action ?? "install"];
  if (run.state === "running") {
    return (
      <div className="grid gap-1 text-xs text-muted-foreground">
        <div className="flex items-center gap-2">
          <Loader2 className="size-3 animate-spin" />
          <span className="truncate">{run.step ?? texts.running}</span>
          {run.total ? (
            <span className="ml-auto tabular-nums">
              {run.current ?? 0} / {run.total}
            </span>
          ) : null}
        </div>
        {run.total ? <Progress value={((run.current ?? 0) / run.total) * 100} /> : null}
      </div>
    );
  }
  if (run.state === "succeeded") {
    return (
      <p className="text-xs text-emerald-600 dark:text-emerald-400">
        {texts.succeeded}
        {run.models_error && ` The models are not downloaded yet: ${run.models_error}`}
        {run.selected_as_default && " Selected as the default engine."}
      </p>
    );
  }
  if (run.state === "cancelled") {
    return <p className="text-xs text-muted-foreground">{texts.cancelled}</p>;
  }
  return (
    <details className="text-xs text-destructive">
      <summary className="cursor-pointer">
        {texts.failed}: {run.error}
      </summary>
      {run.details && (
        <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap text-muted-foreground">
          {run.details}
        </pre>
      )}
    </details>
  );
}
