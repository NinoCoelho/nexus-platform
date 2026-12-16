# Checklist manual de validação dos clientes (blocos B, C, D)

O que dá para checar sem tela/aparelho já foi validado de forma estática e automatizada (manifesto, i18n, build, testes, contrato do relay). Esta lista é o que **só uma pessoa com GUI/aparelho** consegue fechar.

Convenções: `<SERVIDOR>` = origem pública do gateway em HTTPS (ex.: `https://nexus.empresa.com`). Em desenvolvimento local use o gateway da sua máquina (porta padrão 18900), só para Chrome/satélite — o iOS recusa `http://` fora de build Debug.

Pré-requisitos de servidor (uma vez, administrador):

- [ ] `GET <SERVIDOR>/relay/version` responde JSON com `supported_protocol_versions: [1]`.
- [ ] `platform.toml`: `[workers] bridge_tools` incluindo `page` (e as tools do satélite que você usa, p. ex. `"terminal,page"`). Sem `page` o painel do Chrome conecta, mas o agente não age nas abas.
- [ ] Uma conta de teste com bot ativo e idioma da conta configurável para trocar entre pt/en/es.

---

## B. Chrome (extensão remota)

Instalar:

1. [ ] `cd chrome && ./build.sh` (roda os testes) e `chrome://extensions` → Modo desenvolvedor → *Carregar sem compactação* → `chrome/dist/unpacked`. Alternativa: baixar de `<SERVIDOR>/downloads/chrome`.
2. [ ] Esperado: sem erros no cartão da extensão (botão *Erros* ausente); nome e descrição no idioma do Chrome.

Conectar:

3. [ ] Clique no ícone → painel lateral abre → tela **Conectar**. Servidor `<SERVIDOR>`, e-mail e senha da conta de teste.
4. [ ] Esperado: o Chrome pede permissão de acesso à origem; ao aceitar, o painel entra. Selo do ícone: `●` verde.
5. [ ] Recusar a permissão de origem: esperado mensagem de erro clara, sem conectar.

Chat e HITL:

6. [ ] Enviar uma mensagem: resposta chega em streaming. Recarregar o painel no meio do turno: o turno é retomado.
7. [ ] Provocar um `ask_user` ou confirmação de tool: o cartão HITL aparece no painel; responder segue o turno.

Page tool (precisa de `page` em `bridge_tools`):

8. [ ] Abrir uma página qualquer e pedir "leia esta página e resuma". Esperado: roda sem perguntar (leitura).
9. [ ] Pedir "clique no botão X" ou "digite Y no campo Z". Esperado: selo `1` laranja + cartão *Permitir/Negar*. Negar: o agente recebe `user_denied`. Permitir: a ação acontece na aba.
10. [ ] Campo de senha: pedir para digitar nele. Esperado: recusa.
11. [ ] Fechar o painel por mais de 45 s e pedir uma ação na página pelo web: o agente recebe `extension_offline`.

Idioma:

12. [ ] Conta em `es` → painel e menu de contexto (botão direito → "Perguntar ao Nexus…") em espanhol; conta em "seguir dispositivo" → idioma do Chrome; idioma não suportado → inglês.

Sair:

13. [ ] Menu da conta → Sair: volta à tela Conectar; o token antigo passa a dar 401.

---

## C. iOS

Build (automatizado já passou; o aparelho é o que falta):

1. [ ] Xcode → abrir `ios/Nexus.xcodeproj` → target Nexus → Signing: escolher seu *Team* (o `project.yml` não fixa) → rodar no aparelho (iOS 17+).
2. [ ] No simulador, testes com Keychain exigem assinatura ad hoc: `xcodebuild test -scheme Nexus -destination 'platform=iOS Simulator,name=iPhone 17 Pro' CODE_SIGN_IDENTITY="-" CODE_SIGNING_ALLOWED=YES CODE_SIGNING_REQUIRED=YES` → esperado 47 testes, 0 falhas. (Com `CODE_SIGNING_ALLOWED=NO` 9 asserções de Keychain falham por limitação do destino, não por bug.)

No aparelho:

3. [ ] Web → Configurações → Dispositivos → **Conectar iPhone**: pede a senha; errada → recusa; certa → mostra o QR (sem texto de endereço/código) com contagem de 10 min. O QR só vale uma vez ("Gerar outro QR" cria outro).
4. [ ] App: tela "Conectar o aparelho" (sem campos de e-mail/senha) → **Escanear QR** → pede a câmera → ler o QR → entra sozinho; lista de bots; abrir um chat; mensagem chega em streaming; fechar/abrir o app mantém a sessão. O QR já usado ou vencido → "QR inválido ou expirado".
5. [ ] Revogar o iPhone na web (Configurações → Dispositivos): na próxima ação o app volta a "Escanear QR" com o aviso "Este aparelho foi desconectado". Sem rede: o app **não** perde o pareamento.
6. [ ] HITL: provocar `ask_user`/confirmação; responder pelo app.
7. [ ] Vault: abrir uma nota e um anexo.
8. [ ] Push: aceitar a permissão após o login; com o app em segundo plano, disparar um aviso (HITL pendente); esperado notificação. Exige `aps-environment` e credenciais APNs no servidor (`POST /api/devices/push` deve registrar o token).
9. [ ] Idioma: trocar o idioma da conta na web (pt/en/es) e reabrir o app → textos mudam; "seguir dispositivo" → idioma do iOS; Ajustes do iOS → Nexus mostra as permissões (câmera/fotos/microfone, se houver) no idioma do aparelho.
10. [ ] Ajustes → "Sair desta conta": volta ao login; token revogado no servidor.

