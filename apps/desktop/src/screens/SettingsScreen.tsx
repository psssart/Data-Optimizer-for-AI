import { AlertTriangle, Check, Loader2, RotateCw, Save } from "lucide-react";
import { useEffect, useState } from "react";

import { call, type ApiClient, type Health, type Settings } from "@/api/client";
import { useBackend, type BackendStatus } from "@/backend/BackendContext";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";

export function SettingsScreen() {
  const { status, client, restart } = useBackend();
  return (
    <div className="flex max-w-3xl flex-col gap-6">
      <ScreenHeader title="Settings" description="Application settings and the local backend." />
      <BackendCard status={status} client={client} restart={restart} />
      {client && <SettingsForm client={client} />}
    </div>
  );
}

function BackendCard({
  status,
  client,
  restart,
}: {
  status: BackendStatus;
  client: ApiClient | null;
  restart: () => Promise<void>;
}) {
  const [health, setHealth] = useState<Health | null>(null);
  useEffect(() => {
    setHealth(null);
    if (client) call(client.GET("/api/v1/health")).then(setHealth, () => setHealth(null));
  }, [client]);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Local backend</CardTitle>
        <CardDescription>
          Python server started by the app. Listens on 127.0.0.1 only and requires a per-launch
          token.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 text-sm">
        <div className="flex items-center gap-2">
          <span className="w-24 text-muted-foreground">Status</span>
          {status.state === "ready" && <Badge className="bg-emerald-600">ready</Badge>}
          {status.state === "starting" && <Badge variant="secondary">starting…</Badge>}
          {status.state === "failed" && <Badge variant="destructive">failed</Badge>}
        </div>
        {status.state === "ready" && (
          <>
            <Row label="Address" value={status.base_url} mono />
            <Row label="Process" value={`PID ${status.pid}`} />
            {health && (
              <Row label="Version" value={`${health.version} (API ${health.api_version})`} />
            )}
          </>
        )}
        {status.state === "starting" && status.command && (
          <Row label="Command" value={status.command} mono />
        )}
        {status.state === "failed" && (
          <Alert variant="destructive">
            <AlertTriangle />
            <AlertTitle>The backend could not start</AlertTitle>
            <AlertDescription className="whitespace-pre-wrap">{status.message}</AlertDescription>
          </Alert>
        )}
        <div>
          <Button variant="outline" onClick={restart} disabled={status.state === "starting"}>
            <RotateCw />
            Restart backend
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function Row({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-center gap-2">
      <span className="w-24 shrink-0 text-muted-foreground">{label}</span>
      <span className={mono ? "font-mono text-xs break-all" : undefined}>{value}</span>
    </div>
  );
}

function SettingsForm({ client }: { client: ApiClient }) {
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

  const update = (next: Settings) => {
    setSettings(next);
    setSaved(false);
  };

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
        <CardTitle className="text-base">Scanning and inspection</CardTitle>
        <CardDescription>Stored in the user configuration directory.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-5">
        <ToggleRow
          id="skip-hidden"
          label="Skip hidden files and folders"
          checked={settings.scan.skip_hidden}
          onChange={(skip_hidden) =>
            update({ ...settings, scan: { ...settings.scan, skip_hidden } })
          }
        />
        <ToggleRow
          id="follow-symlinks"
          label="Follow symbolic links"
          hint="Loops are detected and reported."
          checked={settings.scan.follow_symlinks}
          onChange={(follow_symlinks) =>
            update({ ...settings, scan: { ...settings.scan, follow_symlinks } })
          }
        />
        <div className="grid gap-1.5">
          <Label htmlFor="min-chars">Minimum characters for a page to count as having text</Label>
          <Input
            id="min-chars"
            type="number"
            min={1}
            className="w-32"
            value={settings.inspection.min_chars_per_page}
            onChange={(e) =>
              update({
                ...settings,
                inspection: { min_chars_per_page: Number.parseInt(e.target.value, 10) || 1 },
              })
            }
          />
          <p className="text-xs text-muted-foreground">
            Pages below this are treated as scanned (no text layer).
          </p>
        </div>
        <div className="text-sm text-muted-foreground">
          File types: {settings.scan.extensions.join(", ")}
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

function ToggleRow(props: {
  id: string;
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4">
      <div>
        <Label htmlFor={props.id}>{props.label}</Label>
        {props.hint && <p className="text-xs text-muted-foreground">{props.hint}</p>}
      </div>
      <Switch id={props.id} checked={props.checked} onCheckedChange={props.onChange} />
    </div>
  );
}
