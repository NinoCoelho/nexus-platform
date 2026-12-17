# Contrato de pendências de satélite (`pending_local_op`)

Reusa a maquinaria HITL-park da fase 0 do nexus: park aos 30s, snapshot durável, resume como turno desanexado, **answer-chokepoint** (invariante nº 3 — nenhum cliente implementa máquina de estados de park). A diferença: quem retoma é o **satélite**, e a fila vive no **stub de presença** do gateway, sobrevivendo à evicção do worker (invariantes nº 6).

**DEVE / NÃO DEVE / PODE** seguem RFC 2119.

## Ciclo de vida

1. Worker dispatcha `tool_call` local; device offline (ou não responde em `device_wait_ms`) ⇒ gateway devolve `device_offline` ao worker e **park** a op: row `{op_id, user_id, device_id, call, parked_at, origin_session_id, status: "queued"}`.
2. O turno do worker segue (a tool parkou como HITL — a LLM não espera nada).
3. Satélite conecta ⇒ `hello` ⇒ `hello_ack { pending_count }` ⇒ `pending_dequeue { ops }`:
   - **Read-only** (`mutable: false`): auto-executa.
   - **Mutável** (`mutable: true`): confirmação local obrigatória se `enfileirada_offline OR parked_seconds > 120` (bridge §7 — regra objetiva, sem exceção e sem zona cinzenta cliente/servidor).
4. Execução segue o ciclo normal de `tool_call` (bridge §6); o resultado entra no turno de origem via resume.
5. `pending_ack { decision }` registra a decisão (executando / rejeitada / adiada). "Adiada" volta pra fila.

## Roteamento por device

- A op carrega o `device_id` de **origem** (desktop, notebook…). Dequeue **só no device certo** (implementado: `pending_ops.device_id` = destino resolvido; vazio = sem alvo/legado, entregue a qualquer device — ver `satellite.md` §10).
- Exceção explícita: o usuário **PODE** escolher executar em outro device dele no UI do satélite (`claim_by_other_device`) — sempre com decisão humana e auditada.

## Expiração

- TTL default **24h**. Expirou ⇒ status `expired`, `tool_result { code: "timeout" }` entregue ao turno (resume limpo) e notificação ao usuário (push / HITL card).
- **NUNCA** executar silenciosamente uma op expirada.

## Tarefas agendadas com parte local

Trigger dispara com satélite offline ⇒ roda a parte de servidor e **adia** a parte local para a fila (mesmas regras de mutabilidade). A agenda não falha porque o notebook está fechado.

## Campos do registro (normativos)

| campo | conteúdo |
|---|---|
| `op_id` | uuid — idempotência |
| `user_id` / `device_id` | roteamento + revogação |
| `call` | frame `tool_call` completo (com `protocol_version`) |
| `parked_at` / `status` | `queued` / `delivered` / `executed` / `rejected` / `expired` / `cancelled` |
| `origin_session_id` | sessão do turno a retomar |
| `requires_confirmation` | derivado da regra do bridge §7 **no momento do dequeue** |

Comandos longos (10+ min) seguem o bridge §6: streaming parcial, heartbeat da operação e cancel ponta a ponta (Stop na web mata o processo no satélite).
