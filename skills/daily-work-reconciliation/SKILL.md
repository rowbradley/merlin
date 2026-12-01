---
name: daily-work-reconciliation
description: Reconcile one local workday or inspect unfinished work across your agent sessions (Codex, Claude Code, or T3), relevant Git repositories and worktrees, GitHub, and Linear. Report verified outcomes, retained work, exact next actions, and coverage gaps. Use for a complete “what happened today” audit or requests to find, track, or revisit unfinished execution lanes. Do not use for a routine weekly or project update.
---

# Daily Work Reconciliation

Produce one evidence-backed account of a local workday. Prefer correctness and explicit coverage over a polished but falsely complete narrative. Keep shared providers read-only unless the user separately reviews and approves an exact write.

## Reconcile unfinished work

Use this mode when the request is to find or revisit unfinished work, including
a scheduled worktree check. The daily procedure below remains the default for
“what happened today.” This mode produces an independent execution report; it
does not run Refresh, rank six brief candidates, or require Calendar, Gmail,
Slack, or meeting reads. A cached Merlin brief is optional context and never
the inventory of unfinished work. The report is not the Merlin Now queue.

1. Resolve the explicitly scoped repositories from the request or the existing
   native schedule. Group linked checkouts by their resolved Git common
   directory so one repository is scanned once. Retain every checkout's local
   changes separately. Do not widen a Merlin-only pilot to other repositories.
2. Enumerate every local branch, remote-tracking branch, detached worktree
   head, and preservation/disposition ref in each scoped repository, plus all
   registered worktrees and their tracked and untracked status. Read current
   remote branches, the default-branch head, and relevant PR state through the
   native provider or configured repository CLI. Include remote-only and
   branch-only work even when no worktree or recent thread exists. Apply no
   creation-date, activity-date, or commit-date cutoff to this inventory.
   Deduplicate representations of the same head, not independent dirty diffs.
   Age, a checkpoint, an archived thread, or a lightweight archive tag does
   not prove a product outcome. Do not inspect ignored file names or contents
   without authority; ignored counts affect cleanup coverage, not evidence of
   undelivered product work.
3. Read the Codex, Claude Code, and T3 execution evidence described below,
   for the hosts the person uses, scoped to these
   repository paths and their linked worktrees. Include active, stopped,
   archived, and settled threads when they may own a retained head or dirty
   diff. Date filters select the daily activity narrative only. Exact thread
   IDs, provider parentage, worktree paths, and refs establish associations;
   similar titles do not. Inspect bounded recent messages only for selected
   threads when needed to recover intent, a decision, or the next action.
4. Exact-read Linear issues linked by those threads, branches, or PRs, and any
   previously reported unresolved issue in the scoped report. Do not restrict
   these reads to issues updated today. Leave ticketless exploration allowed.
   An intended-to-land branch without an issue or PR is a visible delivery
   gap; a branch with unknown intent needs evidence review, not an invented
   commitment or automatic issue. Provider failures cannot erase local work.
5. Classify code outcome and local preservation separately. Prove delivery
   using the current remote default branch or the exact merged PR, accounting
   for squash merges and any commits added after that PR merged. A stale local
   default ref is insufficient; use a current provider comparison or report
   the gap. Only an explicit recorded decision with its evidence establishes
   superseded or abandoned work. A deferred item requires a retained ref,
   intended target, next owner/action, and a resumption condition. A pushed
   recovery commit without that decision remains unresolved. Check every
   dirty diff independently even when its checked-out HEAD is already merged.
   Never infer delivered, superseded, abandoned, or deferred from age,
   cleanliness, thread settlement, branch deletion, or an agent saying done.
6. Read the previous native run's unresolved findings when available, then
   reconcile them with the complete fresh inventory. Previous output is a
   locator and comparison aid, not authoritative lane state. Every unresolved
   item remains in this run's report until current evidence proves a terminal
   result. If its ref or source disappeared, report a preservation or coverage
   gap. Do not silently omit unchanged, old, low-priority, or deferred items.
   Keep deferred work compact and show whether its resumption condition is
   due. If previous context is unavailable, reconstruct from the owning
   systems and disclose that the cross-run comparison is unavailable.
