# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Vault — user-editable markdown file store under ~/.nexus-platform/vault/."""

from __future__ import annotations

import os
import posixpath
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from . import home as _home
from . import shared_mounts as _shared

_MAX_SIZE = 1 * 1024 * 1024  # 1 MiB — text writes
_MAX_BINARY_SIZE = 32 * 1024 * 1024  # 32 MiB — images/audio/pdf attachments
_SKIP_DIRS = {"node_modules", "__pycache__"}

_VAULT_ROOT: Path | None = None


@dataclass
class Entry:
    path: str
    type: str  # "file" | "dir"
    size: int | None = None
    mtime: float | None = None


def _vault_root() -> Path:
    if _VAULT_ROOT is not None:
        return _VAULT_ROOT
    return _home.vault_root()


def normalize_rel(rel: str) -> str:
    """Accept the ``vault://path`` form the agent sees in links and compaction
    stubs: it is the same file as ``path``. Without this, every "read the
    vault:// link above" hint failed with "no such file"."""
    rel = (rel or "").strip()
    if rel.startswith("vault://"):
        rel = rel[len("vault://"):]
    return rel.lstrip("/")


def _safe_resolve(rel: str, root: Path) -> Path:
    """Resolve rel path under root; raise ValueError if it escapes."""
    rel = normalize_rel(rel)
    if root == _vault_root():
        mounted = _shared.resolve(rel)
        if mounted is not None:
            return mounted
    resolved = Path(os.path.realpath(root / rel))
    root_real = Path(os.path.realpath(root))
    try:
        resolved.relative_to(root_real)
    except ValueError:
        raise ValueError(f"path {rel!r} escapes vault root")
    return resolved


def list_tree() -> list[Entry]:
    root = _vault_root()
    root_real = Path(os.path.realpath(root))
    entries: list[Entry] = []

    def _walk(d: Path, base: Path, prefix: str) -> None:
        try:
            children = sorted(d.iterdir())
        except PermissionError:
            return
        for child in children:
            if child.name.startswith("."):
                continue
            if child.name in _SKIP_DIRS:
                continue
            rel = prefix + child.relative_to(base).as_posix()
            if child.is_dir() and not child.is_symlink():
                entries.append(Entry(path=rel, type="dir"))
                _walk(child, base, prefix)
            elif child.is_file():
                stat = child.stat()
                entries.append(Entry(path=rel, type="file", size=stat.st_size, mtime=stat.st_mtime))

    _walk(root_real, root_real, "")
    # Shared folders granted by the gateway appear under ``Shared/<name>/``.
    live = _shared.mounts()
    if live:
        if not any(e.path == _shared.PREFIX for e in entries):
            entries.append(Entry(path=_shared.PREFIX, type="dir"))
        for name, spec in sorted(live.items()):
            base = Path(os.path.realpath(spec["path"]))
            if not base.is_dir():
                continue
            entries.append(Entry(path=f"{_shared.PREFIX}/{name}", type="dir"))
            _walk(base, base, f"{_shared.PREFIX}/{name}/")
    return entries


def _parse_frontmatter(content: str) -> tuple[dict[str, Any] | None, str | None]:
    """Split YAML frontmatter from the body. Returns (frontmatter_dict, body_text).
    Returns (None, None) if the file doesn't start with a --- fence."""
    if not content.startswith("---"):
        return None, None
    end = content.find("\n---", 3)
    if end == -1:
        return None, None
    fm_text = content[3:end].strip()
    body = content[end + 4:].lstrip("\n")
    try:
        fm = yaml.safe_load(fm_text)
        return (fm if isinstance(fm, dict) else None), body
    except yaml.YAMLError:
        return None, None


def resolve_path(rel_path: str) -> Path:
    """Return the absolute Path for a vault-relative path, raising if it
    escapes the vault root. Caller is responsible for checking existence
    and file type — used by endpoints that stream raw bytes."""
    return _safe_resolve(rel_path, _vault_root())


def file_versions(paths: list[str]) -> dict[str, str | None]:
    """Cheap change token per vault path (``mtime_ns-size``; ``None`` if missing).

    Resolves like ``read_file`` (so ``Shared/<name>/...`` mounts work) but never
    reads content. Clients poll it to notice edits made by someone else.
    """
    root = _vault_root()
    out: dict[str, str | None] = {}
    for rel in paths:
        try:
            st = _safe_resolve(rel, root).stat()
            out[rel] = f"{st.st_mtime_ns}-{st.st_size}"
        except (OSError, ValueError, PermissionError):
            out[rel] = None
    return out