---

## D. Satélite (Tauri, macOS)

Instalar:

1. [ ] `cd satellite/src-tauri && cargo tauri build --bundles app` e `../scripts/make_dmg.sh` (em sessão com interface, `--bundles dmg` também serve). Instalar o `.dmg`/`.app` em `/Applications`.
2. [ ] Primeiro abrir: se o Gatekeeper bloquear (build sem notarização), botão direito → Abrir. Esperado: ícone na barra de menus (sem Dock) e janela de pareamento.

Parear:

3. [ ] Na web (`<SERVIDOR>`): Configurações → Dispositivos → **Conectar este computador** (ou o card do chat). Deve **pedir a senha**; depois mostra “Abrir o app” (convite de 10 min, uso único).
4. [ ] Clicar **Abrir o app** (`nexusplatform://pair?server=…&code=…`) → o app abre perguntando "Parear com *host*?" — **nunca pareia sozinho**. Conferir que o host é o do `<SERVIDOR>`, confirmar.
5. [ ] Caminho manual (alternativa): digitar servidor + código curto (`XXXX-XXXX`) no app. O mesmo código não funciona uma segunda vez.
5b. [ ] Passo a passo inicial: pasta de trabalho (a 1ª é a padrão), confirmações, nome/abrir ao ligar, resumo. Conferir que a janela não redimensiona e que as telas do assistente não rolam. Reabrir em Configurações → “Rever o passo a passo inicial”.
6. [ ] Esperado: estado **Conectado** (anel + ponto na bandeja); o dispositivo aparece na web (lista de dispositivos); token gravado no Keychain (Acesso às Chaves, serviço `br.com.opex.nexus-platform.satellite`).
7. [ ] Link com host diferente do seu servidor: o diálogo deve mostrar esse host para você poder negar.

Uso:

8. [ ] Configurações: liberar uma pasta de teste. No chat web, pedir "liste os arquivos de <pasta>" → executa (leitura não pede confirmação).
9. [ ] Pedir "crie o arquivo teste.txt na pasta" → diálogo de confirmação local (Permitir / Sempre nesta pasta / Negar). Negar → agente recebe `rejected_by_device`.
10. [ ] Pedir um comando de terminal longo (`sleep 120`) e clicar Parar no web: o processo deve morrer no Mac (`ps`).
11. [ ] Pendências: fechar o satélite (Sair), pedir uma ação local pelo chat (agente recebe `device_offline`), reabrir o satélite → item "Pendências (N)" e confirmação local mesmo para a ação já pedida; "Negar" encerra sem executar.
12. [ ] Revogar: apagar o dispositivo na web → em até 60 s o satélite vai a **Não pareado** e apaga o token do Keychain.
13. [ ] Pausar/Retomar pela bandeja: pausado → ações locais não executam (confirme o comportamento que o agente recebe e anote).
14. [ ] Idioma: conta em `en`/`es` → janela, bandeja, notificação e diálogos de pasta no idioma; conta "seguir dispositivo" → idioma do macOS.
15. [ ] Reiniciar o Mac: o satélite sobe sozinho (LaunchAgent `--hidden`) e reconecta.

Versão mínima:

16. [ ] Subir `min_app_version` do servidor acima da versão instalada: o satélite deve mostrar `upgrade_required` e o link de download atualizado (`/api/satellite/download`).

---

## Observações da validação estática

- Satélite: o app nunca envia `pending_ack` com `decision: "deferred"` (só `executing`/`rejected`); o servidor aceita `deferred`, então "adiar" ainda não é um caminho exposto na UI. Se o dono quiser o botão "Depois", é feature nova (não é regressão).
- iOS: warnings de compilação não bloqueantes em `BotsView.swift`, `ChatView.swift` (código inalcançável após `return`, linha 285) e `PartViews.swift` (isolamento de ator, erro em Swift 6).

### Pareamento por código (extensão Chrome)
- [ ] Web → Configurações → Dispositivos → **Conectar extensão do Chrome**: pede a senha de novo e só então mostra o passo a passo e `XXXX-XXXX` com contagem regressiva. Senha errada não mostra código.
- [ ] Clicar no ícone da extensão várias vezes seguidas (inclusive depois de ~1 min parado): **abre, fecha, abre**.
- [ ] Extensão → aba **Código de pareamento** → servidor + código → **Conectar**: entra sem digitar senha (a extensão não tem campo de senha); o Chrome pede a permissão da origem uma vez.
- [ ] Reabrir o Chrome: a extensão volta conectada (renova pelo token de dispositivo).
- [ ] Web → **Revogar** a extensão: em até ~5 min (próxima renovação) ou ao abrir o painel, a extensão mostra "Este computador foi desconectado".
- [ ] Usar o mesmo código duas vezes ou depois de 10 min: erro "Código inválido ou expirado".
- [ ] Com SSO ativo: entrar na web por SSO, gerar o código e parear (a extensão não pede senha).
