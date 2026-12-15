# Terminal no servidor (sandbox) — instalação e operação

O `terminal` do agente normalmente roda na máquina do usuário, através do
**satélite**. Este documento descreve o caminho alternativo: para os grupos que
o administrador liberar, quando **não há satélite conectado**, o comando roda
num **sandbox isolado no servidor**.

> Invariante (plano mestre §10.1, emendada): o terminal **nunca roda dentro do
> processo do worker**. Ele roda no satélite ou num contêiner gerido pelo
> gateway. Os workers compartilham o UID do gateway; um terminal ali leria o
> banco (`platform.db`) e as chaves do control plane.

## 1. Como funciona

```
worker ──POST /internal/bridge/dispatch (tool=terminal)──▶ gateway
                                                           │
            satélite do usuário conectado? ──sim──▶ relay → satélite (confirma localmente)
                                                           │ não
            plano com can_server_terminal? ──não──▶ device_offline (fila de pendências, 24 h)
                                                           │ sim
            gateway responde 409 confirmation_required ──▶ worker mostra o card de destino no chat
              ├─ "Rodar no servidor" ──▶ worker reenvia confirmed=true ──▶ gateway executa no sandbox
              ├─ "Esperar meu computador" ──▶ reenvia on_offline=park ──▶ fila de pendências (24 h)
              └─ "Cancelar" ──▶ nada roda
```

