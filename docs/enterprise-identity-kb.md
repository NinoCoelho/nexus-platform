# Identidade corporativa, Base de Conhecimento e SharePoint (Fase 5)

Escopo: login OIDC com Entra ID (augmenta a senha), Base de Conhecimento (KB)
global em `/kb` e SharePoint como RAG com **permission trimming**. Plano mestre
§9; invariantes §10 (nº 2, 9, 10, 15, 16) valem integralmente.

> **Status de verificação.** Tudo foi testado com IdP e Graph **falsos**
> (`httpx.MockTransport`, ver `server/tests/enterprise_fakes.py`). Nenhum tenant
> Entra real foi usado: o comportamento ao vivo (formatos reais de claims,
> `/permissions` do SharePoint, limites de throttling, consentimento) **não foi
> verificado**. Faça o checklist da seção 8 no primeiro tenant real.

## 1. Mapa de peças

| Peça | Onde |
|---|---|
| Config (`[auth.oidc]`, `[sharepoint]`, `[kb]`) | `server/.../enterprise_config.py` (+ campo `enterprise` em `config.py`) |
| Tabelas (mesmo `platform.db`) | `enterprise_store.py` (settings, identidade Entra, mapa de grupos, state/handoff OIDC, grants da KB, status de sync, drives) |
| OIDC (code + PKCE, JWKS, JIT, grupos) | `oidc.py`, `routes_oidc.py` |
| Graph app-only (token, paginação, download) | `graph.py` |
| Índice único FTS5 + ACL + autorização na consulta | `knowledge.py` (`knowledge.db`, separado do `platform.db` e dos vaults) |
| KB em arquivos (`<data_dir>/kb/<espaço>/…`) | `knowledge.py::KnowledgeBase`, `routes_kb.py` |
| Extratores PDF/docx/xlsx/pptx → markdown | `kb_extractors.py` (stdlib + `pypdf`, sem dependência nova) |
| Conector SharePoint + sync incremental | `sharepoint.py` |
| Agregado, agendador e job de diretório | `enterprise.py` (`app.state.platform.enterprise`) |
| Admin (config, mapa de grupos, papéis, status) | `routes_identity.py`; web: Admin → "Empresa" |
| Tools do agente `kb_search` / `kb_read` / `kb_propose` | `worker/.../kb_tools.py` → `POST /internal/kb/{search,read,propose}`. `kb_propose` não publica: cria proposta pendente (tabela `kb_proposals`, máx. 20 por usuário) que master/kb-editor revisa em `/kb/proposals` (UI: Conhecimento → Sugestões) |
| UI "Conhecimento" e citações `kb://` | `web/src/screens/Knowledge.tsx`, `components/kb/KbLink.tsx` |

Toda a pasta de estado é `<NEXUS_PLATFORM_HOME>` (`.nexus-platform`); nada usa `.nexus`.

## 2. Registrar o app no Entra ID

Recomendado: **dois registros de app** (menor privilégio) — um para o login/diretório e
outro para o SharePoint. Pode ser um só (basta usar o mesmo client ID/segredo nas duas seções).

### 2.1 App de login (OIDC + diretório)

> **Assistente.** Em Admin → Identidade (Entra ID) há um passo a passo com checkpoints
> (`POST /admin/identity/oidc/check`): `config` (tenant/client/segredo), `tenant` (metadata OIDC),
> `secret` (token app-only; dicas para AADSTS7000215 segredo inválido — copiou o *Secret ID*, 7000222
> expirado, 700016 client inexistente), `graph` (consentimento de `User.Read.All`/`GroupMember.Read.All`;
> só *warn*) e `redirect` (http fora de localhost = falha). "Ativar" só habilita sem falhas.
> A Redirect URI exibida vem do host usado pelo admin (`Origin`) e é gravada no passo 1.

1. Entra admin center → *App registrations* → *New registration*. Nome: `Nexus Platform`.
   *Supported account types*: **Single tenant** (nunca multi-tenant: o `iss`/`tid` é fixado no tenant).
2. *Redirect URI* (plataforma **Web**): `https://<host-do-gateway>/auth/oidc/callback`
   (exatamente o valor do campo "Redirect URI" no Admin; atrás de proxy reverso, preencha-o
   explicitamente — o gateway só deduz pelo host da requisição). Para testes locais:
   `http://127.0.0.1:18900/auth/oidc/callback`.
