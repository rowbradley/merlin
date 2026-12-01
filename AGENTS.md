# Merlin repository guidance

## Product

Merlin is a local, model-led operating layer. It turns permitted work context
into a prioritized attention queue and supervised, verified changes in systems
such as Linear and GitHub.

Lead with the practical product impact of a proposed change. Treat changes to
workflow policy, prompts, schemas, state transitions, approval behavior, source
retention, and user-facing status as product changes.

## Product invariants

- Consequential external writes require informed human approval after a
  reviewable provider, target, action, proposed before/after outcome, and
  practical consequence. A later exact manifest within those facts is
  verification, not a second decision.
- Refresh approval-bound evidence and destination state before applying a write.
- Never report an external action as complete from a mutation response alone.
  Require provider read-back and successful local reconciliation.
- Preserve `unknown` outcomes for recovery. Do not retry an ambiguous mutation
  until authoritative read-back resolves its outcome.
- Keep external provider access in native connector tools. Do not add connector
  clients, credentials, or provider mutation code to the local Merlin server.
- Treat Linear, GitHub, Jira, source documents, and meetings as authoritative
  for their respective shared facts. Merlin stores bounded operational memory,
  provenance, approvals, and verification receipts.
- Do not persist source bodies, raw transcripts, credentials, hidden reasoning,
  or unrelated personal context. Store only bounded facts, locators, versions,
  evidence locations, and durable decisions.
- Derive user-facing Now and Needs you from `attention_items`.
- Preserve the last good brief when refresh fails and describe it as stale or
  following a failed refresh.
- Use the phrase `All clear` only when the projected state explicitly returns
  `all_clear: true`.
- Preserve human-authored provider content outside Merlin-managed regions.
- Keep operations revision-checked, idempotent, ordered, and fail-closed.

## Communication and release truth

Use one verified update and project it into the channels people already use.
Do not maintain independent status narratives in multiple systems.

- GitHub issues/Releases and `CHANGELOG.md` are the public status and release
  record. Keep outcomes, current focus, holds, success criteria, and source
  links current in the relevant GitHub issues when those facts materially change.
- `CHANGELOG.md` owns notable unreleased and shipped user-facing or
  operator-facing changes. Update **Unreleased** when a change affects product
  behavior, workflow policy, installation or compatibility, a trust boundary,
  or a relied-on operating experience.
- GitHub pull requests and commits own engineering evidence. A merge is not a
  release until the version is distributed and verified.
- GitHub Releases own the record of versions actually shipped. Build each note
  from the matching changelog section using `docs/release-note-template.md`.
- Slack and similar channels are notification surfaces only. Post a concise
  approved summary that links to the release and relevant GitHub issues rather than
  creating another status source.

Trigger updates from meaningful events rather than a fixed reporting cadence:

- Product outcome, priority, blocker, or success criteria changed: update the
  relevant GitHub issues.
- User-visible or operator-visible behavior changed: update **Unreleased** in
  the changelog as part of the pull request.
- A version was distributed and verified: publish the dated changelog entry and
  GitHub release note, then prepare any announcement.
- Nothing material changed: do not publish an update.

Apply the informed approval invariant above to every shared update. Derive the
update from authoritative provider read-back and disclose material gaps instead
of filling them from memory.

## Versioning and update notifications

GitHub Releases are the authority for versions that people can install. The
version on `main` or in `packaging/release.json` may describe unreleased work
and must not be presented as shipped until distribution and read-back succeed.

Before Merlin reaches 1.0, use these release meanings:

- **Patch (`0.x.y`)**: backward-compatible fixes, performance, documentation,
  packaging, or internal implementation changes that require no user action.
  A patch may be released and installed normally. Merlin must not proactively notify
  people about a patch-only difference.
- **Minor (`0.x.0`)**: a meaningful user-facing capability, workflow or policy
  change, new operation, trust or state-contract change, compatibility
  requirement, or anything people should proactively know about. A minor
  difference is eligible for a proactive update notice.
- **Major (`1.0.0`, then `n.0.0`)**: 1.0 establishes Merlin's stable public
  contract; later major versions contain incompatible behavior or a migration.

Choose the highest bump required by any shipped `Unreleased` entry and explain
the observable reason in release evidence. Reset the patch component on a minor
bump. Never hide breaking behavior or required user action in a patch. Before
1.0, an urgent fix that deserves proactive interruption receives a minor bump;
do not add a second urgency classification until a shipped requirement makes
version significance insufficient.

