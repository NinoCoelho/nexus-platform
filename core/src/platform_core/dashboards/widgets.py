# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Widget type registry for dashboards.

``resolve(type, source, config)`` turns a widget definition into JSON data.
Only types in ``_HANDLERS`` are *accepted* by the model validator; the rest
have a stub that answers "não implementado" and stay out of ``ACCEPTED``
until they get a real handler (move the entry from ``_STUBS`` to ``_HANDLERS``).
A source is chosen by the dashboard owner and always names vault files by
vault-relative path (``validate_source``); every path is re-checked at
resolve time to stay *inside* the vault (no ``..``, no symlink out). There is
no handler that takes a path from a request.

Source shapes by type:
* note/slides/csv/kanban/datatable/image: ``"path"`` (note/slides: ``.md``)
* kpi/bar/line/area/pie/donut/table: ``{tables: [paths], query: "SELECT ..."}``
* calendar: optional ``"calendar.md"`` (all calendars when omitted)
* text: no source (``config.data`` from set_data, else ``config.text``)
"""

from __future__ import annotations

import base64
import mimetypes
import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import md_sections

Handler = Callable[[Any, dict[str, Any]], dict[str, Any]]

NOTE_MAX_CHARS = 20_000
CSV_MAX_ROWS = 200
CSV_DEFAULT_ROWS = 50
TEXT_MAX_CHARS = 5_000
IMAGE_MAX_BYTES = 1_000_000
MAX_TABLES = 8
QUERY_MAX_CHARS = 4_000

QUERY_TYPES = ("kpi", "bar", "line", "area", "pie", "donut", "table")
# What each type needs as ``source``: a path, a query spec, an optional path or nothing.
_SOURCE_KIND: dict[str, str] = {
    "note": "path", "slides": "path", "csv": "path", "kanban": "path", "datatable": "path", "image": "path",
    "calendar": "opt_path", "text": "none", **dict.fromkeys(QUERY_TYPES, "query"),
}
_SELECT_RE = re.compile(r"^\s*(SELECT|WITH)\b", re.IGNORECASE)
# Defence in depth only: the real isolation is ``sql_sandbox`` (external access off +
# locked config). This denylist just rejects obvious abuse early, at validation time.
_FORBIDDEN_SQL = re.compile(
    r"\b(read_\w+|\w+_scan|glob|getenv|current_setting|pragma_\w+|duckdb_\w+|query|query_table|"
    r"load_extension|install_extension|sniff_csv)\s*\(|\b(from|join)\s*['\"]|;",
    re.IGNORECASE,
)


class WidgetError(Exception):
    pass


class WidgetNotFound(WidgetError):
    pass


def path_error(path: Any) -> str | None:
    """Lexical check of a vault-relative path (no I/O)."""
    from .. import vault

    if not isinstance(path, str) or not path.strip():
        return "caminho vazio ou inválido"
    if path.startswith("/") or "\0" in path:
        return f"caminho deve ser relativo ao vault: {path!r}"
    rel = vault.normalize_rel(path)
    if not rel or ".." in rel.replace("\\", "/").split("/"):
        return f"caminho fora do vault: {path!r}"
    return None


def validate_source(type_: str, source: Any) -> str | None:
    """Static check of ``source`` for a widget type; error message or None."""
    kind = _SOURCE_KIND.get(type_)
    if kind is None:
        return None
    if kind == "none":
        return "não usa 'source'" if source is not None else None
    if kind == "opt_path" and source is None:
        return None
    if kind in ("path", "opt_path"):
        if source is None:
            return f"tipo {type_!r} exige 'source' (caminho no vault)"
        return path_error(source)
    # query
    if not isinstance(source, dict):
        return f"tipo {type_!r} exige 'source': {{tables: [caminhos], query: SELECT...}}"
    tables, query = source.get("tables"), source.get("query")
    if not isinstance(tables, list) or not tables or len(tables) > MAX_TABLES:
        return f"source.tables deve ser uma lista de 1 a {MAX_TABLES} caminhos"
    for t in tables:
        if (err := path_error(t)) is not None:
            return f"source.tables: {err}"
    if not isinstance(query, str) or not query.strip() or len(query) > QUERY_MAX_CHARS:
        return "source.query obrigatória (texto)"
    if not _SELECT_RE.match(query):
        return "source.query: apenas SELECT / WITH"
    if _FORBIDDEN_SQL.search(query):
        return "source.query: função/comando não permitido (leitura de arquivos, ';', etc.)"
    return None


def vault_rel(path: str) -> str:
    """Canonical vault-relative form of a source path (``vault://`` and leading ``/`` stripped)."""
    from .. import vault

    return vault.normalize_rel(path)


def _safe_file(type_: str, source: Any) -> tuple[str, Path]:
    """Vault-relative path + real file; must resolve inside the vault (symlinks included)."""
    from .. import vault

    if (err := path_error(source)) is not None:
        raise WidgetError(f"widget {type_!r}: {err}")
    rel = vault.normalize_rel(source)
    try:
        real = vault.resolve_path(rel)
    except ValueError as e:
        raise WidgetError(f"widget {type_!r}: {e}") from e
    if not real.is_file():
        raise WidgetError(f"widget {type_!r}: arquivo não encontrado: {rel!r}")
    return rel, real


def _need_source(type_: str, source: str | None) -> str:
    if not source:
        raise WidgetError(f"widget {type_!r} exige 'source' (caminho no vault)")
    return _safe_file(type_, source)[0]


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if v == v and v not in (float("inf"), float("-inf")) else None
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_jsonable(x) for x in v]
    return str(v)