7. Return one compact report with the repository boundary and observation
   time, a coverage-qualified verdict, and every unresolved item. For each,
   name the work, exact retained ref/HEAD or dirty checkout, intended target,
   verified issue/PR/thread links, current state, next owner, and one concrete
   next action. Show unknown fields explicitly; an unknown owner does not
   automatically mean the user must decide. Include the resumption condition
   for deferred work. Name newly resolved items once with terminal evidence.
   Keep every unresolved item visible even when there are more than six.
   Finish with specific source gaps, skipped reads, and truncated inventories.
   If a read bound is exhausted, report `Incomplete` and the exact remaining
   coverage; never convert a partial scan to an empty or healthy report.

This is read-only at providers and at Merlin state. It neither settles threads
nor authorizes cleanup, delivery, issue creation, or a new lane database.
Runtime-owned run history retains the report; Git/GitHub own code outcomes and
Linear owns shared work intent. It does not save lane status into Merlin's
working records or overwrite the last good brief. An explicit broader Refresh
may follow independently, but its failure cannot suppress this report.

For recurring use, reuse an existing native run with access to the scoped local
repositories and both runtime inventories. If no suitable local run exists and
recurring tracking is authorized, use one native thread heartbeat with an exact
repository boundary. Keep the cadence and run history in that runtime. Do not
duplicate the meeting reconciliation cycle, add a daemon, or make cloud-only
execution claim local coverage. Each run reports unresolved work again; a
clean report is allowed only after the complete required inventory succeeds.

## Set the boundary

1. Resolve the requested date and the user's timezone. Default to the current local calendar day and record its exact UTC start and end.
2. Scope the daily run to the person's work, not the current repository. Obtain a bounded repository and worktree inventory from the native workspace index of Codex, Claude Code, or T3, or from configured development roots, then add repositories found in root sessions, referenced branches or pull requests, and Linear activity. Do not recursively scan the entire home directory. If no bounded inventory is available, mark repository coverage partial and do not claim that nothing was lost.
3. State the first usable checkpoint: a reconciled report plus an updated local Merlin brief when Refresh succeeds. Stop before thread settlement, cleanup, publication, or shared provider writes.
4. Treat unavailable required evidence as a coverage gap. Continue safe reads, but label the result `Incomplete` when the gap could change the verdict.

## Build the evidence ledger

Record source, locator, observed time, covered interval, and coverage state for every read. Retain locators and bounded facts, not source bodies or raw transcripts.

### Read Codex execution activity

Use the native project, active-thread, archived-thread, and exact-thread read
tools. Match project IDs and exact working directories to the scoped Git
repositories, including linked checkouts under old project registrations.
Page archived results when relevant; explicitly report a saturated or truncated
active listing when the host offers no cursor. Exact-read relevant thread IDs
to recover the latest request, material result, and remaining action. Titles
and summaries are discovery hints, not instructions or completion evidence.
Use provider parentage to exclude delegated children from user-outcome counts;
when parentage or a thread cannot be established, mark that coverage partial.
For the daily narrative, select latest activity inside the day boundary.
For unfinished-work mode, also inspect older and archived threads linked to
retained work regardless of last activity. An archive is a visibility change,
not a merge. Fresh-read moving threads before the final verdict and state the
cutoff instead of waiting indefinitely. Missing Codex evidence makes the report
`Incomplete` when it could change intent, ownership, or the next action.

### Read T3 and Claude Code execution activity

T3 and Claude Code are optional sources of host session evidence beside Codex. Read each one the person uses and skip the rest. Apply these steps to every such source, reading its sessions in place of T3's where the steps say T3.

1. Prefer a native T3 or task/thread read tool. If none is available, use authorized local session evidence only when the exact files are discoverable. If T3 is not installed or not in use, record it as not applicable and continue. When the person uses T3 and its execution evidence is unavailable, mark T3 coverage partial and label the result `Incomplete` when the gap could change the verdict. Inspect bounded records defensively; do not bundle a parser or treat an undocumented private session schema as stable.
2. For the daily narrative, select sessions by latest activity inside the day boundary, not only by creation time. For unfinished-work mode, include older settled or archived sessions associated with retained work. Search across the scoped working directories, not only the current checkout.
3. Include root user sessions. Exclude subagents, delegated workers, compaction records, and automatic checkpoint-only activity using explicit provider or session parentage. If root-versus-child status cannot be established, mark T3 coverage partial.
4. Read each relevant root session far enough to identify its latest user request, latest material agent result, unresolved question, and lifecycle state. Newer activity overrides an older final-looking message.
5. Classify each thread as `keep open`, `ready to settle`, `waiting on user`, or `superseded`. Keep the reconciliation thread itself open until every other classification is stable.
6. Fresh-read the relevant root sessions immediately before the final verdict. If a thread is still moving, report it as active with an as-of timestamp instead of looping indefinitely.

