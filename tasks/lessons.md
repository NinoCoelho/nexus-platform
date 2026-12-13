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
- **O nexus do platform vive em `vendor/nexus` (worktree branch seams)** — o
  nexus local do owner (`../nexus`) fica na `main` e não é afetado. Se um worker
  travar/baixar modelos, confira `git -C vendor/nexus branch --show-current` (deve
  ser `feat/headless-seams`) — a branch tem os seams que o platform exige.
- **Tokens JWT expiram (15–30min)** — em teste manual, sempre faça login de novo
  depois de reiniciar o gateway; 401 em rota antiga é token velho, não quebra nova.
- **`uv sync` dentro de um diretório-membro do workspace PODA os pacotes dos outros
  membros.** O server declara `nexus-platform-worker` como dependência (o gateway
  spawniza o worker no mesmo venv) justamente pra isso. Full-sync sempre da raiz.
