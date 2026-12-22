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

## Admin Connections (MCP + REST APIs)

- Gateway: `server/src/nexus_platform_server/connections.py` (pure: validation, secret split/merge, overlay), `routes_connections.py` (`/admin/connections`, `/api/connections`), tables `connections`/`connection_access` in `db.py`, delivery in `supervisor.py` (`_reconcile_connections`, `PUT /internal/connections`) and `spawn_env.py` (`NEXUS_PLATFORM_CONNECTIONS`), personal-MCP guard in `proxy.py` (`can_personal_mcp`).
- Worker/core: `core/src/platform_core/connections/overlay.py` (memory-only managed set, merged in `mcp_lifecycle.build_mcp_manager`), `connections/openapi_adapter.py` (REST → `McpToolHandler`s hosted by `NexusMcpManager`), worker route `worker/src/nexus_platform_worker/live_connections.py`.
- Never persist the overlay into `config.toml`; secrets are write-only; mutating REST ops are off by default and ask the human (`confirm_mutating`).
- Web: `web/src/components/admin/ConnectionsSection.tsx`; Settings > MCP shows managed servers read-only.
- Tests: `core/tests/test_connections_*.py`, `server/tests/test_connections.py`.

## Offboarding and handover

- Gateway: `server/src/nexus_platform_server/offboarding.py` (state machine, path policy, read-only `SourceWorker`, import), `routes_offboarding.py` (`/admin/offboarding/*` master only; `/api/handover/*` for recipients, registered before the `/api` catch-all proxy in `app.py`), tables `handover_grants` and `offboard_audit` (append-only triggers) in `db.py`, `allow_offboarded` in `supervisor.py`, status checks in `auth.py`, `llm_proxy.py`, `routes_identity.py`, `spawn_env.py` (`NEXUS_PLATFORM_NO_SCHEDULERS`).
- Web: `web/src/screens/Handover.tsx`, `web/src/components/handover/`, `web/src/components/admin/{OffboardingSection,OffboardDialog}.tsx`, `web/src/styles/handover.css`.
- States `active -> disabled -> offboarded -> deleted`; offboard needs a disabled non-master account plus a reason and is one-way; delete needs the typed e-mail. Delete audit: `user_delete_started` before, `user_delete` only after home and DB rows are gone, `user_delete_failed` on error (account kept, re-deletable). `_system/` and `Calendars/` are hidden from handover like credentials. Details, API and limits: `docs/offboarding.md`.
- Rules: the source is read ONLY through its own worker via the GET allowlist (`READ_ROUTES`), never from disk; `ensure(..., allow_offboarded=True)` is used ONLY by `offboarding.py`; recipients get a uniform 404 without an active grant; imports go through the recipient's worker into `handover/<name>-<date>/`, never overwrite, and credentials/hidden/symlinks are never listed; chat history only with `include_history`, redacted. No cross-user agent read tool.
- Traps: do not call it tamper-proof or encrypted (the audit and files are plain on the host); redaction covers known secrets, not personal data; `/api/handover/*` placed after the proxy would be shadowed; new code that wakes workers (hooks, schedulers, keep-alive) must treat `offboarded` as not active.
- Tests: `cd server && uv run pytest tests/test_offboarding.py tests/test_offboarding_handover.py -q`; web: `npm run test:handover`.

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