3. *Certificates & secrets* → *New client secret*. Guarde o valor (só aparece uma vez).
4. *Token configuration* → *Add groups claim* → **Security groups** → no ID token emita
   **Group ID**. (Mais de 200 grupos gera "overage": o gateway resolve via Graph, ver abaixo.)
   Opcional: *optional claims* `email`, `upn` no ID token.
5. *API permissions* (Microsoft Graph):
   - **Delegated**: `openid`, `profile`, `email` (login).
   - **Application** (só se usar o job de diretório e/ou overage de grupos):
     `User.Read.All` e `GroupMember.Read.All`.
   - Clique **Grant admin consent** — sem o consentimento do admin os application permissions não valem.

### 2.2 App do SharePoint

1. Novo registro, single tenant, sem redirect URI (fluxo app-only).
2. Client secret como acima.
3. *API permissions* → Microsoft Graph → **Application**:
   `Sites.Read.All` e `Files.Read.All` (leitura de bibliotecas, delta, conteúdo e `/permissions`).
   *Grant admin consent*.
   - Alternativa de menor alcance: `Sites.Selected` + concessão por site
     (`POST /sites/{id}/permissions` com role `read`). Valide em ambiente de teste que a
     listagem de `/permissions` por item continua autorizada nesse modo — não foi verificado.
4. Nenhuma permissão de escrita é pedida: o conector é somente leitura.

### 2.3 Onde cada valor entra

No Admin → **Empresa → Identidade (Entra ID)** e **SharePoint**: tenant (GUID ou domínio),
client ID e o **client secret** (campo write-only: salvar substitui; o valor é gravado como
credencial **org** cifrada — `entra-client-secret` / `sharepoint-client-secret` — e nunca volta
por API). Alternativamente, deixe tudo em `platform.toml` e cadastre só o segredo na UI.

## 3. `platform.toml`

```toml
[auth.oidc]
enabled = true
tenant = "00000000-0000-0000-0000-000000000000"   # GUID (ou domínio); nunca "common"
client_id = "11111111-1111-1111-1111-111111111111"
client_secret_credential = "entra-client-secret"  # NOME da credencial org (write-only)
redirect_uri = "https://nexus.empresa.com/auth/oidc/callback"
allowed_domains = ["empresa.com"]                 # vazio = ninguém entra (falha fechada)
auto_provision = true                             # JIT: cria a conta no 1º login
link_existing = true                              # liga conta local de mesmo e-mail
link_master = false                               # contas master NÃO são ligadas por e-mail
label = "Entrar com Microsoft"
sync_minutes = 60                                 # job de diretório; 0 = só manual
# authority = "https://login.microsoftonline.com/<tenant>/v2.0"   # override (nuvens soberanas)

[sharepoint]
enabled = true
tenant = "00000000-0000-0000-0000-000000000000"
client_id = "22222222-2222-2222-2222-222222222222"
client_secret_credential = "sharepoint-client-secret"
sites = ["empresa.sharepoint.com:/sites/rh", "empresa.sharepoint.com:/sites/juridico"]
libraries = ["Documentos", "Políticas"]           # vazio = todas as document libraries do site
sync_minutes = 60                                 # delta incremental; 0 = só manual
acl_refresh_minutes = 60                          # releitura das ACLs (o delta não avisa permissão)
acl_max_age_hours = 48                            # ACL mais velha que isso = documento invisível (0 = off)
max_file_mb = 25

[kb]
enabled = true
max_doc_kb = 512
```

O Admin pode sobrescrever os campos **não secretos** (tabela `enterprise_settings`); a config
efetiva é toml + overrides. Mudanças valem sem reiniciar.

## 4. Login Microsoft (OIDC)

Fluxo: `GET /auth/oidc/login` → IdP → `GET /auth/oidc/callback` → `302 /?oidc_code=…` →
a SPA faz `POST /auth/oidc/exchange` e recebe a sessão normal (JWT curto + linha em
`auth_sessions`, revogável — invariante nº 10). O JWT **nunca** trafega em URL; o `oidc_code`
é de uso único e vale 60 s.

