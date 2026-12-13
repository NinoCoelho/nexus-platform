# Nexus Platform

Produto corporativo multi-usuário sobre o [nexus](../nexus): **uma instância de servidor, N usuários**, cada um com seu vault, skills, sessões e credenciais — compartilhando infraestrutura (modelos/chaves, tools de servidor, skills globais). O loop agêntico roda no **servidor** (worker por usuário); tools que tocam a máquina do usuário **só existem no satélite local** (segurança por ausência física).

Cenário corporativo (não multi-tenant): isolamento por permissão/namespace, sem criptografia por usuário. Plano completo: `~/.opencode/plan/nexus-multiuser-platform-plan.md`.

## Layout

```
nexus-platform/
  server/    gateway/control plane (FastAPI, uv): auth, planos/quota, supervisor de
             workers, relay hub (wss), proxy LLM com injeção de chave + metering
  worker/    wrapper fino: importa o loop do nexus com HOME=<home do usuário>
  web/       site do chat (app.empresa.com)
  admin/     backoffice (admin.empresa.com): contas, planos, skills org, uso, revogação
  satellite/ app Tauri 2 — tool host local stateless (terminal, files, CDP, delegate)
  docs/      contratos normativos (ler ANTES de codar qualquer fase)
```

O `nexus` entra como dependência via checkout sibling (padrão loom→nexus). **Sem branch, sem fork** do nexus: seams entram no repo nexus como features que também beneficiam o produto local (invariante nº 7).

## Setup de desenvolvimento

```
/Volumes/Projetos/
  loom/             (dependência do nexus — opcional; default vem do GitHub)
  nexus/            (necessário — source sibling do platform)
  nexus-platform/   ← este repo
```

```bash
uv sync                       # raiz: workspace único (server + worker num .venv)
uv run uvicorn nexus_platform_server.app:create_app --factory --port 18900
uv run python -m nexus_platform_worker
cd web && npm install && npm run dev   # UI em http://localhost:1900 (proxy p/ gateway :18900)
```

O nexus entra como dependência via **checkout dedicado** (git worktree em `vendor/nexus`, branch `feat/headless-seams`) — o nexus local do owner (`../nexus`, branch `main`) **não é afetado**. Setup do vendor:

```bash
git -C <repo-nexus> worktree add vendor/nexus feat/headless-seams
```

Em host novo sem o vendor: aponte `[tool.uv.sources]` pra um source git do repo nexus (branch com os seams). O source é **editable** — mudanças no vendor valem sem re-sync. Para desenvolver contra um loom local, troque o source de `loom-framework` nos membros por `{ path = "../../loom" }`.

## Status

| Fase | Escopo | Status |
|---|---|---|
| 0 | Fix HITL park/resume (repo nexus) | ✅ `ccb51c2` (branch `fix/hitl-respond-chokepoint`) |
| 1 | Skeleton + auth/planos/supervisor/proxy LLM | 🚧 este skeleton |
| 2 | Bridge de tools + satélite Tauri | contrato em `docs/bridge-protocol.md` (antes de código) |
| 3 | Skills + credenciais | contrato em `docs/skills-lifecycle.md` |
| 4 | Extensão remote + push + hosts de infra | — |
| 5 | KB global + Entra ID + SharePoint | — |

## Contratos normativos (`docs/`)

1. `docs/bridge-protocol.md` — protocolo worker↔satélite; **`protocol_version` em toda mensagem**
2. `docs/tools-classification.md` — server-side vs satélite-only, por localidade de recurso
3. `docs/pending-ops.md` — pendências de satélite (park/dequeue/confirmação mutável/roteamento por device)
4. `docs/skills-lifecycle.md` — private → org → permissionada
5. `docs/architecture.md` — gateway/workers/UDS/quota + **os 12 invariantes** (não regredir)
