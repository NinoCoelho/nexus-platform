# Classificador de complexidade (NAIE) — spawn-router

O gateway classifica a complexidade do turno (`simple`/`medium`/`complex`/`advanced`)
para a política de roteamento. O padrão é o **heurístico** (`policies.classify_turn`).
Opcionalmente, o `spawn_router` (modelo ONNX público) decide a complexidade; o
**domínio continua vindo do heurístico** e o nível `advanced` só existe no heurístico.

## Ativação

```toml
# ~/.nexus-platform/platform.toml
[routing.classifier]
implementation = "spawn_router"
# auto_download = true      # padrão; false = só usa/verifica o que já está em disco
# download_base = ""        # espelho interno (substitui a Hugging Face)
# shadow_compare = false    # (só impl. "onnx" genérica; ver "Modo sombra")
# timeout_ms = 500
# spm_path / temperature_path / model_path  # opcionais: artefatos próprios do operador
```

`implementation` desconhecida volta ao heurístico. Sem a chave, nada muda.

## Escolher pelo painel Admin

Admin → Roteamento → "Classificador de complexidade" escolhe entre `heuristic`,
`spawn_router` e `onnx` (modelo próprio: caminho absoluto de um `.onnx` existente,
tokenizer opcional, nomes das entradas, `timeout_ms`). A API é
`PUT /admin/routing/classifier` (master) e `DELETE` para voltar ao TOML.

- **Precedência:** painel (`global_settings["routing_classifier"]`) > `[routing.classifier]`
  do TOML > heurístico. O TOML nunca é reescrito; `/admin/routing/status` informa
  `classifier.source` (`panel`|`toml`) e o `override` ativo.
- **Sem restart, vários processos:** cada processo relê o override do banco a cada ~5 s
  (o que recebeu o PUT, na hora). Trocar a implementação muda a `classifier_version` e,
  por isso, descarta a afinidade de sessão guardada (esperado).
- **Fallback determinístico:** o heurístico serve sempre que o modelo falha, estoura o
  `timeout_ms`, está com o circuito aberto ou ainda baixando. O status mostra
  `fallback_active` e `fallback_reason`. Config inutilizável é rejeitada com 422 e nada é gravado.
- **Afinidade:** `/admin/routing/summary` traz `by_affinity_reason` (`tool_loop` = chamadas
  dentro do loop de ferramentas, sempre reaproveitam o modelo; `same_or_lower_tier` = mensagem
  nova que não subiu de nível). Explica por que a maioria das decisões é `affinity`.

## Download automático

Ao subir, o gateway dispara uma thread daemon que verifica/baixa o modelo para
`<NEXUS_PLATFORM_HOME>/models/spawn-router/` (padrão `~/.nexus-platform/models/spawn-router/`).
Enquanto não estiver pronto (baixando, offline, hash inválido, `sentencepiece` ausente)
o classificador é o heurístico, sem contar falha nem abrir o circuito.

- Origem: `https://huggingface.co/afterbuild/spawn-router/resolve/<REVISION>/<arquivo>`,
  revisão fixada `b9c1500ba44fef0218d01f56a5c23c6b0c04c7d2`.
- Só 7 arquivos, cada um com **SHA-256 e tamanho fixados no código**
  (`server/src/nexus_platform_server/model_fetch.py`, `PINNED_FILES`): o `.int8.onnx`,
  `spm.model`, `model_config.json`, `temperature_scaling.json`, `LICENSE`, `NOTICE`,
  `onnx_metadata.json`. Nunca `model.pt` (pickle) nem o fp32. Os arquivos são tratados como
  dados não confiáveis: nada é executado, sem pickle/torch.
- Escrita atômica (`.part` -> rename), teto de tamanho = tamanho fixado, timeout, retry com
  backoff, hash/tamanho divergente = descartado. Redirecionamento só para
  `huggingface.co`/`hf.co` (e subdomínios de CDN) via HTTPS; com espelho, só o host do espelho.
- Nenhum dado do usuário no request (um GET de arquivos públicos, sem cabeçalhos de credencial).
- Arquivo já presente: reaproveitado se tamanho e hash baterem.
- Estado (`idle|downloading|ready|error` + motivo) em `GET /admin/routing/status`
  (`classifier.download`) e na aba Roteamento do Admin.
- `auto_download = false`: o gateway só verifica o que existe; ausente = erro + heurístico.

### Pré-carga de build / deploy

```
uv run python -m nexus_platform_server.model_fetch [--dir DIR] [--base URL_ESPELHO]
```

Baixa/verifica o modelo com o mesmo código do download automático; sai com 0 (verificado)
ou 1 (mensagem em stderr). Use no build da imagem/pacote para já sair com o modelo
(`NEXUS_PLATFORM_HOME` define o destino padrão). O modelo não é commitado no repositório.

### Atualizar a revisão

1. Escolha o commit novo em `huggingface.co/afterbuild/spawn-router` e baixe os arquivos
   (em diretório isolado); revise `README.md`/licença/procedência.
2. Atualize `REVISION` e, em `PINNED_FILES`, o SHA-256 (`shasum -a 256`) e o tamanho de cada arquivo.
3. Reconfira o contrato de entradas/saídas do ONNX (7 entradas, `complexity_logits`) e rode
   `scripts/classifier_benchmark.py --impl spawn_router` e `pytest -m integration tests/test_spawn_router.py`.
4. A `version` do classificador (`spawn-router-<8 hex do SHA do .onnx>`) muda sozinha e invalida a afinidade de sessão.

## Inferência