Validações, em ordem: `state` de uso único (10 min) → troca do code com `client_secret` +
**PKCE S256** → id_token: `alg` só **RS256**, assinatura pelo JWKS do issuer (refetch por `kid`
desconhecido no máx. 1×/min), `iss` igual ao issuer da metadata do tenant, `aud` = client ID,
`exp`/`nbf` (tolerância 60 s), `nonce` (tempo constante) e `tid` = tenant do issuer →
domínio do e-mail na allowlist → conta.

**Conta**: (1) já ligada por `(tid, oid)`; (2) senão, conta local com o mesmo e-mail (se
`link_existing`; master só com `link_master`); (3) senão, JIT se `auto_provision` (conta com senha
aleatória inutilizável — entra só por Microsoft); (4) senão `not_provisioned`. Conta
`disabled` nunca entra. O botão "Entrar com Microsoft" só aparece quando `GET /auth/oidc/status`
diz `enabled` (a senha continua funcionando).

**Grupos Entra → platform** (Admin → Identidade → mapa de grupos): por Object ID do grupo,
define o **grupo/plano** do platform e/ou o papel **Editor da KB**. Aplicado a cada login e no
job de diretório. Vários grupos mapeados com plano: vale o primeiro por ordem de rótulo.
O papel `kb-editor` concedido pelo mapa é retirado quando o usuário sai do grupo; papel dado
manualmente pelo admin nunca é rebaixado pelo mapa. `master` nunca é concedido nem tirado.

**Diretório** (`sync_minutes` ou botão): para cada identidade ligada consulta
`/users/{oid}`; `404` ou `accountEnabled=false` ⇒ conta `disabled` + **todas as sessões
revogadas**; volta ao diretório ⇒ reativa só o que o próprio job desligou. Erro transitório
(5xx/rede) **nunca** desativa. Contas master não são desativadas pelo job (têm senha; evita
lockout do dono) — só marcadas. Também atualiza os grupos (`getMemberObjects`, transitivo).

**Overage**: se o id_token traz `_claim_names.groups`, os grupos vêm do Graph (precisa de
`GroupMember.Read.All`); se falhar, usa os grupos do token (possivelmente vazios) — nunca amplia.

Códigos de erro mostrados no login (`?oidc_error=`): `domain`, `not_provisioned`, `not_linked`,
`master_link`, `disabled`, `token_invalid`, `token_expired`, `state`, `exchange`, `config`,
`idp_unreachable`, `idp_denied`, `not_enabled`. Detalhes nunca vão ao navegador nem ao log.

## 5. Base de Conhecimento (`/kb`)

- **Espaços** = pastas `<data_dir>/kb/<espaço>/` (nome `[a-z0-9_-]`, `sp` reservado). Documentos
  são `.md` em qualquer subpasta (até 8 níveis; ≤ `max_doc_kb`). Separado dos vaults de usuário.
- **Escrita**: `master` e `kb-editor` (criar espaço/documento, editar, excluir documento).
  Excluir espaço e administrar permissões: **só master**.
- **Leitura**: por grant de **grupo** no espaço (`PUT /kb/spaces/{espaço}/grants`, subject = id do
  grupo ou `*` = todos). Espaço sem grant ⇒ só master/kb-editor enxergam (falha fechada).
  `kb-editor` lê todos os espaços (necessário para editar) — decisão registrada na seção 9.
- **Indexação**: cada escrita reindexa no FTS5; no boot o disco é reconciliado
  (`reindex_all`: adiciona/atualiza/remove). Busca híbrida lexical (ver 6.4).
