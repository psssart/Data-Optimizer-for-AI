import {
  AlertTriangle,
  Download,
  Info,
  Loader2,
  Pencil,
  Plus,
  RotateCcw,
  Star,
  Trash2,
} from "lucide-react";
import { useEffect, useState } from "react";

import {
  call,
  type AISettings,
  type ApiClient,
  type ProviderStatus,
  type Settings,
  type TokenizerStatus,
} from "@/api/client";
import { useAITasks, useProviders } from "@/api/useAI";
import { useTokenizers } from "@/api/useTokenizers";
import { useSettingsAutosave } from "@/api/useSettingsAutosave";
import { useBackend } from "@/backend/BackendContext";
import { Disclosure } from "@/components/Disclosure";
import { SaveStatus } from "@/components/SaveStatus";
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
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Textarea } from "@/components/ui/textarea";
import {
  configOf,
  draftErrors,
  draftOf,
  emptyDraft,
  isLoopbackUrl,
  type ProviderDraft,
} from "@/lib/ai";
import { humanSize } from "@/lib/format";
import { editPrompt } from "@/lib/ai";
import { ESTIMATE_NOTE } from "@/lib/tokens";

export function SettingsScreen() {
  const { client } = useBackend();
  return (
    <div className="flex max-w-3xl flex-col gap-4">
      <ScreenHeader title="Settings" />
      {client && <SettingsForm client={client} />}
    </div>
  );
}

function SettingsForm({ client }: { client: ApiClient }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** Changes on every save, so statuses that depend on the saved settings are read again. */
  const [savedCount, setSavedCount] = useState(0);
  const { status, schedule } = useSettingsAutosave(client, (stored) => {
    setSettings(stored);
    setSavedCount((n) => n + 1);
  });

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
    schedule(next);
  };

  return (
    <>
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Scanning</CardTitle>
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
          <div className="text-sm text-muted-foreground">
            File types: {settings.scan.extensions?.join(", ") ?? "all supported formats"}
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
      <PromptsCard
        client={client}
        prompts={settings.ai.prompts}
        onChange={(prompts) => update({ ...settings, ai: { ...settings.ai, prompts } })}
      />
      {error && <p className="text-sm text-destructive">{error}</p>}
      <SaveStatus status={status} />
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
  const builtIn = (tokenizers ?? []).filter((t) => !t.downloadable);
  const downloads = (tokenizers ?? []).filter((t) => t.downloadable);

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
          {chosen && chosen.state !== "available" && (
            <p className="text-xs text-amber-700 dark:text-amber-400">
              {chosen.name} is not downloaded: conversions record a warning instead of counts, and
              reports use the approximation until it is.
            </p>
          )}
        </div>
        {!tokenizers && !error && <Loader2 className="size-4 animate-spin text-muted-foreground" />}
        <div className="grid gap-2">
          {builtIn.map((t) => (
            <div key={t.id} className="rounded-md border">
              <TokenizerRow tokenizer={t} busy={busy} onDownload={download} onRemove={remove} />
            </div>
          ))}
          {downloads.length > 0 && (
            <Disclosure
              title="Downloadable tokenizers"
              summary={
                <span className="text-muted-foreground">
                  {downloads.filter((t) => t.state === "available").length} of {downloads.length}{" "}
                  downloaded
                </span>
              }
              defaultOpen={downloads.some((t) => t.state === "broken")}
            >
              <div className="-mx-3 -my-2 grid divide-y">
                {downloads.map((t) => (
                  <TokenizerRow
                    key={t.id}
                    tokenizer={t}
                    busy={busy}
                    onDownload={download}
                    onRemove={remove}
                  />
                ))}
              </div>
            </Disclosure>
          )}
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
      </CardContent>
    </Card>
  );
}

