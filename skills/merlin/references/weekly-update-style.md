# Weekly update style

Part of the Merlin skill. The invariants and queue contract in [SKILL.md](../SKILL.md) bind this flow.

Drafting is read-only; never publish or mutate shared state without a separate
approved request.

This style is a neutral default. The user's latest edited example is the voice
authority; it and any Merlin key document whose purpose names it as their update
style override this default. Read a configured style document through its native
connector before drafting. Report an unreadable style document as a gap instead
of guessing its guidance. Use the prior update for structure only; never carry
forward stale facts or status.

## Procedure

1. Call `read_merlin` for orientation. Do not require a full Refresh; when the
   brief is stale, missing, or thin, fetch only the exact Linear, meeting,
   document, or repo evidence needed for material claims. Run Refresh only if
   requested or required facts cannot otherwise be supported.
2. If the user explicitly invokes Cope and a Cope capability is available, use
   its read-only continuity view as supporting evidence (never as release
   truth); mention its absence only if it limits a claim.
3. Pick the 2–4 highest-impact changes. Lead with the largest user-facing
   product change.
4. Draft with the rules below, run the compression pass, and return one
   paste-ready draft.

## Output shape

- Put the update title first and a short numeric date (`M/D/YY`) on the next line.
- Use title case for section headings, including named product areas and status
  sections such as `Release Outlook`.
- Open the team section with one sentence naming the 1–2 biggest updates:
  `This week had 2 major updates: ...`
- Order sections by impact: primary product change, supporting team or workflow
  change, release gate or status, then `Where Next`.
- Omit any section without material news. Prefer 3–5 short sections over an
  activity log.
- Keep paragraphs short. Put remaining product decisions on separate lines when
  that makes them easier to scan.
- End with 3–5 concrete `Where Next` actions, one action per line.

## Voice

- Write in direct, candid product language. Use first person for the user's own
  work when appropriate, and name collaborators where their contribution matters.
- Lead with the outcome, then its practical consequence, then any remaining
  decision or gate.
- Prefer exact nouns and verbs: `the team completed the redesign`, `the
  implementation passed its acceptance checks`.
- Match the user's edited examples without adding corporate language or claims
  the evidence cannot support.
- Remove ceremonial transitions, self-congratulation, and model-like framing.
- Explain tools in 1–2 sentences through the work they enable. Do not narrate
  connector calls, source gathering, or skill use.

## Numbers and dates

- Use numerals for explicit counts, ratios, measurements, dates, percentages,
  cohorts, and numbered states, even below 10.
- Write `2 major updates`, `4 of 12`, `3 fixes`, `9 complete`, `3-state`,
  `~1,000 users`, and `8/12/26`.
- Use commas in numbers of 4 or more digits. Use `~` for an intentionally
  approximate figure.
- Recast a sentence if a leading numeral is awkward. Never spell out a measured
  fact merely because it begins the sentence.

## Evidence and release language

- Include only claims supported by current evidence. Do not inflate issue volume
  into adoption. Qualify imported, setup, or migrated work when it affects
  interpretation.
- Use the narrowest accurate state: `in design`, `in implementation`,
  `production readying`, `in review`, `deployed`, or `verified in production`.
- Keep caveats with the claim they qualify. Do not append a source audit or
  project-memory freshness note to an otherwise usable draft.
- When the release outlook changes, say what changed and why in plain language.

## Compression pass

Before returning the draft:

1. Move the largest product update above tooling or process news.
2. Cut repeated evidence, caveats, and conclusions.
3. Convert every measured quantity to numerals.
4. Replace abstract claims with the concrete person, product behavior, or release
   consequence.
5. Remove citations, provenance notes, and workflow mechanics unless requested.

## Skeleton

```text
<Project> Weekly Update
<M/D/YY>

<Team>
This week had <N> major updates: <primary outcome>, and <secondary outcome>.

<Primary product change>
<What changed, what was preserved or verified, and what remains.>

<Supporting workflow or team change>
<What is now being used, by whom, and why it matters.>

<Release gate or status>
<Current evidence, changed assessment, and next test.>

Where Next
<Concrete action.>
<Concrete action.>
<Concrete action.>
```
