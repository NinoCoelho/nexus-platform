# server — gateway/control plane (FastAPI)

Auth (login argon2 + JWT curto revogável), convites, planos/quota, registry de models/keys (**único dono de chaves**), skills globais, credenciais user/org, tools de servidor, API do backoffice, relay hub (wss), supervisor de workers e proxy LLM.

Contratos: [`../docs/`](../docs/README.md) — em particular [`../docs/architecture.md`](../docs/architecture.md) para lifecycle/UDS/quota.

## Rodar (skeleton)

Na **raiz** do repo (workspace uv único — server e worker compartilham o `.venv`):

```bash
uv sync
uv run uvicorn nexus_platform_server.app:create_app --factory --port 18990
```

Health check: `curl -s localhost:18990/healthz`.

O worker (spawnado pelo supervisor na fase 1) roda no **mesmo venv** do gateway — `worker/` é um wrapper fino, não um segundo ambiente.

## Critério de saída da fase 1

Smoke test automatizado com **2 usuários concorrentes**: isolamento de vault/sessões/skills, metering por usuário no proxy LLM, bloqueio limpo ao estourar quota (`402 quota_exceeded`, nunca `429`).