function TokenizerRow({
  tokenizer: t,
  busy,
  onDownload,
  onRemove,
}: {
  tokenizer: TokenizerStatus;
  busy: string | null;
  onDownload: (id: string) => void;
  onRemove: (id: string) => void;
}) {
  return (
    <div className="flex items-start gap-3 p-3 text-sm">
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
      </div>
      {t.downloadable && (
        <div className="flex items-center gap-3">
          {t.size != null && (
            <span
              className="text-xs text-muted-foreground tabular-nums"
              title={t.state === "available" ? "Disk space it takes" : "Size of the download"}
            >
              {humanSize(t.size)}
            </span>
          )}
          {t.state === "available" ? (
            <Button
              variant="ghost"
              size="icon-sm"
              className="text-muted-foreground hover:text-destructive"
              title={`Remove ${t.name}`}
              aria-label={`Remove ${t.name}`}
              disabled={busy !== null}
              onClick={() => onRemove(t.id)}
            >
              {busy === t.id ? <Loader2 className="animate-spin" /> : <Trash2 />}
            </Button>
          ) : (
            <Button
              variant="outline"
              size="sm"
              disabled={busy !== null}
              onClick={() => onDownload(t.id)}
            >
              {busy === t.id ? <Loader2 className="animate-spin" /> : <Download />}
              {t.state === "broken" ? "Download again" : "Download"}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

/** Tips for writing a prompt and what the default one does. */
function PromptTips() {
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="icon" className="size-6" aria-label="Prompt tips">
          <Info className="size-4 text-muted-foreground" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-96 text-sm">
        <p className="font-medium">The default prompt</p>
        <p className="mt-1 text-muted-foreground">
          Shortens each paragraph by cutting filler and redundancy while keeping facts, numbers,
          terms and qualifiers like “most” or “may” exactly. Markers like ⟦0⟧ stand for code,
          formulas and links and must come back unchanged.
        </p>
        <p className="mt-3 font-medium">Writing your own</p>
        <ul className="mt-1 list-disc space-y-1 pl-4 text-muted-foreground">
          <li>Start from the default and change one thing at a time.</li>
          <li>Keep the rule about ⟦0⟧ markers, or rewrites will be rejected.</li>
          <li>Say what must not change, not only what to cut.</li>
          <li>
            Short concrete examples work better than long rule lists, especially for small models.
          </li>
          <li>Run a test file after editing and compare with the previous result.</li>
        </ul>
      </PopoverContent>
    </Popover>
  );
}

function PromptsCard({
  client,
  prompts,
  onChange,
}: {
  client: ApiClient;
  prompts: Record<string, string>;
  onChange: (prompts: Record<string, string>) => void;
}) {
  const { tasks, error } = useAITasks(client);
  /** Text being typed that cannot be saved, with the reason, by task id. */
  const [drafts, setDrafts] = useState<Record<string, { text: string; problem: string }>>({});

  const edit = (id: string, defaultPrompt: string, text: string) => {
    const edited = editPrompt(prompts, id, defaultPrompt, text);
    setDrafts(({ [id]: _, ...rest }) =>
      "problem" in edited ? { ...rest, [id]: { text, problem: edited.problem } } : rest,
    );
    if ("prompts" in edited) onChange(edited.prompts);
  };

  const reset = (id: string) => {
    setDrafts(({ [id]: _, ...rest }) => rest);
    const { [id]: _, ...others } = prompts;
    onChange(others);
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-1.5 text-base">
          AI prompts
          <PromptTips />
        </CardTitle>
        <CardDescription>
          Instructions sent to the model. Changing them marks earlier results outdated.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-5">
        {!tasks && !error && <Loader2 className="size-4 animate-spin text-muted-foreground" />}
        {(tasks ?? []).map((task) => {
          const saved = prompts[task.id];
          const draft = drafts[task.id];
          const text = draft?.text ?? saved ?? task.default_prompt;
          const custom = saved !== undefined || draft !== undefined;
          return (
            <div key={task.id} className="grid gap-1.5">
              <div className="flex items-center gap-2">
                <Label htmlFor={`prompt-${task.id}`}>{task.name}</Label>
                <Badge variant={custom ? "outline" : "secondary"}>
                  {custom ? "edited" : "default"}
                </Badge>
                <Button
                  variant="ghost"
                  size="sm"
                  className="ml-auto h-7"
                  disabled={!custom}
                  onClick={() => reset(task.id)}
                  title="Replace the text with the built-in prompt"
                >
                  <RotateCcw />
                  Reset to default
                </Button>
              </div>
              <Textarea
                id={`prompt-${task.id}`}
                value={text}
                onChange={(e) => edit(task.id, task.default_prompt, e.target.value)}
                spellCheck={false}
                aria-invalid={draft !== undefined}
                className="max-h-[28rem] min-h-48 font-mono text-xs"
              />
              {draft && <p className="text-xs text-destructive">{draft.problem}</p>}
            </div>
          );
        })}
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
    onChange({ ...ai, providers, default_provider: defaultProvider });
    setEditing(null);
  }

  function remove(id: string) {
    const providers = ai.providers.filter((p) => p.id !== id);
    const defaultProvider = ai.default_provider === id ? null : (ai.default_provider ?? null);
    onChange({ ...ai, providers, default_provider: defaultProvider });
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
        <CardDescription>Language-model servers for optional AI compression.</CardDescription>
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
                        <Badge
                          variant="outline"
                          className="border-amber-500 text-amber-700 dark:text-amber-400"
                        >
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
        <Label htmlFor={props.id} className="cursor-pointer">
          {props.label}
        </Label>
        {props.hint && <p className="text-xs text-muted-foreground">{props.hint}</p>}
      </div>
      <Switch id={props.id} checked={props.checked} onCheckedChange={props.onChange} />
    </div>
  );
}
