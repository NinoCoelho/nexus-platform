---
title: Instalar e parear o satélite
description: Passo a passo para parear o satélite no Mac e instalar como serviço systemd em servidores Linux x86_64 e aarch64.
order: 20
---

Há dois caminhos: o **app de Mac** (janela + barra de menus) e o **instalador Linux** (sem tela, serviço systemd). Os dois usam o mesmo binário `nexus-satellite` e o mesmo pareamento por código de uso único.

| | macOS | Linux |
|---|---|---|
| Arquiteturas | arm64 (alvo testado), macOS 11+ | x86_64 e aarch64, glibc ≥ 2.35 |
| Interface | janela 640×600 + bandeja | `--headless` |
| Perfil padrão | `interactive` | `observer` (só leitura) |
| Onde fica o token | Keychain (`br.com.opex.nexus-platform.satellite`) | `/var/lib/nexus-satellite/device-token.json` (0600) |
| Logs | `~/Library/Application Support/br.com.opex.nexus-platform.satellite/logs/satellite.log` | `journalctl -u nexus-satellite` |
| Início automático | LaunchAgent (`--hidden`) | unit systemd `nexus-satellite.service` |

> **Limite:** o app Mac sai com assinatura *ad-hoc* (sem certificado Developer ID nem notarização). O Gatekeeper bloqueia em outras máquinas até que seja assinado, e cada rebuild pode pedir de novo permissão do Keychain. Windows não é suportado.

## Pré-requisito: o gateway serve o instalador

O gateway só distribui o que estiver em `<data_dir>/satellite-dist/` (`.dmg`, `install.sh` e `nexus-satellite-<versão>-linux-<arch>.tar.gz`). `GET /api/satellite/download` lista os arquivos e as versões mínima/última; `GET /download/satellite/<arquivo>` serve cada um. Se a pasta estiver vazia, a web mostra “instalador ainda não publicado”.

## Mac: parear pela web

1. Na web, abra **Configurações → Dispositivos → Conectar este computador** (ou o card do chat). A web pede sua senha de novo e gera um convite de uso único, válido por 10 min. Opcionalmente defina alias, tags e “tornar padrão”.
2. Baixe e abra o app pelo link do card. O app mostra **“Parear com *servidor*?”**. Confira o host e clique para confirmar. Resultado: o app troca o código por credenciais e mostra “Conectado”.
3. O passo a passo de 5 telas pergunta: pasta de trabalho, confirmações, nome do computador e abrir ao ligar. A **primeira pasta liberada** vira o cwd padrão dos comandos.
4. Volte à web: o computador aparece em **Configurações → Dispositivos** com selo de perfil e “conectado”.

Alternativa sem link: no app, digite servidor + código manualmente.

![Satélite pareado no macOS](/assets/shots/satellite-app.png)

> **Dica:** o passo a passo pode ser reaberto em Configurações do app → “Rever o passo a passo inicial”.

## Linux: instalador de uma linha

1. Na web, gere o código em **Configurações → Dispositivos → Parear**.
2. No servidor, como root:

   ```bash
   curl -fsSL https://SEU-GATEWAY/download/satellite/install.sh | sudo sh -s -- \
     --server https://SEU-GATEWAY --code XXXX-XXXX
   ```

   Resultado esperado: `satélite ativo (perfil: observer). Logs: journalctl -u nexus-satellite -f`.
3. Confira em **Configurações → Dispositivos** e ajuste alias/tags por lá.

O que o script faz, na ordem (`satellite/scripts/install.sh`):

1. Exige `curl`, `tar`, `sha256sum`; baixa o `.tar.gz` do próprio gateway e **confere o SHA-256** (cabeçalho `x-content-sha256`). Com `--from URL` o `--sha256` é obrigatório.
2. Instala em `/usr/local/bin/nexus-satellite`.
3. Cria o usuário de sistema `nexus-satellite` (shell `nologin`) e `/var/lib/nexus-satellite` com modo 0700.
4. Pareia **uma vez** rodando como esse usuário; o código vai por variável de ambiente (`NEXUS_SATELLITE_CODE`), não em argv, para não aparecer em `ps`.
5. Escreve a unit com `Restart=always`, `NoNewPrivileges=yes` e `ExecStart=nexus-satellite --headless --data-dir /var/lib/nexus-satellite --persist-token --profile <perfil> [--allow-dir ...] [--policy ...]`.

