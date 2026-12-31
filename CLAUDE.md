# CLAUDE.md (nexus-platform)

## ⚠️ Where to edit the agent engine: ALWAYS `core/src/platform_core/`

The worker and the server import **only** `platform_core` (`platform_core.agent`,
`platform_core.main`, `platform_core.tools`, …). The `core/src/nexus/` tree is the
**frozen legacy engine**: it stays in the repo only as reference/transition
(README §"nexus code") and **no platform process loads it**.

- Changed a tool, prompt, loop, vault, skills runtime? → `core/src/platform_core/…`.
  E.g.: `tools/vault_tool.py`, `agent/prompt_builder.py`, `agent/loop/helpers.py`.
- **Do not edit `core/src/nexus/`**, unless the user explicitly asks. An edit there
  has no effect at runtime (it has already happened: `vault_read` with zip support was built in the
  wrong place and the agent still lacked the feature — commit 3f1b2f9 vs 3ed2975).
- Before editing a file, confirm the path contains `platform_core` and run
  `grep -rn "<symbol>" core/src/platform_core`. If it only turns up in `nexus/`, stop and ask.
- Tests for the new core: `core/tests/` (`uv run pytest` from the root). `core/tests_nexus/`
  covers the legacy engine and does **not** validate what runs in production.
- `core/CLAUDE.md` describes the inherited architecture (paths `agent/src/nexus/…`,
  `~/.nexus/`). Use it to understand concepts, but map the paths to
  `core/src/platform_core/…` and the state to `~/.nexus-platform/`.
- Bundled skills (`core/skills/`) are shared; those do apply to the platform.

## Keep the agent's knowledge base in sync

`core/skills/nexus/knowledge.md` is what the agent searches (`nexus_kb_search`) to answer "how does the
platform work / why does X fail". When you add or change a user-facing tool, `can_*` flag, `config.toml` /
`platform.toml` key, env var, error code, limit, satellite/desktop behavior or operational procedure, update
the matching `## ` section there (English, ends with a `Keywords:` line in EN + PT). Installed homes receive
the new file automatically unless the user edited it (`_sync_builtins`). `core/tests/test_nexus_kb_coverage.py`
fails when a registered tool, flag or config section is missing from the KB.

## Workflows

- Engine: `core/src/platform_core/workflows/` (model, executor, service, store, triggers, expr, mcp_tools); agent tool `tools/workflow_tool.py`; skill `core/skills/workflow-builder/`; routes `core/src/platform_core/server/routes/workflows.py`.
- Web: `web/src/screens/Workflows.tsx`, `web/src/components/workflows/`, `web/src/styles/workflows.css`.
- Definition in the vault (`workflows/<id>.yaml`), state in SQLite, enabled per group with `can_workflows`. Details and rules: "Workflows" section of `core/CLAUDE.md`.
- Satellite: `docs/satellite-hooks.md` and `docs/satellite-sensors.md`.
- Tests: `cd core && uv run pytest tests -q` (`test_workflows_*.py`); web: `npm run test:canvas`.

## Publishable dashboards

- Core: `core/src/platform_core/dashboards/` (model, service, widgets, sql_sandbox, snapshot, publisher, gateway_sink, approvals, app_import); agent tool `tools/dashboard_publish_tool.py`; skill `core/skills/dashboard-builder/`; routes `core/src/platform_core/server/routes/dashboards.py`; wiring in `server/dashboard_wiring.py`.
- Gateway: `server/src/nexus_platform_server/routes_dashboards.py` (`/dashboards-pub/*`, `/d/{slug}`), `routes_directory.py` (`/directory/*`), `branding.py`, `published_dashboards` table in `db.py`, keep-alive in `supervisor.py`.
- Web: `web/src/screens/Dashboards.tsx`, `web/src/components/dashboards/`.
- Definition in the vault (`dashboards/<id>.yaml`), snapshot on the gateway, enabled per group with `can_dashboards`. Rules: "Publishable dashboards" section of `core/CLAUDE.md`.
- Tests: `cd core && uv run pytest tests -q` (`test_dashboards_*.py`, `test_dashboard_publish_tool.py`); gateway: `server/tests/test_dashboards_pub.py`, `test_branding.py`, `test_directory.py`, `test_worker_keepalive_dashboards.py`; web: `npm run test:dashboards`.

## On-screen notices and bot messages

