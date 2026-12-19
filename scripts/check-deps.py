#!/usr/bin/env python3
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Verifica (e opcionalmente instala) as dependências de sistema das skills.

  scripts/check-deps.py                 tabela: ok / FALTA / QUEBRADO
  scripts/check-deps.py --json          saída para o setup consumir
  scripts/check-deps.py --install       instala as que faltam (brew no macOS; apt no Linux, com sudo se não for root)
  scripts/check-deps.py --only soffice pandoc
  scripts/check-deps.py --level required   (ignora as opcionais)

Exit 0 = tudo ok; 1 = faltou algo; 3 = o gerenciador de pacotes não existe/falhou.
Manifesto: core/system-deps.toml. Só biblioteca padrão.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent.parent / "core" / "system-deps.toml"
# Homebrew nem sempre está no PATH de processos iniciados por GUI/launchd.
EXTRA_PATH = ["/opt/homebrew/bin", "/usr/local/bin"]


def env() -> dict:
    e = dict(os.environ)
    e["PATH"] = os.pathsep.join([*EXTRA_PATH, e.get("PATH", "")])
    return e


def load(path: Path = MANIFEST) -> list[dict]:
    return tomllib.loads(path.read_text("utf-8"))["dep"]


def probe(dep: dict) -> str:
    """'ok' | 'missing' (not on PATH) | 'broken' (on PATH but does not run)."""
    e = env()
    results = [_probe_one(dep, cmd, e) for cmd in [dep["probe"], *dep.get("probe_alt", [])]]
    if "ok" in results:  # any alternative working is enough
        return "ok"
    return "broken" if "broken" in results else "missing"


def _probe_one(dep: dict, cmd: list, e: dict) -> str:
    if shutil.which(cmd[0], path=e["PATH"]) is None:
        return "missing"
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=60, env=e)
    except (OSError, subprocess.TimeoutExpired):
        return "broken"
    if r.returncode == 0:
        return "ok"
    # npm-global: `npm ls -g pkg` exits 1 when the package is absent -> missing, not broken
    return "missing" if dep["kind"] == "npm-global" else "broken"


def install_cmd(dep: dict, manager: str, status: str = "missing") -> str | None:
    if dep["kind"] == "npm-global":
        return dep.get("npm")
    cmd = (dep.get(f"{manager}_repair") if status == "broken" else None) or dep.get(manager) or dep.get("npm")
    if cmd and manager == "apt" and os.geteuid() != 0:
        cmd = "sudo " + cmd
    return cmd


def detect_manager() -> str | None:
    e = env()["PATH"]
    if platform.system() == "Darwin":
        return "brew" if shutil.which("brew", path=e) else None
    return "apt" if shutil.which("apt-get", path=e) else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--only", nargs="+")
    ap.add_argument("--level", choices=["required", "optional"])
    a = ap.parse_args()

    deps = [d for d in load() if (not a.only or d["name"] in a.only) and (not a.level or d["level"] == a.level)]
    manager = detect_manager()
    results = []
    for d in deps:
        st = probe(d)
        results.append({"name": d["name"], "level": d["level"], "status": st,
                        "install": None if st == "ok" else install_cmd(d, manager or "", st), "used_by": d["used_by"],
                        "needs": d.get("needs", [])})

    if a.install:
        if manager is None:
            print("nenhum gerenciador de pacotes encontrado (brew/apt-get): instale manualmente", file=sys.stderr)
            return 3
        # dependências primeiro (ex.: node antes de pptxgenjs), depois o resto
        todo = [r for r in results if r["status"] != "ok"]
        order = {r["name"]: i for i, r in enumerate(results)}
        todo.sort(key=lambda r: (len(r["needs"]), order[r["name"]]))
        seen: set[str] = set()
        for r in todo:
            if not r["install"]:
                print(f"sem comando de instalação para {r['name']} em {manager}", file=sys.stderr)
                continue
            if r["install"] in seen:  # ffmpeg/ffprobe compartilham o mesmo pacote
                continue
            seen.add(r["install"])
            print(f"$ {r['install']}", flush=True)
            if subprocess.run(r["install"], shell=True, env=env()).returncode != 0:
                print(f"falhou: {r['name']}", file=sys.stderr)
        by_name = {d["name"]: d for d in deps}
        for r in results:  # reprova só com o que o install deveria ter resolvido
            r["status"] = probe(by_name[r["name"]])

    if a.json:
        print(json.dumps({"manager": manager, "deps": results}, indent=2))
    else:
        w = max(len(r["name"]) for r in results)
        for r in results:
            mark = {"ok": "ok     ", "missing": "FALTA  ", "broken": "QUEBRADO"}[r["status"]]
            tag = "" if r["level"] == "required" else " (opcional)"
            print(f"{mark} {r['name']:<{w}}{tag}  <- {', '.join(r['used_by'])}")
            if r["status"] != "ok" and r["install"]:
                print(f"         instalar: {r['install']}")
    bad = [r for r in results if r["status"] != "ok"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
