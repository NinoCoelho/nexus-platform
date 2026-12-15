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
