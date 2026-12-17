# App iOS remoto do Nexus Platform

App nativo (SwiftUI, iOS 17+) que fala com o **gateway** do platform: pareamento por
QR (sem senha no aparelho), chat com os bots do usuário, vault, HITL e avisos por push. Nasceu
do app iOS do nexus original (`/Volumes/Projetos/nexus/ios`), trocando o pareamento
por QR/tailnet por um QR gerado pelo gateway, depois de a senha ser confirmada na web.

Código em `ios/` (projeto Xcode gerado por XcodeGen a partir de `ios/project.yml`;
o `Nexus.xcodeproj` também está versionado).

## Build

```sh
# compila para o simulador, sem assinatura
xcodebuild -project ios/Nexus.xcodeproj -scheme Nexus \
  -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build

# testes unitários (56). O Keychain só funciona em app assinado — mesmo ad-hoc:
xcodebuild test -project ios/Nexus.xcodeproj -scheme Nexus \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro' \
  CODE_SIGN_IDENTITY="-" CODE_SIGNING_ALLOWED=YES CODE_SIGNING_REQUIRED=YES

# após editar ios/project.yml
cd ios && xcodegen generate
```

Para rodar em aparelho: defina `DEVELOPMENT_TEAM` no Xcode (o `project.yml` não fixa
time). Bundle id: `br.com.opex.nexus-platform`; nome exibido "Nexus".
Build sem assinatura (`CODE_SIGNING_ALLOWED=NO`) roda no simulador, mas **sem
Keychain**: a sessão vive só em memória e se perde ao fechar o app.

## Configuração e uso

1. Na **web**: Configurações → Dispositivos → **Conectar iPhone** → confirmar a senha → aparece um QR.
   O QR carrega o endereço do servidor e um código de uso único (10 min); a pessoa não vê nem digita nenhum dos dois.
   O endereço vem de `[server] public_url` do `platform.toml` (ou `NEXUS_PLATFORM_PUBLIC_URL`); sem isso, da origem
   em que a web foi aberta — o iPhone precisa alcançá-lo. Na **tailnet** basta o nome MagicDNS com a porta do
   gateway, sem `tailscale serve` e sem HTTPS (ex.: `http://<máquina>.<tailnet>.ts.net:18900`): o app aceita HTTP só
   para `*.ts.net` e IPs 100.64.0.0/10 (WireGuard já criptografa), com a exceção de ATS correspondente nos
   `Info.plist`; qualquer outro endereço exige HTTPS. O gateway escuta em `0.0.0.0` por padrão no
   `scripts/nexus.sh` (`--host 127.0.0.1` restringe).
2. No **app**: tela "Conectar o aparelho" → **Escanear QR**. Não existe login por senha no iPhone.
3. O app troca o código por um **token de dispositivo** (`POST /mobile/pair`, `kind="ios"`, hash no banco, revogável em
   Configurações → Dispositivos) + um JWT curto. O token de dispositivo é o único segredo persistente (Keychain); ele só
   serve para renovar o JWT (`POST /mobile/device-token`) e **não** autentica a API geral.
4. Todas as rotas passam a `<servidor>/api/...` (o gateway repassa ao worker do usuário).
5. Ajustes -> "Sair desta conta": `POST /mobile/unpair` (revoga este aparelho), remove o registro de push e apaga o
   token do aparelho. Revogar pela web faz o app voltar à tela do QR no próximo 401.

### Idioma (pt-BR · en · es)
Regra: idioma da **conta** (`GET /auth/me` -> `language`; `null` = seguir o aparelho) >
idioma do **aparelho** (primeiro de pt/en/es nas preferências) > inglês. Textos em
`ios/Nexus/Localizable.xcstrings` (chave = texto em pt-BR; plurais por variação) e
`InfoPlist.xcstrings` (permissões; seguem só o idioma do aparelho). Literais do SwiftUI
são localizados pelo `.environment(\.locale, ...)` da raiz; strings montadas em código
usam `L10n.tr(...)`. A lógica fica em `Support/Localization.swift` (`AppLanguage`,
`LanguageStore`); `ServerStore.refreshLanguage()` lê `/auth/me`. Glossário e tom: os
mesmos do web (`web/src/i18n/glossary.md`). Texto novo: adicione a chave com as 3 línguas
(o `LocalizationTests` falha se faltar alguma).

