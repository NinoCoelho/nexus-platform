# satellite — app Tauri 2 (tool host local, stateless)

**Status: fase 2 — NÃO iniciar antes da aprovação de [`docs/bridge-protocol.md`](../docs/bridge-protocol.md)** (regra do plano §12.2: contrato antes de código).

## O que será

App Tauri 2, **tool host stateless** (sem loop próprio — split-brain impossível por construção):

- tools locais: `terminal`, filesystem, browser/CDP (perfis dedicados), `delegate` (CLIs de código), `site_credential_fill` (segredo só via ticket single-use — bridge §8)
- conexão **outbound-only** `wss://<servidor>/relay/ws` com device token (tabela `devices`, revogável em 1 clique)
- UI de bandeja: status de conexão, pendências aguardando confirmação mutável, pareamento por código de login
- download no próprio site; auto-update consultando `min_app_version`/`supported_protocol_versions` do gateway

Cada instalação registra um `device_id` (desktop, notebook…). Pendências chegam roteadas por device (`docs/pending-ops.md`); mutáveis parkadas > 2 min ou enfileiradas offline **sempre** pedem confirmação local (bridge §7).