- Core: `agent/deliver_message_tool.py` (unattended runs only), `server/services/bot_messages.py` (durable outbox `notice_outbox`: chat message first, then the notice; failures, HITL, alarms).
- Gateway: `notices.py` (frames), `routes_notices.py` (`/internal/notices`), the inbox is the source of "unread"; worker sender in `shared_tools.install_notice_sender`.
- Satellite: `notices.rs`, `notice_window.rs`, `public/notices.html`. Web: `chatLink.ts` (`#/chat/<session>`).
- Rules: never send form fields; title/body are untrusted text (textContent only); hiding a card never reads or approves; no answer buttons while desktop control is active; publish the gateway before the satellite.

## Event queue (workflow triggers)

- Gateway: `server/src/nexus_platform_server/events/` (`store.py` = `<home>/events.db`, `dispatcher.py`; producers `producer.py` (pollers), `cron.py`, `ingress.py` = public `POST /webhook/{token}`, `hooks.py` = satellite). Worker: `core/.../server/routes/event_deliveries.py` (`/internal/events/{outbox,match,deliveries}`; `NEXUS_PLATFORM_EVENT_QUEUE` makes the worker leave its outbox and cron to the gateway), `WorkflowService.match_event` / `deliver` / `delivery_status`. Docs: `docs/event-queue.md`.
- Producer process `events/__main__.py` (optional unit, `scripts/nexus-events.service`); who polls is a file lock (`events/turns.py`). Anything a second process writes must be cross-process safe (refresh tokens: compare-and-set) and it must release the home for a restore.
- Rules: producers only insert (never wake a worker); a cursor moves only after the row is on disk; the worker matches and runs, the gateway never reads workflow definitions; one delivery = one run (`workflow_runs.delivery_id` unique); whatever cannot run stays queued with a `block_key`; a failed or interrupted run is never re-run by itself (automatic retry only for recognised blocks, `workflows/blocks.py`: add a code there, not a text match in the gateway); connector tools answering `ok: false` fail the step; the admin view carries no payload and no error text; an offboarded/deleted account's queue is erased.
- API `events/routes.py` (`/api/event-queue`, `/admin/event-queue`, before the `/api` catch-all); web `components/events/` (`npm run test:events`).
- A new trigger source: a producer, a branch in `event_deliveries._event` (what matches, what the run receives) and tests. Collecting from a worker must never start it nor count as activity. The webhook route is unauthenticated: keep the uniform 404, hashed tokens, size and rate limits, and never log the URL.
- Tests: `server/tests/test_events*.py`, `core/tests/test_workflows_deliveries.py`.

## Admin Connections (MCP + REST APIs)

- Gateway: `server/src/nexus_platform_server/connections.py` (pure: validation, secret split/merge, overlay), `routes_connections.py` (`/admin/connections`, `/api/connections`), tables `connections`/`connection_access` in `db.py`, delivery in `supervisor.py` (`_reconcile_connections`, `PUT /internal/connections`) and `spawn_env.py` (`NEXUS_PLATFORM_CONNECTIONS`), personal-MCP guard in `proxy.py` (`can_personal_mcp`).
- Worker/core: `core/src/platform_core/connections/overlay.py` (memory-only managed set, merged in `mcp_lifecycle.build_mcp_manager`), `connections/openapi_adapter.py` (REST → `McpToolHandler`s hosted by `NexusMcpManager`), worker route `worker/src/nexus_platform_worker/live_connections.py`.
- Never persist the overlay into `config.toml`; secrets are write-only; mutating REST ops are off by default and ask the human (`confirm_mutating`).
- Approval of data-changing calls (REST, M365, Google) has one chokepoint, `openapi_adapter.request_approval` (state in `connections/approval_grants.py`): YOLO or a chat "yes to all" (30 min) skip the card; inside a workflow there is never a card, it runs only with scheduled YOLO or the workflow's "Automatic execution" (SQLite, never the YAML; human-only), else fails. `ask_yes_no` is for questions YOLO must not answer. A new connector tool calls `register_read_actions`.
- Web: `web/src/components/admin/ConnectionsSection.tsx`; Settings > MCP shows managed servers read-only.
- Tests: `core/tests/test_connections_*.py`, `server/tests/test_connections.py`.

## Offboarding and handover

