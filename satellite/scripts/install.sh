#!/bin/sh
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Nexus satellite installer for Linux (x86_64 and aarch64): headless, as a systemd service.
#
#   curl -fsSL https://YOUR-GATEWAY/download/satellite/install.sh | sudo sh -s -- \
#        --server https://YOUR-GATEWAY --code XXXX-XXXX
#
# The code comes from Settings → Devices → Pair (valid for a few minutes, single use).
# Re-running updates the binary and restarts, with no new code (the device is already paired).
#
# Options:
#   --server URL        gateway (required)
#   --code CODE         pairing code (or env NEXUS_SATELLITE_CODE; avoids showing up in `ps`)
#   --profile P         observer (default: read-only) | interactive | autonomous
#   --allow-dir DIR     folder allowed to the agent (repeatable)
#   --policy FILE       command policy (autonomous profile; fails closed if invalid)
#   --user NAME         service user (default: nexus-satellite, created if missing)
#   --groups g1,g2      extra groups for the user (e.g. docker)
#   --version X.Y.Z     exact version (default: the newest on the gateway)
#   --from URL          download the .tar.gz from here instead of the gateway (use with --sha256)
#   --sha256 HEX        expected hash of the .tar.gz (required with --from)
#   --no-service        only install the binary (no systemd)
#   --uninstall         remove service and binary (keeps the data; --purge deletes it too)
set -eu

BIN=/usr/local/bin/nexus-satellite
DATA=/var/lib/nexus-satellite
UNIT=/etc/systemd/system/nexus-satellite.service

SERVER=""; CODE="${NEXUS_SATELLITE_CODE:-}"; PROFILE=observer; POLICY=""; SVC_USER=nexus-satellite
GROUPS_EXTRA=""; VERSION=""; FROM=""; SHA=""; SERVICE=1; UNINSTALL=0; PURGE=0; ALLOW=""

say() { printf '==> %s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "'$1' is required but not installed"; }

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
    *) die "unknown option: $1" ;;
  esac
done

[ "$(uname -s)" = Linux ] || die "this installer is for Linux only"
[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"

if [ "$UNINSTALL" -eq 1 ]; then
  if command -v systemctl >/dev/null 2>&1; then
    systemctl disable --now nexus-satellite 2>/dev/null || true
  fi
  rm -f "$UNIT" "$BIN"; command -v systemctl >/dev/null 2>&1 && systemctl daemon-reload || true
  [ "$PURGE" -eq 1 ] && rm -rf "$DATA" && say "data removed"
  say "removed. Revoke the device in Settings → Devices."
  exit 0
fi

[ -n "$SERVER" ] || die "provide --server https://your-gateway"
SERVER="${SERVER%/}"
case "$PROFILE" in observer|interactive|autonomous) ;; *) die "invalid --profile: $PROFILE" ;; esac
if [ "$PROFILE" = autonomous ] && [ -z "$POLICY" ]; then
  say "WARNING: autonomous profile without --policy runs any command inside the allowed folders"
fi
need curl; need tar; need sha256sum

case "$(uname -m)" in
  x86_64|amd64) ARCH=x86_64 ;;
  aarch64|arm64) ARCH=aarch64 ;;
  *) die "unsupported architecture: $(uname -m) (x86_64 and aarch64 only)" ;;
esac

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT INT TERM

# --- download + verification -------------------------------------------------------------
if [ -n "$FROM" ]; then
  [ -n "$SHA" ] || die "--from requires --sha256 (without a hash there is no way to verify)"
  URL="$FROM"; WANT="$SHA"; HDR=""
else
  LIST="$(curl -fsS "$SERVER/api/satellite/download")" || die "could not reach $SERVER"
  PAT="nexus-satellite-[0-9][0-9.]*-linux-$ARCH\\.tar\\.gz"
  [ -n "$VERSION" ] && PAT="nexus-satellite-$VERSION-linux-$ARCH\\.tar\\.gz"
  FILE="$(printf '%s' "$LIST" | grep -o "$PAT" | sort -u | sort -t- -k3 -V | tail -n1 || true)"
  [ -n "$FILE" ] || die "the gateway does not publish a Linux $ARCH binary. Copy the .tar.gz from CI into the gateway's <data_dir>/satellite-dist/."
  URL="$SERVER/download/satellite/$FILE"; WANT=""; HDR="$TMP/hdr"
