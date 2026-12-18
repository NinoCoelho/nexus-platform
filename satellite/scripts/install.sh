#!/bin/sh
# Instalador do satélite Nexus para Linux (x86_64 e aarch64) — sem interface, como serviço systemd.
#
#   curl -fsSL https://SEU-GATEWAY/download/satellite/install.sh | sudo sh -s -- \
#        --server https://SEU-GATEWAY --code XXXX-XXXX
#
# O código vem de Configurações → Dispositivos → Parear (vale poucos minutos, uso único).
# Reexecutar atualiza o binário e reinicia, sem novo código (o dispositivo já está pareado).
#
# Opções:
#   --server URL        gateway (obrigatório)
#   --code CÓDIGO       código de pareamento (ou env NEXUS_SATELLITE_CODE; evita aparecer em `ps`)
#   --profile P         observer (padrão: só leitura) | interactive | autonomous
#   --allow-dir DIR     pasta liberada ao agente (repetível)
#   --policy FILE       política de comandos (perfil autônomo; falha fechada se inválida)
#   --user NOME         usuário do serviço (padrão: nexus-satellite, criado se não existir)
#   --groups g1,g2      grupos extras do usuário (ex.: docker)
#   --version X.Y.Z     versão exata (padrão: a mais nova do gateway)
#   --from URL          baixar o .tar.gz daqui em vez do gateway (use com --sha256)
#   --sha256 HEX        hash esperado do .tar.gz (obrigatório com --from)
#   --no-service        só instala o binário (sem systemd)
#   --uninstall         remove serviço e binário (mantém os dados; --purge apaga também)
set -eu

BIN=/usr/local/bin/nexus-satellite
DATA=/var/lib/nexus-satellite
UNIT=/etc/systemd/system/nexus-satellite.service

SERVER=""; CODE="${NEXUS_SATELLITE_CODE:-}"; PROFILE=observer; POLICY=""; SVC_USER=nexus-satellite
GROUPS_EXTRA=""; VERSION=""; FROM=""; SHA=""; SERVICE=1; UNINSTALL=0; PURGE=0; ALLOW=""

say() { printf '==> %s\n' "$*"; }
die() { printf 'erro: %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "preciso de '$1' instalado"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --server) SERVER="${2:?}"; shift 2 ;;
    --code) CODE="${2:?}"; shift 2 ;;
    --profile) PROFILE="${2:?}"; shift 2 ;;
    --allow-dir) ALLOW="$ALLOW --allow-dir $2"; shift 2 ;;
    --policy) POLICY="${2:?}"; shift 2 ;;
    --user) SVC_USER="${2:?}"; shift 2 ;;
    --groups) GROUPS_EXTRA="${2:?}"; shift 2 ;;
    --version) VERSION="${2:?}"; shift 2 ;;
    --from) FROM="${2:?}"; shift 2 ;;
    --sha256) SHA="${2:?}"; shift 2 ;;
    --no-service) SERVICE=0; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --purge) PURGE=1; shift ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) die "opção desconhecida: $1" ;;
  esac
done

[ "$(uname -s)" = Linux ] || die "este instalador é só para Linux"
[ "$(id -u)" -eq 0 ] || die "rode como root (sudo)"

if [ "$UNINSTALL" -eq 1 ]; then
  if command -v systemctl >/dev/null 2>&1; then
    systemctl disable --now nexus-satellite 2>/dev/null || true
  fi
  rm -f "$UNIT" "$BIN"; command -v systemctl >/dev/null 2>&1 && systemctl daemon-reload || true
  [ "$PURGE" -eq 1 ] && rm -rf "$DATA" && say "dados removidos"
  say "removido. Revogue o dispositivo em Configurações → Dispositivos."
  exit 0
fi

