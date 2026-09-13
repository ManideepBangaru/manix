/**
 * Typed fetch wrappers around the backend's custom HTTP routes.
 *
 * Backend routes live alongside LangGraph Server's auto-generated SDK surface
 * (both on the same origin / port). We add `X-Harness-User` so backend
 * `_helpers.current_user_id` resolves to the right tenant once auth lands.
 */

import { env } from "./env";

type Json = Record<string, unknown>;

async function call<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const res = await fetch(`${env.apiUrl}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Harness-User": env.ownerId,
      ...(init.headers ?? {}),
    },
    cache: "no-store",
  });
  if (!res.ok) {
    let detail: unknown = undefined;
    try { detail = await res.json(); } catch { /* ignore */ }
    throw new Error(
      `${init.method ?? "GET"} ${path} → ${res.status}: ${JSON.stringify(detail)}`,
    );
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// ---- Agents ---------------------------------------------------------------

export interface Agent {
  id: string;
  owner_id: string;
  name: string;
  description: string;
  provider: string;
  model: string;
  model_params: Json;
  system_prompt: string;
  visibility: "private" | "unlisted" | "public";
  require_tool_approval: boolean;
  ask_user_enabled: boolean;
  subagent_enabled: boolean;
  /** Extended thinking (ADR-0015). Off unless switched on. */
  reasoning_enabled?: boolean;
  /** Thinking-token budget; null means "enabled, provider default". */
  reasoning_budget?: number | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export const listAgents = () => call<Agent[]>("/agents");

/** One example opening message, drafted for the empty-chat screen. */
export interface ChatExample {
  agent_id: string;
  agent_name: string;
  prompt: string;
}
/** Drafts one example per enabled agent on the owner's default model. Fails
 *  soft server-side: any error comes back as `[]`, never a toast. */
export const generateChatExamples = () =>
  call<ChatExample[]>("/generate/chat-examples", { method: "POST", body: "{}" });
export const getAgent = (id: string) => call<Agent>(`/agents/${id}`);
export const createAgent = (body: Partial<Agent>) =>
  call<Agent>("/agents", { method: "POST", body: JSON.stringify(body) });
export const updateAgent = (id: string, body: Partial<Agent>) =>
  call<Agent>(`/agents/${id}`, { method: "PATCH", body: JSON.stringify(body) });
export const deleteAgent = (id: string) =>
  call<{ deleted: string }>(`/agents/${id}`, { method: "DELETE" });

export interface TestAgentRequest {
  agent_id?: string;
  provider: string;
  model: string;
  model_params?: Json;
  system_prompt: string;
  message: string;
}
// The ask-user wire contract. Canonical here rather than in the card that
// renders it: this is the lower layer, `TestAgentResponse` below carries the
// payload, and there used to be a second copy in `AskUserCard.tsx` that had
// already drifted — this one was missing `call_id`, the field `TestPanel`
// passes straight through to the card. Structurally compatible only because
// the field is optional.
// Backend contract: `backend/src/harness/tools/ask_user.py` module docstring.
export interface AskUserOption {
  id: string;
  label: string;
  value: string;
}
export interface AskUserQuestion {
  question: string;
  options: AskUserOption[];
  allow_other: boolean;
  multi_select: boolean;
}

/** Batched payload (ADR-0008) — a length-1 batch is the old single card. */
export interface AskUserPayload {
  type: "ask_user";
  request_id: string;
  agent: string;
  agent_id: string;
  /** Dispatch that raised this ask, stamped by `subagent_dispatch._tag_payload`.
   *  `request_id` hashes only the questions, so two agents asking the same
   *  thing collide; `call_id` is unique per dispatch. */
  call_id?: string;
  questions: AskUserQuestion[];
  rationale?: string;
}

/** Pre-batch payload shape (ADR-0007). Only ever seen when the backend is
 * older than this bundle — rendered as a "restart required" notice, never
 * as an interactive card (its resume contract differs). */
export interface AskUserPayloadV1 {
  type: "ask_user";
  request_id: string;
  agent: string;
  agent_id: string;
  question: string;
  options: AskUserOption[];
  allow_other: boolean;
  multi_select: boolean;
  rationale?: string;
}

export type AskUserAnswer = { selected: string[]; other?: string };

/** Sentinel option ids — a protocol contract with `harness.tools.ask_user`.
 *  Declared once: three copies meant a backend rename could break the panel's
 *  skip rendering while the card kept working. */
export const ASK_SKIP_ID = "__skip__";
export const ASK_OTHER_ID = "other";

/**
 * Human-readable echo of one answer: the option labels the person picked.
 * Shared by the card's answered summary and the Activity Panel's Q&A block.
 */
export function askAnswerLabel(
  q: AskUserQuestion,
  selected: string[],
  other?: string,
): string {
  if (selected.length === 0 || selected.includes(ASK_SKIP_ID)) return "skipped";
  return selected
    .map((id) =>
      id === ASK_OTHER_ID
        ? other?.trim() || "Other"
        : (q.options.find((o) => o.id === id)?.label ?? id),
    )
    .join(", ");
}

/** Defensively coerce a `questions` array off the wire or out of a checkpoint. */
export function coerceAskQuestions(raw: unknown): AskUserQuestion[] {
  if (!Array.isArray(raw)) return [];
  const out: AskUserQuestion[] = [];
  for (const q of raw) {
    if (!q || typeof q !== "object") continue;
    const o = q as Record<string, unknown>;
    if (typeof o.question !== "string") continue;
    out.push({
      question: o.question,
      options: Array.isArray(o.options)
        ? (o.options as AskUserOption[])
        : [],
      allow_other: o.allow_other === true,
      multi_select: o.multi_select === true,
    });
  }
  return out;
}
export type AskUserResume = { answers: AskUserAnswer[] };
export type TestAgentResponse =
  | { kind: "content"; content: string; elapsed_ms: number }
  | { kind: "ask_user"; payload: AskUserPayload; elapsed_ms: number }
  | { kind: "interrupt"; payload: unknown; elapsed_ms: number };
export const testAgent = (body: TestAgentRequest) =>
  call<TestAgentResponse>("/agents/test", {
    method: "POST",
    body: JSON.stringify(body),
  });

// ---- AI-assisted authoring ------------------------------------------------
// One-shot calls that draft fields from a rough description, on the owner's
// default catalog model. Errors surface via the thrown Error in `call`.

export interface GenerateAgentPromptResponse {
  description: string;
  system_prompt: string;
}
export const generateAgentPrompt = (body: { name?: string; description: string }) =>
  call<GenerateAgentPromptResponse>("/generate/agent-prompt", {
    method: "POST",
    body: JSON.stringify(body),
  });

export interface GenerateSkillResponse {
  name: string;
  description: string;
  body: string;
}
export const generateSkill = (body: { description: string }) =>
  call<GenerateSkillResponse>("/generate/skill", {
    method: "POST",
    body: JSON.stringify(body),
  });

// ---- Skills ---------------------------------------------------------------

export interface Skill {
  id: string;
  owner_id: string;
  name: string;
  description: string;
  version: string;
  body?: string;
  assets?: Record<string, string>;
}

export const listSkills = () => call<Skill[]>("/skills");
export const getSkill = (id: string) => call<Skill>(`/skills/${id}`);
export const createSkill = (body: {
  name: string;
  description: string;
  version: string;
  body: string;
  assets?: Record<string, string>;
}) => call<Skill>("/skills", { method: "POST", body: JSON.stringify(body) });
export const updateSkill = (
  id: string,
  body: {
    name: string;
    description: string;
    version: string;
    body: string;
    // Omit `assets` to leave existing assets untouched (body-only save);
    // send {} to clear them, or a map to replace them. See ADR-0011.
    assets?: Record<string, string>;
  },
) => call<Skill>(`/skills/${id}`, { method: "PATCH", body: JSON.stringify(body) });
export const deleteSkill = (id: string) =>
  call<{ deleted: string }>(`/skills/${id}`, { method: "DELETE" });

// ---- Per-agent attachments -----------------------------------------------

export const listAgentSkills = (id: string) =>
  call<Array<{ id: string; name: string; description: string; version: string; load_mode: "always" | "discoverable" }>>(
    `/agents/${id}/skills`,
  );
export const attachSkill = (
  id: string,
  body: { agent_id: string; skill_id: string; load_mode: "always" | "discoverable" },
) => call<unknown>(`/agents/${id}/skills`, { method: "POST", body: JSON.stringify(body) });
export const detachSkill = (id: string, skillId: string) =>
  call<unknown>(`/agents/${id}/skills/${skillId}`, { method: "DELETE" });

export interface AgentMcp {
  id: string;
  agent_id: string;
  name: string;
  url: string;
  has_auth_token: boolean;
  enabled: boolean;
}
export const listAgentMcps = (id: string) => call<AgentMcp[]>(`/agents/${id}/mcps`);
export const addAgentMcp = (
  id: string,
  // auth_token is write-only; the response carries has_auth_token, not the token.
  body: { name: string; url: string; enabled: boolean; auth_token?: string | null },
) => call<AgentMcp>(`/agents/${id}/mcps`, { method: "POST", body: JSON.stringify(body) });
export const removeAgentMcp = (id: string, mcpId: string) =>
  call<unknown>(`/agents/${id}/mcps/${mcpId}`, { method: "DELETE" });

export const listAgentTools = (id: string) =>
  call<Array<{ tool_name: string; config: Json }>>(`/agents/${id}/tools`);
export const attachTool = (id: string, body: { tool_name: string; config?: Json }) =>
  call<unknown>(`/agents/${id}/tools`, { method: "POST", body: JSON.stringify(body) });
export const detachTool = (id: string, toolName: string) =>
  call<unknown>(`/agents/${id}/tools/${toolName}`, { method: "DELETE" });

export interface SubSubagent {
  name: string;
  description: string;
  system_prompt: string;
  tools: string[];
}
export const listSubSubagents = (id: string) =>
  call<SubSubagent[]>(`/agents/${id}/sub-subagents`);
export const createSubSubagent = (id: string, body: SubSubagent) =>
  call<SubSubagent>(`/agents/${id}/sub-subagents`, {
    method: "POST",
    body: JSON.stringify(body),
  });
export const updateSubSubagent = (
  id: string,
  name: string,
  body: Partial<Omit<SubSubagent, "name">>,
) =>
  call<{ agent_id: string; name: string }>(
    `/agents/${id}/sub-subagents/${encodeURIComponent(name)}`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
export const deleteSubSubagent = (id: string, name: string) =>
  call<{ deleted: string }>(
    `/agents/${id}/sub-subagents/${encodeURIComponent(name)}`,
    { method: "DELETE" },
  );

// ---- Settings / catalogs --------------------------------------------------

export interface SupervisorSettings {
  user_id: string;
  supervisor_model: string;
  routing_prompt: string;
  updated_at: string;
}
export const getSupervisorSettings = () =>
  call<SupervisorSettings>("/settings/supervisor");
export const updateSupervisorSettings = (body: Partial<SupervisorSettings>) =>
  call<SupervisorSettings>("/settings/supervisor", {
    method: "PATCH",
    body: JSON.stringify(body),
  });

export interface ProviderInfo {
  id: string;
  name: string;
  configured: boolean;
  models: string[];
  /** True on the provider chosen at install time (HARNESS_SUPERVISOR_MODEL). */
  is_default?: boolean;
  /** The install-time model preference; also listed first in `models`. */
  default_model?: string;
  /** Whether extended thinking can be switched on for agents on this provider.
   *  Comes from `subagent_factory.REASONING_PROVIDERS` — the same fact the
   *  dispatch acts on, so the form cannot offer a toggle that does nothing. */
  supports_reasoning?: boolean;
}
export const listProviders = () => call<ProviderInfo[]>("/providers");
export const listBuiltinTools = () =>
  call<Array<{ name: string; description: string }>>("/tools/builtin");

// ---- Model catalog (the `models` table) -----------------------------------
// API keys are write-only: never returned, only `has_key`.

export interface ModelEntry {
  id: string;
  provider: string;
  model: string;
  enabled: boolean;
  is_default: boolean;
  has_key: boolean;
  /** Ollama only: "local" | "cloud". */
  deployment?: string | null;
  /** Ollama cloud / custom endpoint (not a secret). */
  base_url?: string | null;
}
export interface ModelWrite {
  provider: string;
  model: string;
  api_key?: string;
  enabled?: boolean;
  deployment?: string | null;
  base_url?: string | null;
}
export const listModels = () => call<ModelEntry[]>("/models");
export const createModel = (body: ModelWrite) =>
  call<ModelEntry>("/models", { method: "POST", body: JSON.stringify(body) });
export const updateModel = (
  id: string,
  body: { enabled?: boolean; api_key?: string; is_default?: boolean; deployment?: string | null; base_url?: string | null },
) => call<ModelEntry>(`/models/${id}`, { method: "PATCH", body: JSON.stringify(body) });
export const deleteModel = (id: string) =>
  call<{ deleted: string }>(`/models/${id}`, { method: "DELETE" });

// Verify a provider/model/key live before saving (test-before-save).
export interface ProbeResult {
  ok: boolean;
  status: "valid" | "rejected" | "unreachable";
  detail?: string;
}
export const testProvider = (
  provider: string,
  body: { api_key?: string; model?: string; deployment?: string; base_url?: string },
) =>
  call<ProbeResult>(`/providers/${encodeURIComponent(provider)}/test`, {
    method: "POST",
    body: JSON.stringify(body),
  });
// List models an endpoint reports (Ollama /api/tags). Empty ⇒ free-text entry.
export const listProviderModels = (
  provider: string,
  body: { deployment?: string; base_url?: string; api_key?: string },
) =>
  call<{ models: string[] }>(`/providers/${encodeURIComponent(provider)}/available-models`, {
    method: "POST",
    body: JSON.stringify(body),
  });

// ---- Threads (harness-scoped) ---------------------------------------------

export interface ThreadSummary {
  thread_id: string;
  metadata: Json;
  created_at: string;
  updated_at: string;
}
export const listThreads = () => call<ThreadSummary[]>("/harness/threads");
export const deleteThread = (threadId: string) =>
  call<{ deleted: string; cascaded: string[] }>(`/harness/threads/${threadId}`, { method: "DELETE" });

// Branching/time-travel is now driven entirely by the LangGraph SDK's
// `useStream({ fetchStateHistory: true })` + `getMessagesMetadata()` +
// `setBranch()`. The custom /siblings and /fork endpoints were removed
// because branches live as checkpoint forks INSIDE one thread — not as
// sibling threads with parent_thread_id metadata.
// See https://docs.langchain.com/oss/javascript/langchain/frontend/branching-chat
export const titleThread = (threadId: string, message: string) =>
  call<{ thread_id: string; title: string }>(
    `/harness/threads/${threadId}/title`,
    { method: "POST", body: JSON.stringify({ message }) },
  );

export interface StaleAgent {
  agent_id: string;
  name: string;
  snapshotted_version: number;
  current_version: number;
}
export interface ThreadAgentVersions {
  stale: boolean;
  stale_agents: StaleAgent[];
}
export const threadAgentVersions = (threadId: string) =>
  call<ThreadAgentVersions>(`/harness/threads/${threadId}/agent_versions`);
