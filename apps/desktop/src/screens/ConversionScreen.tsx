import { AlertTriangle, Check, Loader2, RefreshCw, Save } from "lucide-react";
import { useEffect, useState } from "react";

import {
  call,
  type ApiClient,
  type ConversionDefaults,
  type ConversionProfile,
  type EngineStatus,
  type OcrMode,
  type OptimizationMode,
  type Settings,
} from "@/api/client";
import { useEngines } from "@/api/useEngines";
import { useBackend } from "@/backend/BackendContext";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";

export const PROFILES: Record<ConversionProfile, { label: string; hint: string }> = {
  fast: { label: "Fast", hint: "Prioritize speed: lighter models, no extra passes." },
  balanced: { label: "Balanced", hint: "The engine's recommended defaults." },
  high_accuracy: {
    label: "High accuracy",
    hint: "Prioritize extraction quality: stronger layout and table models; slower.",
  },
  mathematics: {
    label: "Mathematics",
    hint: "Prioritize formulas and scientific notation (formula recognition where supported).",
  },
};

const OCR_MODES: Record<OcrMode, { label: string; hint: string }> = {
  auto: { label: "Automatic", hint: "OCR only pages without a usable text layer." },
  force: { label: "Always", hint: "OCR every page, even if it has text." },
  off: { label: "Never", hint: "Use only the embedded text layer." },
};

