# Changelog

This file records notable user-facing and operator-facing Merlin changes.
Implementation detail belongs in pull requests; shipped versions are recorded
in GitHub Releases.

Add relevant changes under **Unreleased** when a pull request changes product
behavior, workflow policy, installation or compatibility, a trust boundary, or
the experience people rely on. When a version ships, move those entries into a
dated version section and use them as the source for the GitHub release note.

## Unreleased

### Changed

- `read_merlin` now reports the brief's age as `brief.age_minutes` and
  `brief.freshness` (`fresh` up to two hours, `aging` up to a day, then
  `stale`). Age counts from when the brief was generated, so a newer failed
  Refresh does not make an old brief look current. Merlin Fast uses
  `freshness` to decide whether to start a background Refresh, and a stale
  brief now opens with its date and age.
- Refresh writes every day in an item's why-now and next action as a weekday
  and date instead of "today" or "tomorrow", so a brief read days later no
  longer points at the wrong day.
- A question about Merlin itself, such as its design or what using it is
  like, gets a direct answer. Merlin no longer opens the brief, starts a
  Refresh, or runs the update check for it. Greetings and "what can Merlin
  do" still open with the Merlin Fast answer.
- The Merlin skill loads about 2,700 words per invocation instead of about
  10,200. Each flow other than Merlin Fast, the full brief, item actions,
  Think it through and the weekly update now lives in its own file under
  `skills/merlin/references/` and is read only when that flow runs. Rules that
  were restated in several flows now live once in the skill's invariants or in
  `linear-work-protocol`, cutting the eight files from about 10,500 words to
  about 7,000. Behavior is unchanged.

## 0.22.0 - 2026-12-01

### Added

- You can choose which of Calendar, Gmail and Slack Refresh uses, so you no
  longer need all three. First-run setup asks, and you can change the choice
  later by asking Merlin. Refresh requires exactly the sources you choose, plus
  Linear when it is your primary work system, and does not read the others or
  report them as failed. Linear alone is enough. A change to either setting that
  would leave no source is rejected with `no_refresh_sources`. If you already
  answered the Linear question, Merlin does not ask and still requires all three.
- State written by this version uses payload schema 5, which adds
  `refresh_sources`. Merlin 0.21.0 cannot read it. Before the first write that
  stores schema 5, Merlin saves a verified `schema_migration` snapshot of the
  earlier state in the backup directory: `~/.merlin-backups` by default, or
  `MERLIN_BACKUP_DIR`. If the snapshot cannot be saved, the write is refused
  and the stored state stays as it was. To go back, restore that snapshot with
  the state CLI before starting 0.21.0.
- Capturing work from the current conversation, a Slack message, or a meeting
  transcript now has a defined route. Merlin saves the relevant excerpt to a
  private file in the `<state-directory>-captures` folder (`~/.merlin-captures`
  by default), records that file as a `direct_file` source, and keeps the excerpt
  out of Merlin state. You can delete the file once the record is applied or
  settled. Codex tasks still need no file.

### Changed

- Daily work reconciliation treats T3 as one optional source of host session
  evidence beside Codex and Claude Code. A missing T3 install no longer forces
  an `Incomplete` result.
- Merlin states that macOS and Linux are supported and Windows is not yet.

### Fixed

- Refreshes no longer fail with `subject_memory_full` after about 100
  completed, dismissed or previously snoozed subjects. At its limit, after
  unprotected history, Merlin forgets subjects with an expired snooze, then
  completed or dismissed ones, then those with a working record, oldest first
  in each group. It never forgets current or still-snoozed subjects. A
  forgotten subject can return if a later refresh ranks it again.
- A failed refresh with invalid coverage can no longer make Merlin state
  unreadable. `commit_refresh` now validates coverage on success and failure.
  It accepts only Linear, Calendar, Gmail and Slack, with text values for
  `status`, `scanned_at` and `query_scope`, up to 4,000 serialized characters.
  Other fields, including source bodies, are rejected with `invalid_coverage`.
  Failed refreshes may still send partial or empty coverage, and coverage
  objects already stored remain readable.
