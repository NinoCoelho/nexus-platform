---
title: Satélite — visão geral
description: O app que deixa o agente usar um computador seu (terminal, arquivos, browser) por conexão de saída, com confirmação local e perfis.
order: 10
---

O **satélite** é um app (Tauri 2, núcleo em Rust) instalado num computador seu — Mac com janela e ícone na barra de menus, ou servidor Linux sem tela. Ele executa, **nessa máquina**, as ferramentas que o agente pede: `terminal`, `terminal_job`, `filesystem`, `browser`, `agent_delegate`, `site_credentials`, `net_check` e `sys_check`. Sem satélite, o agente só tem o sandbox do servidor.

Três propriedades orientam o desenho:

- **Só conexão de saída.** O satélite abre `wss://<servidor>/relay/ws`; nenhuma porta de entrada é aberta (exceto se você ligar o receptor de hooks, ver [Hooks](/docs/satelite/hooks/)).
- **Stateless.** Não tem loop de agente, agenda nem fila própria. Localmente guarda só cache de resultados (idempotência), jobs destacados e `settings.json`.
- **A última barreira é local.** Perfil, pastas liberadas, confirmação e política de comandos são decididos **na máquina**, pelo dono — nunca pelo servidor.

![Janela do satélite no macOS, conectado, com a lista de atividade e pendências](/assets/shots/satellite-app.png)

## Arquitetura

```text
                ┌──────────── processo único (Tauri 2) ─────────────┐
gateway ◄─wss───┤ bridge.rs ──► dispatch.rs ──► tools/{terminal,     │
/relay/ws       │ (hello, backoff, (assinatura,   jobs, fs, browser, │
                │  heartbeat)      catálogo,      delegate, cred,    │
                │                  perfil,        net, sys}          │
                │                  política,           │             │
                │                  confirmação)        │             │
                │      core.rs (estado, saída) ◄───────┘             │
                │      gui.rs (janela, bandeja) | --headless         │
                └────────────────────────────────────────────────────┘
```

`core.rs` não depende de Tauri: o modo `--headless` usa o mesmo núcleo, bridge e tools (é o que os testes de integração exercitam).

## Como ele se conecta

| Aspecto | Comportamento |
|---|---|
| Transporte | `ws(s)://<servidor>/relay/ws` com `Authorization: Bearer <token do dispositivo>`. HTTP puro só em loopback e tailnet (`*.ts.net`, `100.64.0.0/10`); o resto exige HTTPS |
| Reconexão | backoff 1 s → 30 s com jitter ±25 %, zera após 10 s estável |
| Heartbeat | `ping` a cada 20 s, `pong` em até 10 s, 3 falhas derrubam e reconectam |
| `hello` | `device_id`, `app_version`, `os`, `hostname`, `capabilities`, `allowed_roots`, `mode` (perfil), jobs vivos |
| Versão | sem versão de protocolo em comum, ou `app_version` < `min_app_version` ⇒ estado “Atualização necessária”: nada executa |
| Idempotência | o mesmo `call_id` nunca executa duas vezes; reenvio devolve o resultado em cache |
| Assinatura | cada `tool_call` vem assinado com Ed25519 pelo gateway; chave pública fixada (pin) no pareamento |

### Credencial do dispositivo

1. Na web, **Configurações → Dispositivos**, a web pede a senha de novo e gera um **código de uso único válido por 10 min** (8 caracteres, só o hash fica no banco, no máximo 3 ativos).
2. O app troca o código por credenciais em `POST /satellite/pair`. O token **nunca passa por URL**. Um link `nexusplatform://pair?...` nunca pareia sozinho: o app pergunta “Parear com *host*?” e exige clique.
3. Clientes atuais recebem **access de 15 min + refresh de 90 dias**, rotativo (`POST /satellite/refresh`). Reapresentar um refresh antigo fora da janela de 60 s é tratado como clone e **revoga o dispositivo**.
4. O token fica no Keychain (macOS) ou, em servidor, em `<data-dir>/device-token.json` (0600) com `--persist-token`.

### Revogação

Em **Configurações → Dispositivos** (ou `DELETE /api/satellite/devices/{id}`) o servidor revoga e derruba o WebSocket vivo (`kick`). Do lado do app, 401/403 no handshake ou na re-checagem `GET /relay/whoami` (a cada 60 s) apaga o token local e volta a “Não pareado”.

![Configurações → Dispositivos com satélites pareados, perfil e última conexão](/assets/shots/admin-devices.png)

## Perfis

