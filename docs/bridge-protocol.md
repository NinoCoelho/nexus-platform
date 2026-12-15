# Protocolo do Bridge de Tools — Remote Tool Bridge

**Status:** contrato normativo v1 (`protocol_version = 1`). Definido **antes** de qualquer implementação da fase 2 (plano §12.2). Worker, relay e satélite não podem desviar daqui sem atualizar este documento e o `protocol_version`.

**DEVE / NÃO DEVE / PODE** seguem RFC 2119.

## 1. Propósito e escopo

O bridge é o mecanismo **único e direção-agnóstico** pelo qual o **worker** (servidor) executa tools cujo recurso vive na **máquina do usuário**: terminal, filesystem, browser/CDP, delegate (ver `tools-classification.md`). O worker nunca registra essas tools localmente — elas entram como *proxy stubs* que dispatcham pelo bridge (invariante nº 1: segurança por ausência física).

Partes:

- **worker** — origina `tool_call`.
- **gateway (relay hub)** — roteia frames entre workers e satélites; **não interpreta** args (transporte cego, exceto campos de roteamento/segurança definidos aqui).
- **satélite** (Tauri 2; futuramente hosts de infra) — executa a tool e responde.
- **extensão Chrome** (fase 4) — segundo host local para tools de browser/page; **mesmo protocolo**.

## 2. Topologia e transporte

- Satélite **só conecta para fora**: `wss://<servidor>/relay/ws` com `Authorization: Bearer <device token>` (tabela `devices`, revogável em 1 clique — invariante nº 10). Nenhuma porta de entrada na máquina do usuário. Em dev loopback, `ws://` é aceito.
- Reconexão: backoff exponencial com jitter (1s → 30s). Após `hello`, o gateway entrega `pending_dequeue` (ver `pending-ops.md`).
- Frames são JSON, um por mensagem. **Limite de frame: 8 MiB** (config do gateway); saída maior DEVE ser spillada (§6.4).
- Heartbeat: `ping` do satélite a cada 20s, `pong` em até 10s, 3 falhas ⇒ conexão morta. Operações longas **DEVEM** emitir `tool_progress` ao menos a cada 30s (é liveness da *operação*, não só do socket).

## 3. Versionamento — `protocol_version`

**TODA mensagem carrega `protocol_version` (inteiro, major-only).** Nada é processado sem ele.

- Corrente: `1`.
- Dentro de um major: só mudanças **aditivas** (campos opcionais, tipos de mensagem novos). Receptores **DEVEM** ignorar campo desconhecido e tratar tipo de mensagem desconhecido como no-op **com aviso logado** (incluindo o tipo e o `protocol_version` recebido).
- **Nunca degradação silenciosa:** se um frame exigir semântica que o receptor não conhece dentro do major atual, ele **DEVE** responder `error { code: "protocol_mismatch" }` e **NÃO DEVE** executar a operação afetada. Falhar alto > adivinhar. O satélite tem auto-update e **não pode quebrar silenciosamente** quando o servidor atualiza.
- Major novo = quebra. O `hello_ack` carrega `supported_protocol_versions: [...]`. Sem interseção ⇒ gateway marca o device `incompatible` no admin e todo `tool_call` falha com `protocol_mismatch` até o satélite atualizar. A regra é: **atualizar, nunca interpretar errado**.
- O gateway publica `min_app_version` e `supported_protocol_versions` num endpoint HTTP para o auto-update do satélite consultar.

## 4. Envelope e frames

Envelope comum a todo frame:

| campo | tipo | obrigatório |
|---|---|---|
| `protocol_version` | int | sim |
| `type` | string | sim |
| `msg_id` | uuid | sim (único por remetente) |
| `ts` | ISO-8601 UTC | sim |
| `in_reply_to` | uuid | em respostas |

Frames (`protocol_version = 1`):

