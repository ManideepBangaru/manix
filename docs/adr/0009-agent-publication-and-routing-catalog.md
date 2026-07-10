# ADR-0009: Publish agent configurations into the routing catalog

**Status:** Accepted  
**Date:** 2026-07-10

## Context

The frontend can create and edit specialist configurations, while the
Supervisor builds a routing catalog from database rows. Treating every saved
row as immediately routable made half-written prompts and incomplete
descriptions eligible for production dispatch. Attachment edits also needed to
invalidate the compiled worker and the Supervisor catalog together.

## Decision

Agent configuration now has an explicit lifecycle:

```mermaid
stateDiagram-v2
    [*] --> draft: create
    draft --> draft: edit / attachment change
    draft --> published: publish
    published --> draft: edit / unpublish
    published --> published: no-op publish
```

The control plane stores `publication_state`, `published_version`,
`published_at`, and a JSON `routing_profile` (`use_when`, `avoid_when`, and
examples). New agents are drafts. Publishing validates the routing-critical
fields and promotes the current config version. The Supervisor and its
routing preview endpoint include only published, enabled agents and render the
routing profile alongside the description.

Any config or attachment mutation increments `agent_configs.version`, marks
the row draft, and invalidates both the worker cache and Supervisor cache.
Publishing or unpublishing invalidates both caches as well. Existing rows are
backfilled as published by migration 004 so the change is non-breaking for the
current solo deployment.

Subagent dispatch now has a bounded 180-second wall-clock budget. Provider
errors and timeouts become typed failed results for that specialist, allowing
parallel siblings to finish; LangGraph HITL interrupts continue to bubble as
control flow and are never converted to failures. The final answer remains
verbatim specialist output, with failure text only when a specialist actually
failed.

## Consequences

- Draft work is testable in the agent editor but cannot be selected by routing.
- The routing catalog is smaller and more intentional, at the cost of one
  explicit publish action.
- A published agent must be republished after edits; this makes rollout and
  rollback visible instead of silently changing live behavior.
- The current version counter still provides cache invalidation. Strict,
  immutable historical replay with an `agent_config_versions` table remains
  deferred as documented in `DEFERRED.md`.