def read_file(
    rel_path: str,
    *,
    offset: int = 0,
    limit: int | None = None,
    head: int | None = None,
    tail: int | None = None,
) -> dict[str, Any]:
    """Read a vault file, optionally a slice.

    Slice modes (mutually exclusive — first match wins):
      * ``head=N``  → first N lines
      * ``tail=N``  → last N lines
      * ``offset``/``limit`` (bytes) → arbitrary byte range; ``offset+limit`` may
        exceed file size (clamped). When ``limit`` is None the rest of the file
        from ``offset`` is returned.

    The result always carries ``size`` (original file size in bytes) so callers
    can detect partial reads. ``truncated`` is set when the returned slice does
    not cover the whole file.
    """
    root = _vault_root()
    full = _safe_resolve(rel_path, root)
    if not full.is_file():
        raise FileNotFoundError(f"no such file: {rel_path!r}")

    stat = full.stat()
    size = stat.st_size

    try:
        text = full.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return {
            "path": rel_path,
            "content": "",
            "binary": True,
            "size": size,
            "mtime": stat.st_mtime,
        }

    truncated = False
    slice_meta: dict[str, Any] = {}

    if head is not None and head >= 0:
        lines = text.splitlines(keepends=True)
        total_lines = len(lines)
        content = "".join(lines[:head])
        truncated = head < total_lines
        slice_meta = {"mode": "head", "lines_returned": min(head, total_lines), "total_lines": total_lines}
    elif tail is not None and tail >= 0:
        lines = text.splitlines(keepends=True)
        total_lines = len(lines)
        content = "".join(lines[-tail:] if tail > 0 else [])
        truncated = tail < total_lines
        slice_meta = {"mode": "tail", "lines_returned": min(tail, total_lines), "total_lines": total_lines}
    elif offset > 0 or limit is not None:
        # offset/limit are BYTES (matches `size` and the tool contract). Slice the
        # raw bytes and snap both ends to UTF-8 character boundaries so a page
        # never splits an accented char and next_offset resumes exactly.
        raw = text.encode("utf-8")
        total = len(raw)
        start = max(0, int(offset))
        end = total if limit is None else min(total, start + max(0, int(limit)))

        def _snap(i: int) -> int:
            while 0 < i < total and (raw[i] & 0xC0) == 0x80:
                i -= 1
            return i

        start = _snap(min(start, total))
        end = _snap(end)
        if end <= start < total and limit:
            # limit smaller than one character: take the whole char so paging advances
            end = start + 1
            while end < total and (raw[end] & 0xC0) == 0x80:
                end += 1
        content = raw[start:end].decode("utf-8")
        truncated = start > 0 or end < total
        slice_meta = {
            "mode": "byte_range",
            "offset": start,
            "bytes_returned": end - start,
        }
        if end < total and limit is not None:
            slice_meta["next_offset"] = end
    else:
        content = text

    result: dict[str, Any] = {
        "path": rel_path,
        "content": content,
        "size": size,
        "mtime": stat.st_mtime,
    }
    if truncated:
        result["truncated"] = True
        result["slice"] = slice_meta
    # Frontmatter parsing is only meaningful for full reads — partial reads can
    # cut the YAML block in half. Skip it for slices.
    if not truncated:
        fm, body = _parse_frontmatter(content)
        if fm is not None:
            result["frontmatter"] = fm
            result["body"] = body
    return result


def _plan_mode_guard(*rel_paths: str) -> None:
    """Storage-level backstop for chat plan mode (agent/mode_policy.py, layer 4).

    In plan mode only ``plans/`` may change. A refusal here means a tool was
    mislabeled READ_ONLY in the policy table, so it is logged for fixing.
    Outside plan mode (auto/execute/background) this is a no-op.
    """
    from .agent.chat_mode import is_plan_mode

    if not is_plan_mode():
        return
    for rel in rel_paths:
        norm = posixpath.normpath(normalize_rel(rel))  # defeats plans/../x
        if norm == "plans" or norm.startswith("plans/"):
            continue
        import logging

        logging.getLogger(__name__).warning(
            "plan-mode policy violation: vault write to %r refused", norm
        )
        from .vault_rules import ReservedPathError

        raise ReservedPathError(
            f"plan mode: vault writes are limited to plans/ (refused {norm!r}). "
            "Add this change as a step in the plan instead."
        )


