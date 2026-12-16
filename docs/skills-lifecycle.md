# Ciclo de vida de skills (privada → org → permissionada)

**DEVE / NÃO DEVE / PODE** seguem RFC 2119.

## Estados

```
privada ──publicar (gate automático)──► publicada (catálogo) ──clonar──► privada do clonador
                                              │
                                   admin promove (grupos + credenciais)
                                              ▼
                                         corporativa ──(demove)──► publicada
```

- **private** — vive em `<home>/.nexus-platform/skills/<nome>`; visível só pelo dono (e pelo admin, que lê tudo).
- **publicada** — o dono publica; o gate automático (frontmatter válido, scan do `guard`, segredo embutido bloqueia) cria uma versão **imutável** em `data_dir/skill-catalog/<nome>/v<N>/`. Qualquer usuário pode **clonar**.
- **clone** — cópia privada e editável, com `.origin.json` (nome + versão). Nova versão publicada ⇒ "atualização disponível"; atualizar sobrescreve edições locais só com confirmação. **O clone nunca recebe credenciais**: o usuário cria as dele com os nomes de `requires_keys`.
- **org (corporativa)** — o admin promove escolhendo **grupos** (ou todos, `*`); cópia em `data_dir/org-skills/<nome>`, editável só por admin. Acesso = grant individual ∪ `org_skill_access` do grupo do usuário.
- **Credenciais na promoção** — por chave de `requires_keys` o admin escolhe: (a) **promover** para o store corporativo (copia a credencial do publicador, cifrada, ou usa um valor digitado) com grant à skill; ou (b) **não promover** — quem executa usa a credencial própria. A credencial própria do usuário vence a corporativa de mesmo nome.
- Tudo (publish, clone, promote, demote, acesso) fica em `skill_catalog_audit`.

API: usuário `/api/catalog` (publish, list, clone, updates, withdraw); admin `/admin/catalog` (promote, access, demote).

## Isolamento

- Usuário comum **NÃO VÊ** skills privadas de outros: namespaces e paths separados, `realpath` estrito dentro do próprio `USER_HOME` (invariante nº 9).
- Admin lê todas; o backoffice tem quadro catálogo com estado, grants e uso.

## Sincronização de skills org

- Materializadas no home do usuário (`skills/<nome>` com marcador `.org-managed`; sync no spawn do worker). O sync só toca pastas com o marcador — skill do usuário homônima nunca é sobrescrita nem apagada.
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
