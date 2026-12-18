# Satélite (app Tauri 2) — arquitetura, segurança e decisões

Implementa o lado satélite do contrato [`bridge-protocol.md`](bridge-protocol.md) (v1), as pendências de
[`pending-ops.md`](pending-ops.md) e as tools LOCAL de [`tools-classification.md`](tools-classification.md).
Código: `satellite/` (Rust em `src-tauri/`, frontend TypeScript/Vite sem framework em `src/`). Build/uso: `satellite/README.md`.
Instalar e operar em servidores Linux (headless, systemd, perfis, atualização): [`satellite-servers.md`](satellite-servers.md).

## 1. Arquitetura

```
                 ┌────────────── processo único (Tauri 2) ───────────────┐
 gateway  ◄─wss──┤ bridge.rs ──► dispatch.rs ──► tools/{terminal,jobs,    │
 /relay/ws       │  (hello, backoff,  (idempotência,  fs,delegate,        │
                 │   heartbeat)        catálogo,       credential,browser)│
                 │        ▲            confirmação)         │             │
                 │        └── core.rs (estado, confirmações, saída) ◄─────┤
                 │   gui.rs (janela, bandeja, notificações, deep link)    │
                 └────────────────────────────────────────────────────────┘
```

- `core.rs` não depende de Tauri: `--headless` usa o mesmo `Core`/bridge/tools (é o que os testes exercitam).
- **Stateless** (bridge §10): sem loop, agenda ou fila própria. O que existe localmente é só cache de resultados
  (idempotência, memória), jobs destacados (consequência do contrato §14) e `settings.json` (pastas, preferências).
- Módulos: `protocol` (frames/versões), `bridge` (WS), `dispatch` (um `tool_call`), `policy` (allowlist + regra de
  confirmação), `redact` (segredos), `calls` (idempotência), `pairing`, `config` (settings + Keychain), `logx`.

## 2. Bridge

| Contrato | Implementação |
|---|---|
| Outbound-only, `Authorization: Bearer <device token>` | `ws(s)://<servidor>/relay/ws`; TLS obrigatório fora de loopback (`config::normalize_server`) |
| Reconexão 1 s → 30 s com jitter | dobra até 30 s, jitter ±25 %, zera após 10 s de conexão estável |
| Heartbeat | `ping` a cada 20 s, `pong` em 10 s, 3 falhas ⇒ derruba e reconecta; latência = RTT do pong (mostrada na UI) |
| `hello` | `device_id`, `app_version`, `os`, `capabilities`, `supported_protocol_versions`, **`jobs` vivos** (§14) |
| Versões | `hello_ack.supported_protocol_versions` sem interseção ou `app_version < min_app_version` ⇒ estado **Atualização necessária**: nada é executado (`upgrade_required`). Frame com major desconhecido ⇒ `error{protocol_mismatch}`; tipo desconhecido ⇒ no-op com aviso no log |
| Idempotência (§6.2) | `calls.rs`: mesmo `call_id` nunca executa 2×; reenvio devolve o resultado **em cache**; resultados não entregues são reenviados após o próximo `hello_ack` |
| Catálogo (§5) | tool fora do `catalog` do gateway (ou não implementada) ⇒ `unknown_tool`. `pending_dequeue` espera o `catalog` (ou 5 s) antes de executar |
| `cancel` / timeout (§6.3) | cancel ⇒ mata a **árvore** (SIGTERM ao grupo, 2 s, SIGKILL) ⇒ `cancelled`; estouro ⇒ `timeout`. Teto 3 600 000 ms |
| Saída longa (§6.4) | `tool_progress` com `chunk_b64` ≤ 256 KiB, `seq` monotônico, flush a cada 150 ms, heartbeat a cada 20 s; total > 1 MiB ⇒ frame com `output_ref` e resultado com cabeça+cauda (32 KiB cada) |
| Revogação | token inválido (401/403 no handshake ou na re-checagem `GET /relay/whoami` a cada 60 s) ⇒ apaga token do Keychain e vai a **Não pareado** |

## 3. Confirmação local (bridge §7)

`requires_confirmation = mutable AND (enfileirada_offline OR parkada > 120 s)`, implementada em `policy::needs_confirmation`.
Decisões:

