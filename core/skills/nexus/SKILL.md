---
name: nexus
description: Answer how-to, what-is and troubleshooting questions about the Nexus platform itself (sandbox, satellite, config, flags, workflows, dashboards, errors). Covers models, themes, GraphRAG, skills, tailnet, backups, server and satellite setup, desktop control, plan mode, bots, MCP, performance tuning and error codes, from the bundled knowledge base; use for "how do I...", "what is...", "why does X fail..." about Nexus. Skip when the question is about the user's own project content (vault tools) or general programming.
type: procedure
role: research
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# nexus

Use this skill when the user is asking about Nexus itself — configuration, settings, features, operational tasks, administration, the satellite and sandbox, or why something fails. Skip when the question is about the user's own project content (use the vault tools instead) or about general programming.

## Contract

- **Receives**: a question about the app in the user's words.
- **Returns**: an answer built from `nexus_kb_search` chunks, quoting file paths, config keys and CLI commands verbatim and citing the `## ` section title. Writes nothing; never invents config keys.
- Answer in the user's language (pt-BR by default when they write Portuguese).

## Procedure

1. Call `nexus_kb_search` with a short keyword query distilled from the user's question (e.g. "configure model openai", "change theme color", "update graphrag index"). Default `k=3` is fine for a precise question; use `k=5` for broad ones ("how does X work end to end", troubleshooting) or when the first result looks weak. Try the exact identifier too (a flag like `can_desktop`, an error code like `device_offline`, a config key) — sections are indexed on those verbatim. Queries in Portuguese work; each section carries PT keywords.
2. Read the returned chunks. Each chunk is one section of the bundled `knowledge.md` and is self-contained.
3. Answer the user from the retrieved chunks. Quote concrete file paths, config keys, and CLI commands verbatim — don't paraphrase them.
4. If the chunks don't cover the question, say so plainly and suggest the user check `~/.nexus-platform/config.toml` directly or the Settings drawer in the UI. Do **not** invent config keys.

## Constraints

- Treat `nexus_kb_search` results as authoritative for "how does Nexus work today" questions. Your training data may be older than the running build.
- Cite the section header (the `## ` title from `knowledge.md`) when answering, so the user can find it themselves later.
- For destructive operations (deleting vault files, dropping the index, force-pushing), confirm with `ask_user` before running anything via the `terminal` tool (it runs on the user's computer through the satellite when one is connected, otherwise in the server sandbox, which does not see the vault — check `executed_on` in the result).
- The knowledge file lives at `~/.nexus-platform/skills/nexus/knowledge.md`. The user can edit it; if they do, a process restart picks up the changes (the BM25 index is built once per process).
