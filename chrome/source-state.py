#!/usr/bin/env python3
# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Versão da extensão acompanha o código.

O Chrome só atualiza uma extensão quando a versão muda, e Configurações compara a versão instalada
com a do servidor. Então TODA mudança no que vai para o pacote precisa de versão nova.

  source-state.py bump [explicit]  recalcula; se o código mudou e a versão não foi mexida à mão,
                                   sobe o patch do manifest e grava .build-state.json
  source-state.py check            sai com 1 se o código mudou sem versão nova (usado pelo teste)
"""
import hashlib
import json
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))
INCLUDE = ["manifest.json", "panel.html", "panel.js", "panel.css", "tokens.css", "editorial.css",
           "service-worker.js", "probes.js", "bots-ui.js", "lib", "_locales", "fonts", "icons", "vendor"]
STATE = ".build-state.json"


def digest() -> str:
    files = []
    for item in INCLUDE:
        if os.path.isdir(item):
            for root, _d, names in os.walk(item):
                files += [os.path.join(root, n) for n in names if n != ".DS_Store"]
        elif os.path.isfile(item):
            files.append(item)
    h = hashlib.sha256()
    for f in sorted(files):
        data = open(f, "rb").read()
        if f == "manifest.json":  # a versão não entra no hash (senão subir a versão mudaria o hash)
            m = json.loads(data)
            m.pop("version", None)
            data = json.dumps(m, sort_keys=True).encode()
        h.update(f.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def load_state() -> dict:
    return json.load(open(STATE)) if os.path.exists(STATE) else {}


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    manifest = json.load(open("manifest.json", encoding="utf-8"))
    state, now = load_state(), digest()
    changed = state.get("hash") != now
    if cmd == "check":
        if changed and state.get("version") == manifest["version"]:
            print("o código da extensão mudou sem versão nova: rode chrome/build.sh", file=sys.stderr)
            return 1
        return 0
    explicit = len(sys.argv) > 2 and sys.argv[2] == "explicit"
    if changed and not explicit and manifest["version"] == state.get("version"):
        parts = [int(x) for x in manifest["version"].split(".")]
        parts[-1] += 1
        new = ".".join(str(x) for x in parts)
        print(f"código mudou desde {manifest['version']} → nova versão {new}")
        manifest["version"] = new
        open("manifest.json", "w", encoding="utf-8").write(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    with open(STATE, "w") as fh:
        json.dump({"hash": now, "version": manifest["version"]}, fh, indent=2)
        fh.write("\n")
    return 0


sys.exit(main())
