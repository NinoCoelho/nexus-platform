# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Vault agent tools: vault_read, vault_write, vault_list."""

from __future__ import annotations

import json
from typing import Any, Callable

from .. import vault as _vault_mod
from ..agent.llm import ToolSpec
from ..edition import by_edition

_SESSION_PREFIX = "sessions/"


def _current_session_id() -> str | None:
    from ..agent.context import CURRENT_SESSION_ID
    return CURRENT_SESSION_ID.get(None)


def resolve_scoped(path: str, sid: str | None) -> str:
    """Resolve ``path`` the way the agent's own writes scope it.

    The agent's writes land under ``sessions/{sid}/`` when the top-level
    folder doesn't exist yet (see ``_scope_write_path``), and the model often
    cites the short path. The plain file wins when it exists; otherwise the
    session-scoped copy when *that* exists; otherwise ``path`` unchanged (so
    the caller reports "not found" on the path it was given).
    """
    if not sid or path.startswith(_SESSION_PREFIX):
        return path
    from .. import vault

    def _is_file(rel: str) -> bool:
        try:
            return vault.resolve_path(rel).is_file()
        except (FileNotFoundError, ValueError):
            return False

    if _is_file(path):
        return path
    scoped = f"{_SESSION_PREFIX}{sid}/{path}"
    return scoped if _is_file(scoped) else path


def _resolve_read_path(path: str) -> str:
    return resolve_scoped(path, _current_session_id())


def _dumps(obj: dict) -> str:
    return json.dumps(obj, default=str)


VAULT_LIST_TOOL = ToolSpec(
    name="vault_list",
    description=(
        "List files and folders in the vault (or a subdirectory). "
        "Use this to discover valid paths before calling `vault_read`, `vault_write`, "
        "`vault_csv`, or `datatable_manage`. User attachments live in `uploads/`"
        + by_edition(
            "; the `terminal` sandbox cannot see the vault, so read them with `vault_*` tools.", "."
        )
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Subdirectory to list (default: root).",
            },
        },
    },
)

VAULT_READ_TOOL = ToolSpec(
    name="vault_read",
    description=(
        "Read a file from the vault. Returns content and parsed frontmatter if present.\n\n"
        "Files larger than 64KB are auto-truncated. Use `head`/`tail` (line counts) "
        "or `offset`/`limit` (byte ranges) to read specific slices of large files. "
        "When the result contains `truncated: true`, the response also includes a "
        "`slice` object with metadata (lines_returned, next_offset, …) so you can "
        "page through the file. Reading a 1MB CSV in one shot will pollute the "
        "conversation context — always slice large files.\n\n"
        "Anti-patterns:\n"
        "- Do NOT use `vault_read` for large structured datasets (`.csv`, `.tsv`, "
        "`.jsonl`); prefer `vault_csv` (DuckDB-backed, no raw data into context) or "
        "`datatable_manage.import_csv`. Dumping large raw files into context wastes "
        "tokens and increases hallucination risk.\n"
        "- Do NOT use `vault_read` on data-table `.md` files (frontmatter `data-table-plugin: basic`) "
        "for analysis — use `datatable_manage action=view` instead.\n\n"
        "To discover valid paths, use `vault_list`.\n\n"
        "ZIP archives (`.zip`): with no extra args, returns the member list (name, "
        "size). Pass `member` to read one text member, or `extract=true` to unpack "
        "everything into the vault (`dest`, default `uploads/<zip-name>/`) so "
        "`vault_read`/`skill_manage` can use the files. Other binaries "
        "(pdf/xlsx/docx) are not readable here; use the `markitdown` skill."
        + by_edition(
            " The `terminal` sandbox cannot see the vault, so never try to unzip there.", ""
        )
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Relative path within the vault."},
            "member": {
                "type": "string",
                "description": "ZIP only: path of one archive member to read as text.",
            },
            "extract": {
                "type": "boolean",
                "description": "ZIP only: unpack all members into the vault under `dest`.",
            },
            "dest": {
                "type": "string",
                "description": "ZIP only, with extract: vault folder to unpack into.",
            },
            "head": {
                "type": "integer",
                "description": "Return only the first N lines. Mutually exclusive with tail/offset/limit.",
            },
            "tail": {
                "type": "integer",
                "description": "Return only the last N lines. Mutually exclusive with head/offset/limit.",
            },
            "offset": {
                "type": "integer",
                "description": "Byte offset to start reading from (0-based). Pair with `limit`.",
            },
            "limit": {
                "type": "integer",
                "description": "Maximum bytes to return (default: 64KB cap when no slice args given).",
            },
        },
        "required": ["path"],
    },
)