1. **Mutabilidade efetiva**: o catálogo marca; para `terminal_job` (só `start`) e `filesystem` (tudo exceto read/list/stat)
   a classificação por `action` do satélite é a autoridade (§14). Nunca se rebaixa `mutable:true` das demais.
2. **Ops de `pending_dequeue` mutáveis SEMPRE confirmam** (o satélite não confia em `requires_confirmation:false`).
   “Sempre nesta pasta” **não** as dispensa (a regra é objetiva; não existe “o cliente decide”).
3. **Camada local estrita** (`confirm_live_mutable`, **padrão ligado**): chamadas ao vivo mutáveis também pedem
   aprovação no Mac — o satélite é a última barreira mesmo se o worker/gateway forem comprometidos. “Sempre nesta
   pasta” grava a pasta em `trusted_dirs` e só dispensa **esta** camada. Desligável nas Configurações.
4. A janela mostra o **comando literal** (sem resumo/truncamento), destino e cwd; a notificação nativa traz só uma
   versão curta e redigida. Sem resposta em 24 h ⇒ recusa. Recusa de op parkada ⇒ `pending_ack{rejected}` (o gateway
   encerra com `rejected_by_device`); recusa ao vivo ⇒ `tool_result{rejected_by_device}`. Nunca cai no servidor (§13).
5. O chat também pergunta (aprovador do worker): é dupla confirmação deliberada na camada estrita.

## 4. Tools

| Tool | Notas |
|---|---|
| `terminal` | `$SHELL -l -c <comando>` (login shell: apps de GUI não herdam o PATH). **cwd** resolvido dentro das pastas liberadas (sem pasta ⇒ erro). Grupo de processos próprio. Streaming + timeout + cancel. *O comando em si não é sandboxed*: o controle é confirmação + cwd inicial restrito |
| `terminal_job` | `start/list/logs/stop` (§14). Processo destacado em grupo próprio, saída em `<dados>/jobs/<id>.log`; índice em `jobs/index.json` reanexa jobs após reiniciar o app (processo vivo ⇒ `running`). `start` idempotente por `call_id` (= `op_id` na fila). `logs` com cursor em bytes, ≤ 64 KiB, sem cortar UTF-8. Limite 8 jobs (`busy`). `job_not_found` p/ desconhecido |
| `filesystem` | `read/write/list/stat`; todo caminho passa por `PathPolicy`: `~`, `..` e **symlinks** resolvidos antes de comparar com as raízes canonicalizadas (prefixo “irmão” `/proj-evil` não passa) |
| `agent_delegate` / `delegate_status` | CLIs configuradas em `settings.delegate_agents` (claude, codex, opencode por padrão). Template em argv, **a tarefa é sempre UM argumento** (sem interpolação em shell). `wait:false` ⇒ job destacado + `delegate_status` |
| `site_credentials` (`fill`) / `site_credential_fill` | segredo só via ticket (§4.1). Outras ações ⇒ erro explícito (gestão é no servidor) |
| `browser` | Chrome com **perfil dedicado** (`<dados>/chrome-profile`), porta de debug aleatória em 127.0.0.1, CDP direto por WebSocket. Ações: `status, navigate, read, click, type, close`. Demais ações do browser do nexus ⇒ erro explícito. Só `http/https` |
| `page` | **não** é do satélite (extensão Chrome) ⇒ `unknown_tool` |

### 4.1 Credenciais (bridge §8)

O gateway envia `tool_call` e em seguida `credential_ticket{ticket, tool_call_id, domain}`. O satélite faz
`POST /relay/credential/redeem {ticket, call_id, domain}` (Bearer do device) e preenche o formulário da **página atual**
pelo CDP local — só se o host dela for exatamente o domínio do ticket. A senha é registrada no *redactor* (mascarada em
qualquer log), nunca vai a disco, evento de UI, resultado ou notificação; o resultado só diz quais campos foram preenchidos.
O servidor passa a emitir ticket também para o `site_credentials` do nexus (`action:"fill"` + `site`), normalizando o host.

## 5. Pareamento e segredos

