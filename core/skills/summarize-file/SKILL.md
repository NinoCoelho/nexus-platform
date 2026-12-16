---
name: summarize-file
description: Read a vault file and return a TL;DR, 3-5 key points, entities and open questions; use for "summarize this note", "what's in this file", "resumo", or when a long file is referenced by `vault://` link. Skip when the source is not in the vault (markitdown to convert it first), when the user wants edits or tags (vault-curator), or a multi-source research report (deep-research).
type: procedure
role: vault
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# summarize-file

Use when the user asks for a summary, gist, TL;DR, or "what's in" a vault file. Also use proactively when the user references a long file by `vault://` link and the next step needs only a digest.

## Contract

- **Receives**: a vault path or `vault://` link (or enough text to resolve it via `vault_list` / `vault_semantic_search`).
- **Returns**: in the reply, TL;DR, key points, entities, open questions and a `vault://` link to the source. Writes nothing.
- Summarise in the user's language (pt-BR by default when they write Portuguese); copy figures, dates and currency exactly as written in the source, without reformatting.

## Procedure

1. Resolve the path. If ambiguous, call `vault_list` or `vault_semantic_search` to disambiguate before reading.
2. `vault_read` the file. If it's larger than ~30 KB, read in segments and merge.
3. Output exactly:
   - **TL;DR** — one sentence that captures the file's purpose.
   - **Key points** — 3–5 bullets, each ≤20 words, ordered by importance.
   - **Entities mentioned** — up to 6 people / projects / systems, comma-separated.
   - **Open questions** — anything the file flags as unresolved (skip the section if there's nothing).
4. End with a `vault://` link back to the source file.

## Constraints

- Do not paraphrase quotes — preserve them with quotation marks.
- Do not invent entities or open questions; only surface what's in the text.
- Markdown tables, code blocks, and frontmatter count as content; summarise their gist, don't ignore them.