fi
say "downloading ${URL##*/}"
if [ -n "$HDR" ]; then curl -fsS -D "$HDR" -o "$TMP/pkg.tgz" "$URL"; else curl -fsS -o "$TMP/pkg.tgz" "$URL"; fi
[ -n "$WANT" ] || WANT="$(grep -i '^x-content-sha256:' "$HDR" | tr -d '\r' | awk '{print $2}')"
[ -n "$WANT" ] || die "the gateway did not provide the file hash"
GOT="$(sha256sum "$TMP/pkg.tgz" | awk '{print $1}')"
[ "$GOT" = "$WANT" ] || die "hash mismatch (expected $WANT, got $GOT)"
tar -xzf "$TMP/pkg.tgz" -C "$TMP"
NEWBIN="$(ls "$TMP"/nexus-satellite-*/nexus-satellite 2>/dev/null | head -n1)"
[ -x "$NEWBIN" ] || die "package does not contain the nexus-satellite binary"

# --- runtime libraries (the app is Tauri: it links GTK/WebKit even without a display) -------------
if ldd "$NEWBIN" 2>/dev/null | grep -q 'not found'; then
  ldd "$NEWBIN" | grep 'not found' >&2
  echo "missing libraries. Install:" >&2
  echo "  Debian/Ubuntu: apt install -y libwebkit2gtk-4.1-0 libgtk-3-0 libayatana-appindicator3-1" >&2
  echo "  Oracle/RHEL:   dnf install -y webkit2gtk4.1 gtk3 libayatana-appindicator-gtk3   (EPEL may be required)" >&2
  exit 1
fi

# --- install ---------------------------------------------------------------------------
HAD_SERVICE=0; [ -f "$UNIT" ] && HAD_SERVICE=1
[ "$HAD_SERVICE" -eq 1 ] && systemctl stop nexus-satellite 2>/dev/null || true
install -m 0755 "$NEWBIN" "$BIN"
say "binary at $BIN"
[ "$SERVICE" -eq 1 ] || { say "done (--no-service)."; exit 0; }
command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ] || \
  die "systemd not found. The binary is installed; run it manually: $BIN --headless --help"

# The agent runs commands via "$SHELL -l -c": the service user needs a real shell
# (with nologin the terminal fails with "This account is currently not available").
SVC_SHELL=/bin/sh
for s in /bin/bash /usr/bin/bash; do [ -x "$s" ] && { SVC_SHELL=$s; break; }; done
if ! id "$SVC_USER" >/dev/null 2>&1; then
  say "creating user $SVC_USER"
  useradd --system --home-dir "$DATA" --shell "$SVC_SHELL" "$SVC_USER" 2>/dev/null \
    || useradd -r -d "$DATA" -s "$SVC_SHELL" "$SVC_USER"
else
  case "$(getent passwd "$SVC_USER" | cut -d: -f7)" in
    */nologin|*/false|"") say "setting shell of $SVC_USER to $SVC_SHELL"; usermod -s "$SVC_SHELL" "$SVC_USER" ;;
  esac
fi
if [ -n "$GROUPS_EXTRA" ]; then usermod -aG "$GROUPS_EXTRA" "$SVC_USER"; fi
mkdir -p "$DATA"; chown "$SVC_USER" "$DATA"; chmod 700 "$DATA"

FLAGS="--headless --data-dir $DATA --persist-token --profile $PROFILE$ALLOW"
[ -n "$POLICY" ] && FLAGS="$FLAGS --policy $POLICY"

run_as() { # runs as the service user, preserving the env (the code does not go in argv)
  if command -v runuser >/dev/null 2>&1; then runuser -u "$SVC_USER" -- "$@"
  else su -s /bin/sh -m "$SVC_USER" -c "$(printf '%s ' "$@")"; fi
}

# --- pair (first time only) --------------------------------------------------------
if [ -f "$DATA/device-token.json" ]; then
  say "already paired: keeping credentials (update)"
else
  [ -n "$CODE" ] || die "provide --code (Settings → Devices → Pair)"
  say "pairing with $SERVER"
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
    die "pairing failed (code expired or already used? generate another)"
  fi
  sleep 2; kill "$PID" 2>/dev/null || true; wait "$PID" 2>/dev/null || true
  unset NEXUS_SATELLITE_CODE
  [ -f "$DATA/device-token.json" ] || die "paired, but the token was not saved in $DATA"
fi

# --- service ----------------------------------------------------------------------------
cat >"$UNIT" <<EOF
[Unit]
Description=Nexus Satellite (local tool host for Nexus Platform)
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
systemctl is-active --quiet nexus-satellite || { journalctl -u nexus-satellite -n 20 --no-pager >&2; die "service did not start"; }
say "satellite active (profile: $PROFILE). Logs: journalctl -u nexus-satellite -f"
say "check Settings → Devices; adjust alias/tags there."