- Três caminhos: link (`nexusplatform://pair?server=…&code=…`, gerado em Configurações → Dispositivos ou no card do chat), campo manual (servidor + código), CLI headless (`NEXUS_SATELLITE_CODE`).
- **A web pede a senha de novo** (tíquete de reauth, o mesmo do Chrome e do iPhone) e só então `POST /api/satellite/pair-code` gera um **código de 10 min, uso único** (8 caracteres, hash no banco, máx. 3 ativos). O app o troca por um token de dispositivo em `POST /satellite/pair` (sem auth, com limite de tentativas e erro uniforme `pair_code_invalid`). O token permanente **nunca passa por URL** e sai uma única vez; o primeiro `hello` consome a janela de 15 min e ele vira o credential de reconexão.
- Endereço do servidor: HTTP puro só em loopback e na **tailnet** (`*.ts.net`, 100.64.0.0/10); o resto exige HTTPS.
- **O link nunca pareia sozinho**: abre a janela com “Parear com *host*?” e exige clique — um link malicioso de uma página
  não pode apontar o satélite para um servidor do atacante (que passaria a executar comandos aqui).
- Depois da troca, o app valida o token com `GET /relay/whoami` (Bearer), que devolve `device_id`.
- **Access curto + refresh rotativo (Tier B).** O app pede `refresh: true` no pareamento e recebe um *access* de 15 min (`NEXUS_SATELLITE_ACCESS_TTL_S`)
  e um *refresh* de 90 dias (`NEXUS_SATELLITE_REFRESH_TTL_S`, **renovado a cada rotação**: um servidor offline por semanas não precisa repareamento;
  além do prazo, sim). `POST /satellite/refresh` (`device_id` + `refresh_token`, sem auth, limite próprio) devolve um par novo e invalida o anterior.
  O satélite renova 60 s antes de vencer, **uma renovação por vez**, e grava o par novo **antes** de usá-lo.
  Só `401` do refresh desfaz o pareamento; rede fora/5xx/429 = tenta depois (nunca desparea por servidor indisponível).
  **Reuso**: apresentar o refresh *anterior* fora da janela de graça (60 s, para a resposta perdida na rede) é tratado como token clonado e **revoga o
  dispositivo** (derruba o WS). O access só é conferido no handshake: revogar continua derrubando a conexão viva (`kick`). Cliente antigo (sem `refresh`)
  segue com o token permanente; o banco guarda só hashes (`access_expires_at`, `refresh_hash`, `prev_refresh_hash`).
  Credencial local = uma string no mesmo `TokenStore` (JSON `{a,r,e}`; o formato antigo, token cru, continua lendo).
- Token: Keychain (`keyring`, serviço `br.com.opex.nexus-platform.satellite`). Headless: só memória, a menos que `--keychain`.
- Logs sempre redigidos (`redact.rs`: Bearer, `password=`, `token`, chaves `sk-…`, e segredos exatos registrados);
  testado em `tests/logging.rs`.

## 6. Bandeja e janela

A janela tem **tamanho fixo** (640×600, sem redimensionar nem maximizar) e só o conteúdo rola, onde faz sentido
(confirmações, atividade, configurações). Depois de parear, um **passo a passo** (5 telas: boas-vindas, pasta de
trabalho, confirmações, nome/abrir ao ligar, resumo) pergunta as configurações com explicações; fica salvo em
`settings.onboarded` e pode ser reaberto em Configurações → “Rever o passo a passo inicial”. A **primeira pasta
liberada é a padrão** (cwd dos comandos sem `cwd`); dá para trocar com “tornar padrão”.

`TrayIconBuilder` com ícones **template** monocromáticos (anel orbital): conectado (anel + ponto), desconectado (anel
riscado), pendência (ponto + insígnia), pausado (barras). Menu: estado, Abrir janela, Pausar/Retomar, Pendências (N), Abrir
pasta de logs, Sair. Fechar a janela só a esconde (e o app vira “accessory”, sem ícone no Dock); `RunEvent::ExitRequested`
sem código é vetado; `Reopen` reabre. Instância única (`single-instance`), início com o sistema via LaunchAgent (`--hidden`).
UI no estilo Editorial (tokens do web: papel/tinta, Newsreader, IBM Plex), claro/escuro pelo sistema.