export const OPTIMIZATION_MODES: Record<OptimizationMode, { label: string; hint: string }> = {
  none: { label: "None", hint: "Export the engine's Markdown as converted." },
  lossless: {
    label: "Lossless formatting",
    hint:
      "Whitespace, line endings and heading markers only; code and mathematics untouched. " +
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
  broken: { label: "broken", className: "bg-destructive text-white" },
};

export function ConversionScreen() {
  const { client } = useBackend();
  const engines = useEngines(client);
  return (
    <div className="flex max-w-3xl flex-col gap-6">
      <ScreenHeader
        title="Conversion Settings"
        description="Defaults used when you convert files from the File Explorer."
      />
      {!client && <p className="text-sm text-muted-foreground">Waiting for the backend…</p>}
      {client && <DefaultsForm client={client} engines={engines.engines} />}
      {client && <EnginesCard {...engines} />}
    </div>
  );
}

function DefaultsForm({ client, engines }: { client: ApiClient; engines: EngineStatus[] | null }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    call(client.GET("/api/v1/settings")).then(setSettings, (exc: Error) => setError(exc.message));
  }, [client]);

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
    setSettings({ ...settings, conversion: { ...defaults, ...change } });
    setSaved(false);
  };
  const selected = engines?.find((e) => e.id === defaults.engine);
  const devices = ["auto", ...(selected?.info?.devices ?? []).filter((d) => d !== "auto")];
  if (!devices.includes(defaults.device)) devices.push(defaults.device);
  const fallbackChoices = (engines ?? []).filter((e) => e.id !== defaults.engine);

  async function save() {
    if (!settings) return;
    setSaving(true);
    setError(null);
    try {
      setSettings(await call(client.PUT("/api/v1/settings", { body: settings })));
      setSaved(true);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Defaults</CardTitle>
        <CardDescription>
          No engine is assumed to be best: pick one per collection and compare results.
        </CardDescription>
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
          {selected && selected.state !== "available" && (
            <p className="text-xs text-amber-600">
              This engine is {STATES[selected.state].label}; jobs will fail until it is usable.
            </p>
          )}
        </Field>

        {fallbackChoices.length > 0 && (
          <Field label="Fallback engines">
            <p className="text-xs text-muted-foreground">
              Tried in order when the engine fails on a file. Every fallback is reported in the
              results.
            </p>
            <div className="flex flex-wrap gap-4">
              {fallbackChoices.map((engine) => {
                const checked = (defaults.fallback_engines ?? []).includes(engine.id);
                return (
                  <label key={engine.id} className="flex items-center gap-2 text-sm">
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
          </Field>
        )}

        <Field label="Profile" htmlFor="profile" hint={PROFILES[defaults.profile].hint}>
          <Select
            value={defaults.profile}
            onValueChange={(profile) => update({ profile: profile as ConversionProfile })}
          >
            <SelectTrigger id="profile" className="w-72">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {Object.entries(PROFILES).map(([id, profile]) => (
                <SelectItem key={id} value={id}>
                  {profile.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        <Field label="OCR" htmlFor="ocr" hint={OCR_MODES[defaults.ocr].hint}>
          <Select value={defaults.ocr} onValueChange={(ocr) => update({ ocr: ocr as OcrMode })}>
            <SelectTrigger id="ocr" className="w-72">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {Object.entries(OCR_MODES).map(([id, mode]) => (
                <SelectItem key={id} value={id}>
                  {mode.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

        <Field
          label="Device"
          htmlFor="device"
          hint="Automatic uses a GPU when the engine finds one."
        >
          <Select value={defaults.device} onValueChange={(device) => update({ device })}>
            <SelectTrigger id="device" className="w-72">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {devices.map((device) => (
                <SelectItem key={device} value={device}>
                  {device === "auto" ? "Automatic" : device}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </Field>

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
            <Label htmlFor="overwrite">Overwrite existing Markdown</Label>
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

        {error && <p className="text-sm text-destructive">{error}</p>}
        <div className="flex items-center gap-3">
          <Button onClick={save} disabled={saving}>
            {saving ? <Loader2 className="animate-spin" /> : <Save />}
            Save
          </Button>
          {saved && (
            <span className="flex items-center gap-1 text-sm text-emerald-600">
              <Check className="size-4" /> Saved
            </span>
          )}
        </div>
      </CardContent>
    </Card>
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

function EnginesCard({
  engines,
  error,
  loading,
  reload,
}: {
  engines: EngineStatus[] | null;
  error: string | null;
  loading: boolean;
  reload: () => Promise<void>;
}) {
  return (
    <Card>
      <CardHeader className="flex items-start justify-between gap-4">
        <div className="grid gap-1.5">
          <CardTitle className="text-base">Engines</CardTitle>
          <CardDescription>
            Each engine runs in its own Python environment. Install one with{" "}
            <code className="text-xs">dataopt engines install &lt;id&gt;</code>.
          </CardDescription>
        </div>
        <Button variant="outline" size="sm" onClick={reload} disabled={loading}>
          <RefreshCw className={loading ? "animate-spin" : undefined} />
          Check again
        </Button>
      </CardHeader>
      <CardContent className="grid gap-3">
        {error && <p className="text-sm text-destructive">{error}</p>}
        {!engines && !error && <Loader2 className="animate-spin text-muted-foreground" />}
        {engines?.map((engine) => (
          <EngineRow key={engine.id} engine={engine} />
        ))}
      </CardContent>
    </Card>
  );
}

function EngineRow({ engine }: { engine: EngineStatus }) {
  const info = engine.info;
  const state = STATES[engine.state];
  const capabilities = info
    ? Object.entries(info.capabilities)
        .filter(([, supported]) => supported)
        .map(([name]) => name.replace("_", " "))
    : [];
  return (
    <div className="grid gap-2 rounded-md border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{engine.name}</span>
        <code className="text-xs text-muted-foreground">{engine.id}</code>
        {info && <span className="text-xs text-muted-foreground">v{info.version}</span>}
        <Badge className={state.className}>{state.label}</Badge>
        {engine.testing && <Badge variant="outline">testing only</Badge>}
      </div>
      {info && (
        <div className="grid gap-1 text-xs text-muted-foreground">
          <div>
            License: <span className="text-foreground">{info.license}</span>
            {info.model_licenses.length > 0 && (
              <>
                {" "}
                · Models: <span className="text-foreground">{info.model_licenses.join(", ")}</span>
              </>
            )}
          </div>
          {capabilities.length > 0 && <div>Supports: {capabilities.join(", ")}</div>}
          {info.devices.length > 0 && <div>Devices: {info.devices.join(", ")}</div>}
          {info.homepage && <div className="select-text">{info.homepage}</div>}
        </div>
      )}
      {engine.location && (
        <div
          className="truncate font-mono text-xs text-muted-foreground"
          title={engine.location.python}
        >
          {engine.location.source}: {engine.location.python}
        </div>
      )}
      {info?.problems.map((problem) => (
        <p key={problem} className="text-xs text-amber-600">
          {problem}
        </p>
      ))}
      {engine.error && (
        <details className="text-xs text-destructive">
          <summary className="cursor-pointer">{engine.error}</summary>
          {engine.error_details && (
            <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap text-muted-foreground">
              {engine.error_details}
            </pre>
          )}
        </details>
      )}
    </div>
  );
}
