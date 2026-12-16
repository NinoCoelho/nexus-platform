---
name: vault-curator
description: Suggest folder, frontmatter, tags, links and section fixes for a single vault note and apply them after approval; use for "clean up", "organise", "improve", "add tags to" a note. Skip for whole-vault sweeps, for summarising (summarize-file) or for changing the GraphRAG ontology (ontology-curator).
type: procedure
role: vault
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# vault-curator

Use when the user wants help making a single vault file easier to find and link from elsewhere. Skip for whole-vault sweeps unless the user explicitly asks for one.

## Contract

- **Receives**: one vault path (or the note the user is viewing).
- **Returns**: a proposal in the reply (folder, frontmatter, tags, up to 4 links, section moves); after the user confirms, the updated note written with `vault_write` at the same path. If the user declines, nothing changes. Moving to another folder is left to the user.
- Keep the note's language; frontmatter `title` with accents, dates ISO (`YYYY-MM-DD`).

## Procedure

1. `vault_read` the target file and inspect its frontmatter.
2. Run `vault_semantic_search` on the file's main topic to find related notes already in the vault. Note 3–6 plausible candidates for cross-linking.
3. Propose, in this order:
   - **Folder** — if the note sits outside the vault taxonomy (`notes/`, `research/`, `docs/`, `people/`, `areas/<slug>/`, `meetings/`, `journal/`, `memory/`; `inbox/` is for triage only), propose the right folder. The rules live in `_system/vault-rules.md`.
   - **Frontmatter** — `title` (human, with accents), `tags`, `created`, `updated`, `source`. Fill what's missing; never delete fields the user wrote.
   - **Tags to add or remove** — lowercase kebab-case, ≤6 total. Reuse existing vault tags (`known_tags` from `vault_write`, or `vault_search`) before inventing one. Justify each with one phrase.
   - **Links to add** — ≤4 suggestions as `[anchor](vault://path)`, each pointing at an existing vault file. Include the source file in `uploads/` when the note summarises one.
   - **Section moves / renames** — only when a heading is clearly mis-scoped or duplicated.
4. Ask "apply these?" before editing. On confirm, write changes with `vault_write`. Moving a note to another folder needs the user (there is no delete tool): tell them where it should go — they can move it in the Vault screen. On decline, leave the file untouched.

## Constraints

- Never suggest a wiki-link to a file you haven't seen exist via search or `vault_list`.
- Preserve the file's authorial voice — no rewording sentences unless the user asks.
- If the file is already well-tagged and well-linked, say so and stop. Don't invent work.
