/**
 * Form state → API shape for the reasoning fields.
 *
 * Extracted so the two rules that are easy to get wrong are testable without
 * mounting the form:
 *
 *  - The budget is a **string** in form state, because a half-typed number is
 *    not a number. The API wants an int or null.
 *  - The flag is forced off on a provider `subagent_factory` has no mapping
 *    for. Otherwise switching an agent from Anthropic to Ollama leaves a
 *    toggle saved as on that the dispatch ignores — worse than it being off,
 *    because the UI then claims a capability that is not there.
 */
export function reasoningPayload(
  providerSupportsReasoning: boolean,
  enabled: boolean,
  budget: string,
): { reasoning_enabled: boolean; reasoning_budget: number | null } {
  const on = providerSupportsReasoning && enabled;
  return {
    reasoning_enabled: on,
    reasoning_budget: on && budget !== "" ? Number(budget) : null,
  };
}
