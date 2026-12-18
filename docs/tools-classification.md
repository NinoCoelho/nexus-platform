# Classificação de tools por localidade de recurso

**Princípio:** a classificação vem do **recurso que a tool toca**, não de permissão em runtime. Tool que toca a máquina do usuário **não existe no worker do servidor** — nem desabilitada, nem escondida: **ausente** (invariante nº 1: segurança por ausência física).

**DEVE / NÃO DEVE / PODE** seguem RFC 2119.

## Regra de decisão (toda tool nova passa por aqui)

> A tool abre processo, lê/escreve filesystem local, fala com um browser instalado na máquina, ou usa portas/recursos da máquina do usuário?
>
> **SIM ⇒ LOCAL** (só satélite/host, via bridge). **NÃO ⇒ SERVER** (worker).

Na dúvida: LOCAL. Reduzir o poder do worker é sempre a direção segura.

## Tabela inicial

### LOCAL — executam somente no satélite (ou extensão, para tools de page)

| tool | recurso local | notas |
|---|---|---|
| `terminal` | processos da máquina (satélite) **ou sandbox do servidor** (plano `can_server_terminal`, sem satélite — bridge §13) | streaming/cancel ponta a ponta (bridge §6); no servidor: sem streaming parcial ainda |
| `filesystem` (read/write/list/stat) | arquivos do usuário | paths resolvidos no satélite; stub no worker só com `filesystem` em `bridge_tools` e plano com satélite |
| `terminal_job` | processos de longa duração (satélite, ou sandbox do servidor sem satélite) | destino decidido pelo gateway (satélite vence) |
| `browser` (CDP / managed Chrome) | browser dedicado por contexto | perfis dedicados continuam no satélite |
| `page` | aba real do Chrome do usuário | na fase 4, entregue via extensão remote-aware |
| `site_credential_fill` | login em site no browser local | segredo só via ticket single-use (bridge §8) |
| `agent_delegate` / `delegate_status` | CLIs de código (claude/codex/opencode) | watchdog/cancel pelo bridge |
| `acp_call` | subprocesso local (ACP bridge) | idem |
| `desktop_observe` / `desktop_act` | tela, mouse e teclado do computador | só macOS/Windows; mutáveis; exigem `can_desktop` + `can_satellite` e modelo vision (`docs/satellite-desktop.md`) |

### SERVER — executam no worker

| tool | recurso |
|---|---|
| `vault_tool`, `history_recall` | vault do usuário no servidor |
| `kanban_tool` | boards (markdown no vault) |
| `memory_tool`, `state_tool` | estado do agente |
| `skill_manage` | skills do usuário (passa pelo `guard.py`) |
| `http_call` | rede de saída a partir do servidor |
| `web_search`, `scrape/fetch`, `email` | rede/SMTP do servidor (fase 2) |
| `ask_user` | HITL via gateway (web/iOS/panel/satélite) |
| `notify_user` / push | gateway |
| `session_dispatch`, `nexus_sessions`, `bot_config`, `teams` | control plane |
| `calendar` / scheduler, heartbeat drivers | servidor (always-on) |
| `nexus_kb_search` e futuras KB tools | KB global (fase 5) |

Nuance de entrega: `page`/browser tocam recurso **local** (classe LOCAL), mas o canal de entrega pode ser o satélite **ou** a extensão Chrome — o que não muda é a proibição de existirem no worker.

## Montagem do registry do worker

```
registry_worker = registry do nexus
                 − tools LOCAL            (ausência física, não flag)
                 + proxy stubs das tools LOCAL habilitadas para o usuário
                   (dispatch = bridge; catálogo vem do gateway)
                 + tools SERVER novas     (fase 2+)
```

Regras do nexus que continuam valendo no worker: `MCP_SERVER_FORBIDDEN_TOOLS` nunca é anunciado; HITL segue o answer-chokepoint (invariante nº 3); skill do usuário só chama o que está no registry do turno (invariante nº 4).

## Mudança de classificação

Reclassificar uma tool (SERVER⇄LOCAL) exige: atualização deste doc + bump de `catalog_version` + teste do registry que prove a ausência/presença correta (o smoke test da fase 1 já cobre o caso inicial).
