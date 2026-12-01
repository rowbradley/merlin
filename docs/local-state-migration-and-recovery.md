# Local state migration and recovery

Merlin keeps one authoritative local SQLite database per installation. SQLite
remains the supported store for the single-device, per-person product. A remote
database is not required for the current deployment.

Merlin 0.7.0 introduces database schema version 1, recorded with SQLite
`PRAGMA user_version`. This is separate from brief payload schema version 5:
the database version owns tables, columns, indexes, and ordered migrations;
the payload version owns the JSON document inside `merlin_state`.

## Upgrade behavior

The first `read_merlin` or local write after installing 0.7.0 initializes the
database through one storage interface. For an existing unversioned database,
Merlin:

1. restricts the state directory to `0700` and the database, WAL, shared-memory,
   and journal files to `0600`;
2. obtains SQLite's writer lock;
3. creates a transactionally consistent pre-migration snapshot outside the
   live state directory;
4. verifies the snapshot with `PRAGMA integrity_check` and writes owner-only
   metadata recording the application, database, and payload versions;
5. applies each ordered migration in one transaction, validates the complete
   schema and foreign keys, and advances `PRAGMA user_version` only on success.

The first database open in a Merlin process performs the complete schema,
foreign-key, and integrity validation. Later opens compare the file identity,
database schema version, and SQLite schema revision before using the validated
result. Ordinary row growth therefore does not trigger a complete history scan;
an explicit `status`, backup, migration, or restore still performs the relevant
full integrity check.

The migration preserves the updater's active notice state and two older audit
fields: settled-preview receipts and native-reconciliation lineage keys. Those
compatibility records remain local and durable, but normal compact and scoped
reads do not query or project them, so they add no model context cost.

The default live database is `~/.merlin/merlin.sqlite3`. The default snapshot
directory is `~/.merlin-backups`. `MERLIN_STATE_DIR` changes the live directory;
`MERLIN_BACKUP_DIR` selects another protected snapshot directory. Merlin refuses
a snapshot directory inside the live state directory. A cloud-synced directory
may hold closed snapshots only; never place the live database on Dropbox,
iCloud, or another active synchronization path.

Inspect or explicitly run the automatic migration from either installed host
package or a source checkout. The commands below run from the plugin root. From
any other working directory, run each as
`PYTHONPATH="<plugin-root>" python3 -P -m merlin_server.state_cli ...`, where
`<plugin-root>` is the source checkout, or the directory two levels above the
installed `skills/merlin` directory. `-P` keeps a `merlin_server` directory in
the working directory from being used instead:

```bash
python3 -m merlin_server.state_cli status
python3 -m merlin_server.state_cli migrate
```

`status` is read-only. `migrate` reports whether a migration ran and the exact
pre-migration snapshot. Migration failure leaves the original database and its
verified snapshot in place. A database created by a newer Merlin version fails
closed.

## Manual backup and transfer

Create a consistent snapshot before a device transfer or another operator-
selected checkpoint:

```bash
python3 -m merlin_server.state_cli backup --reason transfer
```

Copy the `.sqlite3` snapshot and its adjacent `.json` metadata, not the live
database. Stop the old Merlin host before the final snapshot. Restore and verify
on the destination before starting Merlin there; only one device may write the
private state.

When private cloud backup is configured, a full Merlin loop checks the
server-derived recency after its local refresh write. If due, the same state
CLI creates the closed snapshot; Merlin uploads that `.sqlite3` file and its
adjacent `.json` metadata to the exact configured private Google Drive folder,
reads both files back, and records a bounded receipt. The Drive copy is a
recovery artifact, not a second live database. Download both files before
using the restore command below.

This behavior does not add a scheduler or background daemon. Migration
snapshots are automatic, manual operator snapshots remain available, and cloud
backup runs only when a full Merlin loop observes that the configured cadence
is due.

## Restore and 0.6.0 rollback

Stop every Codex or Claude session using Merlin before restore. Select an
integrity-checked snapshot, then run:

```bash
python3 -m merlin_server.state_cli \
  restore --snapshot ~/.merlin-backups/<snapshot>.sqlite3 --replace
```

Replacement is never implicit. When the live database is valid, restore first
creates a `pre_restore` protective snapshot. When the live database is corrupt,
restore preserves its database and sidecar files in the backup directory for
diagnosis. The selected snapshot is copied through SQLite's backup interface,
verified before replacement, installed with owner-only modes, and verified
again afterward.

To roll back from 0.7.0 to 0.6.0, restore the `schema_migration` snapshot whose
metadata reports payload schema 1, then reinstall 0.6.0 and start a new host
session. Do not let a 0.7.0 process write between restore and reinstall: 0.6.0
cannot read a payload after it has been persisted as schema 2. A down-migration
is deliberately not provided because restoring the exact pre-upgrade snapshot
is safer and preserves the reviewed rollback point. Current payload schema 5
also requires restoring a compatible pre-upgrade snapshot before running a
host version that supports only payload schema 4, such as 0.21.0. Merlin
saves that snapshot itself. Before the first write that stores a newer payload
schema, it takes a verified `schema_migration` snapshot whose metadata reports
the earlier payload schema, and it refuses the write if the snapshot cannot be
saved.
Restore migrates a snapshot at database schema 1 or later to the current
schema, which a host that supports only an older schema cannot open.

## Corruption response

Normal startup never replaces a corrupt database. Unreadable SQLite bytes
return `database_unreadable`; a readable file that fails SQLite's integrity
check returns `database_integrity_failed`. Both stop the attempted write and
leave the bytes intact.
After stopping the host, restore the newest snapshot whose metadata records an
`ok` integrity check. Provider-owned facts can then be refreshed from their
authoritative systems; report any private decisions newer than the recovery
point as potentially lost.
