# Workspace reconciliation

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

## Reconcile existing workspace truth

Use this flow when the user wants Merlin to review and bring existing Linear and GitHub work in line with approved meeting, document, task, or repository evidence. This is a supervised native replay, not a generic automation engine.

Keep this reconciliation scoped to the requested work. Use existing receipts and
exact provider evidence for the material changes, while retaining the mandatory
approval-bound refresh and final read-back below. It does not require the full
Calendar/Gmail/Slack Refresh or a full-brief presentation.

After reconciliation, report the verified changes, remaining blockers, and next
owner. Save bounded facts and decisions in an existing matching working record
when one exists; do not invent a brief item or call `commit_refresh` with partial
source coverage. These records and operating receipts do not rerank the cached
attention brief. When reporting priorities, say that its ranking was not refreshed
and use the existing applied-receipts overlay. Retain unrelated unresolved records
for their own review without replaying, dismissing, or listing the entire historical
queue in this project update. Full-brief requests keep their complete presentation.

Read one compatible local-lane projection per relevant repository when local
execution could change the reconciliation. Follow the producer-selection and
freshness rules in the sibling `daily-work-reconciliation` skill. Record it as
`local_lane_projection` coverage, including `unavailable` with a concise error
when no compatible producer is exposed; do not search arbitrary local paths or
install Cope. Use the projection as discovery evidence for issue checkout,
branch/PR association, duplicate execution, and cleanup risk without inferring
a holder or ownership. Reread the projection with the other approval-bound
evidence before apply when it affected the proposed manifest. If a material
lane fact changed, recompute the proposal and stop for a new decision when the
manifest changes. A lane projection alone never authorizes a `Checked out`
label change or any other provider write.

1. Read only the source interval and project scope needed for the request. Record actual coverage for each requested source as `complete`, `partial`, `unavailable`, or `not_requested`, including its query boundary, found/read counts, substitutions, and concise error. Distinguish an unavailable connector, insufficient provider permission, and missing user authority. Bind approval only to exact evidence that can change an operation or high-consequence diff. A local source must be an exact file, never a directory or whole-working-tree status; report unrelated repository drift as context, not approval-bound evidence. Treat matching key documents as authoritative source candidates and record each one you read in coverage with `source: "key_document"` and its title and locator in `query_boundary`.
2. Read exact source versions and current Linear/GitHub targets. Prepare only supported operations on existing objects: bounded Linear project/issue updates or exact duplicate relations, and GitHub Project membership, pull-request/issue links, or final item status. For checkout or check-in, use one `update_issue` operation whose `before.labels` and `after.labels` preserve the descriptive label and only add or remove `Checked out`. Creation stays in the capture and workspace-import flows.
3. Preserve human-authored Linear project description text. Put Merlin's compact `Outcome / Now / Holds / Success / Sources` brief inside exactly one `<!-- merlin:brief:start -->` / `<!-- merlin:brief:end -->` block. If the local contract rejects the result, shorten only Merlin's block or omit the operation; never truncate human text or call the local limit a Linear limit.
4. Order the complete manifest. Put relationship operations before final GitHub Project status, and make the status operation depend on the relationship operation so provider automation cannot silently win afterward.
5. Call `prepare_native_reconciliation`, then check whether the current conversation already contains informed approval for the exact shared change. Prior approval counts only when the user explicitly authorized execution after seeing every provider, target, action, proposed before/after outcome, and practical consequence in the prepared manifest; a bare `do it` or `finish up` without that disclosure does not count. When the manifest stays entirely within the prior disclosure and introduces no material coverage gap, give a compact confirmation and continue without another approval question. Otherwise present the decision in this order: **Why**, **Changes**, **Not changing**, **Material gaps**, then one natural-language approval question. Include every high-consequence before/after diff. Keep source fingerprints out of the primary explanation. The reconciliation reference and manifest hash are audit information, not a separate human decision. One informed approval covers the returned manifest hash and the disclosed decision-relevant coverage.
6. After approval through either path in step 5, retain the exact reconciliation ID bound to it and use this apply sequence. Do not reread the reviewed operating record unless a revision conflict makes it necessary.
   1. Reread every approval-bound source and target in one parallel batch. Use that batch to recompute and prepare the refreshed reconciliation.
   2. Stop for a new decision when the manifest hash changes or required coverage or authority degrades. Explain the changed decision context, not the fingerprint. Material degradation includes `complete` to `partial` or `unavailable`, `available` to `unavailable`, `sufficient` to `insufficient`, or `authorized` to `not_authorized` for evidence needed by the operations. Timestamp or count-only refreshes are not degradation. If a target is already aligned, remove the unnecessary operation and report it instead of writing it.
   3. After `prepare_native_reconciliation` returns the refreshed ID, reread the same approval-bound sources and targets once more in a second parallel batch. This is the apply-bound read. Its observation timestamps must be strictly later than the refreshed preview's source timestamps. Never reuse the batch that created the refreshed preview when calling `begin_native_reconciliation_apply`.
   4. When the second batch still matches the refreshed source versions and every target before-value, say only `Evidence refreshed; the approved changes are unchanged. Continuing.`, then call `begin_native_reconciliation_apply` on the refreshed ID with `approved_native_reconciliation_id` set to the exact reconciliation ID bound to the informed approval. Do not ask again. Use the revision, ID, hash, and operations already returned by preparation instead of rereading the operating record.
7. Run operations in manifest order using native Linear or GitHub tools. When programmatic tool composition is available, execute each operation's mutation, exact provider reread, and `record_native_reconciliation_operation` as one sequential call chain. Record the receipt before starting a dependent operation, and stop if it is `unknown`. Never infer success from a mutation response alone or expose full provider bodies when a compact verification result is enough. In `read_back.observed_target_id`, supply the canonical id of the provider object you read back: for every action except `add_project_item` it must equal the approved operation's `target.id` exactly (for a Linear issue, its identifier such as `ENG-40`), never the acting user or `null`; for `add_project_item`, supply the observed project item id. The application projection lists `expected_target_id` per operation.
8. If an operation records `unknown`, stop. Merlin marks dependent operations skipped until newer evidence verifies the unresolved operation. Re-read before retrying; do not replay a timed-out mutation when the provider identity or outcome is still ambiguous.
9. Claim completion only when the reconciliation is `applied`. Report verified results and any separate access gap, such as a collaborator's effective access to a private GitHub Project.

Use the product language “reconcile this workspace.” Keep native connector calls outside Merlin's local server; the server owns the immutable approval record, operation ordering, durable receipts, and verification.