def _check_shared_write(*rels: str, allow_root: bool = False) -> None:
    """Role check for mounted shared folders, plus: refuse to CREATE content under
    ``Shared/<name>/`` when ``<name>`` is not mounted and not already a personal folder.
    Otherwise a skill writing to a shared folder it lost (or never had) access to would
    silently land in the user's private vault and look shared."""
    _shared.assert_writable(*rels, allow_root=allow_root)
    for rel in rels:
        parts = rel.split("/")
        if len(parts) >= 2 and parts[0] == _shared.PREFIX and _shared.split(rel) is None:
            if not (_vault_root() / _shared.PREFIX / parts[1]).exists():
                raise PermissionError(
                    f"no access to shared folder {parts[1]!r}: it is not shared with you. "
                    "Use the shared_folder tool (action=request_access) to ask its owner."
                )


def assert_vault_writable(*rel_paths: str) -> None:
    """Public plan-mode check for writers that bypass :func:`write_file`
    (direct ``write_text`` into the vault). Raises ``ReservedPathError`` in
    plan mode for anything outside ``plans/``; no-op otherwise."""
    _plan_mode_guard(*rel_paths)
    _check_shared_write(*(normalize_rel(r) for r in rel_paths))


def write_file(rel_path: str, content: str) -> None:
    _plan_mode_guard(rel_path)
    _check_shared_write(normalize_rel(rel_path))
    if len(content.encode("utf-8", errors="replace")) > _MAX_SIZE:
        raise ValueError("content exceeds 1 MiB limit")
    root = _vault_root()
    full = _safe_resolve(rel_path, root)
    full.parent.mkdir(parents=True, exist_ok=True)
    # Atomic write via tempfile + os.replace
    fd, tmp = tempfile.mkstemp(dir=full.parent, prefix=".nexus_tmp_")
    try:
        # newline="" disables translation so content is written byte-for-byte.
        # Without it, text mode rewrites every "\n" as "\r\n" on Windows, which
        # turns content that already carries "\r\n" into "\r\r\n". The live
        # victim was agent/ontology_store.py, which writes entity-types.csv and
        # relations.csv through here via csv.DictWriter (already "\r\n") and
        # reads them back with newline="" — so it saw blank-line garbage and
        # the ontology, GraphRAG's extraction quality knob, silently degraded.
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(content)
        os.replace(tmp, full)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _post_write_hooks(rel_path, content)
    try:
        from . import vault_history
        if _shared.split(normalize_rel(rel_path)) is None:  # shared files live outside this home's git
            vault_history.record([rel_path], f"write: {rel_path}")
    except Exception:
        import logging
        logging.getLogger(__name__).warning("vault_history: record failed", exc_info=True)


def _post_write_hooks(rel_path: str, content: str) -> None:
    """Run search/index/graph hooks for a successful text write of rel_path.

    Extracted from write_file() so other code paths (vault_history.undo)
    can re-run indexing after restoring an older revision without duplicating
    the long catalog of best-effort calls.
    """
    try:
        from . import vault_search
        vault_search.index_path(rel_path, content)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("vault_search: index_path failed", exc_info=True)
    try:
        from . import vault_index
        fm, body = _parse_frontmatter(content)
        vault_index.reindex_file(rel_path, body if body is not None else content, fm)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("vault_index: reindex_file failed", exc_info=True)
    try:
        from . import vault_graph
        vault_graph.invalidate_cache()
    except Exception:
        pass
    _publish_update_events(rel_path, content)
    try:
        from .agent.graphrag_manager import schedule_index
        schedule_index(rel_path, content)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("graphrag: schedule_index failed", exc_info=True)


def _publish_update_events(rel_path: str, content: str) -> None:
    """Publish vault.indexed plus frontmatter-specific update events.

    Shared by the API write hooks and vault_watch (external changes) so
    both paths emit the same kanban refresh signals to the UI.
    """
    try:
        from .server.event_bus import publish
        publish({"type": "vault.indexed", "path": rel_path})
        fm, _ = _parse_frontmatter(content)
        event_type = "vault.updated"
        if fm is not None:
            if "kanban-plugin" in fm:
                event_type = "vault.kanban_updated"
        if event_type != "vault.indexed":
            publish({"type": event_type, "path": rel_path})
    except Exception:
        pass


def _post_remove_hooks(rel_paths: list[str]) -> None:
    """Run search/index/graph hooks for one or more removed paths."""
    for rel in rel_paths:
        try:
            from . import vault_search
            vault_search.remove_path(rel)
        except Exception:
            import logging
            logging.getLogger(__name__).warning("vault_search: remove_path failed", exc_info=True)
        try:
            from . import vault_index
            vault_index.remove_file(rel)
        except Exception:
            import logging
            logging.getLogger(__name__).warning("vault_index: remove_file failed", exc_info=True)
        try:
            from .agent.graphrag_manager import remove_source
            remove_source(rel)
        except Exception:
            import logging
            logging.getLogger(__name__).warning("graphrag: remove_source failed", exc_info=True)
        try:
            from .server.event_bus import publish
            publish({"type": "vault.removed", "path": rel})
        except Exception:
            pass
    try:
        from . import vault_graph
        vault_graph.invalidate_cache()
    except Exception:
        pass


