# Nexus Platform

![Source Available](https://img.shields.io/badge/license-Source%20Available-blue) ![Free for Personal Use](https://img.shields.io/badge/Free%20for-Personal%20Use-green) ![Commercial License Available](https://img.shields.io/badge/Commercial%20License-Available-orange)

Produto corporativo multi-usuário sobre o motor `nexus`: **uma instância de servidor, N usuários**, cada um com seu vault, skills, sessões e credenciais — compartilhando infraestrutura (modelos/chaves, tools de servidor, skills globais). O loop agêntico roda no **servidor** (worker por usuário); tools que tocam a máquina do usuário **só existem no satélite local** (segurança por ausência física).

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

Subir/parar tudo (gateway **e** workers) com um comando — `scripts/nexus.sh`:

```bash
scripts/nexus.sh start      # gateway em segundo plano (log em ~/.nexus-platform/logs/gateway.log)
scripts/nexus.sh stop       # para o gateway e TODOS os workers, sem deixar órfão
scripts/nexus.sh restart    # stop + start
scripts/nexus.sh status     # gateway, workers e saúde
scripts/nexus.sh logs       # acompanha o log
# opções: --port N (padrão 18900) · --home DIR (padrão ~/.nexus-platform) · --wait SEGUNDOS
```

O `stop` só encerra processos cuja linha de comando contenha `nexus_platform_server` / `nexus_platform_worker`; se a porta pertencer a outro programa, recusa. Não mexe em contêineres Docker do terminal no servidor (`docker ps --filter label=nexus.terminal=1`).

O **código do nexus é propriedade do platform** (`core/src/nexus` — pivot §5.6 do plano): `core/` é membro do workspace distribuindo `nexus` (motor legado transitório) + `platform_core` (core novo, conformante). **O repo `nexus` externo é blueprint somente-leitura** — nada do platform depende dele. Para desenvolver contra um loom local, troque o source de `loom-framework` nos membros por `{ path = "../../loom" }`.

## Status

| Fase | Escopo | Status |
|---|---|---|
| 0 | Fix HITL park/resume (repo nexus) | ✅ `ccb51c2` (branch `fix/hitl-respond-chokepoint`) |
| 1 | Skeleton + auth/planos/supervisor/proxy LLM | 🚧 este skeleton |
| 2 | Bridge de tools + satélite Tauri | contrato em [`docs/bridge-protocol.md`](docs/bridge-protocol.md) (antes de código) |
| 3 | Skills + credenciais | contrato em [`docs/skills-lifecycle.md`](docs/skills-lifecycle.md) |
| 4 | Extensão remote + push + hosts de infra | — |
| 5 | KB global + Entra ID + SharePoint | — |

## Documentação

- **Contratos** (normativos, para quem altera o código): `docs/`.
- **Site e documentação do produto**: repositório privado `nexus-landpage`. Publica, no Vercel (EN/PT), só o material de venda (landing, casos de uso, topologias de implantação). A documentação completa (manual, administração, arquitetura, segurança, API, FAQ cético) fica no mesmo repo e **não é publicada**: sai só pelo build interno (`npm run build:full`), para ser servida dentro do nexus.
- [`docs/architecture.md`](docs/architecture.md) termina com a tabela *Estado de implementação × contrato*: onde o código ainda desvia do desenho.

## Contratos normativos (`docs/`)

1. [`docs/bridge-protocol.md`](docs/bridge-protocol.md) — protocolo worker↔satélite; **`protocol_version` em toda mensagem**
2. [`docs/tools-classification.md`](docs/tools-classification.md) — server-side vs satélite-only, por localidade de recurso
3. [`docs/pending-ops.md`](docs/pending-ops.md) — pendências de satélite (park/dequeue/confirmação mutável/roteamento por device)
4. [`docs/skills-lifecycle.md`](docs/skills-lifecycle.md) — private → org → permissionada
5. [`docs/architecture.md`](docs/architecture.md) — gateway/workers/UDS/quota + **os 12 invariantes** (não regredir)

## Licensing

Nexus is source-available. It is not open source software.

It is free for personal, educational, research, and evaluation use under the Nexus Community License.

Commercial deployment requires a separate Nexus Commercial License.

This includes production business use, paid consulting implementations, managed services, SaaS, OEM/embedding, and commercial redistribution.

See [LICENSE](LICENSE), [COMMERCIAL.md](COMMERCIAL.md), [NOTICE](NOTICE) and [THIRD_PARTY.md](THIRD_PARTY.md) for details. Contributions: [CONTRIBUTING.md](CONTRIBUTING.md) and [CLA.md](CLA.md). Security: [SECURITY.md](SECURITY.md).

**LEGAL REVIEW REQUIRED before public release.** The license documents are drafts (see [docs/legal/IP-RELEASE-CHECKLIST.md](docs/legal/IP-RELEASE-CHECKLIST.md)).

Copyright © 2026 Idemir Dias Coelho. All rights reserved.
