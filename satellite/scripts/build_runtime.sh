#!/usr/bin/env bash
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

# Self-contained runtime for the standalone Mac app (Resources/platform):
# relocatable CPython + locked dependencies + platform sources, in the SAME
# layout as the checkout (code finds web/dist and core/skills via parents[3]).
#
#   satellite/scripts/build_runtime.sh [OUT]     default: ~/Library/Caches/nexus-standalone-build/platform
#                                              (internal disk: thousands of small files)
#
# Env: APPLE_SIGNING_IDENTITY  signs every nested Mach-O (hardened runtime); empty = ad hoc, no hardened runtime
#      SKIP_WEB=1              reuse the existing web/dist
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$HOME/Library/Caches/nexus-standalone-build/platform}"
PY_VERSION="${PY_VERSION:-3.12}"
say() { printf '\033[1m==> %s\033[0m\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

[ "$(uname -s)-$(uname -m)" = Darwin-arm64 ] || die "Apple Silicon Mac required"
command -v uv >/dev/null || die "uv is required"
case "$OUT" in */platform) ;; *) die "OUT must end in /platform (it is erased)";; esac

WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
rm -rf "$OUT"; mkdir -p "$OUT"

say "Python $PY_VERSION (python-build-standalone)"
UV_PYTHON_INSTALL_DIR="$WORK/py" uv python install --no-bin --managed-python "$PY_VERSION"
SRC="$(find "$WORK/py" -mindepth 1 -maxdepth 1 -type d -name 'cpython-*' | head -1)"
[ -n "$SRC" ] || die "managed Python not found"
cp -R "$SRC" "$OUT/python"
PY="$OUT/python/bin/python3"
SITE="$("$PY" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')"

say "locked dependencies"
(cd "$ROOT" && uv export --frozen --no-dev --no-emit-workspace \
  --package nexus-platform-server --format requirements-txt -o "$WORK/req.txt" >/dev/null)
# Pick wheels for the app's minimum macOS, not for the machine running the build.
MACOSX_DEPLOYMENT_TARGET=14.0 uv pip install --python-platform aarch64-apple-darwin --python "$PY" --break-system-packages --link-mode copy --no-deps -r "$WORK/req.txt"

say "platform sources"
for d in server worker core; do mkdir -p "$OUT/$d"; cp -R "$ROOT/$d/src" "$OUT/$d/src"; done
cp -R "$ROOT/core/skills" "$OUT/core/skills"
cp "$ROOT/LICENSE" "$ROOT/THIRD_PARTY.md" "$OUT/"
if [ "${SKIP_WEB:-0}" != 1 ]; then
  # npm writes .package-lock.json after an install: newer than the lockfile = up to date
  [ "$ROOT/web/node_modules/.package-lock.json" -nt "$ROOT/web/package-lock.json" ] \
    || (cd "$ROOT/web" && npm ci --no-audit --no-fund)
  (cd "$ROOT/web" && npm run build)
fi
[ -f "$ROOT/web/dist/index.html" ] || die "web/dist is missing"
mkdir -p "$OUT/web"; cp -R "$ROOT/web/dist" "$OUT/web/dist"
# Relative to site-packages, so the bundle can live anywhere.
printf '%s\n' ../../../../server/src ../../../../worker/src ../../../../core/src > "$SITE/nexus_platform.pth"

say "pruning"
LIB="$(dirname "$SITE")"
rm -rf "$LIB"/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3} "$OUT/python/include" "$OUT/python/share"
rm -rf "$OUT/python/lib"/{tcl*,tk*,itcl*,thread*,libtcl*,libtk*,pkgconfig} "$LIB"/lib-dynload/_tkinter*
# Console scripts carry absolute shebangs of this machine; nothing in the app uses them.
find "$OUT/python/bin" -mindepth 1 ! -name python3 ! -name python3.12 -delete
find "$OUT" \( -name __pycache__ -o -name .DS_Store -o -name '._*' \) -prune -exec rm -rf {} +
# The bundle is read-only: ship bytecode that never needs to be rewritten.
"$PY" -m compileall -q -j 0 --invalidation-mode unchecked-hash \
  "$LIB" "$OUT/server/src" "$OUT/worker/src" "$OUT/core/src" >"$WORK/compile.log" 2>&1 || true

say "auditing and signing native code"
# with the untouched download: the bundled interpreter is itself being re-signed
audit() { "$SRC/bin/python3" -B "$ROOT/satellite/scripts/runtime_audit.py" "$@" --identity "${APPLE_SIGNING_IDENTITY:--}"; }
audit "$OUT"

# Local models. Apart from the locked environment: transformers needs another huggingface-hub, and
# mlx only ships for macOS 15+ (the app itself runs on 14). Built outside $OUT, audited on its own.
say "MLX engine"
MLX="$WORK/mlx"
MACOSX_DEPLOYMENT_TARGET=15.0 uv pip install --python-platform aarch64-apple-darwin --python "$PY" --link-mode copy \
  --only-binary :all: --require-hashes --no-deps --target "$MLX/site" -r "$ROOT/satellite/mlx/requirements.txt"
rm -rf "$MLX/site/bin" "$MLX/site/mlx/include"
# Qwen4 is not in a published mlx-lm yet (ml-explore/mlx-lm#2140): the exact commit, plus our fix for
# already quantized n-gram tables. Drop it, `next` and NEXT_TYPES when a release supports it.
MLX_LM_NEXT=c5e2f287bf6534c41efe5f19933f594d2f04a44d
git init -q "$WORK/next"
git -C "$WORK/next" fetch -q --depth 1 https://github.com/ml-explore/mlx-lm.git "$MLX_LM_NEXT"
git -C "$WORK/next" -c advice.detachedHead=false checkout -q FETCH_HEAD
[ "$(git -C "$WORK/next" rev-parse HEAD)" = "$MLX_LM_NEXT" ] || die "unexpected mlx-lm commit"
patch -s -d "$WORK/next" -p1 < "$ROOT/satellite/mlx/quantized-ngram.patch"
mkdir -p "$MLX/next"
cp -R "$WORK/next/mlx_lm" "$MLX/next/mlx_lm"
cp "$WORK/next/LICENSE" "$MLX/next/LICENSE"
[ -f "$MLX/next/mlx_lm/_version.py" ] || cp "$MLX/site/mlx_lm/_version.py" "$MLX/next/mlx_lm/"
find "$MLX" -name __pycache__ -prune -exec rm -rf {} +
"$PY" -m compileall -q -j 0 --invalidation-mode unchecked-hash "$MLX" >>"$WORK/compile.log" 2>&1 || true
audit "$MLX" --max-macos 15.0
mv "$MLX" "$OUT/mlx"
du -sh "$OUT" | cut -f1
