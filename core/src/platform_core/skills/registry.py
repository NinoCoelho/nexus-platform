# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Skill registry — loads SKILL.md files from disk and maintains an index."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import Any

import frontmatter  # type: ignore[import]

from . import availability as skill_availability
from .availability import Availability as SkillAvailability
from .types import DerivedFrom, DerivedFromSource, KeyRequirement, SharedFolderNeed, Skill

log = logging.getLogger(__name__)

_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
_KEY_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
# §14.1 capability slugs and §7.1 credential names — validated at load time so a
# typo surfaces as a skipped skill with a clear log line, never as a silent gap.
_CAPABILITY_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
_CREDENTIAL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
# Tool names are the registry's snake_case keys (``browser``, ``agent_delegate``).
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# §14.1c — fixed machine-tool set a skill body can reference. When the
# frontmatter declares no ``tools:``, a mention in the body IS the dependency:
# the skill will try to call it, so availability must measure it.
_MACHINE_TOOLS = (
    "terminal",
    "browser",
    "page",
    "site_credentials",
    "agent_delegate",
    "delegate_status",
    "acp_call",
)
# Dev-checkout default: <repo>/core/skills, three levels up from this file
# (core/src/platform_core/skills/registry.py → core/skills). The gateway also
# pins NEXUS_BUILTIN_SKILLS_DIR at spawn (see server/seed_skills.py) so a
# packaged layout can never depend on this arithmetic; this default just has
# to be right for the checkout, which is where the gateway runs.
_BUNDLED_SKILLS_DIR = Path(__file__).resolve().parents[3] / "skills"
_SEEDED_MARKER = ".seeded-builtins.json"

# Bundled data files that ship next to a builtin SKILL.md and must follow
# upstream (``skill`` → file names). The `nexus` skill's knowledge.md is the
# agent's reference for "how does the platform work"; seeding it only once
# left installed homes with a stale KB. The hashes are every version shipped
# before the marker tracked it: a home whose file still matches one of them
# was never edited by the user, so it is safe to overwrite. Anything else is
# a user edit and is kept.
_MANAGED_FILES: dict[str, tuple[str, ...]] = {"nexus": ("knowledge.md",)}
_KNOWN_SHIPPED_HASHES: dict[str, frozenset[str]] = {
    "nexus/knowledge.md": frozenset(
        {
            "26aa0d8342ea5eaa",
            "b5ad185254ae2a59",
            "181ddb00bc687c1a",
            "2285a876689fe6a4",
        }
    ),
}


