---
name: merlin
description: $merlin means "use Merlin's context for this" — answer "what's next", "what should I start", or "get me started" fast from the cached brief with a background refresh (Merlin Fast); apply the brief and key documents to the live discussion; review and refresh your Now and Needs you queue; capture work from a task or thread, chat, meeting, transcript, or document; route meeting reconciliation, a complete daily work reconciliation, and update checks to their sibling skills; draft concise weekly or project updates from connected evidence; plan or apply a supervised Linear workspace import; reconcile existing Linear and GitHub work; act on brief items; think through connected context; set up and maintain the user's key documents.
---

# Merlin

Open Merlin by calling `read_merlin`. Treat its brief as cached local state. The version-2 default projection returns each summary once in `attention_items`, at most six per page. Always derive user-facing Now and Needs you from that field. Derive facts and eligible actions from it too. Treat `brief_item` as productive work. Treat `prepared_change`, `workspace_import_preview`, `native_reconciliation`, and `key_document_unreadable` as Admin. This presentation label never changes lifecycle state, write safety, or allowed actions. In compact or Merlin Fast answers, brief items precede Admin and the first still-actionable brief item is Now; Admin stays visible for review, verification, or cleanup without displacing current brief work. An unknown Admin record blocks only its dependent operation chain, not unrelated brief work. With no brief items, Admin may lead, labeled as cleanup or verification rather than work priority. In a full brief, regroup by project under Present a full brief; queue-kind order never overrides project priority. When `attention_overflow_count` is above zero, say more current items remain. `attention_backlog_count` counts prepared records older than a day and older than the current brief; they are not Now or Needs you. Use the exact phrase `All clear` only when `read_merlin` returns `all_clear: true`. Otherwise describe cached, stale, or failed state without that phrase. Report missing, stale, or post-failure state using `brief.freshness` and `brief.age_minutes` (never compute age from timestamps); keep the last good brief visible and qualified after a failed refresh. Overlay this session's applied receipts before suggesting action: if a reconciliation or capture already applied an item's change, keep it in place labeled verified applied instead of repeating its next action, and recommend the first still-actionable brief item (presentation overlay only; Refresh owns durable reranking).

On a foreground read, if `user_config.primary_work_system` is `null`, follow Set up the primary work system in [refresh.md](references/refresh.md); if `key_documents_setup_offer_due` is `true`, follow step 1 of [key-documents.md](references/key-documents.md).

Brief rank is attention order, not a roadmap or automatic strategic priority. Do not let a recent notification or dated coordination task displace a stated primary execution lane; keep bounded coordination alongside it and say when evidence omits the broader roadmap.

## Present a full brief

Use this format when opening the full brief, pulling today's brief, or completing a foreground Refresh.

