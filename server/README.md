# server — gateway/control plane (FastAPI)

Auth (argon2 login + short revocable JWT), invites, plans/quota, model/key registry (**sole owner of keys**), global skills, user/org credentials, server tools, backoffice API, relay hub (wss), worker supervisor and LLM proxy.

Contracts: [`../docs/`](../docs/README.md) — in particular [`../docs/architecture.md`](../docs/architecture.md) for lifecycle/UDS/quota.

## Run (skeleton)

From the repo **root** (single uv workspace — server and worker share the `.venv`):

```bash
uv sync
uv run uvicorn nexus_platform_server.app:create_app --factory --port 18900
```

Health check: `curl -s localhost:18900/healthz`.

The worker (spawned by the supervisor in phase 1) runs in the gateway's **same venv** — `worker/` is a thin wrapper, not a second environment.

## Phase 1 exit criteria

Automated smoke test with **2 concurrent users**: vault/session/skills isolation, per-user metering in the LLM proxy, clean block when quota is exceeded (`402 quota_exceeded`, never `429`).

## `[workers]` in `platform.toml`

| key | default | effect |
|---|---|---|
| `idle_secs` | 1800 | shuts down a worker with no requests for this long |
| `cap` | 16 | cap on simultaneous workers (LRU) |
| `keep_alive_published_dashboards` | `true` | spares from idle shutdown the worker whose owner has a published dashboard (it is the one that rebuilds the TV snapshot: vault, workflow metrics). Reads on `/dashboards-pub` do not count as activity. The `cap` still applies: if exceeded, the worker is shut down and the gateway logs a warning. Unpublishing returns the worker to the normal rule. `false` = old behavior |
| `cpus` | 4 | CPU quota of each worker, in cores (0 = none). Needs cgroup v2 and a delegated systemd unit, see `docs/worker-cpu-quota.md` |
