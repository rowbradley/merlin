# Merlin

Merlin is a local MCP server and skills plugin for Claude Code and Codex. It
keeps a daily priority brief, helps you choose the next useful action, drafts
updates from connected evidence, and previews shared changes for your approval.

Start with the [Quick start](docs/quick-start.md). You install Merlin and
authorize native connectors in your own host. Your local brief and decisions
stay private to your instance; Linear holds shared work.

Merlin supports macOS and Linux. Windows is not supported yet.

`$merlin` means "use Merlin's context for this" — say it and describe what you
want; Merlin routes to the right workflow. For example:

- “$merlin — what should I start?”
- “$merlin” in the middle of a discussion, to bring your brief and key
  documents into it.
- “Do a $merlin loop and help me plan what's next.”
- “$merlin, get this into Linear.” (from this chat, meeting notes, a
  transcript, a document, or a Codex task ID)
- “Use $merlin to assign a teammate a new lane.”
- “$merlin, reconcile my last two meetings with current Linear work.”
- “$merlin, draft this week's update from current project evidence.”
- “$merlin, prepare this Linear issue for reliable agent pickup.”
- “$merlin, reconcile this Linear and GitHub workspace from the latest
  evidence.”

You never have to name a workflow, though every bundled skill remains directly
invocable: `$daily-work-reconciliation`, `$merlin-meetings`,
`$linear-agent-pickup`, `$linear-work-protocol`, and `$merlin-update`.

Ordinary refreshes prefer up to two economical native workers for bounded
source triage. On Codex these use the newest fast model the runtime offers at
low reasoning. The coordinator keeps priority decisions, evidence verification,
and local state writes. Small scans or unavailable worker capabilities fall back to direct collection. Fast's
background coordinator prefers the newest mid-tier model the runtime offers at
medium reasoning without child agents.
This does not enable experimental issue preparation or recurring work. See
[Refresh delegation](skills/merlin/references/refresh-delegation.md).

“Update Merlin and Linear” during project work reconciles those projects and
reports verified changes and remaining blockers. It does not automatically scan
mail and calendar or refresh the full attention ranking. Existing working records
and verification receipts retain the result; ask to refresh priorities when the
cached brief needs reranking. The execution task owns issue-level closure, while
the coordinator keeps project summaries current.

Merlin bundles a lightweight `linear-work-protocol` for every agent that creates, updates, begins, or releases Linear issue work. Before drafting a new issue or materially rewriting one, the protocol reads the issue standard once for that task. If your Merlin key documents include one whose purpose names it as the issue standard for the target team, it reads that document through the native connector and follows it; otherwise it follows the bundled [Issue standard — human brief + agent pickup](skills/linear-agent-pickup/references/issue-standard.md). No configured team standard is required. An unreadable configured standard stops the draft with an explicit gap. The protocol leads with the human outcome before implementation detail. New issues captured from a conversation, meeting, document, investigation, or other available context default to cold-start-ready descriptions unless the user explicitly requests tracking-only capture. Each issue keeps exactly one existing descriptive label and may additionally carry `Checked out` while execution is active. Agents fresh-read before checkout, refuse duplicate execution when that label is present, verify the added label before work, and remove and verify it on release. Loading this protocol does not open or refresh Merlin.

Merlin also bundles `linear-agent-pickup`. It keeps the Linear description human-readable and adds only the confirmed context, decisions and open questions, authority, remote baseline, first action, execution packet, and verification needed for reliable agent pickup. Every context-derived issue must pass a provider-backed cold-start gate before Merlin calls it pickup-ready unless the user explicitly chose tracking-only capture.

For a complete daily audit, `$daily-work-reconciliation` checks relevant root sessions from your authorized hosts, repositories and worktrees, GitHub and Linear state, and bounded work context before refreshing Merlin. For each repository it reads one compatible tool-neutral local-lane projection when a producer is exposed and records `unavailable` coverage otherwise; it does not infer a live holder. It keeps provider writes and cleanup separate, calls out incomplete coverage, and distinguishes delivered outcomes from checkpoint, duplicate, branch-only, and uncommitted activity.

