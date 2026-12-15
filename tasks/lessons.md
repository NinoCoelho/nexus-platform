# Lições (nexus-platform)

- **Consumidor mínimo de SSE DEVE filtrar por tipo de evento.** Concatenar qualquer
  frame que tenha `text` vaza o `thinking` (reasoning de GLM/DeepSeek) como resposta
  no chat. O nexus separa `delta` de `thinking` — a UI segue o contrato, não "qualquer
  campo com texto".
- **`| tail` em pipeline engole o exit code** — encadear commit/push depois de
  `pytest | tail` commita suíte vermelha. Usar `pytest ...; test ${PIPESTATUS[0]} -eq 0`
  ou rodar o gate em comando separado.
- **Chamada LLM de teste com max_tokens pequeno em modelo reasoning (GLM)** gasta
  tudo no `reasoning_content` e o `content` vem vazio — não é bug de transporte.
- **O nexus do platform vive em `core/src/nexus`** (motor legado transitório) — o
  repo `nexus` externo é blueprint. O `platform_core` é o core novo; o portão
  (`tests/test_conformance.py`) vale só pra ele. Se um worker travar/baixar
  modelos, confira a branch do REPO do platform (`main`) e o `uv sync` da raiz.
- **Tokens JWT expiram (15–30min)** — em teste manual, sempre faça login de novo
  depois de reiniciar o gateway; 401 em rota antiga é token velho, não quebra nova.
- **`uv sync` dentro de um diretório-membro do workspace PODA os pacotes dos outros
  membros.** O server declara `nexus-platform-worker` como dependência (o gateway
  spawniza o worker no mesmo venv) justamente pra isso. Full-sync sempre da raiz.
- **Agente em beco sem saída: parar após 2 falhas.** O `terminal` do agente roda em sandbox
  que não enxerga o vault; sondar portas de `host.docker.internal` não resolve. Zips do vault
  abrem com `vault_read` (`extract=true`). Sub-agentes não têm `terminal`/`ask_user`.
- **Edite `core/src/platform_core/`, nunca `core/src/nexus/`.** O worker/servidor só
  importam `platform_core`; `nexus` é o motor legado congelado. Uma feature feita no
  legado (zip no `vault_read`) não teve efeito algum. Ver `CLAUDE.md` da raiz.
