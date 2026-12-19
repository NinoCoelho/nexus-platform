#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Nexus Platform — start | stop | restart | status for the gateway AND all workers.
#
#   scripts/nexus.sh start      starts the gateway in the background and waits until healthy
#   scripts/nexus.sh stop       stops the gateway and ALL workers (nothing left orphaned)
#   scripts/nexus.sh restart    stop + start
#   scripts/nexus.sh status     gateway, workers and health
#   scripts/nexus.sh logs       follows the gateway log (Ctrl+C exits)
#
# Options (or environment variables):
#   --port N     gateway port               (NEXUS_PORT, default 18900)
#   --host H     interface to listen on     (NEXUS_HOST, default 0.0.0.0 — reachable over the network/tailnet;
#                                             use 127.0.0.1 for this computer only)
#   --home DIR   platform data              (NEXUS_PLATFORM_HOME, default ~/.nexus-platform)
#   --wait N     seconds to wait            (default: start 60, stop 10)
#
# The provider secret lives in <home>/secrets.env (0600), never here or in the repo
# (same contract as scripts/serve.sh). The script only terminates processes it
# can prove belong to Nexus: the command line must contain
# `nexus_platform_server` (gateway) or `nexus_platform_worker` (worker).

set -u

PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PORT="${NEXUS_PORT:-18900}"
HOST="${NEXUS_HOST:-0.0.0.0}"
HOME_DIR="${NEXUS_PLATFORM_HOME:-$HOME/.nexus-platform}"
WAIT=""
CMD=""

usage() { sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    start | stop | restart | status | logs) CMD="$1" ;;
    --port) PORT="${2:?--port needs a value}"; shift ;;
    --host) HOST="${2:?--host needs a value}"; shift ;;
    --home) HOME_DIR="${2:?--home needs a value}"; shift ;;
    --wait) WAIT="${2:?--wait needs a value}"; shift ;;
    -h | --help | help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
[ -n "$CMD" ] || { usage >&2; exit 2; }
HOME_DIR="${HOME_DIR/#\~/$HOME}"

IPC_DIR="$HOME_DIR/ipc"
LOG_DIR="$HOME_DIR/logs"
RUN_DIR="$HOME_DIR/run"
LOG_FILE="$LOG_DIR/gateway.log"
PID_FILE="$RUN_DIR/gateway.pid"
URL="http://127.0.0.1:$PORT"

# ── utilities ───────────────────────────────────────────────────────────────

is_alive() { kill -0 "$1" 2>/dev/null; }
cmdline() { ps -o command= -p "$1" 2>/dev/null; }
say() { printf '%s\n' "$*"; }

# PIDs listening on the port (normally 1: the uvicorn python).
listener_pids() { lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | sort -u; }

is_gateway() { cmdline "$1" | grep -q "nexus_platform_server"; }
is_worker() { cmdline "$1" | grep -q "nexus_platform_worker"; }

# Waits up to $1 seconds for the PIDs to die; returns 0 if all died.
wait_dead() {
  local secs="$1"; shift
  local end=$(( $(date +%s) + secs )) p alive
  while :; do
    alive=0
    for p in "$@"; do is_alive "$p" && alive=1; done
    [ "$alive" -eq 0 ] && return 0
    [ "$(date +%s)" -ge "$end" ] && return 1
    sleep 0.3
  done
}

# SIGTERM → wait → SIGKILL. Usage: terminate <label> <wait> pid...
terminate() {
  local label="$1" secs="$2"; shift 2
  local p live=()
  for p in "$@"; do is_alive "$p" && live+=("$p"); done
  [ "${#live[@]}" -gt 0 ] || return 0
  kill -TERM "${live[@]}" 2>/dev/null
  if wait_dead "$secs" "${live[@]}"; then
    say "  $label: terminated (${live[*]})"
    return 0
  fi
  for p in "${live[@]}"; do is_alive "$p" && kill -KILL "$p" 2>/dev/null; done
  wait_dead 3 "${live[@]}" || { say "  $label: did NOT terminate (${live[*]})" >&2; return 1; }
  say "  $label: forced with SIGKILL (${live[*]})"
}

healthy() { curl -fsS -m 2 -o /dev/null "$URL/auth/status" 2>/dev/null; }

# Known workers: pid files from ipc/ (confirmed via the command line) and
# orphans (PPID 1) from any home — what is left after a gateway crash.
worker_pids() {
  local f p
  if [ -d "$IPC_DIR" ]; then
    for f in "$IPC_DIR"/*.pid; do
      [ -e "$f" ] || continue
      p="$(cat "$f" 2>/dev/null)"
      case "$p" in '' | *[!0-9]*) continue ;; esac
      is_alive "$p" && is_worker "$p" && echo "$p"
    done
  fi
  # orphans: PPID 1 + worker command line
  ps -axo pid=,ppid=,command= 2>/dev/null \
    | awk '$2 == 1 && /nexus_platform_worker/ { print $1 }'
}

# ── commands ─────────────────────────────────────────────────────────────────

do_status() {
  local lp rc=1
  lp="$(listener_pids)"
  if [ -n "$lp" ]; then
    for p in $lp; do
      say "gateway : pid $p, port $PORT, up since $(ps -o lstart= -p "$p" 2>/dev/null | sed 's/^ *//')"
    done
    healthy && say "health  : ok ($URL/auth/status)" || say "health  : no response at $URL/auth/status"
    rc=0
  else
    say "gateway : stopped (nothing listening on $PORT)"
  fi
  local ws
  ws="$(worker_pids | sort -u | tr '\n' ' ')"
  if [ -n "${ws// /}" ]; then
    say "workers : ${ws}"
    for p in $ws; do say "          pid $p  $(ps -o etime= -p "$p" | sed 's/^ *//')  $(cmdline "$p" | cut -c1-60)"; done
  else
    say "workers : none"
  fi
  return $rc
}

