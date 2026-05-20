export const NOW = new Date("2026-05-11T15:30:00");
export const hoursAgo = (h: number) => new Date(NOW.getTime() - h * 3600_000);
export const daysAgo = (d: number) => new Date(NOW.getTime() - d * 86400_000);

export type Thread = {
  id: string;
  title: string;
  updated: Date;
  branch: boolean;
  parent?: string;
  unread?: boolean;
};

export const THREADS: Thread[] = [
  { id: "t_9f2a31b8c4d5e6f7", title: "Audit billing webhook idempotency", updated: hoursAgo(0.3), branch: false, unread: false },
  { id: "t_a1b2c3d4e5f6a7b8", title: "Draft retro for Q1 incident", updated: hoursAgo(1.2), branch: false },
  { id: "t_5e6f7a8b9c0d1e2f", title: "Compare Postgres pgvector vs Qdrant", updated: hoursAgo(3.8), branch: true, parent: "Vector store research" },
  { id: "t_3d4e5f6a7b8c9d0e", title: "Generate migration for users.role", updated: hoursAgo(6.1), branch: false },
  { id: "t_b8a7c6d5e4f3a2b1", title: "Renovate config for monorepo", updated: hoursAgo(20), branch: false },
  { id: "t_c7d6e5f4a3b2c1d0", title: "Refactor auth middleware", updated: daysAgo(1.1), branch: false },
  { id: "t_d6e5f4a3b2c1d0e9", title: "Onboarding email copy review", updated: daysAgo(1.9), branch: false },
  { id: "t_e5f4a3b2c1d0e9f8", title: "RAG eval harness — baseline", updated: daysAgo(3.2), branch: true, parent: "RAG eval harness" },
  { id: "t_f4a3b2c1d0e9f8a7", title: "Cost dashboard SQL", updated: daysAgo(5.5), branch: false },
  { id: "t_a3b2c1d0e9f8a7b6", title: "Llama 3.3 vs Haiku benchmarks", updated: daysAgo(8), branch: false },
  { id: "t_b2c1d0e9f8a7b6c5", title: "Slack ingestor crons", updated: daysAgo(12), branch: false },
];

export type Agent = {
  id: string;
  name: string;
  provider: string;
  model: string;
  version: number;
  enabled: boolean;
  hitl: boolean;
  description: string;
};

export const AGENTS: Agent[] = [
  { id: "a_sup", name: "Supervisor", provider: "anthropic", model: "claude-haiku-4-5", version: 7, enabled: true, hitl: false, description: "Routes user intents to the right subagent. Owns conversation memory and citation policy." },
  { id: "a_eng", name: "Engineer", provider: "anthropic", model: "claude-sonnet-4-5", version: 12, enabled: true, hitl: true, description: "Reads, writes, and reviews code. Has filesystem + shell tools with approval-required for destructive ops." },
  { id: "a_research", name: "Researcher", provider: "openai", model: "gpt-5.1", version: 4, enabled: true, hitl: false, description: "Long-context web research with citation enforcement and source diversity heuristics." },
  { id: "a_sql", name: "Analyst", provider: "anthropic", model: "claude-sonnet-4-5", version: 3, enabled: true, hitl: true, description: "Reads warehouse + writes SQL. All UPDATE/DELETE require approval." },
  { id: "a_writer", name: "Writer", provider: "openai", model: "gpt-5.1-mini", version: 9, enabled: false, hitl: false, description: "Long-form editorial — postmortems, RFCs, internal comms." },
  { id: "a_design", name: "Design Critic", provider: "anthropic", model: "claude-opus-4-1", version: 2, enabled: true, hitl: false, description: "Reviews mocks against the in-house design system. Vision-enabled." },
];

export type Skill = {
  id: string;
  name: string;
  version: number;
  description: string;
  tags: string[];
};

export const SKILLS: Skill[] = [
  { id: "s_pg", name: "postgres-introspect", version: 4, description: "Reads schema, indexes, and slow query log. Read-only.", tags: ["data"] },
  { id: "s_fs", name: "filesystem", version: 11, description: "Read/write project files with .gitignore awareness.", tags: ["dev"] },
  { id: "s_sh", name: "shell", version: 6, description: "Run shell commands with allowlist + approval gating.", tags: ["dev", "approval"] },
  { id: "s_web", name: "web-fetch", version: 8, description: "Fetch and clean a URL. Honors robots.txt.", tags: ["research"] },
  { id: "s_pdf", name: "read-pdf", version: 2, description: "Extract text + tables from PDF via Marker pipeline.", tags: ["research"] },
  { id: "s_lin", name: "linear-create-issue", version: 3, description: "Create Linear issue with team + assignee + labels.", tags: ["ops", "approval"] },
  { id: "s_sl", name: "slack-post", version: 5, description: "Post to channel. Rate-limited; needs approval for #-prod.", tags: ["ops", "approval"] },
];

