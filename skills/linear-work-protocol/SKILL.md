---
name: linear-work-protocol
description: Use whenever an agent creates or updates a Linear issue, selects backlog work, begins or resumes execution, or hands off, abandons, completes, or releases the work. Enforces human-first, cold-start-ready context for source-derived issue creation, one descriptive label, and the optional Checked out soft-checkout label.
---

# Linear Work Protocol

Apply this lightweight protocol alongside the native Linear workflow. It does not require opening or refreshing Merlin.

## Default context-derived issues to cold-start ready

When creating an issue from a conversation, task or thread, meeting, transcript, document, investigation, or other available source context, assume the future assignee will not have that source conversation. Apply this default even when the user only says “create a Linear issue” or “track this.” Do not require the user to mention delegation, handoff, agent pickup, or a cold start.

Before drafting a new issue or materially rewriting its title or description, select and read the issue standard once for the current task. If the user's Merlin key documents include one whose purpose names it as the issue standard for the target team, read it with the native connector and follow it. Otherwise follow the bundled [Issue standard — human brief + agent pickup](../linear-agent-pickup/references/issue-standard.md). Never stop merely because no team standard is configured. If a configured team standard is unreadable, report the gap and stop instead of reconstructing it from memory or silently using the bundled default. Reuse that read during the post-create pickup audit. Do not fetch it for metadata-only edits, checkout, check-in, or execution.

Write for the human owner first. Lead with the user or team outcome, explain the experience and **Why now** before implementation details, and present open decisions as choices with what they block. Keep the tone warm, direct, and concrete without weakening acceptance, scope, authority, baseline, verification, or stop conditions.

Unless the user explicitly asks for a tracking-only issue, preserve the smallest sufficient confirmed context in the issue:

- **Outcome:** why the work exists and the required result.
- **Decision:** the current choice and why. Separate open decisions or questions, name who can decide them when known, and state whether they block the first action.
- **Acceptance:** observable completion evidence.
- **Scope and stop:** allowed and excluded changes, the first usable checkpoint, budget when relevant, and the result that stops the work.
- **Agent pickup:** accessible authority and remote baseline, first action, and highest-signal verification.

Use one linked execution document only when the work crosses sessions, sources, repositories, or a non-obvious product, technical, privacy, or verification boundary and the required context does not fit cleanly in the issue. Never rely on private agent state, local-only files, or a raw transcript as the assignee's authority.

After provider read-back, invoke the sibling `linear-agent-pickup` skill and run its cold-start gate. If a fresh assignee still needs the source conversation, report `captured but not pickup-ready`, name the exact gap, and do not imply that creating the issue completed the handoff.

Tracking-only is an explicit opt-out. State in the preview that the issue will record the work but will not be prepared for cold pickup. Do not infer this opt-out from a short request, small issue, missing assignee, or lack of delegation language.

## Keep the two label roles distinct

Every issue must have exactly one descriptive label chosen from the destination team's existing labels, such as `Bug`, `Feature`, `Design`, `Decision`, `Experiment`, or `Improvement`. `Checked out` is not a descriptive label. Do not create, rename, or guess a descriptive label when none fits; stop and ask.

An issue may additionally have the workflow label `Checked out`. Preserve the descriptive label whenever adding or removing `Checked out`. Do not use status, assignment, priority, or project as a substitute for this label contract, and do not change those fields merely to check work out.

## Check out before execution

Fresh-read the exact issue and its complete labels immediately before beginning or resuming execution.

- If `Checked out` is present, do not begin or continue execution. Report the collision and leave the label in place unless the user explicitly authorizes release or handoff.
- If the issue lacks a descriptive label, resolve and apply exactly one existing descriptive label before checkout. Stop when the correct label is ambiguous.
- If `Checked out` is absent, follow the active workflow's write-approval rules, add it while preserving the descriptive label, and change no unrelated field.
- Read the issue back from Linear. Begin execution only after provider read-back shows exactly the preserved descriptive label plus `Checked out`.

Viewing, triaging, commenting on, or editing metadata for an issue does not by itself check the work out. Checkout means an agent or person is beginning or resuming execution.

## Check in when execution stops

The existing execution task owns the issue through authorized verification,
issue-level reconciliation, and check-in. A coordinating task owns dependencies
and project summaries; it must not independently repeat the issue's closure.
Keep that division in the existing task handoff, not a second ownership registry.
When closure must transfer, explicitly hand over the verified result, evidence
links, remaining limits, and next action, then stop writing that issue. Transfer
does not grant new authority or bypass the soft-checkout rules.

Consolidate worker progress before reporting to the user. Surface completed
outcomes, material failures, and decisions the user owns; routine review, CI,
and evidence-preparation messages stay with the execution task. Required progress
updates should explain a changed consequence or remaining uncertainty, rather
than repeat each worker event. Do not promise host-level notification suppression.

Remove `Checked out` when the work is completed, handed off, abandoned, or explicitly returned to the backlog. Preserve the descriptive label and unrelated fields. Read the issue back and report the outcome as unknown if removal cannot be verified.

This is a cooperative soft signal, not an exclusive lock. V1 does not identify the holder, expire stale checkouts, or prevent two simultaneous readers from racing. Never silently clear a checkout because it appears old.