VAULT_WRITE_TOOL = ToolSpec(
    name="vault_write",
    description=(
        "Write (create or overwrite) a text file in the vault "
        + by_edition(
            "(server-side; the sandboxed `terminal` cannot see the vault — to move binaries "
            "built in the sandbox into it use `workspace_transfer`).",
            "(for other files, use `cp` in `terminal`).",
        )
        + "\n\n"
        "Safe usage pattern:\n"
        "- Before overwriting an existing path, call `vault_read` with `head=20` to "
        "verify content and confirm you intend to overwrite.\n"
        "- If unsure whether the path exists, check with `vault_list` first.\n"
        "- If you want to preserve existing content, write to a new path instead of "
        "overwriting (e.g. append a timestamp or version suffix).\n"
        "- Overwriting data-table or kanban `.md` files directly bypasses their "
        "schema validation — prefer `datatable_manage`/`kanban_manage` for those."
    ),
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Relative path within the vault."},
            "content": {"type": "string", "description": "UTF-8 text content to write."},
        },
        "required": ["path", "content"],
    },
)

VAULT_SEARCH_TOOL = ToolSpec(
    name="vault_search",
    description=(
        "Search all vault notes. By default combines keyword (full-text) matches with "
        "semantic matches from the vector index, so conceptual queries find notes that "
        "don't contain the exact words. Returns matching file paths and snippets. "
        "Use mode=keyword for exact-term lookups (names, ids, rare tokens)."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search query."},
            "limit": {"type": "integer", "description": "Max results to return (default 10)."},
            "mode": {
                "type": "string",
                "enum": ["hybrid", "keyword"],
                "description": "hybrid (default): keyword + semantic; keyword: full-text only.",
            },
        },
        "required": ["query"],
    },
)

VAULT_TAGS_TOOL = ToolSpec(
    name="vault_tags",
    description=(
        "List all tags in the vault (with file counts), or list files for a specific tag. "
        "Omit `tag` to get the full tag index; provide `tag` to get files with that tag."
    ),
    parameters={
        "type": "object",
        "properties": {
            "tag": {
                "type": "string",
                "description": "Tag name to look up. Omit to list all tags.",
            },
        },
    },
)

VAULT_BACKLINKS_TOOL = ToolSpec(
    name="vault_backlinks",
    description="List all vault files that link to the given file path.",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Relative path within the vault."},
        },
        "required": ["path"],
    },
)

VAULT_TOOLS = [VAULT_LIST_TOOL, VAULT_READ_TOOL, VAULT_WRITE_TOOL, VAULT_SEARCH_TOOL, VAULT_TAGS_TOOL, VAULT_BACKLINKS_TOOL]

VAULT_SEMANTIC_SEARCH_TOOL = ToolSpec(
    name="vault_semantic_search",
    description=(
        "Semantic search across vault notes using vector embeddings and entity graph. "
        "Returns relevant chunks with source file paths and related entities. "
        "More powerful than vault_search for conceptual queries."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Natural language search query."},
            "limit": {"type": "integer", "description": "Max results to return (default 10)."},
        },
        "required": ["query"],
    },
)

