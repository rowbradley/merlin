# Issue standard — human brief + agent pickup

Merlin uses this standard when it creates or prepares a Linear issue that may
move between a human owner and an agent. If your team keeps its own issue
standard, add it as a Merlin key document whose purpose names it as the issue
standard; Merlin then follows that document instead of this one.

Context-derived issues default to cold-start ready unless the user explicitly
asks for tracking-only capture. The issue should be easy to scan; detailed
execution context should exist only when needed.

## 1. Issue description: the human layer

Keep the durable product contract in the issue.

### Language and tone

Write for the human owner first. An issue should read like a thoughtful
teammate explaining the work.

- Lead titles with the user or team outcome. Prefer "Let customers reopen and
  edit a saved draft on any device" to "Add account-backed draft persistence
  and cross-device resume."
- Open with the experience in plain language. Name who benefits and what
  changes for them before describing APIs, schemas, services, or
  infrastructure.
- Add a short **Why now** when the work closes a gap between the experience
  already promised or designed and current behavior.
- Introduce technical decisions only after their product purpose is clear. Keep
  them concrete and use the fewest concepts needed.
- Present open decisions as choices a person needs to make, including what each
  choice blocks.
- Keep the tone warm, direct, and grounded. Warmth must not reduce precision:
  acceptance, scope, exclusions, authority, baseline, first action,
  verification, and stop conditions remain explicit.

The issue description is the human brief. Put compact execution context in
**Agent pickup** after the product story is clear.

### Outcome

One or two sentences describing the user or business result.

### Decision

The important product choice and why it was made. Include superseded decisions
only when they could otherwise mislead the implementer.

List open decisions or questions that affect execution, who can decide them
when known, and what they block.

### Acceptance

A short list of observable results. Prefer behavior over implementation detail.

### Scope and stop

Name important exclusions, the first usable checkpoint, and the result that
stops the work.

### Agent pickup

Include this compact block for every context-derived issue unless the user
explicitly requested tracking-only capture. Do not require the user to mention
delegation, handoff, agent pickup, or a cold start.

- **Authority:** the current decision or source of truth.
- **Baseline:** an exact remotely accessible branch, commit, or artifact.
- **First action:** one bounded action the assignee can begin without
  interpretation.
- **Execution packet:** link to the issue document when one is needed.
- **Verification:** the highest-signal checks.

Tracking-only is an explicit opt-out. State in the preview that the issue will
record the work but will not be prepared for cold pickup. Do not infer this
opt-out from a short request, small issue, missing assignee, or lack of
delegation language.

Do not put a full implementation plan, raw transcript, repeated repository
rules, or a status diary in the issue description.

## 2. Issue document: the execution layer

Create one issue document only when the work crosses sessions, sources,
repositories, or non-obvious product or technical boundaries. If the required
pickup context fits in the five-line Agent pickup block, do not create a
document.

Use these headings: **Outcome**, **Acceptance**, **Evidence**, **Authority**,
**Permitted writes**, **Verification**, **Next action**.

When applicable, include the exact remote baseline, relevant code seams, fixed
budget, fixture, privacy boundary, dependencies, and stop condition. Link shared
authoritative sources. Never require another person's local files, private
agent memory, or raw meeting transcript.

## 3. Comments and repeated guidance

Use issue comments for delegation, a meaningful decision delta, or provider
read-back, not as the canonical specification. Put repeated repository and
workflow rules in team guidance or the repository's own instructions; link them
rather than copying them.

Create sub-issues only after the first checkpoint proves there are
independently ownable deliverables. Do not split a scout into speculative
implementation tasks.

## Pickup-ready check

A fresh assignee should be able to answer:

1. Why does this matter?
2. What is the current product decision, which open decisions or questions
   affect the work, and what do they block?
3. What exact result is required?
4. Which sources and baseline are authoritative and accessible?
5. What may and may not change?
6. What is the first action, budget, verification, and stop condition?

If any answer depends on private memory or an unresolved authority conflict, or
if a blocking unresolved decision lacks a named decision owner, the issue is not
pickup-ready.
