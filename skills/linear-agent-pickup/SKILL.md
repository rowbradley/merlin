---
name: linear-agent-pickup
description: Prepare or audit an existing Linear issue for reliable human-to-agent pickup using a concise human-readable issue and, only when needed, one linked execution document. Use after provider read-back of a context-derived issue or when a user asks whether an issue is agent-ready, asks to prep, hand off, or delegate it, requests a human-first and agent-ready format, or wants to apply the issue standard. Do not use for ordinary status or priority edits, creating brand-new work before it exists, or executing the implementation itself.
---

# Linear Agent Pickup

Apply the human-brief-plus-agent-pickup standard without turning the issue into a miniature implementation plan.

## Read the standard and target

1. Reuse the current task's provider-backed read of a configured team standard, or its read of the bundled default, when available. Otherwise select and read the applicable standard now. If the user's Merlin key documents include one whose purpose names it as the issue standard for the target team, read it with the native connector and follow it. Otherwise follow the bundled [Issue standard — human brief + agent pickup](references/issue-standard.md). Never stop merely because no team standard is configured. If a configured team standard is unreadable, report the gap and stop instead of reconstructing it from memory or silently using the bundled default.
2. Read the exact issue, containing project, existing issue documents, comments, relations, owner, status, priority, and due date with native Linear tools.
3. Resolve implementation sources only when they affect the first action. For code work, pin an exact remotely accessible repository baseline and name the relevant behavioral seams. Resolve the repository owner before GitHub reads and follow the host's configured account route. A repository-level 404 from a connector whose authenticated identity does not match that route is an identity mismatch: retry the exact repository read through the mapped account before checking the branch, commit, or file. Do not depend on a local-only commit, private agent state, or raw transcript.
4. Check for an ownership or authority collision. Stop for a human decision if another person is actively executing the issue, an unresolved product decision blocks the first action, or the requested handoff conflicts with a current source of truth.

## Choose the smallest useful shape

Write people as actors. Describe an installation, environment, account, workspace, or data as the object being migrated or updated. Never describe a person as being migrated, transferred, or moved.

Keep the issue description as the human layer:

- **Outcome:** one or two sentences describing the result.
- **Decision:** the current product choice and why; include superseded decisions only when they could mislead execution. List open decisions or questions that affect the work, who can decide them when known, and what they block.
- **Acceptance:** short, observable behavior or deliverables.
- **Scope and stop:** exclusions, first usable checkpoint, budget, and stop condition.
- **Agent pickup:** authority, baseline, first action, execution-packet link, and highest-signal verification.

Do not create an execution document when those five pickup lines are sufficient.

Create or update exactly one issue document when the work crosses sessions, sources, repositories, or non-obvious product, technical, privacy, or verification boundaries. Use these exact headings:

- **Outcome**
- **Acceptance**
- **Evidence**
- **Authority**
- **Permitted writes**
- **Verification**
- **Next action**

Keep raw notes, repeated repository instructions, speculative subtasks, and status diaries out of both surfaces. Link shared authority instead of copying it. Use comments only for an actual delegation instruction, a material decision delta, or verified completion read-back.

## Run the cold-start gate

Before proposing a write, verify that a fresh assignee can identify without the source conversation:

1. why the work exists;
2. the current product decision, relevant open decisions or questions, and what they block;
3. the required result;
4. accessible authoritative sources and remote baseline;
5. allowed and excluded changes;
6. first action, budget, verification, and stop condition.

If the issue depends on inaccessible evidence or contradictory authority, label the gap and do not call it pickup-ready.

## Preview and apply shared changes

1. Present the exact issue-description change and any document create/update in human-readable form. State what will remain unchanged. Do not make the user approve an opaque identifier.
2. Stop for explicit approval unless the user has already approved that exact content and target in the current conversation.
3. Re-read the issue and document immediately before mutation. If a material field or source changed, revise the preview and ask again.
4. Apply only the approved fields with native Linear tools. Do not change owner, status, priority, due date, labels, project, relations, or delegation unless explicitly included.
5. Read the issue and document back. Report the result as unknown on a connector error or mismatch; re-read before retrying.
6. When invoked through Merlin, save only a concise working record containing the durable decision, verified provider links, remaining gap, and next action. Keep source bodies out of Merlin state.

Do not add a delegation comment or delegate the issue unless the user separately asks. Preparing an issue for pickup is not the same as starting the work.