- **Satélite conectado sempre vence.** O sandbox é só o plano B.
- **Confirmação por comando, no chat**, com o destino explícito ("vai rodar no
  SERVIDOR, num sandbox"). O card oferece: *Rodar no servidor*, *Rodar no
  servidor e não perguntar de novo nesta conversa*, *Esperar meu computador
  voltar* (só aparece se o usuário tem um computador pareado e não revogado) e
  *Cancelar*. O campo `confirmed` é definido pelo código do worker no corpo do
  dispatch; o modelo não consegue forjá-lo pelos `args`.
- **"Não perguntar de novo" vale só para a conversa** e só enquanto o worker
  vive; nunca vira padrão do usuário, e a escolha do destino de uma conversa
  nunca afeta as outras.
- **Skills independentes da máquina (`runs_on`).** Se a skill ativa da conversa
  (a última aberta com `skill_view`) declara `runs_on: any` (ou `server`) no
  frontmatter, o `terminal` sem satélite conectado roda no sandbox **sem card**,
  desde que o plano tenha `can_server_terminal`. O worker manda `skill_runs_on`
  no CORPO do dispatch (nunca em `args`); o resultado traz
  `executed_on.auto_confirmed = "skill_runs_on"`. Padrão sem `runs_on`: `device`
  se a skill exige `requires: satellite` ou usa tool de máquina; senão `any`.
  Satélite conectado continua vencendo sempre (mesmo para `server`) e uma recusa
  nele nunca é contornada.
- **Recusa nunca cai no servidor.** O fallback só vale para "computador
  offline/ausente". Se o usuário recusou o comando no satélite conectado, o
  resultado volta como está.
- **O destino é parte da operação.** Todo resultado traz `executed_on`
  (`device` ou `server`). Quando o destino muda em relação ao comando anterior
  da conversa, o resultado ganha `destination_changed` (de, para e uma nota
  dizendo que o diretório, as variáveis e os processos anteriores não existem
  ali), para o modelo não supor o estado da outra máquina.
- **Um contêiner por usuário**, de longa duração, criado no primeiro comando e
  removido por inatividade (`idle_secs`). O `/workspace` do usuário **persiste**
  em `<home do usuário>/terminal-workspace`.
- **Auditoria:** cada comando vira uma linha em `terminal_audit`
  (`GET /admin/terminal/audit`).
- **Resultado:** `exit_code`, `stdout`, `stderr` (16 KB inline; acima disso o
  texto completo vai para `vault://.tool-cache/terminal-<op>-stdout.txt`),
  `duration_ms` e `executed_on` (`kind: server`, `sandbox: true`, `network`).

### Cota de disco e limpeza do `/workspace`

- Flag do plano `terminal_disk_mb` (padrão 1024; `0` = sem cota; Admin → Grupos →
  Terminal). Decisão: fica em `flags_json` como os demais `terminal_*`, sem coluna nova.
- **Antes de cada comando** o gateway mede o `/workspace` (varredura limitada). Acima
  da cota: HTTP 413 `workspace_quota_exceeded` (com `used_mb`/`quota_mb` e a
  instrução para o modelo apagar arquivos ou o usuário usar "Limpar workspace"); o
  comando não executa. Todo resultado traz `workspace: {used_mb, quota_mb, over_quota}`.
- O usuário vê o uso e limpa pelo **Configurações → Terminal** (`GET /api/terminal/workspace`,
  `POST /api/terminal/workspace/clear`): encerra o contêiner/jobs do usuário e apaga só
  o conteúdo do próprio `terminal-workspace` (nunca o vault).

### Streaming parcial de saída

O worker manda `stream: true` no corpo do dispatch (só quando o core tem sink de
progresso). O gateway responde `application/x-ndjson`: linhas
`{"type":"tool_progress","seq","stream":"stdout|stderr","chunk_b64"}` (chunks ≤ 256 KiB,
`seq` monotônico, bridge-protocol §6.4) e, no fim, `{"type":"tool_result","status","body"}`.
Respostas pré-execução (409 confirmação, 413 cota, 400) continuam JSON comum. O worker
republica os chunks como evento de sessão `tool_progress` e devolve ao loop o resultado
final inalterado (a saída completa/spill continua como antes).

### O que o sandbox é (e o que não é)

É bom para: scripts sobre dados do vault, `git clone` + testes, chamadas de API,
conversões de arquivo, tarefas que não dependem da máquina do usuário.

Não é a máquina do usuário: `~/projeto`, programas instalados, VPN, serviços em
`localhost` e o sistema operacional dele **não existem** no servidor. Um `cwd`
fora de `/workspace` falha com `cwd_outside_sandbox`. Para "rodar o meu
projeto", o usuário precisa do satélite.

## 2. Postura de segurança do contêiner

Fixa no código (`terminal_sandbox.run_args`), não configurável por plano:

| Controle | Valor |
|---|---|
| Usuário | não root (UID do gateway no Linux) |
| Capabilities | `--cap-drop ALL`, `no-new-privileges` |
| Sistema de arquivos | `--read-only`; `/tmp` em `tmpfs` (256 MB); único bind mount: `/workspace` |
| Processos / memória | `--pids-limit 256`; `--memory` = `--memory-swap` (sem swap) |
| Rede | `--network none` por padrão; o plano pode liberar uma **lista de domínios** (rede filtrada por proxy, seção 2.1) ou a rede total |
| Segredos | nenhum: sem chaves de provedor, sem `env` do agente, sem socket do Docker |
| Tempo | `timeout -k 2 <s>` dentro do contêiner; teto do plano |

Limites por plano (campos de `flags` do grupo): `can_server_terminal` (default
**falso**), `terminal_cpu` (1.0), `terminal_mem_mb` (512), `terminal_timeout_s`
(120), `terminal_network` (falso), `terminal_max_concurrent` (2),
`terminal_egress_allow` (lista de domínios, vazia), `terminal_max_jobs` (0 =
jobs desligados), `terminal_job_timeout_s` (3600).

### 2.1 Rede: três modos

| Modo | Quando | O que o sandbox alcança |
|---|---|---|
| **Sem rede** (padrão) | `terminal_egress_allow` vazio e `terminal_network` falso | nada (`--network none`) |
| **Filtrada** (recomendado quando precisa de rede) | `terminal_egress_allow` com domínios | só os domínios da lista, via proxy |
| **Total** | `terminal_network: true` e lista vazia | a internet inteira (e a rede do host que o Docker rotear) |

A lista **vence** a rede total: com os dois, vale a filtrada (o mais restritivo).

Como a rede filtrada funciona:

```
sandbox ──(rede interna "nexus-term-internal", sem rota para fora)──▶ proxy "nexus-term-egress" ──▶ internet
```

- O contêiner do sandbox fica numa rede `--internal` do Docker: não tem DNS nem
  rota para fora. `curl --noproxy '*'`, acesso por IP e acesso ao gateway falham.
- O único caminho é o **proxy** (um contêiner "sidecar" com a mesma imagem,
  ligado à rede interna e à bridge). O sandbox recebe `HTTP(S)_PROXY` com um
  **token por contêiner**; o proxy exige esse token, só abre conexão para o que
  estiver na lista do grupo e registra cada decisão (`docker logs nexus-term-egress`,
  uma linha JSON por conexão: `allow`/`deny`, usuário, host, porta, motivo).
- **Lista:** `pypi.org` (exato), `*.pythonhosted.org` (subdomínios, **não** o
  próprio domínio), `host:8443`, `host:*`. Sem porta = só 80 e 443.
- **Anti-SSRF:** o proxy resolve o host e conecta ao IP já validado. Qualquer IP
  não público (loopback, RFC1918, link-local/metadata `169.254.169.254`, CGNAT,
  IPv6 local) é recusado **sempre**, mesmo que o admin o liste — o proxy está na
  mesma máquina do gateway. Consequência: **não dá para liberar serviços da rede
  interna da empresa** por este caminho.
- Mudar a lista vale no próximo comando do usuário (o proxy recarrega
  `<data>/egress/rules.json`, que só o gateway escreve, modo 0600). Mudar o
  **modo** (sem rede ↔ filtrada ↔ total) vale quando o contêiner for recriado
  (inatividade ou `docker rm -f nexus-term-<id>`).
- O sandbox não monta `<data>/egress`: ele não vê as regras nem o token dos outros.
- Requisitos: a imagem precisa ter `python` (a do repositório tem); o diretório
  de dados do gateway precisa ser compartilhável com o Docker (no Docker Desktop,
  `/Users` já é).
- Teste local: `GET /admin/terminal/status` e, com um usuário do grupo, peça
  `curl https://pypi.org` (passa) e `curl https://example.net` (403 do proxy).

## 3. O que precisa existir no servidor

Checklist (Linux de produção):

1. **Docker Engine** acessível ao usuário do gateway — **recomendado: modo
   rootless**, num daemon dedicado a este uso. Dar ao gateway acesso ao daemon
   Docker comum equivale a dar-lhe root no host.
2. **cgroup v2** com os controladores `cpu`, `memory` e `pids` delegados ao
   usuário do daemon (necessário para `--cpus`, `--memory` e `--pids-limit`
   valerem no modo rootless).
3. **A imagem `nexus-terminal:latest`** construída localmente (seção 4).
4. **Disco** para `terminal-workspace` de cada usuário (não há cota automática
   ainda — planeje cota por volume ou monitoramento).
5. **Backup/retention** do `terminal-workspace` se o conteúdo importar: ele é
   dado do usuário.
6. Rede por plano: prefira a **lista de domínios** (seção 2.1); ela cria, na
   primeira vez, a rede `nexus-term-internal` e o contêiner `nexus-term-egress`.
   O host precisa deixar contêineres da bridge padrão chegarem à internet.

macOS (desenvolvimento): Docker Desktop basta; o contêiner usa UID 1000.

## 4. Instalação passo a passo

> Os comandos de instalação do Docker abaixo seguem o fluxo documentado pelo
> projeto Docker, mas **variam por distribuição e versão** — confira a
> documentação oficial ("Run the Docker daemon as a non-root user (Rootless
> mode)") antes de aplicar em produção.

### 4.1 Docker rootless para o usuário do gateway

Como o usuário Unix que executa o gateway (aqui, `nexus`):

```bash
# pré-requisitos (Debian/Ubuntu): uidmap, dbus-user-session
sudo apt-get install -y uidmap dbus-user-session

# permitir que o serviço do usuário continue após o logout
sudo loginctl enable-linger nexus

# instalar e iniciar o daemon rootless
curl -fsSL https://get.docker.com/rootless | sh
systemctl --user enable --now docker
```

Delegue os controladores de cgroup ao usuário (root):

```bash
sudo mkdir -p /etc/systemd/system/user@.service.d
sudo tee /etc/systemd/system/user@.service.d/delegate.conf >/dev/null <<'EOF'
[Service]
Delegate=cpu cpuset io memory pids
EOF
sudo systemctl daemon-reload
```

Reinicie a sessão do usuário (ou o servidor) e confirme:

```bash
docker info --format '{{.SecurityOptions}} {{.CgroupVersion}}'   # espera "rootless" e 2
docker run --rm --cpus 1 --memory 128m --pids-limit 64 hello-world
```

O gateway precisa enxergar o socket do daemon. No unit do serviço:

```ini
Environment=DOCKER_HOST=unix:///run/user/<uid-do-nexus>/docker.sock
```

### 4.2 Construir a imagem do sandbox

Na raiz do repositório, no mesmo host/daemon do gateway:

```bash
docker build -t nexus-terminal:latest server/terminal-image
```

A imagem contém shell, `git`, `curl`, `jq` e Python — sem compiladores, sem
`sudo`, sem Docker. Para adicionar ferramentas, edite
`server/terminal-image/Dockerfile` e reconstrua (contêineres em uso são
recriados quando ficam ociosos ou o gateway reinicia).

### 4.3 Ligar no gateway (`platform.toml`)

```toml
[workers]
bridge_tools = "terminal"        # a tool `terminal` precisa estar na lista de bridge

[terminal]
enabled   = true
image     = "nexus-terminal:latest"
docker_bin = "docker"            # ou o caminho completo
idle_secs = 900                  # remove o contêiner após 15 min sem uso
```

Reinicie o gateway. No boot ele remove contêineres órfãos (`label=nexus.terminal=1`)
de uma execução anterior e, a cada ciclo de varredura, os ociosos.

### 4.4 Liberar para um grupo

Pela interface: **Admin → Grupos → (grupo) → Terminal**. Marque "Liberar
terminal no servidor", ajuste CPU, memória, tempo e rede, e salve. A seção
mostra se o sandbox está pronto (Docker e imagem encontrados).

Pela API (substitui o objeto `flags` inteiro — inclua os campos existentes,
por exemplo `models`):

```bash
curl -X PATCH "$GATEWAY/admin/groups/$GROUP_ID" \
  -H "Authorization: Bearer $MASTER_JWT" -H 'content-type: application/json' \
  -d '{"flags": {"can_server_terminal": true, "terminal_cpu": 1, "terminal_mem_mb": 512,
                 "terminal_timeout_s": 120, "terminal_network": false}}'
```

O padrão é **desligado**: sem a flag, nada muda para o grupo.

### 4.5 Verificar

```bash
# estado do sandbox (master)
curl -H "Authorization: Bearer $MASTER_JWT" "$GATEWAY/admin/terminal/status"
# {"enabled": true, "available": true, "image": "nexus-terminal:latest"}
```

Com um usuário do grupo e sem satélite conectado, peça ao agente: "rode `ls` e
`curl example.com`". Esperado: card de confirmação citando o servidor, execução
de `ls` em `/workspace`, `curl` falhando por falta de rede (sem lista de
domínios e com `terminal_network` desligado) e uma linha em
`GET /admin/terminal/audit`.

Teste automatizado de isolamento (precisa de Docker e da imagem; é pulado sem
eles): `cd server && uv run pytest tests/test_terminal_sandbox_integration.py -q`.

## 5. Operação

- **Listar contêineres:** `docker ps --filter label=nexus.terminal=1`
  (rótulo `nexus.user=<id>` indica o dono).
- **Derrubar um usuário:** `docker rm -f nexus-term-<user_id>`; o próximo comando recria.
- **Atualizar a imagem:** reconstrua e remova os contêineres (`docker rm -f` ou reinicie o gateway).
- **Auditoria:** `GET /admin/terminal/audit?limit=100&user_id=<id>` (master).
- **Solução de problemas:**
  - `server_terminal_unavailable` (503): `enabled = false`, Docker fora do ar,
    `DOCKER_HOST` ausente no ambiente do gateway ou imagem não construída.
  - Comando recusado com limites estranhos no modo rootless: confira a
    delegação de cgroup (4.1).
  - `busy` (429): o usuário atingiu `terminal_max_concurrent`.
  - Arquivos do workspace sem permissão de escrita: o contêiner roda com o UID
    do gateway no Linux; o diretório `terminal-workspace` precisa pertencer a ele.

## 6. Jobs de longa duração (`terminal_job`)

Para serviços (dev server, watcher, build demorado) que precisam sobreviver ao
turno. **Opt-in por grupo:** `terminal_max_jobs` > 0 (padrão 0) e o sandbox
ligado; o worker só ganha a tool depois de reiniciar.

- `action=start` (`command`, `cwd?`) — pede a mesma confirmação do `terminal`,
  nomeando o destino e que o serviço continuará em segundo plano; devolve `job_id`.
- `action=list` — jobs do usuário (`running` / `finished` / `stopped`, `exit_code`).
- `action=logs` (`job_id`, `since?`) — saída a partir do cursor `since`; a
  resposta traz `next_since`, então **reanexar em outro turno ou conversa** é só
  chamar de novo com o último cursor. Até 64 KB por chamada.
- `action=stop` (`job_id`) — mata a árvore inteira (varredura de `/proc` por
  `NEXUS_OP=job-<id>`).
- O comando vai por variável de ambiente (`NEXUS_JOB_CMD`), nunca interpolado no
  shell do wrapper; o `timeout` do grupo (`terminal_job_timeout_s`) encerra o job
  sozinho. O log é lido **dentro** do contêiner — o gateway nunca lê arquivos do
  workspace pelo host (o sandbox poderia trocá-los por um symlink).
- Um job vivo adia a remoção do contêiner por inatividade. **Reiniciar o gateway
  ou desligar o sandbox encerra os jobs** (o estado é do gateway, em memória).
- Isolamento: um usuário nunca vê nem para o job de outro.

## 7. Limitações

- **`runs_on` só cobre skills, não tarefas agendadas.** Uma tarefa agendada sem
  skill ativa `runs_on: any|server` continua passando pelo card de destino.
- **Comando já em voo quando o satélite cai:** o resultado fica `unknown` e o
  gateway não reexecuta sozinho (mutável não é idempotente). A idempotência por
  `op_id` e os jobs reanexáveis do **satélite** estão especificados em
  `bridge-protocol.md` §14 e dependem de o satélite os implementar.
- **Cota do `/workspace` é checada entre comandos, não durante:** um único
  comando pode passar da cota (o resultado traz `workspace.over_quota`); os
  seguintes são recusados até liberar espaço. Não há cota para o log dos jobs.
- **Streaming parcial só chega ao chat como evento `tool_progress` do bus da
  sessão** (core publica; o web ainda não renderiza — a UI mostra o resultado
  final). Com `docker` injetado (testes) os chunks saem ao fim do comando.
- **Rede filtrada não alcança a rede interna da empresa** (anti-SSRF, por desenho).
- **Estado dos jobs só em memória:** não sobrevive a reinício do gateway.