def delete(rel_path: str, recursive: bool = False) -> None:
    _plan_mode_guard(rel_path)
    _check_shared_write(normalize_rel(rel_path))
    import shutil
    root = _vault_root()
    full = _safe_resolve(rel_path, root)
    removed_rel: list[str] = []
    if full.is_file():
        full.unlink()
        removed_rel.append(rel_path)
    elif full.is_dir():
        if recursive:
            root_real = Path(os.path.realpath(root))
            shared_base = normalize_rel(rel_path).rstrip("/") if _shared.split(normalize_rel(rel_path)) else None
            for sub in full.rglob("*"):
                if sub.is_file():
                    if shared_base is not None:
                        removed_rel.append(f"{shared_base}/{sub.relative_to(full).as_posix()}")
                    else:
                        removed_rel.append(sub.relative_to(root_real).as_posix())
            shutil.rmtree(full)
        else:
            full.rmdir()  # raises if non-empty
    else:
        raise FileNotFoundError(f"no such file or directory: {rel_path!r}")
    _post_remove_hooks(removed_rel or [rel_path])
    try:
        from . import vault_history
        # delete may have removed a folder + many files; staging -A captures
        # the whole change set in one commit.
        if _shared.split(normalize_rel(rel_path)) is None:
            vault_history.record([], f"delete: {rel_path}")
    except Exception:
        import logging
        logging.getLogger(__name__).warning("vault_history: record failed", exc_info=True)


def move(from_path: str, to_path: str) -> None:
    _plan_mode_guard(from_path, to_path)
    _check_shared_write(normalize_rel(from_path), normalize_rel(to_path))
    root = _vault_root()
    src = _safe_resolve(from_path, root)
    dst = _safe_resolve(to_path, root)
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)
    try:
        from . import vault_search
        vault_search.rename_path(from_path, to_path)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("vault_search: rename_path failed", exc_info=True)
    try:
        from . import vault_index
        vault_index.rename_file(from_path, to_path)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("vault_index: rename_file failed", exc_info=True)
    try:
        from . import vault_graph
        vault_graph.invalidate_cache()
    except Exception:
        pass
    # GraphRAG keys chunks by source_path, so a rename = remove(old) + index(new).
    try:
        from .agent.graphrag_manager import remove_source, schedule_index
        remove_source(from_path)
        try:
            with open(_safe_resolve(to_path, _vault_root()), "r", encoding="utf-8") as f:
                new_content = f.read()
            schedule_index(to_path, new_content)
        except (OSError, UnicodeDecodeError):
            pass
    except Exception:
        import logging
        logging.getLogger(__name__).warning("graphrag: move hook failed", exc_info=True)
    try:
        from .server.event_bus import publish
        publish({"type": "vault.removed", "path": from_path})
        publish({"type": "vault.indexed", "path": to_path})
    except Exception:
        pass
    try:
        from . import vault_history
        vault_history.record([], f"move: {from_path} -> {to_path}")
    except Exception:
        import logging
        logging.getLogger(__name__).warning("vault_history: record failed", exc_info=True)


def write_file_bytes(rel_path: str, data: bytes) -> None:
    _plan_mode_guard(rel_path)
    _check_shared_write(normalize_rel(rel_path))
    if len(data) > _MAX_BINARY_SIZE:
        raise ValueError(
            f"content exceeds {_MAX_BINARY_SIZE // (1024 * 1024)} MiB limit"
        )
    root = _vault_root()
    full = _safe_resolve(rel_path, root)
    full.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=full.parent, prefix=".nexus_tmp_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, full)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        from . import vault_graph
        vault_graph.invalidate_cache()
    except Exception:
        pass
    try:
        from . import vault_history
        if _shared.split(normalize_rel(rel_path)) is None:  # shared files live outside this home's git
            vault_history.record([rel_path], f"write: {rel_path}")
    except Exception:
        import logging
        logging.getLogger(__name__).warning("vault_history: record failed", exc_info=True)


def create_folder(rel_path: str) -> None:
    _plan_mode_guard(rel_path)
    _check_shared_write(normalize_rel(rel_path), allow_root=True)
    root = _vault_root()
    full = _safe_resolve(rel_path, root)
    full.mkdir(parents=True, exist_ok=True)
