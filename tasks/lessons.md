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
