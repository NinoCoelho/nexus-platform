# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Credenciais ao vivo: o gateway empurra o set entitulado por UDS.

O worker é de vida longa e o env do spawn não muda sozinho. O gateway chama
``PUT /internal/credentials`` quando o entitulado do usuário muda; aqui só
mexemos em ``os.environ`` (memory-only — nada vai a disco). ``secrets.resolve``
lê o env a cada chamada, então ``$NOME`` passa a resolver no próximo uso.
"""

from __future__ import annotations

import os
from typing import Any

from platform_core.secrets import PLATFORM_CRED_PREFIX


def apply_credentials(values: dict[str, str]) -> dict[str, int]:
    """Substitui o conjunto ``NEXUS_PLATFORM_CRED_*`` por ``values``.

    Só toca chaves com o prefixo: define/atualiza as recebidas e remove as que
    não vieram (revogação ao vivo). Qualquer outra variável fica intacta.
    """
    wanted = {k: v for k, v in values.items() if k.startswith(PLATFORM_CRED_PREFIX) and isinstance(v, str)}
    removed = 0
    for key in [k for k in os.environ if k.startswith(PLATFORM_CRED_PREFIX) and k not in wanted]:
        del os.environ[key]
        removed += 1
    for key, val in wanted.items():
        os.environ[key] = val
    return {"set": len(wanted), "removed": removed}


def register(app: Any) -> None:
    """Registra ``PUT /internal/credentials`` no app do worker (socket UDS)."""
    from fastapi import Body

    async def put_credentials(payload: dict[str, Any] = Body(...)) -> dict[str, int]:
        values = payload.get("values")
        return apply_credentials(values if isinstance(values, dict) else {})

    app.add_api_route("/internal/credentials", put_credentials, methods=["PUT"], include_in_schema=False)
