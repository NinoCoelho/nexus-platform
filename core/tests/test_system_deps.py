# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""system-deps.toml is the single source the platform setup installs from.
Guard: every binary / npm package a bundled SKILL.md depends on must be declared there."""
import importlib.util
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = ROOT / "core" / "skills"
_spec = importlib.util.spec_from_file_location("check_deps", ROOT / "scripts" / "check-deps.py")
check_deps = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_deps)

# Only commands used as pre-flight probes count; prose like "which is ..." does not match.
_BIN = re.compile(r"command -v ([A-Za-z0-9._-]+)")
_NPM = re.compile(r"npm (?:list|ls) -g ([A-Za-z0-9@._/-]+)")


def _manifest():
    return check_deps.load()


def test_manifest_is_well_formed():
    names = set()
    for d in _manifest():
        assert d["name"] not in names, f"duplicate dep {d['name']}"
        names.add(d["name"])
        assert d["kind"] in ("bin", "npm-global")
        assert d["level"] in ("required", "optional")
        assert d["probe"] and isinstance(d["probe"], list)
        assert d.get("brew") or d.get("apt") or d.get("npm"), f"{d['name']}: no install command"
        for need in d.get("needs", []):
            assert need in names or need in {x["name"] for x in _manifest()}
    assert tomllib  # parsed OK


def test_every_skill_preflight_binary_is_declared():
    declared = {d["name"] for d in _manifest()}
    missing = {}
    for md in SKILLS.glob("*/SKILL.md"):
        text = md.read_text("utf-8")
        for name in _BIN.findall(text) + _NPM.findall(text):
            if name not in declared:
                missing.setdefault(name, []).append(md.parent.name)
    assert not missing, f"add to core/system-deps.toml: {missing}"


def test_probe_distinguishes_missing_from_broken(tmp_path, monkeypatch):
    shim = tmp_path / "fakebin"
    shim.write_text("#!/bin/sh\nexit 7\n")
    shim.chmod(0o755)
    monkeypatch.setattr(check_deps, "EXTRA_PATH", [str(tmp_path)])
    dep = {"name": "fakebin", "kind": "bin", "probe": ["fakebin", "--version"]}
    assert check_deps.probe(dep) == "broken"
    assert check_deps.probe({**dep, "probe": ["definitely-not-installed-xyz"]}) == "missing"
    shim.write_text("#!/bin/sh\nexit 0\n")
    assert check_deps.probe(dep) == "ok"


def test_broken_dep_uses_repair_command():
    dep = {"kind": "bin", "brew": "brew install --cask x", "brew_repair": "brew reinstall --cask x"}
    assert check_deps.install_cmd(dep, "brew", "broken") == "brew reinstall --cask x"
    assert check_deps.install_cmd(dep, "brew", "missing") == "brew install --cask x"
    assert check_deps.install_cmd({"kind": "bin", "brew": "b"}, "brew", "broken") == "b"  # falls back
