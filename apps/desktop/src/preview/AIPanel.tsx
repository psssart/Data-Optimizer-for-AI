import { save } from "@tauri-apps/plugin-dialog";
import { Copy, Loader2, Play, Save, Settings2, Square } from "lucide-react";
import { useEffect, useState } from "react";

import { call, describeError, type AIResult, type ApiClient } from "@/api/client";
import { useAITask, useProviders } from "@/api/useAI";
import { Disclosure } from "@/components/Disclosure";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Progress } from "@/components/ui/progress";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  AI_NOTE,
  AI_NOTE_MEANING_CHECKED,
  AI_TASK,
  defaultAIPath,
  isActive,
  PARAGRAPH_STATUS,
  runPercent,
  usageText,
} from "@/lib/ai";
import { plural } from "@/lib/format";
import { ESTIMATE_NOTE, formatTokens } from "@/lib/tokens";

/** Paragraphs listed; the full list stays in the result's JSON record. */
const SHOWN = 200;

/**
 * AI-assisted compression of one converted file: started here, run in the background,
 * kept apart from the conversion. The result is never exported: it is copied or saved
 * where the user chooses.
 */
export function AIPanel({
  client,
  output,
  file,
  variant = null,
  version,
  onPage,
  onOpenSettings,
}: {
  client: ApiClient;
  output: string;
  file: string;
  /** The engine of a `Name (engine).md` result. */
  variant?: string | null;
  /** Changes when the file was converted again. */
  version: string;
  /** Opens a page of the source; without it passages show no page. */
  onPage?: (page: number) => void;
  /** Opens the settings, where providers are set up. */
  onOpenSettings: () => void;
}) {
  const { providers, error: providersError } = useProviders(client);
  const { result, resultError, run, runError, starting, start, cancel } = useAITask(
    client,
    output,
    file,
    AI_TASK,
    version,
    variant,
  );
  const [provider, setProvider] = useState<string | null>(null);
  const [checkMeaning, setCheckMeaning] = useState(false);
  const [notice, setNotice] = useState<{ text: string; error?: boolean } | null>(null);

  useEffect(() => setNotice(null), [output, file, variant]);
  useEffect(() => {
    if (!providers || (provider && providers.some((p) => p.config.id === provider))) return;
    const preferred =
      providers.find((p) => p.default && p.usable) ?? providers.find((p) => p.usable);
    setProvider(preferred?.config.id ?? null);
  }, [providers, provider]);

  const unconfigured = providers?.length === 0;
  const chosen = providers?.find((p) => p.config.id === provider) ?? null;
  const running = run != null && isActive(run.state);
  const percent = run ? runPercent(run) : null;

  async function copy() {
    if (!result) return;
    try {
      await navigator.clipboard.writeText(result.text);
      setNotice({ text: "AI result copied." });
    } catch (exc) {
      setNotice({ text: `Cannot copy: ${describeError(exc)}`, error: true });
    }
  }

  async function saveAs() {
    setNotice(null);
    const path = await save({
      title: "Save the AI result",
      defaultPath: defaultAIPath(output, file, AI_TASK, variant),
      filters: [{ name: "Markdown", extensions: ["md"] }],
    });
    if (!path) return;
    try {
      const saved = await call(
        client.POST("/api/v1/results/file/ai/export", {
          body: { output, file, variant, task: AI_TASK, path },
        }),
      );
      setNotice({ text: `Saved to ${saved.path}` });
    } catch (exc) {
      setNotice({ text: `Cannot save: ${describeError(exc)}`, error: true });
    }
  }

  return (
    <Disclosure
      title="AI compression"
      defaultOpen={running}
      summary={
        unconfigured ? (
          <span className="text-muted-foreground">no provider set up</span>
        ) : (
          <ResultSummary result={result} running={running} />
        )
      }
      actions={
        unconfigured && (
          <Button size="sm" variant="outline" className="h-6 px-2 text-xs" onClick={onOpenSettings}>
            <Settings2 />
            Set up
          </Button>
        )
      }
    >
      <div className="grid max-h-80 gap-3 overflow-auto">
        <div className="flex flex-wrap items-center gap-2">
          {unconfigured ? (
            <span className="text-muted-foreground">
              No language-model provider is set up yet.{" "}
              <button
                type="button"
                className="underline underline-offset-2 hover:text-foreground"
                onClick={onOpenSettings}
              >
                Open Settings
              </button>
            </span>
          ) : (
            <Select
              value={provider ?? ""}
              onValueChange={setProvider}
              disabled={!providers || running}
            >
              <SelectTrigger size="sm" className="w-64">
                <SelectValue placeholder="Provider" />
              </SelectTrigger>
              <SelectContent>
                {(providers ?? []).map((p) => (
                  <SelectItem key={p.config.id} value={p.config.id} disabled={!p.usable}>
                    {p.config.name || p.config.id} · {p.config.model}
                    {!p.local && " (remote)"}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          {running ? (
            <Button size="sm" variant="outline" onClick={cancel}>
              <Square />
              Cancel
            </Button>
          ) : (
            <Button
              size="sm"
              disabled={!chosen?.usable || starting}
              onClick={() => start(provider, checkMeaning)}
            >
              {starting ? <Loader2 className="animate-spin" /> : <Play />}
              {result ? "Run again" : "Run"}
            </Button>
          )}
          <label
            className="flex items-center gap-1.5 text-xs text-muted-foreground"
            title="Sends a second request per rewritten paragraph asking the model whether the meaning changed, and rejects the rewrite if it says so. The model can miss changes."
          >
            <Checkbox
              checked={checkMeaning}
              onCheckedChange={(v) => setCheckMeaning(v === true)}
              disabled={running}
            />
            Check meaning
          </label>
          {result && (
            <>
              <Button size="sm" variant="outline" onClick={copy}>
                <Copy />
                Copy
              </Button>
              <Button size="sm" variant="outline" onClick={saveAs}>
                <Save />
                Save as…
              </Button>
            </>
          )}
        </div>
        {chosen && !chosen.local && (
          <p className="text-amber-700 dark:text-amber-400">
            {chosen.config.base_url} is not on this machine: the document's paragraphs are sent to
            it.
          </p>
        )}
        {chosen?.problem && <p className="text-destructive">{chosen.problem}</p>}
        {providersError && <p className="text-destructive">{providersError}</p>}
        {run && running && (
          <div className="grid gap-1">
            <Progress value={percent ?? 0} />
            <span className="text-muted-foreground">
              {run.state === "queued"
                ? "Waiting for another AI run to finish…"
                : run.total == null
                  ? "Starting…"
                  : `${run.done} of ${plural(run.total, "paragraph")} sent. Cancelling stops ` +
                    "before the next one; what was done is kept, marked as cancelled."}
            </span>
          </div>
        )}
        {run && !running && run.state !== "completed" && run.message && (
          <p className={run.state === "failed" ? "text-destructive" : "text-muted-foreground"}>
            Last run {run.state}: {run.message}
          </p>
        )}
        {runError && <p className="text-destructive">{runError}</p>}
        {resultError && <p className="text-destructive">{resultError}</p>}
        {notice && (
          <p
            className={notice.error ? "text-destructive" : "text-emerald-700 dark:text-emerald-400"}
          >
            {notice.text}
          </p>
        )}
        {result && <ResultDetails result={result} onPage={onPage} />}
        {result === null && !running && !resultError && (
          <p className="text-muted-foreground">
            Shortens prose paragraphs with a language model. Code, mathematics, tables and headings
            are not sent; every answer is checked and kept only if it passes.
          </p>
        )}
      </div>
    </Disclosure>
  );
}

function ResultSummary({
  result,
  running,
}: {
  result: AIResult | null | undefined;
  running: boolean;
}) {
  if (running) {
    return (
      <span className="flex items-center gap-1 text-muted-foreground">
        <Loader2 className="size-3 animate-spin" /> running…
      </span>
    );
  }
  if (result === undefined) return null;
  if (result === null) return <span className="text-muted-foreground">not run</span>;
  const { record } = result;
  return (
    <>
      <Badge
        className={
          record.status === "completed"
            ? "bg-emerald-600 text-white"
            : record.status === "failed"
              ? "bg-destructive text-white"
              : "bg-amber-500 text-white"
        }
        title={record.message ?? undefined}
      >
        {record.status}
      </Badge>
      {result.stale && (
        <Badge
          variant="outline"
          className="border-amber-500 text-amber-700 dark:text-amber-400"
          title="The Markdown, the task or its prompt has changed since: run it again."
        >
          outdated
        </Badge>
      )}
      {record.custom_prompt && (
        <Badge variant="outline" title="Made with a prompt edited in Settings">
          custom prompt
        </Badge>
      )}
      <span className="text-muted-foreground">
        {plural(record.counts.rewritten ?? 0, "paragraph")} rewritten,{" "}
        {formatTokens(record.estimated_tokens_before)} →{" "}
        {formatTokens(record.estimated_tokens_after)} tokens (estimated)
      </span>
    </>
  );
}

function ResultDetails({ result, onPage }: { result: AIResult; onPage?: (page: number) => void }) {
  const { record } = result;
  const usage = usageText(record.usage);
  const sent = record.paragraphs.filter((p) => p.status !== "not_sent");
  const counts = Object.entries(record.counts).filter(([, n]) => n > 0);
  const skipped = Object.entries(record.skipped).filter(([, n]) => n > 0);

  return (
    <div className="grid gap-2">
      <div className="grid gap-0.5 text-muted-foreground">
        <span>
          {record.provider.model} via {record.provider.id}
          {record.provider.local ? " (this machine)" : ` (remote: ${record.provider.base_url})`}
          {" · from the "}
          {record.input === "optimized" ? "optimized" : "raw"} Markdown ·{" "}
          {new Date(record.finished_at).toLocaleString()}
        </span>
        {counts.length > 0 && (
          <span>
            Sent: {counts.map(([status, n]) => `${n} ${status.replace("_", " ")}`).join(", ")}
            {skipped.length > 0 &&
              ` · not sent: ${skipped.map(([why, n]) => `${n} ${why.replace(/_/g, " ")}`).join(", ")}`}
          </span>
        )}
        <span title={ESTIMATE_NOTE} className="underline decoration-dotted underline-offset-2">
          Estimated locally: {formatTokens(record.estimated_tokens_before)} →{" "}
          {formatTokens(record.estimated_tokens_after)} tokens
        </span>
        <span>
          Measured by the provider: {usage ?? "not reported"}
          {usage && " (the requests, with their instructions)"}
        </span>
        {record.message && <span>{record.message}</span>}
        {result.stale && (
          <span className="text-amber-700 dark:text-amber-400">
            The Markdown it was made from, the task or its prompt has changed since: run it again
            for a current result.
          </span>
        )}
      </div>
      <p className="text-muted-foreground">
        {record.meaning_checked ? AI_NOTE_MEANING_CHECKED : AI_NOTE}
      </p>
      {sent.length > 0 && (
        <ul className="grid gap-2 border-t pt-2">
          {sent.slice(0, SHOWN).map((p, index) => (
            <li key={index} className="grid gap-1">
              <div className="flex flex-wrap items-baseline gap-x-2">
                <span className="text-muted-foreground tabular-nums">
                  line {p.line}
                  {p.end_line > p.line && `–${p.end_line}`}
                </span>
                {p.page != null && onPage && (
                  <button
                    type="button"
                    className="text-muted-foreground underline underline-offset-2 hover:text-foreground"
                    onClick={() => onPage(p.page!)}
                  >
                    p. {p.page}
                  </button>
                )}
                <span
                  className={
                    p.status === "rewritten"
                      ? "text-emerald-700 dark:text-emerald-400"
                      : p.status === "rejected"
                        ? "text-amber-700 dark:text-amber-400"
                        : "text-destructive"
                  }
                >
                  {PARAGRAPH_STATUS[p.status]}
                </span>
                {p.reasons.length > 0 && (
                  <span className="text-muted-foreground">— {p.reasons.join("; ")}</span>
                )}
              </div>
              {p.status === "rewritten" && p.after != null && (
                <div className="grid grid-cols-2 gap-2 font-mono">
                  <div className="rounded bg-muted/50 p-1 whitespace-pre-wrap line-through decoration-muted-foreground/40">
                    {p.before}
                  </div>
                  <div className="rounded bg-emerald-50 p-1 whitespace-pre-wrap dark:bg-emerald-950/40">
                    {p.after}
                  </div>
                </div>
              )}
            </li>
          ))}
          {sent.length > SHOWN && (
            <li className="text-muted-foreground">
              …and {sent.length - SHOWN} more (see the result's JSON record).
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