- A backward clock adjustment no longer makes saved state unreadable. Merlin
  rejects future assessment times when saving a prepared context, not when
  reading it.
- `commit_refresh` rejects duplicate items with `duplicate_item`, and rejects
  an `attempted_at` more than five minutes in the future with `invalid_time`.
- The full brief no longer stops with `full_brief_too_large` above 24 records
  or 25,000 characters. It keeps full context for the first records in
  presented order, with approved and unknown records first and current items
  before backlog, and lists the rest by kind, id, title and status. Every
  current item is listed before full context is given out, so backlog records
  are the first to be left out and counted when the response runs out of room.
  `full_brief_complete` is `false` whenever any record lacks full context, and
  `full_brief_shortened_count` counts the shortened and left-out records. The
  skill names the `brief` and `backlog` reads that return the rest.
- Snapshots at database schema 1, including the automatic snapshot taken before
  the upgrade to schema 2, can now be restored. Merlin migrates and validates a
  private temporary copy before it replaces live state, so a failed migration
  leaves the live database and the selected snapshot unchanged.
- Restoring a snapshot from a newer database schema now reports
  `snapshot_schema_newer` instead of a metadata or unreadable-database error. A
  snapshot at a supported schema is accepted even when a newer Merlin release
  created it before migrating.
- When Merlin cannot create or secure the backup directory, it now returns
  `backup_directory_unavailable` and names the directory instead of reporting
  an internal error. A pending migration does not start.
- A malformed input line now returns a JSON-RPC parse error (`-32700`) with a
  null `id`, and Merlin keeps running. Previously it could stop the server or
  be answered with the previous request's `id`.
- Merlin reads and writes UTF-8 whatever the system locale is, so accented
  letters, emoji, and other non-ASCII text no longer stop the server or get
  saved incorrectly.
- A response that would contain a broken Unicode character, such as half of an
  emoji in a request `id`, no longer stops the server. The character is written
  as `?` so the line stays valid JSON.
- Tool calls with an unknown input now return `invalid_tool_input` listing the
  allowed fields instead of an internal server error. A `base_revision` that is
  not an integer returns the same error. Previously a string could never match
  the saved revision, and `true` was accepted as revision 1.
- Once Merlin has opened its database, reads no longer wait for another process
  that holds the write lock. A call that still times out waiting for the lock
  returns a `database_busy` error marked `retryable` instead of an internal or
  unreadable-database error.
- Abandoning an approved native reconciliation now requires a fresh
  before-state read for every operation. Abandoning an unknown one now requires
  a read for its pending operations too. A pending operation may already have
  been sent before an interruption, so abandoning it without a read and
  preparing it again could have repeated the change. Each read must be newer
  than every read the record already holds. An approved reconciliation whose
  target has since moved to a third state can be settled as superseded with the
  same reads.
- An unknown workspace import can now be abandoned when a fresh, complete
  Linear read matches its approved before-state. Previously it could only leave
  attention as applied. An approved import must still be reconciled first.
- Settling an unknown prepared change now rejects a read that is not newer than
  its approval snapshot and every retained read.
- Preparing a change whose earlier record was abandoned or superseded now
  creates a new record that needs its own approval. Previously Merlin returned
  the settled record, which could not be applied. Approval cannot refer to a
  settled record. Approved records that 0.21.0 abandoned without evidence stay
  blocked.
- The updater now refuses a version other than the one you approved before it
  runs a Claude Code plugin update or a Codex local reinstall, instead of
  installing first and failing the version check afterward. A Codex marketplace
  upgrade still checks the version after the upgrade, because the new version
  is not known before it.
- The updater now keeps the Merlin state directory at `0700` and its database
  at `0600`, matching what the server requires, including when it runs before
  the server has ever started or finds wider modes left by an earlier version.
  A database that holds only the updater's notice table no longer gets a
  pre-migration snapshot on the first server start.
