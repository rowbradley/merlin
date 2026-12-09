# Workspace import

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

## Plan a Linear workspace import

Use to organize a Jira board, document themes, or other bounded product work into Linear.

1. Read exact source versions and destination team inventory (including labels) natively. Keep Jira as the historical/engineering record unless told otherwise.
2. Curate at most 10 projects and 50 issues (default 1–3 people over 1–3 weeks per project, staging larger work sequentially unless authoritative evidence defines an indivisible outcome—surface that staging choice in preview). Load the sibling `linear-work-protocol` skill now if it is not already loaded. Following it, default every proposed issue to a cold-start-ready description unless the user explicitly marks that issue tracking-only, assign one `description_label`, preserve source links, map status/priority, and exclude personal context, raw comments, attachments, duplicates, and unrelated meeting notes. Exclude non-tracking issues needing a separate execution document (route them to single-item capture/pickup); do not create a context-thin placeholder.
3. Bind reused projects by exact ID; treat matching source keys or destination issues as duplicates, not creates.
4. Call `prepare_workspace_import` once with bounded source references, fresh Linear snapshot, and complete manifest (never simulate a batch via repeated single-item capture).
5. Present a decision-ready preview for approval: reused/created projects, issue counts, label mappings, every explicit tracking-only exception (never inferred from brevity or missing delegation language), excluded execution-doc items, other exceptions/exclusions, and consequence. Pass `workspace_import_id` to `read_merlin_operating_state` when the full manifest is needed.
6. After approval, refresh source versions and Linear/label inventory; stop and update the preview if any source version, label, reused project binding, or issue match changed materially (unrelated destination additions do not invalidate). Otherwise call `begin_workspace_import_apply` with the fresh normalized snapshot.
7. Apply only the approved manifest natively (reuse exact project IDs, create approved projects, then create issues with descriptive labels) without expanding the batch.
8. Read back every affected project and issue (complete label sets) and call `reconcile_workspace_import`; any error, missing/extra record, or field/label mismatch stays `unknown`.
9. After an `applied` read-back, invoke the sibling `linear-agent-pickup` skill for every non-tracking-only created issue to run its cold-start gate; on failure report `captured but not pickup-ready`, name the issue and gap, and prepare a separately approved repair.