do_stop() {
  local secs="${WAIT:-10}" any=0 p
  say "stopping Nexus (port $PORT, home $HOME_DIR)…"

  # 1) gateway: the process listening on the port + the parent `uv run`, if any.
  local targets=() lp
  lp="$(listener_pids)"
  for p in $lp; do
    if ! is_gateway "$p"; then
      say "  port $PORT is in use by another program (pid $p: $(cmdline "$p" | cut -c1-70)) — not terminating it" >&2
      return 1
    fi
    targets+=("$p")
    local pp
    pp="$(ps -o ppid= -p "$p" 2>/dev/null | tr -d ' ')"
    if [ -n "$pp" ] && [ "$pp" != 1 ] && cmdline "$pp" | grep -q "uvicorn nexus_platform_server"; then
      targets+=("$pp")
    fi
  done
  # pid file from start (in case the listener already died but the parent `uv` did not)
  if [ -f "$PID_FILE" ]; then
    p="$(cat "$PID_FILE" 2>/dev/null)"
    case "$p" in '' | *[!0-9]*) ;; *) is_alive "$p" && cmdline "$p" | grep -q "nexus_platform_server" && targets+=("$p") ;; esac
  fi
  if [ "${#targets[@]}" -gt 0 ]; then
    any=1
    # On SIGTERM, the gateway shuts down its own workers (supervisor.shutdown).
    terminate "gateway" "$secs" $(printf '%s\n' "${targets[@]}" | sort -u)
  else
    say "  gateway: was already stopped"
  fi
  rm -f "$PID_FILE"

  # 2) leftover workers (gateway crashed, kill -9, orphans…)
  local ws
  ws="$(worker_pids | sort -u)"
  if [ -n "$ws" ]; then
    any=1
    terminate "workers restantes" 4 $ws
  else
    say "  workers: none remaining"
  fi

  # 3) pid files without a process
  if [ -d "$IPC_DIR" ]; then
    local f
    for f in "$IPC_DIR"/*.pid; do
      [ -e "$f" ] || continue
      p="$(cat "$f" 2>/dev/null)"
      case "$p" in '' | *[!0-9]*) rm -f "$f"; continue ;; esac
      is_alive "$p" || rm -f "$f"
    done
  fi

  # verify
  local left_g left_w
  left_g="$(listener_pids)"
  left_w="$(worker_pids | sort -u)"
  if [ -n "$left_g$left_w" ]; then
    say "processes still alive: gateway[$left_g] workers[$left_w]" >&2
    return 1
  fi
  [ "$any" -eq 1 ] && say "stopped." || say "everything was already stopped."
}

do_start() {
  local secs="${WAIT:-60}"
  if [ -n "$(listener_pids)" ]; then
    say "already running (port $PORT). Use: $0 restart"
    do_status
    return 0
  fi
  command -v uv >/dev/null 2>&1 || { say "uv not found on PATH" >&2; return 1; }
  mkdir -p "$LOG_DIR" "$RUN_DIR"

  # provider secrets: only in the gateway environment (workers get an ephemeral token)
  if [ -f "$HOME_DIR/secrets.env" ]; then
    set -a
    # shellcheck disable=SC1091
    . "$HOME_DIR/secrets.env"
    set +a
  fi

  say "starting the gateway on $HOST:$PORT (log: $LOG_FILE)…"
  [ "$HOST" = "127.0.0.1" ] || say "  listening on $HOST: reachable over the network (authentication is handled by the gateway itself)"
  cd "$REPO" || return 1
  # Workers talk to the gateway through this URL (LLM proxy, publishing of
  # dashboards…). Without deriving it from --port, an instance on another port would send
  # everything to the default gateway (18900). An already-set value (e.g. secrets.env,
  # reverse proxy) takes precedence.
  export NEXUS_PLATFORM_GATEWAY_URL="${NEXUS_PLATFORM_GATEWAY_URL:-http://127.0.0.1:$PORT}"
  NEXUS_PLATFORM_HOME="$HOME_DIR" nohup uv run uvicorn nexus_platform_server.app:create_app \
    --factory --host "$HOST" --port "$PORT" --timeout-graceful-shutdown 5 \
    >>"$LOG_FILE" 2>&1 &
  local uv_pid=$!
  echo "$uv_pid" >"$PID_FILE"
  disown "$uv_pid" 2>/dev/null || true

  local end=$(( $(date +%s) + secs ))
  while :; do
    if healthy; then
      say "up: $URL  (pid $(listener_pids | tr '\n' ' '))"
      return 0
    fi
    if ! is_alive "$uv_pid"; then
      say "the gateway exited on startup — last log lines:" >&2
      tail -n 15 "$LOG_FILE" >&2
      rm -f "$PID_FILE"
      return 1
    fi
    if [ "$(date +%s)" -ge "$end" ]; then
      say "the gateway did not respond within ${secs}s — see: $0 logs" >&2
      return 1
    fi
    sleep 0.5
  done
}

case "$CMD" in
  start) do_start ;;
  stop) do_stop ;;
  restart) do_stop && do_start ;;
  status) do_status ;;
  logs) mkdir -p "$LOG_DIR"; touch "$LOG_FILE"; exec tail -n 40 -f "$LOG_FILE" ;;
esac