def _file_hash(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _bundled_skills_dir() -> Path:
    override = os.environ.get("NEXUS_BUILTIN_SKILLS_DIR")
    if override:
        return Path(override)
    return _BUNDLED_SKILLS_DIR


class SkillRegistry:
    """Scans NEXUS_SKILLS_DIR for SKILL.md subdirectories."""

    def __init__(self, skills_dir: Path) -> None:
        self._dir = skills_dir
        self._by_name: dict[str, Skill] = {}
        self._ensure_dir()
        self._seed_new_builtins()
        self._sync_builtins()
        self.reload()

    def _ensure_dir(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)

    def _seed_new_builtins(self) -> None:
        """Copy bundled skills that have never been seeded into the user dir.

        A marker file records names that were previously seeded so deletions
        and user modifications survive across upgrades. Existing installs
        that predate the marker are migrated by treating any currently
        installed skill as already-seeded.
        """
        bundled = _bundled_skills_dir()
        if not bundled.is_dir():
            return

        seeded = self._load_seeded_marker()
        if seeded is None:
            seeded = {child.name for child in self._dir.iterdir() if child.is_dir()}

        # NEXUS_SKILLS_SEED_ONLY="a,b,c" — seeds only the listed builtins
        # (lean deployments; unset = all, default behavior).
        seed_only = os.environ.get("NEXUS_SKILLS_SEED_ONLY", "")
        allowed: set[str] | None = None
        if seed_only.strip():
            allowed = {s.strip() for s in seed_only.split(",") if s.strip()}
            log.info("builtin seed filter: %d skill(s) allowed", len(allowed))

        changed = False
        frontmatter_map = dict(self._load_marker_data() or {}).get("frontmatter") or {}
        for child in bundled.iterdir():
            if not (child / "SKILL.md").is_file():
                continue
            name = child.name
            if allowed is not None and name not in allowed:
                continue
            if name in seeded:
                continue
            dest = self._dir / name
            if not dest.exists():
                try:
                    shutil.copytree(child, dest, dirs_exist_ok=True)
                except OSError as exc:
                    log.warning("skipping unreadable builtin skill %s: %s", name, exc)
                    continue
                _write_meta(dest, trust="builtin")
                frontmatter_map[name] = _bundled_frontmatter(child)
                log.info("seeded builtin skill: %s", name)
                _seed_venv(dest, name)
            seeded.add(name)
            changed = True

        if changed or self._load_seeded_marker() is None:
            self._write_seeded_marker(seeded, frontmatter_map)

    def _sync_builtins(self) -> None:
        """Sync bundled changes into already-installed builtin skills.

        Two managed pieces are kept up to date, both safely:

        * ``requirements.txt`` — re-copied when it differs, then the venv is
          re-synced.
        * **frontmatter metadata** — a new upstream key (``requires:``,
          ``credentials:``…) must reach homes seeded before it existed, or the
          capability tag silently never applies. The merge is per key and
          non-destructive: a key missing in the installed copy is added, a key
          the user never touched (tracked in the seed marker) follows upstream,
          and anything the user edited is kept. The **body** is never touched —
          that is where user edits live — and a skill whose ``.meta.json``
          trust is not ``builtin`` is a user override: leave it alone entirely.
        """
        bundled = _bundled_skills_dir()
        if not bundled.is_dir():
            return

        marker = self._load_marker_data()
        if marker is None:
            return
        seeded = set(marker.get("seeded", []))
        frontmatter_map = dict(marker.get("frontmatter") or {})
        managed_map = dict(marker.get("managed_files") or {})
        marker_changed = False

        from .venv_manager import ensure_venv

        for child in bundled.iterdir():
            if not (child / "SKILL.md").is_file():
                continue
            name = child.name
            if name not in seeded:
                continue
            dest = self._dir / name
            if not dest.is_dir():
                continue

            merged = _sync_builtin_frontmatter(child, dest, frontmatter_map.get(name))
            if merged is not None and merged != frontmatter_map.get(name):
                frontmatter_map[name] = merged
                marker_changed = True

            if self._sync_managed_files(child, dest, name, managed_map):
                marker_changed = True

            req_src = child / "requirements.txt"
            req_dst = dest / "requirements.txt"
            if not req_src.is_file():
                continue

            src_hash = _file_hash(req_src)
            dst_hash = _file_hash(req_dst) if req_dst.is_file() else None

            if src_hash == dst_hash:
                continue

            shutil.copy2(req_src, req_dst)
            log.info("synced requirements.txt for builtin skill: %s", name)

            try:
                skill = _load_skill(dest)
            except Exception:
                continue
            try:
                ensure_venv(name, dest, skill.python_version)
            except Exception as exc:
                log.warning("failed to sync venv for %s: %s", name, exc)

        if marker_changed:
            self._write_seeded_marker(seeded, frontmatter_map, managed_map)

    def _sync_managed_files(
        self, src_dir: Path, dest: Path, name: str, managed_map: dict[str, Any]
    ) -> bool:
        """Re-copy managed data files that the user never edited.

        ``managed_map`` (``"skill/file"`` → hash of the last copy we shipped)
        is updated in place; returns True when it changed. A user override
        (``.meta.json`` trust != builtin) is left alone entirely.
        """
        files = _MANAGED_FILES.get(name)
        if not files or _read_meta(dest).get("trust", "builtin") != "builtin":
            return False
        changed = False
        for fname in files:
            key = f"{name}/{fname}"
            src, dst = src_dir / fname, dest / fname
            src_hash, dst_hash = _file_hash(src), _file_hash(dst)
            if src_hash is None or dst_hash is None:
                continue  # nothing bundled, or the user removed it on purpose
            if dst_hash == src_hash:
                if managed_map.get(key) != src_hash:
                    managed_map[key] = src_hash
                    changed = True
                continue
            last = managed_map.get(key)
            unedited = (
                dst_hash == last
                if last is not None
                else dst_hash in _KNOWN_SHIPPED_HASHES.get(key, frozenset())
            )
            if not unedited:
                log.info("kept user-edited %s (upstream changed; not overwriting)", key)
                continue
            try:
                shutil.copy2(src, dst)
            except OSError as exc:
                log.warning("failed to sync %s: %s", key, exc)
                continue
            managed_map[key] = src_hash
            changed = True
            log.info("synced %s for builtin skill: %s", fname, name)
        return changed

    def _seeded_marker_path(self) -> Path:
        return self._dir / _SEEDED_MARKER

    def _load_marker_data(self) -> dict[str, Any] | None:
        path = self._seeded_marker_path()
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        return data if isinstance(data, dict) else None

    def _load_seeded_marker(self) -> set[str] | None:
        data = self._load_marker_data()
        if data is None:
            return None
        seeded = data.get("seeded")
        if not isinstance(seeded, list):
            return set()
        return set(str(name) for name in seeded)

    def _write_seeded_marker(
        self,
        seeded: set[str],
        frontmatter_map: dict[str, Any] | None = None,
        managed_map: dict[str, Any] | None = None,
    ) -> None:
        """Persist seeded names **and** the frontmatter we wrote for each.

        The frontmatter half is what makes the next sync non-destructive: it
        records the last upstream values, so a key the user edited is
        distinguishable from one we own.
        """
        path = self._seeded_marker_path()
        payload: dict[str, Any] = {"seeded": sorted(seeded)}
        if frontmatter_map:
            payload["frontmatter"] = frontmatter_map
        if managed_map is None:  # callers that don't touch it must not drop it
            managed_map = dict((self._load_marker_data() or {}).get("managed_files") or {})
        if managed_map:
            payload["managed_files"] = managed_map
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def reload(self) -> None:
        self._by_name = {}
        for child in sorted(self._dir.iterdir()):
            if not (child / "SKILL.md").is_file():
                continue
            try:
                skill = _load_skill(child)
                self._by_name[skill.name] = skill
            except Exception as exc:
                log.warning("skipping malformed skill %s: %s", child, exc)
        self._load_shared()

    def _load_shared(self) -> None:
        """Skills other users shared by reference. Own skills win; the guard must pass."""
        from . import shared_sources
        from .guard import scan

        for name, spec in shared_sources.sources().items():
            src = Path(spec["path"])
            if name in self._by_name or not (src / "SKILL.md").is_file():
                continue
            try:
                skill = _load_skill(src)
                if skill.name != name or scan(skill.body).level == "dangerous":
                    log.warning("shared skill %r refused (name mismatch or guard)", name)
                    continue
                self._by_name[name] = skill.model_copy(
                    update={"trust": "shared", "shared_from": spec.get("owner") or None})
            except Exception as exc:
                log.warning("skipping shared skill %s: %s", src, exc)

    def list(self) -> list[Skill]:
        """Visible skills — user overrides (§14.1) remove theirs entirely.

        Unlike ``[unavailable]``: that one stays listed with the reason (the
        agent explains and offers the fix); a skill turned off by the user
        does NOT exist for the agent — not in the catalog, the list or the view.
        """
        disabled = skill_availability.disabled_skills()
        visible = (s for s in self._by_name.values() if s.name not in disabled)
        return sorted(visible, key=lambda s: s.name)

    def get(self, name: str) -> Skill:
        if name not in self._by_name:
            raise KeyError(f"no such skill: {name!r}")
        if skill_availability.is_disabled(name):
            raise KeyError(
                f"skill {name!r} is disabled in the user's settings (Minhas skills)"
            )
        return self._by_name[name]

    def descriptions(self) -> list[tuple[str, str]]:
        """(name, description) pairs for system prompt injection."""
        return [(s.name, s.description) for s in self.list()]

    def availability(self, name: str) -> SkillAvailability:
        """Whether the named skill can run in this spawn (§14.1 + §7.1)."""
        skill = self.get(name)
        return skill_availability.check(skill.requires, skill.credentials, skill.tools)

    def __contains__(self, name: str) -> bool:
        return name in self._by_name and not skill_availability.is_disabled(name)


def _load_skill(skill_dir: Path) -> Skill:
    skill_md = skill_dir / "SKILL.md"
    raw = skill_md.read_text(encoding="utf-8")
    post = frontmatter.loads(raw)
    name: str = post.metadata.get("name", "")
    description: str = post.metadata.get("description", "")
    if not name:
        raise ValueError("missing name in frontmatter")
    if not description:
        raise ValueError("missing description in frontmatter")
    if not _NAME_RE.match(name):
        raise ValueError(f"invalid skill name: {name!r}")
    requires_keys = _parse_requires_keys(post.metadata.get("requires_keys"))
    requires = _parse_str_list(
        post.metadata.get("requires"), field="requires", pattern=_CAPABILITY_RE
    )
    credentials = _parse_str_list(
        post.metadata.get("credentials"), field="credentials", pattern=_CREDENTIAL_NAME_RE
    )
    tools = _parse_str_list(post.metadata.get("tools"), field="tools", pattern=_TOOL_NAME_RE)
    if not tools:
        # Frontmatter silent (or empty) → the body is the source of truth.
        tools = _derive_tools_from_body(post.content)
    runs_on = _parse_runs_on(post.metadata.get("runs_on"), requires=requires, tools=tools)
    python_version: str | None = post.metadata.get("python_version")
    if python_version is not None:
        python_version = str(python_version)
    has_requirements = (skill_dir / "requirements.txt").is_file()
    needs = _parse_shared_folders(post.metadata.get("shared_folders"))
    meta = _read_meta(skill_dir)
    trust = meta.get("trust", "user")
    derived_from = _parse_derived_from(meta.get("derived_from"))
    return Skill(
        name=name,
        description=description,
        body=post.content,
        source_dir=skill_dir,
        trust=trust,
        requires_keys=requires_keys,
        requires=requires,
        runs_on=runs_on,
        credentials=credentials,
        tools=tools,
        derived_from=derived_from,
        shared_folders=needs,
        personal_fallback=bool(post.metadata.get("personal_fallback", False)),
        python_version=python_version,
        has_requirements=has_requirements,
    )


_RUNS_ON_VALUES = ("any", "server", "device")


def _parse_shared_folders(raw: Any) -> tuple[SharedFolderNeed, ...]:
    """``shared_folders: [Status Report, {name: Budget, role: reader}]`` — malformed entries are skipped."""
    out: list[SharedFolderNeed] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            if isinstance(item, str):
                out.append(SharedFolderNeed(name=item.strip()))
            elif isinstance(item, dict) and item.get("name"):
                out.append(SharedFolderNeed(name=str(item["name"]).strip(), role=item.get("role", "editor")))
        except Exception:
            log.warning("ignoring malformed shared_folders entry %r", item)
    return tuple(n for n in out if n.name)


def _parse_runs_on(raw: Any, *, requires: tuple[str, ...], tools: tuple[str, ...]) -> str:
    """Frontmatter ``runs_on``: ``any`` | ``server`` | ``device``.

    Absent -> ``device`` when the skill requires ``satellite`` or drives a
    machine tool (it may touch the user's computer, so the gateway keeps asking
    before falling back to the server); otherwise ``any`` (no machine work to
    place). An explicit invalid value skips the skill - never silently widened.
    """
    if raw is None or raw == "":
        return "device" if ("satellite" in requires or tools) else "any"
    value = raw.strip().lower() if isinstance(raw, str) else ""
    if value not in _RUNS_ON_VALUES:
        raise ValueError(f"runs_on must be one of {_RUNS_ON_VALUES}, got {raw!r}")
    return value


def _parse_derived_from(raw: Any) -> DerivedFrom | None:
    """Coerce ``.meta.json`` ``derived_from`` into a :class:`DerivedFrom`.

    Returns ``None`` for missing / malformed data so a corrupt sidecar
    doesn't prevent the skill from loading.
    """
    if not isinstance(raw, dict):
        return None
    raw_sources = raw.get("sources") or []
    if not isinstance(raw_sources, list):
        raw_sources = []
    sources: list[DerivedFromSource] = []
    for entry in raw_sources:
        if not isinstance(entry, dict):
            continue
        sources.append(
            DerivedFromSource(
                slug=str(entry.get("slug", ""))[:128],
                url=str(entry.get("url", ""))[:512],
                title=str(entry.get("title", ""))[:200],
            )
        )
    return DerivedFrom(
        wizard_ask=str(raw.get("wizard_ask", ""))[:500],
        wizard_built_at=str(raw.get("wizard_built_at", ""))[:64],
        sources=tuple(sources),
    )


def _parse_requires_keys(raw: Any) -> tuple[KeyRequirement, ...]:
    """Accept either ``[STRING]`` or ``[{name, help?, url?}]``.

    Raises ValueError on malformed entries so the registry can skip the
    skill with a clear log line rather than silently dropping the
    requirement.
    """
    if raw is None or raw == "":
        return ()
    if not isinstance(raw, list):
        raise ValueError("requires_keys must be a list")
    out: list[KeyRequirement] = []
    for entry in raw:
        if isinstance(entry, str):
            key_name = entry
            req = KeyRequirement(name=key_name)
        elif isinstance(entry, dict):
            key_name = entry.get("name") or ""
            req = KeyRequirement(
                name=key_name,
                help=entry.get("help"),
                url=entry.get("url"),
            )
        else:
            raise ValueError(
                f"requires_keys entries must be strings or objects, got {type(entry).__name__}"
            )
        if not _KEY_NAME_RE.match(req.name):
            raise ValueError(
                f"requires_keys[].name must match ^[A-Z][A-Z0-9_]*$, got {req.name!r}"
            )
        out.append(req)
    return tuple(out)


def _parse_str_list(raw: Any, *, field: str, pattern: re.Pattern[str]) -> tuple[str, ...]:
    """Parse a frontmatter list of validated slugs (``requires``/``credentials``).

    Raises ValueError on a non-list or an invalid entry so the registry skips
    the skill with a clear log line — a malformed requirement must never be
    dropped silently (the skill would then claim to run).
    """
    if raw is None or raw == "":
        return ()
    if not isinstance(raw, list):
        raise ValueError(f"{field} must be a list")
    out: list[str] = []
    for entry in raw:
        value = entry.strip() if isinstance(entry, str) else ""
        if not pattern.match(value):
            raise ValueError(f"{field} entry must match {pattern.pattern}, got {entry!r}")
        out.append(value)
    return tuple(out)


def _derive_tools_from_body(body: str) -> tuple[str, ...]:
    """Machine tools the skill body mentions — sorted, deduplicated.

    Word-boundary match only ("browsers" never implies ``browser``) and the
    description is deliberately not scanned — only the body drives the skill.
    """
    mentioned = {
        name for name in _MACHINE_TOOLS if re.search(rf"\b{re.escape(name)}\b", body)
    }
    return tuple(sorted(mentioned))


def _read_meta(skill_dir: Path) -> dict[str, Any]:
    meta_path = skill_dir / ".meta.json"
    if meta_path.is_file():
        try:
            return json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _write_meta(skill_dir: Path, **kwargs: Any) -> None:
    meta_path = skill_dir / ".meta.json"
    existing = _read_meta(skill_dir)
    existing.update(kwargs)
    meta_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")


def _jsonable(value: Any) -> Any:
    """Normalize YAML values for the marker (dates and tuples become JSON)."""
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return str(value)


def _bundled_frontmatter(skill_dir: Path) -> dict[str, Any]:
    """Frontmatter of a bundled skill, JSON-normalized (``{}`` if unreadable)."""
    try:
        raw = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        return _jsonable(dict(frontmatter.loads(raw).metadata))
    except Exception:
        return {}


def _merge_builtin_frontmatter(
    installed: dict[str, Any],
    recorded: dict[str, Any] | None,
    bundled: dict[str, Any],
) -> dict[str, Any]:
    """Per-key, non-destructive frontmatter merge (see ``_sync_builtins``)."""
    merged = dict(installed)
    for key, value in bundled.items():
        if key not in installed:
            merged[key] = value  # new upstream metadata always lands
            continue
        if recorded is None:
            continue  # legacy home with no baseline: never overwrite
        if _jsonable(installed.get(key)) == _jsonable(recorded.get(key)):
            merged[key] = value  # we own it and the user never touched it
    return merged


def _sync_builtin_frontmatter(
    bundled_dir: Path, dest_dir: Path, recorded: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Merge bundled frontmatter into an installed builtin; keep the body.

    Returns the frontmatter now in the installed copy (also the new marker
    baseline), or ``None`` when the skill is a user override / unreadable.
    """
    meta = _read_meta(dest_dir)
    if meta.get("trust", "builtin") != "builtin":
        return None  # user override — the platform does not own this copy

    dest_md = dest_dir / "SKILL.md"
    src_md = bundled_dir / "SKILL.md"
    try:
        raw = dest_md.read_text(encoding="utf-8")
        installed_post = frontmatter.loads(raw)
        bundled_post = frontmatter.loads(src_md.read_text(encoding="utf-8"))
    except Exception as exc:
        log.warning("skipping frontmatter sync for %s: %s", dest_dir.name, exc)
        return None

    installed = dict(installed_post.metadata)
    bundled = _jsonable(dict(bundled_post.metadata))
    merged = _merge_builtin_frontmatter(installed, recorded, bundled)
    if _jsonable(merged) == _jsonable(installed):
        return merged

    installed_post.metadata = merged
    text = frontmatter.dumps(installed_post)
    if raw.endswith("\n") and not text.endswith("\n"):
        text += "\n"
    dest_md.write_text(text, encoding="utf-8")
    log.info("synced frontmatter for builtin skill: %s", dest_dir.name)
    return merged


def _seed_venv(skill_dir: Path, name: str) -> None:
    """Eagerly create a per-skill venv during seeding if requirements.txt exists."""
    req = skill_dir / "requirements.txt"
    if not req.is_file():
        return
    try:
        post = frontmatter.loads((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
    except Exception:
        post = None
    python_version = None
    if post is not None:
        pv = post.metadata.get("python_version")
        if pv is not None:
            python_version = str(pv)
    from .venv_manager import ensure_venv

    try:
        ensure_venv(name, skill_dir, python_version)
    except Exception as exc:
        log.warning("failed to create venv for seeded skill %s: %s", name, exc)