| frame | direção | campos próprios |
|---|---|---|
| `hello` | satélite→gateway | `device_id`, `app_version`, `os`, `capabilities: []` |
| `hello_ack` | gateway→satélite | `supported_protocol_versions`, `min_app_version`, `pending_count`, `server_time` |
| `catalog` | gateway→satélite | `catalog_version`, `tools: [{name, schema, mutable, timeout_ms_default}]` — tools habilitadas para ESTE device (fonte de verdade: gateway) |
| `tool_call` | gateway→satélite | `call_id`, `tool`, `args`, `timeout_ms`, `mutable`, `ticket?` (§8) |
| `tool_progress` | satélite→gateway | `call_id`, `seq`, `chunk_b64?`, `output_ref?` |
| `tool_result` | satélite→gateway | `call_id`, `ok`, `result?`, `error?: {code, message, detail?}` |
| `cancel` | gateway→satélite | `call_id`, `reason` |
| `pending_dequeue` | gateway→satélite | `ops: [{op_id, call: <tool_call>, parked_at, requires_confirmation}]` |
| `pending_ack` | satélite→gateway | `op_id`, `decision: "executing" \| "rejected" \| "deferred"` |
| `ping` / `pong` | ambos | — |
| `error` | ambos | `code`, `message`, `in_reply_to?` — erro de protocolo, não de tool |

Exemplo de troca:

```json
{"protocol_version": 1, "type": "tool_call", "msg_id": "…", "ts": "…",
 "call_id": "9f1c…", "tool": "terminal", "mutable": true,
 "args": {"command": "cargo test", "cwd": "~/proj"},
 "timeout_ms": 600000}
```

```json
{"protocol_version": 1, "type": "tool_result", "msg_id": "…", "ts": "…",
 "in_reply_to": "…", "call_id": "9f1c…", "ok": true,
 "result": {"exit_code": 0, "stdout_ref": "vault://.tool-cache/delegate-….md"}}
```

## 5. Catálogo de tools

- O gateway é a **fonte de verdade** do catálogo: nome, schema JSON dos args, classificação de mutabilidade, timeout default — derivado de `tools-classification.md` + permissões do plano/usuário.
- Enviado no connect (`catalog`) e re-enviado quando `catalog_version` muda (comparado no reconnect).
- Satélite **NÃO DEVE** executar tool fora do catálogo recebido ⇒ `error { code: "unknown_tool" }`.

## 6. Ciclo de vida de um `tool_call`

### 6.1 Estados

`dispatched → running → (tool_progress…) → tool_result`, ou terminal por `cancelled` / `timeout` / `device_offline` (⇒ park, ver `pending-ops.md`).

### 6.2 Idempotência e retry

- `call_id` é único; o satélite **NÃO DEVE** executar o mesmo `call_id` duas vezes (dedupe por sessão de execução). Em reconnect, o gateway reenvia calls in-flight com o **mesmo** `call_id`.
- `tool_result` é entregue **uma única vez**. Se o socket caiu antes da entrega, o gateway re-solicita com o mesmo `call_id` e o satélite responde o resultado **cacheado** (ou `execution_failed` se não puder reconstruir) — **nunca re-executa**.

### 6.3 Timeout e cancelamento ponta a ponta

- `timeout_ms`: default 600000 (10 min), máximo 3600000. Estourou ⇒ satélite mata o processo e responde `tool_result { ok: false, error: { code: "timeout" } }`.
- **Stop na web UI ⇒ cancel ponta a ponta:** gateway envia `cancel` ⇒ satélite mata a árvore de processos ⇒ `tool_result { ok: false, code: "cancelled" }`. Cancel de op parkada remove da fila. O usuário nunca fica sem como matar uma operação local.

### 6.4 Saída longa (terminal/delegate)

- `tool_progress` com `chunk_b64` (≤ 256 KiB por chunk, `seq` monotônico) faz streaming parcial de saída.
- Saída total > 1 MiB ⇒ **spill**: satélite envia `output_ref`; o gateway grava no tool-cache do usuário e devolve o pointer `vault://…` ao loop (mesmo contrato de pointer do `agent_delegate` do nexus).
- O payload final do `tool_result` obedece ao mesmo limite de frame.

## 7. Mutabilidade — regra de confirmação local (normativa, sem zona cinzenta)

O catálogo marca cada tool como `mutable: true|false` (leitura/lista/screenshot = `false`; terminal/escrita/delegate = `true`).

```
requires_confirmation = mutable AND (enfileirada_com_satélite_offline OR parked_seconds > 120)
```

- Se `requires_confirmation`, o satélite **DEVE** mostrar confirmação local (quem aprova vê o comando exato) antes de executar, respondendo `pending_ack { decision: "executing" }`. Recusa ⇒ `pending_ack { decision: "rejected" }` ⇒ gateway encerra a op com `error { code: "rejected_by_device" }` e notifica o usuário.
- Justificativa: o estado da máquina pode ter mudado (notebook fechado 8h) — disparar ação mutável automaticamente no reconnect é arriscado. A regra é objetiva e **fixada aqui**; não existe versão "o cliente decide".
- Read-only: auto-dequeue no connect.

