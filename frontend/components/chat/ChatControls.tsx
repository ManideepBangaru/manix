"use client";

import { Icons } from "@/components/icons";

export interface ProviderModels {
  id: string;
  name: string;
  models: string[];
}

interface Props {
  /** Enabled agent names (subagent_enabled). */
  agents: string[];
  /** "auto" or an agent name. */
  forcedAgent: string;
  onForcedAgent: (v: string) => void;
  /** Configured providers with their enabled models. */
  providers: ProviderModels[];
  /** "" when no override (run on the default / agent's own model). */
  overrideProvider: string;
  overrideModel: string;
  /** ("", "") clears the override. */
  onModel: (provider: string, model: string) => void;
}

// Model selections are encoded as JSON `[provider, model]` on the <option>
// value so the (provider, model) pair round-trips unambiguously — the same
// model string can exist under two providers (e.g. an OpenAI-compatible
// proxy), and the backend resolves by both.
function encodeModel(provider: string, model: string): string {
  return provider && model ? JSON.stringify([provider, model]) : "";
}

/**
 * Composer controls: force a specific agent (or auto-route) and optionally
 * override the model for the turn. State is owned by `Chat.tsx` and applied
 * per-message via `config.configurable`; nothing is persisted.
 */
export function ChatControls({
  agents,
  forcedAgent,
  onForcedAgent,
  providers,
  overrideProvider,
  overrideModel,
  onModel,
}: Props) {
  const modelValue = encodeModel(overrideProvider, overrideModel);
  const hasModels = providers.some((p) => p.models.length > 0);

  return (
    <div className="rf-ctrls">
      <label className="rf-ctrl-chip" title="Route this turn to a specific agent, or let the supervisor decide">
        <Icons.Sparkle size={11} />
        <select
          value={forcedAgent}
          onChange={(e) => onForcedAgent(e.target.value)}
          aria-label="Agent routing"
        >
          <option value="auto">auto-route</option>
          {agents.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
        <Icons.ChevronD size={11} />
      </label>

      {hasModels ? (
        <label className="rf-ctrl-chip" title="Run this turn on a specific model instead of the default">
          <Icons.Stack size={11} />
          <select
            value={modelValue}
            onChange={(e) => {
              if (!e.target.value) {
                onModel("", "");
                return;
              }
              const [provider, model] = JSON.parse(e.target.value) as [string, string];
              onModel(provider, model);
            }}
            aria-label="Model override"
          >
            <option value="">default model</option>
            {providers.map((p) => (
              <optgroup key={p.id} label={p.name}>
                {p.models.map((m) => (
                  <option key={`${p.id}:${m}`} value={encodeModel(p.id, m)}>
                    {m}
                  </option>
                ))}
              </optgroup>
            ))}
          </select>
          <Icons.ChevronD size={11} />
        </label>
      ) : null}
    </div>
  );
}
