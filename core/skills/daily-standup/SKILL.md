---
name: daily-standup
description: Create or update the user's daily standup note in the vault (yesterday, today, blockers); use for "standup", "daily", "log today", "começar o dia". Skip when the user wants a project status across kanban boards (project-kanban) or a one-off summary of a file (summarize-file).
type: procedure
role: vault
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# daily-standup

Use when the user wants to record or update a daily standup. Otherwise leave standalone notes alone.

## Contract

- **Receives**: the user's three answers (yesterday / today / blockers), in one or several messages; an optional date (default today).
- **Returns**: the note `standups/<YYYY-MM-DD>.md` created or patched with `vault_write`, and a one-line confirmation with its `vault://` link.
- **Formats**: file name and frontmatter `date` stay ISO (`YYYY-MM-DD`) so notes sort; the visible heading and the reply use the pt-BR form (`DD/MM/AAAA`). Write in the language the user uses.

## Procedure

1. Determine today's date (ISO `YYYY-MM-DD` for the file name; show `DD/MM/AAAA` in the heading).
2. Check if `standups/<date>.md` exists in the vault using `vault_list`. If not, create it with the template below. If it exists, read it and update only the relevant section.
3. Ask the user, in one message, three short questions if any are missing:
   - What did you ship yesterday?
   - What are you focused on today?
   - Any blockers?
4. Write the file with `vault_write` (read it first with `vault_read` when patching, then write the full updated content; there is no separate create/update tool). Keep frontmatter intact across edits.
5. Reply with a one-line confirmation and a `vault://standups/<date>.md` link.

## Template

```markdown
---
type: standup
date: <YYYY-MM-DD>
---

# Standup · <DD/MM/AAAA>

## Yesterday
- …

## Today
- …

## Blockers
- …
```

## Constraints

- Never delete content the user wrote — append or update specific sections only.
- If the user provides multiple updates in one message, parse them into the right sections instead of dumping everything under one heading.
- Standup notes go under `standups/`. Do not put them at the vault root.
