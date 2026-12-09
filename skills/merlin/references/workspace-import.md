# Workspace import

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

## Plan a Linear workspace import

Use this flow when the user wants to organize a Jira board, supporting document themes, or another bounded set of product work in Linear.

1. Read the exact source versions and current destination team inventory, including existing labels, with native connector tools. Keep Jira as the historical/engineering record unless the user says otherwise.
2. Curate the work into at most ten focused projects and fifty issues. Scope each proposed project for 1–3 people over 1–3 weeks by default and stage anything larger as sequential releases; when a source authoritatively defines a larger or indivisible outcome, preserve it and surface the staging choice in the preview. Following `linear-work-protocol`, default every proposed issue to a cold-start-ready description unless the user explicitly marks that issue tracking-only. Preserve the smallest sufficient confirmed context, current and open decisions, acceptance, scope and stop, accessible authority, first action, and verification. Give every proposed issue one `description_label`; preserve source links, map status and priority explicitly, and exclude personal context, raw comments, attachments, duplicate work, and unrelated meeting notes. If a non-tracking issue needs a separate execution document to become pickup-ready, exclude it from the batch and disclose that it must use the single-item capture and pickup workflow; do not create a context-thin placeholder.
3. Bind reused Linear projects by exact ID. Treat an existing source key or matching destination issue as a duplicate, not another create.
4. Call `prepare_workspace_import` once with bounded source references, the fresh Linear snapshot, and the complete proposed project/issue manifest. Never simulate a batch by repeatedly applying the single-item capture flow.
5. Present a concise decision-ready preview: projects to reuse/create, issue counts, issue-to-label mappings, every explicit tracking-only exception, issues excluded because they need a separate execution document, other deliberate exceptions, exclusions, and the consequence of approval. Never infer tracking-only from source brevity or missing delegation language.
6. Stop before shared writes and request explicit approval of that exact preview. Routine reads show a compact summary; pass its exact `workspace_import_id` to `read_merlin_operating_state` for the full manifest.
7. After approval, repeat the source-version and Linear inventory reads, including the label inventory. If a source version, label, reused project binding, or proposed issue match changed materially, stop and update the preview. Unrelated destination additions do not invalidate the approved write set. Otherwise call `begin_workspace_import_apply` with the fresh normalized snapshot.
8. Apply only the approved manifest with native Linear tools. Reuse exact project IDs, create approved projects, then create each approved issue with its descriptive label. Keep Linear connector calls outside the local Merlin server. Do not expand the batch during apply.
9. Read every affected project and issue, including complete label sets, back and call `reconcile_workspace_import`. Any connector error, missing record, extra record, label mismatch, or field mismatch remains `unknown`; re-read before retrying.
10. Claim the provider import applied only after reconciliation returns `applied`. An `approved` or `unknown` import remains Needs you.
11. After an applied read-back, invoke the sibling `linear-agent-pickup` skill for every newly created issue that was not explicitly tracking-only. Run its cold-start gate before calling the workspace capture pickup-ready. For any failure, report `captured but not pickup-ready`, name the exact issue and gap, and prepare a separately approved repair.

Use the product language “plan this workspace in Linear.” Keep `workspace_import` as the internal implementation term.
