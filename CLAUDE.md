# CLAUDE.md (nexus-platform)

## ⚠️ Onde editar o motor do agente: SEMPRE `core/src/platform_core/`

O worker e o servidor importam **somente** `platform_core` (`platform_core.agent`,
`platform_core.main`, `platform_core.tools`, …). A árvore `core/src/nexus/` é o
**motor legado congelado**: fica no repo só como referência/transição
(README §"código do nexus") e **nenhum processo do platform a carrega**.

- Mudou ferramenta, prompt, loop, vault, skills runtime? → `core/src/platform_core/…`.
  Ex.: `tools/vault_tool.py`, `agent/prompt_builder.py`, `agent/loop/helpers.py`.
- **Não edite `core/src/nexus/`**, salvo pedido explícito do usuário. Edição lá
  não tem efeito em runtime (já aconteceu: `vault_read` com zip foi feito no
  lugar errado e o agente continuou sem a feature — commit 3f1b2f9 vs 3ed2975).
- Antes de editar um arquivo, confirme que o caminho tem `platform_core` e rode
  `grep -rn "<símbolo>" core/src/platform_core`. Se só achar em `nexus/`, pare e pergunte.
- Testes do core novo: `core/tests/` (`uv run pytest` da raiz). `core/tests_nexus/`
  cobre o legado e **não** valida o que roda em produção.
- O `core/CLAUDE.md` descreve a arquitetura herdada (caminhos `agent/src/nexus/…`,
  `~/.nexus/`). Use-o para entender conceitos, mas mapeie os caminhos para
  `core/src/platform_core/…` e o estado para `~/.nexus-platform/`.
- Skills bundled (`core/skills/`) são compartilhadas; essas sim valem para o platform.

## Workflows

- Motor: `core/src/platform_core/workflows/` (model, executor, service, store, triggers, expr, mcp_tools); tool do agente `tools/workflow_tool.py`; skill `core/skills/workflow-builder/`; rotas `core/src/platform_core/server/routes/workflows.py`.
- Web: `web/src/screens/Workflows.tsx`, `web/src/components/workflows/`, `web/src/styles/workflows.css`.
- Definição no vault (`workflows/<id>.yaml`), estado em SQLite, liberado por grupo com `can_workflows`. Detalhes e regras: seção "Workflows" do `core/CLAUDE.md`.
- Satélite: `docs/satellite-hooks.md` e `docs/satellite-sensors.md`.
- Testes: `cd core && uv run pytest tests -q` (`test_workflows_*.py`); web: `npm run test:canvas`.

## Dashboards publicáveis

- Core: `core/src/platform_core/dashboards/` (model, service, widgets, sql_sandbox, snapshot, publisher, gateway_sink, approvals, app_import); tool do agente `tools/dashboard_publish_tool.py`; skill `core/skills/dashboard-builder/`; rotas `core/src/platform_core/server/routes/dashboards.py`; ligação em `server/dashboard_wiring.py`.
- Gateway: `server/src/nexus_platform_server/routes_dashboards.py` (`/dashboards-pub/*`, `/d/{slug}`), `routes_directory.py` (`/directory/*`), `branding.py`, tabela `published_dashboards` em `db.py`, keep-alive em `supervisor.py`.
- Web: `web/src/screens/Dashboards.tsx`, `web/src/components/dashboards/`.
- Definição no vault (`dashboards/<id>.yaml`), snapshot no gateway, liberado por grupo com `can_dashboards`. Regras: seção "Dashboards publicáveis" do `core/CLAUDE.md`.
- Testes: `cd core && uv run pytest tests -q` (`test_dashboards_*.py`, `test_dashboard_publish_tool.py`); gateway: `server/tests/test_dashboards_pub.py`, `test_branding.py`, `test_directory.py`, `test_worker_keepalive_dashboards.py`; web: `npm run test:dashboards`.

## Release do satélite (obrigatório a cada versão)

1. Bump em `satellite/src-tauri/{Cargo.toml,Cargo.lock,tauri.conf.json}`, commit, tag `satellite-vX.Y.Z`, push (o CI `satellite-linux` publica o release com os binários Linux).
2. Rode `satellite/scripts/publish.sh X.Y.Z`: compila/anexa o DMG do Mac e copia tudo para `~/.nexus-platform/satellite-dist/`. O gateway só serve o que está lá — esquecer este passo faz o one-liner Linux e o card do Mac entregarem a versão antiga.
3. Confirme `curl localhost:18900/relay/version` → `latest_app_version` = X.Y.Z.
