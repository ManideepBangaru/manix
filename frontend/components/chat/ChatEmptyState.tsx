"use client";

/**
 * Empty-state for a fresh chat. Decides between three things:
 *
 *  1. **No cloud provider configured** → onboarding card telling the user to
 *     set a provider key in `.env` and restart. (Ollama is intentionally NOT
 *     counted as a configured provider here — it mirrors the backend autoseed
 *     decision in `harness/seed.py`: we can't verify at boot that a local
 *     model is pulled, so an Ollama-only install should explicitly create its
 *     own agent rather than be told everything is ready.)
 *  2. **A provider is configured but there are zero agents** → onboarding card
 *     with a CTA to create the first agent. (Rare once autoseed runs, but
 *     covers autoseed-disabled and Ollama-only installs.)
 *  3. **At least one agent exists** → the aspirational suggestions hero.
 *
 * The component holds its render until `listAgents`/`listProviders` resolve so
 * the aspirational hero never flashes before swapping to an onboarding card.
 */

import { useEffect, useState } from "react";
import { listAgents, listProviders } from "@/lib/control-plane";
import { Icons } from "@/components/icons";
import { decideGate, type GateKind } from "./chatEmptyState.logic";

type Gate = { kind: GateKind };

export function ChatEmptyState() {
  const [gate, setGate] = useState<Gate>({ kind: "loading" });

  useEffect(() => {
    let cancelled = false;
    Promise.all([listAgents(), listProviders()])
      .then(([agents, providers]) => {
        if (cancelled) return;
        setGate({ kind: decideGate(agents.length, providers) });
      })
      .catch(() => {
        // Control plane unreachable — fall back to the aspirational hero
        // rather than blocking the user behind a setup card we can't verify.
        if (!cancelled) setGate({ kind: "ready" });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (gate.kind === "loading") {
    // Reserve the vertical space so the composer doesn't jump when the real
    // content lands. No spinner — the resolve is typically sub-100ms.
    return <div className="rf-empty" aria-hidden />;
  }
  if (gate.kind === "no-provider") return <OnboardingNoProvider />;
  if (gate.kind === "no-agents") return <OnboardingNoAgents />;
  return <SuggestionsHero />;
}

function OnboardingNoProvider() {
  return (
    <div className="rf-empty">
      <div className="rf-empty-hero">
        <div className="rf-empty-icon">
          <Icons.Sparkle size={26} />
        </div>
        <h1>Almost there — add a provider key</h1>
        <p className="sub">
          Manix needs at least one LLM provider before it can do anything.
        </p>
      </div>
      <div className="rf-onboard-card">
        <ol className="rf-onboard-steps">
          <li>
            Open <code>.env</code> and set one of{" "}
            <code>ANTHROPIC_API_KEY</code>, <code>OPENAI_API_KEY</code>, or{" "}
            <code>GOOGLE_API_KEY</code>.
          </li>
          <li>
            Restart the backend (<code>docker compose up</code>). On first boot
            with a key set, Manix seeds a ready-to-use assistant automatically.
          </li>
        </ol>
        <p className="rf-onboard-note">
          Running local models only? Skip the key, then{" "}
          <a href="/agents">create an agent</a> and pick <strong>Ollama</strong>.
        </p>
      </div>
    </div>
  );
}

function OnboardingNoAgents() {
  return (
    <div className="rf-empty">
      <div className="rf-empty-hero">
        <div className="rf-empty-icon">
          <Icons.Sparkle size={26} />
        </div>
        <h1>Create your first agent</h1>
        <p className="sub">
          The supervisor routes every message to one of your agents — you need
          at least one before you can chat.
        </p>
      </div>
      <div className="rf-onboard-card rf-onboard-card--cta">
        <p>
          Give it a name, a provider/model, and a short description of what it
          does. The supervisor uses that description to decide when to route to
          it.
        </p>
        <a href="/agents" className="rf-onboard-btn">
          <Icons.Plus size={15} />
          New agent
        </a>
      </div>
    </div>
  );
}

function SuggestionsHero() {
  const suggestions = [
    { icon: Icons.Tool, title: "Trace a backend regression", sub: "Engineer reads the repo, follows the call graph, proposes a patch." },
    { icon: Icons.Stack, title: "Query the warehouse", sub: "Analyst opens a read-only session, writes SQL, charts the result." },
    { icon: Icons.Sparkle, title: "Research a topic with citations", sub: "Researcher does the deep web reads. You get a summary with footnotes." },
    { icon: Icons.Paper, title: "Draft an internal doc", sub: "Writer turns your notes into a structured first draft with sections." },
  ];
  return (
    <div className="rf-empty">
      <div className="rf-empty-hero">
        <div className="rf-empty-icon">
          <Icons.Sparkle size={26} />
        </div>
        <h1>What should we work on?</h1>
        <p className="sub">The supervisor will pick a subagent and brief them. You stay in the loop and approve anything risky.</p>
      </div>
      <div className="rf-suggest-grid">
        {suggestions.map((s) => (
          <div key={s.title} className="rf-suggest">
            <span className="rf-suggest-icon"><s.icon size={14} /></span>
            <span>
              <span className="title">{s.title}</span>
              <div className="sub">{s.sub}</div>
            </span>
          </div>
        ))}
      </div>
      <div className="rf-empty-foot">
        <span>Manix routes to your subagents</span>
        <span className="dotsep" />
        <span><kbd>⌘K</kbd> for everything</span>
      </div>
    </div>
  );
}
