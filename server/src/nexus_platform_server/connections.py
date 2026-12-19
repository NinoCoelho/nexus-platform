# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Admin-defined connections (MCP servers and REST APIs): pure helpers.

A connection is one row in ``connections``: non-secret ``config`` in clear, the
sensitive header/env/auth values Fernet-encrypted in ``secrets_enc`` (write-only:
the API only ever returns :data:`MASK`). The *overlay* is what a worker receives:
``{name: {"type": ..., ...config with real secret values...}}``, delivered in the
spawn env (``NEXUS_PLATFORM_CONNECTIONS``) and live via ``PUT /internal/connections``.
Memory-only on the worker — never written to its ``config.toml``.
"""

from __future__ import annotations

import json
import re
from typing import Any

from platform_core.mcp_config_ops import MASK, has_ref, is_sensitive, valid_name

CONNECTION_TYPES = ("mcp", "api")
MCP_TRANSPORTS = ("stdio", "sse", "streamable-http")
# Keys whose dict values may carry secrets (key-name heuristic from mcp_config_ops).
_SECRET_DICTS = ("headers", "env", "auth_params", "spec_headers")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ConnectionConfigError(ValueError):
    """Invalid connection payload (message is safe to show to the admin)."""


def validate_config(type_: str, name: str, config: dict[str, Any]) -> dict[str, Any]:
    """Normalise + validate ``config`` for ``type_``. Returns the cleaned dict."""
    if type_ not in CONNECTION_TYPES:
        raise ConnectionConfigError(f"type must be one of {', '.join(CONNECTION_TYPES)}")
    if not valid_name(name):
        raise ConnectionConfigError("name: letters, digits, '-' or '_' (max 48, no '__')")
    cfg = dict(config or {})
    if type_ == "mcp":
        transport = str(cfg.get("transport") or "stdio")
        if transport not in MCP_TRANSPORTS:
            raise ConnectionConfigError(f"transport must be one of {', '.join(MCP_TRANSPORTS)}")
        cfg["transport"] = transport
        if transport == "stdio":
            cmd = cfg.get("command")
            if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) and c for c in cmd):
                raise ConnectionConfigError("stdio needs a non-empty command list")
        else:
            url = str(cfg.get("url") or "")
            if not url.startswith(("http://", "https://")):
                raise ConnectionConfigError("url must start with http:// or https://")
            cfg["url"] = url
        auth = str(cfg.get("auth") or "none")
        if auth not in ("none", "oauth"):
            raise ConnectionConfigError("auth must be 'none' or 'oauth'")
        cfg["auth"] = auth
    if type_ == "api":
        _validate_api(cfg)
    for key in _SECRET_DICTS:
        d = cfg.get(key) or {}
        if not isinstance(d, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in d.items()):
            raise ConnectionConfigError(f"{key} must be a string map")
        cfg[key] = d
    for k in cfg["env"] if "env" in cfg else ():
        if not _ENV_NAME.match(k):
            raise ConnectionConfigError(f"env name {k!r} is not valid")
    return cfg


API_AUTH_TYPES = ("none", "bearer", "header", "query", "basic", "oauth2_client")


def _validate_api(cfg: dict[str, Any]) -> None:
    if not (cfg.get("spec_url") or cfg.get("spec") or cfg.get("operations")):
        raise ConnectionConfigError("api needs a spec_url, an inline spec or a list of operations")
    for key in ("spec_url", "base_url"):
        v = str(cfg.get(key) or "")
        if v and not v.startswith(("http://", "https://")):
            raise ConnectionConfigError(f"{key} must start with http:// or https://")
    if not cfg.get("base_url") and not cfg.get("spec_url") and not cfg.get("spec"):
        raise ConnectionConfigError("base_url is required when there is no spec")
    auth = cfg.get("auth") or {"type": "none"}
    if not isinstance(auth, dict) or auth.get("type", "none") not in API_AUTH_TYPES:
        raise ConnectionConfigError(f"auth.type must be one of {', '.join(API_AUTH_TYPES)}")
    if auth.get("type") == "oauth2_client" and not str(auth.get("token_url") or "").startswith(("http://", "https://")):
        raise ConnectionConfigError("oauth2_client needs auth.token_url")
    cfg["auth"] = auth
    allow = cfg.get("allow") or []
    if not isinstance(allow, list) or not all(isinstance(a, str) for a in allow):
        raise ConnectionConfigError("allow must be a list of operation ids")
    ops = cfg.get("operations")
    if ops is not None:
        try:
            from platform_core.connections.openapi_adapter import ApiConnectionError, manual_operations

            manual_operations(ops)
        except ApiConnectionError as e:
            raise ConnectionConfigError(str(e)) from e


def split_secrets(
    config: dict[str, Any], existing_secrets: dict[str, str]
) -> tuple[dict[str, Any], dict[str, str]]:
    """Move plain sensitive values out of ``config``.

    Returns (config with MASK in their place, secrets keyed ``"<dict>.<key>"``).
    ``MASK`` means "keep the stored value"; ``$REF`` placeholders stay in clear.
    """
    out = dict(config)
    secrets: dict[str, str] = {}
    for dname in _SECRET_DICTS:
        d = dict(out.get(dname) or {})
        for k, v in list(d.items()):
            path = f"{dname}.{k}"
            if not is_sensitive(k) or not v or has_ref(v):
                continue
            if v == MASK:
                if path not in existing_secrets:
                    raise ConnectionConfigError(f"{k!r}: masked placeholder with no stored value")
                secrets[path] = existing_secrets[path]
            else:
                secrets[path] = v
            d[k] = MASK
        if d:
            out[dname] = d
    return out, secrets


def merge_secrets(config: dict[str, Any], secrets: dict[str, str]) -> dict[str, Any]:
    """Inverse of :func:`split_secrets`: real values back in (worker overlay)."""
    out = dict(config)
    for dname in _SECRET_DICTS:
        d = dict(out.get(dname) or {})
        for k, v in list(d.items()):
            if v == MASK and f"{dname}.{k}" in secrets:
                d[k] = secrets[f"{dname}.{k}"]
        if d:
            out[dname] = d
    return out


def encrypt_secrets(fernet: Any, secrets: dict[str, str]) -> str:
    if not secrets:
        return ""
    return fernet.encrypt(json.dumps(secrets).encode("utf-8")).decode("utf-8")


def decrypt_secrets(fernet: Any, blob: str) -> dict[str, str]:
    if not blob:
        return {}
    return json.loads(fernet.decrypt(blob.encode("utf-8")).decode("utf-8"))


def public_view(row: dict[str, Any], access: list[str]) -> dict[str, Any]:
    """What the admin UI sees: config with secrets masked, never the blob."""
    return {
        "id": row["id"], "name": row["name"], "type": row["type"],
        "enabled": bool(row["enabled"]), "config": json.loads(row["config_json"] or "{}"),
        "has_secrets": bool(row["secrets_enc"]), "access": access,
        "updated_at": row["updated_at"],
    }


def build_overlay(rows: list[dict[str, Any]], fernet: Any) -> dict[str, dict[str, Any]]:
    """Worker overlay for the rows the user is entitled to (secrets decrypted)."""
    overlay: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            cfg = json.loads(row["config_json"] or "{}")
            secrets = decrypt_secrets(fernet, row["secrets_enc"])
        except Exception:  # noqa: BLE001 — one broken row must not drop the others
            continue
        overlay[str(row["name"])] = {"type": row["type"], **merge_secrets(cfg, secrets)}
    return overlay


def fingerprint(rows: list[dict[str, Any]]) -> str:
    return "|".join(sorted(f"{r['id']}:{r['updated_at']}" for r in rows))
