# Brief de execução — Fase 2 (repo `nexus-platform`)

Auto-contido para o agente implementador. Contratos que mandam aqui: [`bridge-protocol.md`](bridge-protocol.md) (**`protocol_version` em toda mensagem**), [`tools-classification.md`](tools-classification.md), [`pending-ops.md`](pending-ops.md). Plano: `~/.opencode/plan/nexus-multiuser-platform-plan.md` §6.

**DEVE / NÃO DEVE / PODE** seguem RFC 2119.

## Objetivo

O agente do worker ganha "mãos na máquina do usuário": tools locais (`terminal`, `browser`, `page`, `site_credential_fill`, `agent_delegate`/`delegate_status`, `acp_call`) passam a existir no worker como **proxy stubs** que dispatcham pelo bridge até o satélite conectado — segurança continua por ausência física no servidor (a execução é SEMPRE no satélite).

## Slices

### 2a — Bridge server core (este slice)

- **Device tokens**: `POST /admin/devices` (master) `{name, kind}` ⇒ `{device_id, token}` — token exibido **uma única vez** (hash no DB); `GET`/`DELETE /admin/devices/{id}` já existem (revogação 1 clique, invariante nº 10). Satélite conecta com esse token.
- **Relay hub** no gateway: WS `GET /relay/ws?token=<device token>` (header `Authorization` também aceito).
  - Handshake: satélite envia `hello {device_id, app_version, os, capabilities}` ⇒ gateway responde `hello_ack {supported_protocol_versions: [1], pending_count: 0, server_time}` + `catalog {catalog_version, tools}` (fase 2a: catálogo = `bridge_tools` do deployment, com `mutable` por tabela estática em `relay.py`).
  - Registro em memória `{device_id: ws}` + `{call_id: Future}`; **nunca persistente** (fila de pendências é 2b — sem conexão ⇒ `device_offline`).
  - `ping/pong` (20s/10s×3), frames desconhecidos ignorados com aviso + `protocol_version` conferido em TODO frame (major ≠ 1 ⇒ `protocol_mismatch`).
- **Dispatch interno**: `POST /internal/bridge/dispatch` (auth = token efêmero de instância do worker) `{tool, args, timeout_ms}` ⇒ hub escolhe um device **conectado do próprio usuário** ⇒ `tool_call` ⇒ aguarda `tool_result` ⇒ `{ok, result|error}`. Sem device ⇒ `409 {"error":{"code":"device_offline"}}`. Timeout ⇒ `timeout`. Erros no formato do protocolo (§11 do bridge).
- **Worker**: patch do registry deixa de ser "só remover" — para as tools em `NEXUS_PLATFORM_BRIDGE_TOOLS` (env; **default vazio = desligado** até o satélite existir), captura o **spec original** (mesmo schema/serviço pro LLM), desregistra a tool local e registra um **proxy handler** que POSTa no dispatch (Bearer instance token, `NEXUS_PLATFORM_GATEWAY_URL`). Tools fora da lista continuam **ausentes** (invariante nº 1 intacto).
- **Testes**: hub (handshake, versionamento, unknown type), dispatch fluxo completo com **fake satellite** (cliente `websockets` em Python — existe no venv via `uvicorn[standard]`), admin mint/revoke, rotas internas (401 sem instance token), worker stub registration.

### 2b — Pendências + credenciais (próximo)

`pending_local_op` (park na fila do stub de presença, `pending_dequeue` no connect, confirmação mutável — bridge §7 + `pending-ops.md`), cancel ponta a ponta, ticket single-use de credencial (bridge §8), catálogo por permissões do plano, spill de saída.

### 2c — Satélite Tauri 2 real

Pareamento por código, bandeja (status/conexão/pendências), execução real das tools locais, auto-update contra `min_app_version`, download no site. **NÃO iniciar sem 2b verde.**

## Fora de escopo deste slice

Satélite Tauri, park/dequeue, tickets de credencial, hosts de infra, cancelamento de processo real no satélite (frame existe e é roteado; a morte de processo é papel do satélite).

## Critério de aceite (2a)

1. Mint de device via admin; conexão ws autenticada; token revogado ⇒ conexão recusada.
2. Fake satellite recebe `tool_call` e responde `tool_result` ⇒ `POST /internal/bridge/dispatch` retorna o resultado.
3. Sem satélite ⇒ `device_offline`; timeout ⇒ `timeout`; frame major errado ⇒ `protocol_mismatch`.
4. Worker com `bridge_tools="terminal"`: registry diagnóstico inclui `terminal` (proxy) e o dispatch é chamado (verificado com stub de HTTP); sem a env ⇒ `terminal` ausente.
5. Suíte toda verde + ruff limpo.