- Gateway: `server/src/nexus_platform_server/offboarding.py` (state machine, path policy, read-only `SourceWorker`, import), `routes_offboarding.py` (`/admin/offboarding/*` master only; `/api/handover/*` for recipients, registered before the `/api` catch-all proxy in `app.py`), tables `handover_grants` and `offboard_audit` (append-only triggers) in `db.py`, `allow_offboarded` in `supervisor.py`, status checks in `auth.py`, `llm_proxy.py`, `routes_identity.py`, `spawn_env.py` (`NEXUS_PLATFORM_NO_SCHEDULERS`).
- Web: `web/src/screens/Handover.tsx`, `web/src/components/handover/`, `web/src/components/admin/{OffboardingSection,OffboardDialog}.tsx`, `web/src/styles/handover.css`.
- States `active -> disabled -> offboarded -> deleted`; offboard needs a disabled non-master account plus a reason and is one-way; delete needs the typed e-mail. Delete audit: `user_delete_started` before, `user_delete` only after home and DB rows are gone, `user_delete_failed` on error (account kept, re-deletable). `_system/` and `Calendars/` are hidden from handover like credentials. Details, API and limits: `docs/offboarding.md`.
- Rules: the source is read ONLY through its own worker via the GET allowlist (`READ_ROUTES`), never from disk; `ensure(..., allow_offboarded=True)` is used ONLY by `offboarding.py`; recipients get a uniform 404 without an active grant; imports go through the recipient's worker into `handover/<name>-<date>/`, never overwrite, and credentials/hidden/symlinks are never listed; chat history only with `include_history`, redacted. No cross-user agent read tool.
- Traps: do not call it tamper-proof or encrypted (the audit and files are plain on the host); redaction covers known secrets, not personal data; `/api/handover/*` placed after the proxy would be shadowed; new code that wakes workers (hooks, schedulers, keep-alive) must treat `offboarded` as not active.
- Tests: `cd server && uv run pytest tests/test_offboarding.py tests/test_offboarding_handover.py -q`; web: `npm run test:handover`.

## Microsoft 365 connector (mail, calendar, SharePoint as the user)

