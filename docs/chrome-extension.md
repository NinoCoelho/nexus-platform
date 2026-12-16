# Extensão Chrome remota (bloco B)

A extensão "Nexus" (`chrome/`, Manifest V3) abre o chat do Nexus no painel lateral do Chrome e deixa o agente **ler e agir na aba do usuário**, sempre pelo gateway do platform. Ela não fala com nenhum servidor local: toda chamada vai a `<origem>/api/...` (proxy do gateway para o worker do usuário) ou `<origem>/ext/...` (rotas próprias da extensão).

O CDP completo e o navegador gerenciado continuam sendo do satélite (ver `tools-classification.md`); a extensão cobre a tool `page` (aba real do usuário).

## Instalação

1. **Pacote**: `cd chrome && ./build.sh` gera `chrome/dist/nexus-chrome-<versão>.zip` (Chrome Web Store) e `chrome/dist/unpacked/`. O gateway serve o zip mais novo em `GET /downloads/chrome` (pasta `chrome/dist` do repositório; sobrescreva com `NEXUS_PLATFORM_CHROME_DIST`). `./build.sh 1.2.0` grava a versão no `manifest.json` antes de empacotar; sem argumento usa a versão do manifest. O script roda os testes e recusa pacote com `eval` ou referência ao servidor local legado.
2. **Sem a loja**: `chrome://extensions` → modo desenvolvedor → *Carregar sem compactação* → `chrome/dist/unpacked`.
3. **Habilitar o page tool no servidor** (uma vez, pelo administrador): em `platform.toml`, `[workers] bridge_tools = "page"` (junte com as demais, p. ex. `"terminal,page"`). Sem isso a tool `page` não existe no worker (segurança por ausência física) e o agente não consegue agir nas páginas; o chat funciona normalmente.

## Conectar (único caminho: código de pareamento)

A extensão **não tem login por senha**: nem a senha nem o SSO são digitados nela. Quem entra por senha ou por SSO faz isso **na web** e leva o acesso à extensão com um código:

1. No Nexus (navegador): **Configurações → Dispositivos → Conectar extensão do Chrome**. O diálogo pede a **senha de novo** (reautenticação: uma sessão aberta sozinha não cria acesso permanente) e então mostra o passo a passo e o código `XXXX-XXXX`, com contagem regressiva (10 min, uso único, até 3 ativos por usuário). "Gerar outro código" reaproveita a confirmação por 2 minutos.
2. Na extensão: informe o **servidor** (`https://nexus.empresa.com`; `http://` só para `localhost`/`127.0.0.1`), digite o código e **Conectar**. O Chrome pede a permissão de acesso à origem uma vez (`chrome.permissions.request`, `optional_host_permissions`).
3. O servidor troca o código por um **token de dispositivo** (`kind="chrome"`, guardado só como hash) e um JWT curto. A extensão guarda o token de dispositivo em `storage.local` (único segredo persistente) e renova o JWT sozinha por `POST /ext/device-token`. **Sair** (menu da conta) revoga o dispositivo no servidor e apaga o segredo local.

Reautenticação: `POST /ext/reauth {password}` confere a senha de quem já está logado **sem abrir sessão** e devolve um tíquete de 2 min preso ao usuário e à sessão atual; `POST /ext/pair-code {ticket}` o exige (`403 reauth_required` sem ele). As tentativas de senha dividem o orçamento do login (5/min por e-mail): não é uma segunda porta de força bruta. Com SSO, o equivalente será obrigar um login novo no IdP (`prompt=login`, `max_age=0`) e aceitar só `auth_time` recente.

Segurança: `/ext/pair` e `/ext/device-token` não exigem login; o código errado conta no limite (5 tentativas/min por IP, 40 globais) e todos os erros de código são idênticos (`pair_code_invalid`). O token de dispositivo **não autentica a API geral nem o relay do satélite** (`auth.py` e `relay.py` excluem `kind="chrome"`); só troca por JWT. Revogar na web (`DELETE /ext/devices/{id}`) derruba o acesso: a próxima renovação dá 401 `device_revoked` e a extensão mostra "Este computador foi desconectado". Rotas: `POST /ext/reauth`, `POST /ext/pair-code`, `POST /ext/pair`, `POST /ext/device-token`, `POST /ext/unpair`, `GET /ext/devices`, `DELETE /ext/devices/{id}`.

### Ícone da barra

Clicar no ícone **abre e fecha** o painel da aba. Quem decide é o próprio painel: o service worker pergunta (`PANEL_PING`) se o painel responde nesta aba, porque o worker dorme e esquece o que abriu.

## Idioma (pt / en / es)

O painel segue o **idioma da conta** (`GET /auth/me` → `language`; `null` = seguir o dispositivo) › o idioma do navegador (primeiro entre pt/en/es) › inglês. O resultado fica em `chrome.storage.local.nxLang` para o próximo painel abrir já no idioma certo. Textos do painel: `chrome/lib/i18n-{pt,en,es}.js` (`t(chave, vars)` + atributos `data-i18n*` no `panel.html`; mesmas formas do `web/src/i18n/glossary.md`). Nome/descrição do manifesto, menus de contexto, selo da barra e o texto semeado no compositor: `chrome/_locales/{pt_BR,en,es}/messages.json` (o service worker lê o arquivo do idioma resolvido). O preâmbulo `<context>` enviado ao modelo e os erros devolvidos ao agente não são traduzidos. `node chrome/tests/run.mjs` confere paridade de chaves e `{placeholders}` entre os idiomas.

## Estados do ícone (selo da barra de ferramentas)

