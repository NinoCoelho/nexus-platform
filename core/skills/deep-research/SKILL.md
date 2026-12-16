---
name: deep-research
description: Use when the user wants a thorough, source-backed research report (deep dive, "what does the evidence say", comparisons, "X vs Y", health/product/legal/financial topics) with citations saved to the vault. Skip when a quick answer with a few cited sources is enough (use web-research) or when you only need to run independent investigations and read the answers yourself (use parallel-research).
type: procedure
role: research
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

# deep-research

Routing: report-grade, vault-saved research with two-phase fan-out and an adversarial check. Quick cited answer -> `web-research`; plain parallel fan-out with no report -> `parallel-research`.

**Tools note:** the sub-agent prompts below say `web_search` / `web_scrape`. They are registered only when `[search]`/`[scrape]` are enabled in config; confirm with `tool_search` that they exist. If not, tell sub-agents to use `browser` / `http_call` to search and read pages instead (same output format, same caps). Sub-agents have no `terminal` and no `ask_user`.

Detailed prompt templates: `reference/prompts.md`. Synthesis, citation rules, vault file format, chat reply and gotchas: `reference/synthesis.md`. Read the one you need at the step that uses it (via `skill_view` with the file path).

## When to use
- Any query where the answer needs to cite real sources with URLs
- Health, supplement, product, or medical topics (always)
- Comparisons, reviews, or "vs" queries
- Legal, financial, or safety-critical subjects
- When the user asks for a deep dive, analysis, or "what does the evidence say"
- NOT for: simple factual lookups, math, coding, creative writing

## Execution model

This skill uses `spawn_subagents` in **two phases** to keep the parent context clean while going deeper than a single fan-out can.

- **Phase 1 — breadth.** 3–5 sub-agents cover distinct angles in parallel. Each returns a compact structured summary. The parent never sees raw scraped content.
- **Phase 2 — depth.** Read the phase-1 findings, identify contradictions / weak-evidence claims / gaps, and fan out a second time with focused follow-up prompts. Skip phase 2 only if phase 1 surfaced no contradictions or weak-evidence claims worth chasing.

After both phases the parent has a small, structured pile of findings — typically 5–15 KB of text — and writes the final research **to the vault as the canonical artifact**. The chat reply is just a bottom-line + a link to the vault file.

**Why fan out twice:** A single breadth pass surfaces claims but not their cross-source verification. Phase 2 closes that loop without bloating the parent: each follow-up sub-agent does its own scraping in its own context.

**Why vault-as-canonical:** A deep-research output is a document, not a chat message. Putting it in the vault makes it linkable, searchable, re-usable, and editable. The chat thread becomes a pointer, not the artifact.

## Steps

### 1. Decompose into research angles

Pick 3–5 sub-questions that cover the topic from different perspectives. Adjust angles to the domain:

**Health / supplements:**
- `[topic] clinical evidence peer reviewed`
- `[topic] criticism limitations side effects`
- `[topic] FDA regulation`

**Products / brands:**
- `[topic] review independent`
- `[topic] vs [competitor] comparison`
- `[topic] scam criticism complaints`

**General research / news:**
- `[topic] overview analysis primary sources`
- `[topic] latest news developments`
- `[topic] expert opinion criticism`

Always include at least one angle aimed at criticism, limitations, or negative coverage.

### 2. Phase 1 - breadth fan-out via `spawn_subagents`

Call `spawn_subagents(tasks=[...])` with one task per angle (max 8). Each `prompt` must be **self-contained** (the sub-agent has zero memory of this chat). Use the **Phase 1 template** in `reference/prompts.md` literally. Pick short `name`s (`evidence`, `criticism`, `regulation`, ...) so synthesis can cite which angle surfaced what.

### 3. Phase 2 - depth fan-out (targeted follow-ups)

Read the phase-1 findings and decide whether a second pass is warranted. Look for:
- **Contradictions** between angles (sub-agent A says X, sub-agent B says ~X).
- **Single-source claims** — important assertions backed by only one source, especially if that source is `company`, `press-release`, or `affiliate`.
- **Critical gaps** — questions central to the user's query that no phase-1 sub-agent answered.
- **Weak-evidence flags** — claims tagged as ingredient-level only, open-label, small-N, or industry-funded where independent verification matters.

If you find none of the above, skip phase 2 and go to step 4.

Otherwise, spawn another `spawn_subagents` call with 2-4 **focused** tasks, each targeting one contradiction, claim or gap (not a broad angle). Use the **Phase 2 template** in `reference/prompts.md`.

#### Adversarial sub-agent (default-on)

In addition to the verification tasks above, **add one more task to the same `spawn_subagents` call**: an adversarial sub-agent whose explicit job is to attack the phase-1 findings — find what got missed, framed too charitably, or quietly contradicted.

**Run the adversarial task by default. Skip it only when ALL of these are true:**
- The topic is a neutral factual lookup (history, definition, technical concept)
- No commercial actor stands to gain from any framing of the answer
- No specific product, service, person, or organization is being evaluated
- The user is not making a purchase, treatment, investment, legal, or safety decision based on the answer

**ALWAYS run it when ANY of these are true** (these override the skip conditions above):
- Health, supplement, medical, drug, or wellness topic
- Product, brand, or service evaluation (incl. "X review", "X vs Y", "is X legit", "should I buy/use X")
- Legal, financial, tax, or regulatory subject
- Safety-critical: nutrition, exercise, parenting, home/auto repair affecting safety
- Phase-1 results contain >50% `company`/`press-release`/`affiliate` sources
- Phase-1 findings contain visible contradictions between angles
- Topic involves a publicly-traded company (deals, earnings, restructurings, M&A)
- Politically or socially contested topic

When in doubt, run it. The cost of one extra phase-2 sub-agent is much smaller than the cost of shipping a one-sided answer.

Use the **Adversarial template** in `reference/prompts.md`. Its verdict (`significant-issues-found | minor-issues | nothing-substantive-found`) drives the `## Caveats` section.

### 4-12. Aggregate, triage, write, cite, reply

Follow `reference/synthesis.md` (read it now). Summary of the contract: build a de-duplicated source map; flag >50% company/press-release/affiliate sources; run the evidence triage; write `research/<slug>-<YYYY-MM-DD>.md` with `vault_write` (bottom line first, `[N]` citations, `## Caveats`, `## Sources`); the chat reply is only a `vault://` link + 2-4 sentence bottom line (+ strongest caveat; required when adversarial found significant issues). Never fabricate citations; never drop adversarial findings silently. If a sub-agent errored, say so and proceed with partial findings.