def _read_text(type_: str, source: str | None) -> tuple[str, str]:
    from .. import vault

    rel = _need_source(type_, source)
    try:
        res = vault.read_file(rel)
    except (OSError, ValueError) as e:
        raise WidgetError(f"não foi possível ler {rel!r}: {e}") from e
    if res.get("binary"):
        raise WidgetError(f"{rel!r} não é texto")
    return rel, str(res.get("content", ""))


def _read_md(type_: str, source: str | None) -> tuple[str, str]:
    rel, text = _read_text(type_, source)
    if not rel.lower().endswith(".md"):
        raise WidgetError(f"widget {type_!r} lê apenas .md: {rel!r}")
    return rel, text


def _note(source: str | None, config: dict[str, Any]) -> dict[str, Any]:
    rel, text = _read_md("note", source)
    cap = min(int(config.get("max_chars") or NOTE_MAX_CHARS), NOTE_MAX_CHARS)
    extra: dict[str, Any] = {}
    section = config.get("section")
    if isinstance(section, str) and section.strip():
        found = md_sections.find_section(text, section, config.get("include_children") is not False)
        if found is None:
            raise WidgetError(f"seção não encontrada em {rel!r}: {section!r}")
        extra["section"], text = found
    return {"type": "note", "path": rel, "markdown": text[:cap], "truncated": len(text) > cap, **extra}


def _slides(source: str | None, config: dict[str, Any]) -> dict[str, Any]:
    rel, text = _read_md("slides", source)
    interval = config.get("interval", "auto")
    slides, truncated = md_sections.build_slides(
        text,
        max_level=int(config.get("max_level") or 6),
        include_intro=config.get("include_intro") is not False,
        interval=interval,
        speed=float(config.get("speed") or 1),
        grouping=config.get("grouping") or "auto",
        target_words=int(config.get("target_words") or 120),
        fallback_title=Path(rel).stem,
    )
    return {"type": "slides", "path": rel, "truncated": truncated, "interval": interval, "slides": slides}


def md_outline(path: Any) -> tuple[str, list[dict[str, Any]]]:
    """Headings of a vault ``.md`` for the section picker. Raises ``WidgetNotFound`` (404) or ``WidgetError`` (422)."""
    from .. import vault

    if (err := path_error(path)) is not None:
        raise WidgetError(err)
    rel = vault.normalize_rel(path)
    if not rel.lower().endswith(".md"):
        raise WidgetError(f"apenas arquivos .md têm seções: {rel!r}")
    try:
        real = vault.resolve_path(rel)
    except ValueError as e:
        raise WidgetError(f"caminho fora do vault: {rel!r}") from e
    if not real.is_file():
        raise WidgetNotFound(f"arquivo não encontrado: {rel!r}")
    try:
        res = vault.read_file(rel)
    except (OSError, ValueError) as e:
        raise WidgetError(f"não foi possível ler {rel!r}: {e}") from e
    if res.get("binary"):
        raise WidgetError(f"{rel!r} não é texto")
    return rel, md_sections.outline(str(res.get("content", "")))


def _csv(source: str | None, config: dict[str, Any]) -> dict[str, Any]:
    from .. import vault_csv

    rel = _need_source("csv", source)
    limit = max(1, min(int(config.get("limit") or CSV_DEFAULT_ROWS), CSV_MAX_ROWS))
    try:
        page = vault_csv.csv_read_page(
            rel,
            offset=max(0, int(config.get("offset") or 0)),
            limit=limit,
            sort=config.get("sort"),
            sort_dir="desc" if config.get("sort_dir") == "desc" else "asc",
        )
    except (OSError, ValueError) as e:
        raise WidgetError(f"não foi possível ler {rel!r}: {e}") from e
    return {"type": "csv", **page}


def _kanban(source: str | None, config: dict[str, Any]) -> dict[str, Any]:
    from ..vault_kanban import parser
    from ..vault_kanban.models import KANBAN_PLUGIN_KEY

    rel, text = _read_text("kanban", source)
    board = parser.parse(text)
    if KANBAN_PLUGIN_KEY not in board.frontmatter:
        raise WidgetError(f"{rel!r} não é um board kanban")
    return {"type": "kanban", "path": rel, "board": board.to_dict()}


