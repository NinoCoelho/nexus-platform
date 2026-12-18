# satellite — app Tauri 2 (tool host local, stateless)

App de bandeja (menu bar do macOS) que deixa o Nexus Platform usar **este computador**: terminal, arquivos,
browser (CDP), CLIs de código e login em sites — sempre por conexão **de saída** (`wss://<servidor>/relay/ws`),
com confirmação local e dentro das pastas que o usuário liberou.

Arquitetura, segurança e decisões: [`docs/satellite.md`](../docs/satellite.md). Contrato do bridge:
[`docs/bridge-protocol.md`](../docs/bridge-protocol.md).

## Instalar em servidores Linux (x86_64 e aarch64/Ampere) — uma linha

Em Configurações → Dispositivos → Parear, gere o código e rode **no servidor**:

```bash
curl -fsSL https://SEU-GATEWAY/download/satellite/install.sh | sudo sh -s -- \
  --server https://SEU-GATEWAY --code XXXX-XXXX
```

Baixa o binário do próprio gateway (confere o SHA-256), cria o usuário `nexus-satellite`, pareia e sobe o serviço
systemd. Padrão seguro: perfil **observer** (só leitura). Variações: `--profile autonomous --policy FILE --allow-dir /srv`,
`--groups docker`, `--version 0.1.0`; atualizar = rodar de novo (sem código); remover = `--uninstall`.
Pré-requisito: libs de runtime GTK/WebKit (`libwebkit2gtk-4.1-0 libgtk-3-0`; o script avisa o que falta).

O gateway só serve o que estiver em `<data_dir>/satellite-dist/`. **A cada release** (depois de empurrar a tag
`satellite-vX.Y.Z`), rode `satellite/scripts/publish.sh [X.Y.Z]`: espera o CI anexar os `.tar.gz` Linux, compila e anexa o
DMG do Mac (o CI não roda macOS), confere os SHA-256, copia tudo para `satellite-dist/` (mantém as 2 versões mais novas) e
confirma em `/relay/version`. Sem isso o one-liner continua instalando a versão antiga. Sem systemd (ex.: NAS): `--no-service`
instala só o binário.

## Pré-requisitos

- Rust (cargo ≥ 1.82), Node ≥ 20 + npm, macOS 11+ (alvo testado: macOS arm64).
- Opcional: Tauri CLI v2 (`cargo install tauri-cli --locked --version "^2"`) para `cargo tauri dev/build`.
  **Não é obrigatório** — veja “Sem o CLI” abaixo.

## Desenvolver

```bash
cd satellite
npm install
npm run dev                         # só o frontend (http://localhost:1420), com dados de exemplo:
                                    #   ?mock=unpaired | connected | pending | paused | link  &view=settings  &theme=dark
cargo tauri dev                     # app completo com hot reload (precisa do Tauri CLI)
```

Fora do Tauri o frontend usa dados de exemplo (`src/api.ts`); dentro do Tauri fala com o Rust por `invoke`.

## Compilar e rodar

```bash
cd satellite
npm install && npm run build        # gera dist/ (embutido no binário pela feature custom-protocol)
cd src-tauri
cargo build --release               # binário: target/release/nexus-satellite
./target/release/nexus-satellite    # janela + ícone na barra de status

# Modo sem interface (servidores/testes). O token fica SÓ em memória (sem --keychain):
NEXUS_SATELLITE_CODE=<código de pareamento XXXX-XXXX> ./target/release/nexus-satellite --headless \
  --server https://nexus.exemplo.com --data-dir /tmp/nx --allow-dir ~/Projetos [--auto-approve] [--keychain]
```

`--auto-approve` aprova confirmações locais sem perguntar — **só para testes**. O código de pareamento
vai por env (`NEXUS_SATELLITE_CODE`) para não aparecer em `ps`. Logs: `<dados>/logs/satellite.log`
(`~/Library/Application Support/br.com.opex.nexus-platform.satellite/`); `NEXUS_SATELLITE_STDERR=1` também escreve no stderr.

