# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Agent tool: ``workspace_transfer`` — move files between the terminal sandbox and the vault.

The server ``terminal`` runs in a sandbox whose ``/workspace`` is a plain host
directory (``<user home>/terminal-workspace``). The vault is a different
directory the sandbox cannot see, and ``vault_write`` only takes UTF-8 text, so
a binary built in the sandbox (pptx/xlsx/pdf/zip) had no way out — the model
improvised bridges through ``http_call`` and looped waiting for files that
never appear. Both directories live on the same host as this worker, so the
transfer is a plain server-side copy.

Only meaningful for the sandbox: with a satellite connected the terminal runs
on the user's own computer, where files are already on the local disk.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

from ..agent.llm import ToolSpec

# Same ceiling as ``http_call save_to`` downloads.
MAX_TRANSFER_BYTES = 200 * 1024 * 1024

WORKSPACE_TRANSFER_TOOL = ToolSpec(
    name="workspace_transfer",
    description=(
        "Copy a file between the `terminal` sandbox (`/workspace`) and the vault.\n\n"
        "The sandboxed `terminal` cannot see the vault, and `vault_write` is text-only, "
        "so use this to deliver binaries you built in the sandbox (pptx, xlsx, pdf, zip, "
        "images) or to stage a vault file where the sandbox can read it.\n"
        "- `direction: \"to_vault\"` — copy `/workspace/<workspace_path>` to `<vault_path>`.\n"
        "- `direction: \"to_workspace\"` — copy `<vault_path>` to `/workspace/<workspace_path>`.\n"
        "Only works when `terminal` results show `executed_on.sandbox: true`. If your "
        "terminal runs on the user's computer (satellite connected) the file is already on "
        "their disk and this tool does not apply. Never build bridges with `http_call`."
    ),
    parameters={
        "type": "object",
        "properties": {
            "direction": {"type": "string", "enum": ["to_vault", "to_workspace"]},
            "workspace_path": {
                "type": "string",
                "description": "Path inside the sandbox, e.g. `/workspace/deck.pptx` or `deck.pptx`.",
            },
            "vault_path": {"type": "string", "description": "Vault-relative path, e.g. `decks/deck.pptx`."},
        },
        "required": ["direction", "workspace_path", "vault_path"],
    },
)


def workspace_root() -> Path:
    """Host directory behind the sandbox's ``/workspace`` for the current user."""
    override = os.environ.get("NEXUS_TERMINAL_WORKSPACE")
    if override:
        return Path(override)
    home = os.environ.get("NEXUS_USER_HOME") or os.path.expanduser("~")
    return Path(home) / "terminal-workspace"


def _dumps(obj: dict[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _resolve_workspace(raw: str, root: Path) -> Path:
    """``/workspace/x`` or ``x`` -> host path under ``root``; raise if it escapes."""
    text = (raw or "").strip()
    if text == "/workspace":
        text = ""
    elif text.startswith("/workspace/"):
        text = text[len("/workspace/"):]
    elif text.startswith("~/"):
        text = text[2:]
    elif text.startswith("/"):
        raise ValueError("workspace_path must be inside /workspace")
    if not text:
        raise ValueError("workspace_path is required")
    root_real = Path(os.path.realpath(root))
    resolved = Path(os.path.realpath(root_real / text))
    if resolved != root_real and root_real not in resolved.parents:
        raise ValueError("workspace_path escapes /workspace")
    return resolved


def handle_workspace_transfer(args: dict[str, Any]) -> str:
    from .. import vault

    direction = args.get("direction")
    if direction not in ("to_vault", "to_workspace"):
        return _dumps({"ok": False, "error": "`direction` must be `to_vault` or `to_workspace`"})
    vault_rel = vault.normalize_rel(str(args.get("vault_path") or ""))
    if not vault_rel:
        return _dumps({"ok": False, "error": "`vault_path` is required"})

    root = workspace_root()
    if not root.is_dir():
        return _dumps({
            "ok": False,
            "error": (
                "no sandbox workspace for this user. If your `terminal` runs on the user's "
                "computer (satellite) the file is already on their local disk; otherwise run "
                "a `terminal` command first so the sandbox workspace exists."
            ),
        })
    try:
        ws = _resolve_workspace(str(args.get("workspace_path") or ""), root)
        vt = vault.resolve_path(vault_rel)
    except (ValueError, FileNotFoundError) as exc:
        return _dumps({"ok": False, "error": str(exc)})

    if direction == "to_vault":
        try:
            vault.assert_vault_writable(vault_rel)
        except (PermissionError, ValueError) as exc:
            return _dumps({"ok": False, "error": str(exc)})

    src, dst = (ws, vt) if direction == "to_vault" else (vt, ws)
    if not src.is_file():
        where = "sandbox /workspace" if direction == "to_vault" else "vault"
        return _dumps({"ok": False, "error": f"source file not found in {where}: {src.name}"})
    size = src.stat().st_size
    if size > MAX_TRANSFER_BYTES:
        return _dumps({
            "ok": False,
            "error": f"file is {size // 1024 // 1024} MB; limit is {MAX_TRANSFER_BYTES // 1024 // 1024} MB",
        })
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    try:
        shutil.copyfile(src, tmp)
        tmp.replace(dst)
    finally:
        tmp.unlink(missing_ok=True)

    out: dict[str, Any] = {"ok": True, "direction": direction, "bytes": size}
    if direction == "to_vault":
        out["vault_path"] = vault_rel
        out["link"] = f"vault://{vault_rel}"
        out["hint"] = "When citing this file to the user, use exactly `link` as the markdown href."
    else:
        out["workspace_path"] = "/workspace/" + dst.relative_to(Path(os.path.realpath(root))).as_posix()
    return _dumps(out)
