---
name: bot-builder
description: Read BEFORE calling bot_config create/update with a persona or instructions — how to write a bot's persona so it matches the tools and model it will actually run on. Use for "create a bot", "make an agent for X", "refine/fix this bot's prompt". Skip for deleting bots or renaming only.
type: procedure
role: engineering
platform: nexus
platform_version: "0.1"
nexus_status: stable
nexus_authored_by: builtin
tools: [bot_config, ask_user]
---

# bot-builder

A persona is read by a model that has **the platform's tools and the platform's
global rules already in its prompt**. A persona that describes generic habits
(ssh, VPN, "check first", "log everything") competes with those rules and wins,
because the persona comes last. Most "bot goes in circles" reports trace back to
the persona, not the model.

## Before writing

1. Ask which **model** the bot will run on (`bot_config get` shows it). Small/flash
   or short-window models need short, imperative sentences and no optional steps.
2. List what the bot can actually use: its tools (e.g. `terminal`/`list_devices`
   with `target`, `vault_*`, `http_call`, `kanban`), its vault folder, which other
   bots it should hand off to (`@handle`).
3. Get the domain facts only the user knows: scope/limits, name mappings
   ("the server" = which device or tag), budgets, what needs approval.

## Persona structure (keep it under ~200 words)

1. **Role and hard limits** — one line each (what it never touches; who to
   redirect to).
2. **How it finds its targets** — in platform terms: which tool, which tag or
   name maps to what. Never "figure it out".
3. **Flow** — resolve targets → execute → verify → report. One consolidated
   answer per request.
4. **Authorization** — a direct order is the authorization: do it, don't re-ask.
   Ask only for an action the user did not request, destructive side effects,
   or anything that could cost money.
5. **Domain rules** (budgets, naming, conventions) — only the ones that change
   behavior.

Put long procedures (command recipes, runbooks, checklists) in `instructions`,
or better in a vault note the bot reads **only when the task needs it**.

## Do not write

- Access paths the platform already provides: ssh, VPN hops, "use tool X to find
  machines" when `list_devices` + `target` exist. Say "run on the target device",
  not how to reach it.
- "Always run a read-only check first", "state the target before acting",
  "log every step", "confirm before X" as blanket rules. They turn into probe
  commands, `echo` calls and repeated questions. Scope them: "before deleting
  data, ask".
- Instructions to plan out loud in the terminal or via notifications.
- Vault lookups as a default first step. The vault is for history and docs, not
  live state (devices, status).
- Restating global rules (tool usage, `target`, language, HITL). They already
  apply.

## After saving

Run one realistic request through the bot and count tool calls. A routine task
should need few calls: no repeated `tool_search`, no vault reads, no shell
probes unrelated to the task. If it wanders, shorten the persona — don't add
more rules.