## 8. Credenciais de site — ticket single-use

**Não existe endpoint genérico de leitura de credencial para o token do satélite. Nunca.**

Fluxo:

1. Tool que precisa de login (ex.: `site_credential_fill { site, ticket: "<ref>" }`) chega no `tool_call` com placeholder de ticket.
2. O gateway emite um `credential_ticket`: amarrado ao **`tool_call_id` e ao domínio exato** da operação, `expires_at = now + 30s`, **single-use**.
3. O satélite troca o ticket: `POST /relay/credential/redeem` (Bearer device token) ⇒ `{ username, password }`.
4. Usa na página e **descarta**: nada persiste localmente (sem disco, sem log, sem telemetria).
5. Redeem repetido, ticket expirado ou domínio divergente ⇒ `403`, auditado.

Segredos chegam **somente** ao satélite executor, via ticket — nunca em prompt, transcrição, clientes web/iOS ou logs. Escopos `user`/`org` são resolvidos server-side; credenciais `org` nunca são expostas por listagem ao cliente (invariantes nº 2 e nº 12).

## 9. Pendências de satélite

Contrato completo em `pending-ops.md`. Resumo: tool local com satélite offline ⇒ park (maquinaria HITL da fase 0) na fila do stub de presença; `pending_dequeue` no connect; roteamento por `device_id`; expira ~24h com notificação.

## 10. Segurança

- Outbound-only (wss), device token revogável, TLS obrigatório fora de loopback.
- Satélite **stateless**: sem loop próprio, sem agenda, sem fila local — split-brain impossível por construção. Estado vivo no stub de presença do gateway (invariante nº 6).
- Ops de um device só chegam ao device dono (`device_id`).
- O relay do gateway não interpreta args de tool (transporte cego).

## 11. Códigos de erro

| code | significado | retentável pelo worker? |
|---|---|---|
| `protocol_mismatch` | major não suportado / semântica desconhecida no major atual | não — exige atualização |
| `upgrade_required` | `app_version` < `min_app_version` | não |
| `unknown_tool` | tool fora do catálogo do device | não |
| `device_offline` | device não conectado no dispatch | n/a — vira park (`pending-ops.md`) |
| `timeout` | `timeout_ms` estourou | decisão do loop |
| `cancelled` | cancel ponta a ponta | não |
| `rejected_by_device` | usuário recusou confirmação mutável local | não |
| `execution_failed` | a tool rodou e falhou | decisão do loop |
| `output_too_large` | violou limite sem spill possível | não |
| `credential_denied` | ticket inválido/expirado/domínio divergente | não |
| `internal` | erro não classificado | decisão do loop |

## 13. Dispositivo servidor (terminal no sandbox)

Exceção controlada à regra "terminal só no satélite": para planos com
`can_server_terminal`, **sem satélite conectado**, o gateway executa `terminal`
num contêiner por usuário (ver `docs/server-terminal.md`). O worker não muda: continua
chamando `POST /internal/bridge/dispatch`.

- Satélite conectado **sempre** vence. Sem a flag do plano, vale o comportamento
  normal (`device_offline` + fila de pendências).
- O gateway responde **409 `confirmation_required`** (`destination: "server"`,
  `command`, `cwd`, `options`, `device_name`). `options` é `["server","wait","cancel"]`
  se o usuário tem um computador pareado (offline) e `["server","cancel"]` caso
  contrário. O worker pergunta no chat e: *servidor* ⇒ reenvia com
  `confirmed: true`; *esperar* ⇒ reenvia com `on_offline: "park"` (comportamento
  normal: `device_offline` + fila); *cancelar* ⇒ não reenvia. `confirmed` e
  `on_offline` vão no **corpo** do dispatch (nunca em `args`).
- **Recusa no satélite nunca cai no servidor:** o roteamento só considera o
  sandbox quando NÃO há satélite conectado.
- O worker anota o destino de cada resultado (`executed_on`) e, se mudou em
  relação ao comando anterior da conversa, acrescenta `destination_changed`.
- `args.env` é ignorado no servidor (segredos não entram no sandbox); `cwd`
  fora de `/workspace` → 400 `cwd_outside_sandbox`.
- Resultado inclui `executed_on {kind: "server", sandbox: true, os, cwd, network}`, com `network` ∈ `"none" | "filtered" | "open"` (rede filtrada = só os domínios da lista do grupo).
- Erros: 503 `server_terminal_unavailable`, 429 `busy`, 400 `cwd_outside_sandbox`.

