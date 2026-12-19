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

## Truncamento `[length]` com tool call cortada (2026-12-15)
- `auto_continue_max` só retoma texto; tool call cortada no meio do JSON ou turno sem texto caía direto no banner (`auto_continue=0` no log). Ex.: salvar skill grande num único `skill_manage`.
- Fix: `_maybe_split_retry` (`[agent].length_retry_max`) descarta a call parcial e pede para refazer em partes; prompt orienta `create` enxuto + `patch`.
- Ao ver `turn ended truncated` no log, olhe `auto_continue=` e `reply_len=` primeiro. `DEFAULT_MAX_OUTPUT_TOKENS` (8192) fica de propósito: subir arrisca 400 em APIs estritas.

## Licenciamento: nexus-platform é source-available, NÃO open source (atualizado 2026-12-18)
- A **nexus-platform** é source-available (Nexus Community License; gratuita para uso pessoal, educacional, pesquisa e avaliação; uso comercial exige Licença Comercial). Repo público: github.com/NinoCoelho/nexus-platform. O repo legado **nexus** está sob BSL 1.1, também não é OSI open source.
- Em material público nunca dizer "open source" (só como negação explícita). Linkar o repo da platform é permitido; resumir os termos e remeter ao `LICENSE`, sem prazos/números (o LICENSE ainda é rascunho em revisão jurídica). "Self-hosted" ≠ open source.
- Antes de publicar texto sobre a plataforma, rode grep por `open.?source|github|license`.

## Workflows: definição vive no vault (2026-12-17)
- Correção do usuário: o YAML de workflow fica no **vault**, como kanban/calendário/skills. SQLite guarda só estado de execução (`workflow_runs`, `workflow_stage_events`) e índices derivados reconstruíveis.
- Regra geral: conteúdo editável por humano/agente → vault; estado de runtime → SQLite. Não criar store paralelo para definições.
- O `core/CLAUDE.md` (legado) registra que um engine de workflows foi removido de propósito (triplicava heartbeat + calendário). Ao reintroduzir, não duplicar scheduler: cron deve delegar a heartbeats e o executor não pode ter loop próprio de agendamento.

## Validador não pode aceitar tipo sem handler (2026-12-17)
- `subflow` passava na validação mas não tinha handler (falhava só em runtime); triggers `calendar`/`channel` tiveram o mesmo risco.
- Regra: ao adicionar um tipo de stage/trigger ao validador, adicionar o handler e um teste de execução no mesmo commit; o que não tem handler deve ser rejeitado com "ainda não disponível".
- O `core/CLAUDE.md` deixou de dizer que workflows não devem ser reintroduzidos: só o motor legado segue removido; o do `platform_core` é decisão do dono.

## Árvore compartilhada: outra sessão troca de branch no meio do trabalho (2026-12-17)
- Sintoma: commits da Fase 2 caíram na `main` e os da Fases 0/1 ficaram só na `feat/workflows`; as rotas novas "sumiram" do working tree (a tree era da `main`).
- Causa: outra sessão do Claude fez `git checkout main` no mesmo diretório entre dois commits meus. Também já tinha acontecido um `merge`/`stash` alheio revertendo edições não commitadas.
- Regras: (1) rode `git branch --show-current` e `git log --oneline -3` imediatamente antes de CADA commit; (2) após commitar, confira que o commit está na branch esperada; (3) se o HEAD mudou, NÃO troque de branch (a outra sessão depende dela): traga os commits com `git diff X^ X | git apply --cached` + `git commit -C X` e depois `git apply` no working tree, que não toca nos arquivos dos outros; (4) commite cedo e em pedaços pequenos; (5) em testes com servidor local, nunca use a porta do gateway real (18900): use portas próprias e confira com `lsof` quem está escutando.

## Bot Ops dando voltas: causa raiz estava na fonte, não na persona (2026-12-17)
- Sintoma: Ops (GLM flash) usou 18 tool calls para "update the server + oracle satellites" (esperado 4–7); refinar a persona 2x não resolveu.
- Causas: (1) o Master escreve persona sem contrato com as tools da plataforma (hábitos genéricos: ssh/tailscale, "check first", "declare target", vault); (2) `list_devices` era citada pelo prompt global mas ficava escondida atrás de `tool_search`; (3) `tool_search(query=)` ignorava tools já advertised, o que lia como "não existe"; (4) o repeat_guard só pegava chamadas idênticas.
- Regras: (a) toda tool que o prompt global manda chamar precisa estar no core set (modelos flash não convertem schema-em-texto em chamada); (b) persona gerada por agente segue a skill `bot-builder` e descreve o papel, não caminhos de acesso que a plataforma já resolve; (c) corrija na fonte do problema, não reescreva a saída do Master à mão; (d) busca de tools deve responder "já disponível" em todos os caminhos (`names=` e `query=`).

## Controle do desktop: o "funcionou" enganou quatro vezes (2026-12-18)
- Sintomas e causas: (1) o bot repetia `terminal` e dizia ter a tool: stubs registrados pelo worker depois de `build_tool_registry` eram filtrados do core set (`_CORE` calculado cedo); (2) o gate recusava todos os modelos: a verdade de "vision" na plataforma é a flag `models.vision` do gateway, não o catálogo do core; (3) o banner não saía ao Parar: o `on_window_event` global impedia o fechamento de QUALQUER janela; (4) a aprovação não aparecia: com `confirm_live_mutable` desligado o fluxo de confirmação nem dispara.
- Regras: (a) tool que o host registra tarde entra em `_HOST_LATE_CORE` (com teste que falha sem isso); (b) capacidade de modelo na plataforma vem do gateway (`NEXUS_LLM_VISION_MODELS`), nunca do catálogo local; (c) handler de janela do Tauri vale para todas: escope por label; (d) "estrito" não quer dizer "sempre pergunta": leia o código que decide; (e) um teste ponta a ponta só vale depois de conferir no audit log QUAL tool rodou (um "sucesso" via osascript não testou nada); (f) teste ao vivo que captura a tela escreve a imagem em /tmp: apague logo.
