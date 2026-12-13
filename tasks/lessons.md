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
- **O checkout do sibling (`../nexus`) É o código que o platform roda** (source
  editable). Se o repo nexus for trocado de branch (ex.: volta pro `main`), os seams
  da platform somem SILONTAMENTAMENTE (gates de boot, fix de UDS, seed filter) e os
  workers voltam a travar/baixar modelos. Antes de diagnosticar worker estranho:
  `git -C ../nexus branch --show-current` deve ser `feat/headless-seams` até merge.
- **Tokens JWT expiram (15–30min)** — em teste manual, sempre faça login de novo
  depois de reiniciar o gateway; 401 em rota antiga é token velho, não quebra nova.
