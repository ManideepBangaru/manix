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
  clarification_mode: "off" | "when_needed" | "calibration_first" | "always_confirm";
  subagent_enabled: boolean;
  version: number;
  publication_state: "draft" | "published";
  published_version: number;
  published_at: string | null;
  routing_profile: {
    use_when?: string;
    avoid_when?: string;
    examples?: string[];
  };
  created_at: string;
  updated_at: string;
}

export const listAgents = () => call<Agent[]>("/agents");
export const getAgent = (id: string) => call<Agent>(`/agents/${id}`);
export const createAgent = (body: Partial<Agent>) =>
  call<Agent>("/agents", { method: "POST", body: JSON.stringify(body) });
export const updateAgent = (id: string, body: Partial<Agent>) =>
  call<Agent>(`/agents/${id}`, { method: "PATCH", body: JSON.stringify(body) });
export const deleteAgent = (id: string) =>
  call<{ deleted: string }>(`/agents/${id}`, { method: "DELETE" });
export const publishAgent = (id: string) =>
  call<Agent>(`/agents/${id}/publish`, { method: "POST" });
export const unpublishAgent = (id: string) =>
  call<Agent>(`/agents/${id}/unpublish`, { method: "POST" });

export interface RoutingPreviewResponse {
  message: string;
  plan: {
    mode: "chitchat" | "delegate";
    rationale: string;
    stages: Array<Array<{
      agent_name: string;
      task: string;
      depends_on_stages: number[];
    }>>;
  };
  published_agents: Array<{
    name: string;
    description: string;
    routing_profile: Record<string, unknown>;
  }>;
  unknown_agents: string[];
}
export const previewRouting = (message: string, agentId?: string) =>
  call<RoutingPreviewResponse>("/routing/preview", {
    method: "POST",
    body: JSON.stringify({ message, agent_id: agentId }),
  });

export interface TestAgentRequest {
  agent_id?: string;
  provider: string;
  model: string;
  model_params?: Json;
  system_prompt: string;
  message: string;
}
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
export interface AskUserPayload {
  type: "ask_user";
  request_id: string;
  agent: string;
  agent_id: string;
  questions: AskUserQuestion[];
  rationale?: string;
}
export type TestAgentResponse =
  | { kind: "content"; content: string; elapsed_ms: number }
  | { kind: "ask_user"; payload: AskUserPayload; elapsed_ms: number }
  | { kind: "interrupt"; payload: unknown; elapsed_ms: number };
export const testAgent = (body: TestAgentRequest) =>
  call<TestAgentResponse>("/agents/test", {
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
  folder_path: string;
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
export const updateSkill = (id: string, body: Partial<Skill> & { body: string }) =>
  call<Skill>(`/skills/${id}`, { method: "PATCH", body: JSON.stringify(body) });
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
  auth_secret_ref: string | null;
  enabled: boolean;
}
export const listAgentMcps = (id: string) => call<AgentMcp[]>(`/agents/${id}/mcps`);
export const addAgentMcp = (id: string, body: Omit<AgentMcp, "id" | "agent_id">) =>
  call<AgentMcp>(`/agents/${id}/mcps`, { method: "POST", body: JSON.stringify(body) });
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
}
export const listProviders = () => call<ProviderInfo[]>("/providers");
export const listBuiltinTools = () =>
  call<Array<{ name: string; description: string }>>("/tools/builtin");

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
export const threadHistory = (threadId: string) =>
  call<Array<{ checkpoint_id: string | null; messages: { type: string; content: string }[]; created_at?: string; next: string[] }>>(
    `/harness/threads/${threadId}/history`,
  );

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