- The documented state backup command now runs from any working directory on an
  installed Claude Code or Codex plugin by setting `PYTHONPATH` to the plugin
  root, which is two directories above the `skills/merlin` directory, and
  passing `-P` so a `merlin_server` directory in the working directory is not
  used instead.

## 0.21.0 - 2026-10-08

### Fixed

- Tool calls that omit required inputs now return an actionable
  `invalid_tool_input` error naming the missing fields instead of an internal
  server error. Rejected calls leave Merlin state unchanged and can be retried
  with complete input.
- Merlin now stops at startup with a clear message on Python older than 3.11
  instead of failing later on timestamp parsing.

### Changed

- Merlin is now public under the MIT license, distributed from the
  `rowbradley/merlin` marketplace. The marketplace is renamed from
  `merlin-private` to `merlin`, so installs from the private alpha must be
  reinstalled once; local Merlin state in `~/.merlin` is unaffected.
- Issue capture and agent pickup use a bundled generic issue standard. A team
  can substitute its own by adding it as a key document whose purpose names it
  as the issue standard.
- Codex Refresh source workers prefer the newest Luna model the runtime offers
  at low reasoning, and Fast background coordination prefers the newest Sol
  model at medium reasoning. The workflow checks offered models and preserves
  explicit user preferences and the existing direct or foreground fallback.
- A quick-start guide covers prerequisites, native connector setup for each
  host, a read-only first run, per-person local state, and the Linear labels
  that checkout uses.

## 0.20.0 - 2026-09-11

### Added

- Opt-in experimental issue preparation retains bounded assessments for assigned
  and relevant unassigned active-project issues beyond the six-item brief. Exact
  item reads include preparation and assessment age, while native host heartbeats
  can prepare reviewed work between sessions without creating a task per cycle.
- Preparation records keep source versions separate from semantic obligation
  facts, preserve human working notes and dispositions, and reject assessment
  metadata in obligation facts. Memory pruning protects human decisions and
  current brief items; a full protected memory fails closed instead of evicting them.

Issue preparation remains experimental and requires explicit opt-in. This
release does not claim validated autonomous issue closure. Required-source
refresh and external-write approval rules remain in force.
Each host keeps its task and schedule as user configuration; installing Merlin
does not create or activate recurring work.

### Changed

- Ordinary Refreshes prefer bounded source triage by economical native workers.
  Codex source workers use Luna at low reasoning, while the coordinator keeps
  ranking, verification, and state writes. Direct fallback preserves required
  source coverage when delegation is unavailable or unnecessary.
- Merlin Fast explicitly routes its background coordinator to Terra at medium
  reasoning on Codex and prohibits recursive delegation. The cached first
  answer and opt-in issue-preparation trial keep their existing boundaries.
- Every Merlin invocation now checks whether a stable-release lookup is due,
  including fresh cached Fast answers and later workflows in the same session.
  This closes paths that could skip update discovery indefinitely. Remote
  checks remain daily at most, meaningful update notices weekly at most, and
  inactive installations check on their next use.
- Repository blast-radius reviews now include the bound Codex preparation task
  and heartbeat when Merlin behavior or scheduling changes, checking saved
  instructions, run limits, activation, timing, expiry, and notification behavior.

## 0.17.1 - 2026-09-10

### Fixed

- Linear-first Refresh now shows Linear in the brief and latest-attempt coverage
  summaries. Linear coverage was already required and stored; the read-back no
  longer hides it behind the older Calendar, Gmail, and Slack-only projection.

## 0.17.0 - 2026-09-09

### Added

- Repository-scoped unfinished-work reconciliation covers Codex and T3,
  including archived threads, old branch-only work, remote-only work, and dirty
  changes on merged heads. Repeat reports retain every unresolved item with
  evidence and an exact next action independently of the six-item daily brief
  and its mail/calendar/Slack dependencies. Native run history owns the report;
  no lane database or automatic cleanup is added.

### Changed

- Merlin now asks during onboarding whether Linear is the user's primary work
  system. When selected, Refresh reads Linear first, requires successful Linear
  coverage, and ranks ready product work from Linear ahead of newer coordination
  that is waiting on another owner. The private per-instance preference can
  also preserve the existing communication-led refresh.
