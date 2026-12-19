# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Catálogo de skills — publicar (gate automático) e clonar (sem credenciais).

Estados: privada → publicada (catálogo, `data_dir/skill-catalog/<nome>/v<N>/`,
imutável) → corporativa (`org-skills/`, ver routes_catalog.promote). O pacote
publicado NUNCA carrega credenciais: arquivos de segredo são excluídos e um
segredo embutido em texto bloqueia a publicação (gate de homologação).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

import frontmatter  # dependência do platform_core (mesmo venv)

from .errors import ApiProblem
from .seed_skills import platform_skills_dir

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
ORG_MARKER = ".org-managed"
ORIGIN_FILE = ".origin.json"

_EXCLUDED_DIRS = {".venv", "venv", "__pycache__", ".git", "node_modules", ".mypy_cache"}
_EXCLUDED_FILES = {ORG_MARKER, ORIGIN_FILE, ".DS_Store", ".env", "credentials.json", "secrets.json"}
_TEXT_EXT = {".md", ".py", ".sh", ".js", ".ts", ".json", ".toml", ".yaml", ".yml", ".txt", ".cfg", ".ini"}
_MAX_BYTES = 8 * 1024 * 1024

# Segredos com forma própria (valor literal, não `$NOME`).
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("api-key-sk", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    (
        "assigned-secret",
        re.compile(
            r"""(?i)\b[A-Z0-9_]*(?:api[_-]?key|secret|token|password)[A-Z0-9_]*\s*[:=]\s*["'][A-Za-z0-9/+_\-]{16,}["']"""
        ),
    ),
]


def _iter_files(root: Path):
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in _EXCLUDED_DIRS for part in rel.parts):
            continue
        if p.is_file() and p.name not in _EXCLUDED_FILES and not p.name.startswith(".env"):
            yield p, rel


def reserved_names(config: Any, store: Any) -> set[str]:
    """Nomes que um usuário não pode publicar/clonar sobre: org + catálogo de outro dono."""
    org_dir = Path(config.data_dir) / "org-skills"
    names = {d.name for d in org_dir.iterdir() if d.is_dir()} if org_dir.exists() else set()
    return names


def check_name(name: str) -> None:
    if not NAME_RE.match(name):
        raise ApiProblem(422, "invalid skill name", code="skill_name_invalid")


def gate(skill_dir: Path) -> dict[str, Any]:
    """Homologação automática. Levanta 422 se reprovar; devolve o relatório."""
    md_path = skill_dir / "SKILL.md"
    if not md_path.is_file():
        raise ApiProblem(422, "SKILL.md ausente", code="skill_invalid")
    try:
        post = frontmatter.loads(md_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ApiProblem(422, f"frontmatter inválido: {exc}", code="skill_invalid") from exc
    meta = post.metadata
    if not str(meta.get("description") or "").strip():
        raise ApiProblem(422, "description obrigatória no frontmatter", code="skill_invalid")

    keys: list[str] = []
    for entry in meta.get("requires_keys") or []:
        k = entry if isinstance(entry, str) else (entry or {}).get("name", "")
        if not KEY_RE.match(str(k)):
            raise ApiProblem(422, f"requires_keys inválido: {k!r}", code="skill_invalid")
        keys.append(str(k))

    texts: dict[str, str] = {}
    total = 0
    for p, rel in _iter_files(skill_dir):
        total += p.stat().st_size
        if total > _MAX_BYTES:
            raise ApiProblem(422, "skill excede 8 MiB", code="skill_too_large")
        if p.suffix.lower() in _TEXT_EXT:
            texts[rel.as_posix()] = p.read_text(encoding="utf-8", errors="replace")

    from platform_core.skills.guard import scan

    scripts = [t for r, t in texts.items() if r != "SKILL.md"]
    verdict = scan(texts["SKILL.md"], scripts)
    findings = [f"{f.path}:{f.pattern}" for f in verdict.findings]
    if verdict.level == "dangerous":
        raise ApiProblem(
            422, "reprovada no scan de segurança: " + ", ".join(findings), code="skill_unsafe"
        )
    leaks = [
        f"{rel}:{label}"
        for rel, text in texts.items()
        for label, pat in _SECRET_PATTERNS
        if pat.search(text)
    ]
    if leaks:
        raise ApiProblem(
            422,
            "segredo embutido (use requires_keys + $NOME): " + ", ".join(leaks),
            code="skill_secret_embedded",
        )
    return {
        "description": str(meta["description"]).strip(),
        "requires_keys": keys,
        "scan": {"level": verdict.level, "findings": findings},
    }


def _digest(root: Path) -> str:
    h = hashlib.sha256()
    for p, rel in _iter_files(root):
        h.update(rel.as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def _copy_tree(src: Path, dst: Path) -> None:
    for p, rel in _iter_files(src):
        out = dst / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, out)


def package_dir(config: Any, name: str, version: int) -> Path:
    return Path(config.data_dir) / "skill-catalog" / name / f"v{version}"


def publish(config: Any, store: Any, user: dict[str, Any], name: str) -> dict[str, Any]:
    check_name(name)
    src = platform_skills_dir(user["home_path"]) / name
    if not src.is_dir() or (src / ORG_MARKER).exists():
        raise ApiProblem(404, "skill not found", code="skill_not_found")
    if name in reserved_names(config, store):
        raise ApiProblem(409, "nome reservado por skill corporativa", code="skill_name_reserved")
    existing = store.catalog_get(name)
    uid = str(user["id"])
    if existing and existing["owner_id"] != uid:
        raise ApiProblem(409, "nome já publicado por outro usuário", code="skill_name_taken")
    # skill clonada e inalterada não é "autoria" — evita republicar cópia idêntica
    report = gate(src)
    sha = _digest(src)
    if existing:
        prev = store.catalog_version(name, int(existing["latest_version"]))
        if prev and prev["sha256"] == sha:
            raise ApiProblem(409, "nada mudou desde a última versão", code="skill_unchanged")
    version = store.catalog_publish(
        name, uid, report["description"], sha,
        json.dumps(report["requires_keys"]), json.dumps(report["scan"]),
    )
    _copy_tree(src, package_dir(config, name, version))
    store.catalog_audit(uid, "publish", name, version)
    return {"name": name, "version": version, "requires_keys": report["requires_keys"]}


def clone(
    config: Any, store: Any, user: dict[str, Any], name: str, *, overwrite: bool = False
) -> dict[str, Any]:
    item = store.catalog_get(name)
    if item is None or item["status"] != "published":
        raise ApiProblem(404, "skill not in catalog", code="catalog_not_found")
    version = int(item["latest_version"])
    uid = str(user["id"])
    dst = platform_skills_dir(user["home_path"]) / name
    if (dst / ORG_MARKER).exists():
        raise ApiProblem(409, "skill corporativa já disponível", code="skill_is_org")
    if dst.exists():
        origin = dst / ORIGIN_FILE
        is_clone = origin.exists()
        if not (overwrite and is_clone):
            raise ApiProblem(409, "já existe skill com esse nome", code="skill_exists")
        shutil.rmtree(dst)
    _copy_tree(package_dir(config, name, version), dst)
    (dst / ORIGIN_FILE).write_text(
        json.dumps({"name": name, "version": version}), encoding="utf-8"
    )
    store.record_clone(uid, name, name, version)
    store.catalog_audit(uid, "clone", name, version)
    meta = store.catalog_version(name, version) or {}
    return {
        "name": name,
        "version": version,
        # o clone NÃO recebe credenciais: o usuário cria as dele com estes nomes
        "credentials_needed": json.loads(meta.get("requires_keys_json") or "[]"),
    }