**Idioma (pt / en / es).** Regra: idioma da **conta** › idioma do **SO/webview** › inglês (pt-BR→pt, es-MX→es, resto→en;
mesma regra e glossário do web, `web/src/i18n/glossary.md`). O app lê `language` (`pt|en|es|null`) de `GET /relay/whoami` no
pareamento e a cada conexão e guarda em `settings.json` (`account_lang`; `null` = seguir o dispositivo). O servidor ainda
precisa incluir `language` na resposta de `/relay/whoami` — enquanto não incluir, o app segue o SO. Frontend:
`satellite/src/i18n.ts` (dicionários, `t()`, `data-i18n` no `index.html`); nativo (bandeja, notificação, diálogo de pasta,
erros e motivos de desconexão): `src-tauri/src/i18n.rs`, que reconstrói o menu a cada evento de status (inclui troca de
idioma). Não se traduz: nome do produto, nomes de dispositivo, caminhos, comandos, saída de ferramentas, logs. Testes:
`npm test` (frontend) e `cargo test --lib i18n`.

## 7. Mudanças no servidor (mínimas)

- **Novo** `routes_satellite_app.py`: `GET /relay/version` (`min_app_version`, `latest_app_version`, `supported_protocol_versions`),
  `GET /relay/whoami`, `GET /api/satellite/download`, `GET /download/satellite/{arquivo}` (de `<data_dir>/satellite-dist/`).
  `min_app_version` padrão `0.1.0`, sobrescrevível por `NEXUS_PLATFORM_SATELLITE_MIN_VERSION`.
- `relay.py`: `min_app_version` no `hello_ack`; `error{upgrade_required}` quando o `app_version` do hello é menor;
  `tool_progress` aceito (antes caía no “frame desconhecido” com `print`, o que podia derrubar o relay); `terminal_job`
  vai ao satélite quando há satélite conectado (antes ia sempre ao sandbox); ticket de credencial também para
  `site_credentials`/`fill`; `TOOL_MUTABILITY` ganhou `terminal_job`, `filesystem`, `site_credential_fill`.
- `app.py`: um `include_router`. Testes: `server/tests/test_satellite_app.py`.

## 8. Limitações conhecidas / próximos passos

- ~~Worker sem stubs de `filesystem`/`terminal_job`~~ — **resolvido** (ver §9).
- **Spill**: o satélite transmite os chunks e o `output_ref`, mas o gateway ainda **não persiste** `tool_progress` no
  tool-cache; hoje a saída completa só existe via chunks (descartados) — o resultado final traz cabeça+cauda.
- ~~Card de onboarding sem link de download~~ — **resolvido** (§9).
- ~~Roteamento por device de origem~~ — **resolvido** (ver §10).
- Sem assinatura/notarização nem auto-update (apenas a consulta de versão mínima); Linux headless: `satellite/scripts/install.sh` + CI `.github/workflows/satellite-linux.yml` (x86_64/aarch64, glibc ≥ 2.35; instalador testado em Debian sem systemd, o trecho de pareamento/unit ainda não foi exercitado num host real); Windows não suportado (a tool `terminal` usa `sh`).
- `browser`: subconjunto mínimo; `screenshot`, abas múltiplas e `evaluate` ficam de fora de propósito.

## 9. Pontas fechadas (worker + web) — decisões

**Worker / servidor**
- `filesystem` não existe no core: o stub nasce em `local_tools.register_filesystem_tool` (spec com `action`
  read|write|list|stat, `path`, `content`, `append`, `create_dirs`, `offset`, `max_bytes` — os argumentos reais de `tools/fs.rs`).
  Sem aprovação no worker: a confirmação de escrita é do satélite. Sem satélite, a chamada vai para a fila de pendências
  (`device_offline`), como o `terminal` com "esperar meu computador".
- `terminal_job` é registrado quando `terminal_job` está em `bridge_tools` **ou** o grupo tem jobs no sandbox
  (`NEXUS_PLATFORM_TERMINAL_JOBS=1`). Destino decidido pelo gateway a cada chamada: satélite conectado vence; senão sandbox
  (se o plano permite); senão 403 `terminal_jobs_not_enabled` (mensagem agora cita o satélite). **Decisão:** um `start` sem
  destino NÃO é estacionado na fila (executaria horas depois, sem contexto); só `filesystem` e `terminal` estacionam.
