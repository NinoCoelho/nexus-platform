# Lessons (nexus-platform)

- **A minimal SSE consumer MUST filter by event type.** Concatenating any frame that
  has `text` leaks `thinking` (GLM/DeepSeek reasoning) into the chat as the answer.
  nexus separates `delta` from `thinking` — the UI follows the contract, not "any
  field with text".
- **`| tail` in a pipeline swallows the exit code** — chaining commit/push after
  `pytest | tail` commits a red suite. Use `pytest ...; test ${PIPESTATUS[0]} -eq 0`
  or run the gate as a separate command.
- **A test LLM call with a small max_tokens on a reasoning model (GLM)** spends
  everything on `reasoning_content` and `content` comes back empty — it is not a transport bug.
- **The platform's nexus lives in `core/src/nexus`** (transitional legacy engine) — the
  external `nexus` repo is a blueprint. `platform_core` is the new core; the gate
  (`tests/test_conformance.py`) applies only to it. If a worker hangs/downloads
  models, check the platform REPO's branch (`main`) and the root `uv sync`.
- **JWT tokens expire (15–30min)** — in manual testing, always log in again
  after restarting the gateway; a 401 on an old route is a stale token, not a new breakage.
- **`uv sync` inside a workspace member directory PRUNES the other members'
  packages.** The server declares `nexus-platform-worker` as a dependency (the gateway
  spawns the worker in the same venv) precisely for this. Always full-sync from the root.
- **Agent in a dead end: stop after 2 failures.** The agent's `terminal` runs in a sandbox
  that cannot see the vault; probing `host.docker.internal` ports does not help. Vault zips
  open with `vault_read` (`extract=true`). Sub-agents have no `terminal`/`ask_user`.
- **Edit `core/src/platform_core/`, never `core/src/nexus/`.** The worker/server only
  import `platform_core`; `nexus` is the frozen legacy engine. A feature built in the
  legacy tree (zip in `vault_read`) had no effect at all. See the root `CLAUDE.md`.

## `[length]` truncation with a cut-off tool call (2026-12-15)
- `auto_continue_max` only resumes text; a tool call cut off mid-JSON, or a turn without text, went straight to the banner (`auto_continue=0` in the log). E.g.: saving a large skill in a single `skill_manage`.
- Fix: `_maybe_split_retry` (`[agent].length_retry_max`) discards the partial call and asks for it to be redone in parts; the prompt steers toward a lean `create` + `patch`.
- When you see `turn ended truncated` in the log, look at `auto_continue=` and `reply_len=` first. `DEFAULT_MAX_OUTPUT_TOKENS` (8192) stays on purpose: raising it risks a 400 on strict APIs.

## Licensing: nexus-platform is source-available, NOT open source (updated 2026-12-18)
- **nexus-platform** is source-available (Nexus Community License draft; free for personal, educational, research and evaluation use; commercial use requires a Commercial License). Public repo: github.com/NinoCoelho/nexus-platform. The legacy **nexus** repo is under the Business Source License 1.1 (change date 2040-05-04 → Apache-2.0); until then it is not OSI open source either, and the legacy project is NOT open source.
- Never say "open source" in public material (only as an explicit negation). Linking the platform repo is allowed (the repo is public, no longer "proprietary, never mention it"); summarize the terms and point to `LICENSE`, without deadlines/numbers (the LICENSE is still a draft under legal review). "Self-hosted" ≠ open source.
- Before publishing text about the platform, grep for `open.?source|github|license`.

## Workflows: the definition lives in the vault (2026-12-17)
- User correction: the workflow YAML lives in the **vault**, like kanban/calendar/skills. SQLite holds only execution state (`workflow_runs`, `workflow_stage_events`) and rebuildable derived indexes.
- General rule: human/agent-editable content → vault; runtime state → SQLite. Do not create a parallel store for definitions.
- The (legacy) `core/CLAUDE.md` records that a workflows engine was removed on purpose (it tripled heartbeat + calendar). When reintroducing, do not duplicate the scheduler: cron must delegate to heartbeats and the executor must not have its own scheduling loop.

## The validator must not accept a type without a handler (2026-12-17)
- `subflow` passed validation but had no handler (it only failed at runtime); `calendar`/`channel` triggers had the same risk.
- Rule: when adding a stage/trigger type to the validator, add the handler and an execution test in the same commit; anything without a handler must be rejected with "not available yet".
- `core/CLAUDE.md` no longer says workflows must not be reintroduced: only the legacy engine remains removed; the `platform_core` one is the owner's decision.

## Shared tree: another session switches branches mid-work (2026-12-17)
- Symptom: Phase 2 commits landed on `main` and Phases 0/1 stayed only on `feat/workflows`; the new routes "vanished" from the working tree (the tree was `main`'s).
- Cause: another Claude session ran `git checkout main` in the same directory between two of my commits. A foreign `merge`/`stash` had also already reverted uncommitted edits before.
- Rules: (1) run `git branch --show-current` and `git log --oneline -3` immediately before EVERY commit; (2) after committing, confirm the commit is on the expected branch; (3) if HEAD changed, do NOT switch branches (the other session depends on it): bring the commits over with `git diff X^ X | git apply --cached` + `git commit -C X` and then `git apply` on the working tree, which does not touch other sessions' files; (4) commit early and in small pieces; (5) in tests with a local server, never use the real gateway's port (18900): use your own ports and check with `lsof` who is listening.

## Bot Ops going in circles: the root cause was at the source, not the persona (2026-12-17)
- Symptom: Ops (GLM flash) used 18 tool calls for "update the server + oracle satellites" (expected 4–7); refining the persona twice did not fix it.
- Causes: (1) the Master writes personas without a contract with the platform's tools (generic habits: ssh/tailscale, "check first", "declare target", vault); (2) `list_devices` was cited by the global prompt but hidden behind `tool_search`; (3) `tool_search(query=)` ignored already-advertised tools, which read as "does not exist"; (4) repeat_guard only caught identical calls.
- Rules: (a) every tool the global prompt tells the agent to call must be in the core set (flash models do not turn schema-in-text into a call); (b) an agent-generated persona follows the `bot-builder` skill and describes the role, not access paths the platform already resolves; (c) fix the source of the problem, do not rewrite the Master's output by hand; (d) tool search must answer "already available" on every path (`names=` and `query=`).

## Desktop control: "it worked" fooled us four times (2026-12-18)
- Symptoms and causes: (1) the bot kept repeating `terminal` and claiming to have the tool: stubs registered by the worker after `build_tool_registry` were filtered out of the core set (`_CORE` computed too early); (2) the gate refused every model: the source of truth for "vision" on the platform is the gateway's `models.vision` flag, not the core catalog; (3) the banner did not go away on Stop: the global `on_window_event` prevented ANY window from closing; (4) the approval never showed up: with `confirm_live_mutable` off the confirmation flow does not even fire.
- Rules: (a) a tool the host registers late goes into `_HOST_LATE_CORE` (with a test that fails without it); (b) model capability on the platform comes from the gateway (`NEXUS_LLM_VISION_MODELS`), never from the local catalog; (c) a Tauri window handler applies to all windows: scope it by label; (d) "strict" does not mean "always asks": read the code that decides; (e) an end-to-end test only counts after checking the audit log for WHICH tool ran (a "success" via osascript tested nothing); (f) a live test that captures the screen writes the image to /tmp: delete it right away.
