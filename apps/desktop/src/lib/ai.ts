import type { AIRun, AIRunState, ParagraphStatus, ProviderConfig, Usage } from "@/api/client";

import { withoutExtension } from "./formats";

/** The one AI task so far. */
export const AI_TASK = "compress";

/** Shown with every AI result: what was checked and what was not. */
export const AI_NOTE =
  "Rewritten by a language model. Numbers, inline code, mathematics, links and the Markdown " +
  "structure were checked mechanically; the meaning was not. The raw conversion and the " +
  "exported Markdown are unchanged: the result is only saved where you choose.";

export const AI_NOTE_MEANING_CHECKED =
  "Rewritten by a language model. Numbers, inline code, mathematics, links and the Markdown " +
  "structure were checked mechanically; the meaning was checked by the model itself, which can " +
  "miss changes. The raw conversion and the exported Markdown are unchanged: the result is " +
  "only saved where you choose.";

const ID = /^[a-z0-9][a-z0-9_-]{0,39}$/;
const ENV_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;

/** The host of the URL is this machine (mirrors the backend; the backend decides). */
export function isLoopbackUrl(url: string): boolean {
  let host: string;
  try {
    host = new URL(url).hostname.toLowerCase();
  } catch {
    return false;
  }
  host = host.replace(/^\[|\]$/g, "");
  if (host === "localhost" || host.endsWith(".localhost")) return true;
  if (host === "::1") return true;
  return /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host);
}

/** A provider being edited: the stored config with text fields for the numbers. */
export interface ProviderDraft {
  id: string;
  name: string;
  base_url: string;
  model: string;
  api_key_env: string;
  allow_remote: boolean;
  timeout_s: string;
  max_output_tokens: string;
}

export function emptyDraft(): ProviderDraft {
  return {
    id: "",
    name: "",
    base_url: "http://127.0.0.1:11434/v1",
    model: "",
    api_key_env: "",
    allow_remote: false,
    timeout_s: "180",
    max_output_tokens: "2048",
  };
}

export function draftOf(config: ProviderConfig): ProviderDraft {
  return {
    id: config.id,
    name: config.name,
    base_url: config.base_url,
    model: config.model,
    api_key_env: config.api_key_env ?? "",
    allow_remote: config.allow_remote,
    timeout_s: String(config.timeout_s),
    max_output_tokens: String(config.max_output_tokens),
  };
}

export type DraftErrors = Partial<Record<keyof ProviderDraft, string>>;

/** Problems with a draft, by field (the same rules as the backend). `taken`: other ids. */
export function draftErrors(draft: ProviderDraft, taken: string[]): DraftErrors {
  const errors: DraftErrors = {};
  if (!ID.test(draft.id)) errors.id = "1-40 lowercase letters, digits, '-' or '_'.";
  else if (taken.includes(draft.id)) errors.id = "Another provider has this id.";
  let url: URL | null = null;
  try {
    url = new URL(draft.base_url.trim());
  } catch {
    url = null;
  }
  if (!url || !["http:", "https:"].includes(url.protocol) || !url.hostname) {
    errors.base_url = "An http:// or https:// URL.";
  } else if (url.username || url.password) {
    errors.base_url = "No credentials in the URL: name an API key variable instead.";
  }
  if (!draft.model.trim()) errors.model = "The model name the server knows.";
  const env = draft.api_key_env.trim();
  if (env && !ENV_NAME.test(env)) errors.api_key_env = "An environment variable name.";
  const timeout = Number(draft.timeout_s);
  if (!Number.isFinite(timeout) || timeout <= 0 || timeout > 3600) {
    errors.timeout_s = "Seconds, more than 0 and at most 3600.";
  }
  const tokens = Number(draft.max_output_tokens);
  if (!Number.isInteger(tokens) || tokens < 16 || tokens > 65536) {
    errors.max_output_tokens = "A whole number from 16 to 65536.";
  }
  return errors;
}

/** The config to store for a valid draft. */
export function configOf(draft: ProviderDraft): ProviderConfig {
  return {
    id: draft.id,
    name: draft.name.trim(),
    kind: "openai_compatible",
    base_url: draft.base_url.trim().replace(/\/+$/, ""),
    model: draft.model.trim(),
    api_key_env: draft.api_key_env.trim() || null,
    allow_remote: draft.allow_remote,
    timeout_s: Number(draft.timeout_s),
    max_output_tokens: Number(draft.max_output_tokens),
  };
}

export function isActive(state: AIRunState): boolean {
  return state === "queued" || state === "running";
}

/** Progress of a run in percent, or `null` while the number of paragraphs is unknown. */
export function runPercent(run: AIRun): number | null {
  if (run.total == null) return null;
  if (run.total === 0) return 100;
  return Math.min(100, Math.round((run.done / run.total) * 100));
}

/** Tokens the provider reported, or `null` when it reported none. */
export function usageText(usage: Usage | null | undefined): string | null {
  if (!usage || (usage.prompt_tokens == null && usage.completion_tokens == null)) return null;
  const part = (n: number | null | undefined) => (n == null ? "?" : n.toLocaleString("en-US"));
  return `${part(usage.prompt_tokens)} in, ${part(usage.completion_tokens)} out`;
}

export const PARAGRAPH_STATUS: Record<ParagraphStatus, string> = {
  rewritten: "rewritten",
  rejected: "rejected, kept as it was",
  failed: "request failed, kept as it was",
  not_sent: "not sent",
};

/** Suggested path for saving a result: next to the converted Markdown, never over it. */
export function defaultAIPath(
  output: string,
  file: string,
  task: string,
  variant?: string | null,
): string {
  const base = withoutExtension(file) + (variant ? ` (${variant})` : "");
  const sep = output.includes("\\") && !output.includes("/") ? "\\" : "/";
  const root = output.replace(/[\\/]+$/, "");
  return `${root}${sep}${base.split("/").join(sep)}.${task}.md`;
}

/** Matches `MAX_PROMPT_CHARS` in the backend settings. */
export const MAX_PROMPT_CHARS = 20_000;

/**
 * The custom prompts after editing one task's text, or the reason it cannot be saved.
 *
 * Text equal to the default removes the custom prompt, so the task follows future defaults.
 */
export function editPrompt(
  prompts: Record<string, string>,
  task: string,
  defaultPrompt: string,
  text: string,
): { prompts: Record<string, string> } | { problem: string } {
  if (!text.trim())
    return { problem: "An empty prompt is not saved; the last saved prompt is used." };
  if (text.length > MAX_PROMPT_CHARS)
    return {
      problem: `Too long: at most ${MAX_PROMPT_CHARS.toLocaleString("en")} characters. Not saved.`,
    };
  const { [task]: _, ...others } = prompts;
  return { prompts: text === defaultPrompt ? others : { ...others, [task]: text } };
}