[ -n "$SERVER" ] || die "informe --server https://seu-gateway"
SERVER="${SERVER%/}"
case "$PROFILE" in observer|interactive|autonomous) ;; *) die "--profile inválido: $PROFILE" ;; esac
if [ "$PROFILE" = autonomous ] && [ -z "$POLICY" ]; then
  say "AVISO: perfil autônomo sem --policy roda qualquer comando dentro das pastas liberadas"
fi
need curl; need tar; need sha256sum

case "$(uname -m)" in
  x86_64|amd64) ARCH=x86_64 ;;
  aarch64|arm64) ARCH=aarch64 ;;
  *) die "arquitetura não suportada: $(uname -m) (só x86_64 e aarch64)" ;;
esac

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT INT TERM

# --- download + verificação -------------------------------------------------------------
if [ -n "$FROM" ]; then
  [ -n "$SHA" ] || die "--from exige --sha256 (sem hash não há como verificar)"
  URL="$FROM"; WANT="$SHA"; HDR=""
else
  LIST="$(curl -fsS "$SERVER/api/satellite/download")" || die "não consegui falar com $SERVER"
  PAT="nexus-satellite-[0-9][0-9.]*-linux-$ARCH\\.tar\\.gz"
  [ -n "$VERSION" ] && PAT="nexus-satellite-$VERSION-linux-$ARCH\\.tar\\.gz"
  FILE="$(printf '%s' "$LIST" | grep -o "$PAT" | sort -u | sort -t- -k3 -V | tail -n1 || true)"
  [ -n "$FILE" ] || die "o gateway não publica binário Linux $ARCH. Copie o .tar.gz do CI para <data_dir>/satellite-dist/ do gateway."
  URL="$SERVER/download/satellite/$FILE"; WANT=""; HDR="$TMP/hdr"
fi
say "baixando ${URL##*/}"
if [ -n "$HDR" ]; then curl -fsS -D "$HDR" -o "$TMP/pkg.tgz" "$URL"; else curl -fsS -o "$TMP/pkg.tgz" "$URL"; fi
[ -n "$WANT" ] || WANT="$(grep -i '^x-content-sha256:' "$HDR" | tr -d '\r' | awk '{print $2}')"
[ -n "$WANT" ] || die "o gateway não informou o hash do arquivo"
GOT="$(sha256sum "$TMP/pkg.tgz" | awk '{print $1}')"
[ "$GOT" = "$WANT" ] || die "hash diferente do esperado (esperado $WANT, obtido $GOT)"
tar -xzf "$TMP/pkg.tgz" -C "$TMP"
NEWBIN="$(ls "$TMP"/nexus-satellite-*/nexus-satellite 2>/dev/null | head -n1)"
[ -x "$NEWBIN" ] || die "pacote sem o binário nexus-satellite"

# --- bibliotecas de runtime (o app é Tauri: liga GTK/WebKit mesmo sem tela) -------------
if ldd "$NEWBIN" 2>/dev/null | grep -q 'not found'; then
  ldd "$NEWBIN" | grep 'not found' >&2
  echo "faltam bibliotecas. Instale:" >&2
  echo "  Debian/Ubuntu: apt install -y libwebkit2gtk-4.1-0 libgtk-3-0 libayatana-appindicator3-1" >&2
  echo "  Oracle/RHEL:   dnf install -y webkit2gtk4.1 gtk3 libayatana-appindicator-gtk3   (EPEL pode ser necessário)" >&2
  exit 1
fi

# --- instalar ---------------------------------------------------------------------------
HAD_SERVICE=0; [ -f "$UNIT" ] && HAD_SERVICE=1
[ "$HAD_SERVICE" -eq 1 ] && systemctl stop nexus-satellite 2>/dev/null || true
install -m 0755 "$NEWBIN" "$BIN"
say "binário em $BIN"
[ "$SERVICE" -eq 1 ] || { say "pronto (--no-service)."; exit 0; }
command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ] || \
  die "systemd não encontrado. O binário está instalado; rode manualmente: $BIN --headless --help"