### Sem o CLI do Tauri

`cargo build --release` basta: a feature padrão `custom-protocol` embute `dist/`. O CLI só acrescenta o
empacotamento (.app/.dmg, `Info.plist` com os esquemas `nexus://` e `nexusplatform://`, ícones).

## Empacotar (.app / .dmg)

```bash
cd satellite
cargo tauri build --bundles app          # → src-tauri/target/release/bundle/macos/Nexus Satélite.app
./scripts/make_dmg.sh                    # → .../bundle/dmg/Nexus-Satelite_<versão>_aarch64.dmg (hdiutil simples)
```

`cargo tauri build --bundles dmg` usa AppleScript/Finder para estilizar a janela e **trava em sessão
sem interface gráfica** (SSH, CI sem WindowServer): use `make_dmg.sh` nesses casos.

Para publicar o instalador no próprio gateway, copie o `.dmg` para `<data_dir>/satellite-dist/`
(`GET /api/satellite/download` lista, `GET /download/satellite/<arquivo>` serve).

### Assinatura e notarização (necessárias para distribuir)

O build local sai com assinatura *ad-hoc* — o Gatekeeper bloqueia em outras máquinas. Para distribuir:

```bash
export APPLE_SIGNING_IDENTITY="Developer ID Application: Empresa (TEAMID)"
export APPLE_ID=... APPLE_PASSWORD=<senha de app> APPLE_TEAM_ID=TEAMID   # notarização
cargo tauri build --bundles app && ./scripts/make_dmg.sh
xcrun stapler staple "src-tauri/target/release/bundle/macos/Nexus Satélite.app"
```

**Não foi feito aqui** (sem certificado). Enquanto o app for assinado *ad-hoc*, cada rebuild muda a identidade do binário e o macOS pode pedir permissão de Keychain de novo (“Sempre permitir”). O app não precisa de entitlements especiais além do padrão
(rede de saída, Keychain, filho de processos); com *Hardened Runtime* não é necessário `disable-library-validation`.

## Ícones

O ícone do app (o "n." com ponto vermelho, igual ao do web, admin e extensão Chrome) vem de
`node scripts/gen-brand-icons.mjs` na raiz do repo (png + `.icns` via `iconutil` no macOS).
`python3 scripts/gen_icons.py` regenera só as 4 variantes monocromáticas da bandeja (conectado,
desconectado, pendência, pausado), sem dependências externas.

## Testes

```bash
cd satellite/src-tauri
cargo test            # unitários + tools + log + integração com gateway real
cargo clippy --all-targets
```

A integração (`tests/integration_gateway.rs`) sobe o gateway Python numa **porta livre com dados
temporários** (`tests/support/serve_test_gateway.py`, via `uv run` em `server/`), pareia o binário em
`--headless` e despacha `terminal`, `terminal_job` e `filesystem` por `/internal/bridge/dispatch`. Ela
**pula** (sem falhar) se `uv` ou `server/` não existirem ou com `NEXUS_SATELLITE_SKIP_INTEGRATION=1`.
Nunca toca o gateway do dono (porta 18900) nem usa credenciais reais.

## Pareamento

1. No site: **Configurações → Dispositivos → Conectar este computador** (ou o card do chat). A web **pede a senha** e gera um
   convite de uso único (10 min).
2. **Abrir o app** (link `nexusplatform://pair?server=…&code=…`) → o app mostra “Parear com *servidor*?” e **só pareia
   após o clique de confirmação**. O app troca o código por um token de dispositivo; o token não passa por URL.
3. Alternativa: digitar *servidor + código* no app. Depois de parear, um passo a passo pergunta pasta de trabalho,
   confirmações e nome do computador.

O token vai para o **Keychain** (serviço `br.com.opex.nexus-platform.satellite`); `settings.json` nunca o contém.