## 14. Jobs reanexáveis (contrato — satélite e dispositivo servidor)

Serviços de longa duração (dev server, watcher) não podem depender do socket do
turno nem da conexão do satélite. O contrato é o mesmo para o satélite e para o
sandbox do servidor (que já o implementa como a tool `terminal_job`):

- **Tool `terminal_job`** (`mutable: true` só no `start`), `args.action` ∈
  `start | list | logs | stop`.
  - `start {command, cwd?}` ⇒ `{job_id, state: "running", …}`; confirmação como no
    `terminal` (local no satélite, no chat no servidor).
  - `list` ⇒ `{jobs: [{job_id, state, exit_code, command, cwd, running_s}]}`;
    `state` ∈ `running | finished | stopped`.
  - `logs {job_id, since?, max_bytes?}` ⇒ `{output, next_since, state, exit_code}`;
    `since` é um **cursor em bytes** do log (idempotente: repetir devolve o mesmo
    trecho); `max_bytes` ≤ 64 KiB.
  - `stop {job_id}` ⇒ mata a árvore de processos; `state: "stopped"`.
- **`job_id` é estável** e pertence ao usuário: outro usuário recebe `job_not_found`
  (404) — nunca "proibido", para não revelar existência.
- **Destacado do turno:** o job sobrevive a `cancel`, a Stop na UI, a nova conversa
  e (no satélite) à queda e volta do WebSocket. O `cancel` do bridge (§6.3) cancela
  a chamada `terminal_job`, **não** o job.
- **Satélite, `hello`:** o frame `hello` PODE trazer `jobs: [{job_id, state,
  started_at}]` dos jobs ainda vivos nesse dispositivo; o gateway reconcilia com o
  que conhece (órfãos viram `list` do usuário) em vez de reexecutar. Um job que
  o gateway esperava e o `hello` não lista fica `state: "unknown"`.
- **Idempotência:** `start` repetido com a mesma `op_id` (reentrega da fila de
  pendências) devolve o `job_id` já criado em vez de iniciar outro.
- **Limites** (por plano): jobs simultâneos, duração máxima (`timeout` do wrapper),
  retenção do log. Estourar o limite de jobs ⇒ `busy` (429).
- **Segurança:** o comando do job vai por variável de ambiente do processo, nunca
  interpolado no shell do wrapper; o log é lido pelo próprio dispositivo/contêiner,
  não por quem hospeda o arquivo.

## 12. Evolução

- Nova tool: só catálogo + schema — sem mudança de protocolo.
- Campo opcional novo: minor dentro do major 1 (atualizar este doc, bump da versão de doc).
- Frame novo ou semântica nova em frame existente: minor se aditivo e seguramente ignorável; caso contrário, **major**.
- Bump de major exige: atualização deste doc + endpoint de versões + release do satélite alinhado (auto-update antes de habilitar no gateway).

## 15. Extensões aditivas implementadas pelo satélite Tauri (minor, ainda `protocol_version = 1`)

Todas ignoráveis por receptores antigos (§3). Detalhes em `docs/satellite.md`.

- `hello` PODE trazer `supported_protocol_versions: [...]` e `capabilities` com os nomes das tools que o app implementa.
- `hello_ack.min_app_version` é enviado; `app_version` do `hello` menor que ele ⇒ gateway envia `error { code: "upgrade_required" }`
  e o satélite se recusa a executar (estado "atualização necessária").
- `tool_progress` PODE trazer `heartbeat: true` (liveness da operação, sem chunk) e, no fechamento de uma saída > 1 MiB,
  `output_ref`, `total_bytes`, `streamed_bytes`. O gateway PODE ignorar os chunks; o `tool_result` sempre é autossuficiente.
- `credential_ticket { ticket, tool_call_id, domain, expires_at }` (gateway→satélite) segue o `tool_call` de login em site
  (§8); o `domain` é o host normalizado. Resgate: `POST /relay/credential/redeem { ticket, call_id, domain }`.
- Tools do satélite: `terminal`, `terminal_job`, `filesystem {action: read|write|list|stat, path, …}`, `agent_delegate`,
  `delegate_status`, `site_credentials`/`site_credential_fill`, `browser`. `page` pertence à extensão.
- HTTP: `GET /relay/version` (público) e `GET /relay/whoami` (Bearer do device; 401 ⇒ revogado) — §3, último item.