### Expiração de sessão
O JWT é curto e se renova sozinho pelo token de dispositivo (401 → `/mobile/device-token` → repete a requisição, uma vez;
vale para REST e para a abertura de SSE). Falha de rede na renovação **não** derruba o aparelho. Só a revogação pelo
servidor (`device_revoked`) apaga o token de dispositivo e leva de volta à tela "Escanear QR", com o aviso
"Este aparelho foi desconectado". Não há senha guardada no aparelho.

## Cofre: visualizações ricas
`VaultFileView` escolhe a visualização por extensão + frontmatter (`Features/Vault/VaultKind.swift`, espelha
`web/src/components/vault/kind.ts`): **kanban** (colunas com snap, arrastar/“Mover para…”, editar/criar cartão),
**calendário** (grade mensal + agenda do dia, criar/editar/concluir evento; recorrentes só título/notas/lembrete),
**data-table** (cartões, busca, visões salvas, editar/criar/excluir linha; `formula`/`rollup` só leitura), **dashboard**
(kpi, barras, linhas, pizza, tabela via Swift Charts; somente leitura), **CSV/TSV**, imagem (zoom) e PDF.
No topo do cofre, a seção “Apps” lista calendário, quadros e bancos. Edição de schema, importação e config de
colunas continuam só na web. Rotas em `Core/NexusClient+Vault.swift`, modelos em `Core/VaultModels.swift`.

**Aba Apps** (`Features/Vault/AppsView.swift`, ícone `square.grid.2x2`, entre Conversas/Navegador e Cofre): seletor
com **Calendário**, **Quadros**, **Bancos** e **Painéis**. Painéis = bancos cujo dashboard
(`GET vault/dashboard?folder=`) existe e tem widgets; são carregados no pai (um `Section` vazio nunca roda `.task`).

**Documentos binários** (`.pptx`, `.docx`, `.xlsx` etc.): `VaultDocumentView` baixa o arquivo bruto
(`vault/raw`) para `caches/vault-docs/<uuid>/` e abre no QuickLook, com botão de compartilhar. Antes caíam no
leitor markdown e apareciam em branco.

**Edição de notas markdown** (`NoteEditorView`): o botão de lápis no leitor abre um editor em tela cheia (texto
bruto, monoespaçado, frontmatter incluído). Salvar fica desabilitado até haver mudança e grava via
`PUT vault/file` (`{path, content}`); cancelar ou deslizar com alterações pede confirmação. O “+” numa pasta
cria `<pasta>/<nome>.md` com um título e abre a nota (nunca sobrescreve uma existente). Kanban, calendário e
tabelas continuam com editores próprios.

Chat: mensagens do assistente sem texto visível (só chamadas de ferramenta) não renderizam bolha nem rodapé.
O chat renderiza tabelas markdown (`TableBlockView`).
O chat renderiza tabelas markdown (`TableBlockView`).

Dev: `ios/tools/fake_server.py` tem fixtures de todas essas telas; em Debug,
`NEXUS_DEBUG_VAULT_NOTE=<caminho>` abre o arquivo direto (ex.: `Projetos/Quadro.md`),
`NEXUS_DEBUG_TAB=apps`, `NEXUS_DEBUG_APPS_SECTION=calendar|boards|databases|dashboards` e
`NEXUS_DEBUG_VAULT_EDIT=1` (abre o editor da nota). O servidor falso não tem `PUT /api/vault/file`.

## Segurança
- **HTTPS obrigatório.** `ServerURL.normalize` recusa `http://`. Exceção só em build
  Debug e só para `localhost`/`127.0.0.1`/`::1`; o ATS espelha isso: `Info.plist`
  (Release) não tem exceção nenhuma, `Info-Debug.plist` abre `NSExceptionDomains` apenas
  para esses hosts. Verificado: o Info.plist do .app Release não contém
  `NSAppTransportSecurity`.
- Token e senha opcional: Keychain, `AfterFirstUnlockThisDeviceOnly` (não sincroniza
  nem entra em backup). UserDefaults guarda só endereço e e-mail.
- Credenciais só vão ao servidor informado; nenhum serviço externo é usado.
- Hooks de teste (`NEXUS_DEBUG_SERVER/EMAIL/PASSWORD`, `NEXUS_DEBUG_TAB`,
  `NEXUS_DEBUG_SESSION`, `NEXUS_DEBUG_NOPUSH`) existem só em `#if DEBUG` e leem variáveis
  de ambiente do simulador (`SIMCTL_CHILD_*`); nunca gravam nem imprimem.