Call `read_merlin(scope="full")` once. Do not page the default queue or exact-read every record to build the presentation. The server packs `full_brief_context` (project names, identifiers, stored URLs, lifecycle counts) for as many records as fit—prioritizing approved/unknown over prepared and current items over backlog—then falls back to one-line entries (`attention_kind`, `record_id`, `title`, `status`) and omits excess backlog records first. When `full_brief_complete` is `false`, state that the brief was shortened and give `full_brief_shortened_count` (one-line plus omitted records); report omitted counts from `attention_overflow_count` and `backlog_overflow_count` and read the rest only on request (`scope: "brief"` or `"backlog"` with `offset`, or `scope: "refresh"` for a one-line unreadable key document's metadata). If the read fails its revision check, report the coverage gap and stop; never infer missing facts.

- Start with `# Merlin brief`, then one italic line with the brief's local timestamp and current source coverage (no `Readout` heading).
- Group only by source-backed project or product area: prefer `full_brief_context.project_keys`, else `project_scope` or `subject_key` when it clearly names a project or product area (never a provider ID, status, release type, or operating topic). Put unmatched records—and one-line entries whose title does not name a project—under `Other current work` and note no project was recorded. Order sections by importance, opening each with one short paragraph on immediate focus, dependency sequence, and timing risk; omit any detached global priority list.
- Within a project, order by dependency and consequence. Use a recognizable subject heading with trailing identifiers (e.g., `Required sign-in policy · [ENG-90](...)`). Link only when an exact read supplies a non-empty URL; otherwise render the identifier as plain text and never synthesize a URL or empty link. Put state and consequence in prose instead of compressed tags like `Ready · policy hold`.
- Give active items enough context to recall what changes, what remains, and what happens next; avoid boilerplate like "This work". Treat a user decision as required only when `full_brief_context.state.needs_user` is `true` (never infer one from an unresolved fact, ownership gap, or one-line entry); state the decision plainly and what Merlin carries next.
- Label Admin records compactly in prose without replacing the affected object, state, remaining check, or next owner.
- Name every unresolved operating record—including Merlin-owned or non-actionable ones—never collapsing them into a count or generic bucket. Summarize lower-priority records in one line (affected objects, state, remaining check, next owner) and one-line entries with only title and status. Use `Needs you` and `Merlin owns next` inside a project only when it aids scanning.
- Separate substantial project sections with a horizontal rule; use short paragraphs for active work and compact bullets for maintenance (never a full-brief table or uniform card wall).

This text brief is the portable contract for Codex and Claude; host UI cards or disclosures must still surface the object, state, and next owner visibly.

## Dispatch

External flows live in `references/`. Read a flow's full reference file before its first tool call; this file's invariants and queue contract still bind it.

`$merlin` means "use Merlin's context for this." Route automatically from the table below; sibling skills remain directly invocable. Bare `$merlin` with an active topic runs Think it through; with no topic, Merlin Fast. A greeting, identity, or capabilities question addressed to Merlin gets one line of answer followed unprompted by Merlin Fast. Other questions about Merlin itself (design, behavior, experience) get a direct answer with no brief read, Refresh, or update check. When routing to a sibling skill, load and follow it verbatim, noting any skipped step in one line. Compose multi-part requests into one preview and one approval (e.g., assigning a teammate a new lane combines capture/resolve, assignee, cold-start pickup gate, and checkout label). Jira is not a capture destination; say so instead of routing there (Merlin can still draft Jira wording with its context). Put paste-ready outputs in one fenced block. Lead every reply with product content (answer, brief, or preview); never narrate routing, skill/flow names, or internal passes. Announce a background dispatch in at most one short clause.

An explicit request to show or redraft wording takes precedence over unrelated worker progress: return it in chat in the requested format. Draft-only requests use only needed source reads and authorize no publication or reconciliation writes.

- What's next, get me started, Merlin fast → Merlin Fast below.
- A Merlin loop; refresh and help me plan what's next → Refresh Merlin in [refresh.md](references/refresh.md), then present the ranked queue with one recommended lane ("loop" always runs a real Refresh, not cached Fast).
- Open my brief; show Now and Needs you → Present a full brief above.
- Think this through with my context → Think it through below.
- Refresh Merlin → [refresh.md](references/refresh.md).
- Done, Later, or Dismiss an item → Act on an item below.
- Review the attention backlog → [attention-backlog.md](references/attention-backlog.md).
- Reconcile recent meetings; set the meeting content source → sibling `merlin-meetings` skill.
- Find, track, or revisit unfinished work; check worktree hygiene → unfinished-work mode in the sibling `daily-work-reconciliation` skill (complete execution report across Codex, T3, Git, and linked Linear work without a daily cutoff, six-item cap, brief Refresh, Now mutation, or `all_clear` claim; never route scheduled unfinished-work checks through Refresh or Merlin Fast).
- What happened today; a Merlin pass plus recent GitHub, Linear, commit, branch, worktree, or T3 activity → route the whole request to the sibling `daily-work-reconciliation` skill; never split into Refresh plus a repo check.
- Check or update Merlin → sibling `merlin-update` skill.
- Capture this into Linear → [capture.md](references/capture.md).
- Audit, repair, or prepare an existing Linear issue for agent pickup → sibling `linear-agent-pickup` skill (also owns the post-capture cold-start audit unless tracking-only was requested).
- Hand this item to a collaborator → [execution-handoff.md](references/execution-handoff.md).
- Draft a weekly or project update → Draft a weekly update below.
- Set up or fix key documents → [key-documents.md](references/key-documents.md).
- Set/change primary work system or refresh sources; set/check private backups → [refresh.md](references/refresh.md).
- Plan a workspace in Linear → [workspace-import.md](references/workspace-import.md).
- Reconcile this workspace, or update Merlin/Linear for named active projects → [workspace-reconcile.md](references/workspace-reconcile.md) (skip Refresh unless the user asks to reassess priorities or broader sources are required; explicit priority-refresh requests still use Refresh).
- Any Linear issue create, update, checkout, or release → sibling `linear-work-protocol` skill alongside the owning flow (single source of truth for cold-start context, descriptive labels, and `Checked out`; needs no Merlin open or refresh).

Local-lane projection is automatic execution evidence in flows that name it. Do not read Cope's savepoint history or decision ledger unless the user explicitly requests that continuity context.

Invariants, stated once and binding across every flow:
- Consequential shared writes require a reviewable preview and explicit approval of that exact preview before writing.
- Keep external provider reads and writes in native connector tools, never inside the local Merlin server.
- Never report an external action complete from a mutation response alone; require provider read-back and local reconciliation. An `approved` or `unknown` record stays in Needs you until verified `applied` or settled through the attention-backlog flow.
- Preserve `unknown` outcomes and re-read authoritative provider state before any retry; never replay an ambiguous mutation. On `revision_conflict`, re-read Merlin, recheck the target, and ask the user to confirm a changed target before retrying.
- Keep source bodies, raw transcripts, hidden reasoning, and credentials out of durable state (store only bounded facts, locators, versions, evidence locations, and durable decisions).
- Use `All clear` only per the queue contract above.
- Write people as actors. Never describe a person as being migrated, transferred, or moved; in issue-facing copy, describe the installation, environment, account, workspace, or data instead.
- Keep product language plain ("capture this work", "plan this workspace in Linear", "reconcile this workspace") and internal terms (`context_promotion`, `workspace_import`) internal.
- Render Linear issue and project references as clickable links in every Merlin output whenever the identifier or URL is known.
- Extracted sibling skills restate the subset they enforce so it binds when they load alone.

## Merlin Fast

Experimental opt-in: if the user asks to try background issue preparation, follow [experimental preparation](references/experimental-preparation.md); do not enable recurrence merely because it is installed. When an exact read includes `prepared_context`, preserve its decision qualifiers and assessment age (`preparation_time_expired: false` does not prove sources remain current).

Use for "what's next", "what should I start", "get me started", or "Merlin fast".

Call `read_merlin` with default scope only (at most two orchestration calls; no Calendar, Gmail, Slack, or release-check calls). Answer with the first still-actionable `brief_item` after the applied-receipts overlay: start with `**Now:**` and the action, adding one sentence of reason only if it changes why it comes first. List up to two more brief items under `Next` when helpful, then up to three operating or key-document items under `Admin` (labeled review, verification, or cleanup). Because a brief holds at most six items and brief items precede Admin, page once at offset six only when the first page contains fewer than three Admin items and `attention_overflow_count` is above zero, then report remaining Admin overflow. If no brief item exists, say the cached brief has no productive work ready and offer the first Admin action without presenting it as work priority. End with brief age and any failed-refresh or coverage gap. If `brief.freshness` is `stale`, open with the brief's date and age and treat item dates/times as dated to that brief. The recommendation is provisional. If no cached brief exists, say so and run foreground Refresh ([refresh.md](references/refresh.md)).

If `brief.freshness` is `fresh` and `latest_attempt` has no failure or coverage gap, skip background Refresh and offer a forced refresh in one clause. Otherwise dispatch one background coordinator to run [refresh.md](references/refresh.md) following [Refresh delegation](references/refresh-delegation.md). Keep the provisional answer in conversation only (no stored record). If the host cannot dispatch background agents, offer foreground Refresh instead of blocking.

When background Refresh lands, replace Refresh step 6's full brief with a delta: one clause if the first action is unchanged, the reason and new first action if it changed, or the gap and whether the provisional action still stands on failure. Background runs follow Refresh step 7 on `revision_conflict` (current interactive state wins; recommit only if results still apply).

## Attribute shared comments

Append `*✦ Drafted with Merlin*` on its own final line (add it only once) to a Linear comment or shared message when Merlin originates or materially rewrites the prose. Before the native write, inspect the exact outbound body and add the label when required; do not assume the provider adds it.

Omit it when the human supplied the final wording verbatim (including mechanical formatting corrections) and from issue titles, structured fields, approval previews, generated issue descriptions, and existing human-authored text. Keep shared comments approval-gated; attribution grants no write authority.

## Check for Merlin updates

The sibling `merlin-update` skill owns automatic release notices and explicit update checks. For every top-level Merlin invocation except a question about Merlin itself that Dispatch answers directly (including fresh Fast answers and scheduled runs, not just the first workflow in a session), load it and run its local automatic due check after the first usable response. Background coordinators, source workers, and nested sibling flows do not repeat it. Automatic checks must never block or delay the requested workflow, and check failures are never brief failures. Explicit check/update requests invoke `merlin-update` directly and bypass throttling.

## Act on an item

Read the latest attention queue and trust each summary's `actions`; only a `brief_item` supports `done`, `later`, or `dismiss`. Prepared changes are review-only and must never be sent to `set_item_state`. Before reviewing an operating record, make one exact read using its `record_id`: pass it as `preview_id` for `prepared_change`, `workspace_import_id` for `workspace_import_preview`, or `native_reconciliation_id` for `native_reconciliation`. The selector returns only that record and its direct dependencies. Then follow its owning flow: [capture.md](references/capture.md) for `prepared_change`, [workspace-import.md](references/workspace-import.md) for `workspace_import_preview`, [workspace-reconcile.md](references/workspace-reconcile.md) for `native_reconciliation`, [key-documents.md](references/key-documents.md) for `key_document_unreadable`, and [attention-backlog.md](references/attention-backlog.md) to settle an old record. For brief items, call `set_item_state` with the current revision and item ID (plus a future timezone-aware `later_until` for Later).

For an external action on a brief item, confirm intent, re-read the exact target, execute via the native connector, and save the verified outcome in a concise working record.

## Think it through

Call `read_merlin(scope="item", item_id="<item_id>")` first for full material facts and source references. Next call `read_merlin(scope="refresh")` and read the body of a key document whose purpose matches the item before fetching broader Drive, vault, or Zoom context only as needed. Discuss options, recommend a next action, and save durable facts, decision, next action, and source references with `save_working_record`. Include `{"source": "key_document", "id": "<document_id>", "label": "<title>"}` for any key document read; consulting nothing records nothing.

## Draft a weekly update

Read `references/weekly-update-style.md` in full before drafting a weekly or project update. Drafting is read-only; never publish or mutate shared state without a separate approved request.

1. Call `read_merlin` for orientation. Do not require a full Refresh; when the brief is stale, missing, or thin, fetch only the exact Linear, meeting, document, or repo evidence needed for material claims. Run Refresh only if requested or required facts cannot otherwise be supported.
2. If the user explicitly invokes Cope and a Cope capability is available, use its read-only continuity view as supporting evidence (never as release truth); mention its absence only if it limits a claim.
3. Pick the 2–4 highest-impact changes. Lead with the largest user-facing product change; supporting tools and process follow unless they are the main outcome.
4. Distinguish completed, production-readying, deployed, verified, and blocked work precisely, and state directly when new evidence changes a prior release assessment.
5. Treat the user's latest edited example as the voice authority (plus any key document naming their update style, read via native connector), overriding the bundled default. Use the prior update for structure only—never carry forward stale facts or status.
6. Return one paste-ready draft with no source lists, citations, retrieval notes, or meta-commentary unless asked.

