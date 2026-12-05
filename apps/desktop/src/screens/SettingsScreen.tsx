import {
  AlertTriangle,
  Check,
  Download,
  Loader2,
  Pencil,
  Plus,
  RotateCw,
  Save,
  Star,
  Trash2,
} from "lucide-react";
import { useEffect, useState } from "react";

import {
  call,
  type AISettings,
  type ApiClient,
  type Health,
  type ProviderStatus,
  type Settings,
} from "@/api/client";
import { useProviders } from "@/api/useAI";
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
import {
  configOf,
  draftErrors,
  draftOf,
  emptyDraft,
  isLoopbackUrl,
  type ProviderDraft,
} from "@/lib/ai";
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
  /** Changes on every save, so statuses that depend on the saved settings are read again. */
  const [savedCount, setSavedCount] = useState(0);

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
      setSavedCount((n) => n + 1);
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
      <ProvidersCard
        client={client}
        ai={settings.ai}
        savedCount={savedCount}
        onChange={(ai) => update({ ...settings, ai })}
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

/** `null`: no form open; `""`: a new provider; else the id being edited. */
type Editing = string | null;

function ProvidersCard({
  client,
  ai,
  savedCount,
  onChange,
}: {
  client: ApiClient;
  ai: AISettings;
  savedCount: number;
  onChange: (ai: AISettings) => void;
}) {
  const { providers: statuses, error } = useProviders(client, savedCount);
  const [editing, setEditing] = useState<Editing>(null);
  const [draft, setDraft] = useState<ProviderDraft>(emptyDraft());
  const [tried, setTried] = useState(false);

  const others = ai.providers.map((p) => p.id).filter((id) => id !== editing);
  const errors = draftErrors(draft, others);
  const remote = !isLoopbackUrl(draft.base_url.trim());

  function edit(id: string) {
    const config = ai.providers.find((p) => p.id === id);
    if (!config) return;
    setDraft(draftOf(config));
    setEditing(id);
    setTried(false);
  }

  function add() {
    setDraft(emptyDraft());
    setEditing("");
    setTried(false);
  }

  function apply() {
    setTried(true);
    if (Object.keys(errors).length > 0) return;
    const config = configOf(draft);
    const providers =
      editing === ""
        ? [...ai.providers, config]
        : ai.providers.map((p) => (p.id === editing ? config : p));
    let defaultProvider = ai.default_provider ?? null;
    if (editing && defaultProvider === editing) defaultProvider = config.id;
    if (!defaultProvider && providers.length === 1) defaultProvider = config.id;
    onChange({ providers, default_provider: defaultProvider });
    setEditing(null);
  }

  function remove(id: string) {
    const providers = ai.providers.filter((p) => p.id !== id);
    const defaultProvider = ai.default_provider === id ? null : (ai.default_provider ?? null);
    onChange({ providers, default_provider: defaultProvider });
    if (editing === id) setEditing(null);
  }

  const status = (id: string): ProviderStatus | undefined => {
    const found = statuses?.find((s) => s.config.id === id);
    const config = ai.providers.find((p) => p.id === id);
    // Statuses describe the saved settings: an unsaved change is not checked yet.
    return found && JSON.stringify(found.config) === JSON.stringify(config) ? found : undefined;
  };

  const field = (key: keyof ProviderDraft) => (tried ? errors[key] : undefined);

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">AI providers</CardTitle>
        <CardDescription>
          Language-model servers for AI-assisted optimization, which is optional and only runs when
          you start it in the Preview. OpenAI-compatible chat-completions servers: Ollama,
          llama.cpp, LM Studio, vLLM or a hosted service. Servers on this machine are used as they
          are; any other must be allowed explicitly, because documents are sent to it.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4">
        {ai.providers.length > 0 && (
          <div className="grid divide-y rounded-lg border">
            {ai.providers.map((p) => {
              const s = status(p.id);
              const local = isLoopbackUrl(p.base_url);
              return (
                <div key={p.id} className="flex items-start gap-3 p-3 text-sm">
                  <div className="grid flex-1 gap-0.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-medium">{p.name || p.id}</span>
                      <span className="font-mono text-xs text-muted-foreground">{p.model}</span>
                      {ai.default_provider === p.id && <Badge variant="secondary">default</Badge>}
                      {local ? (
                        <Badge variant="outline">this machine</Badge>
                      ) : (
                        <Badge variant="outline" className="border-amber-500 text-amber-700">
                          remote
                        </Badge>
                      )}
                      {s?.usable && <Badge className="bg-emerald-600 text-white">usable</Badge>}
                      {s && !s.usable && <Badge variant="destructive">not usable</Badge>}
                      {!s && statuses && <Badge variant="outline">unsaved</Badge>}
                    </div>
                    <span className="font-mono text-xs break-all text-muted-foreground">
                      {p.base_url}
                      {p.api_key_env && ` · key from $${p.api_key_env}`}
                    </span>
                    {s?.problem && <span className="text-xs text-destructive">{s.problem}</span>}
                  </div>
                  <div className="flex gap-1">
                    {ai.default_provider !== p.id && (
                      <Button
                        variant="ghost"
                        size="icon"
                        aria-label={`Make ${p.id} the default`}
                        title="Make default"
                        onClick={() => onChange({ ...ai, default_provider: p.id })}
                      >
                        <Star />
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Edit ${p.id}`}
                      onClick={() => edit(p.id)}
                    >
                      <Pencil />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon"
                      aria-label={`Remove ${p.id}`}
                      onClick={() => remove(p.id)}
                    >
                      <Trash2 />
                    </Button>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {editing === null ? (
          <div>
            <Button variant="outline" onClick={add}>
              <Plus />
              Add provider
            </Button>
          </div>
        ) : (
          <div className="grid gap-3 rounded-lg border p-3">
            <div className="grid grid-cols-2 gap-3">
              <TextField
                id="ai-id"
                label="Id"
                value={draft.id}
                error={field("id")}
                mono
                onChange={(id) => setDraft({ ...draft, id })}
              />
              <TextField
                id="ai-name"
                label="Name (optional)"
                value={draft.name}
                onChange={(name) => setDraft({ ...draft, name })}
              />
              <TextField
                id="ai-url"
                label="API base URL"
                value={draft.base_url}
                error={field("base_url")}
                mono
                onChange={(base_url) => setDraft({ ...draft, base_url })}
              />
              <TextField
                id="ai-model"
                label="Model"
                value={draft.model}
                error={field("model")}
                mono
                onChange={(model) => setDraft({ ...draft, model })}
              />
              <TextField
                id="ai-key"
                label="API key environment variable (optional)"
                value={draft.api_key_env}
                error={field("api_key_env")}
                mono
                onChange={(api_key_env) => setDraft({ ...draft, api_key_env })}
              />
              <div className="grid grid-cols-2 gap-3">
                <TextField
                  id="ai-timeout"
                  label="Timeout (s)"
                  value={draft.timeout_s}
                  error={field("timeout_s")}
                  onChange={(timeout_s) => setDraft({ ...draft, timeout_s })}
                />
                <TextField
                  id="ai-max-tokens"
                  label="Max output tokens"
                  value={draft.max_output_tokens}
                  error={field("max_output_tokens")}
                  onChange={(max_output_tokens) => setDraft({ ...draft, max_output_tokens })}
                />
              </div>
            </div>
            <p className="text-xs text-muted-foreground">
              The key itself is never stored: set the variable in the environment the app is started
              from. For Ollama the base URL is http://127.0.0.1:11434/v1.
            </p>
            {remote && !errors.base_url && (
              <div className="grid gap-2 rounded-md border border-amber-500 p-2">
                <ToggleRow
                  id="ai-remote"
                  label="Allow this remote server"
                  hint={
                    "This server is not on this machine. Paragraphs of the documents you run " +
                    "AI tasks on are sent to it, and its operator's terms apply."
                  }
                  checked={draft.allow_remote}
                  onChange={(allow_remote) => setDraft({ ...draft, allow_remote })}
                />
              </div>
            )}
            <div className="flex gap-2">
              <Button onClick={apply}>{editing === "" ? "Add" : "Apply"}</Button>
              <Button variant="outline" onClick={() => setEditing(null)}>
                Cancel
              </Button>
            </div>
          </div>
        )}
        <p className="text-xs text-muted-foreground">
          Changes take effect when you save. Whether a provider is usable is checked against the
          saved settings without sending anything; a server that is down shows only when a run
          starts.
        </p>
        {error && <p className="text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}

function TextField(props: {
  id: string;
  label: string;
  value: string;
  error?: string;
  mono?: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <div className="grid content-start gap-1.5">
      <Label htmlFor={props.id}>{props.label}</Label>
      <Input
        id={props.id}
        value={props.value}
        spellCheck={false}
        aria-invalid={props.error ? true : undefined}
        className={props.mono ? "font-mono text-sm" : undefined}
        onChange={(e) => props.onChange(e.target.value)}
      />
      {props.error && <p className="text-xs text-destructive">{props.error}</p>}
    </div>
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
