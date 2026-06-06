/**
 * Pure decision logic for the chat empty-state, kept free of React and `@/`
 * path aliases so it's directly unit-testable under vitest (no alias config
 * needed).
 *
 * "Usable provider" excludes Ollama — kept deliberately in sync with the
 * backend autoseed rule in `harness/seed.py`: `/providers` reports Ollama as
 * always-configured, but we can't tell whether a local model is pulled, so an
 * Ollama-only install is steered to create its agent explicitly rather than
 * told everything is ready.
 */

export type GateKind = "loading" | "no-provider" | "no-agents" | "ready";

export function decideGate(
  agentCount: number,
  providers: { id: string; configured: boolean }[],
): Exclude<GateKind, "loading"> {
  if (agentCount > 0) return "ready";
  const hasCloudProvider = providers.some(
    (p) => p.configured && p.id !== "ollama",
  );
  return hasCloudProvider ? "no-agents" : "no-provider";
}