def _query(type_: str) -> Handler:
    def handler(source: Any, config: dict[str, Any]) -> dict[str, Any]:
        from .sql_sandbox import run_query

        if (err := validate_source(type_, source)) is not None:
            raise WidgetError(f"widget {type_!r}: {err}")
        tables = [_safe_file(type_, t)[0] for t in source["tables"]]
        res = run_query(tables, source["query"])
        if res.get("error"):
            raise WidgetError(f"consulta falhou: {res['error']}")
        out: dict[str, Any] = {
            "type": type_, "columns": res["columns"], "rows": _jsonable(res["rows"]),
            "row_count": res["row_count"], "truncated": bool(res.get("truncated")),
            "config": _jsonable({k: v for k, v in config.items() if k != "data"}),
        }
        if type_ == "kpi":
            row = out["rows"][0] if out["rows"] else {}
            col = config.get("value") if config.get("value") in row else (out["columns"][0]["name"] if out["columns"] else None)
            out["value"] = row.get(col) if col else None
        return out

    return handler


def _datatable(source: str | None, config: dict[str, Any]) -> dict[str, Any]:
    from .. import vault_datatable

    rel, text = _read_text("datatable", source)
    if not vault_datatable.is_datatable_file(text):
        raise WidgetError(f"{rel!r} não é uma data-table")
    limit = max(1, min(int(config.get("limit") or CSV_DEFAULT_ROWS), CSV_MAX_ROWS))
    try:
        tbl = vault_datatable.read_table(rel)
    except Exception as e:  # noqa: BLE001 — parser raises assorted errors on a non-table file
        raise WidgetError(f"{rel!r} não é uma data-table válida: {e}") from e
    rows = tbl.get("rows") or []
    return {
        "type": "datatable", "path": rel, "schema": _jsonable(tbl.get("schema") or {}),
        "rows": _jsonable(rows[:limit]), "row_count": len(rows), "truncated": len(rows) > limit,
    }


def _text(source: Any, config: dict[str, Any]) -> dict[str, Any]:
    text = config.get("data", config.get("text"))  # set_data wins over the authored text
    if not isinstance(text, str):
        raise WidgetError("widget 'text' exige config.text (texto)")
    return {"type": "text", "text": text[:TEXT_MAX_CHARS], "truncated": len(text) > TEXT_MAX_CHARS}


def _image(source: str | None, config: dict[str, Any]) -> dict[str, Any]:
    if not source:
        raise WidgetError("widget 'image' exige 'source' (caminho no vault)")
    rel, real = _safe_file("image", source)
    mime = mimetypes.guess_type(rel)[0] or ""
    if not mime.startswith("image/"):
        raise WidgetError(f"{rel!r} não é uma imagem")
    size = real.stat().st_size
    if size > IMAGE_MAX_BYTES:
        raise WidgetError(f"imagem maior que {IMAGE_MAX_BYTES // 1000} KB ({size} bytes): {rel!r}")
    uri = f"data:{mime};base64,{base64.b64encode(real.read_bytes()).decode()}"
    return {"type": "image", "path": rel, "mime": mime, "bytes": size, "data_uri": uri, "alt": str(config.get("alt") or "")}


def _calendar(source: str | None, config: dict[str, Any]) -> dict[str, Any]:
    from ..vault_calendar import calendars

    rel = _need_source("calendar", source) if source else None
    limit = max(1, min(int(config.get("limit") or 100), 500))
    try:
        hits = calendars.query_events(
            from_utc=config.get("from"), to_utc=config.get("to"),
            status=config.get("status") or None, calendar_path=rel, limit=limit,
        )
    except (OSError, ValueError) as e:
        raise WidgetError(f"não foi possível ler o calendário: {e}") from e
    return {"type": "calendar", "path": rel, "events": _jsonable(hits), "count": len(hits)}


_HANDLERS: dict[str, Handler] = {
    "note": _note, "slides": _slides, "csv": _csv, "kanban": _kanban, "datatable": _datatable,
    "text": _text, "image": _image, "calendar": _calendar,
    **{t: _query(t) for t in QUERY_TYPES},
}

# What the model validator accepts: never a type without a real handler.
ACCEPTED: frozenset[str] = frozenset(_HANDLERS)
PLANNED: frozenset[str] = frozenset()


def resolve(type_: str, source: Any, config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Widget data as JSON. Never raises: failures come back as ``{"ok": False, "error"}``."""
    handler = _HANDLERS.get(type_)
    if handler is None:
        return {"ok": False, "error": f"tipo de widget desconhecido: {type_!r}"}
    try:
        return {"ok": True, **handler(source, dict(config or {}))}
    except WidgetError as e:
        return {"ok": False, "error": str(e)}
    except (TypeError, ValueError, KeyError) as e:  # bad config values (e.g. limit="x")
        return {"ok": False, "error": f"config inválida: {e}"}
