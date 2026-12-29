# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Which stage failures are *blocks*: something outside the workflow has to change, after
which running the stage again is right. Anything else stays a plain failure, because the
stage may already have acted."""

from __future__ import annotations

import json
from typing import Any

from .executor import StageError

_M365 = ("m365_mail", "m365_calendar", "m365_sharepoint", "m365_teams", "m365_excel", "m365_tasks",
         "m365_people", "m365_meetings")
_GOOGLE = ("gmail", "gcalendar", "gdrive", "gsheets", "gtasks", "gpeople", "gchat")
CONNECTOR_TOOLS = {**dict.fromkeys(_M365, "m365"), **dict.fromkeys(_GOOGLE, "google")}
# gate codes of the gateway: the operation was refused before anything happened
_AUTH = {"not_connected", "write_not_granted", "scope_not_granted"}
_POLICY = {"pack_disabled", "write_disabled"}
# LLM failures that pass by themselves or when the admin fixes the provider
_LLM = {"auth", "auth_permanent", "billing", "rate_limit", "overloaded"}


def _marks(code: str, key: str) -> dict[str, Any]:
    return {"error_code": code, "block_key": key}


def connector_failure(tool: str, result: Any) -> StageError | None:
    """The connector tools report failures as ``{"ok": false, ...}`` text, not as tool errors."""
    provider = CONNECTOR_TOOLS.get(tool)
    if provider is None or not isinstance(result, str):
        return None
    try:
        data = json.loads(result)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("ok") is not False:
        return None
    code = str(data.get("code") or "connector_error")
    out: dict[str, Any] = {"error_code": code}
    if code in _AUTH:
        out["block_key"] = f"auth:{provider}"
    elif code in _POLICY:
        out["block_key"] = f"policy:{provider}"
    return StageError(f"{code}: {str(data.get('error') or 'the operation failed')[:400]}", out)


def llm_block(exc: BaseException) -> dict[str, Any] | None:
    from loom.errors import classify_api_error

    cause = exc.__cause__ if isinstance(exc, StageError) and exc.__cause__ else exc
    if not isinstance(cause, Exception):
        return None
    reason = str(classify_api_error(cause).reason)
    return _marks(f"llm_{reason}", "llm:provider") if reason in _LLM else None


def mark(exc: Exception, marks: dict[str, Any] | None) -> None:
    """Attach the block to the exception: the executor stores ``output`` on the failed stage."""
    if marks:
        exc.output = {**(getattr(exc, "output", None) or {}), **marks}  # type: ignore[attr-defined]
