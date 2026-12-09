# Execution handoff

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

## Prepare a portable execution handoff

Use this same-day read-only procedure when a collaborator needs enough current shared context to take over one bounded Linear item. It assembles a concrete handoff in the conversation; it does not add a server operation, persist private source bodies, or authorize a shared write.

If the user wants the durable Linear issue or its execution document created or repaired, use the sibling `linear-agent-pickup` skill instead. Keep this procedure read-only when the requested deliverable is only the conversational packet.

1. Read the exact Linear item and its containing project with the native Linear connector. Resolve the current owner, status, priority, due date, and dependencies from provider read-back rather than a local brief. When implementation already exists, also read the current repository, branch, pull request, and verification state from the authoritative repository/provider. Verify that the collaborator has effective access to every repository, design file, document, and environment required by the first action.
2. Check for an ownership collision before gathering more context. If another person owns or is actively executing the item, or a dependency gives a conflicting mandate, stop and report the collision; do not imply transfer or parallel execution.
3. Read only the versioned source evidence needed to execute and verify this item. Name unavailable evidence and permission gaps instead of filling them in from memory. Treat matching key documents as authoritative source candidates and name them under Evidence. For design work, resolve the authoritative file and frame before calling the packet ready. For code work, pin an exact remote baseline or current descendant and name the behavioral test seams.
4. Put context that does not fit cleanly in Linear into an accessible durable handoff linked from the issue. The durable handoff, issue, and authoritative providers must be sufficient without a private Merlin database, local-only path, or raw meeting transcript. Include fixed product/data/privacy boundaries, dependencies, a bounded work budget or stop condition, reproducible fixtures for states one account cannot produce, and synthetic/redacted evidence rules when real-account data is involved. If the issue is insufficient and no accessible durable handoff exists, stop and request a separately authorized write; this read-only procedure cannot create or repair one.
5. Return one portable packet with these exact labels: **Outcome**, **Acceptance**, **Evidence**, **Authority**, **Permitted writes**, **Verification**, and **Next action**. Under Authority, name who can decide and who currently owns execution. Under Permitted writes, state the exact provider objects and fields the collaborator may change, or `None` when the handoff is read-only.
6. Run a cold-start gate before calling the packet ready: a fresh agent must be able to identify why the work exists, where to start, authoritative sources, locked decisions, allowed writes, deliverable, verification, stop conditions, and the first bounded action without asking for the source conversation. If any answer is missing, improve the durable packet and repeat the gate.
7. Keep the next action small enough to perform without rediscovering the decision. State what provider read-back will prove completion and where durable evidence should be attached.

Do not call a Merlin write tool or a native connector mutation while preparing the handoff. If the owner, mandate, permitted write set, or acceptance evidence is ambiguous, stop for a human decision.