Texto = `"Current: " + último texto selecionado`; SentencePiece (`spm.model`), truncado a 254 pieces,
`[CLS]=1` + pieces + `[SEP]=2` (máx. 256). Entradas constantes de "sem histórico":
`previous_action_id=0`, `previous_outcome_id=4`, `log_recency_seconds=0.0`, `has_interaction=0`,
`has_recency=0`. Saída: `complexity_logits ÷ 0.891251` (temperature_scaling) -> softmax -> argmax;
`easy->simple`, `medium->medium`, `hard->complex`. As demais cabeças e as sub-regressões
(`reasoning_depth` etc.) são ignoradas. Timeout de 500 ms, cache, circuito de 5 falhas/60 s
e queda para o heurístico em qualquer falha, como no classificador ONNX genérico.

## Licença e procedência

Pesos sob **Apache-2.0** (`LICENSE`/`NOTICE` baixados junto). O README do modelo ressalva a
procedência dos dados de treino: prompts sintéticos (Claude), paráfrases de enunciados do
SWE-bench (texto dos issues pertence aos autores; o dataset não tem tag de licença), prompts
iniciais de datasets públicos de traces de agentes (`license: other` ou sem licença; texto não
redistribuído) e traces locais do autor. O modelo é um classificador não generativo (só logits).
Faça a sua diligência de conformidade antes de adotar em produção.

## Ressalvas e limitações

- **Treino para tarefas de agente de código, em inglês.** Prompts de conversa geral, PT-BR,
  perguntas factuais e pedidos de ferramenta ficam fora da distribuição.
- **Calibração:** ECE ≈ 0,37 em confiança 0,8 (o README do modelo indica teto de ~75–80% por
  cabeça, e `medium` é a banda mais fraca). Trate a saída como sinal, não como probabilidade.
- Só decide complexidade em 3 níveis; `advanced` e o domínio vêm do heurístico.
- Sem histórico: as entradas de interação/recência são constantes.
- No benchmark de fumaça de 33 casos (não é o dataset completo de ~900), o modelo ficou **abaixo**
  do heurístico — ver "Medição" abaixo.
- **Recomendado: modo sombra antes de adotar** — compare as decisões reais com o heurístico
  (`routing_decisions`) e só então mude o serviço.

## Medição (33 casos, `tests/data/classifier_sample.jsonl`, CPU local)

| classificador | exato | ±1 nível | p50 | p95 |
|---|---|---|---|---|
| heurístico | 69,7% | 100% | 0,01 ms | 0,03 ms |
| spawn_router | 39,4% | 78,8% | 6,97 ms | 10,49 ms |

O spawn_router quase nunca prevê `complex` (0 de 11 casos `complex` acertados; 7 dos 13
casos `complex`/`advanced` saíram como `simple`), reprovando o gate de under-routing (53,8% vs. alvo 2%). Reproduza com
`uv run python scripts/classifier_benchmark.py --dataset tests/data/classifier_sample.jsonl --impl spawn_router`.

## Janela de avaliação, decisão do `auto` e comparação (atualização)

**Uma janela só.** Todo classificador (heurística e modelo) julga o mesmo trecho,
definido em `ContextAnalyzer.select_text` (`classifier.py`):

- a **fala corrente** do usuário sempre entra;
- o **contexto** (a fala anterior do usuário + uma linha-resumo da resposta anterior)
  só entra quando a fala é uma **continuação**: começa com um gatilho ("sim", "continue",
  "e se…", "y si…", "and also…", PT/EN/ES) ou é **muito curta** (< 12 caracteres). Um pedido
  completo, ou um cumprimento ("olá"), é julgado sozinho: histórico pesado não o contamina;
- nunca entram o prompt de sistema nem resultados de ferramenta, e o pedido atual tem
  prioridade sobre o contexto (até 2000 caracteres para o modelo; a heurística vê até 20 000
  porque o tamanho do pedido é um sinal).

Como a heurística deixou de ver a conversa inteira, os sinais "8 ou mais mensagens" e
"resultados de ferramenta" não disparam mais (versão **`heuristic-2`**; a versão invalida a
afinidade de sessão). A afinidade (nunca descer de tier na conversa) cobre a continuidade.

**Quem decide o `auto`.** Com o roteador do admin ativo (modelo padrão × modelo complexo), a
pergunta "este turno é complexo?" agora é respondida pelo **classificador configurado**
(tier `complex` ou `advanced`), não mais por regras fixas de palavras. Com a heurística o
resultado só se amplia em relação às regras antigas; com `implementation = "spawn_router"`, o
modelo passa a decidir de verdade. Os dois modelos continuam sendo os do admin.

**Comparação visível.** Quando o classificador em uso não é a heurística, o gateway também
calcula, no mesmo turno, o que a heurística diria e grava em `routing_decisions`
(`classifier_shadow_tier`). Em Admin → Roteamento aparecem o painel "Classificador ×
heurística" (concordância) e, no detalhe de cada decisão, a linha "Classificador" com a
divergência marcada.

## Resultado do teste multilíngue (60 frases: 20 PT, 20 EN, 20 ES)

Rótulos de julgamento do autor (critério em `server/scripts/classifier_lang_set.jsonl`), não
verdade de campo; n=20 por idioma só dá indicação. Medido antes da mudança da janela, com o
modelo real e sem rede:

| classificador | idioma | exato | ±1 | under-routing |
|---|---|---|---|---|
| heurística | pt / en / es | 55% / 45% / 35% | 95% / 90% / 70% | 12,5% / 25% / 75% |
| spawn-router | pt / en / es | 25% / 30% / 25% | 85% / 90% / 75% | 37,5% / 25% / 62,5% |

O modelo acerta as frases simples, mas quase nunca prevê "complexo" e nunca "avançado"; a
heurística falha mais em espanhol (as palavras-gatilho são PT/EN). Reproduza com
`uv run python scripts/classifier_benchmark.py --dataset tests/data/classifier_sample.jsonl --impl spawn_router`.
