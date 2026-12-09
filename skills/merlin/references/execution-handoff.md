# Execution handoff

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

## Prepare a portable execution handoff

Read-only procedure for assembling a same-day conversational handoff for one bounded Linear item (never call a Merlin or connector write; use sibling `linear-agent-pickup` to create or repair durable Linear issues or execution documents).

1. Read the Linear issue, project, owner, status, priority, due date, and dependencies natively (not from a local brief). When implementation exists, also read repo, branch, PR, and verification state, and verify collaborator access to every repo, design file, document, and environment required by the first action.
2. Check for ownership collisions first: if another person owns or is executing the item, or a dependency conflicts, stop and report the collision without implying transfer or parallel execution.
3. Read only the versioned evidence needed to execute and verify; name unavailable evidence and permission gaps instead of inferring. Treat matching key documents as authoritative source candidates and cite them under Evidence. Pin the authoritative file/frame for design work, or an exact remote baseline/descendant and behavioral test seams for code.
4. Context that does not fit cleanly in Linear belongs in an accessible linked durable handoff (sufficient without private Merlin state, local paths, or raw transcripts) covering product/data/privacy boundaries, dependencies, work budget/stop condition, reproducible fixtures, and synthetic/redacted evidence rules. If the issue is insufficient and no durable handoff exists, stop and request a separately authorized write.
5. Return one packet with exact labels: **Outcome**, **Acceptance**, **Evidence**, **Authority** (decider and current execution owner), **Permitted writes** (exact objects/fields or `None`), **Verification**, and **Next action** (small enough to run without rediscovering the decision, naming completion read-back and where to attach durable evidence).
6. Run a cold-start gate before calling the packet ready: a fresh agent must see why it exists, where to start, authoritative sources, locked decisions, allowed writes, deliverable, verification, stop conditions, and first bounded action without the source conversation; refine and re-gate if anything is missing. Stop for a human decision if owner, mandate, permitted writes, or acceptance evidence is ambiguous.