_REGISTRY: dict[str, Callable[[dict[str, Any]], str]] = {}


def _tool_vault_list(args: dict[str, Any]) -> str:
    from .. import vault

    path = _vault_mod.normalize_rel(args.get("path", ""))
    entries = vault.list_tree()
    if path:
        entries = [e for e in entries if e.path.startswith(path.rstrip("/") + "/") or e.path == path]
    return _dumps({"ok": True, "entries": [{"path": e.path, "type": e.type, "size": e.size} for e in entries]})


_ZIP_MAX_MEMBERS = 500
_ZIP_MAX_TOTAL = 64 * 1024 * 1024
_ZIP_MEMBER_TEXT_CAP = 64 * 1024


def _zip_members(zf: Any) -> list[Any]:
    """Safe, non-directory members (no absolute paths, no ``..``, no __MACOSX)."""
    out = []
    for info in zf.infolist():
        name = info.filename
        if info.is_dir() or name.startswith("/") or ".." in name.split("/"):
            continue
        if name.startswith("__MACOSX/") or name.rsplit("/", 1)[-1] == ".DS_Store":
            continue
        out.append(info)
    return out


def _zip_read(resolved: str, path: str, args: dict[str, Any]) -> str:
    import zipfile
    from pathlib import PurePosixPath

    from .. import vault

    try:
        full = vault.resolve_path(resolved)
        zf = zipfile.ZipFile(full)
    except (FileNotFoundError, ValueError) as exc:
        return _dumps({"ok": False, "error": f"cannot open zip: {exc}"})
    except zipfile.BadZipFile:
        return _dumps({"ok": False, "error": "not a valid zip archive"})

    with zf:
        members = _zip_members(zf)
        if len(members) > _ZIP_MAX_MEMBERS:
            return _dumps({"ok": False, "error": f"zip has {len(members)} members (max {_ZIP_MAX_MEMBERS})"})
        if sum(i.file_size for i in members) > _ZIP_MAX_TOTAL:
            return _dumps({"ok": False, "error": "zip uncompressed size exceeds 64 MiB"})

        member = args.get("member")
        if member:
            info = next((i for i in members if i.filename == member), None)
            if info is None:
                return _dumps({"ok": False, "error": f"no such member: {member!r}", "hint": "call without `member` to list members"})
            raw = zf.read(info)
            try:
                text = raw[:_ZIP_MEMBER_TEXT_CAP * 2].decode("utf-8") if len(raw) > _ZIP_MEMBER_TEXT_CAP * 2 else raw.decode("utf-8")
            except UnicodeDecodeError:
                return _dumps({"ok": False, "error": "member is binary; use extract=true and the markitdown skill"})
            truncated = len(text.encode("utf-8")) > _ZIP_MEMBER_TEXT_CAP
            if truncated:
                text = text.encode("utf-8")[:_ZIP_MEMBER_TEXT_CAP].decode("utf-8", "ignore")
            return _dumps({"ok": True, "path": path, "member": member, "content": text, "size": info.file_size, "truncated": truncated})

        if args.get("extract"):
            stem = PurePosixPath(resolved).stem
            dest = _vault_mod.normalize_rel(args.get("dest") or f"uploads/{stem}").strip("/")
            written: list[dict] = []
            for info in members:
                target = f"{dest}/{info.filename}"
                vault.write_file_bytes(target, zf.read(info))
                written.append({"path": target, "size": info.file_size})
            return _dumps({"ok": True, "path": path, "extracted": len(written), "files": written})

        return _dumps({
            "ok": True,
            "path": path,
            "archive": True,
            "members": [{"name": i.filename, "size": i.file_size} for i in members],
            "hint": "Pass `member` to read one text file, or `extract=true` (optional `dest`) to unpack into the vault.",
        })


