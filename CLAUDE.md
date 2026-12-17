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