- Ativação: `[workers] bridge_tools = "terminal,terminal_job,filesystem"` (nenhum código novo na config — é a lista já existente).
- `capabilities.bridge_tools_for_plan`: plano com `can_satellite: false` perde `filesystem` e `terminal_job` (este só
  permanece se o sandbox de servidor o oferece) em `NEXUS_PLATFORM_BRIDGE_TOOLS` do worker — a tool some e o catálogo
  de skills diz por quê (a razão da capability `satellite` agora nomeia as tools). A capability `satellite` segue sendo
  anunciada só com plano permitindo + bridge ligado + satélite conectado (inalterado). O gateway continua recusando a cada chamada.
- Mutabilidade por ação (`relay.tool_mutable`): `filesystem` read/list/stat e `terminal_job` list/logs são **não mutáveis**
  (fila de pendências e `tool_call.mutable`); write/start/stop e ação desconhecida seguem `TOOL_MUTABILITY` (mutável).
  O catálogo (`catalog` frame) continua coarse (mutável) — a decisão por ação é do satélite.
- Dispositivos: `GET /api/satellite/devices` (só satélites pareados do usuário) e `DELETE /api/satellite/devices/{id}`
  (404 para device de outro usuário; revoga e derruba o WebSocket vivo). `last_seen` passa a ser atualizado em cada
  conexão/desconexão do relay (antes só no pareamento).

**Web**
- Card de onboarding: estado "não conectado", versão mínima/última (`/api/satellite/download`), link de download por arquivo
  (macOS) ou aviso "instalador ainda não publicado"; ao conectar com o card aberto aparece uma confirmação por 6 s.
- Configurações → **Dispositivos** (nome, conectado/última conexão, revogar com confirmação).
- `tool_progress` (`{tool, seq, stream, text}`) chega pelo turno **ou** pelo canal `/chat/{sid}/events`; ambos aplicam
  `toolProgress.applyToolProgress` (dedupe por `seq`). O evento não traz `call_id`: vai ao último passo *em execução* com o
  mesmo nome. Bloco monoespaçado com rolagem própria seguindo o fim; recolhido mostra a cauda (4.000 caracteres) e "ver tudo"
  expande (buffer em memória limitado a 64 KiB de cauda). O resultado final (ou o fim do turno) descarta o bloco.
- Teste da lógica pura: `node --test web/tests/` (Node ≥ 22 remove tipos; não há runner de UI no projeto).

**Ainda aberto:** persistência/spill de `tool_progress` no gateway (a saída completa além de 64 KiB não é recuperável pela UI);
`tool_progress` só é emitido hoje pelo caminho `terminal` (o worker rotula `tool: "terminal"`); jobs/`filesystem` não streamam.

## 10. Vários satélites por usuário

Um usuário pode parear N computadores (laptop, servidor, file server…). Cada um é um `devices` com
`kind='satellite'`:

- **Identidade.** `device_id` (estável, interno) + `alias` (único por usuário, slug minúsculo; nasce do nome do
  computador no pareamento e o usuário edita em Configurações → Dispositivos) + `tags` livres + `is_default`
  (no máximo um). `server` é reservado (= sandbox do gateway). O que o satélite declara no `hello`
  (`os`, `hostname`, `capabilities`, `allowed_roots`) é persistido a cada conexão; alias/tags/padrão nunca são
  sobrescritos pelo cliente.
- **Escolha do alvo** (`RelayHub.resolve_target`). O agente passa `target` (alias ou device_id) em `terminal`,
  `terminal_job`, `filesystem`, `browser`, `agent_delegate`, `delegate_status`, `site_credentials`. O gateway tira
  `target` dos args antes de falar com o satélite.
  1. `target` informado → precisa ser do usuário (de outro = `target_not_found`, indistinguível de inexistente);
     offline → `target_offline` (ou fila, com `on_offline=park`). `target="server"` = sandbox (só terminal/terminal_job;
     sem permissão do plano → 403, nunca cai no satélite).
  2. Sem `target`: nenhum online → comportamento anterior (sandbox/fila); 1 online → ele; 2+ online → o padrão,
     se estiver online, senão **`ambiguous_target`** (409) listando os aliases. Nada é adivinhado.
