# satellite — Tauri 2 app (local tool host, stateless)

Tray app (macOS menu bar) that lets Nexus Platform use **this computer**: terminal, files,
browser (CDP), coding CLIs, and site logins — always over an **outbound** connection (`wss://<server>/relay/ws`),
with local confirmation and inside the folders the user allowed.

Architecture, security, and decisions: [`docs/satellite.md`](../docs/satellite.md). Bridge contract:
[`docs/bridge-protocol.md`](../docs/bridge-protocol.md).

## Install on Linux servers (x86_64 and aarch64/Ampere) — one line

In Settings → Devices → Pair, generate the code and run **on the server**:

```bash
curl -fsSL https://YOUR-GATEWAY/download/satellite/install.sh | sudo sh -s -- \
  --server https://YOUR-GATEWAY --code XXXX-XXXX
```

It downloads the binary from the gateway itself (checks the SHA-256), creates the `nexus-satellite` user, pairs, and starts the
systemd service. Safe default: **observer** profile (read-only). Variations: `--profile autonomous --policy FILE --allow-dir /srv`,
`--groups docker`, `--version 0.1.0`; update = run it again (without a code); remove = `--uninstall`.
Prerequisite: GTK/WebKit runtime libs (`libwebkit2gtk-4.1-0 libgtk-3-0`; the script tells you what is missing).

The gateway only serves what is in `<data_dir>/satellite-dist/`. **On every release** (after pushing the tag
`satellite-vX.Y.Z`), run `satellite/scripts/publish.sh [X.Y.Z]`: it waits for CI to attach the Linux `.tar.gz` files, builds and attaches the
Mac DMG (CI does not run macOS), checks the SHA-256s, copies everything to `satellite-dist/` (keeps the 2 newest versions), and
confirms at `/relay/version`. Without it the one-liner keeps installing the old version. Without systemd (e.g. NAS): `--no-service`
installs just the binary.

## Prerequisites

- Rust (cargo ≥ 1.82), Node ≥ 20 + npm, macOS 11+ (tested target: macOS arm64).
- Optional: Tauri CLI v2 (`cargo install tauri-cli --locked --version "^2"`) for `cargo tauri dev/build`.
  **Not required** — see “Without the CLI” below.

## Develop

```bash
cd satellite
npm install
npm run dev                         # frontend only (http://localhost:1420), with sample data:
                                    #   ?mock=unpaired | connected | pending | paused | link  &view=settings  &theme=dark
cargo tauri dev                     # full app with hot reload (needs the Tauri CLI)
```

Outside Tauri the frontend uses sample data (`src/api.ts`); inside Tauri it talks to Rust via `invoke`.

## Build and run

```bash
cd satellite
npm install && npm run build        # produces dist/ (embedded in the binary by the custom-protocol feature)
cd src-tauri
cargo build --release               # binary: target/release/nexus-satellite
./target/release/nexus-satellite    # window + status bar icon

# Headless mode (servers/tests). The token stays in memory ONLY (without --keychain):
NEXUS_SATELLITE_CODE=<pairing code XXXX-XXXX> ./target/release/nexus-satellite --headless \
  --server https://nexus.example.com --data-dir /tmp/nx --allow-dir ~/Projects [--auto-approve] [--keychain]
```

`--auto-approve` approves local confirmations without asking — **for tests only**. The pairing code
goes through env (`NEXUS_SATELLITE_CODE`) so it does not show up in `ps`. Logs: `<data>/logs/satellite.log`
(`~/Library/Application Support/br.com.opex.nexus-platform.satellite/`); `NEXUS_SATELLITE_STDERR=1` also writes to stderr.

### Without the Tauri CLI

`cargo build --release` is enough: the default `custom-protocol` feature embeds `dist/`. The CLI only adds
packaging (.app/.dmg, `Info.plist` with the `nexus://` and `nexusplatform://` schemes, icons).

## Package (.app / .dmg)

```bash
cd satellite
cargo tauri build --bundles app          # → src-tauri/target/release/bundle/macos/Nexus Satélite.app
./scripts/make_dmg.sh                    # → .../bundle/dmg/Nexus-Satelite_<version>_aarch64.dmg (plain hdiutil)
```

`cargo tauri build --bundles dmg` uses AppleScript/Finder to style the window and **hangs in a session
with no GUI** (SSH, CI without WindowServer): use `make_dmg.sh` in those cases.

To publish the installer on the gateway itself, copy the `.dmg` to `<data_dir>/satellite-dist/`
(`GET /api/satellite/download` lists, `GET /download/satellite/<file>` serves).

### Signing and notarization (required to distribute)

The local build comes out *ad-hoc* signed — Gatekeeper blocks it on other machines. To distribute:

```bash
export APPLE_SIGNING_IDENTITY="Developer ID Application: Company (TEAMID)"
export APPLE_ID=... APPLE_PASSWORD=<app password> APPLE_TEAM_ID=TEAMID   # notarization
cargo tauri build --bundles app && ./scripts/make_dmg.sh
xcrun stapler staple "src-tauri/target/release/bundle/macos/Nexus Satélite.app"
```

**Not done here** (no certificate). While the app is *ad-hoc* signed, every rebuild changes the binary's identity and macOS may ask for Keychain permission again (“Always allow”). The app needs no special entitlements beyond the default
(outbound network, Keychain, child processes); with *Hardened Runtime* `disable-library-validation` is not needed.

## Icons

The app icon (the "n." with a red dot, same as the web, admin, and Chrome extension) comes from
`node scripts/gen-brand-icons.mjs` at the repo root (png + `.icns` via `iconutil` on macOS).
`python3 scripts/gen_icons.py` regenerates only the 4 monochrome tray variants (connected,
disconnected, pending, paused), with no external dependencies.

## Tests

```bash
cd satellite/src-tauri
cargo test            # unit + tools + log + integration with a real gateway
cargo clippy --all-targets
```

The integration test (`tests/integration_gateway.rs`) starts the Python gateway on a **free port with temporary
data** (`tests/support/serve_test_gateway.py`, via `uv run` in `server/`), pairs the binary in
`--headless`, and dispatches `terminal`, `terminal_job`, and `filesystem` through `/internal/bridge/dispatch`. It
**skips** (without failing) if `uv` or `server/` do not exist or with `NEXUS_SATELLITE_SKIP_INTEGRATION=1`.
It never touches the owner's gateway (port 18900) nor uses real credentials.

## Pairing

1. On the site: **Settings → Devices → Connect this computer** (or the chat card). The web **asks for the password** and generates a
   single-use invite (10 min).
2. **Open the app** (link `nexusplatform://pair?server=…&code=…`) → the app shows “Pair with *server*?” and **only pairs
   after the confirmation click**. The app exchanges the code for a device token; the token never goes through a URL.
3. Alternative: type *server + code* in the app. After pairing, a step-by-step flow asks for working folder,
   confirmations, and the computer's name.

The token goes to the **Keychain** (service `br.com.opex.nexus-platform.satellite`); `settings.json` never contains it.
