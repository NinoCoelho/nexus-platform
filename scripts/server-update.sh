#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Nexus Platform — self-update do servidor (roda NO host Oracle a1, user opc,
# disparado pelo timer systemd --user nexus-updater.timer a cada 15 min).
#
# Fluxo:
#   git fetch origin --tags --prune
#   → tag v* mais nova (git tag --list 'v*' --sort=-v:refname | head -1)
#   → igual à versão em .deployed-version? sai 0 EM SILÊNCIO (no-op do timer)
#   → nova: checkout -f da tag → uv sync --frozen → systemctl --user restart
#     nexus-platform → health check (~90 s, curl /health)
#   → saudável: grava .deployed-version e loga sucesso
#   → não saudável: ROLLBACK automático (checkout/sync/restart do estado
#     anterior + health check) e sai non-zero
#
# Contratos:
#   - Não-interativo (systemd timer, sem tty).
#   - NUNCA toca em ~/.nexus-platform (dados do platform) — só o checkout em
#     ~/nexus-platform. O gateway sabe onde estão os dados pelo platform.toml;
#     trocar código não mexe neles.
#   - Restart falho NÃO é rollback: rollback só por health check falho (se o
#     restart retorna erro o script sai non-zero com o código NOVO no disco).
#   - O servidor tem deploy key read-only: git fetch funciona, download de
#     asset de release via API não — por isso a release é uma TAG (ver
#     .github/workflows/release.yml), nunca um asset.
#
# Log com timestamp: ~/nexus-platform/.update.log (e stdout → journald).
# Overrides por variável de ambiente: NEXUS_REPO, NEXUS_HEALTH_URL, NEXUS_UNIT,
# NEXUS_HEALTH_WAIT, XDG_RUNTIME_DIR.

set -eu

REPO="${NEXUS_REPO:-$HOME/nexus-platform}"            # checkout do platform no servidor
VERSION_FILE="$REPO/.deployed-version"                # versão em produção
LOG_FILE="$REPO/.update.log"
HEALTH_URL="${NEXUS_HEALTH_URL:-http://127.0.0.1:18900/health}"
UNIT="${NEXUS_UNIT:-nexus-platform}"
WAIT_SECS="${NEXUS_HEALTH_WAIT:-90}"                  # janela total do health check
# systemctl --user sem sessão loginctl aberta precisa do runtime do uid (opc = 1000 → /run/user/1000)
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"

# ── utilidades ───────────────────────────────────────────────────────────────

# Log: timestamp no arquivo (.update.log) e no stdout (o journald captura p/ o service)
log() {
  local linha
  linha="$(date '+%Y-%m-%d %H:%M:%S') $*"
  printf '%s\n' "$linha"
  printf '%s\n' "$linha" >>"$LOG_FILE" 2>/dev/null || true
}

# uv: PATH → ~/.local/bin/uv → ~/.uv-venv/bin/uv (nessa ordem)
find_uv() {
  if command -v uv >/dev/null 2>&1; then
    command -v uv
    return 0
  fi
  local c
  for c in "$HOME/.local/bin/uv" "$HOME/.uv-venv/bin/uv"; do
    [ -x "$c" ] && { printf '%s\n' "$c"; return 0; }
  done
  return 1
}

# Saudável até $1 segundos: curl no /health, tentativa a cada 3 s (última tentativa no fim)
health_wait() {
  local deadline=$(( $(date +%s) + $1 ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    curl -fsS -m 5 "$HEALTH_URL" >/dev/null 2>&1 && return 0
    sleep 3
  done
  curl -fsS -m 5 "$HEALTH_URL" >/dev/null 2>&1
}

# Deploy de um ref (tag v* ou sha): checkout -f + uv sync --frozen + restart
# do unit. NÃO faz health check nem rollback — quem decide é o chamador.
deploy_ref() {
  local ref="$1"
  git checkout -f "$ref"
  ( cd "$REPO" && "$UV" sync --frozen )
  systemctl --user restart "$UNIT"
}

# ── fluxo ────────────────────────────────────────────────────────────────────

UV="$(find_uv)" || { log "ERRO: uv não encontrado (PATH, ~/.local/bin/uv, ~/.uv-venv/bin/uv)"; exit 1; }
[ -d "$REPO/.git" ] || { log "ERRO: $REPO não é um checkout git"; exit 1; }
cd "$REPO"

git fetch origin --tags --prune

tag="$(git tag --list 'v*' --sort=-v:refname | head -1)"
[ -n "$tag" ] || { log "ERRO: nenhuma tag v* no origin — rode o workflow release (.github/workflows/release.yml) primeiro"; exit 1; }

atual="$(cat "$VERSION_FILE" 2>/dev/null || true)"
nova="${tag#v}"

if [ "$atual" = "$nova" ]; then
  # no-op do timer (roda 15 em 15 min): silencioso de propósito
  exit 0
fi

# Ref anterior p/ rollback: a versão registrada (tag v<atual>); sem registro
# (primeiro deploy), volta para o HEAD atual do checkout.
if [ -n "$atual" ]; then
  ref_anterior="v$atual"
else
  ref_anterior="$(git rev-parse HEAD)"
fi

log "implantando $tag (versão registrada: ${atual:-<nenhuma>}; rollback p/ $ref_anterior se a saúde falhar)"

if ! deploy_ref "$tag"; then
  # restart falho ≠ rollback (contrato): sai com o código novo no disco
  log "ERRO: checkout/uv sync/restart de $tag falhou — sem rollback (restart falho não é gatilho); ver journalctl --user -u $UNIT"
  exit 1
fi

if health_wait "$WAIT_SECS"; then
  printf '%s\n' "$nova" > "$VERSION_FILE"
  log "v$nova no ar e saudável ($HEALTH_URL) — .deployed-version atualizado"
  exit 0
fi

log "SAÚDE FALHOU em $HEALTH_URL após implantar $tag — revertendo para $ref_anterior"
if deploy_ref "$ref_anterior" && health_wait "$WAIT_SECS"; then
  # .deployed-version continua com a versão anterior: é exatamente o estado do checkout agora
  log "rollback ok: $ref_anterior no ar e saudável — .deployed-version segue em ${atual:-<nenhuma>}"
  exit 1
fi
log "CRÍTICO: rollback para $ref_anterior também não ficou saudável — intervenção manual (journalctl --user -u $UNIT)"
exit 1
