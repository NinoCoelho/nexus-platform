# Satélite em servidores — guia de configuração

Manual prático para quem **opera** o Nexus Platform e precisa instalar, parear, configurar, proteger, atualizar e
diagnosticar o satélite em servidores Linux sem tela (ex.: VMs Oracle Cloud ARM/x86 alcançadas por Tailscale).
Não substitui os contratos: a arquitetura está em [satellite.md](satellite.md), o protocolo em
[bridge-protocol.md](bridge-protocol.md), a classificação das tools em [tools-classification.md](tools-classification.md).
Aqui está o caminho ordenado e copiável.

> **Convenções.** Todos os nomes de máquina, usuários e códigos abaixo são **placeholders**: `gw.exemplo.ts.net`
> (gateway), `a1.exemplo.ts.net` (servidor onde roda o satélite), `opc` (usuário SSH), `<CÓDIGO>` (código de
> pareamento), `<DEVICE_ID>`. Trechos marcados **a confirmar** não puderam ser verificados no código ou nos docs.
> Onde o código e a documentação divergem, vale o código e a divergência é anotada.

## Sumário

1. [Visão geral](#1-visão-geral)
2. [Pré-requisitos e topologia](#2-pré-requisitos-e-topologia)
3. [Lado do gateway e do worker (fazer primeiro)](#3-lado-do-gateway-e-do-worker-fazer-primeiro)
4. [Instalação passo a passo](#4-instalação-passo-a-passo)
5. [Configuração do satélite](#5-configuração-do-satélite)
6. [Vários satélites: alias, tags, padrão e alvo](#6-vários-satélites-alias-tags-padrão-e-alvo)
7. [Segurança](#7-segurança)
8. [Atualização e rollback](#8-atualização-e-rollback)
9. [Sensores e hooks](#9-sensores-e-hooks)
10. [Troubleshooting](#10-troubleshooting)
11. [Checklists](#11-checklists)
12. [Decisões e limitações conhecidas](#12-decisões-e-limitações-conhecidas)
13. [Fontes](#13-fontes)

---

## 1. Visão geral

O **satélite** é um processo (`nexus-satellite`) que roda **na máquina do usuário** e deixa o agente do Nexus Platform
executar coisas ali: comandos de terminal, arquivos, jobs de longa duração, diagnósticos de rede e de sistema, e (só
com Chrome instalado) navegador. O processo abre **uma única conexão de saída** (`wss://<gateway>/relay/ws`); não
escuta porta nenhuma (exceto o receptor HTTP de hooks, opcional e desligado por padrão — ver [§9](#9-sensores-e-hooks)).

```
 agente (worker) ──HTTP interno──▶ gateway ──WebSocket (relay, iniciado pelo satélite)──▶ nexus-satellite
 tools-stub (terminal, filesystem,   resolve o alvo (alias/padrão),                        confere assinatura, perfil,
 net_check, sys_check, ...)          assina e despacha o tool_call                         pastas liberadas e política
```

### Desktop (macOS) × servidor (Linux headless)

| aspecto | app desktop (macOS) | servidor (Linux, `--headless`) |
|---|---|---|
| interface | janela + bandeja + assistente inicial | nenhuma; estado em `journalctl` (linhas `PAIRED`, `SIGNED`, `STATE …`) |
| binário | `.dmg` (Tauri) | `.tar.gz` **CLI puro** (CI compila com `--no-default-features`: sem Tauri/GTK/WebKit) |
| pareamento | link `nexusplatform://pair?...` + clique de confirmação | código no env/flag (`NEXUS_SATELLITE_CODE`) ou `install.sh --code` |
| token do dispositivo | Keychain | arquivo `device-token.json` (0600) com `--persist-token`; só memória se nenhuma flag |
| confirmação local | janela pergunta o que altera algo | **ninguém para responder**: use perfil `autonomous` (sem confirmar, dentro da política) ou `observer` (só leitura) |
| perfil padrão | `interactive` | `install.sh` usa `observer` (só leitura) |
| browser / login em site | Chrome com perfil dedicado | exige Chrome instalado no servidor (normalmente não há) |
| início com o sistema | LaunchAgent | unit systemd gerada pelo `install.sh` |
| atualização | trocar o app | rodar o `install.sh` de novo (ver [§8](#8-atualização-e-rollback)) |

O que o satélite acrescenta a um servidor: `terminal` e `terminal_job` **no próprio host** (com o `$SHELL` do
usuário do serviço), `filesystem` dentro de pastas liberadas, `net_check` e `sys_check` (somente leitura), sensores
locais e hooks para workflows ([§9](#9-sensores-e-hooks)).

Como o agente chega lá: o worker só registra as tools que o gateway liberou em `[workers] bridge_tools`
([§3](#3-lado-do-gateway-e-do-worker-fazer-primeiro)); cada chamada vai ao gateway, que escolhe o **dispositivo** pelo
`target` (alias), pelo único conectado ou pelo marcado como **padrão** ([§6](#6-vários-satélites-alias-tags-padrão-e-alvo)).

---

## 2. Pré-requisitos e topologia

| item | requisito |
|---|---|
| SO do servidor | Linux. O `install.sh` recusa outros (`este instalador é só para Linux`). Windows não é suportado. |
| arquitetura | `x86_64` ou `aarch64` (Ampere/Oracle ARM). Outras: `arquitetura não suportada`. |
| libc | binários compilados em Ubuntu 22.04 (glibc ≥ 2.35, segundo o CI e [satellite.md](satellite.md) §8). Oracle Linux/EL9 (glibc 2.34): **a confirmar**. |
| libs de runtime | o binário Linux publicado é CLI puro (só libc). O `install.sh` e o `satellite/README.md` ainda mandam instalar GTK/WebKit — **divergência**: vale o CI, que falha o build se o binário ligar GTK/WebKit. |
| utilitários | `curl`, `tar`, `sha256sum` (o instalador aborta sem eles); `systemd` para o serviço (senão use `--no-service`). |
| rede | o servidor precisa **alcançar o gateway** (HTTP(S) para `/satellite/pair`, `/relay/*`, `/download/satellite/*` e WebSocket em `/relay/ws`). Nada precisa alcançar o servidor. |
| endereço do gateway | HTTPS em qualquer lugar; **HTTP puro só** em loopback e na tailnet (`*.ts.net` ou IP `100.64.0.0/10`). Fora disso: `TLS obrigatório fora de loopback: use https://`. |
| relógio | NTP ativo: a assinatura dos comandos tolera 120 s de diferença ([§7](#7-segurança)). |

Porta do gateway: `18900` por padrão (`scripts/nexus.sh --port`), escutando em `0.0.0.0` (`--host`). Com Tailscale, use o nome
MagicDNS, ex.: `http://gw.exemplo.ts.net:18900`. Atrás de proxy reverso, o proxy precisa repassar o upgrade de WebSocket de `/relay/ws`.

> O convite de pareamento usa como endereço o `[server] public_url` do `platform.toml` (ou `NEXUS_PLATFORM_PUBLIC_URL`);
> sem isso, a origem da requisição (respeita `X-Forwarded-*`). Se o comando que a UI mostra traz o host errado, ajuste `public_url`.

---

## 3. Lado do gateway e do worker (fazer primeiro)

Sem isto o pareamento nem começa: `POST /api/satellite/pair-code` devolve **403 `satellite_not_enabled`** quando
`bridge_tools` está vazio ou o grupo do usuário tem `can_satellite: false`.

### 3.1 `[workers] bridge_tools` no `platform.toml`

O arquivo fica em `<NEXUS_PLATFORM_HOME>/platform.toml` (padrão `~/.nexus-platform/`). A chave é uma **string separada
por vírgulas**:

```toml
[workers]
# tudo que o satélite de servidor pode fazer pelo agente:
bridge_tools = "terminal,terminal_job,filesystem,net_check,sys_check"
```

O worker lê a lista em `NEXUS_PLATFORM_BRIDGE_TOOLS` **no spawn**. Tool fora da lista = **não é registrada** no worker
(segurança por ausência física): o agente nem a vê, e o catálogo que o gateway manda ao satélite também não a inclui
(o satélite responde `unknown_tool` — "fora do catálogo deste device").

| nome em `bridge_tools` | o que registra no worker | observações |
|---|---|---|
| `terminal` | stub `terminal` | roda no satélite; com nenhum satélite conectado e grupo com `can_server_terminal`, cai no sandbox do servidor ([server-terminal.md](server-terminal.md)) |
| `terminal_job` | stub `terminal_job` (start/list/logs/stop…) | também registrada quando o grupo tem jobs no sandbox; satélite conectado sempre vence |
| `filesystem` | stub `filesystem` (`read`/`write`/`list`/`stat`) | só dentro das pastas liberadas no satélite |
| `net_check` | `net_check` (`tcp`, `http`, `ping`, `dns`; até 10 `targets`) | somente leitura; roda também em `observer` |
| `sys_check` | `sys_check` (`uptime`, `cpu`, `memory`, `disk`, `top`, `all`) | somente leitura; roda também em `observer` |
| `browser` | stub `browser` (CDP) | precisa de Chrome no host |
| `agent_delegate`, `delegate_status`, `site_credentials`, `acp_call` | stubs correspondentes (via `strip_machine_tools`) | `site_credentials` precisa de browser; delegate precisa das CLIs (`claude`, `codex`…) instaladas |
| `page` | stub `page` | **não** vai ao satélite: usa a extensão Chrome ([chrome-extension.md](chrome-extension.md)) |
| `list_devices` | — (não se lista) | registrada **automaticamente** quando `bridge_tools` contém qualquer um de `terminal`, `filesystem`, `browser`, `net_check`, `sys_check` |

Consequências práticas:

- `list_devices` **só existe** se uma dessas cinco tools estiver na lista. Só `terminal_job`, sozinha, não a registra.
- Skills como `service-health` precisam de `net_check` **e** `sys_check` no bridge; sem elas a skill não consegue
  diagnosticar nada.
- Mudar `bridge_tools` exige **reiniciar o gateway** (o env do worker é fixado no spawn):

```bash
# no host do gateway (raiz do checkout do nexus-platform)
scripts/nexus.sh restart      # stop = gateway + TODOS os workers; start espera /auth/status ficar saudável
scripts/nexus.sh status
```

### 3.2 Permissão do grupo (`can_satellite`)

`can_satellite` é uma flag do plano/grupo; **ausente = permitido**, `false` bloqueia. Com `false`:

- o convite de pareamento é recusado (`satellite_not_enabled`);
- o worker perde os stubs exclusivos do satélite (`filesystem`, `net_check`, `sys_check`) e `terminal_job` (esta só
  permanece se o sandbox do servidor a oferece); `terminal`/`browser` continuam registradas no worker, mas o gateway
  recusa a chamada (403 `satellite_not_enabled`);
- um refresh de token também falha (`refresh_invalid`) para dispositivos já pareados.

Outras flags só tocam satélites indiretamente: `can_workflows` (hooks e sensores só viram workflow se o grupo a tem —
[§9](#9-sensores-e-hooks)) e `can_server_terminal` (fallback para o sandbox quando não há satélite).

### 3.3 Variáveis do gateway que afetam satélites

| variável | padrão | efeito |
|---|---|---|
| `NEXUS_PLATFORM_SATELLITE_MIN_VERSION` | `0.1.0` | versão mínima do app; abaixo disso o satélite entra em "atualização necessária" |
| `NEXUS_SATELLITE_ACCESS_TTL_S` | `900` | validade do access token do dispositivo |
| `NEXUS_SATELLITE_REFRESH_TTL_S` | `7776000` (90 dias) | validade do refresh (renovada a cada rotação) |
| `NEXUS_SATELLITE_REFRESH_GRACE_S` | `60` | janela em que o refresh anterior ainda é aceito |
| `NEXUS_PLATFORM_HOME` | `~/.nexus-platform` | dados do gateway, incl. `satellite-dist/` e `relay-signing.key` |

---

## 4. Instalação passo a passo

### 4.1 Publicar os binários no gateway (uma vez por release)

O gateway só serve o que estiver em `<NEXUS_PLATFORM_HOME>/satellite-dist/` (e o `install.sh` do próprio checkout).
Veja [§8.2](#82-publicar-uma-versão-no-gateway) para o `publish.sh`. Para conferir o que o gateway publica:

```bash
curl -fsS http://gw.exemplo.ts.net:18900/api/satellite/download   # lista arquivos, versão mais nova e min_app_version
curl -fsS http://gw.exemplo.ts.net:18900/relay/version             # {min_app_version, latest_app_version, supported_protocol_versions}
```

Esperado: um `nexus-satellite-<versão>-linux-x86_64.tar.gz` e um `...-linux-aarch64.tar.gz` (nomes exatos que o
instalador procura). Se faltar o da arquitetura do servidor: `o gateway não publica binário Linux <arch>`.

### 4.2 Gerar o código de pareamento

Na web: **Configurações → Dispositivos → Conectar computador**. A web **pede a senha de novo**; em seguida gera um
código `XXXX-XXXX` (8 caracteres, uso único, **vale 10 min**, no máximo 3 ativos por conta) e mostra o comando pronto.
No mesmo diálogo dá para já escolher **nome para o agente (alias)**, **etiquetas** e "usar como padrão" — vale a pena,
porque o nome padrão em servidor costuma ser ruim (ver [§6](#6-vários-satélites-alias-tags-padrão-e-alvo)).

### 4.3 Instalar com o `install.sh` (caminho recomendado)

```bash
# no servidor (como usuário com sudo), com o código de ~10 min
curl -fsSL http://gw.exemplo.ts.net:18900/download/satellite/install.sh \
  | sudo sh -s -- --server http://gw.exemplo.ts.net:18900 --code <CÓDIGO> \
      --profile observer
```

Para o código não aparecer em `ps`, passe-o por variável de ambiente (o script a lê e a repassa ao binário por env, nunca por argv):

```bash
curl -fsSL http://gw.exemplo.ts.net:18900/download/satellite/install.sh \
  | sudo NEXUS_SATELLITE_CODE='<CÓDIGO>' sh -s -- --server http://gw.exemplo.ts.net:18900
```

**O que o script faz, exatamente** (na ordem):

1. exige Linux e root; valida `--profile` (`observer|interactive|autonomous`) e a arquitetura;
2. consulta `GET <server>/api/satellite/download`, escolhe o `.tar.gz` mais novo da sua arquitetura (ou o de `--version`);
3. baixa e **confere o SHA-256** contra o cabeçalho `X-Content-SHA256` do gateway (com `--from URL` exige `--sha256`);
4. extrai, checa bibliotecas com `ldd` (aborta listando o que falta);
5. se já havia serviço, **para** o serviço; instala o binário em `/usr/local/bin/nexus-satellite` (0755);
6. cria o usuário de sistema `nexus-satellite` (shell `/bin/bash`, home `/var/lib/nexus-satellite`), adiciona a `--groups` se pedido,
   cria `/var/lib/nexus-satellite` (0700);
7. **pareia** (só se não existir `device-token.json`): roda o binário como esse usuário, espera a linha `PAIRED` (até 40 s) e encerra;
8. **reescreve** `/etc/systemd/system/nexus-satellite.service`, `daemon-reload`, `enable --now`, e confere `is-active`.

Opções do `install.sh`:

| opção | padrão | efeito |
|---|---|---|
| `--server URL` | — (obrigatória) | gateway |
| `--code CÓDIGO` / env `NEXUS_SATELLITE_CODE` | — | obrigatório só na 1ª instalação (sem `device-token.json`) |
| `--profile P` | `observer` | `observer` \| `interactive` \| `autonomous` (`edge` **não** é aceito aqui) |
| `--allow-dir DIR` | nenhuma | pasta liberada ao agente; **repetível** |
| `--policy FILE` | — | política de comandos do perfil autônomo (falha fechada se inválida) |
| `--user NOME` | `nexus-satellite` | usuário do serviço (criado se não existir) |
| `--groups g1,g2` | — | grupos extras (ex.: `docker`) |
| `--version X.Y.Z` | a mais nova | versão exata (também serve para rollback) |
| `--from URL --sha256 HEX` | — | baixar o `.tar.gz` de outro lugar (hash obrigatório) |
| `--no-service` | — | instala só o binário |
| `--uninstall [--purge]` | — | remove serviço e binário; `--purge` apaga `/var/lib/nexus-satellite`. **Não revoga** o dispositivo no gateway |

> **Cuidado ao reexecutar.** O script **reescreve a unit** com as flags da execução atual. Rodar de novo sem
> `--profile autonomous --allow-dir ... --policy ...` volta o serviço para `observer`. Ao atualizar, repita as mesmas opções.
> Customizações devem ir em drop-in (`systemctl edit nexus-satellite`), nunca no arquivo da unit.

### 4.4 Serviço systemd

A unit **gerada pelo `install.sh`** (ele a reescreve a cada execução):

```ini
# /etc/systemd/system/nexus-satellite.service
[Unit]
Description=Nexus Satélite (tool host local do Nexus Platform)
After=network-online.target
Wants=network-online.target

[Service]
User=nexus-satellite
ExecStart=/usr/local/bin/nexus-satellite --headless --data-dir /var/lib/nexus-satellite --persist-token --profile observer
Restart=always
RestartSec=5
NoNewPrivileges=yes
Environment=NEXUS_SATELLITE_STDERR=1

[Install]
WantedBy=multi-user.target
```

Com `--profile autonomous --allow-dir /srv --policy /etc/nexus/policy.json`, o `ExecStart` ganha
`--allow-dir /srv ... --policy /etc/nexus/policy.json` depois de `--profile autonomous`. O `--server` **não** vai na unit: depois do
pareamento ele fica em `settings.json`. O usuário do serviço precisa conseguir **ler** o arquivo de `--policy`.

Para instalar o binário sem o script (`--no-service`, NAS, imagem própria), use a mesma unit e faça o pareamento à mão:

```bash
sudo useradd --system --home-dir /var/lib/nexus-satellite --shell /bin/bash nexus-satellite
sudo install -d -m 0700 -o nexus-satellite /var/lib/nexus-satellite
# 1ª vez: pareia e fica rodando; aguarde a linha "PAIRED device_id=..." e então Ctrl+C
sudo -u nexus-satellite env NEXUS_SATELLITE_CODE='<CÓDIGO>' \
  /usr/local/bin/nexus-satellite --headless --server http://gw.exemplo.ts.net:18900 \
  --data-dir /var/lib/nexus-satellite --persist-token --profile observer
```

Unit de **usuário** (`systemctl --user`, `loginctl enable-linger`): nada no repositório a cria ou testa para o satélite
(o `scripts/nexus-updater.*` é do gateway) — **a confirmar**. Endurecimento adicional da unit (`ProtectSystem=`, `ProtectHome=`...):
**a confirmar** em teste, pois pode impedir o acesso às pastas liberadas.

### 4.5 Verificar que apareceu online

```bash
sudo systemctl status nexus-satellite --no-pager
sudo journalctl -u nexus-satellite -n 30 --no-pager      # espere: PAIRED (só na 1ª vez), SIGNED mode=Auto pinned=<kid>, STATE connected
sudo -u nexus-satellite tail -n 20 /var/lib/nexus-satellite/logs/satellite.log
/usr/local/bin/nexus-satellite --version                  # "nexus-satellite X.Y.Z"
```

- **UI:** Configurações → Dispositivos mostra "Conectado agora", perfil (`observador`/`autônomo`/`interativo`/`borda`) e as
  marcas "só leitura"/"sem supervisão".
- **API:** `GET /api/satellite/devices` (com o login da conta) devolve `online`, `last_seen`, `tools`, `allowed_roots`, `profile`.
- **Pelo agente** (precisa de `list_devices` registrada — [§3.1](#31-workers-bridge_tools-no-platformtoml)): peça "liste meus
  computadores". Em seguida um teste de ponta a ponta: "rode `sys_check` com `action=all` em `<alias>`" e
  "`net_check` `tcp` em `gw.exemplo.ts.net:18900` a partir de `<alias>`".

---

## 5. Configuração do satélite

### 5.1 Perfis

Definidos **localmente** pelo dono da máquina (o servidor nunca altera):

| `--profile` | equivale a | comportamento |
|---|---|---|
| `observer` | `--read-only` | só consultas: leitura de arquivos (`read`/`list`/`stat`), `net_check`, `sys_check`, `delegate_status`, jobs `list`/`logs`. Recusa `terminal`, escrita, `terminal_job start`, browser (`read_only_device`) |
| `interactive` | `--attended --read-write` | operações que alteram algo pedem confirmação **local** — em servidor sem tela ninguém responde ([§10](#10-troubleshooting)) |
| `autonomous` | `--unattended` | roda sem confirmar **dentro das pastas liberadas e da política**; exige ao menos um `--allow-dir` (senão `exit 2`) |
| `edge` | `read_only` + `edge` | máquina exposta à internet que **só recebe hooks**: anuncia zero tools e recusa todas (`edge_device`). Não é aceito pelo `install.sh` |

`--read-only`/`--read-write` e `--unattended`/`--attended` valem **por cima** de `--profile`. `--read-only` combina com
`--unattended`. O estado efetivo mostrado na UI vem do `hello`: `edge` > `observer` (se `read_only`) > `autonomous` > `interactive`.

### 5.2 Pastas liberadas (`--allow-dir`)

O agente só enxerga o que estiver dentro delas (`filesystem`, `cwd` do `terminal`, alvos de sensores `file`). O primeiro
diretório da lista é o `cwd` padrão. Regras verificadas: caminhos são canonicalizados (`..` e symlinks que escapam são
recusados: `caminho fora das pastas liberadas`); pasta **inexistente** é descartada em silêncio; sem nenhuma pasta:
`nenhuma pasta liberada`; a **pasta de dados do próprio satélite** (`--data-dir`) é sempre proibida, mesmo dentro de uma raiz.

### 5.3 Política de comandos do perfil autônomo (`--policy` / `policy.json`)

Só é avaliada com `unattended`. Arquivo: o de `--policy FILE` (**exigido**: ausente ou inválido = o satélite recusa tudo) ou,
sem a flag, `<data-dir>/policy.json` (ausente = sem política: **qualquer comando dentro das pastas**, com aviso no log). É relido a cada chamada.

```json
{ "version": 1,
  "tools": ["terminal", "filesystem:read", "net_check", "sys_check"],
  "commands": { "allow": ["df -h", "uptime", "systemctl status *", "docker ps **", "tail -n * /var/log/*"],
                "deny":  ["docker ps -a"] },
  "limits": { "timeout_ms": 60000 } }
```

- `tools`: ausente = `terminal, terminal_job, filesystem, net_check, sys_check, delegate_status`. Browser, credenciais e
  `agent_delegate` precisam ser listados de propósito. `filesystem:read` libera só `read/list/stat`.
- Regras: token literal; `*` = exatamente um argumento; `**` no fim = zero ou mais; token terminado em `*` = prefixo; `deny` vence `allow`.
- O comando precisa ser "o que parece": são recusados `; & | < > ( ) { }`, `$`, crase, glob/`~` fora de aspas, `\`, quebra de linha,
  `VAR=x cmd`, `..` em argumentos, `env` na chamada, e **nunca** passam `sudo su doas pkexec sh bash zsh dash ksh csh tcsh fish env xargs eval exec source`.
- Comando fora da lista só roda se for um **script aprovado por hash**: `nexus-satellite --list-scripts`,
  `--approve-script CAMINHO` (mostra o conteúdo e o SHA-256) e `--approve-script CAMINHO --sha256 HASH`, `--revoke-script`.
  Rode com `sudo -u nexus-satellite ... --data-dir /var/lib/nexus-satellite`.
- `limits.timeout_ms` é teto do dono: o servidor não o amplia.

### 5.4 Confirmação local × sem supervisão

Mutável e ao vivo: `interactive` pergunta (sem resposta em **24 h** = recusa); `autonomous` não pergunta. **Fila offline**
(operação estacionada enquanto o satélite estava fora) **nunca** roda em `autonomous`: é recusada com `rejected_by_device`
("refaça o pedido agora"). `--no-confirm-live` desliga a confirmação estrita local; `--auto-approve` aprova **tudo** (só testes — **nunca em servidor**).

### 5.5 A lista de tools que o satélite anuncia

O `hello` traz `capabilities` fixas: `terminal, terminal_job, filesystem, agent_delegate, delegate_status, site_credentials,
site_credential_fill, browser, net_check, sys_check` (vazia no perfil `edge`). **Não há flag para estreitá-la.** O que de fato
vale é a interseção de: (1) `bridge_tools` no gateway ([§3.1](#31-workers-bridge_tools-no-platformtoml)) — define o catálogo; (2) o perfil
(`observer` só leitura); (3) `tools` do `policy.json` no autônomo. Para um servidor só de monitoramento: `bridge_tools = "net_check,sys_check"` e/ou `--profile observer`.

### 5.6 Browser e credenciais de site

Dependem de **Chrome no host** (perfil dedicado, porta de debug só em 127.0.0.1). Sem ele: `Chrome não encontrado: instale-o ou defina o caminho em Configurações`
(chave `chrome_path` do `settings.json`; `NEXUS_SATELLITE_CHROME_HEADLESS=1` abre com `--headless=new`). Na prática é um recurso de desktop; num servidor, deixe `browser`/`site_credentials` fora de `bridge_tools`.

### 5.7 Referência: flags, env vars, arquivos e chaves

Flags do modo `--headless` (`nexus-satellite --headless ...`):

| flag | padrão | efeito |
|---|---|---|
| `--server URL` | `settings.json` | gateway (com `--code` faz o pareamento) |
| `--code CÓDIGO` | env `NEXUS_SATELLITE_CODE` | código de pareamento (prefira o env: não aparece em `ps`) |
| `--data-dir DIR` | `$NEXUS_SATELLITE_DATA_DIR`, senão `$XDG_DATA_HOME/nexus-satellite`, senão `~/.local/share/nexus-satellite` | estado, token, logs, auditoria |
| `--persist-token` | desligado | token em `<data-dir>/device-token.json` (0600); **necessário** para reconectar após reinício |
| `--keychain` | desligado | token no Keychain (desktop); **não** combina com `--persist-token` (`exit 2`) |
| `--profile P` | o salvo em `settings.json` | `interactive` \| `autonomous` \| `observer` \| `edge` (outro valor: `exit 2`) |
| `--read-only` / `--read-write` | — | liga/desliga só leitura |
| `--unattended` / `--attended` | — | liga/desliga o modo sem supervisão (exige `--allow-dir`) |
| `--allow-dir DIR` | o salvo | repetível; **substitui** a lista salva quando presente |
| `--policy FILE` | `<data-dir>/policy.json` | política de comandos; inválida = `exit 2` na partida |
| `--require-signed` / `--allow-unsigned` / `--signed-auto` | `--signed-auto` (`Auto`) | exigir assinatura sempre / nunca verificar (aviso no log) / exigir quando houver chave fixada; os dois primeiros juntos = `exit 2` |
| `--no-confirm-live` | — | desliga a confirmação local estrita |
| `--auto-approve` | — | aprova toda confirmação sem perguntar (**só testes**) |

Outros comandos do binário (não sobem o daemon): `--version`/`-V`, `hook send|list|secret`, `sensor list|check`, `--list-scripts`,
`--approve-script`, `--revoke-script`. `--help` **não existe** no modo headless.

| env | efeito |
|---|---|
| `NEXUS_SATELLITE_CODE` | código de pareamento |
| `NEXUS_SATELLITE_DATA_DIR` | diretório de dados (todos os subcomandos o respeitam; senão passe `--data-dir`) |
| `NEXUS_SATELLITE_STDERR` | se definida, o log também vai para o stderr (a unit gerada a define → `journalctl`) |
| `NEXUS_SATELLITE_CHROME_HEADLESS` | Chrome do `browser` com `--headless=new` |
| `NEXUS_SATELLITE_AUTH_RECHECK_SECS` | intervalo da re-checagem do token (padrão 60; existe para testes) |
| `SHELL` | shell do `terminal` (`$SHELL -l -c "<comando>"`; padrão `/bin/zsh` se vazio) |

Arquivos em `<data-dir>` (padrão do instalador: `/var/lib/nexus-satellite`, dono `nexus-satellite`, 0700):

| arquivo | conteúdo |
|---|---|
| `device-token.json` | credencial (access+refresh) por servidor, 0600 — **segredo** |
| `settings.json` | configuração sem segredos (chaves abaixo) |
| `logs/satellite.log` (+`.1`) | log redigido (na partida, se passar de 5 MiB vira `.1`) |
| `audit.log` (+`.1`…`.5`) | auditoria JSONL de tudo que foi decidido/executado, 0600, rotaciona a 10 MiB |
| `policy.json` | política de comandos (opcional) |
| `scripts.json`, `approved/` | scripts aprovados por hash |
| `jobs/` | jobs do `terminal_job` |
| `sensors.json` | sensores (opcional) |
| `hooks/outbox`, `hooks/rejected`, `hooks/receiver.json` | spool e receptor de hooks |

Chaves de `settings.json` relevantes em servidor: `server`, `device_id`, `device_name`, `allowed_dirs`, `trusted_dirs`,
`confirm_live_mutable` (true), `unattended` (false), `read_only` (false), `edge` (false), `policy_path`, `device_alias`, `server_key`
(chave pública do gateway fixada), `signed` (`auto`|`required`|`off`), `paused` (false), `chrome_path`, `delegate_agents`
(`claude -p {task}`, `codex exec {task}`, `opencode run {task}`), `max_concurrent_calls` (8 — **não é lida pelo código**, ver [§12](#12-decisões-e-limitações-conhecidas)).
As flags de partida são gravadas aqui no pareamento e valem de novo no próximo start; as chaves só de GUI (`autostart`, `lang`, `onboarded`...) não importam em servidor.

---

## 6. Vários satélites: alias, tags, padrão e alvo

- Cada pareamento cria um **dispositivo** (`dev-…`) com **alias** único por conta (slug `a-z0-9-` até 32 caracteres; `server` é reservado).
  Sem alias no convite, o alias vem do **nome do dispositivo**: no Linux o nome é `$HOSTNAME` se existir no ambiente, senão "Este computador"
  / "This computer" — em serviço systemd `$HOSTNAME` costuma não existir (**a confirmar**), então **defina o alias no convite ou depois em Dispositivos**.
- **Etiquetas** (até 12) e **padrão** também se editam em Configurações → Dispositivos (`PATCH /api/satellite/devices/<DEVICE_ID>`). O **primeiro** satélite da conta vira o padrão.
- O agente descobre as máquinas com `list_devices` (alias, tags, SO, hostname, online, padrão; nunca o `device_id`) e escolhe com o parâmetro `target`.
- Resolução do alvo (gateway): `target` informado → precisa ser alias/`device_id` da conta e estar online (`target_offline` 409, `target_not_found` 404);
  sem `target` → um único online é usado; vários online → o **padrão**, senão `ambiguous_target` (409, com a lista de aliases). `target: "server"` = sandbox do gateway (só `terminal`/`terminal_job`).
- Sem satélite online: `terminal` cai no sandbox (se o grupo permite) ou fica **estacionada** até 24 h (`device_offline`), conforme [pending-ops.md](pending-ops.md).
- Dica de convenção: alias por função (`srv-prod`, `srv-db`) e tags por papel (`servidor`, `oracle`, `arm`).

---

## 7. Segurança

**Desenho.** Conexão só de saída; token por dispositivo guardado como hash no gateway; todo `tool_call` é **assinado** (Ed25519, Tier C) e o
satélite confere assinatura, destino (`device_id`), frescor (±120 s), nonce (anti-replay) e argumentos antes de qualquer decisão local.
A chave pública do gateway é **fixada (pin) no pareamento**; trocar de chave exige parear de novo. Modo `Auto` (padrão) exige assinatura assim que há
pin; `--require-signed` exige sempre (recomendado em servidor); `--allow-unsigned` desliga.

**Somente leitura por desenho:** `sys_check` (nunca lê linha de comando nem variáveis de ambiente de processos; `top` devolve só nome e pid) e `net_check`
(`tcp`/`http`/`ping`/`dns`, sem alterar nada). Rodam em `observer`.

**Camadas locais, em ordem:** estado de atualização → assinatura → catálogo → `edge` → só leitura → política (autônomo) → confirmação/fila →
**auditoria write-ahead** (em `unattended`, se o `audit.log` não puder ser gravado, a chamada não executa) → execução com timeout e cancelamento. O `mutable` que vem do servidor
nunca afrouxa a classificação local.

**O que um satélite de servidor comprometido PODE:** tudo que o perfil e a política permitirem no usuário do serviço — em `autonomous` sem
política, qualquer comando como `nexus-satellite` dentro das pastas; ler o `device-token.json` e se passar pelo dispositivo; reportar dados falsos.
**NÃO pode:** ler a pasta de dados via tools do agente (negada), sair das pastas liberadas por `..`/symlink, escalar com `sudo` (`NoNewPrivileges=yes`; `sudo` é recusado pela política), ver segredos de
outros usuários da plataforma, nem emitir comandos para outros satélites. Um **gateway** comprometido tem a chave de assinatura: o Tier C não o substitui
(a defesa é perfil + política locais).

**Hardening recomendado para servidores:**

1. `--profile observer` por padrão; suba para `autonomous` só onde necessário, **sempre com `--policy`** e `--allow-dir` mínimas.
2. `--require-signed` na unit (drop-in) — sem chave fixada o satélite recusa tudo, em vez de aceitar sem assinatura.
3. Política com allowlist estrita; evite `**` e executáveis dentro de pastas que o agente consegue escrever (o satélite avisa na partida).
4. Mantenha o usuário `nexus-satellite` sem sudo e fora de grupos poderosos (`docker` equivale a root — use `--groups docker` só sabendo disso).
5. NTP ligado; backup **não** do `device-token.json` e **nunca clone a VM/disco depois do pareamento**: dois processos com o mesmo refresh token brigam e a apresentação de um refresh antigo fora da janela de 60 s **revoga o dispositivo** (sinal de token clonado).
6. Gateway por Tailscale/HTTPS; não exponha o relay sem TLS fora da tailnet.
7. Hooks HTTP (modo B): bind em loopback ou TLS + `allow_ips`; perfil `edge` para máquinas expostas.

**Revogação.** Configurações → Dispositivos → **Revogar** (`DELETE /api/satellite/devices/<DEVICE_ID>`): o gateway marca o dispositivo, fecha o WebSocket
com código `4401` e o satélite volta a "não pareado", apagando o token local. Depois disso o processo **continua rodando ocioso** (systemd não o reinicia); para reutilizar a máquina, gere novo código e pareie.
Desinstalar (`--uninstall`) **não** revoga: revogue na web. Auditoria local para investigar: `sudo less /var/lib/nexus-satellite/audit.log`.

---

## 8. Atualização e rollback

### 8.1 Como o satélite fica sabendo de versões

- **Mínima obrigatória:** o gateway envia `min_app_version` no `hello_ack` (e `GET /relay/version`). Se `app_version` < mínima, o satélite entra em
  **"atualização necessária"** (`upgrade_required`), recusa as chamadas e tenta de novo a cada 120 s.
- **Mais recente:** `latest_app_version` (maior versão presente nos nomes de arquivo em `satellite-dist/`) é só **informativa** (card da web, `publish.sh`).
- **Não há auto-update**: o satélite não consulta `/relay/version` nem baixa binários. Atualizar é uma ação do operador.

### 8.2 Publicar uma versão no gateway

Depois de empurrar a tag `satellite-vX.Y.Z` e o CI anexar os `.tar.gz` Linux ao release, **na máquina do gateway** (precisa de `gh` autenticado):

```bash
export NEXUS_PLATFORM_DATA_DIR=~/.nexus-platform           # onde está satellite-dist/ (atenção: o publish.sh usa este nome; o gateway usa NEXUS_PLATFORM_HOME)
export NEXUS_PLATFORM_GATEWAY=http://127.0.0.1:18900       # para a conferência final
satellite/scripts/publish.sh --no-mac 0.2.1                # sem --no-mac também compila e anexa o DMG (exige macOS)
```

O script espera os 2 binários Linux, baixa, **confere os `.sha256`**, copia para `satellite-dist/`, poda mantendo as **2 versões mais novas** (`--keep N`) e
confirma que `/relay/version` anuncia a versão (senão sai com erro). Sem publicar, o `install.sh` continua instalando a versão antiga.

### 8.3 Atualizar um satélite de servidor

```bash
# Caminho A (recomendado): reexecutar o instalador — para o serviço, troca o binário, reinicia; sem novo código.
# REPITA as opções originais (--profile, --allow-dir, --policy, --groups), pois a unit é reescrita.
curl -fsSL http://gw.exemplo.ts.net:18900/download/satellite/install.sh \
  | sudo sh -s -- --server http://gw.exemplo.ts.net:18900 --profile autonomous --allow-dir /srv --policy /etc/nexus/policy.json

# Caminho B (manual): troca só o binário e mantém a unit como está.
sudo systemctl stop nexus-satellite
sudo install -m 0755 /caminho/do/novo/nexus-satellite /usr/local/bin/nexus-satellite
sudo systemctl start nexus-satellite

# verificar
/usr/local/bin/nexus-satellite --version
sudo journalctl -u nexus-satellite -n 15 --no-pager      # STATE connected
```

Depois confira em Dispositivos que o satélite voltou `online` e que a versão do `hello` não está abaixo de `min_app_version`.

### 8.4 Rollback

Reinstale a versão anterior, **desde que ainda esteja em `satellite-dist/`** (a poda guarda 2) e **não seja menor que `min_app_version`**:

```bash
curl -fsSL http://gw.exemplo.ts.net:18900/download/satellite/install.sh \
  | sudo sh -s -- --server http://gw.exemplo.ts.net:18900 --version 0.2.0 --profile observer
```

Alternativa sem o gateway: guarde o binário antigo antes de trocar (`sudo cp /usr/local/bin/nexus-satellite /root/nexus-satellite.prev`)
e restaure com `stop` → `install` → `start`. O pareamento (`device-token.json`) não muda.

---

## 9. Sensores e hooks

O satélite pode alimentar workflows do dono sem abrir porta de entrada. Detalhes em [satellite-hooks.md](satellite-hooks.md) e
[satellite-sensors.md](satellite-sensors.md); ambos exigem o grupo com **`can_workflows`**.

Em servidor, o que muda é o **usuário e o diretório de dados**: o daemon roda como `nexus-satellite` com `--data-dir /var/lib/nexus-satellite`; os subcomandos
precisam do mesmo diretório (senão gravam no `~` do usuário que digitou):

```bash
sudo -u nexus-satellite env NEXUS_SATELLITE_DATA_DIR=/var/lib/nexus-satellite \
  nexus-satellite hook send deploy --data '{"ok":true}' --wait 10      # 0 entregue, 3 na fila, 4 rejeitado
sudo -u nexus-satellite env NEXUS_SATELLITE_DATA_DIR=/var/lib/nexus-satellite nexus-satellite hook list
```

- **Hooks (modo A, CLI):** funcionam com qualquer perfil, inclusive `observer`; o daemon entrega pelo relay.
- **Hooks (modo B, HTTP):** `nexus-satellite hook secret <nome>` cria `<data-dir>/hooks/receiver.json`; padrão `127.0.0.1:18970`; bind fora de loopback **exige TLS**; é o único caso em que o satélite escuta uma porta.
- **Sensores:** crie `<data-dir>/sensors.json` (dono `nexus-satellite`) e valide com `nexus-satellite sensor check` (como o mesmo usuário). Sensores `file` só enxergam pastas liberadas; `sys` cobre CPU/memória/disco; `net` testa TCP; `process` conta processos. O daemon recarrega o arquivo ao mudar; arquivo inválido é recusado e o anterior continua.
- Perfil **`edge`** (máquina exposta): só hooks; nenhuma tool remota. Não é gerado pelo `install.sh`: use `--no-service` + sua própria unit com `--profile edge`.

---

## 10. Troubleshooting

| sintoma | causa provável (verificada no código) | o que fazer |
|---|---|---|
| Dispositivo `offline`, `last_seen` parado | serviço parado/sem rede; o satélite reconecta com backoff 1 s → 30 s (±25 %), heartbeat de 20 s e 3 falhas = conexão morta | `systemctl status`, `journalctl -u nexus-satellite`; teste `curl <gateway>/relay/version` do servidor |
| Reconecta de 30 em 30 s, "outra instância assumiu este dispositivo" (`device_replaced`) | **dois processos com o mesmo token** (serviço + execução manual, VM clonada, dois `--data-dir` copiados). O gateway mantém a conexão mais nova e avisa a antiga, que espera 30 s e retoma, derrubando a outra | deixe **uma** instância (`pgrep -a nexus-satellite`); não copie `device-token.json`; se clonou, revogue e pareie de novo |
| Pareamento: `código inválido ou expirado — gere outro no site` | o satélite traduz 400/401/403/404/429 do `POST /satellite/pair` na mesma mensagem: código usado/expirado (10 min), `pair_code_invalid`, ou **429** `pair_rate_limited` (5 tentativas/min por IP, 40 globais) | gere outro código; espere 1 min se houve muitas tentativas |
| `não foi possível falar com <server>` | gateway inalcançável do servidor (DNS/Tailscale/firewall/porta) | `curl -v <server>/relay/version` no servidor |
| `TLS obrigatório fora de loopback: use https://` | `--server http://...` fora de loopback e da tailnet | use HTTPS ou o nome `*.ts.net` / IP `100.64.0.0/10` |
| Convite não é gerado: 403 `satellite_not_enabled` | `bridge_tools` vazio ou grupo com `can_satellite: false` | [§3](#3-lado-do-gateway-e-do-worker-fazer-primeiro) |
| 401/403 no handshake do WebSocket (`4401`) ou "este dispositivo foi revogado no servidor" | token revogado, expirado ou conta inativa; o satélite confirma com `/relay/whoami` e volta a "não pareado" | gere novo código e pareie; sem `--persist-token` o token se perde a cada reinício |
| "a credencial deste dispositivo foi revogada ou expirou: pareie de novo" | refresh recusado (401): refresh de 90 dias vencido por inatividade, ou **reuso de refresh antigo** (token clonado → dispositivo revogado) | pareie de novo; evite clonar |
| Após reiniciar pede pareamento / `settings.json tem um servidor, mas sem --keychain/--persist-token o token não persiste` (`exit 2`) | unit sem `--persist-token` | adicione `--persist-token` (o instalador já o faz) |
| "versão X abaixo do mínimo Y — atualize o app" / `upgrade_required` | `min_app_version` do gateway maior que o binário | [§8.3](#83-atualizar-um-satélite-de-servidor) |
| "o servidor exige o protocolo …; este app fala …" / `protocol_mismatch` | major do protocolo incompatível | atualizar o lado defasado |
| Agente diz que a tool não existe / `unknown_tool` ("fora do catálogo deste device") | tool ausente de `bridge_tools` (não registrada no worker) ou worker não foi respawnado depois de editar o `platform.toml` | [§3.1](#31-workers-bridge_tools-no-platformtoml) + `scripts/nexus.sh restart` |
| Agente não tem `list_devices` | nenhuma de `terminal`, `filesystem`, `browser`, `net_check`, `sys_check` em `bridge_tools` | acrescente uma delas |
| `ambiguous_target` (409) / `target_offline` / `target_not_found` | vários satélites online sem padrão / alvo desligado / alias errado | marque um padrão ou passe `target` com o alias de `list_devices` |
| `read_only_device`: "este computador está em modo só leitura…" | perfil `observer`/`--read-only` | mude o perfil conscientemente ([§5.1](#51-perfis)) e reinicie |
| `terminal` trava até "cancelado"/recusa no perfil `interactive` | a confirmação local não tem quem responda (recusa após 24 h) | use `autonomous` + política, ou `observer` |
| `command_not_allowed` / `tool_not_allowed` / `policy_invalid` | política local do autônomo: comando fora da allowlist, tool fora de `tools`, ou `--policy`/`policy.json` ausente ou inválido (falha fechada) | ajuste a política; veja o aviso `AVISO política:` na partida |
| `script_not_approved` / `script_changed` | caminho absoluto de script fora da allowlist sem aprovação por hash | `--approve-script` ([§5.3](#53-política-de-comandos-do-perfil-autônomo---policy--policyjson)) |
| `caminho fora das pastas liberadas: ...` / `nenhuma pasta liberada: adicione uma em Configurações` | `--allow-dir` ausente, inexistente (descartada) ou caminho fora | corrija `--allow-dir` (a pasta precisa existir e ser acessível ao usuário do serviço) |
| `o perfil autônomo/--unattended exige ao menos uma pasta liberada` (`exit 2`, serviço em loop de restart) | `autonomous` sem `--allow-dir` | adicione `--allow-dir` |
| `signature_invalid`: "comando recusado: assinatura expirada / com data no futuro (relógio?)" | relógio do servidor fora de ±120 s | ative NTP |
| `signature_invalid`: "assinado por uma chave diferente da fixada" | o gateway trocou/regenerou `relay-signing.key` | pareie de novo (o pin só muda assim) |
| `signature_invalid`: "chave do gateway ainda não fixada" | `--require-signed` sem pin (gateway antigo) | atualize o gateway ou use `Auto` |
| `terminal` falha de imediato (ex.: "This account is currently not available") | o `terminal` usa `$SHELL -l -c`; instalações antigas criaram o usuário com shell `nologin` e o systemd define `$SHELL` a partir dele | reinstale com o `install.sh` atual, ou `sudo usermod -s /bin/bash nexus-satellite && sudo systemctl restart nexus-satellite` |
| `timeout` / "tempo limite excedido" / gateway 504 "satellite did not respond within timeout_ms" | comando acima do `timeout_ms` (ou do teto `limits.timeout_ms`), ou satélite caiu no meio | use `terminal_job` para tarefas longas; veja o log |
| `Chrome não encontrado...` | `browser` sem Chrome no host | não exponha `browser` em servidor |
| `binário CLI (sem GUI): use --headless --server URL [--code CÓDIGO]` | executou sem `--headless` | use a unit gerada |
| `não consegui falar com <server>` / `o gateway não publica binário Linux <arch>` no instalador | gateway fora do ar ou sem `.tar.gz` da arquitetura | [§4.1](#41-publicar-os-binários-no-gateway-uma-vez-por-release) |
| `hash diferente do esperado` / `o gateway não informou o hash do arquivo` | download corrompido/interceptado, ou arquivo servido sem `X-Content-SHA256` | repita; confira `satellite-dist/` |
| `pareamento falhou (código expirado ou já usado? gere outro)` no instalador | idem pareamento acima; o instalador mostra o log do binário | gere outro código |
| Trocou de `edge` para outro perfil e nada muda | `--profile` não zera `edge`, que fica salvo em `settings.json` | edite `edge` para `false` com o serviço parado ([§12](#12-decisões-e-limitações-conhecidas)) |

Logs úteis: `journalctl -u nexus-satellite -f` (stdout: `PAIRED`, `POLICY`, `SIGNED`, `STATE`; stderr com `NEXUS_SATELLITE_STDERR=1`),
`<data-dir>/logs/satellite.log`, `<data-dir>/audit.log`.

---

## 11. Checklists

### 11.1 Novo servidor em 10 passos

1. **Gateway:** `bridge_tools` com as tools desejadas (ex.: `"terminal,terminal_job,filesystem,net_check,sys_check"`) e `scripts/nexus.sh restart`.
2. **Grupo** do usuário sem `can_satellite: false` (e `can_workflows` se for usar hooks/sensores).
3. **Binários publicados:** `GET /api/satellite/download` lista `linux-<arch>.tar.gz` do servidor (senão `publish.sh`).
4. **Servidor:** `curl`, `tar`, `sha256sum`, systemd e NTP; arquitetura `x86_64`/`aarch64`; alcança o gateway (`curl <gateway>/relay/version`).
5. **Web:** Configurações → Dispositivos → Conectar computador; confirme a senha; defina alias/tags/padrão; copie o comando.
6. **Instalar** no servidor com o comando (comece com `--profile observer`).
7. **Conferir** `systemctl status nexus-satellite` e `journalctl` (`PAIRED`, `STATE connected`).
8. **UI:** o dispositivo aparece "Conectado agora" com o perfil esperado; ajuste alias/tags.
9. **Subir de perfil** se necessário: crie `policy.json`, reinstale com `--profile autonomous --allow-dir ... --policy ...` (e considere `--require-signed` em drop-in).
10. **Testar** pelo agente: `list_devices`, `sys_check` e `net_check` com `target=<alias>`; só então liberar o uso a outros.

### 11.2 Verificação pós-instalação

- [ ] `nexus-satellite --version` = versão publicada em `/relay/version` (`latest_app_version`) e ≥ `min_app_version`.
- [ ] `systemctl is-enabled nexus-satellite` = `enabled`; `is-active` = `active`; reinício da VM volta `online` sozinho (token persistido).
- [ ] `stat -c '%a %U' /var/lib/nexus-satellite /var/lib/nexus-satellite/device-token.json` = `700 nexus-satellite` e `600 nexus-satellite`.
- [ ] `journalctl` mostra `SIGNED mode=Auto pinned=<kid>` (pin ≠ `none`).
- [ ] Perfil na UI = o desejado; `allowed_roots` listam só as pastas previstas.
- [ ] Exatamente **um** processo `nexus-satellite` (`pgrep -a`).
- [ ] `list_devices` mostra o alias, tags e o padrão corretos; `sys_check`/`net_check` respondem.
- [ ] Autônomo: `AVISO política:` ausente (ou aceito) e uma chamada fora da allowlist retorna `command_not_allowed`.
- [ ] `audit.log` registra as chamadas de teste (`phase: start/end`).
- [ ] Revogação testada (ou conhecida): o botão Revogar derruba a conexão em segundos.

---

## 12. Decisões e limitações conhecidas

- **Sem auto-update** e sem canal de aviso de versão nova ao operador: só `min_app_version` força atualização ([§8](#8-atualização-e-rollback)).
- **`install.sh` reescreve a unit** e redefine `--profile` (padrão `observer`) a cada execução; não aceita `--profile edge`; flags avançadas (`--require-signed`, `--read-only`...) só entram por drop-in.
- **`--profile edge` persiste** em `settings.json` e `--profile` de outro valor não o desliga (nem `--allow-dir` consegue esvaziar a lista salva): edite o arquivo com o serviço parado.
- **Divergência de docs:** `install.sh` e `satellite/README.md` pedem libs GTK/WebKit, mas o binário Linux publicado é CLI puro (CI). O aviso do instalador também sugere `--headless --help`, que **não** imprime ajuda (sobe o daemon).
- **`max_concurrent_calls`** existe em `settings.json` (8) mas nenhum código o lê: não há limite de concorrência configurável (a confirmar se há outro limite).
- **Nome inicial do dispositivo em Linux** depende de `$HOSTNAME`; não há flag para o nome (só `device_name` no `settings.json` antes do pareamento). Prefira alias no convite.
- **Sem unit de usuário nem hardening de systemd** além de `NoNewPrivileges=yes` testados no repositório; o trecho de pareamento/unit do instalador foi descrito em [satellite.md](satellite.md) como ainda não exercitado num host real em algumas distros — valide em staging.
- **Revogação deixa o processo ocioso** (não encerra); `--uninstall` não revoga.
- **`can_satellite: false`** remove do worker só `filesystem`, `net_check`, `sys_check` (e `terminal_job` sem sandbox); `terminal`/`browser` seguem registradas e só o gateway as recusa.
- Windows não é suportado; browser/login em site são recursos de desktop na prática.
- Receptor de hooks é o único listener do satélite e fica desligado até haver `receiver.json` com segredo.

---

## 13. Fontes

Cada capítulo foi conferido contra o código (e, onde indicado, contra o doc).

| capítulo | arquivos |
|---|---|
| 1 Visão geral | `satellite/src-tauri/src/{main,headless,config,bridge}.rs`, `server/src/nexus_platform_server/relay.py`, `.github/workflows/satellite-linux.yml`, [satellite.md](satellite.md), [bridge-protocol.md](bridge-protocol.md) |
| 2 Pré-requisitos | `satellite/scripts/install.sh`, `satellite/src-tauri/src/config.rs` (`normalize_server`, `is_tailnet_host`), `scripts/nexus.sh`, `server/.../routes_mobile.py` (`_server_url`), `server/.../config.py` |
| 3 Gateway/worker | `server/.../config.py`, `spawn_env.py`, `capabilities.py`, `routes_satellite.py`, `relay.py` (`_catalog_frame`), `worker/src/nexus_platform_worker/{main,local_tools}.py`, [tools-classification.md](tools-classification.md), [server-terminal.md](server-terminal.md) |
| 4 Instalação | `satellite/scripts/install.sh`, `satellite/src-tauri/src/{headless,pairing,config,logx,tools/mod}.rs`, `server/.../routes_satellite_app.py`, `routes_satellite.py`, `routes_extension.py` (limites de pareamento), `web/src/i18n/pt/settings.json`, `web/src/components/settings/SatellitePairDialog.tsx`, `scripts/nexus-updater.{service,timer}` (referência de unit de usuário do gateway) |
| 5 Configuração | `satellite/src-tauri/src/{headless,config,policy,cmdpolicy,dispatch,scripts,audit,core,logx,signing}.rs`, `tools/{terminal,browser,sys,net,credential,delegate}.rs`, `main.rs` |
| 6 Multi-satélite | `server/.../relay.py` (`describe_devices`, `resolve_target`, `bridge_dispatch`), `routes_satellite.py`, `db.py` (`slugify_alias`, `assign_alias`, `update_device_profile`), `worker/.../local_tools.py` (`TARGET_DESCRIPTION`) |
| 7 Segurança | `satellite/src-tauri/src/{signing,dispatch,cmdpolicy,policy,audit,auth,bridge}.rs`, `server/.../signing.py`, `routes_satellite.py` (refresh/revogação), `relay.py` (`kick`) |
| 8 Atualização | `satellite/scripts/{publish,install}.sh`, `server/.../routes_satellite_app.py`, `satellite/src-tauri/src/bridge.rs` (`hello_ack`, `UpdateRequired`), `relay.py` |
| 9 Sensores e hooks | [satellite-hooks.md](satellite-hooks.md), [satellite-sensors.md](satellite-sensors.md), `satellite/src-tauri/src/{hooks,sensors,receiver}.rs` |
| 10 Troubleshooting | strings de `i18n.rs`, `bridge.rs`, `dispatch.rs`, `pairing.rs`, `policy.rs`, `cmdpolicy.rs`, `signing.rs`, `relay.py`, `routes_satellite.py`, `routes_extension.py`, `install.sh` |
| 11–12 | os anteriores |