def _tool_vault_read(args: dict[str, Any]) -> str:
    from .. import vault

    path = _vault_mod.normalize_rel(args.get("path", ""))
    if not path:
        return _dumps({"ok": False, "error": "`path` is required"})
    resolved = _resolve_read_path(path)
    if resolved.lower().endswith(".zip"):
        return _zip_read(resolved, path, args)
    head = args.get("head")
    tail = args.get("tail")
    offset = int(args.get("offset", 0) or 0)
    limit = args.get("limit")
    DEFAULT_BYTE_CAP = 64 * 1024
    if head is None and tail is None and limit is None and offset == 0:
        limit = DEFAULT_BYTE_CAP
    result = vault.read_file(
        resolved,
        offset=offset,
        limit=int(limit) if limit is not None else None,
        head=int(head) if head is not None else None,
        tail=int(tail) if tail is not None else None,
    )
    result["path"] = resolved
    if result.get("truncated"):
        result["hint"] = (
            "Output truncated. Use `head=N`/`tail=N` for line slices, "
            "or `offset`/`limit` (BYTES) to page. Pass `slice.next_offset` "
            "literally as the next `offset` — don't compute it yourself."
        )
    return _dumps({"ok": True, **result})


def _known_tags(limit: int = 20) -> list[str]:
    try:
        from .. import vault_index

        return [t["tag"] for t in vault_index.list_tags()[:limit]]
    except Exception:  # noqa: BLE001 — a cold/broken index never blocks a write
        return []


def _tool_vault_write(args: dict[str, Any]) -> str:
    from .. import vault
    from .. import vault_rules

    path = _vault_mod.normalize_rel(args.get("path", ""))
    content = args.get("content", "")
    if not path:
        return _dumps({"ok": False, "error": "`path` is required"})
    root = vault._vault_root()
    sid = _current_session_id()
    try:
        decision = vault_rules.apply_write_rules(
            path,
            content,
            vault_root=root,
            source=f"conversation:{sid}" if sid else None,
        )
    except ValueError as exc:  # ReservedPathError included
        return _dumps({"ok": False, "error": str(exc)})
    vault_rules.ensure_rules_file(root)
    vault.write_file(decision.path, decision.content)
    _trigger_graphrag_index(decision.path, decision.content)
    out: dict[str, Any] = {
        "ok": True,
        "path": decision.path,
        "link": f"vault://{decision.path}",
        "hint": "When citing this file to the user, use exactly `link` as the markdown href.",
        "known_tags": _known_tags(),
    }
    if decision.corrected_from:
        out["corrected_from"] = decision.corrected_from
        out["warning"] = (
            f"'{decision.corrected_from}' is outside the vault's top-level folders, so it was "
            f"saved to inbox/ for the user to triage (suggested folder: {decision.suggestion}/). "
            "Don't write it again elsewhere — that would duplicate it. Next time, pick one of "
            "the vault's top-level folders."
        )
    if decision.notes:
        out["notes"] = decision.notes
    return _dumps(out)


def _tool_vault_search(args: dict[str, Any]) -> Any:
    from .. import vault_search

    query = args.get("query", "")
    limit = int(args.get("limit", 10))
    if not query:
        return _dumps({"ok": False, "error": "`query` is required"})
    mode = (args.get("mode") or "hybrid").strip().lower()
    if mode not in ("hybrid", "keyword"):
        return _dumps({"ok": False, "error": "`mode` must be 'hybrid' or 'keyword'"})
    if mode == "hybrid":
        # Coroutine: callers await it (see the bridge wrapper in _loom_bridge/registry.py).
        return _handle_hybrid_search(query, limit)
    if vault_search.is_empty():
        vault_search.rebuild_from_disk()
    results = vault_search.search(query, limit=limit)
    return _dumps({"ok": True, "mode": "keyword", "results": results})


async def _handle_hybrid_search(query: str, limit: int) -> str:
    from ..vault_hybrid import hybrid_search

    try:
        out = await hybrid_search(query, limit=limit)
    except (ValueError, OSError) as exc:
        return _dumps({"ok": False, "error": str(exc)})
    return _dumps({"ok": True, **out})