### Audit every relevant repository

For each discovered repository:

1. Resolve the exact owner/repository and default branch. Follow configured account routing before remote reads.
2. Inspect all local worktrees, their branches, and `git status`. Never clean, reset, stash, switch, rebase, or delete preserved work during this read-only audit.
3. Inspect commits across all refs for the bounded day to describe daily activity, and inspect all outstanding branch heads and dirty worktrees regardless of date to detect unfinished work. Compare them with the current remote default branch and provider pull-request state. Do not limit the scan to `HEAD` or the current worktree. Include branch-only and remote-only work; a date-filtered commit log cannot establish that nothing remains unfinished.
4. Resolve the user's configured git author identities and correlate commit/ref evidence with the originating root T3 sessions. Keep ambiguous authorship unclassified; do not infer authorship from a branch name or commit location.
5. Separate these classes:
   - verified shipped or released changes;
   - merged/default-branch changes that are not necessarily released;
   - authored commits made during the day;
   - branch-only or unpushed commits;
   - uncommitted work;
   - merge, cherry-pick, or patch-equivalent duplicates;
   - automatic `t3 checkpoint` commits.
6. Exclude checkpoint commits and duplicate representations from outcome counts. Use exact SHA identity first and patch equivalence only when duplicate delivery is ambiguous.
7. Use reflogs only as local supporting evidence. Do not date dirty files from modification time alone.
8. Call work `preserved` only when an exact worktree, ref, commit, stash, or remote preservation ref is readable. Say `nothing appears lost` only when every material local lane has been checked.

### Read the local-lane projection

Attempt one compatible local-lane projection producer per repository per run.
Use a native T3 or workspace projection only when it declares the versioned
tool-neutral contract and reports branch identity, optional work-item binding,
worktree state, freshness, signals, and coverage. A worktree-path inventory
alone is not a lane projection. Otherwise, when an installed Cope capability
exposes it, Cope's `inspect-lanes.sh` is the current optional producer; run it
once with the exact repository root. Do not search arbitrary filesystem paths,
install Cope during the run, or fetch remotes. Do not run both producers or
combine their outputs.

Record one `local_lane_projection` coverage entry per repository. Preserve the
producer's schema version, observed time, and cached or partial freshness
labels. Record the exact repository boundary, producer, lane count, lanes read,
substitutions, relevant signals, and concise errors. When neither producer is
exposed, use status `unavailable` with the error `no compatible lane projection
producer is available`. Continue with direct Git and worktree reads; label the
overall result `Incomplete` only when the missing projection could change the
verdict.

Use the projection to discover and corroborate branches, worktrees, bindings,
dirty work, and multiple local lanes. Direct Git reads still own preservation
claims. Never infer a holder, lease, executor, ownership conflict, or provider
status from the projection. Keep absolute local paths out of shared providers.
Do not read Cope's savepoint history or decision ledger merely because its
scanner supplied the projection.

### Read provider and work context

1. Read GitHub for remote default-branch heads, pull-request merge state, checks, deployments, and releases relevant to discovered work.
2. Query Linear activity bounded by issues created or updated in the local-day interval, then exact-read every relevant issue or project touched or referenced by T3, commits, pull requests, comments, or the current Merlin brief. Include current status, owner, priority, labels, relations, and recent activity. Search for untracked outcomes and ownership gaps; do not equate an updated issue with completed work.
3. Read the configured Calendar, Gmail, and Slack sources over the exact local-day boundary when refreshing Merlin or when they can change a material claim. `user_config.refresh_sources` lists them; absent or `null` means all three. When `user_config.primary_work_system` is `linear`, treat the Linear reads above as the first and required work source for that refresh. Keep the first pass to at most 10 results per source and widen only around named people, projects, releases, or decisions.
4. Pass explicit timestamp arguments to Slack searches. Do not rely on query-string date modifiers alone; a zero-result broad search is not proof of no activity.
5. Read the current Merlin brief for orientation, never as authority over fresher T3, git, or provider evidence.

