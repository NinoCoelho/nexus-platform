---
name: proposal-writer
description: Write a commercial proposal (proposta comercial) as a branded Word document, reusing brand-kit and docx-design. Use when the user says "proposta comercial", "orçamento para o cliente X", "write a proposal", "escopo e preço para ...". Skip when the document is a contract (use contract-review for analysis) or an internal report with no pricing.
type: procedure
role: sales
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# proposal-writer

Use when the user needs a client-facing proposal: problem, solution, scope, timeline, investment and terms. Skip for contracts and for internal reports without pricing.

## Procedure

1. Gather inputs; ask only what is missing, in one message: client name and contact, the client's problem/goal, what you offer, scope in/out, deliverables, timeline, price model and amounts, payment terms, validity, who signs. Search the vault (`vault_search`) for prior proposals, briefs and client notes to reuse tone and numbers.
2. Resolve the brand with the `brand-kit` skill (`brand.py show`); if the client has no profile, ask whether to use the user's own brand or the default.
3. Write the proposal in Markdown in the user's language. Structure: Cover (title, client, date, validity), Context and understanding, Proposed solution, Scope (included / not included), Deliverables and timeline table, Investment table (numbers right-aligned, locale format e.g. 1.416,50), Payment terms, Assumptions and dependencies, Why us / next steps, Acceptance. Put the key value proposition in one `>` callout.
4. Check arithmetic: totals, discounts and taxes must reconcile. Flag any value you assumed with `(confirmar)` and list them in chat.
5. Build with `docx-design` (`--cover`, `--toc` when over ~6 pages; follow its Prerequisites and Procedure) and verify with `doc-verify`.
6. Deliver (see below). Offer a short cover email as a follow-up, not a second file.

## Constraints

- Never invent prices, discounts, client facts, references or deadlines.
- Keep it under ~6 pages unless asked; one idea per section.
- Do not hardcode fonts or colors; the brand drives the style.
- Do not include other clients' names or data from reused vault proposals.

## Delivering the file
The `terminal` usually runs in the server sandbox, which cannot see the vault. Build the file under `/workspace`, then deliver it with `workspace_transfer` (`direction: "to_vault"`, `workspace_path: "/workspace/<file>"`, `vault_path: "<folder>/<file>"`) and cite the returned `link` to the user. Check `executed_on` in the `terminal` result: if it shows the user's own computer (satellite), the file is already on their disk and no transfer is needed. Never build bridges with `http_call` or poll for files that no tool will create.
