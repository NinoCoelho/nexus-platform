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
| Rede | `--network none` por padrão (o plano pode liberar) |
| Segredos | nenhum: sem chaves de provedor, sem `env` do agente, sem socket do Docker |
| Tempo | `timeout -k 2 <s>` dentro do contêiner; teto do plano |

Limites por plano (campos de `flags` do grupo): `can_server_terminal` (default
**falso**), `terminal_cpu` (1.0), `terminal_mem_mb` (512), `terminal_timeout_s`
(120), `terminal_network` (falso), `terminal_max_concurrent` (2).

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
6. Se for liberar rede por plano: um **proxy de saída** com lista de domínios é
   a recomendação (ainda não incluído nesta entrega — veja "Limitações").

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
de `ls` em `/workspace`, `curl` falhando por falta de rede (se `terminal_network`
estiver desligado) e uma linha em `GET /admin/terminal/audit`.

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

## 6. Limitações desta entrega (etapa 1)

- **Sem fallback automático.** Tarefas agendadas e skills "independentes da
  máquina" ainda não caem sozinhas no servidor: todo comando sem satélite passa
  pelo card. (Fallback automático exige o campo `runs_on` nas skills — fora desta
  entrega.)
- **Comando já em voo quando o satélite cai:** o resultado fica `unknown` e o
  gateway não reexecuta sozinho (mutável não é idempotente); a idempotência por
  `op_id` e os jobs reanexáveis dependem do satélite (etapa 3).
- **Sem streaming parcial de saída** (`tool_progress`): o resultado chega ao fim
  do comando (ou do timeout).
- **Sem proxy de egress com lista de domínios:** a rede é tudo (`bridge`) ou
  nada. Para planos com rede, restrinja pelo firewall do host.
- **Sem cota de disco** para `/workspace`.
- **Serviços de longa duração** (dev server, watcher) não são reanexados: o
  comando é encerrado no timeout do plano. O contrato de jobs reanexáveis (`hello` lista os
  jobs vivos, `job_id`, reanexar/parar) é a etapa 3 do plano e vale para o satélite.