export type Provider = {
  id: string;
  name: string;
  configured: boolean;
  models: string[];
};

export const PROVIDERS: Provider[] = [
  { id: "anthropic", name: "Anthropic", configured: true, models: ["claude-haiku-4-5", "claude-sonnet-4-5", "claude-opus-4-1"] },
  { id: "openai", name: "OpenAI", configured: true, models: ["gpt-5.1", "gpt-5.1-mini", "o3"] },
  { id: "google", name: "Google", configured: false, models: ["gemini-2.5-pro", "gemini-2.5-flash"] },
  { id: "groq", name: "Groq", configured: false, models: ["llama-3.3-70b"] },
];

export type Message =
  | { id: string; role: "user"; text: string; branches?: { idx: number; total: number } }
  | { id: string; role: "assistant"; agent?: string; text: string }
  | { id: string; role: "tool-call"; agent: string; tool: string; status: "ok" | "err" | "running"; args: Record<string, unknown>; result: string }
  | { id: string; role: "tool-approval"; agent: string; tool: string; summary: string; payload: string; risk: "low" | "medium" | "high" };

export const ACTIVE_THREAD: { id: string; title: string; messages: Message[] } = {
  id: "t_9f2a31b8c4d5e6f7",
  title: "Audit billing webhook idempotency",
  messages: [
    { id: "m1", role: "user", text: "Our Stripe webhook handler occasionally double-charges retries. Can you audit the idempotency story end-to-end and propose a fix?", branches: { idx: 2, total: 2 } },
    { id: "m2", role: "assistant", agent: "Supervisor", text: "I'll route this to the Engineer subagent — it has repo access and can inspect the relevant handler plus the database constraints. One moment." },
    { id: "m3", role: "tool-call", agent: "Engineer", tool: "filesystem.grep", status: "ok", args: { pattern: "stripe.*webhook", path: "services/billing" }, result: "12 matches across 4 files\nservices/billing/webhook.ts:23 …" },
    { id: "m4", role: "tool-call", agent: "Engineer", tool: "filesystem.read", status: "ok", args: { path: "services/billing/webhook.ts" }, result: "// 184 lines\nexport async function handle(req: Request) {\n  const event = stripe.webhooks.constructEvent(…)\n  …\n}" },
    { id: "m5", role: "tool-call", agent: "Engineer", tool: "postgres-introspect", status: "ok", args: { tables: ["webhook_events", "charges"] }, result: "webhook_events(id pk, stripe_id, type, processed_at)\n  indexes: PRIMARY (id)\n  ⚠ no unique constraint on stripe_id" },
    { id: "m6", role: "assistant", agent: "Engineer", text: "Found it. The handler dedupes by checking `webhook_events.stripe_id` before insert, but **there's no unique index on that column**, so two concurrent retries can both pass the existence check and both insert — then both fire the downstream charge.\n\nThree-part fix:\n\n1. Add a unique index on `webhook_events(stripe_id)`.\n2. Switch the handler to an `INSERT … ON CONFLICT DO NOTHING` and treat a 0-row result as 'already processed'.\n3. Backfill: dedupe existing duplicates with a one-shot migration.\n\nI'd like to apply the migration. Approving below." },
    {
      id: "m7", role: "tool-approval", agent: "Engineer",
      tool: "filesystem.write",
      summary: "Create migration adding unique index on webhook_events.stripe_id",
      payload: "-- migrations/20260511_uniq_webhook_stripe_id.sql\nCREATE UNIQUE INDEX CONCURRENTLY\n  idx_webhook_events_stripe_id\n  ON webhook_events (stripe_id);\n\nALTER TABLE webhook_events\n  ADD CONSTRAINT uniq_webhook_stripe_id\n  UNIQUE USING INDEX idx_webhook_events_stripe_id;",
      risk: "low",
    },
  ],
};

export function relTime(d: Date): string {
  const m = (NOW.getTime() - d.getTime()) / 60000;
  if (m < 1) return "now";
  if (m < 60) return `${Math.round(m)}m`;
  const h = m / 60;
  if (h < 24) return `${Math.round(h)}h`;
  const days = h / 24;
  if (days < 7) return `${Math.round(days)}d`;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function groupThreads(list: Thread[]) {
  const groups: Record<string, Thread[]> = { Today: [], Yesterday: [], "This week": [], Earlier: [] };
  for (const t of list) {
    const days = (NOW.getTime() - t.updated.getTime()) / 86400_000;
    if (days < 1) groups.Today.push(t);
    else if (days < 2) groups.Yesterday.push(t);
    else if (days < 7) groups["This week"].push(t);
    else groups.Earlier.push(t);
  }
  return groups;
}