def _tool_vault_tags(args: dict[str, Any]) -> str:
    from .. import vault_index

    tag = args.get("tag", "")
    vault_index.ensure_ready()
    if tag:
        files = vault_index.files_with_tag(tag)
        return _dumps({"ok": True, "tag": tag, "files": files})
    tags = vault_index.list_tags()
    return _dumps({"ok": True, "tags": tags})


def _tool_vault_backlinks(args: dict[str, Any]) -> str:
    from .. import vault_index

    path = _vault_mod.normalize_rel(args.get("path", ""))
    if not path:
        return _dumps({"ok": False, "error": "`path` is required"})
    vault_index.ensure_ready()
    links = vault_index.backlinks(path)
    return _dumps({"ok": True, "path": path, "backlinks": links})


def _tool_vault_semantic_search(args: dict[str, Any]) -> str:
    return _handle_semantic_search(args)


_REGISTRY.update({
    "vault_list": _tool_vault_list,
    "vault_read": _tool_vault_read,
    "vault_write": _tool_vault_write,
    "vault_search": _tool_vault_search,
    "vault_tags": _tool_vault_tags,
    "vault_backlinks": _tool_vault_backlinks,
    "vault_semantic_search": _tool_vault_semantic_search,
})


def handle_vault_tool(name: str, args: dict[str, Any]) -> str:
    """Dispatch a vault tool by name and return serialized JSON.

    Args:
        name: Tool name (``vault_list``, ``vault_read``, ``vault_write``,
              ``vault_search``, ``vault_tags``, ``vault_backlinks``,
              ``vault_semantic_search``).
        args: Tool parameters as defined by the corresponding ToolSpec.

    Returns:
        JSON with ``{"ok": true, ...}`` on success or ``{"ok": false, "error": ...}``.
        Non-serializable values (e.g. ``datetime.date`` from YAML frontmatter)
        are stringified via ``default=str`` to avoid crashing the SSE stream
        with a serialization exception.
    """
    handler = _REGISTRY.get(name)
    if not handler:
        return _dumps({"ok": False, "error": f"unknown vault tool: {name!r}"})
    try:
        return handler(args)
    except (ValueError, FileNotFoundError, OSError) as exc:
        return _dumps({"ok": False, "error": str(exc)})


def _get_graphrag_engine() -> Any:
    from ..agent.graphrag_manager import get_engine
    return get_engine()


async def _handle_semantic_search(args: dict[str, Any]) -> str:
    query = args.get("query", "")
    limit = int(args.get("limit", 10))
    if not query:
        return _dumps({"ok": False, "error": "`query` is required"})
    engine = _get_graphrag_engine()
    if engine is None:
        return _dumps({"ok": False, "error": "GraphRAG not enabled or not initialized"})
    try:
        results = await engine.retrieve(query, top_k=limit)
    except ValueError as exc:
        msg = str(exc)
        if "inhomogeneous" in msg or "setting an array element with a sequence" in msg:
            return _dumps({
                "ok": False,
                "error": (
                    "Vault embeddings have mixed dimensions — likely after an "
                    "embedding-model change. Re-index the vault before calling "
                    "vault_semantic_search again. Use `vault_search` (FTS) "
                    "for now."
                ),
                "recovery": "rebuild_vault_index",
            })
        raise
    return _dumps({
        "ok": True,
        "results": [
            {
                "source_path": r.source_path,
                "heading": r.heading,
                "snippet": r.content[:500],
                "score": round(r.score, 4),
                "source": r.source,
                "related_entities": r.related_entities,
            }
            for r in results
        ],
    })


def _trigger_graphrag_index(path: str, content: str) -> None:
    import asyncio
    from ..agent.graphrag_manager import schedule_index
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    schedule_index(path, content)