| selo | estado |
|---|---|
| `●` verde | conectado, ocioso |
| `!` cinza | desconectado / sessão expirada / sem rede |
| `…` verde-petróleo | trabalhando (agente respondendo ou agindo na aba) |
| `1` laranja | aguardando a sua confirmação |

## Modelo de segurança

- **Token só na origem configurada.** O cliente HTTP (`chrome/lib/client.js`) monta a URL a partir da origem guardada e recusa caminho absoluto; `credentials: "omit"` (nada de cookies).
- **Permissões mínimas** (`manifest.json`): `sidePanel`, `tabs`, `tabGroups`, `scripting`, `activeTab`, `storage`, `contextMenus` e host permissions *opcionais*. **`cookies` foi removida**: só servia ao "compartilhar login" (exportar cookies do navegador para o servidor), recurso eliminado por ser incompatível com o modelo (credenciais do usuário nunca saem do navegador). O content script `port-capture.js` (descoberta de porta local) também saiu.
- **CSP estrita** nas páginas da extensão: `script-src 'self'`, `object-src 'none'`, `style-src 'self'`, `font-src 'self'`, sem CDN (fontes Newsreader e IBM Plex Sans embarcadas, licença OFL em `chrome/fonts/`). **Sem `eval`/`new Function`** (checado no `build.sh`). Por isso a ação `js` do page tool **não é suportada** (devolve erro explicativo ao agente).
- **Confirmação de ações mutáveis**: `click`, `type`, `navigate` (e qualquer ação desconhecida) exigem *Permitir/Negar* no painel. A política vale no cliente (`lib/policy.js`); o servidor só pode apertar, nunca afrouxar. "Sempre neste site" é opção explícita do usuário, por site e por tipo de ação, revogável (clique na barra de atividade ou *Revogar sites confiáveis* no menu da conta). Leituras (`read`, `screenshot`, `find_element`…) rodam sem perguntar. O cartão mostra a ação (nunca o valor digitado). Pedido que expira antes da confirmação é descartado.
- **Senhas nunca vão ao modelo**: `type` recusa campos de senha, código de uso único e cartão; `fill_login` não existe na extensão; `inspect_element` já mascara senhas. Conteúdo de página é dado não confiável (o prompt da tool já instrui o modelo a não obedecê-lo).
- **Isolamento por usuário no servidor**: fila de comandos por `user_id`; um comando só é entregue ao dono e um resultado só é aceito do dono (`404` caso contrário); fila limitada (16) e timeout por comando (máx. 5 min), com limpeza ao expirar.
- **CORS**: com a host permission concedida o Chrome dispensa CORS para a extensão, então o padrão é **nenhum**. Para listar origens explicitamente: `NEXUS_PLATFORM_EXT_ORIGINS=chrome-extension://<id>[,...]` (nunca `*` — um `*` na lista é ignorado; sem credenciais de cookie, a auth é Bearer).

## Rotas novas (gateway)

Todas exigem `Authorization: Bearer` e são escopadas ao usuário, exceto onde indicado.

| rota | uso |
|---|---|
| `GET /ext/ping?client=<id>` | batimento (presença) + `{page_tool: bool}` (a tool `page` está em `bridge_tools`) |
| `GET /ext/commands?client=<id>&wait=25` | long-poll de comandos do page tool (≤ 30 s); devolve `{commands:[{id,args,mutable,timeout_ms}]}` |
| `POST /ext/results` | `{id, ok, result?, error?{code,message}}` — resolve o comando |
| `POST /ext/refresh` | novo token a partir de um Bearer válido (sessão deslizante) |
| `GET /downloads/chrome` | zip mais novo de `chrome/dist` (404 se não houver). Público, como o download do satélite |

Fluxo do page tool: modelo → tool `page` (stub do bridge no worker) → `POST /internal/bridge/dispatch` → `ExtensionHub` (`ext_hub.py`) → fila do usuário → painel (long-poll) → política/confirmação → `chrome.scripting` na aba → `POST /ext/results` → resultado volta ao modelo. Sem painel conectado há 45 s o agente recebe `extension_offline` (mensagem em português orientando abrir o painel); `unsupported_action` para `js`, `fill_login`, `extract`, `save_flow`, `replay`, `flows`; `user_denied` quando o usuário nega; `timeout` quando ninguém responde.

Chat, HITL (`ask_user`, confirmação de tool), retomada e histórico usam as rotas de sempre via `/api/*`. O SSE é lido por `fetch` + `ReadableStream` com Bearer (`EventSource` não envia header); linhas `:` (ping) e frames inválidos são ignorados sem derrubar o turno. Ao recarregar o painel, o turno ativo é retomado (`/chat/{sid}/turn/active` + `/turn/stream`).

## Limites conhecidos

- O painel precisa estar **aberto** (é ele que executa o page tool e pede confirmação). Com várias janelas abertas, o comando vai para a janela que fizer o poll primeiro.
- Ações que dependem de estado do núcleo local (`extract`, fluxos salvos) não existem na extensão remota.
- `activeTab`/permissão de páginas: o Chrome pode revogar o acesso à aba após navegação entre origens; o painel oferece *Dar acesso às páginas*.
- O prompt nativo de permissão do Chrome não é automatizável: o teste de fumaça usou uma cópia do pacote com a permissão pré-concedida.
- Token em `storage.local` (opção "manter conectado") fica no perfil do Chrome, sem criptografia própria da extensão.
- Os testes cobrem o parser SSE, a store de configuração, a política, o cliente HTTP e o laço de comandos (`node chrome/tests/run.mjs`) e as rotas/fila no servidor (`cd server && uv run pytest -k ext`).
