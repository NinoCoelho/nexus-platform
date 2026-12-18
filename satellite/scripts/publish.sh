#!/usr/bin/env bash
# Pós-release do satélite: leva TODOS os instaladores de uma versão para o gateway.
#
#   satellite/scripts/publish.sh            # versão = tag satellite-v* mais nova
#   satellite/scripts/publish.sh 0.2.0      # versão explícita
#   satellite/scripts/publish.sh --no-mac   # só Linux (sem compilar o DMG)
#   satellite/scripts/publish.sh --keep 2   # mantém só as 2 versões mais novas no gateway (padrão: 2)
#
# Fluxo (rode depois de empurrar a tag `satellite-vX.Y.Z`):
#   1. espera o CI (satellite-linux) anexar os .tar.gz Linux ao release;
#   2. compila o .app + DMG do Mac aqui (CI não roda macOS) e anexa ao release (+ .sha256);
#   3. baixa tudo do release, confere SHA-256 e copia para <data_dir>/satellite-dist/
#      (o gateway só serve o que estiver lá: sem isto o `curl | sudo sh` instala versão velha);
#   4. confere em /relay/version que o gateway passou a anunciar a versão.
#
# Env: NEXUS_PLATFORM_DATA_DIR (padrão ~/.nexus-platform), NEXUS_PLATFORM_GATEWAY (padrão http://localhost:18900).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DATA="${NEXUS_PLATFORM_DATA_DIR:-$HOME/.nexus-platform}"
GATEWAY="${NEXUS_PLATFORM_GATEWAY:-http://localhost:18900}"
VER=""; MAC=1; KEEP=2
while [ $# -gt 0 ]; do
  case "$1" in
    --no-mac) MAC=0; shift ;;
    --keep) KEEP="${2:?}"; shift 2 ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    -*) echo "opção desconhecida: $1" >&2; exit 2 ;;
    *) VER="$1"; shift ;;
  esac
done

cd "$ROOT"
command -v gh >/dev/null || { echo "preciso do gh (GitHub CLI)" >&2; exit 1; }
if [ -z "$VER" ]; then
  VER="$(gh release list --limit 30 --json tagName -q '.[].tagName' | grep '^satellite-v' | sed 's/^satellite-v//' | sort -V | tail -n1)"
fi
[ -n "$VER" ] || { echo "não achei release satellite-v*" >&2; exit 1; }
TAG="satellite-v$VER"
say() { printf '==> %s\n' "$*"; }
say "publicando $TAG → $DATA/satellite-dist"

# 1) esperar os binários Linux do CI (até ~15 min)
for i in $(seq 1 90); do
  n="$(gh release view "$TAG" --json assets -q '[.assets[].name | select(test("linux-.*\\.tar\\.gz$"))] | length' 2>/dev/null || echo 0)"
  [ "$n" -ge 2 ] && break
  [ "$i" -eq 1 ] && say "aguardando o CI anexar os binários Linux ($TAG)…"
  sleep 10
done
[ "${n:-0}" -ge 2 ] || { echo "CI não anexou os 2 binários Linux a $TAG (veja a aba Actions)" >&2; exit 1; }

# 2) DMG do Mac (se o release ainda não tiver)
if [ "$MAC" -eq 1 ]; then
  if gh release view "$TAG" --json assets -q '.assets[].name' | grep -q "^Nexus-Satelite_${VER}_aarch64\.dmg$"; then
    say "DMG já está no release"
  else
    [ "$(uname -s)" = Darwin ] || { echo "DMG precisa de macOS (use --no-mac)" >&2; exit 1; }
    CUR="$(grep -m1 '"version"' satellite/src-tauri/tauri.conf.json | sed -E 's/.*"([0-9][^"]*)".*/\1/')"
    [ "$CUR" = "$VER" ] || { echo "tauri.conf.json está em $CUR, não $VER — faça checkout da tag antes" >&2; exit 1; }
    # Assinatura estável: o macOS prende Acessibilidade/Gravação de Tela à ASSINATURA do app. Ad hoc
    # (sem identidade) muda a cada build: o toggle continua ligado em Ajustes mas deixa de valer e o
    # sistema volta a pedir. Com Developer ID a permissão sobrevive às atualizações.
    # NEXUS_SIGN_IDENTITY="-" (ou NEXUS_SIGN=0) força ad hoc.
    if [ "${NEXUS_SIGN:-1}" != 0 ] && [ -z "${APPLE_SIGNING_IDENTITY:-}" ]; then
      APPLE_SIGNING_IDENTITY="${NEXUS_SIGN_IDENTITY:-$(security find-identity -v -p codesigning 2>/dev/null | sed -n 's/.*"\(Developer ID Application:[^"]*\)".*/\1/p' | head -n1)}"
      [ -n "$APPLE_SIGNING_IDENTITY" ] && [ "$APPLE_SIGNING_IDENTITY" != "-" ] && export APPLE_SIGNING_IDENTITY || unset APPLE_SIGNING_IDENTITY
    fi
    if [ -n "${APPLE_SIGNING_IDENTITY:-}" ]; then say "assinando com: $APPLE_SIGNING_IDENTITY"
    else say "AVISO: sem identidade de assinatura — o macOS vai pedir Acessibilidade/Gravação de Tela de novo a cada versão"; fi
    say "compilando .app do Mac"
    (cd satellite && cargo tauri build --bundles app)
    DMG="$(bash satellite/scripts/make_dmg.sh)"
    (cd "$(dirname "$DMG")" && shasum -a 256 "$(basename "$DMG")" > "$(basename "$DMG").sha256")
    gh release upload "$TAG" "$DMG" "$DMG.sha256" --clobber
  fi
fi

# 3) baixar, conferir e copiar para o gateway
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
gh release download "$TAG" --dir "$TMP" -p "nexus-satellite-${VER}-linux-*" -p "Nexus-Satelite_${VER}_*"
mkdir -p "$DATA/satellite-dist"
cd "$TMP"
for f in $(ls | grep -v '\.sha256$'); do
  [ -f "$f.sha256" ] || { echo "sem .sha256 para $f" >&2; exit 1; }
  [ "$(awk '{print $1}' "$f.sha256")" = "$(shasum -a 256 "$f" | awk '{print $1}')" ] || { echo "hash diferente: $f" >&2; exit 1; }
  cp "$f" "$DATA/satellite-dist/"; say "copiado $f"
done

# poda: mantém as N versões mais novas de cada tipo
cd "$DATA/satellite-dist"
for pat in 'nexus-satellite-*-linux-x86_64.tar.gz' 'nexus-satellite-*-linux-aarch64.tar.gz' 'Nexus-Satelite_*_aarch64.dmg'; do
  # shellcheck disable=SC2012,SC2086
  ls $pat 2>/dev/null | sort -V | awk -v k="$KEEP" '{a[NR]=$0} END{for(i=1;i<=NR-k;i++)print a[i]}' | while read -r old; do rm -f "$old"; say "removido $old"; done
done

# 4) conferir o gateway
GOT="$(curl -fsS -m 10 "$GATEWAY/relay/version" | python3 -c 'import sys,json;print(json.load(sys.stdin)["latest_app_version"])' || true)"
if [ "$GOT" = "$VER" ]; then say "ok: gateway anuncia $VER"
else echo "AVISO: gateway ($GATEWAY) anuncia '${GOT:-?}', esperado $VER" >&2; exit 1; fi
