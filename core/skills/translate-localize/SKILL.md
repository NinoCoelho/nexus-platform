---
name: translate-localize
description: Translate and localize text or documents between pt-BR, English and Spanish preserving formatting, structure and technical terms, with an optional glossary. Use when the user says "traduzir", "translate", "traducir", "localizar para en/es/pt-BR". Skip when the user only wants a summary of a foreign-language file (use summarize-file) or OCR of a scan (use ocr).
type: procedure
role: language
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# translate-localize

Use when the deliverable is the same content in another language: pt-BR, en or es. Skip for summaries (`summarize-file`) and text extraction from images (`ocr`).

## Procedure

1. Confirm source and target language and the regional variant (pt-BR vs pt-PT, es-LATAM vs es-ES, en-US vs en-GB). Default: pt-BR, en-US, es-LATAM. Detect the source language yourself.
2. Load the text: `vault_read` for vault files; for pdf/docx use the `markitdown` skill. Read long files in segments and keep the same segment boundaries in the output.
3. Load the glossary if provided (vault file or pasted list `termo -> term`). Glossary entries win over your own choices; list any you could not apply.
4. Translate preserving: Markdown/HTML structure, headings, lists, tables, links, code blocks, placeholders (`{name}`, `%s`, `{{var}}`), numbers, product/brand names, acronyms and quoted code. Do not translate code, URLs, file paths or identifiers.
5. Localize, do not transliterate: dates (15/12/2026 vs 12/15/2026), decimal and thousand separators (1.416,50 vs 1,416.50), currency symbols (keep the currency, change the format), units, forms of address (você/tu, usted/tú) and idioms.
6. Keep a short list of terms where you made a judgment call, plus any ambiguous source passages. Output it after the translation, not inside it.
7. Save with `vault_write` as `<name>.<lang>.md` next to the source (never overwrite the source) and cite the `vault://` link. For short text, answer in chat.

## Constraints

- Translate meaning faithfully; do not summarize, add or drop content.
- If the target is a `.docx`, translate the Markdown and rebuild it with `docx-design`; editing the original docx in place is out of scope here.
- Legal, medical or contractual text: say the translation is not a sworn translation (tradução juramentada).