# O agente roda comandos via "$SHELL -l -c": o usuário do serviço precisa de um shell real
# (com nologin o terminal falha com "This account is currently not available").
SVC_SHELL=/bin/sh
for s in /bin/bash /usr/bin/bash; do [ -x "$s" ] && { SVC_SHELL=$s; break; }; done
if ! id "$SVC_USER" >/dev/null 2>&1; then
  say "criando usuário $SVC_USER"
  useradd --system --home-dir "$DATA" --shell "$SVC_SHELL" "$SVC_USER" 2>/dev/null \
    || useradd -r -d "$DATA" -s "$SVC_SHELL" "$SVC_USER"
else
  case "$(getent passwd "$SVC_USER" | cut -d: -f7)" in
    */nologin|*/false|"") say "ajustando shell de $SVC_USER para $SVC_SHELL"; usermod -s "$SVC_SHELL" "$SVC_USER" ;;
  esac
fi
if [ -n "$GROUPS_EXTRA" ]; then usermod -aG "$GROUPS_EXTRA" "$SVC_USER"; fi
mkdir -p "$DATA"; chown "$SVC_USER" "$DATA"; chmod 700 "$DATA"

FLAGS="--headless --data-dir $DATA --persist-token --profile $PROFILE$ALLOW"
[ -n "$POLICY" ] && FLAGS="$FLAGS --policy $POLICY"

run_as() { # roda como o usuário do serviço, preservando o env (o código não vai em argv)
  if command -v runuser >/dev/null 2>&1; then runuser -u "$SVC_USER" -- "$@"
  else su -s /bin/sh -m "$SVC_USER" -c "$(printf '%s ' "$@")"; fi
}

# --- parear (só na primeira vez) --------------------------------------------------------
if [ -f "$DATA/device-token.json" ]; then
  say "já pareado: mantendo credenciais (atualização)"
else
  [ -n "$CODE" ] || die "informe --code (Configurações → Dispositivos → Parear)"
  say "pareando com $SERVER"
  export NEXUS_SATELLITE_CODE="$CODE"
  # shellcheck disable=SC2086
  run_as "$BIN" $FLAGS --server "$SERVER" >"$TMP/pair.log" 2>&1 &
  PID=$!; n=0
  while [ $n -lt 40 ]; do
    grep -q '^PAIRED' "$TMP/pair.log" 2>/dev/null && break
    kill -0 "$PID" 2>/dev/null || break
    n=$((n+1)); sleep 1
  done
  if ! grep -q '^PAIRED' "$TMP/pair.log" 2>/dev/null; then
    kill "$PID" 2>/dev/null || true; cat "$TMP/pair.log" >&2
    die "pareamento falhou (código expirado ou já usado? gere outro)"
  fi
  sleep 2; kill "$PID" 2>/dev/null || true; wait "$PID" 2>/dev/null || true
  unset NEXUS_SATELLITE_CODE
  [ -f "$DATA/device-token.json" ] || die "pareou, mas o token não foi gravado em $DATA"
fi

# --- serviço ----------------------------------------------------------------------------
cat >"$UNIT" <<EOF
[Unit]
Description=Nexus Satélite (tool host local do Nexus Platform)
After=network-online.target
Wants=network-online.target

[Service]
User=$SVC_USER
ExecStart=$BIN $FLAGS
Restart=always
RestartSec=5
NoNewPrivileges=yes
Environment=NEXUS_SATELLITE_STDERR=1
Environment=SHELL=$SVC_SHELL

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now nexus-satellite
sleep 3
systemctl is-active --quiet nexus-satellite || { journalctl -u nexus-satellite -n 20 --no-pager >&2; die "serviço não subiu"; }
say "satélite ativo (perfil: $PROFILE). Logs: journalctl -u nexus-satellite -f"
say "confira em Configurações → Dispositivos; ajuste alias/tags por lá."
