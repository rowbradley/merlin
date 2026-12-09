---
name: merlin-update
description: Check or update a Codex- or Claude-installed Merlin plugin through the current host's native plugin manager. Use when the user asks to update or upgrade Merlin, check whether Merlin is current, reinstall Merlin from an updated local development source, troubleshoot a stale Merlin installation, or asks how Merlin auto-updates.
---

# Merlin Update

Use the Codex or Claude plugin manager as the only installer and cache writer. The bundled helper keeps version comparison, result formatting, and fail-closed readback shared while using a thin adapter for each host's inventory and update commands.

## Select the host

Resolve `scripts/merlin_update.py` relative to this `SKILL.md`, then select the current host explicitly:

- In Codex, pass `--host codex`.
- In Claude Code, pass `--host claude`.

Do not infer the host from which binaries are installed; both CLIs may be present on the same machine.

## Automatic release notices

Merlin may consider a remote release automatically once every 24 hours per host and may proactively offer a minor or major update at most once every seven days per host. The helper stores only the host, versions, and next eligible timestamps in `MERLIN_STATE_DIR/merlin.sqlite3`; it never stores release-note bodies.

When the automatic check runs: every top-level Merlin invocation except a question about Merlin itself that the Merlin skill's Dispatch answers directly, including fresh cached Fast answers and existing scheduled runs, runs the local `check-due` action after its first usable response and before completing the invocation. Do not restrict this to the first workflow in a session or defer a fresh Fast answer's check to another workflow. The persisted due time controls remote access; a throttled local check ends silently without a GitHub read or host plugin command.

Use one owner per invocation: the top-level coordinator always performs the check itself. A Fast answer's check is independent of whether background Refresh is needed, can be dispatched, or completes. Background coordinators, source workers, and nested sibling flows do not repeat the check. The automatic check must not block or delay the requested Merlin workflow; a failed release read records its backoff with `check-failed` and is never a Merlin brief failure.

Regular use therefore attempts a release check at least weekly, normally on the first invocation after the daily due time. An inactive installation checks on its next Merlin invocation; this workflow cannot wake an idle host. Do not create a schedule or daemon for release checks. Remote installations compare against published stable GitHub Releases, not an unreleased source manifest or the host's marketplace cache.

First run the local due check, which does not contact a provider or invoke a host plugin command:

```bash
python3 <skill-directory>/scripts/merlin_update.py --host <codex-or-claude> check-due
```

When it returns `check_due`, use the current environment's native GitHub connector to reread the latest stable GitHub Release for `rowbradley/merlin`. Ignore drafts and prereleases. Pass its tag without the leading `v` to the helper:

```bash
python3 <skill-directory>/scripts/merlin_update.py --host <codex-or-claude> notice \
  --published-version <major.minor.patch> --checked-at <ISO-8601-time>
```

The result compares the running, installed, and published versions:

- `current`: the installed version is the published version.
- `silent_patch_available`: only the patch component differs; do not proactively notify.
- `recommended_update`: the published release crosses a minor or major version and may be offered.
- `notice_throttled`: a qualifying release exists but a notice was already shown within seven days; say nothing automatically.
- `restart_required`: the host inventory already contains a version different from the running skill; give the activation instruction and do not update again in this session.
- `development_install`: a local Codex development source owns its own version; do not compare it with GitHub Releases.
- `installed_ahead`: never downgrade to the published release.

If the automatic GitHub read fails, record a six-hour retry backoff and do not surface the failure during an unrelated Merlin workflow:

```bash
python3 <skill-directory>/scripts/merlin_update.py --host <codex-or-claude> check-failed \
  --checked-at <ISO-8601-time>
```

An explicit request to check Merlin bypasses the automatic cadence: reread the latest stable release, run `notice`, and report the installed and published versions even when the result is patch-only or `notice_throttled`. Do not report a cache-relative `status` result as proof that the GitHub Release is current.

## Check status

Run:

```bash
python3 <skill-directory>/scripts/merlin_update.py --host <codex-or-claude> status
```

Treat the returned fields as the source of truth:

- `current`: the installed version matches the version known at its configured source boundary.
- `update_available`: the host's cached marketplace or configured local source has a different version.
- `update_strategy: marketplace_upgrade`: Codex owns Git fetch, staging, cache replacement, and rollback.
- `update_strategy: local_reinstall`: a Codex local source has a different manifest version and Codex can reinstall it into the managed cache.
- `update_strategy: marketplace_update_then_plugin_update`: Claude refreshes the exact marketplace, updates the exact installed plugin and scope when needed, and then rereads its inventory.
- `source_revision`: the exact Git commit at the configured source. A `+dirty` suffix discloses an uncommitted source and must not be presented as an immutable release. Git-backed status fails closed when Git cannot verify the revision or checkout cleanliness.

Status is read-only. It reflects the host's current marketplace cache and does not contact a remote repository. A status of `current` therefore means current relative to that cache, not necessarily the remote Git ref.

## Apply an update

Run this only when the user approved the exact version after seeing the version, material release impact, and activation consequence. Immediately before applying a Git-backed update, reread the latest stable GitHub Release and host inventory. If the stable version differs from the reviewed version, present the changed target and request approval again. Then run:

```bash
python3 <skill-directory>/scripts/merlin_update.py --host <codex-or-claude> update \
  --expected-version <approved-major.minor.patch>
```

For a local development reinstall, use the freshly read local source version as `--expected-version`; do not query GitHub or change the configured source.

For Codex Git installs, the helper targets only Merlin's configured marketplace. For Codex local development installs, it reinstalls the existing plugin ID only when the source manifest version changed and never fetches or edits the checkout.

For Claude, the helper first refreshes only the `merlin` marketplace, rereads the cached Claude manifest, and updates only `merlin@merlin` in its existing scope when the version changed. It does not pass `--yes`; a changed plugin command must remain reviewable rather than being accepted automatically.

The helper reports success only after a fresh host inventory readback shows that the installed version matches the selected source and `--expected-version`. Do not infer success from a marketplace or plugin update command alone. If the host installs a different version, report the exact observed mismatch, do not claim success, and do not retry.

- For `activation: new_session_required`, tell the user the `from_version`, `to_version`, and that a new Codex task or session is required. Perform no further Merlin work in the current session.
- For `activation: reload_plugins_or_new_session`, tell the user the versions and ask them to run `/reload-plugins` in Claude Code. A new Claude session is the fallback. Perform no further Merlin work until one of those activation steps completes.
- For `activation: not_required`, no plugin cache change occurred.

If the command fails, report the error and the last verified installed version when available. Do not retry an ambiguous update. Fresh-read the host inventory first.

## Safety boundaries

- Never edit either host's installed-plugin cache or marketplace snapshot directly.
- Never run `git pull` in a local Merlin checkout as an installation update.
- Never edit or bump a source manifest from this workflow. Source changes belong to development and release work.
- Never replace, remove, or migrate the configured Merlin installation source.
- Never update every marketplace; target Merlin's configured marketplace only.
- Do not create a background daemon or change global host settings.
- Keep the shared updater policy host-neutral. Host-specific inventory, update commands, and activation instructions belong only in their adapters.