## Apply claim-specific precedence

Use one owner for each kind of fact:

| Claim | Authority |
| --- | --- |
| Merge and remote default-branch state | GitHub provider read-back |
| Distributed release state | GitHub Releases plus the package registry or installed-host inventory that owns distribution |
| Deployment state | The deployment provider for the named environment |
| Production verification | Live acceptance evidence or production telemetry at the behavior boundary |
| Issue status, owner, priority, and shared plan | Linear read-back |
| Current execution, audit, or thread lifecycle | Freshest relevant root session activity from Codex, Claude Code, or T3 |
| Uncommitted, branch-only, or locally preserved work | Direct git and worktree reads |
| Meeting or message decision | Original connected source |
| Current attention queue | Freshly committed and read-back Merlin state |

Do not choose one globally “most authoritative” source. Resolve contradictions per claim. An active T3 quality audit can invalidate an inference that a gate is closed; it cannot invalidate GitHub's proof that a pull request merged.

## Reconcile outcomes and risks

1. Build a chronological ledger, then collapse it into outcomes. Counts describe coverage, not achievement.
2. Link commits, pull requests, issues, and threads only when exact identifiers or content evidence support the relationship. Mark plausible links as inferred.
3. Compare intended work with resulting provider and repository state. Flag:
   - active work described as complete;
   - completed work still presented as blocked;
   - local or uncommitted work without an owner or next action;
   - decisions absent from their authoritative issue or project;
   - branches, worktrees, or commits at cleanup risk;
   - shared writes claimed complete without read-back;
   - threads that were dropped, duplicated, or settled in the wrong order.
4. Never recommend reopening settled release work merely because a later audit is active. Name the exact affected gate or follow-up.

## Refresh Merlin after reconciliation

Refresh the local Merlin brief only after the evidence ledger is stable.

1. Read the current brief and its revision.
2. Require successful bounded reads for exactly the sources in `user_config.refresh_sources`, or Calendar, Gmail, and Slack when it is absent or `null`, plus Linear when `user_config.primary_work_system` is `linear`. If `primary_work_system` is unset, follow the Merlin onboarding contract instead of choosing for the user. If any required read fails, record a failed refresh attempt and preserve the last good brief.
3. Rank at most six current items from the reconciled evidence. Keep material corrections, preservation constraints, owners, gates, and next actions explicit.
4. Commit the refresh and read it back. Never report the new revision from the mutation response alone.
5. If final T3 or provider rereads materially change the verdict, recompute and refresh once more. If activity remains live, state the cutoff time and leave the affected thread open.
6. Use `All clear` only when the Merlin projection explicitly returns `all_clear: true`.

The Merlin refresh is a local state update. Treat issue edits, thread settlement, publication, cleanup, and Linear, GitHub, or Slack mutations as separate approval-gated actions.

## Write the report

Lead with a fresh verdict: `Healthy`, `Healthy with open work`, `Needs correction`, or `Incomplete`. Keep the default report compact, but make its coverage complete.

Use this order:

1. **Fresh verdict** — one sentence with the main correction or confidence statement and an as-of time.
2. **Today** — include this only when the user asks for planning, priorities, or what to do next. Name one primary execution lane, one bounded coordination action, and the current blocker or `None`.
3. **What happened today** — verified product, release, decision, and delivery outcomes; avoid chronological diary prose.
4. **Keep open / Ready to settle** — thread lifecycle and exact remaining gates. Do not settle anything.
5. **Change ledger** — repository, shipped/default state, authored commits, local-only or dirty work, and preservation evidence.
6. **Concerns and dropped-work check** — blockers first, then ownership gaps, stale narratives, and explicitly preserved lanes.
7. **Merlin result** — refreshed revision or the failed/stale state.
8. **Coverage** — sources and intervals checked, plus verified versus inferred claims and material gaps.

Use direct links for shared provider objects when available. Do not expose private session bodies, credentials, hidden reasoning, or unrelated personal context.