- Requests to update Merlin and Linear for active projects now explicitly use
  scoped reconciliation, reserving a full attention refresh for priority review
  or necessary broader evidence. Project updates distinguish verified facts
  from an unchanged cached ranking and retain unrelated administrative records.
- Execution tasks retain issue-level closure through verified check-in;
  coordinators own project summaries and consolidate routine worker progress.
- Merlin now reuses informed execution approval for an unchanged routine
  reconciliation when the user already saw every provider, target, action,
  proposed before/after outcome, and practical consequence. Internal manifest
  IDs and hashes no longer trigger a second approval prompt; material changes
  still require a new decision.
- Zoom-backed meeting reconciliation now uses raw transcript items from exact
  assets as primary evidence. Missing, empty, unreadable, or access-blocked
  transcripts create a visible **Needs you** alert without persisting transcript
  bodies or changing Granola-configured runs.

### Fixed

- Linear's inserted blank line after Merlin's opening brief marker, before a
  heading, no longer makes a verified project update appear unknown. Human text
  outside the managed block and all target/content checks remain strict.
- Workspace-import issues must now match a declared Jira tenant and issue key
  or the exact path of a declared Google Drive document. Merlin revalidates the
  binding before approval.
- Native reconciliation now accepts a status-only GitHub Project change while
  preserving dependency ordering whenever relationship operations are present.

## 0.15.0 - 2026-09-03

### Fixed

- Current brief work now stays ahead of Admin review and reconciliation records
  in Merlin's bounded orientation. Merlin Fast recommends productive work first,
  labels operating-state attention as Admin, and keeps unknown write outcomes
  visible without treating them as global blockers.

## 0.14.0 - 2026-09-03

### Added

- Unknown prepared changes and native reconciliations can now be retired
  locally as `superseded` after fresh, complete, identity-matched provider
  reads prove a newer third state and the user confirms the old record is
  obsolete. The settlement preserves prior receipts and never writes to the
  provider.

### Fixed

- Linear project-brief verification now accepts Linear's formatting
  normalization inside Merlin's managed brief block while still requiring
  human-authored text outside the block to match exactly.

### Changed

- The private SQLite schema advances to version 2 and migrates existing
  settlement records before enabling the new terminal resolution.

## 0.13.0 - 2026-09-03

### Changed

- Linear issue drafting now reads the shared issue standard once per task
  before a new issue or material rewrite. Titles and descriptions lead with the
  human outcome and why it matters, while metadata-only edits and execution
  avoid the extra document read.

## 0.12.1 - 2026-09-02

### Changed

- `read_merlin` no longer opens a custom interactive brief card. Merlin keeps
  the native tool result and text brief, while the removed card remains
  recoverable from Git history if a focused visual use case emerges later.

## 0.12.0 - 2026-09-02

### Added

- Private per-instance cloud-backup settings now store an exact Google Drive
  account, folder, and cadence. Each full Merlin loop checks server-derived
  recency, creates a consistent SQLite snapshot when due, verifies the private
  Drive files by read-back, and records the successful receipt separately from
  the user's preferences. The standing authorization creates new files only;
  it never shares, overwrites, moves, or deletes backups.

### Fixed

- Full briefs now use one server-owned complete read instead of model-managed
  paging and exact-read fan-out. The response names every unresolved current
  and backlog record, provides bounded source-backed grouping context, omits
  private brief facts, source and artifact locators, and invalid URLs, and
  fails closed at its record or response-size limit.

## 0.11.2 - 2026-08-31

### Fixed

- Full briefs now group work by project and carry priority through section
  order, project context, and dependency language. Active decisions receive
  enough context to act; identifiers remain trailing links.
- Unresolved operating records remain visible by name without receiving equal
  narrative weight. Compact lines show the affected objects, current state,
  remaining check, and next owner in both Codex and Claude text output.