Merlin may check for a stable GitHub Release silently at most once every 24
hours per host. Patch-only differences stay silent. Minor or major differences
may be surfaced at most once every seven days per host; newer releases during
that interval are aggregated into the next notice. Explicit requests to check
or update Merlin bypass notification throttling. Automatic check failures must
not block ordinary Merlin work or be reported as a verified current version.

## Architecture

- `skills/merlin/SKILL.md` defines model workflow, approval boundaries, and
  user-facing operating policy.
- `skills/merlin-update/` owns version comparison, bounded update-notice
  receipts, and the Codex/Claude host adapters; native GitHub tools own release
  discovery and each host remains the only plugin-cache writer.
- `merlin_server/database.py` owns SQLite schema versions, transactional
  migrations, complete schema validation, snapshots, and restore safety;
  `merlin_server/state_cli.py` is the packaged operator interface.
- `merlin_server/schema.py` validates and projects the daily brief.
- `merlin_server/store.py` owns brief state and working records.
- `merlin_server/operating_store.py` owns prepared changes, immutable approval
  records, apply transitions, operation receipts, and reconciliation.
- `merlin_server/server.py` exposes the MCP protocol, tool metadata, dispatch,
  and the combined attention projection.
- `.app.json`, `.mcp.json`, and `.codex-plugin/plugin.json` define the packaged
  plugin surface.
- `tests/` contains the behavior and contract seams callers rely on.

Keep one owner for each invariant. When a workflow contract changes, inspect
the skill, server schema, state machine, manifests, and boundary tests
for coordinated updates; change only the surfaces actually affected.

## Working approach

Before editing:

1. Read `README.md`, `skills/merlin/SKILL.md`, and the relevant implementation.
2. Read the current specification or plan only when it governs the requested
   milestone. Historical plans are context, not automatically current truth.
3. Inspect the current branch and working tree. Preserve unrelated changes.
4. Identify the owning boundary and the behavioral test most likely to catch
   the regression.

Prefer a root-cause correction within the existing architecture. Avoid parallel
state paths, duplicated approval policy, speculative abstractions, and new
dependencies without a demonstrated need.

Do not edit an installed plugin cache under `~/.codex/plugins/cache`. This
repository is the source; installation or packaging is a separate step.

## State and privacy safety

Production state defaults to `~/.merlin/merlin.sqlite3`.

- Never use production state for tests, fixtures, or exploratory mutation.
- Use `tmp_path` in tests or set `MERLIN_STATE_DIR` to a temporary directory.
- Preserve compatibility with existing SQLite state unless an explicit
  migration decision says otherwise.
- Add regression coverage for legacy-state reads when schemas or persistence
  behavior change.
- Keep database migrations ordered and transactional through
  `merlin_server/database.py`. Advance SQLite `user_version` only after a
  verified pre-migration snapshot and complete schema validation.
- Keep the live state directory at `0700` and database sidecar files at `0600`.
  Backups belong outside the live directory; use
  `python3 -m merlin_server.state_cli` for inspection, backup, migration,
  restore, rollback, or device transfer from either host package.
- Keep tests deterministic and offline. Do not perform live connector writes
  during the local test suite.

## Verification

The runtime uses only the standard library. The test suite needs `pytest` and
`mcp`, declared as the `dev` dependency group in `pyproject.toml`. `uv run`
installs them into `.venv` on first use. Without uv, create a virtual
environment, run `python -m pip install --group dev` (pip 25.1 or newer), and
drop the `uv run` prefix.

Run the narrowest relevant behavioral test while developing.

Common targeted checks:

```bash
uv run python -m pytest -q tests/test_store.py
uv run python -m pytest -q tests/test_operating_store.py
uv run python -m pytest -q tests/test_server.py
```

Before handing off a change that affects packaged behavior, run:

```bash
uv run python -m pytest -q
```

Name any checks not run and any material verification gap. Passing tests are
insufficient if they would not detect a broken approval, privacy, persistence,
provider-boundary, or reconciliation invariant.

## Review priorities

Treat these as blockers:

- external writes without exact approval;
- claiming success without authoritative read-back;
- ambiguous mutations being replayed;
- source bodies or credentials entering durable state;
- human-authored provider content being overwritten;
- stale revisions or changed manifests inheriting approval incorrectly;
- partial initialization or corrupt state being treated as valid;
- user-visible attention disappearing before verified completion.

Separate blockers from optional cleanup.
