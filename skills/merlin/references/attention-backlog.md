# Attention backlog

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

## Tidy the attention backlog

Use when the user asks to review the attention backlog, clear old prepared records, or why old records persist. It is local only; it never writes to Linear or GitHub.

1. Call `read_merlin` with `scope: "backlog"`, list `backlog_items` newest first (title, kind, `updated_at`, status), and list oldest-first `in_flight_items` separately (approved/unknown writes are in-flight, not backlog). Page `backlog_overflow_count` only when needed.
2. For each `prepared` record the user confirms dropping, call `settle_operating_record` with `resolution: "abandoned"`, a one-line reason, and `superseded_by` if replaced. Never abandon a record the user has not named.
3. An `approved` native reconciliation may be abandoned only while every operation is still `pending`, with fresh before-state read-backs in `observations` (or settled `superseded` if fresh reads show a third state).
4. For an `unknown` native reconciliation, fresh-read every unresolved operation's exact target and classify against before-state and after-state. Record after-state matches with `record_native_reconciliation_operation`. If all unresolved values match before-state, call `settle_operating_record` with `resolution: "abandoned"` and the read-backs in `observations`. If any shows a third state—and every read is exact, complete, identity-matched, and newer than retained evidence—explain it and, only after user confirmation, call `settle_operating_record` with `resolution: "superseded"` and every unresolved read-back in `observations`. This local settlement preserves prior applied receipts and never mutates the provider. Any missing, failed, ambiguous, partial, or identity-mismatched read leaves the record `unknown`.
5. An `unknown` prepared change follows the same fail-closed rule. Reread the exact Linear issue and project, reconcile if applied, or call `settle_operating_record` with `provider_read_back` (`abandoned` on unchanged before-state, or `superseded` only after you explain an exact, complete, identity-matched third state and the user confirms the proposal is obsolete).
6. Reconcile an `approved` workspace import with `reconcile_workspace_import` before settling. For an `unknown` import, take a newer complete read of every affected project and issue: reconcile if applied, settle `abandoned` with `provider_read_back` if reused projects are unchanged and nothing was created, else leave `unknown`.
7. Re-preparing after settlement creates a new record requiring its own approval; never reuse a settled record as `approved_native_reconciliation_id`, and reread sources/targets before approving.
8. Report what was abandoned, superseded, or applied, and what still needs a decision. Age alone never resolves a record.
