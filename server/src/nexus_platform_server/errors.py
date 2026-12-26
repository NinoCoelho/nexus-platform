# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""API errors with a stable `code` (+ `params`) for the UI to translate.

`detail` remains a short sentence in English (log and fallback); the web maps
`code` → `err.<code>` in the user's language. Never match on the text of `detail`.

An edge proxy (Cloudflare) replaces the body of an origin 502/504 with its own page, so
the user would see a bare "Error 502" without the `code`: those leave as 503.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse


class ApiProblem(HTTPException):
    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        code: str,
        params: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.code = code
        self.params = params or {}


def edge_safe(status: int) -> int:
    """Status whose JSON body survives an edge proxy (see the module docstring)."""
    return 503 if status in (502, 504) else status


async def api_problem_handler(request: Request, exc: ApiProblem) -> JSONResponse:
    internal = request.url.path.startswith("/internal/")  # worker -> gateway: no edge in between
    return JSONResponse(
        status_code=exc.status_code if internal else edge_safe(exc.status_code),
        content={"detail": exc.detail, "code": exc.code, "params": exc.params},
    )
