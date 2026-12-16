---
name: sop-writer
description: Document a process as a standardized SOP/POP (procedimento operacional padrão) saved in the vault. Use when the user says "documentar processo", "criar POP", "escrever SOP", "padronizar o passo a passo de X". Skip when the user wants a one-off checklist or a kanban board (use kanban tools) or a reusable agent skill (use skill-builder).
type: procedure
role: documentation
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# sop-writer

Use when the user describes (or points to notes/transcripts of) a recurring process and wants it as a standard operating procedure other people can follow. Skip for agent-facing recipes (`skill-builder`) and ad-hoc to-do lists.

## Procedure

1. Gather input: the user's description, plus any vault notes (`vault_read`, `vault_search`). Ask only what is missing among: objective, owner, trigger, inputs, tools/systems, outputs, frequency. Batch questions in one message.
2. Check for an existing SOP on the topic with `vault_search`; if found, `vault_read` it and propose a new version instead of a duplicate.
3. Write the SOP in the user's language using this template:
   - Frontmatter: `title`, `code` (e.g. `POP-001`), `version`, `owner`, `status: draft`, `created`, `review_date`, `tags: [sop]`.
   - **1. Objective** and **2. Scope** (what is in/out)
   - **3. Responsibilities** (role table)
   - **4. Prerequisites** (access, tools, inputs)
   - **5. Procedure** — numbered steps, one action each, with expected result and who does it; decision points as "If X, go to step N".
   - **6. Quality checks / done criteria**
   - **7. Exceptions and troubleshooting**
   - **8. Records and outputs** (where evidence is stored)
   - **9. Glossary** and **10. Revision history** table
4. Mark anything you inferred (not stated by the user) as `(confirmar)` so the owner validates it.
5. Save with `vault_write` at `sops/<code>-<slug>.md` (check the path with `vault_list` first; never overwrite an existing file without `vault_read`-ing it). Link related notes with `vault://` links.
6. Reply with the `vault://` link, open points to confirm, and a suggested review date.

## Constraints

- Imperative voice, one action per step, no more than ~15 steps per section; split into sub-procedures beyond that.
- Do not invent systems, roles or limits; ask or mark `(confirmar)`.
- Status stays `draft` until the owner approves.
