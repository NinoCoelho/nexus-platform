# Arquitetura de implementação — gateway, workers, transporte, quota

Contrato de implementação (fase 1, com regras de SO e quota embutidas). Fonte arquitetural: plano §2; este doc é a versão operacional. **DEVE / NÃO DEVE / PODE** seguem RFC 2119.

## Componentes

- **gateway (control plane)** — FastAPI: auth (login/JWT), convites, planos/quota, registry de models/keys (**único dono de chaves** — invariante nº 2), skills globais, credenciais (escopos user/org), tools de servidor, API do backoffice, relay hub (wss), supervisor de workers, proxy LLM.
- **worker (por usuário)** — subprocesso do supervisor: importa o loop do nexus com `HOME=USER_HOME`; registry conforme `tools-classification.md`; chama LLM via proxy do gateway.
- **stub de presença** — estado permanente por usuário no gateway: fila de pendências, agenda, HITL pendente. Sobrevive à evicção do worker (invariante nº 6).
- **web/ e admin/** — sites separados (subdomínios), mesmo repo, protocolo versionado junto.

## Modelo de dados (SQLite, fase 1)

| tabela | conteúdo |
|---|---|
| `users` | role `master\|user`, status, plan |
| `invites` | token one-time, expiração |
| `plans` | quota + flags (`can_create_skills`, tiers de modelo, terminal/delegate) |
| `usage_events` | ledger de metering (por chamada LLM/tool: tokens, modelo, user, custo) |
| `sessions` | sessões de login **revogáveis** — o JWT curto valida contra ela |
| `devices` | satélites/extensões: `device_id`, `last_seen`, escopo, revogável |

Bootstrap: **primeira conta = master**. Convites por link copiável (SMTP depois; `[mail]` no config global).

**Auth:** senha argon2; **JWT de 15–30 min**; revogação = apagar a linha em `sessions`/`devices` — desligamento ou perda de notebook desliga o acesso na hora (invariante nº 10).

**SQLite sob concorrência:** WAL + `busy_timeout` + **um único writer serializado** (usage_events e scheduler gravam via fila do gateway). SQL portável — migração a Postgres quando a escala pedir, sem reescrita dolorosa.

## Worker lifecycle

- **On-demand:** primeira requisição do usuário (ou trigger de agenda, ou dequeue de pendência) acorda o worker; **evicção por idle ~30 min**.
- **Single-flight lock por `user_id`:** requests simultâneos não sobem dois workers sobre o mesmo HOME.
- **UIDs Unix distintos** (gateway ≠ worker): chaves LLM e SQLite do control plane `0600` ficam inacessíveis ao UID dos workers (invariante nº 9). Todo path de usuário valida com **`realpath` estrito** dentro do `USER_HOME` — path traversal via skill/attachment/extrator não lê home de outro usuário.
- **IPC gateway↔worker: UDS por usuário** `/run/nexus-platform/workers/<uid>.sock` — **nunca porta TCP dinâmica**. Como os UIDs diferem, socket `0600` daria `EACCES`: usar **`0660` com grupo dedicado (`nexus-ipc`)** e diretório `0750` — **ou** socketpair/FD herdado no spawn. O gateway **NUNCA roda como root**.
- **Token efêmero de instância** entregue no spawn, escopado ao `user_id`, revogado na evicção. O gateway **NUNCA** confia em `X-User-Id` de header — o metering não pode ser atribuído ao usuário errado.
- **Graceful drain:** evicção **NUNCA** derruba worker com turno ativo, SSE aberto ou `hitl_resume` em voo. Drain timeout ⇒ re-agenda a evicção.
- **Teto global de workers + evicção LRU** (orçamento ~150–300 MB por worker).
- **HOME redirect:** `HOME=USER_HOME` faz todo o estado do nexus (vault, skills, sessions DB, config) nascer dentro do home do usuário. Os paths do nexus continuam os mesmos — a seam é o **ambiente**, não o código (invariantes nº 6 e nº 7).

## Proxy LLM + quota (invariantes nº 2 e nº 11)

- Workers **NUNCA** veem chaves: chamam o proxy do gateway, que injeta a chave do provider e mede.
- Metering por chamada ⇒ `usage_events`.
- **Modelo de quota**: allowance **mensal** por usuário (do plano), dividida em **gates semanais** (`gate_weekly_pct`% da allowance ao iniciar a semana) e **resets** (até N/mês; libera `reset_release_pct`% da quota mensal e recalcula as gates das semanas restantes; fonte `pool` — re-tempo dentro do total — ou `extra` — overage autorizado). **Reservar ANTES da chamada** e **reconciliar no fim** — streaming só fecha tokens no fim do turno; duas sessões simultâneas não furam a quota.
- Estouro ⇒ **`402` com `code: "quota_exceeded"`** — **nunca `429`** (clientes LLM retentam 429 automaticamente). O turno termina com mensagem limpa de quota no meio do loop.

## Modo single-user preservado

Gateway com 1 usuário implícito (sem login) = app atual do nexus. O produto local-first continua intacto (invariante nº 7); nada de `if corporativo` espalhado no nexus — seams entram como features próprias do repo nexus.

## Sandbox por worker

Quando o host for Linux, worker sob sandbox (bubblewrap/systemd). No macOS de desenvolvimento, o isolamento é UID + HOME + realpath.

## Os 12 invariantes (do plano §10 — não regredir)

1. **Terminal/filesystem/CDP/delegate nunca existem no worker do servidor** — só no satélite/host conectado. Segurança por ausência física, não por check de permissão.
2. **Chaves LLM e credenciais org nunca saem do control plane.** Workers chamam via proxy LLM do gateway.
3. **Answer-chokepoint:** `/respond` (e o futuro endpoint de resposta de pendência) aceita a resposta e dirige o resume server-side; nenhum cliente implementa máquina de estados de park.
4. **Skill do usuário = markdown; só chama o que está no registry do turno.** Skills globais = tier builtin/org, editáveis só pelo master.
5. **Plano = quota + grupo de permissões** (skills, tiers de modelo, flags `can_create_skills`/terminal/delegate).
6. **Worker per user, on-demand, HOME redirect; stub de presença permanente** (fila/agenda/pendências sobrevivem ao worker evitado).
7. **Repo nexus segue local-first** — mudanças de seam entram como features que beneficiam o produto solo; nada de `if corporativo` espalhado.
8. Sem reintroduzir workflows/broker/tunnel (regras vigentes do nexus continuam valendo no worker).
9. **Gateway e workers: UIDs Unix distintos** — chaves/DB do control plane `0600`; todo path de usuário validado com `realpath` dentro do `USER_HOME`.
10. **Toda sessão/device é revogável em 1 clique**: JWT curto (15–30 min) + tabelas `sessions`/`devices` revogáveis.
11. **Quota excedida = `402 quota_exceeded` (não-retentável), nunca `429`**; orçamento checado antes da chamada e reconciliado no ledger ao final.
12. **Bridge versionado** (`protocol_version` em toda mensagem); pendências mutáveis pós-park longo exigem confirmação local no satélite; credencial de site só via ticket single-use amarrado a `tool_call_id` + domínio exato.
