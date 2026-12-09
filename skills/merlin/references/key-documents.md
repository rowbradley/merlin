# Key documents

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

## Set up key documents

Key documents are the small reference set Merlin tracks (specs, roadmaps, norms, briefs), storing only title, source, locator, one-line purpose, optional Linear project, and timestamps; bodies are read live on demand.

1. Call `read_merlin(scope="refresh")`. If `key_documents` is empty and `key_documents_prompted_at` is null, offer setup once in one sentence, then call `mark_key_documents_prompted` whether or not the user accepts (never re-offer; the user can add or set them up anytime).
2. Gather candidates from the user—or suggest up to 10 from recent Drive files and last-30-day calendar attachments via native connectors. Keep at most 10 key documents total.
3. Read each candidate with the native connector to confirm its title and that the user has access, draft a one-line purpose for confirmation, and report any unreadable gap instead of saving it.
4. Preview title, source, purpose, and project. On confirmation, call `set_key_document` per entry with the current revision (`action: "update"` for metadata edits, `"remove"` to drop, `"remove"` then `"add"` to change locator).
5. Report the saved list. Never store or echo document bodies.
6. For a `key_document_unreadable` attention item or fix request, re-read natively: if readable, call `verify_key_documents` with `readable` and current title; if still unreadable, offer retry later, locator change (`remove` then `add`), or `remove`. Do not guess a new locator.