- Refresh now keeps the title, `why_now`, and `next_action` separate. The title
  says what to do, `why_now` says why the item belongs now, and `next_action`
  says what clears it.

## 0.11.1 - 2026-08-31

### Fixed

- Merlin Fast and first-contact answers present the brief's shape — a bold Now
  line with its why, then linked Needs-you titles — instead of one dense
  paragraph.
- Merlin replies lead with product content and never narrate workflow routing,
  skill or flow names, or internal passes; a background dispatch is announced
  in one short clause at most.
- Linear references render as clickable links in every Merlin output, not
  only queue presentations.

## 0.11.0 - 2026-08-31

### Added

- `$merlin` is now the single entry point meaning "use Merlin's context for
  this": the core skill routes intent to the owning workflow, bare `$merlin`
  brings the brief and key documents into the live discussion (or answers
  what's next when there is no topic), composite asks compose into one
  approval preview, and paste-ready outputs arrive in one fenced block. Every
  bundled skill remains directly invocable.
- A greeting or identity question addressed to Merlin now answers in one
  line and then gives the Merlin Fast brief unprompted, instead of listing
  capabilities and waiting to be asked to open.
- Attention items now render Linear issue and project references as
  clickable links whenever the identifier or URL is known.
- Merlin Fast: quick-start asks such as "what's next" and "get me started"
  answer from the cached brief in at most two orchestration calls with one
  provisional first action, then a background agent runs the full Refresh and
  reports only the delta. A fresh, healthy brief skips the background loop, and
  the automatic release check moves off the fast path.

### Changed

- Meeting reconciliation and the canonical meeting-source setting moved to the
  bundled `merlin-meetings` skill, and the automatic release-check timing
  moved to `merlin-update`, which now solely owns update checking. The
  procedures themselves are unchanged; each extracted skill carries the
  invariants that bind it when loaded alone.
- Refresh why-now lines now name the Linear project or key document each
  candidate serves, or say that no stated direction covers the item. Capture
  gives new issues a project home when one exists or is being created and
  discloses a project-less issue in the preview.
- Refresh ranks candidates through an explicit screen — enabler or blocker,
  critical or nice-to-have, now or later — so blockers and critical work
  outrank merely recent items.
- Capture and workspace import scope new work to 1–3 people over 1–3 weeks by
  default and propose staged slices for larger asks, while preserving
  authoritatively defined larger outcomes and surfacing the staging choice in
  the preview.

### Fixed

- After a reconciliation or capture applies during a session, the brief no
  longer asks the user to approve that same change again; the affected item
  stays in its projected position labeled as verified applied, and the next
  recommendation comes from the first still-actionable item. Cross-session
  staleness still resolves at Refresh.

## 0.10.1 - 2026-08-31

### Fixed

- Merlin now checks the exact outbound body of comments and other shared
  messages it originates or materially rewrites, and appends the selected
  `*✦ Drafted with Merlin*` label when required. Verbatim human wording and
  structured fields remain unsigned.

## 0.10.0 - 2026-08-31

### Changed

- New Linear issues captured from conversations, meetings, documents,
  investigations, or other available context now default to cold-start-ready
  descriptions. Merlin preserves confirmed context, decisions, open questions,
  authority, scope, first action, and verification unless the user explicitly
  requests a tracking-only issue.

## 0.9.1 - 2026-08-31

### Fixed

- Supervised Linear and GitHub reconciliation now takes a separate apply-bound
  evidence read after preparing a refreshed preview. Merlin reuses the
  preparation result and records each provider read-back before starting a
  dependent operation, which avoids stale-evidence failures and redundant
  operating-state reads.
- Claude can now start Merlin from any project directory. Its MCP command uses
  an installed plugin entrypoint under Python isolated mode instead of relying
  on a working-directory field that Claude does not honor.

## 0.9.0 - 2026-08-31

### Added

- The designated canonical scheduled Merlin cycle now inspects at most one
  native reconciliation that has remained approved or unknown for 24 hours.
  Fresh provider reads can record a landed write or prove locally that the
  remaining write did not land; the pass never replays a provider mutation.

### Changed

- Merlin now keeps the top-ranked current brief item in Now, with unresolved
  operating records immediately after it in Needs you. Backlog reads list
  in-flight records oldest first so bounded reconciliation reaches the stalest
  item deterministically.
- Daily reconciliation reports add a compact Today section when the request
  includes planning or prioritization: one primary lane, one coordination
  action, and the current blocker.

### Fixed

- Bounded backlog reads can filter in-flight records by kind before paging, so
  older workspace-import records cannot hide the native reconciliation chosen
  by scheduled hygiene.
- Local settlement results now say that the current call issued no provider
  mutation instead of claiming that no earlier provider write occurred.

## 0.8.2 - 2026-08-28

### Fixed

- Linear read-back now treats trailing horizontal whitespace moved across a
  closing bold marker as provider formatting. Exact text and emphasis still
  have to match, so provider-normalized descriptions can reconcile without
  hiding changed labels, prose, or issue references.

## 0.8.1 - 2026-08-28

### Added

- Private per-instance meeting-source configuration. A user can select Granola
  or Zoom as the canonical meeting content source while Calendar remains the
  occurrence identity anchor; the setting does not change Merlin's packaged
  default or any other user's instance.

### Fixed

- Supervised Linear capture and workspace import now accept provider-canonical
  issue descriptions up to 20,000 characters and safely normalize Linear's
  same-workspace issue-reference expansion. Verified creates no longer remain
  unknown solely because Linear expanded readable references after the write.

## 0.7.0 - 2026-08-18

### Added

- Local-state recovery tooling now inspects integrity and schema versions,
  creates consistent manual or transfer snapshots, restores only an explicitly
  selected snapshot, and preserves a corrupt live database for diagnosis.
- Key documents: a user-curated list of at most ten reference documents
  (product spec, roadmap, team norms, project briefs) that Merlin always knows
  exist. Merlin offers setup once when the list is empty, verifies it can read
  each document before saving, and stores only the title, locator, one-line
  purpose, optional Linear project, and timestamps. Refresh ranks with their
  titles and purposes; Think it through, Capture, handoff, and Reconcile read
  matching documents live and cite them as `key_document` source references.
- During Refresh, Merlin re-reads each key document's title and records the
  result. A document Merlin can no longer read becomes a Needs you item with a
  Fix action until access is restored, the locator is changed, or the document
  is removed.
- Attention backlog: prepared shared-change records older than a day and older
  than the current brief move out of Now and Needs you into
  `attention_backlog`, so historical previews no longer bury current work.
  Approved and unknown records always stay in the primary queue.
- `settle_operating_record` abandons a prepared record, an approved native
  reconciliation with no receipt, or an unknown native reconciliation whose
  fresh read-backs prove the write never landed. Local only; age alone never
  resolves a record. The widget shows the backlog count with a Review action,
  and the skill gains a "Tidy the attention backlog" flow.

### Changed

- Merlin's default model-facing read is now a bounded, non-duplicative
  orientation projection. Exact item, refresh, and paginated backlog scopes
  expose additional detail only when requested; operating-state reads default
  to compact summaries and reserve complete history for explicit diagnostics.
  Attention items now carry stable IDs, status, timestamps, and only the
  actions valid for that record type; required-source coverage is status-only
  by default and exposes bounded diagnostics in Refresh scope.
- The product spec now defines local branch/worktree lanes as a tool-neutral,
  read-only projection derived from Git. Cope is the current optional
  implementation; the README and first-run offer name it as an optional
  companion, and Merlin reports `unavailable` local-lane coverage without it.
- Daily work reconciliation now automatically reads one compatible lane
  projection per repository and preserves its freshness and coverage. A Merlin
  pass that also asks about recent GitHub, Linear, commit, branch, worktree, or
  T3 activity routes through that complete audit. Reconcile-existing-truth uses
  the same projection as discovery evidence without letting it authorize a
  provider write by itself; Cope's historical ledger remains request-driven.
- Native read-backs name the object they verify: `provider_identity` is now
  `observed_target_id`, its schema says what to supply, mismatch messages
  include the expected target, and each operation result carries
  `expected_target_id`. Existing databases rename the column during the
  versioned migration; stored read-backs are presented under the new name.

- Local Merlin brief payloads are schema version 2. The shared SQLite database
  now has a separate explicit schema version with ordered transactional
  migrations. Existing state receives an integrity-checked pre-migration
  snapshot before the first migration; failure leaves the original untouched.
  The live directory becomes owner-only (`0700`) and database sidecars become
  owner-only (`0600`). Existing updater and legacy audit records are preserved
  without adding them to model-facing reads. Rollback to 0.6.0 restores the
  recorded payload-v1 snapshot rather than attempting a lossy down-migration.

## 0.6.0 - 2026-08-13

### Added

- Meeting reconciliation now has a narrow fallback when no authoritative
  meeting capture can be resolved: it may read one exact occurrence-dated
  section from one Calendar-attached Google Doc. Merlin reports that evidence
  as partial coverage and stops closed when the section is absent or ambiguous.

## 0.5.1 - 2026-08-13

### Fixed

- Codex marketplace updates now verify the installed version against the
  checked-out marketplace manifest, so omitted or stale availability listings
  cannot produce false success.
- Native Linear reconciliation now treats generated issue-link markup as
  formatting only when its workspace and issue key match the approved target,
  and also binds the UUID when that identity is available.

## 0.5.0 - 2026-08-13

### Added

- A lean meeting-reconciliation policy now starts from full Calendar event
  metadata, uses native Zoom meeting assets when available, and falls back to
  signed-in Zoom Hub My Notes for interactive Google Meet captures. It treats
  the occurrence as evidence rather than issue identity, checks current work
  across origins and assignees, surfaces neutral ownership and competing work,
  and ignores unchanged repeat discussion. One designated provider-native
  scheduled Merlin cycle may run the normal Refresh and then conditionally run
  this read-only phase without adding a second job, Merlin state, or a daemon;
  noncanonical personal runs do not duplicate it, raw transcripts remain
  outside Merlin state, and shared writes remain supervised.
- Merlin now performs bounded stable-release checks with silent patch and weekly
  minor-or-major update notices, persistent per-host cadence, explicit
  approval, and installed-version readback before reporting an update as
  complete.

## 0.4.1 - 2026-08-13

### Fixed

- Native Linear reconciliation now recognizes Linear-generated issue-link
  markup as an unchanged description only when the visible issue identifier and
  URL agree, avoiding false `unknown` outcomes without masking real edits.

### Changed

- Merlin's issue-writing workflows now keep people as the actors and describe
  installations, environments, accounts, workspaces, or data as the things
  being migrated or updated.

## 0.4.0 - 2026-08-12

### Added

- A compact operating-state orientation view with exact-record drill-down and a
  read-only shadow validator. Merlin now uses the compact view during its own
  workflow while retaining the full tool response as the compatibility default.
- A dedicated `$daily-work-reconciliation` skill that audits a local workday
  across root T3 activity, every relevant repository and worktree, GitHub,
  Linear, bounded work context, and Merlin; it distinguishes shipped and
  local-only work, preserves unfinished lanes, and fails closed when material
  coverage is unavailable.
- A concise weekly and project update workflow that combines Merlin context with
  exact current evidence, preserves the user's edited voice, and keeps drafting
  read-only and separate from shared publication.
- A human-first Linear agent-pickup standard with an explicit cold-start gate
  for captured work likely to cross to another person, agent, or future
  session.
- One cross-host Merlin release packaged for both Codex and Claude Code,
  with the shared skills, MCP server, assets, and operating policy sourced from
  the same commit.
- A cross-host `$merlin-update` workflow with thin Codex and Claude adapters,
  native marketplace and plugin commands, and authoritative installed-version
  readback before success is reported.
- A shared communication contract linking Merlin's canonical Linear project,
  changelog, GitHub releases, engineering pull requests, and announcement
  channels without creating competing sources of truth.
