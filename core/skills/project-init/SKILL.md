---
name: project-init
description: Scaffold a new project in the vault (overview, 6-lane kanban board, changelog, specs/research/decisions folders); use for "create a project", "start a project", "set up a project folder", "novo projeto". Skip for adding files to an existing project (vault_write) or managing cards on an existing board (project-kanban).
type: procedure
role: project-management
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: device
nexus_authored_by: builtin
---

# project-init

Use when the user wants a new project workspace. Creates a standardized folder structure in the vault with a kanban board, documentation skeleton, and project overview. Skip for one-off files, notes, or ad-hoc tasks that don't warrant a full project structure.

## Contract

- **Receives**: project name, short description, optional tech stack and code location (external path/URL, vault-internal, or none).
- **Returns**: `projects/<slug>/` created with `vault_write` + `kanban_manage create_board` (`overview.md`, `kanban.md`, `changelog.md`, `specs/`, `research/`, `decisions/`) and a reply with the `vault://projects/<slug>/overview.md` link and structure. Dates in files are ISO `YYYY-MM-DD`; the reply and file text follow the user's language (pt-BR by default when Portuguese).
- `terminal` is used only for git checks/clones of an **external** repo and must run on the user's computer; the vault is not visible to the server sandbox. Pre-flight before step 7:

```bash
command -v git >/dev/null || { echo "missing: git"; exit 1; }   # brew install git / apt install git
```

## Procedure

### 1. Gather project info

Ask the user (only if not already provided):

- **Project name** — used as display title and to derive the slug.
- **Brief description** — 1-2 sentences for the overview file.
- **Tech stack** (optional) — languages, frameworks, key dependencies.
- **Code location** — one of:
  - **External** (default): absolute path to an existing repo, or a URL to clone. Code lives outside the vault; the vault holds docs + kanban only.
  - **Vault-internal**: code lives inside `projects/<slug>/src/`. Agent works on code via `vault_read`/`vault_write` only (the `terminal` sandbox cannot see the vault).
  - **None**: documentation-only project, no code.

Derive the slug: project name → lowercase, spaces and special chars to hyphens, max 50 chars.

### 2. Check for conflicts

`vault_list path=projects` and verify `projects/<slug>/` does not already exist. If it does:

- Offer to link to the existing project instead.
- If the user insists on recreating, ask for confirmation and note that existing files will be overwritten.

### 3. Create folder structure

Create the following files via `vault_write`:

```
projects/<slug>/overview.md
projects/<slug>/kanban.md
projects/<slug>/changelog.md
projects/<slug>/specs/.gitkeep
projects/<slug>/research/.gitkeep
projects/<slug>/decisions/.gitkeep
```

### 4. Write overview.md

```markdown
---
tags: [project, <slug>]
status: active
code_location: external | vault | none
code_path: <path-or-vault-relative>
created: YYYY-MM-DD
---

# <Project Name>

<Description>

## Tech Stack

- <stack items, or "Not yet defined">

## Status

Active

## Links

- [Kanban Board](vault://projects/<slug>/kanban.md)
- [Changelog](vault://projects/<slug>/changelog.md)
```

Keep initial content under 500 chars. The user and agent will expand it as the project evolves.

### 5. Write kanban.md

Create a 6-lane board with auto-dispatch prompts configured in lane frontmatter.

Use `kanban_manage action=create_board` with:

**Board title:** `<Project Name>`

**Lanes (in order):**

| Lane | Purpose | Auto-dispatch prompt |
|---|---|---|
| Ideas | Parking lot, unstructured | None |
| Research | Investigation phase | `"Use the deep-research skill to investigate this topic. Write findings to projects/<slug>/research/<descriptive-slug>.md. Update the card body with a summary and vault:// link to the research file."` |
| Planned | Spec'd and ready to implement | None |
| In Progress | Active implementation | `"Use the coding-style skill to implement this card. Follow TDD discipline. Update card status to running. Commit following git-workflow conventions."` |
| Testing | Review and verification | `"Use the code-review-local skill to review and verify this card's implementation. Run all relevant tests. Flag regressions or issues. Update card status accordingly."` |
| Done | Completed | None |

**Lane prompts go in the board frontmatter:**

```yaml
lane_prompts:
  research: "Use the deep-research skill to investigate this topic. Write findings to projects/<slug>/research/<descriptive-slug>.md. Update the card body with a summary and vault:// link to the research file."
  in-progress: "Use the coding-style skill to implement this card. Follow TDD discipline. Update card status to running. Commit following git-workflow conventions."
  testing: "Use the code-review-local skill to review and verify this card's implementation. Run all relevant tests. Flag regressions or issues. Update card status accordingly."
```

### 6. Write changelog.md

```markdown
---
tags: [changelog, <slug>]
---

# <Project Name> — Changelog

All notable changes tracked by card completion.
```

### 7. Git initialization (if vault-internal)

If code_location is `vault`:

1. Create `projects/<slug>/src/.gitkeep` with `vault_write`.
2. Do not run `git init` for it: the vault lives on the server and `terminal` cannot reach it. Tell the user that version control for vault-internal code must be set up on their side (or suggest an external repo).

If code_location is `external` and the path points to an existing repo, verify with `terminal command="git -C <path> status"`.

If code_location is `external` and the path is a URL, clone it via `terminal command="git clone <url> <path>"` (request approval).

### 8. Confirm and link

Return to the user:

```
Project "<name>" created at vault://projects/<slug>/overview.md

Structure:
- overview.md — project context and status
- kanban.md — 6-lane board (Ideas → Research → Planned → In Progress → Testing → Done)
- specs/ — feature specifications
- research/ — research artifacts
- decisions/ — architecture decision records
- changelog.md — change log

Code location: <external at /path | vault at projects/<slug>/src | none>

Next: add cards to the Ideas lane, or ask me to create a card from a feature description.
```

## Constraints

- Never overwrite an existing project folder without explicit confirmation.
- Never store code inside the vault for external-location projects — only docs and kanban.
- The kanban board is the single source of truth for project status. Do not duplicate status tracking elsewhere.
- Lane prompts reference other skills by name. Check `skills_list` first: `deep-research` is bundled, but `coding-style` and `git-workflow` are not. If a referenced skill is not listed, create the lane without that reference (or without a prompt) and note the missing skill.
- Keep the initial overview minimal. The project grows organically as cards are worked.

## Project folder conventions

### specs/

Feature specifications written before implementation. Each spec is a markdown file:

```markdown
---
tags: [spec, <slug>]
status: draft | approved | implemented
card_id: <card-id when linked>
---

# <Feature Title>

## Context
<Why this feature exists>

## Acceptance Criteria
- <observable, testable criteria>

## Out of Scope
- <explicit exclusions>
```

### research/

Research artifacts from the deep-research skill or ad-hoc investigation. Named descriptively: `research/auth-options.md`, `research/db-benchmark.md`.

### decisions/

Architecture Decision Records (ADRs). Format:

```markdown
---
tags: [adr, <slug>]
status: proposed | accepted | deprecated
date: YYYY-MM-DD
---

# ADR-NNNN: <Title>

## Context
<What is the issue that we're seeing that is motivating this decision>

## Decision
<What is the change that we're proposing>

## Consequences
<What becomes easier or harder because of this change>
```

Number ADRs sequentially starting from 0001.