- **Agente**: tools somente-leitura `kb_search(query)` e `kb_read(uri)` (core set do
  `tool_discovery`, registradas **só** quando há conteúdo: algum espaço ou SharePoint ligado —
  `NEXUS_PLATFORM_KB=1` no spawn). O worker **não** lê arquivos da KB: chama o gateway com o
  token efêmero de instância, que resolve o dono do worker e aplica grant/ACL na consulta.
  Resultados trazem `cite_as` = ``[título](kb://…)``; a descrição da tool manda citar.
- **Citação**: `kb://<espaço>/<caminho>.md` e `kb://sp/<biblioteca>/<caminho>`. No chat, o link
  abre popup (como `vault://`) com "Abrir em Conhecimento"; o popup busca com a sessão do
  usuário — sem acesso, "não encontrado". Texto de documento é tratado como dado: o retorno da
  tool inclui aviso para não seguir instruções contidas nele.
- **404 idêntico** para "não existe" e "sem permissão" (não vaza existência).
- **UI** (Conhecimento): árvore de espaços, busca, leitura em coluna editorial, editor markdown
  para kb-editor, "Novo documento/espaço", copiar citação, permissões por grupo (master).

## 6. SharePoint como RAG

### 6.1 Pipeline
`sites` → `/sites/{host:/path}` → `/sites/{id}/drives` (filtra `libraries`) →
`/drives/{id}/root/delta` (o `@odata.deltaLink` fica em `sp_drives`; `410 resyncRequired`
recomeça do zero) → por arquivo suportado (`pdf docx xlsx pptx md txt csv`, ≤ `max_file_mb`):
ACL do item → download (302 seguido **sem** o header Authorization — o token do app não vai ao
CDN) → extração para markdown → chunks (~1200 chars) → índice com a ACL.
Execução manual: botão no Admin ou `POST /admin/sharepoint/sync`; agendada por `sync_minutes`.
Status (última execução, contadores, bibliotecas) em `GET /admin/sharepoint/status` e no Admin.

### 6.2 Permission trimming (o ponto crítico)
1. Cada documento tem `kacl(doc, identidade)`; a consulta FTS faz `JOIN` com a ACL **dentro da
   própria SQL** — nada é buscado e filtrado depois (o `LIMIT` nunca "gasta" linhas proibidas).
   O índice é único; a ACL do documento vale para todos os seus chunks.
2. Identidades do usuário = `oid:` + `upn:` (UPN e e-mail) + `grp:` (grupos do id_token/Graph),
   gravadas no login Microsoft. **Usuário sem login Entra não tem identidade** ⇒ não vê SharePoint
   (conta local com e-mail igual ao da ACL não herda nada). Master também é filtrado pela própria
   identidade — não há bypass de administrador.
3. ACL do item = permissões com role de leitura (`read`/`write`/`owner`/`sp.*` exceto
   `limited access`), de `grantedToV2` e `grantedToIdentitiesV2`, já incluindo o herdado.
   Entendidos: usuário (oid/e-mail), grupo Entra, e claims de site (`i:0#.f|membership|upn`,
   `c:0o.c|federateddirectoryclaimprovider|<gid>` = grupo M365).
4. **Falha fechada**: ACL vazia/não resolvida ⇒ indexado *invisível* (`acl_state=unresolved`) e
   retentado a cada execução; erro ao reler ACL ⇒ invisível (não mantém a velha); ACL mais velha
   que `acl_max_age_hours` ⇒ invisível na consulta (sync parado não vaza conteúdo revogado).
5. Links de compartilhamento `anonymous`/`organization` **não** concedem acesso; grupos legados
   do site (`siteGroup`) não são expansíveis pelo Graph ⇒ ignorados.
6. O delta do Graph não notifica mudança só de permissão: cada execução relê as ACLs vencidas
   (`acl_refresh_minutes`). Mudança de grupo do usuário vale na próxima consulta após o login /
   job de diretório (as identidades são lidas por requisição, sem cache).

### 6.3 Extratores
docx (títulos, listas, tabelas → tabela markdown), xlsx (cada planilha → `## nome` + tabela, até
5000 linhas), pptx (`## Slide n`), pdf (`pypdf`, até 400 páginas; PDF escaneado/sem texto fica
vazio e é ignorado; protegido por senha, ignorado). Tudo com limite de tamanho descomprimido.
Erro de extração em um arquivo não derruba a sincronização (conta em `errors`).

### 6.4 Busca híbrida
Três listas BM25 do FTS5 (`porter unicode61`, diacríticos ignorados) fundidas por RRF:
termos em AND, termos em OR com prefixo, e casamento no título. **Não há embeddings**
(decisão: ver seção 9); GraphRAG não é aplicado a esta base (o motor existente é por-vault e
indexaria conteúdo sem ACL).

## 7. Modelo de segurança

| Ameaça | Mitigação |
|---|---|
| Vazamento de KB/SharePoint a quem não tem grant/ACL | Autorização na SQL da consulta, por requisição; 404 idêntico; testes negativos |
| Worker lendo a KB direto | O worker só fala com `/internal/kb/*` (token de instância → dono); sem acesso a arquivos/índice |
| Token forjado/trocado no OIDC | RS256 + JWKS, `iss`/`aud`/`exp`/`nonce`/`tid`, `alg` whitelist (rejeita HS256/none) |
| CSRF/replay do callback | `state` único com TTL; PKCE S256 |
| JWT em URL/histórico | Código de handoff de uso único (60 s) trocado por POST |
| Takeover por e-mail | Tenant único; domínios allowlist; master não é ligado por e-mail; conta já ligada a outro `oid` é recusada |
| Segredo do app exposto | Credencial org cifrada (Fernet), write-only, nunca em resposta/log/prompt (nº 15); chaves nunca saem do gateway (nº 2) |
| Egress do token Graph | Redirect de download seguido sem Authorization; `nextLink` fora do Graph configurado é recusado |
| Zip-bomb / XML malicioso nos extratores | Limite por parte descomprimida; expat do Python bloqueia expansão de entidades |
| Path traversal na KB | Validação lexical + `realpath` dentro do espaço (nº 9); `.md` apenas; symlinks ignorados na reindexação |
| Ex-funcionário continua com acesso | Job de diretório desativa + revoga sessões; ACL expira se o sync parar |
| Prompt injection via documento | Resultado da tool marcado como dado; o agente tem só tools de leitura da KB |

## 8. Checklist para o primeiro tenant real (não verificado aqui)

1. Login: redirect URI exato; claim `groups` presente (ou overage + `GroupMember.Read.All`);
   `preferred_username` = UPN esperado; domínio na allowlist.
2. Confirmar que `iss` do token = `issuer` da metadata do tenant (v2.0).
3. Diretório: `User.Read.All` consentido; testar usuário desativado e removido.
4. SharePoint: rodar a sincronização em uma biblioteca pequena e comparar, documento a
   documento, a ACL indexada com a do SharePoint (em especial itens herdados e
   compartilhamentos por link) — o Graph pode devolver formas de identidade não cobertas
   pelos testes (ex.: `siteUser` sem `loginName`); o efeito é sempre *menos* acesso, nunca mais.
5. Throttling (429/`Retry-After`): hoje um 429 vira erro do item/execução (a ACL fica invisível e
   é retentada); se a biblioteca for grande, ajuste `sync_minutes` ou acrescente backoff.

## 9. Decisões tomadas sem o dono (revisáveis)

- **Config em duas camadas** (toml + overrides do Admin); segredos só por credencial org nomeada.
- **Identidade de SharePoint só vem do login Entra** (nunca do e-mail local) e vale também para o master.
- **Papel `kb-editor`** lê todos os espaços; grants por grupo valem só para usuários comuns.
- **`*` = todos os usuários** como subject de grant; espaço sem grant é invisível a não-editores.
- **App-only** (client credentials) no Graph; fluxo *device* não foi implementado.
- **Busca lexical híbrida** em vez de embeddings (baixar modelos no gateway fugiria do escopo e
  exigiria ACL em vetores); GraphRAG não aplicado por não existir variante com ACL.
- **Master nunca é desativado pelo job de diretório** e não é ligado por e-mail sem `link_master`.
- **Falha fechada agressiva** em ACL (invisível até provar o contrário), mesmo ao custo de
  documentos "sumirem" temporariamente em falhas do Graph.
- Tools `kb_search`/`kb_read` entraram no *core set* do `tool_discovery` (inertes se não registradas).

## 10. Testes

```
cd server && uv run pytest -q -p no:cacheprovider -k "oidc or kb or sharepoint"
```
`test_enterprise_oidc.py` (válido, assinatura/nonce/exp/aud/iss/tid/alg inválidos, domínio negado,
provisionamento, ligação, grupos, diretório), `test_enterprise_kb.py` (autorização positiva e
negativa, indexação, citação, worker), `test_enterprise_sharepoint.py` (extração, trimming,
delta, relitura de ACL, falha fechada, expiração). Fakes em `server/tests/enterprise_fakes.py`.