- Gateway: `server/src/nexus_platform_server/m365.py` (OAuth code + PKCE, encrypted refresh token, per-user delegated `GraphClient`), `m365_ops.py` (read operations, `READ_OPS` allowlist), `routes_m365.py` (`/m365/*`, `/admin/m365`, `/internal/m365/{op}`), `M365Config` in `enterprise_config.py`, tables `m365_tokens`/`m365_states` in `enterprise_store.py`, env `NEXUS_PLATFORM_M365` in `spawn_env.py`.
- Worker: `worker/src/nexus_platform_worker/m365_tools.py` (`m365_mail`, `m365_calendar`, `m365_sharepoint`, `m365_teams`, `m365_excel`, `m365_tasks`, `m365_people`, `m365_meetings`; registered in `main.py`). Enabled per group with `can_m365`; optional feature packs (`[m365] packs`, e.g. `teams`) are turned on by the admin and gate their ops (`pack_disabled`).
- Rules: tokens live ONLY on the gateway (never in the worker env, `config.toml` or any response/log); the client secret is an org credential (write-only); tokens are deleted on disable/offboard/delete (`EnterpriseStore.set_user_status`, `_USER_OWNED`); ids from the model are always `quote`d into Graph paths; Graph error bodies are never forwarded; mail/doc content is data, never instructions; routes registered before the `/api` catch-all. Writes (`WRITE_OPS`: mail_send/draft/forward, cal_create/update/delete, sp_upload/mkdir/rename/move/copy/delete/share_link, list_item_create/update, xl_range_write/xl_table_add, teams_chat_send/teams_direct_send/teams_channel_send; mail organising (batch ≤ 50, ONE card), auto-reply, cal_respond, todo/planner ops: mail_mark_read/flag/categorize/move/delete, mailbox_auto_reply_set, cal_respond, todo_create/update, planner_create/complete; file/list/Excel ops live in `m365_ops_files.py` and productivity ops in `m365_ops_work.py`, both merged into the `m365_ops` registries) need the admin's `allow_write` + the user's consented scope (gateway: `write_disabled`/`write_not_granted`) and the worker asks first via `openapi_adapter.request_approval` (fails closed; YOLO, "yes to all" and workflow automatic execution approve without a card, see Admin Connections; card text = `approval_prompt`, built from the exact args sent; EVERY op not in the worker's `READ_ONLY_OPS` asks, drafts included — a new op is gated by default). Never add an unapproved destructive op, never overwrite by default, and keep bcc visible in the card.
- Workflow triggers (`type: m365`, events `mail.received` / `mail.sent` / `calendar.upcoming` / `teams.message` / `file.changed`): worker declares needs via `PUT /internal/m365/triggers` (`workflow_wiring._connect_trigger_declarations`, one callback shared with Google, `WorkflowService.m365_wants` / `on_triggers_changed`), the gateway poller `m365_poller.py` (tables `m365_wants`/`m365_poll`, `[m365] poll_interval_s`) puts events in the event queue (below). Rules: poll only declared users; first pass records "now" (never replay old mail; `m365_set_wants` drops the cursor of any feed no longer wanted, so a new feed needs its name in `_m365_resource`); advance cursors/seen-sets only for events the worker accepted (413/422 count as consumed: retrying would block the feed); metadata only, never bodies; `offboarded`/disabled users are never polled or woken; `teams.message` only polls the chats/channels a workflow named (and only while the admin `teams` pack is on), `file.changed` uses the drive delta feed and advances the delta link only after every event of the pass was accepted (`kind` created/modified/deleted is derived from `createdDateTime` + the cursor's `at`/`since`/`created`; `folder` is resolved from the parent id because delta omits paths; `change` keeps its old values for existing workflows; the editor picker reads `GET /m365/browse/{sites,drives,drive,folders}`; its site list has independent sources (`_find_sites`) and fails only when all of them do), and events caused by the user (`from_me`/`by_me`) never match unless the trigger sets `include_own` (loop guard; `mail.sent` has none, so docs tell authors to filter); any new event kind needs the validator, `matches`, the catalog entry (`triggers_catalog.py`) and tests together.
- Never drop what a feed returned: a pass ends at a page boundary and saves the `nextLink`/page token; while catching up, the cursor's `at` stays at the last complete pass (Microsoft 365 and Google Drive). An expired delta link (410) recovers with `delta?token=<at>`, else restarts from now and logs it. One failing resource never stops the user's others.
- Shared mailboxes (pack `shared_mail`): `mailbox` on `m365_mail` and on `mail.received`/`mail.sent` triggers; only the ops in `SHARED_MAIL_SCOPES` (gateway) / `SHARED_MAILBOX_OPS` (worker) accept it. A new mail op must build its URL with `_box(a)` and be listed in both, or it is refused; never let an op that got a `mailbox` fall back to `/me`. Card lookups must pass the same `mailbox`, and `triggers.matches` keeps personal and shared events apart.
- Distinct from the app-only SharePoint KB sync (`sharepoint.py`), which is unchanged.
- Web: `web/src/components/settings/sections/M365Section.tsx` (Settings > Microsoft 365), `components/admin/M365Section.tsx` (Admin > Company), flag in `GroupDialog.tsx`, OAuth return (`?m365=`/`?m365_error=`) handled in `App.tsx`. Setup and first-tenant checklist: `docs/m365-connector.md`.
- Tests: `cd server && uv run pytest tests/test_m365.py tests/test_m365_ops.py tests/test_m365_poller.py -q`; `cd worker && uv run pytest tests/test_m365_tools.py -q`.

## Claude Code provider (host CLI as a model)

- Gateway: `server/src/nexus_platform_server/claude_code/` (`transport.py` = httpx transport mounted on `upstream_client` for the reserved host `claude-code.invalid`; `openai_adapter.py` pure translation; `runner.py` CLI process behind the `ClaudeExecutor` protocol, the seam for a future satellite executor; `mcp_stub.py` only lists tools). `providers.kind` / `providers.owner_user_id`; status in `routes_providers.py`.
- Rules: only the unmodified `claude` binary with its own sign-in, never its tokens; the provider serves ONLY `owner_user_id` (Anthropic's terms forbid intermediating a plan for others), checked in `llm_proxy._route_request` and `/api/models`; `_entry_from_row` keeps it out of automatic routing and fallback; never `local`; the child gets an env allowlist (no gateway secrets, no `ANTHROPIC_API_KEY`).
- Traps: `--safe-mode` drops our MCP server; the CLI truncates tool descriptions at ~2 KB (overflow goes to the system prompt); the rendered history must stay append-only or the prompt cache is lost; runner cleanup must stay synchronous (cancelled requests cannot await).
- Tests: `cd server && uv run pytest tests/test_claude_code_provider.py -q` (fake CLI).

## Standalone Mac app (single-user edition)

- Same code, two editions: `NEXUS_PLATFORM_EDITION=standalone` (env only). Gateway: `standalone.py` (process protocol, `harden()` policy, `StandaloneGuard`, the only user, worker keep-alive, backup tick) and `routes_local.py` (`/auth/local/*`, launch secret). Web: `web/src/edition.ts` (what is hidden) and `screens/Welcome.tsx`. App: cargo feature `standalone`, `tauri.standalone.conf.json`, `flavor.rs`, `local_gateway.rs`, `nexus_window.rs`.
- Rules: the launch secret goes only through the child's stdin (never argv, env, log or page); the `nexus` window label never enters `capabilities/`; policy lives in code, never in `platform.toml` (a restored backup must not turn server features on); a new multi-user route goes into `_OFF`/`_READ_ONLY`, a new screen into `edition.test.mjs`. Port 18930 (18990 is the MCP server).
- The runtime keeps the checkout layout (`parents[3]`) and is read-only and signed: never write next to the code. Ad hoc signatures cannot use hardened runtime (libraries stop loading).
- Local models (MLX): `local_models/` + `routes_local_models.py`, web `components/local-models/`, engine `satellite/mlx/`. Rules: the process address/secret are never stored or sent to the browser; `is_managed` providers never fall back to another provider; list only models tested with the agent (`local_models_catalog.py`). Tests: `server/tests/test_local_models.py`, `npm run test:local-models`.
- Build: `satellite/scripts/build_standalone.sh` (runtime by `build_runtime.sh`, checked by `runtime_audit.py`: arm64, macOS 14, no Homebrew paths). Details: `docs/standalone-mac.md`.
- Tests: `cd server && uv run pytest tests/test_standalone.py -q`; `cargo test --lib --features standalone`; web: `npm run test:edition`.

## Google connector (Gmail, Calendar, Drive, Sheets as the user; several accounts)

- Gateway: `server/src/nexus_platform_server/google.py` (OAuth + PKCE, token custody), `routes_google.py` (`/google/*`, `/admin/google`), `GoogleConfig` in `enterprise_config.py`, tables `google_accounts`/`google_states`/`google_wants`/`google_poll` in `enterprise_store.py`. Enabled per group with `can_google`; packs `tasks`, `people`, `chat`.
- Operations: `google_client.py` (service names, never URLs; only reason codes leave), `google_ops.py` (Gmail, Calendar), `google_ops_files.py` (Drive, Sheets), `google_ops_work.py` (packs: Tasks, People, Chat); each `OPS` entry declares scopes (any of), `write` and `pack`; `_gate` in `routes_google.py` checks them and `POST /internal/google/resolve` runs the same gate before the approval card. Worker: `worker/src/nexus_platform_worker/google_tools.py` (`gmail`, `gcalendar`, `gdrive`, `gsheets`, `gtasks`, `gpeople`, `gchat`; `READ_ONLY_OPS` fail-closed).
- Rules for operations: a write with several accounts needs `account` (`account_required`); the card always names the account and is built from the exact args; Drive allows duplicate names, so writes check the name first; only trash, never permanent delete; Gmail attachment ids change per request, expose part ids; ids are always quoted into paths.
- Rules: same custody rules as Microsoft 365 (tokens only on the gateway, write-only secret, no Google body in logs/responses). Accounts are keyed by Google's `sub`, never by e-mail. Consent is granular: compare full scope strings with what was granted, for reads too. `invalid_grant` marks that one account `reconnect` (compare-and-set on the stored token), never deletes it. Revoke at Google only when no other user holds the same `sub` (revoking removes the whole project's access) and never on reconnect. The callback must carry the `nexus_google_connect` cookie set by `/google/connect`. Never request `https://mail.google.com/` (`gmail.modify` covers everything except permanent deletion). A new `google_*` table goes into `google_clear_user` and `_USER_OWNED`.
- Workflow triggers (`type: google`): `google_poller.py` (per user, account and resource; same rules as the M365 poller), `PUT /internal/google/triggers` + `WorkflowService.google_wants`, events go into the event queue (below). `on_triggers_changed` is ONE slot: declare every provider in `_connect_trigger_declarations`. Payloads and filters are shared with M365 (`triggers.matches`, `connector_config_error`) plus `account` (required for `file.changed`). Mail uses the history feed; on 404 it recovers by date. Never combine a calendar `syncToken` with `timeMin`. Editor: `GoogleDriveField.tsx`, `GET /google/browse/{drives,folders}`.
- Web: `web/src/components/settings/sections/GoogleSection.tsx`, `components/admin/GoogleSection.tsx`. Setup: `docs/google-connector.md`.
- Tests: `cd server && uv run pytest tests/test_google*.py -q` (fake Google in `google_fakes.py`; `test_google_ops.py` is end to end, worker tool to gateway); `cd worker && uv run pytest tests/test_google_tools.py -q`.

## Backup and restore (disaster recovery)

- Gateway: `server/src/nexus_platform_server/backup/` (engine, destinations, retention, schedule, restore, boot, CLI), `routes_backup.py` (`/admin/backup/*` master only; `/auth/restore/*` only with zero users). Docs: `docs/backup-restore.md`; script: `scripts/restore.sh`.
- Web: `web/src/components/admin/BackupSection.tsx` and the restore wizard.
- Rules: a new store under the home is backed up automatically (denylist in `backup/inventory.py`, anchored paths); add only regenerable data to it. A new absolute path stored outside `platform.db`/`knowledge.db`/the listed configs needs an entry in `restore._TEXT_CONFIGS`. The age identity is never stored on the server; destination secrets are write-only; restore only runs with the gateway stopped or at boot.
- Tests: `cd server && uv run pytest tests/test_backup*.py -q`.

## Destructive actions

Every delete, revoke, disconnect or discard asks for confirmation before it runs. Web: `useConfirm` (`web/src/hooks/useConfirm.tsx`) or `ConfirmDialog`; iOS: `confirmationDialog`; Chrome panel: two-step inline button. The message names the item and says truthfully whether it can be undone. Removing an item from a form that was not submitted yet does not need it.

## Satellite release (mandatory for every version)

1. Bump `satellite/src-tauri/{Cargo.toml,Cargo.lock,tauri.conf.json}`, commit, tag `satellite-vX.Y.Z`, push (the `satellite-linux` CI publishes the release with the Linux binaries).
2. Run `satellite/scripts/publish.sh X.Y.Z`: it builds/attaches the Mac DMG and copies everything to `~/.nexus-platform/satellite-dist/`. The gateway only serves what is there — skipping this step makes the Linux one-liner and the Mac card deliver the old version.
3. Confirm `curl localhost:18900/relay/version` → `latest_app_version` = X.Y.Z.

## Platform release and server update (garoupa)

Every production instance follows **release tags** (`v*`), never `main`.

1. Merge to `main`, then run the `release` workflow (`gh workflow run release.yml -f version=X.Y.Z`). It runs CI, makes a release commit that force-adds `web/dist`, and tags `vX.Y.Z`. No tag, nothing to update.
2. On each instance click Admin > "Atualizar" (`POST /admin/update`). It starts `nexus-update-<x>.service`, which runs `/usr/local/sbin/nexus-server-update` (a **root-owned copy** of `scripts/server-update.sh`: re-copy it to the host whenever the script changes), checks out the newest tag, `uv sync --frozen`, restarts the unit, health-checks `/healthz`, rolls back on failure. A tag whose parent commit is already in the checkout is skipped (no downgrade).
3. garoupa instances (all system units, restarted by the update unit via sudoers `/etc/sudoers.d/nexus-update`): **nino** (`nexus-platform`, user `nexus`, 18900, `/home/nexus/nexus-platform`), **opex** (`nexus-platform-opex`, user `nexus-satellite`, 18901, `/var/lib/nexus-satellite/opex/repo`), **dev** (`nexus-platform-dev`, user `nexus-satellite`, 8100 on the tailscale IP, `/var/lib/nexus-satellite/nexus-dev/repo`). Gateway drop-in `update.conf` sets `NEXUS_PLATFORM_UPDATE_COMMAND`. Access: `tailscale ssh root@garoupa`.

Traps:
- `web/dist` and `chrome/dist` are gitignored, but a tag **tracks `web/dist`** (not `chrome/dist`). `git checkout -f` between a tag and a non-tag commit **deletes** the tracked files: the gateway then returns 404 on `/` while `/healthz` stays 200. Never move a checkout by hand between a tag and a branch commit; if it happens, rebuild: `cd web && npm ci && npm run build`, then restart the unit (the UI is mounted at startup).
- `chrome/dist` is never in a tag. After a deploy that touches `chrome/`, or if `/downloads/chrome` fails, run `chrome/build.sh` as the instance user (needs node + zip).
- The old `/usr/local/bin/nexus-update` (origin/main flow) and dev's `start.sh` are legacy; do not use them (a second process on 8100 conflicts with the unit).
- Check a deploy with `/healthz` **and** `/` (200), not `/healthz` alone.
- The worker CPU quota (`[workers] cpus`) only works with the host drop-in `<unit>.service.d/cgroups.conf` (`docs/worker-cpu-quota.md`). The update does not install it: a new instance needs it added by hand.