O perfil é escolhido **na máquina** (`--profile` ou Configurações do app). O servidor só fica sabendo dele pelo `hello` e o exibe com selos.

| Perfil | O que executa | Quem aprova | Uso típico |
|---|---|---|---|
| `interactive` (padrão no Mac) | qualquer tool | o dono, na janela do Mac, para cada chamada que altera algo | laptop de trabalho |
| `observer` (padrão no instalador Linux) | só leitura: `net_check`, `sys_check`, `delegate_status`, `filesystem` read/list/stat, `terminal_job` list/logs | ninguém (não altera nada) | servidor monitorado |
| `autonomous` | o que a [política de comandos](/docs/satelite/politicas-de-comando/) permitir, dentro das pastas liberadas | a política (`policy.json`); scripts por hash aprovados pelo dono | servidor operado sem humano |
| `edge` | **nenhuma** tool remota, nem leitura (`edge_device`) | — | máquina exposta que só recebe hooks |

`observer` recusa o resto com `read_only_device`, classificando localmente (ignora o `mutable` que o servidor manda). `edge` tem precedência sobre os demais.

## Confirmação local

No perfil interativo a regra base do protocolo é `requires_confirmation = mutável E (enfileirada offline OU parada > 120 s)`. Por cima dela, a **camada estrita** (`confirm_live_mutable`, ligada por padrão) pede aprovação também para chamadas ao vivo que alteram algo.

- A janela mostra o **comando literal**, sem resumo, com destino e cwd. A notificação nativa traz só versão curta e redigida.
- “Sempre nesta pasta” grava a pasta em `trusted_dirs` e dispensa só a camada estrita; ops que vieram da fila offline **sempre** confirmam.
- Sem resposta em 24 h ⇒ recusa (`rejected_by_device`).
- O chat também pede aprovação (aprovador do worker): é dupla confirmação deliberada.

> **Atenção:** o comando de `terminal` **não roda em sandbox** no satélite. O controle é a confirmação, o cwd restrito às pastas liberadas e, no perfil autônomo, a política. Veja [Satélite zero-trust](/docs/seguranca/satelite-zero-trust/).

## Ordem das verificações em cada chamada

`dispatch.rs` avalia, nesta ordem, e registra a decisão na auditoria local:

1. versão mínima (`refused_upgrade`)
2. assinatura Ed25519 (`refused_signature`)
3. tool no catálogo do gateway (`refused_catalog`)
4. perfil edge (`refused_edge`) e só leitura (`refused_read_only`)
5. política de comandos no autônomo (`refused_policy`, `pinned_script`, `refused_script_*`)
6. fila offline sem supervisão (`refused_unattended_queue`)
7. confirmação local (`approved` / `denied`)
8. registro write-ahead `start` na auditoria; sem supervisão, falha ao gravar ⇒ `refused_audit_unavailable`

## Vários computadores

Cada usuário pode parear N satélites. Cada um tem `alias` único (editável na web), `tags` e no máximo um **padrão**. O agente passa `target` (alias) nas tools; sem `target` e com 2+ online, usa o padrão — se ele estiver offline, responde `ambiguous_target` (409) com os aliases, sem adivinhar. A tool `list_devices` mostra ao agente alias, SO, online, perfil e pastas, **nunca** `device_id` ou tokens.

## Auditoria local

`<data-dir>/audit.log`: JSONL, 0600, só append, rotação 10 MB × 5. Cada chamada gera `start` (antes de executar) e `end` (decisão, resultado, duração), com segredos mascarados (`redact.rs`).

> **Limite:** o log fica só na máquina (o servidor não lê) e quem tem escrita no disco pode alterá-lo; encadeamento por hash ainda não existe.

## Limites conhecidos

- Sem assinatura/notarização Apple e sem auto-update; o build local é *ad-hoc*.
- Windows não é suportado (`terminal` usa `sh`).
- `browser` é um subconjunto: `status, navigate, read, click, type, close` (sem screenshot, abas múltiplas ou `evaluate`).
- O gateway ainda não persiste `tool_progress`: além de 64 KiB a saída completa não é recuperável pela UI; o resultado final traz cabeça + cauda (32 KiB cada).
- A assinatura Ed25519 **não** prova que o usuário quis o comando e não protege de um gateway que tenha a chave; protege de adulteração no caminho, banco de ops alterado, replay e comando destinado a outra máquina.

## Fontes

`docs/satellite.md`, `docs/bridge-protocol.md`, `satellite/README.md`, `satellite/src-tauri/src/{dispatch.rs,headless.rs,cmdpolicy.rs}`.