- **Resultado.** `result.executed_on` ganha `alias` e `device_id`; o worker trata troca de computador como
  `destination_changed` (cwd/env/processos não atravessam máquinas).
- **Fila offline.** `pending_ops.device_id` guarda o destino; o `dequeue` entrega ao device certo (+ as ops sem alvo, legado).
- **Agente.** Tool `list_devices` (somente leitura, `GET /internal/bridge/devices`) devolve alias, tags, os, hostname,
  online, padrão, ferramentas e pastas permitidas — nunca `device_id`/tokens. O prompt manda usar `target` sempre
  que houver mais de um computador e perguntar ao usuário em vez de tentar outra máquina por conta própria.
- **Monitoramento** (CPU/RAM/disco): sem tool dedicada; o agente roda o comando do SO (`os` do `list_devices`) via `terminal`.
- **API.** `GET /api/satellite/devices` (lista rica), `PATCH /api/satellite/devices/{id}` (`alias`, `tags`, `default`),
  `GET /api/satellite/onboarding` (+ `connected_count`).
- **Servidores sem tela e monitoramento** (detalhes e roadmap zero-trust em `tasks`/plano):
  - `--headless` roda sem janela. `--persist-token` guarda o token em `<data-dir>/device-token.json` (0600) para reiniciar
    sozinho (systemd/launchd); sem ele (ou `--keychain`) o token fica só em memória.
  - **Modo sem supervisão** (`--unattended`, ou o interruptor em Settings no app): comandos AO VIVO que alteram algo rodam sem
    confirmar, sempre dentro das pastas liberadas (exige ao menos uma). Operações que ficaram na **fila offline** são
    recusadas na hora (`rejected_by_device`), nunca executadas. `--attended` desliga. Só o dono, na máquina, liga/desliga.
  - **Perfis** (definidos só na máquina, `--profile` ou Settings): `interactive` (padrão: o dono confirma), `autonomous`
    (= sem supervisão + política de comandos) e `observer` (= só leitura). As flags `--unattended`/`--read-only` continuam valendo.
  - **Política de comandos** do perfil autônomo: `<data-dir>/policy.json` (ou `--policy FILE`, que a torna OBRIGATÓRIA: faltando
    ou inválida o satélite nem sobe e, em execução, recusa tudo). Sem arquivo e sem `--policy`, o autônomo roda qualquer
    comando dentro das pastas (o app avisa). O arquivo é relido a cada chamada.
    ```json
    { "version": 1,
      "tools": ["terminal", "filesystem:read", "net_check"],
      "commands": { "allow": ["df -h", "systemctl status *", "docker ps **", "tail -n * /var/log/*"],
                    "deny":  ["docker ps -a"] },
      "limits": { "timeout_ms": 60000 } }
    ```
    Regras: token literal; `*` = um argumento; `**` no fim = zero ou mais; token terminado em `*` = prefixo; `deny` vence.
    `tools` omitido = terminal, terminal_job, filesystem, net_check, sys_check, delegate_status (navegador, credenciais e `agent_delegate`
    exigem ser listados). `filesystem:read` libera só read/list/stat. `limits.timeout_ms` limita o tempo que o servidor pede.
    **O comando tem de ser exatamente o que parece**: recusa operadores de shell (`; & | < > ( ) { }`), `$`/crase, glob e `~`
    fora de aspas, `\`, quebra de linha, `VAR=x cmd`, `..` em argumento, programa por caminho relativo e `env` na chamada.
    `bash/sh/zsh/env/xargs/eval/exec/source/sudo/su/doas/pkexec` nunca passam, nem por regra. A recusa devolve ao agente a lista
    do que é permitido. Limite: um executável permitido numa pasta onde o agente pode ESCREVER pode ser trocado (o app avisa;
    scripts por hash — A2 — fecham isso).
  - **Scripts pinados por hash** (perfil autônomo com política): o agente pode criar um script (com `filesystem`) e rodá-lo
    pelo CAMINHO ABSOLUTO, mas só depois que o DONO o aprova na máquina. A aprovação é do conteúdo exato (sha256) e do caminho:
    editar o arquivo ou copiá-lo para outro lugar invalida. **Aprovar = copiar**: o conteúdo revisado vai para
    `<data-dir>/approved/<sha256>` (0500) e a execução usa essa cópia imutável, nunca o arquivo do agente (sem janela entre
    conferir e executar). Fluxo: agente escreve → tenta rodar → recusa `script_not_approved` (com o sha256 e o comando de
    aprovação) e o pedido aparece em Configurações → Scripts do agente, com o conteúdo para revisar; editado depois de aprovado
    → `script_changed`. CLI do dono: `nexus-satellite --list-scripts`, `--approve-script PATH` (só MOSTRA o conteúdo e o hash,
    exit 3) e `--approve-script PATH --sha256 H [--script-args '*']` (aprova só se o arquivo ainda tiver aquele hash),
    `--revoke-script PATH|SHA`. `--script-args` limita os argumentos (mesma sintaxe das regras; padrão `**`). O script aprovado roda
    SEM a allowlist (o dono o revisou): trate a revisão como revisão de código. Auditoria: `decision` `pinned_script`,
    `refused_script_not_approved|changed|args|copy_broken` e eventos `phase:"owner"` (`script_approved`/`script_revoked`, `via` cli|ui).
    A pasta de dados do satélite é **sempre negada** às ferramentas de arquivo, mesmo dentro de uma pasta liberada. Limite: um
    comando permitido pela política que escreva em disco com o mesmo usuário ainda poderia forjar aprovações — use um usuário
    dedicado e a pasta de dados 0700.
  - **Modo só leitura** (`--read-only` / `--read-write`, ou Settings): aceita só `net_check`, `sys_check`, `delegate_status`,
    `filesystem` read/list/stat e `terminal_job` list/logs; recusa o resto com `read_only_device` (classificação local,
    ignora o `mutable` do servidor). Combina com sem supervisão.
  - **`net_check`** (somente leitura): `ping` (host, count → `min_ms/avg_ms/max_ms/loss_percent`), `tcp` (host, port →
    `connect_ms`), `http` (url; um GET, ≤5 redirects, corpo ≤2 KB → `status`, `ttfb_ms`, `total_ms`, `redirects`, `final_url` e,
    em https, `tls_days_left`, `tls_not_after`, `tls_issuer`) e `dns` (host → `addresses`, `resolve_ms`), a partir DESSE
    computador. `targets` (≤10; texto — host, `host:porta` ou URL conforme a action — ou objeto que sobrepõe os args) roda a
    mesma action em paralelo e devolve `results` (tabela) + `ok`/`failed`. Inalcançável volta como `reachable:false`. Os campos
    antigos (`latency_ms`, `packet_loss_pct`, `rtt_*_ms`) continuam. Certificado inválido/expirado aparece como erro de conexão.
  - **`sys_check`** (somente leitura, sem shell; crate `sysinfo`, mesmo JSON no macOS e no Linux; também vale no modo só leitura,
    no autônomo e na lista `tools` da política): `uptime` (`uptime_secs`, `boot_time`, `load_avg` 1m/5m/15m, `hostname`, `os`,
    `kernel`), `cpu` (`usage_percent`, `per_core`, `cores`; amostra de ~1 s), `memory` (`total/used/available_bytes`,
    `used_percent`, swap), `disk` (por montagem: `mount`, `fs`, `total/used/available_bytes`, `used_percent`; ignora sistemas
    virtuais; `path` opcional escolhe a montagem que o contém), `top` (`by`=cpu|memory, `limit`≤20: `name`, `pid`, `cpu_percent`
    [100 = um núcleo], `memory_bytes`; NUNCA linha de comando nem ambiente) e `all` (uptime+cpu+memory+disk). Toda resposta traz
    `summary` (texto curto). A auditoria o trata como as demais tools (decisão `read`).
  - **Auditoria local** (`<data-dir>/audit.log`, JSONL, 0600, só `append`, rotação 10 MB × 5): cada chamada gera `end`
    (decisão, resultado, duração) e, quando vai executar, antes disso um `start` (write-ahead — uma queda no meio deixa o rastro).
    `decision`: `read`, `no_confirmation_required`, `unattended`, `approved`, `denied`, `refused_read_only`,
    `refused_unattended_queue`, `refused_policy`, `pinned_script`, `refused_script_*`, `refused_catalog`, `refused_upgrade`, `refused_audit_unavailable`. Resumo redigido (segredos
    mascarados). No modo sem supervisão, se o `start` não puder ser gravado a chamada é **recusada** (falha fechada). Fica só na
    máquina (o servidor não lê). Limite: quem tem escrita no disco pode alterá-lo; encadeamento por hash é passo futuro.
  - O satélite informa `hello.mode {read_only, unattended}`; `list_devices` e a tela Dispositivos mostram os selos.
Riscos/pendências: (a) o modo sem supervisão é amplo (qualquer comando nas pastas), agora com auditoria local mas ainda sem política
de allowlist de comandos (perfis/A' do plano zero-trust); (b) o satélite antigo (sem `hostname`/`allowed_roots` no hello) continua
funcionando, só aparece com menos metadados; (c) catálogo dinâmico não vai no prompt (cache): vem de `list_devices`.

### 10.x Identidade no pareamento e perfil na lista (fase 4)
- O convite (`POST /api/satellite/pair-code`) aceita `alias`, `tags` e `make_default` (guardados em `pairing_codes`); `/satellite/pair` os aplica ao
  device. Alias reservado (`server`) = 400 e já em uso = 409 **na web**, não minutos depois no app. O **primeiro** satélite vira o padrão sozinho;
  os seguintes só com `make_default`.
- O `hello` já trazia `mode.profile`; o servidor agora o persiste (`devices.profile`; hello antigo = deduzido de read_only/unattended) e `GET
  /api/satellite/devices` / `list_devices` devolvem `profile` e `refresh_expires_at` (a web avisa a <14 dias do vencimento: "parear de novo").
- `GET /relay/whoami` devolve `alias`; o app Mac o mostra (somente leitura — edita-se na web) junto do perfil efetivo e do tipo de credencial
  (`rotating` | `permanent` | `none`), via comando `get_identity`.

### 10.y Comandos assinados (Tier C)
O gateway assina cada `tool_call` (ao vivo, parado na fila e entregue no `pending_dequeue`) com Ed25519; o satélite só executa o que confere.
- **Cobre:** versão, `kid`, o `device_id` DESTE dispositivo, `call_id`, tool, `timeout_ms`, `mutable`, `iat`, `exp`, nonce e o SHA-256 dos args.
  `sig.args` leva a string canônica assinada; o app confere a assinatura sobre esses bytes **e** que `parse(sig.args) == args` (dois serializadores
  JSON não precisam concordar; há um vetor Python→Rust em `signing.rs`). Ao vivo `exp` = timeout + 2 min; ops paradas assinam no `park` com `exp` = 24 h + 5 min
  (o banco de ops não ganha o poder de forjar); op parada sem destino fixo (legado) é assinada na entrega.
- **Chave:** `relay-signing.key` (semente, 0600) na pasta de dados do gateway. A pública vai na resposta de `/satellite/pair` (`server_key`) e o app a **fixa**
  (pin) em `settings.json`. Satélite pareado antes: `GET /satellite/server-key` (Bearer do device) busca UMA vez, só se não houver pin. **Trocar um pin exige
  parear de novo** (senão um gateway comprometido trocaria a chave e anularia a verificação). Rotação da chave = repareamento da frota.
- **Anti-replay:** nonce visto até o `exp` (`seen-nonces.jsonl`, 0600), persistido: um replay não vence reinício. Falha de verificação **não** gasta o nonce.
- **Modo local** (decisão do dono, nunca do servidor): `auto` (padrão: exige assim que há pin; servidor antigo sem chave segue como antes), `--require-signed`
  (exige sempre; sem pin recusa tudo), `--allow-unsigned` (desliga, com aviso). Recusa = erro `signature_invalid`, auditoria `refused_signature` (sem `start`).
- **Não prova** que o usuário quis aquele comando (continua sendo confirmação/perfil/política locais) e **não** protege de um gateway que tenha a chave.
  Protege de: adulteração no caminho (proxy/TLS terminado fora), banco de ops paradas alterado, replay, comando destinado a outra máquina.

Controle do desktop (screenshot, mouse e teclado): ver [satellite-desktop.md](satellite-desktop.md).
