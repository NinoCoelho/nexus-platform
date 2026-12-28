---
name: meeting-notes
description: Turn a meeting transcript or raw notes into minutes (ata) with summary, decisions, and action items with owner and due date, saved as markdown in the vault, optionally as .docx. Use when the user pastes or points to a transcript, or says "ata da reunião", "meeting notes", "itens de ação". Skip when the user only wants a generic summary of a file (use summarize-file).
type: procedure
role: vault
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# meeting-notes

Use when input is a meeting transcript or messy notes and the output is a structured ata. Skip for plain summaries (`summarize-file`).

## Procedure

1. Get the text: pasted in chat, or `vault_read` of the given path (read in segments if large). Transcripts in `.pdf`/`.docx`/audio-derived files: use `markitdown` first.
2. Identify date, title, and attendees. Ask the user once, in one message, only for what is missing and essential (date, attendees).
3. Extract, in this order:
   - **Resumo** - 3-5 lines.
   - **Decisões** - one bullet each, with the reason when stated.
   - **Itens de ação** - table: Ação | Responsável | Prazo (`YYYY-MM-DD`) | Status.
   - **Pontos em aberto** - questions left unresolved.
4. Mark missing owner or due date as `a definir`; never guess them. Convert relative deadlines ("sexta") to ISO dates using today's date.
5. Save with `vault_write` to `meetings/atas/<YYYY-MM-DD>-<slug>.md` using the template below. Check with `vault_list` first; never overwrite an existing ata, add a `-2` suffix instead.
6. Reply with a short digest (decisions + action items) and the `vault://meetings/atas/<file>.md` link.
7. Only if the user asks for Word: follow `docx-design` with the ata as input, then deliver as below.

## Template

```markdown
---
type: meeting
date: <YYYY-MM-DD>
attendees: [<names>]
---

# <Título> · <YYYY-MM-DD>

## Resumo
## Decisões
## Itens de ação
| Ação | Responsável | Prazo | Status |
|---|---|---|---|
## Pontos em aberto
```

## Delivering the file
Only for the optional `.docx`. The `terminal` usually runs in the server sandbox, which cannot see the vault. Build the file under `/workspace`, then deliver it with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>.docx"`, `vault_path: "meetings/atas/<file>.docx"`) and cite the returned `link`. If `executed_on` in the `terminal` result shows the user's own computer, the file is already on their disk and no transfer is needed. The markdown ata is written with `vault_write` and needs no transfer.

## Constraints

- Only record what was said. Do not invent decisions, owners, or dates.
- Preserve attributions: an action belongs to the person who accepted it, not who mentioned it.
- Keep names and terms as spoken; flag unclear transcript passages as `[inaudível]` rather than fixing them.