Ask Merlin to “find unfinished work” for a repository-scoped execution report.
It includes old and archived threads, branch-only and remote-only work, and
dirty changes even when the checked-out commit already merged. Every
unresolved item has its retained evidence and a concrete next action; missing
intent or ownership stays explicit. A repeat run keeps unresolved and deferred
work visible until current evidence proves delivery or an explicit disposition.
This report has no six-item brief limit and does not depend on mail, calendar,
or Slack availability. One authorized native heartbeat can repeat it using
local repository access and native run history. The workflow adds no Merlin
lane database, automatic thread settlement, or cleanup permission.

For a weekly or project update, Merlin uses its current brief for orientation, checks the exact shared and repository evidence needed for material claims, and returns one paste-ready draft. It prioritizes the largest product change, uses numerals for measured facts, distinguishes production-ready work from deployed or production-verified work, and keeps source mechanics out of the draft. Cope can supply read-only project-continuity evidence when explicitly requested and available, but it is not stakeholder status or release truth.

For meeting reconciliation, the bundled `merlin-meetings` skill treats each Calendar occurrence as an evidence boundary rather than a Linear identity. A private per-instance setting can select Granola or Zoom as the canonical meeting content source without changing Merlin's packaged default or another user's instance. Merlin resolves permitted captures for the occurrence, compares actionable outcomes with relevant current projects and issues regardless of their origin or assignee, and surfaces neutral ownership, overlap, conflicting evidence, or a real decision without manufacturing duplicate work. On the Zoom path, raw transcript items from the native exact-asset response are primary evidence; generated summaries and notes only support them. Browser inspection is a recovery path, with raw export preferred over processing a long rendered page. Merlin fetches exact assets even when top-level Zoom flags report no transcript. An unavailable, empty, unreadable, or authentication-blocked transcript creates a visible **Needs you** coverage alert that supporting notes and adjacent meetings cannot suppress. When no authoritative capture can be resolved, the narrow fallback reads only one exact occurrence-dated section from one Calendar-attached Google Doc, reports partial coverage, and stops when the section is absent or ambiguous. One designated provider-native scheduled Merlin cycle may run the normal Refresh and then conditionally invoke the read-only meeting phase; it is not a second meeting job, and noncanonical personal Merlin runs do not repeat it. Scheduling and run history stay with the provider, so Merlin adds no daemon or second work-state store. Any shared write remains separately reviewable and approval-gated; Linear changes reuse Merlin's existing preview, provider read-back, and reconciliation boundary.

## Experimental issue preparation

Experimental issue preparation is available by explicit opt-in. Merlin can use
one host heartbeat to assess assigned and relevant unassigned active-project
issues between sessions, retain bounded context beyond the six-item brief, and
publish reviewed next actions through its existing Refresh. It preserves human
working notes and dispositions separately from assessment age and source versions.
Ask to try background issue preparation. The initial trial is one week with
three weekday checks; assessments are experimental model judgments, and source
freshness must still be checked before acting. It never closes or edits provider
issues automatically. See the [trial procedure](skills/merlin/references/experimental-preparation.md).

## Optional companion: Cope

