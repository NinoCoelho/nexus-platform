# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Pure helpers behind the MCP config routes: validation, secret handling, import.

Secret refs use the project-wide ``$NAME`` placeholder syntax (see
``secrets_substitute``), e.g. ``Authorization = "$MCP_GITHUB_AUTHORIZATION"``;
the real value lives in ``secrets.toml``.
"""

from __future__ import annotations

import re
from typing import Any

from . import secrets
from .config_schema import McpServerEntry
from .secrets_substitute import _PLACEHOLDER_RE

MASK = "••••••••"
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$")
_SENSITIVE_RE = re.compile(r"auth|token|key|secret|passw|cookie|credential", re.IGNORECASE)


def valid_name(name: str) -> bool:
    # "__" separates server and tool in namespaced tool names.
    return bool(_NAME_RE.match(name)) and "__" not in name


def is_sensitive(key: str) -> bool:
    return bool(_SENSITIVE_RE.search(key))


def has_ref(value: str) -> bool:
    return bool(_PLACEHOLDER_RE.search(value))


def secret_ref_name(server: str, key: str) -> str:
    return f"MCP_{secrets.env_key(server)}_{secrets.env_key(key)}"


def mask_entry(entry: McpServerEntry) -> dict[str, Any]:
    """Entry as shown to the UI: plain sensitive values hidden, refs kept."""

    def _mask(d: dict[str, str]) -> dict[str, str]:
        return {k: (MASK if is_sensitive(k) and v and not has_ref(v) else v) for k, v in d.items()}

    out = entry.model_dump()
    out["headers"] = _mask(entry.headers)
    out["env"] = _mask(entry.env)
    return out


def _store_sensitive(
    server: str, incoming: dict[str, str], existing: dict[str, str]
) -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in incoming.items():
        if not is_sensitive(key) or not value or has_ref(value):
            out[key] = value
        elif value == MASK:
            if key not in existing:
                raise ValueError(f"{key!r}: masked placeholder with no stored value")
            out[key] = existing[key]
        else:
            ref = secret_ref_name(server, key)
            secrets.set(ref, value, kind="mcp")
            out[key] = f"${ref}"
    return out


def prepare_entry(name: str, body: dict[str, Any], existing: McpServerEntry | None) -> McpServerEntry:
    """Validate ``body`` and move plain sensitive header/env values into secrets.

    Raises ``ValueError`` (message safe to show) on invalid input. Secrets are
    only written after the entry itself validated.
    """
    if not valid_name(name):
        raise ValueError("invalid server name (letters, digits, '-' and '_'; no '__'; max 48)")
    try:
        entry = McpServerEntry.model_validate(body)
    except Exception as e:  # pydantic ValidationError
        raise ValueError(str(e)) from e
    if entry.transport == "stdio" and not entry.command:
        raise ValueError("command is required for stdio transport")
    if entry.transport != "stdio" and not entry.url.strip():
        raise ValueError("url is required for remote transport")
    if entry.auth == "oauth" and entry.transport == "stdio":
        raise ValueError("oauth is only available for remote servers")
    entry.headers = _store_sensitive(name, entry.headers, existing.headers if existing else {})
    entry.env = _store_sensitive(name, entry.env, existing.env if existing else {})
    return entry


def unmask_body(body: dict[str, Any], existing: McpServerEntry | None) -> dict[str, Any]:
    """Swap masked placeholders in a draft (e.g. for "Test connection" while
    editing) with the stored values, so the test uses the real credentials."""
    if existing is None:
        return body
    out = dict(body)
    for field in ("headers", "env"):
        stored = getattr(existing, field)
        cur = body.get(field)
        if isinstance(cur, dict):
            out[field] = {k: (stored.get(k, v) if v == MASK else v) for k, v in cur.items()}
    return out


def referenced_secrets(server: str, entry: McpServerEntry) -> list[str]:
    """Secret names created for this server that the entry still references."""
    prefix = f"MCP_{secrets.env_key(server)}_"
    found: list[str] = []
    for value in [*entry.headers.values(), *entry.env.values(), entry.url]:
        found += [m for m in _PLACEHOLDER_RE.findall(value) if m.startswith(prefix)]
    return found


def convert_mcp_servers(payload: Any) -> list[dict[str, Any]]:
    """Claude Desktop / Cursor / VS Code ``mcpServers`` -> preview rows.

    Each row: ``{name, entry, error}`` (``entry`` is a McpServerEntry dict when
    ``error`` is None). Nothing is saved or stored.
    """
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object")
    servers = payload.get("mcpServers", payload.get("servers"))
    if not isinstance(servers, dict) or not servers:
        raise ValueError('expected {"mcpServers": {...}} with at least one server')
    rows: list[dict[str, Any]] = []
    for raw_name, spec in servers.items():
        name = re.sub(r"[^A-Za-z0-9_-]+", "-", str(raw_name)).strip("-_").replace("__", "_")[:48]
        row: dict[str, Any] = {"name": name, "entry": None, "error": None}
        rows.append(row)
        if not isinstance(spec, dict):
            row["error"] = "server definition must be an object"
            continue
        kind = str(spec.get("type") or spec.get("transport") or "").lower()
        data: dict[str, Any] = {}
        cmd = spec.get("command")
        if spec.get("url") and kind != "stdio":
            data["transport"] = "sse" if kind == "sse" else "streamable-http"
            data["url"] = str(spec["url"])
        elif cmd:
            data["transport"] = "stdio"
            data["command"] = (cmd if isinstance(cmd, list) else [str(cmd)]) + [
                str(a) for a in (spec.get("args") or [])
            ]
        else:
            row["error"] = "needs either 'command' or 'url'"
            continue
        if isinstance(spec.get("env"), dict):
            data["env"] = {str(k): str(v) for k, v in spec["env"].items()}
        if isinstance(spec.get("headers"), dict):
            data["headers"] = {str(k): str(v) for k, v in spec["headers"].items()}
        if spec.get("disabled") is True:
            data["enabled"] = False
        try:
            row["entry"] = McpServerEntry.model_validate(data).model_dump()
        except Exception as e:  # noqa: BLE001
            row["error"] = str(e)
        if not valid_name(name):
            row["error"] = row["error"] or "invalid server name"
    return rows