### Opções

| Opção | Efeito |
|---|---|
| `--profile P` | `observer` (padrão) \| `interactive` \| `autonomous` |
| `--allow-dir DIR` | pasta liberada ao agente (repetível) |
| `--policy FILE` | política de comandos; falha fechada se inválida |
| `--user NOME` | usuário do serviço (padrão `nexus-satellite`) |
| `--groups g1,g2` | grupos extras (ex.: `docker`) |
| `--version X.Y.Z` | versão exata (padrão: a mais nova do gateway) |
| `--from URL --sha256 HEX` | baixar de outro lugar com hash obrigatório |
| `--no-service` | só o binário (ex.: NAS sem systemd) |
| `--uninstall [--purge]` | remove serviço e binário; `--purge` apaga os dados |

Atualizar = rodar o mesmo comando sem `--code`: se `device-token.json` existe, mantém as credenciais e só troca o binário.

Exemplo de servidor autônomo com política:

```bash
curl -fsSL https://SEU-GATEWAY/download/satellite/install.sh | sudo sh -s -- \
  --server https://SEU-GATEWAY --code XXXX-XXXX \
  --profile autonomous --policy /etc/nexus/policy.json --allow-dir /srv
```

> **Não verificado:** o instalador foi testado em Debian sem systemd; o trecho de pareamento + unit systemd ainda não foi exercitado num host real (registrado em `docs/satellite.md` §8). Precisa das libs de runtime GTK/WebKit (`libwebkit2gtk-4.1-0 libgtk-3-0`); o script avisa o que falta.

## Linux sem o instalador

```bash
NEXUS_SATELLITE_CODE=XXXX-XXXX nexus-satellite --headless \
  --server https://nexus.acme-demo.local --data-dir /var/lib/nx \
  --allow-dir /srv/app --persist-token --profile observer
```

Sem `--persist-token` (ou `--keychain`) o token fica só em memória e se perde ao reiniciar. `--auto-approve` aprova confirmações sem perguntar e existe **só para testes**.

## Flags de segurança úteis

| Flag | Efeito |
|---|---|
| `--read-only` / `--read-write` | liga/desliga modo só leitura |
| `--unattended` / `--attended` | sem supervisão: ao vivo roda sem confirmar (exige pasta liberada); fila offline é recusada |
| `--require-signed` | exige assinatura Ed25519 sempre; sem chave fixada recusa tudo |
| `--allow-unsigned` | desliga a verificação de assinatura (com aviso) |
| `--profile edge` | nenhuma tool remota; só recebe hooks |

## Se algo der errado

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| “pareamento falhou (código expirado ou já usado?)” | código de 10 min venceu ou foi usado | gere outro na web |
| `pair_code_invalid` | código errado (erro é uniforme de propósito) | confira; há limite de tentativas |
| “systemd não encontrado” | host sem systemd | use `--no-service` e rode `nexus-satellite --headless` manualmente |
| Estado “Atualização necessária” | `app_version` < `min_app_version` | rode o instalador de novo / baixe o `.dmg` novo |
| App volta a “Não pareado” | dispositivo revogado, ou refresh vencido (> 90 dias sem renovar) | pareie de novo; a web avisa a menos de 14 dias do vencimento |
| `signature_invalid` | chave do gateway trocou | trocar a chave exige parear a frota de novo |

## Fontes

`satellite/README.md`, `satellite/scripts/install.sh`, `docs/satellite.md` (§5, §8, §10, §10.x, §10.y), `server/src/nexus_platform_server/routes_satellite_app.py`.
