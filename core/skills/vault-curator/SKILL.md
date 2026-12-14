---
name: vault-curator
description: Suggest tags, missing links, and reorganisations for a vault file. Use when the user asks to "clean up", "organise", "improve", or "add tags to" a note.
type: procedure
role: vault
platform: nexus
platform_version: "0.1"
nexus_status: stable
nexus_authored_by: builtin
---

# vault-curator

Use when the user wants help making a single vault file easier to find and link from elsewhere. Skip for whole-vault sweeps unless the user explicitly asks for one.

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