## SSE
`Core/SSE.swift`: o parser ignora linhas `:` (`: ping` a cada ~15 s), `data: KEEPALIVE`,
campos desconhecidos e frames inválidos (um `delta` com JSON quebrado vira delta vazio;
não derruba o turno). Linhas JSON "nuas" viram evento sem nome (como o cliente web).
`delta` e `thinking` são eventos distintos. A divisão em linhas é feita à mão porque
`URLSession.AsyncBytes.lines` descarta linhas vazias (que delimitam frames).
O evento `context` alimenta o anel de contexto (também lido de `GET /api/sessions/{id}/usage`).

## Funcionalidades
- Conversas: um bot = uma conversa contínua (modelo do app original); histórico e
  arquivo por bot (toque longo / ícone de relógio); fila de mensagens durante o turno.
- HITL: `ask_user` (confirmar, escolher, texto, formulário) e confirmação de tool
  mutável, ao vivo pelo canal de eventos e ao reabrir a sessão (`/pending`).
- Anexos: câmera, fototeca, arquivos, colar; sobem ao vault e a mensagem referencia o caminho.
- Cofre: árvore, leitura, busca; links `vault://pasta/nota.md` nas respostas abrem a nota
  numa folha (espaços e acentos são codificados antes do parse do markdown). Links só
  funcionam em sintaxe markdown ``[texto](vault://...)``, não em texto solto.
- Seleção de modelo: **removida**. O gateway decide (estratégias/NAIE) e o worker não
  conhece o catálogo do gateway.
- Aba Navegador: só aparece se `/api/status` informar `browser_remote_control`.
- Tema: papel/tinta (`Support/Theme.swift` espelha `web/src/styles/tokens.css`), claro/escuro
  automático. Newsreader (OFL, instâncias estáticas 400/600 romano e itálico geradas da
  fonte variável do `@fontsource-variable/newsreader`) nas respostas; SF na interface
  (Plex não foi empacotada). Ícone "N." e launch screen novos.
- Textos em pt-BR (literais traduzidos no código; sem Localizable.strings). Alguns textos
  secundários do app original (BrowserView, partes de Voice/PartViews) podem continuar em inglês.

## Push
- App: pede permissão **depois** do login, registra no APNs e envia o token a
  `POST /api/devices/push` `{token, platform:"ios", bundleId, environment}`;
  `DELETE /api/devices/push` no logout.
- Servidor (arquivos novos `routes_devices.py`, `push_apns.py`; troca pontual em `app.py`):
  tabela `push_devices` (token PK, user_id, bundle_id, environment) criada com
  `CREATE IF NOT EXISTS`; upsert idempotente, o token migra para a conta que registrou por
  último; DELETE só remove o do próprio usuário. Teste: `server/tests/test_devices_push.py`.
- **Envio real desligado.** `push_apns.NullPushSender` (`enabled=False`) é o padrão em
  `app.state.platform.push_sender`; a rota responde `deliverable:false`. Para ligar:
  implementar `PushSender` (HTTP/2 em api.push.apple.com, JWT ES256 com chave .p8, team id e
  key id da conta Apple) e plugá-lo; `list_user_tokens(store, user_id)` dá os destinos.
  O app já abre a conversa certa quando a notificação traz `session_id`.
- O entitlement `aps-environment` é `development`; builds de distribuição precisam de
  perfil com Push habilitado.

## Share Extension
**Não implementada.** Exigiria App Group + keychain access group compartilhados com o
app (assinatura com time real) para a extensão reaproveitar o token; sem assinatura não
dá para validar aqui. Caminho: target `NexusShare` em `project.yml`, grupo
`group.br.com.opex.nexus-platform`, enviar texto/URL/imagem a `POST /api/vault/upload`.

## Servidor falso e screenshots
`ios/tools/fake_server.py` imita o contrato (login, /api/*, SSE com ping e frame inválido)
com credenciais por variável de ambiente (`FAKE_EMAIL`, `FAKE_PASSWORD`);
`ios/tools/shot.sh` relança o app no simulador com os hooks de debug e captura a tela.

## Limitações
- Não testado contra um gateway real com workers (só servidor falso + testes unitários);
  não testado em aparelho físico nem com APNs real.
- Voz (ditado/TTS) e transcrição dependem de rotas do worker que podem não existir no platform.
- Sem refresh token no gateway (ver "Expiração de sessão").
- Um único servidor/conta por vez.
