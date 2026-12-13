# Brief de execução — Fase 1 (repo `nexus-platform`)

Brief auto-contido para o agente implementador. Escopo = **este repo** (nenhuma mudança no repo `nexus` nesta fase; bug descoberto lá entra como PR próprio no nexus). Contratos que mandam aqui: [`architecture.md`](architecture.md) (12 invariantes) e [`tools-classification.md`](tools-classification.md). Plano completo: `~/.opencode/plan/nexus-multiuser-platform-plan.md` §5.

**DEVE / NÃO DEVE / PODE** seguem RFC 2119.

## Objetivo

Transformar o skeleton em plataforma funcional: **2 usuários concorrentes** no gateway, com isolamento total e quota real — provado por **smoke test automatizado**.

## Estado de partida

- Fase 0 ✅ no nexus: `/respond` chokepoint (`ccb51c2`, branch `fix/hitl-respond-chokepoint`).
- Skeleton ✅ (`edc4a93`): workspace uv resolve (nexus sibling editable), `/healthz` verde, worker stub enforceia o spawn env, web/admin buildam.

## O que fazer

### 1. Dados + persistência

- SQLite em `<data>/platform.db` — **WAL**, `busy_timeout` ~5s, **um único writer serializado** (fila no gateway). `<data>` = `$NEXUS_PLATFORM_HOME` (default `~/.nexus-platform` em dev; `/srv/nexus-platform` no deploy Linux).
- Tabelas (SQL portável — nada exclusivo de SQLite além do WAL; migração a Postgres depois sem reescrita):
  - `users` (id, email único, password_hash, role `master|user`, status, plan_id, created_at)
  - `invites` (token one-time, email, plan_id, expires_at, used_at)
  - `plans` (nome, **quota mensal + gates semanais + resets** — ver §7, flags JSON `can_create_skills` etc. — **NULL quota = ilimitado**, default do produto)
  - `usage_events` (id, user_id, ts, kind `llm|tool`, model, input_tokens, output_tokens, cost_usd, session_id, call_ref)
  - `sessions` (id, user_id, token_hash, created_at, expires_at, revoked_at, user_agent)
  - `devices` (device_id, user_id, name, kind `satellite|extension|infra`, token_hash, last_seen, revoked_at) — criada agora, usada de fato na fase 2
- Migrações idempotentes no boot (padrão `_ensure_*_columns` do nexus).

### 2. Auth

- Senhas **argon2** (`argon2-cffi`); **JWT curto 15–30 min** (`pyjwt`), secret gerado no primeiro boot em `<data>/jwt_secret` (`0600`).
- JWT valida contra `sessions` (jti = session id; revogação = `revoked_at`). **Sessão revogada mata o token na hora**, mesmo antes de expirar (invariante nº 10).
- Bootstrap: **primeira conta = master**. Sem usuários, a rota de bootstrap fica aberta; depois, conta só via convite.
- Middleware do gateway: `Authorization: Bearer <jwt>` para usuários; `Bearer <device token>` para satélite/extensão (hash em `devices`); worker usa o **token efêmero de instância** (§5). **Loopback sem token = modo single-user implícito** (app atual preservada, invariante nº 7).
- Rate-limit simples de login (em memória, por IP+email).

### 3. Convites

- `POST /admin/invites` (master) gera **link copiável** (`/accept?token=…`); aceite cria conta (role `user`, plano do convite). SMTP fica pra depois (§11 do plano).

### 4. Homes de usuário

- `USER_HOME = <data>/users/<user_id>/` criado no aceite do convite — é o `HOME` do worker: vault, skills e sessions DB do nexus nascem lá.
- Helper **único** de path: `realpath` estrito dentro do `USER_HOME`, usado por toda rota que toca arquivo (path traversal por attachment/skill é bloqueado por construção, invariante nº 9).

### 5. Supervisor de workers

- Spawn: subprocesso `python -m nexus_platform_worker` (mesmo venv), env `NEXUS_USER_ID`, `NEXUS_USER_HOME`, `NEXUS_INSTANCE_TOKEN`, `NEXUS_GATEWAY_IPC`, `HOME=USER_HOME`.
- **Single-flight lock por `user_id`** — requests simultâneos não sobem dois workers sobre o mesmo HOME.
- **Token efêmero de instância**: 32B random, hash só em memória do gateway, escopado ao `user_id`, revogado na evicção. **O gateway NUNCA confia em `X-User-Id` de header** — toda chamada worker→gateway (proxy LLM, IPC de chat) autentica com esse token (metering não pode ser atribuído ao usuário errado).
- **IPC gateway↔worker**: socketpair **herdado no spawn** (default — funciona no dev macOS sem grupos) **ou** UDS `/run/nexus-platform/workers/<uid>.sock` `0660` grupo `nexus-ipc` + dir `0750` (deploy Linux). ⚠️ No dev macOS worker e gateway rodam no **mesmo UID** — exceção de dev documentada; em produção Linux os UIDs **DEVEAM** ser distintos (invariante nº 9 vale por host, não por dev).
- **Evicção idle ~30 min** com **graceful drain**: NÃO evicta com turno ativo, SSE aberto ou `hitl_resume` em voo (checar ChatTurnRunner/pendências HITL do usuário). Drain timeout 60s ⇒ re-agenda.
- **Teto global** (config, default 16) + **evicção LRU** do mais idle.
- **Stub de presença**: agenda, fila e pendências vivem no gateway (DB), nunca no worker (invariante nº 6).

