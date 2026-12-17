---
title: Políticas de comando
description: Formato real do policy.json do perfil autônomo, regras de casamento, comandos sempre proibidos, scripts aprovados por hash e onde fica o "perguntar".
order: 30
---

No perfil `autonomous` não há humano para confirmar cada comando. O limite passa a ser um arquivo local, `policy.json`, que **o dono da máquina** escreve. O servidor nunca define nem altera essa política.

## Onde fica e como é carregada

- Caminho padrão: `<data-dir>/policy.json`. Com `--policy FILE` o arquivo se torna **obrigatório**: faltando ou inválido, o satélite nem sobe e, em execução, recusa tudo (falha fechada).
- O arquivo é **relido a cada chamada**: editar vale na próxima execução, sem reiniciar.
- Sem arquivo e sem `--policy`, o autônomo roda **qualquer** comando dentro das pastas liberadas (o app avisa). Para servidor, use sempre `--policy`.

## Formato

```json
{
  "version": 1,
  "tools": ["terminal", "filesystem:read", "net_check"],
  "commands": {
    "allow": ["df -h", "uptime", "systemctl status *",
              "docker ps **", "tail -n * /var/log/*"],
    "deny":  ["docker ps -a"]
  },
  "limits": { "timeout_ms": 60000 }
}
```

| Campo | Significado |
|---|---|
| `tools` | ferramentas aceitas. Omitido = `terminal`, `terminal_job`, `filesystem`, `net_check`, `sys_check`, `delegate_status`. `browser`, `site_credentials` e `agent_delegate` só se listados |
| `filesystem:read` | libera só `read`/`list`/`stat` |
| `commands.allow` | padrões de comando permitidos |
| `commands.deny` | padrões proibidos; **deny vence allow** |
| `limits.timeout_ms` | teto para o timeout que o servidor pedir |

## Regras de casamento

O comando é quebrado em tokens e comparado token a token:

| Padrão | Casa com |
|---|---|
| `df` | exatamente o token `df` |
| `*` | exatamente **um** argumento |
| `**` (só no fim) | zero ou mais argumentos |
| `/var/log/*` (token terminado em `*`) | qualquer token com esse prefixo |

Exemplos com a política acima:

| Comando pedido | Resultado |
|---|---|
| `df -h` | permitido |
| `systemctl status nginx` | permitido |
| `systemctl restart nginx` | `command_not_allowed` (não listado) |
| `docker ps --format json` | permitido (`**`) |
| `docker ps -a` | negado (`deny` vence) |
| `tail -n 50 /var/log/syslog` | permitido |
| `tail -n 50 /var/log/../shadow` | recusado (`..` em argumento) |
| `df -h; rm -rf /srv` | recusado (operador de shell) |

Padrões malformados são rejeitados ao carregar: `*` como programa (`"* x"`), `**` no meio (`"a ** b"`) e string vazia.

## O que nunca passa

O comando tem de ser exatamente o que parece. Mesmo que uma regra permita, a política recusa:

- operadores de shell `; & | < > ( ) { }`, `$`, crase, `\` e quebra de linha;
- glob e `~` fora de aspas;
- atribuição de ambiente (`VAR=x cmd`) e `env` na chamada;
- `..` em argumento e programa por caminho relativo;
- os programas `sudo su doas pkexec sh bash zsh dash ksh csh tcsh fish env xargs eval exec source` (lista `NEVER` em `cmdpolicy.rs`).

A recusa devolve ao agente a lista do que é permitido, para ele reformular em vez de insistir.

## Allow, deny e “perguntar”

A política tem duas listas — `allow` e `deny`. **Não existe** um terceiro valor `ask` no arquivo. O “perguntar ao dono” é um **perfil**, não uma regra:

| Você quer | Use |
|---|---|
| que o dono aprove cada comando que altera algo | perfil `interactive` (confirmação local na janela do Mac) |
| que nada seja alterado | perfil `observer` |
| que uma lista fechada rode sem humano | perfil `autonomous` + `policy.json` |
| que um script específico rode sem humano | autônomo + script aprovado por hash (abaixo) |

O único ponto em que o autônomo “pergunta” é o script fora da lista: ele fica pendente até o dono aprovar na máquina.

## Scripts aprovados por hash

Para tarefas que não cabem numa linha (ex.: um deploy com vários passos), o agente pode escrever um script com `filesystem` e pedir para rodá-lo **pelo caminho absoluto**. Ele só roda depois que o dono aprova:

1. O agente tenta rodar `/srv/app/rotate-logs.sh`. Resultado: recusa `script_not_approved`, com o sha256 e o comando de aprovação.
2. O pedido aparece no app em **Configurações → Scripts do agente**, com o conteúdo para revisar. Em servidor:

   ```bash
   nexus-satellite --list-scripts
   nexus-satellite --approve-script /srv/app/rotate-logs.sh          # só MOSTRA conteúdo e hash (exit 3)
   nexus-satellite --approve-script /srv/app/rotate-logs.sh \
     --sha256 <hash> --script-args '*'                               # aprova se o hash ainda bate
   ```
3. **Aprovar = copiar.** O conteúdo revisado vai para `<data-dir>/approved/<sha256>` (0500) e a execução usa essa cópia imutável — não há janela entre conferir e executar.
4. Editar ou mover o arquivo depois invalida: `script_changed`. Revogar: `--revoke-script PATH|SHA`.

`--script-args` limita os argumentos com a mesma sintaxe das regras (padrão `**`). Só comandos **não listados** podem virar script aprovado; o que foi **negado** (deny, `NEVER`, sintaxe) continua negado.

> **Atenção:** o script aprovado roda **sem** a allowlist — você o revisou. Trate a aprovação como revisão de código.

## Auditoria das decisões

Cada decisão vai para `<data-dir>/audit.log` (JSONL): `refused_policy`, `pinned_script`, `refused_script_not_approved`, `refused_script_changed`, `refused_script_args`, `refused_script_copy_broken`, e eventos `phase:"owner"` (`script_approved`/`script_revoked`, `via` cli ou ui). Sem supervisão, se o registro `start` não puder ser gravado a chamada é recusada.

## Limites

> **Limite:** um executável permitido que esteja numa pasta onde o agente pode **escrever** pode ser trocado por outro. O app avisa; scripts por hash fecham esse caso. Um comando permitido que escreva em disco com o mesmo usuário do serviço poderia, em tese, forjar aprovações — rode com o usuário dedicado (`nexus-satellite`) e a pasta de dados em 0700, como o instalador faz. A pasta de dados do satélite é sempre negada às ferramentas de arquivo.

## Fontes

`satellite/src-tauri/src/cmdpolicy.rs` (formato, `NEVER`, `DEFAULT_TOOLS`, testes), `satellite/src-tauri/src/dispatch.rs`, `satellite/src-tauri/src/scripts.rs`, `docs/satellite.md` §10.
