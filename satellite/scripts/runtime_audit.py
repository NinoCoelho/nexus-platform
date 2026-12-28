# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Audits and signs every Mach-O of the bundled runtime (build_runtime.sh).

Fails when a binary has no arm64 slice, needs a macOS newer than --max-macos, or
links to something outside the bundle and the system.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MAGICS = {b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"}
OK_PREFIXES = ("/usr/lib/", "/System/", "@rpath/", "@loader_path/", "@executable_path/")


def out(*cmd: str) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout


def sign(cmd: list[str], path: Path, attempts: int = 3) -> None:
    for attempt in range(1, attempts + 1):
        r = subprocess.run([*cmd, str(path)], capture_output=True, text=True)
        if r.returncode == 0:
            return
        print(f"codesign failed ({attempt}/{attempts}) {path}: {r.stderr.strip()[-300:]}", file=sys.stderr)
    raise subprocess.CalledProcessError(r.returncode, [*cmd, str(path)])


def machos(root: Path) -> list[Path]:
    found = []
    for p in root.rglob("*"):
        if p.is_symlink() or not p.is_file():
            continue
        with p.open("rb") as f:
            head = f.read(8)
        # 0xcafebabe is also a Java class: there the next word is the version (>= 45).
        if head[:4] in MAGICS and not (
            head[:4] == b"\xca\xfe\xba\xbe" and int.from_bytes(head[4:8], "big") > 20
        ):
            found.append(p)
    return found


def problems(p: Path, max_macos: tuple[int, int]) -> list[str]:
    if "arm64" not in out("lipo", "-archs", str(p)).split():
        return ["no arm64 slice"]
    bad = []
    load = out("otool", "-arch", "arm64", "-l", str(p))
    # LC_BUILD_VERSION has "minos" (its "version" is the linker's); the old
    # LC_VERSION_MIN_MACOSX has the minimum in "version".
    minimum = r"^\s+minos (\d+)\.(\d+)|cmd LC_VERSION_MIN_MACOSX\n\s+cmdsize \d+\n\s+version (\d+)\.(\d+)"
    for match in re.finditer(minimum, load, re.M):
        m = [g for g in match.groups() if g is not None]
        if (int(m[0]), int(m[1])) > max_macos:
            bad.append(f"needs macOS {m[0]}.{m[1]}")
    # Skip the header line and LC_ID_DYLIB (the library's own name: irrelevant at load time).
    ids = set(out("otool", "-arch", "arm64", "-D", str(p)).splitlines()[1:])
    for line in out("otool", "-arch", "arm64", "-L", str(p)).splitlines()[1:]:
        dep = line.strip().split(" (")[0]
        if dep and dep not in ids and not dep.startswith(OK_PREFIXES):
            bad.append(f"links to {dep}")
    return bad


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("--identity", default="-")
    ap.add_argument("--max-macos", default="14.0", help="newest macOS a binary may require")
    args = ap.parse_args()
    major, _, minor = args.max_macos.partition(".")
    max_macos = (int(major), int(minor or 0))
    files = machos(args.root)
    if not files:
        print("no Mach-O found", file=sys.stderr)
        return 1
    failed = False
    pool = ThreadPoolExecutor(max_workers=6)
    for p, msgs in zip(files, pool.map(lambda p: problems(p, max_macos), files), strict=True):
        for msg in msgs:
            failed = True
            print(f"{p.relative_to(args.root)}: {msg}", file=sys.stderr)
    if failed:
        return 1
    cmd = ["codesign", "--force", "--sign", args.identity]
    if args.identity != "-":
        # Not for ad hoc: hardened runtime validates the Team ID of every library,
        # and an ad hoc signature has none (nothing would load).
        cmd += ["--options", "runtime", "--timestamp"]
    # One file per call: in a long batch codesign can fail with "timestamps differ by N seconds".
    # list(): re-raises the first signing failure
    list(pool.map(lambda f: sign(cmd, f), files))
    print(f"{len(files)} native files checked and signed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