### 6. Registry do worker (fase 1, sem bridge)

- Registry do nexus **menos as tools LOCAL** (`terminal`, filesystem, `browser`, `page`, `site_credential_fill`, `agent_delegate`/`delegate_status`, `acp_call`) — **ausência física**, sem stubs ainda (proxy stubs só na fase 2).
- `MCP_SERVER_FORBIDDEN_TOOLS` continua nunca anunciado.
- O smoke DEVE provar a ausência (assert do registry contra a lista LOCAL de `tools-classification.md`).

### 7. Proxy LLM + quota (invariantes nº 2 e nº 11)

- Worker chama `POST /internal/llm/chat` (+ `/chat/stream`) com instance token; o gateway injeta a chave do provider (registry de models/keys **só no gateway**, `0600`) e mede.
- **Metering**: um `usage_events` por chamada (tokens do `done` + custo estimado via pricing do registry de models).
- **Modelo de quota — mensal com gates semanais e resets** (decisão do owner, 2026-12):
  - **Allowance mensal por usuário** = `plans.quota_monthly_usd` (NULL = ilimitado — sem gates).
  - **Gate semanal**: ao início de cada semana (ISO, UTC) o gate é `gate_weekly_pct`% (default 25%) da allowance vigente — trava rajada; o teto mensal segue sendo a allowance total.
  - **Reset** (self-service, até `plans.resets_per_month`/mês; admin pode disparar sem consumir a cota do usuário): libera `reset_release_pct`% (default 20%) **da quota mensal base** de uma vez. Após o reset, as gates das semanas restantes são **recalculadas** — spread do restante (allowance − consumido) pelas semanas restantes; gate da semana corrente nunca fica abaixo do já gasto.
  - **`reset_source` por plano**: `pool` (default — total mensal fixo; o reset re-tempo o consumo e as semanas futuras encolhem) ou `extra` (allowance cresce além do mensal — overage autorizado pelo plano).
  - **Checagem por chamada**: reservar ANTES (estimativa de input + cap de output × preço do modelo) e reconciliar no ledger ao final; negado se `(gasto_semana + reservado + estimado > gate_semana)` **ou** `(gasto_mês + reservado + estimado > allowance)`.
  - Estado em `quota_state` (por user × mês: allowance vigente, consumido, reservado, resets usados, gates) + ledger `quota_resets`; reservas com TTL (~15 min).
- Estouro ⇒ **`402` + `{"code": "quota_exceeded"}`** (detalhe do gate: `weekly`/`monthly`, + `resets_left` para a UI ofertar reset) — **NUNCA `429`** (clientes retentam 429); o worker termina o turno com mensagem limpa de quota, sem retentar.

### 8. Chat web

- Rotas de chat do gateway proxyam ao worker do usuário via IPC (login → JWT → chat SSE).
- `web/`: port mínimo da UI do nexus (login + chat) — suficiente para o smoke e uso real básico. `admin/`: contas, convites, planos, revogação de sessões.

### 9. Modo single-user preservado

Gateway com 1 usuário implícito, sem login = comportamento atual do nexus. Nada de `if corporativo` espalhado.

## Matriz de teste — critério de aceite (smoke automatizado)

1. **Bootstrap + 2 usuários concorrentes**: primeira conta = master; 2 convites aceitos; ambos conversam **em paralelo** (2 workers simultâneos, provider fake) — resposta correta para cada um.
2. **Isolamento**: A não lê sessões/vault/skills de B (API 403/404 + dirs separados); path traversal via attachment/skill negado (realpath).
3. **Ausência de tools locais**: registry do worker sem nenhuma tool da lista LOCAL.
4. **Metering**: cada chamada gera `usage_events` com o user correto; chamada interna só com `X-User-Id` (sem instance token) ⇒ 401.
5. **Quota**: plano com quota mensal pequena + gate semanal; estouro de gate ⇒ `402 quota_exceeded` com fim de turno limpo e detalhe do gate; **nenhum `429`**; duas sessões simultâneas do mesmo usuário não ultrapassam (reserva + reconciliação); reset (dentro do N do plano) libera e recalcula as gates das semanas seguintes; N esgotado ⇒ negado.
6. **Revogação**: revogar sessão mata o acesso na hora; revogar device idem (tabela `devices` já testada).
7. **Worker lifecycle**: spawn on-demand na 1ª mensagem; evicção por idle; **drain não derruba turno ativo/SSE**; LRU respeita o teto.
8. **Convites**: token one-time (2º uso falha), expiração respeitada.
9. `ruff check --select F,E` sem violações novas; suíte nova toda verde.

## Fora de escopo (fases 2–5)

Bridge/satélite, skills org, extensão remote + push + hosts de infra, KB global/Entra ID/SharePoint, SMTP, Postgres, deploy público/HTTPS.
