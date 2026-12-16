---
name: vault-qa
description: Answer questions about the user's own notes and documents, citing the source file path for every claim. Use when the user asks "o que eu anotei sobre X", "o que diz o documento Y", "what do my notes say about Z". Skip when the user wants a digest of one known file (use summarize-file) or an answer from the web (use web-research).
type: procedure
role: vault
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: server
nexus_authored_by: builtin
---

# vault-qa

Use when the answer must come from what is stored in the vault, with traceable sources. Skip when one specific file only needs a summary (`summarize-file`) or the answer lives on the web (`web-research`).

## Procedure

1. Restate the question as 1-3 search queries (key terms plus synonyms).
2. Run `vault_semantic_search` for conceptual questions and `vault_search` for exact terms, names, or codes. Use `vault_list` when the user points to a folder.
3. Pick the 3-5 most relevant hits. `vault_read` each one (use `head`/segments for long files) and confirm the passage actually answers the question; snippets alone are not enough.
4. If the evidence is thin, widen once with `vault_backlinks` or `vault_tags` on the best hit, then stop.
5. Answer in the user's language, direct and short, with a citation after each claim: `[nome](vault://caminho/arquivo.md)`.
6. End with **Fontes** listing every file used. If sources disagree, show both and say which is newer (by frontmatter date or file date).

## Constraints

- Answer only from what you read. If the vault does not cover it, say "não encontrei no vault" and list what you searched; offer `web-research` instead of guessing.
- Quote with quotation marks; never paraphrase a quote or invent a path.
- Do not modify vault files. Read-only skill.
