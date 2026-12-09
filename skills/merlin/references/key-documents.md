# Key documents

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

## Set up key documents

Key documents are the user's small set of reference documents that Merlin should always know exist: product specs, roadmaps, team norms, project briefs. Merlin stores only the title, source, locator, one-line purpose, optional Linear project, and timestamps. Merlin reads bodies live through native connectors when a document's purpose matches the request.

1. Call `read_merlin` with `scope: "refresh"`. If `key_documents` is empty and `key_documents_prompted_at` is null, offer setup once in one sentence, then call `mark_key_documents_prompted` whether or not the user accepts. Do not offer again; the user can ask "add this as a Merlin key document" or "set up my Merlin key documents" at any time.
2. Collect candidates from the user. When asked to suggest, gather documents linked to calendar events in the last 30 days and recent Drive files with native connectors, at most 10 candidates. Keep at most 10 key documents in total.
3. Read each candidate with the native connector to confirm its title and that the user has access. Draft a one-line purpose from the document and the user's words; the user confirms or edits it. Do not save a document Merlin cannot read; report the exact gap.
4. Show the proposed list with title, source, purpose, and project. On confirmation, call `set_key_document` per entry with the current revision. On `revision_conflict`, re-read Merlin and retry once. Use `action: "update"` for a changed title, purpose, or project and `action: "remove"` to drop a document; a changed locator is remove then add.
5. Report the saved list. Never store or echo document bodies into working records or the brief.
6. For a `key_document_unreadable` attention item, or when the user says "fix Merlin key document", read the document again with its native connector. If it now reads, call `verify_key_documents` with `readable` and the current title. If it still fails, offer three choices: keep it and retry later, change its locator (`remove` then `add`), or `remove` it. Do not guess a new locator.