Merlin works on its own. When [Cope](https://github.com/rowbradley/cope-pilot)
is already available in your session, Merlin reads its read-only local lane
projection and project-continuity view as extra evidence. Without Cope nothing
breaks: Merlin records local-lane coverage as `unavailable` and says so rather
than guessing. Merlin never writes Cope's files.

## Staying up to date

Merlin ships one shared release through native Codex and Claude packaging. Install it from the Git marketplace for your host:

- Codex:

  ```bash
  codex plugin marketplace add rowbradley/merlin --json
  codex plugin add merlin@merlin --json
  ```

- Claude Code:

  ```bash
  claude plugin marketplace add rowbradley/merlin
  claude plugin install merlin@merlin
  ```

- Every Merlin invocation, including a fresh cached Fast answer, checks locally
  whether a remote release check is due after giving its first usable response.
  Merlin checks the latest stable GitHub Release at most once every 24 hours per
  host. Regular use therefore checks at least weekly; an inactive installation
  checks on its next use. Patch releases are discovered silently.
  A minor or major difference may be offered at most once every seven days;
  releases shipped during that interval are aggregated into the next offer.
  Automatic check failures do not block Merlin or masquerade as a current
  installation.
- Say “Use `$merlin-update` to check Merlin” for read-only status, or “Use
  `$merlin-update` to update Merlin” for an immediate host-managed update with
  installed-version readback. Explicit checks bypass the automatic notice
  cadence. The helper selects the current host explicitly
  with `--host codex` or `--host claude`; it never guesses from installed
  binaries. Git-backed results include the exact `source_revision`; `+dirty`
  means the configured source is not an immutable clean checkout. Git-backed
  status fails closed if Git cannot verify the revision or checkout cleanliness.
- Each host remains the only writer of its plugin cache and marketplace state.
  Merlin does not run a background daemon, fetch Git directly, edit a cache, or
  change global host settings.
- After a Codex update, start another task or session. After a Claude update,
  run `/reload-plugins` or start another session before using Merlin again.
- A Codex development install from a local checkout remains local. When its
  source manifest changes, `$merlin-update` reinstalls that same plugin ID into
  the managed cache; it never pulls or edits the checkout.
- [GitHub issues](https://github.com/rowbradley/merlin/issues) record public
  outcomes, current focus, holds, and success criteria.
- [`CHANGELOG.md`](CHANGELOG.md) records notable user-facing and operator-facing
  changes. [GitHub Releases](https://github.com/rowbradley/merlin/releases) are
  the authoritative record of versions actually shipped.
- Pull requests and commits hold engineering detail. They are evidence for an
  update, not a substitute for product status or release notes.

Release notes use [`docs/release-note-template.md`](docs/release-note-template.md).
Slack or other announcements should be short notifications linking back to the
relevant GitHub issues and shipped release.

During onboarding, each local Merlin instance asks whether Linear is the user's primary work system. When enabled, Refresh reads Linear first and uses active initiatives, projects, issue priority, status, and milestones as the work hierarchy; the configured sources add commitments, deadlines, decisions, and changed facts. Merlin also asks which of Calendar, Gmail, and Slack the user has. Those are the configured sources, and all three are the default. Refresh needs at least one source, and Linear alone is enough when enabled. The configured sources, plus Linear when enabled, must all succeed before Merlin replaces the cached brief. Merlin does not read other refresh sources or report them as failed. Users who choose no primary work system refresh from the configured sources alone and are not asked again. Both preferences can be changed later and remain private to the local instance. Google Drive, vault files, Granola, and Zoom provide deeper context only for the item under discussion. Merlin uses connected native tools for source access and external actions.

Key documents are the user's small set of reference documents (product spec, roadmap, team norms, project briefs) that Merlin should always know exist. Merlin offers to set them up once when the list is empty, keeps at most 10, stores only the title, locator, one-line purpose, optional Linear project, and timestamps, and reads document bodies live through native connectors when a document's purpose matches the item or request. In a fresh installation, once your refresh sources are authorized, say “Set up my Merlin key documents.” and add the two to five documents your work depends on. During Refresh, Merlin re-reads each key document's title (never its body) and records the result; a document Merlin can no longer read becomes a Needs you item with a Fix action until access is restored, the locator is changed, or the document is removed. Working records and brief candidates cite the key documents that informed them as `key_document` source references. Existing installations upgrade in place: after updating, the first `read_merlin` shows an empty list and Merlin makes the same one-time offer.

For “capture this work,” Merlin reads the exact task, chat, meeting, transcript, or document; extracts one actionable outcome; and checks Linear for the team, project, owner, and duplicates. A Codex task is recorded directly as a versioned reference, without an intermediate handoff file. Any other source that is not already a file, such as the current chat or a Slack message, is saved as a short excerpt in a private `<state-directory>-captures` folder next to the state directory, and Merlin records that file. The excerpt stays there until you delete it, which is safe once the record is applied or settled. Merlin then presents one decision-ready TL;DR with the exact proposed write, necessary context, and material tradeoffs. Merlin stops before the shared write. Only explicit approval permits it to refresh the Linear facts, apply the native change, read it back, and reconcile it. Partial, mismatched, or failed results remain `unknown` and visible. Private source bodies stay out of local operating records; Merlin retains only their locator, version fingerprint, and evidence location.

Merlin stores state and private per-instance user configuration, including the primary work system and refresh sources, at `~/.merlin/merlin.sqlite3` with an owner-only directory
and files. Existing databases receive a verified pre-migration snapshot in
`~/.merlin-backups` before an ordered schema migration; a failed migration
leaves the original untouched. Use
`python3 -m merlin_server.state_cli status|migrate|backup|restore` for the
explicit operator path (from outside the plugin root, see the recovery guide
for the `PYTHONPATH` form), and read
[`docs/local-state-migration-and-recovery.md`](docs/local-state-migration-and-recovery.md)
before rollback, recovery, or device transfer. Set `MERLIN_STATE_DIR` to use
another state directory in tests and `MERLIN_BACKUP_DIR` to select a protected
snapshot directory outside it. Interactive Refresh remains manual in this
alpha. A designated scheduled Merlin cycle may commit the same normal Refresh;
its conditional meeting phase does not write Merlin state or any shared
provider.

A user can also configure an opportunistic private cloud backup in Merlin's
per-instance `user_config`: the exact Google Drive account and folder plus a
cadence in days. Every full Refresh checks the server-derived backup recency.
When due, Merlin creates an integrity-checked SQLite snapshot with the packaged
state CLI, uploads the snapshot and its JSON metadata through the native Drive
connector, verifies both objects by read-back, and records a bounded receipt
separately from the preference. This is not a daemon or independent schedule: a
week without a Merlin loop creates no backup, and the next loop catches up.
Configured authorization covers only new private files in that exact folder;
it never authorizes sharing, moving, replacing, or deleting Drive files.

## Compact operating reads

`read_merlin_operating_state` now defaults to `view: "compact"`. That view uses
aggregate queries for history counts and projects only prepared, approved, or
unresolved summaries; it does not decode resolved manifests, snapshots, or
read-backs. `view: "full"` remains an explicit diagnostic compatibility path.
Before presenting or reviewing a change, Merlin reads one target by passing its
attention summary `record_id` as `preview_id`, `workspace_import_id`, or
`native_reconciliation_id`. An exact read returns only that record and its
direct dependencies.

`read_merlin` returns a versioned, six-item orientation page. Each item appears
once in `attention_items` with a generic `record_id`, lifecycle `status`,
`updated_at`, and explicit `actions`. Current brief items are productive work
and precede operating records, so a waiting first item can fall through to
another current work item. Prepared changes, workspace imports, native
reconciliations, and unreadable key documents are presented as Admin. They
remain visible for review, verification, or cleanup without becoming Now while
current brief work exists. Without a current brief item, Admin may lead as
cleanup or verification rather than productive priority. Unknown state still
blocks its dependent operation chain. Titles, reasons, and next actions are
bounded summaries, while full facts require `scope: "item"` or an exact
operating-state selector. Merlin no
longer attaches a custom card to this result; the host renders the ordinary
tool result and Merlin presents the brief in text. Default source coverage
includes
only each required source's status; `scope: "refresh"` adds bounded scan time,
query scope, and source errors without forwarding arbitrary provider metadata.
Prepared records older than a day and older than the current brief are counted
in orientation but returned only by `scope: "backlog"`. That scope pages
`backlog_items` and lists approved or unknown `in_flight_items` separately,
oldest first. After its normal Refresh, the designated canonical scheduled run
filters the bounded backlog read to native reconciliations, then may inspect the
oldest result that has been in flight for at least 24 hours, at most one record
per run. It performs fresh provider reads without replaying a mutation, then
records verified after-state or settles verified before-state locally.
Interactive Refreshes do not run this pass.
Merlin otherwise abandons only records the user names with
`settle_operating_record`. An unknown record leaves attention only after fresh,
identity-matched provider evidence proves it landed, never happened, or has
been overtaken by a newer third state that the user explicitly confirms makes
the local record obsolete. Third-state settlement is local only, preserves
prior applied receipts, and never writes to the provider.

`scope: "full"` is the explicit presentation path for an opened brief, today's
pull, or a foreground Refresh. One server read returns the unresolved current
and backlog summaries once, plus bounded project and affected-object context from
the exact local records. It does not return brief `material_facts`, source
references, source or artifact locators, provider bodies, manifests, or
before/after values. Missing or invalid URLs are omitted; only observed
destination/provider URLs are eligible. Above 24 unresolved records or 25,000
serialized characters the read is shortened: every current item is listed, full
context goes to the first records that fit, the rest appear as one line each,
and backlog records that still do not fit are counted and left to the backlog
read. Default,
Refresh, backlog, item, and exact operating reads keep their existing contracts.

Run the read-only adoption gate against an explicit database before broadening
the rollout or changing the tool-level default:

```bash
python3 scripts/validate_compact_operating_state.py \
  --database ~/.merlin/merlin.sqlite3
```

The command exits unsuccessfully if actionable IDs or aggregate counts differ,
an exact record cannot be recovered, the revision changes during the run, the
database, WAL, or shared-memory file changes, the compact response exceeds
25,000 characters, or the response is less than 95% smaller than the full
canonical JSON. It reports
counts and sizes, not stored record bodies. This validates response size and
reviewability; it does not by itself prove lower SQLite query cost or end-to-end
latency.

For a workspace plan, Merlin reads versioned Jira/document sources and current Linear inventory, then stores one idempotent batch preview with explicit project reuse/creation, issue mappings, deliberate exceptions, and exclusions. After explicit approval it rechecks the destination, applies the exact manifest through native Linear tools, reads the full result back, and keeps partial or mismatched batches visible as `unknown`.

For existing work, “reconcile this workspace” records actual source coverage and one immutable ordered Linear/GitHub operation manifest. Approval binds the exact reviewed change and decision-relevant coverage after fresh source and target rereads. When the user already gave explicit approval after seeing every provider, target, action, proposed before/after outcome, and practical consequence, Merlin binds that informed approval to an unchanged prepared manifest instead of asking again for its internal ID or hash. Approval-bound local evidence is limited to exact files that can change the proposed operations; unrelated working-tree drift cannot cancel a shared write. If refreshed evidence produces the same manifest, unchanged destination values, and no meaningful coverage downgrade, Merlin continues under the existing approval while retaining the approval-bound reconciliation ID. It asks again only when the write or decision-relevant evidence changes. Each mutation is read back and durably recorded before dependent work begins. Merlin manages only an explicit block inside a Linear project description, preserves human-authored text, and treats connector read-back—not a local character count—as proof of provider acceptance. Relationship changes precede final GitHub Project status.

Run the local test suite with:

```bash
python3 scripts/sync_plugin_artifacts.py --check
claude plugin validate .claude-plugin/marketplace.json --strict
claude plugin validate plugins/claude
claude plugin validate skills --strict
uv run python -m pytest -q
```

The suite needs `pytest` and `mcp`, which `uv run` installs from the `dev`
dependency group in `pyproject.toml`. Without uv, create a virtual environment,
run `python -m pip install --group dev` (pip 25.1 or newer), then
`python -m pytest -q`.

## License

License: MIT.
