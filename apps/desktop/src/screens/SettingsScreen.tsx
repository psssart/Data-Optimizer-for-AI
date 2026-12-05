import { AlertTriangle, Check, Download, Loader2, RotateCw, Save, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import { call, type ApiClient, type Health, type Settings } from "@/api/client";
import { useTokenizers } from "@/api/useTokenizers";
import { useBackend, type BackendStatus } from "@/backend/BackendContext";
import { ScreenHeader } from "@/components/ScreenHeader";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { ESTIMATE_NOTE } from "@/lib/tokens";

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
    <>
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
        </CardContent>
      </Card>
      <TokensCard
        client={client}
        tokenizer={settings.tokens.tokenizer}
        onTokenizer={(tokenizer) => update({ ...settings, tokens: { tokenizer } })}
      />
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
    </>
  );
}

function TokensCard({
  client,
  tokenizer,
  onTokenizer,
}: {
  client: ApiClient;
  tokenizer: string;
  onTokenizer: (tokenizer: string) => void;
}) {
  const { tokenizers, error, busy, download, remove } = useTokenizers(client);
  const chosen = tokenizers?.find((t) => t.id === tokenizer);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Token estimates</CardTitle>
        <CardDescription>{ESTIMATE_NOTE}</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-5">
        <div className="grid gap-1.5">
          <Label htmlFor="tokenizer">Tokenizer</Label>
          <Select value={tokenizer} onValueChange={onTokenizer} disabled={!tokenizers}>
            <SelectTrigger id="tokenizer" className="w-72">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(tokenizers ?? []).map((t) => (
                <SelectItem key={t.id} value={t.id} disabled={t.state !== "available"}>
                  {t.name}
                  {t.state !== "available" && " (download first)"}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="text-xs text-muted-foreground">
            Counts new conversions and is the default of the Preview and Quality Report. Choose the
            one of the model you will use; the approximation suits any model roughly.
          </p>
          {chosen && chosen.state !== "available" && (
            <p className="text-xs text-amber-700">
              {chosen.name} is not downloaded: conversions record a warning instead of counts, and
              reports use the approximation until it is.
            </p>
          )}
        </div>
        <div className="grid divide-y rounded-lg border">
          {!tokenizers && !error && (
            <Loader2 className="m-3 size-4 animate-spin text-muted-foreground" />
          )}
          {(tokenizers ?? []).map((t) => (
            <div key={t.id} className="flex items-start gap-3 p-3 text-sm">
              <div className="grid flex-1 gap-0.5">
                <div className="flex items-center gap-2">
                  <span className="font-medium">{t.name}</span>
                  {t.state === "available" && (
                    <Badge variant="secondary">{t.downloadable ? "downloaded" : "built in"}</Badge>
                  )}
                  {t.state === "not_downloaded" && <Badge variant="outline">not downloaded</Badge>}
                  {t.state === "broken" && <Badge variant="destructive">damaged</Badge>}
                </div>
                <p className="text-xs text-muted-foreground">{t.description}</p>
                {t.license && (
                  <p className="text-xs text-muted-foreground">
                    License: {t.license}
                    {t.source_url && (
                      <>
                        {" "}
                        · from <span className="font-mono break-all">{t.source_url}</span>
                      </>
                    )}
                  </p>
                )}
              </div>
              {t.downloadable &&
                (t.state === "available" ? (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={busy !== null}
                    onClick={() => remove(t.id)}
                  >
                    {busy === t.id ? <Loader2 className="animate-spin" /> : <Trash2 />}
                    Remove
                  </Button>
                ) : (
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={busy !== null}
                    onClick={() => download(t.id)}
                  >
                    {busy === t.id ? <Loader2 className="animate-spin" /> : <Download />}
                    {t.state === "broken" ? "Download again" : "Download"}
                  </Button>
                ))}
            </div>
          ))}
        </div>
        <p className="text-xs text-muted-foreground">
          A vocabulary is downloaded once (a few MB) and checked against a pinned SHA-256; counting
          then runs offline. Anthropic, Google and other providers publish no local tokenizer for
          their current models: use the approximation for them.
        </p>
        {error && <p className="text-sm text-destructive">{error}</p>}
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
