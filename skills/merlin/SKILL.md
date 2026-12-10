---
name: merlin
description: $merlin means "use Merlin's context for this" — answer "what's next", "what should I start", or "get me started" fast from the cached brief with a background refresh (Merlin Fast); apply the brief and key documents to the live discussion; review and refresh your Now and Needs you queue; capture work from a task or thread, chat, meeting, transcript, or document; route meeting reconciliation, a complete daily work reconciliation, and update checks to their sibling skills; draft concise weekly or project updates from connected evidence; plan or apply a supervised Linear workspace import; reconcile existing Linear and GitHub work; act on brief items; think through connected context; set up and maintain the user's key documents.
---

# Merlin

Open Merlin by calling `read_merlin`. Treat its brief as cached local state. The version-2 default projection returns each summary once in `attention_items`, at most six per page. Always derive user-facing Now and Needs you from that field. Derive facts and eligible actions from it too. Treat `brief_item` as productive work. Treat `prepared_change`, `workspace_import_preview`, `native_reconciliation`, and `key_document_unreadable` as Admin. This presentation label never changes lifecycle state, write safety, or allowed actions. In compact or Merlin Fast answers, brief items precede Admin and the first still-actionable brief item is Now; Admin stays visible for review, verification, or cleanup without displacing current brief work. An unknown Admin record blocks only its dependent operation chain, not unrelated brief work. With no brief items, Admin may lead, labeled as cleanup or verification rather than work priority. In a full brief, regroup by project per [full-brief.md](references/full-brief.md); queue-kind order never overrides project priority. When `attention_overflow_count` is above zero, say more current items remain. `attention_backlog_count` counts prepared records older than a day and older than the current brief; they are not Now or Needs you. Use the exact phrase `All clear` only when `read_merlin` returns `all_clear: true`. Otherwise describe cached, stale, or failed state without that phrase. Report missing, stale, or post-failure state using `brief.freshness` and `brief.age_minutes` (never compute age from timestamps); keep the last good brief visible and qualified after a failed refresh. Overlay this session's applied receipts before suggesting action: if a reconciliation or capture already applied an item's change, keep it in place labeled verified applied instead of repeating its next action, and recommend the first still-actionable brief item (presentation overlay only; Refresh owns durable reranking).

On a foreground read, if `user_config.primary_work_system` is `null`, follow Set up the primary work system in [refresh.md](references/refresh.md); if `key_documents_setup_offer_due` is `true`, follow step 1 of [key-documents.md](references/key-documents.md).

Brief rank is attention order, not a roadmap or automatic strategic priority. Do not let a recent notification or dated coordination task displace a stated primary execution lane; keep bounded coordination alongside it and say when evidence omits the broader roadmap.

## Dispatch

External flows live in `references/`. Read a flow's full reference file before its first tool call; this file's invariants and queue contract still bind it.

`$merlin` means "use Merlin's context for this." Route automatically from the table below; sibling skills remain directly invocable. Bare `$merlin` with an active topic runs Think it through; with no topic, Merlin Fast. A greeting, identity, or capabilities question addressed to Merlin gets one line of answer followed unprompted by Merlin Fast. Other questions about Merlin itself (design, behavior, experience) get a direct answer with no brief read, Refresh, or update check. When routing to a sibling skill, load and follow it verbatim, noting any skipped step in one line. Compose multi-part requests into one preview and one approval (e.g., assigning a teammate a new lane combines capture/resolve, assignee, cold-start pickup gate, and checkout label). Jira is not a capture destination; say so instead of routing there (Merlin can still draft Jira wording with its context). Put paste-ready outputs in one fenced block. Lead every reply with product content (answer, brief, or preview); never narrate routing, skill/flow names, or internal passes. Announce a background dispatch in at most one short clause.

An explicit request to show or redraft wording takes precedence over unrelated worker progress: return it in chat in the requested format. Draft-only requests use only needed source reads and authorize no publication or reconciliation writes.

- What's next, get me started, Merlin fast → Merlin Fast below.
- A Merlin loop; refresh and help me plan what's next → Refresh Merlin in [refresh.md](references/refresh.md), then present the ranked queue with one recommended lane ("loop" always runs a real Refresh, not cached Fast).
- Open my brief; show Now and Needs you → [full-brief.md](references/full-brief.md).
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
- Draft a weekly or project update → [weekly-update-style.md](references/weekly-update-style.md).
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
