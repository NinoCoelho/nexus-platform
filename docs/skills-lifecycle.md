# Ciclo de vida de skills (privada → org → permissionada)

**DEVE / NÃO DEVE / PODE** seguem RFC 2119.

## Estados

```
private ──(admin promove)──► org ──(grant por usuário ou plano)──► disponível ao usuário
   ▲                            │
   └───────────(demove)─────────┘
```

- **private** — vive em `USER_HOME/skills/<user>/`; visível só pelo dono (e pelo admin, que lê tudo).
- **org** — promovida pelo master/admin: move para o diretório de skills globais no gateway; editável **só** por admin (tier builtin/org — invariante nº 4).
- **permissionada** — org + grant por usuário **ou** por plano. Sem grant, o usuário não vê — nem nome, nem blurb (o progressive disclosure só anuncia o que o usuário pode usar).

## Isolamento

- Usuário comum **NÃO VÊ** skills privadas de outros: namespaces e paths separados, `realpath` estrito dentro do próprio `USER_HOME` (invariante nº 9).
- Admin lê todas; o backoffice tem quadro catálogo com estado, grants e uso.

## Sincronização de skills org

- Materializadas **read-only** em `skills-shared/` dentro do home do usuário (sync no boot do worker + heartbeat).
- **Revogação = remover o grant ⇒ o sync seguinte some o arquivo.** Sem cache local permanente.
- Skills de usuário passam sempre pelo `guard.py` (tiers user/agent). Skills org passam por revisão humana no momento do promote.

## Planos

- Flag do plano `can_create_skills` (invariante nº 5: plano = quota + grupo de permissões).
- Sem a flag: registry só tem builtin/org-granted e `skill_manage` não é anunciado.
- Skills org são anunciadas no prompt (nome + blurb) conforme grant; o corpo vem por `skill_view` no turno — progressive disclosure do nexus, sem mudança de mecanismo.

## Resolução no turno

```
skills do turno = builtin ∪ org-com-grant ∪ privadas-do-usuário
```

Resolução server-side, determinística, auditável: promote/demote/grant ficam no ledger do control plane.

## Credenciais (par próximo)

Escopos `user` (área do usuário no servidor) e `org` (atribuída a plano/skill, resolvida server-side, **nunca** em prompt/transcrição). Acesso de satélite a segredo de site: só via ticket single-use (bridge §8).

## Onde a skill roda (`runs_on`)

Frontmatter opcional `runs_on: any | server | device`:

- `device` — precisa do computador do usuário (padrão para `requires: satellite` ou skills que usam tools de máquina).
- `any` — independente da máquina; sem satélite, o `terminal` roda no sandbox do servidor **sem perguntar** (plano com `can_server_terminal`).
- `server` — igual a `any` no despacho (satélite conectado ainda vence).
- Sem o campo e sem tools de máquina: `any`. Valor inválido: a skill é ignorada (log), nunca ampliada.

A skill "ativa" é a última aberta com `skill_view` na sessão; o worker informa o valor ao gateway no corpo do dispatch. Recusa no satélite nunca cai no servidor (docs/server-terminal.md).
