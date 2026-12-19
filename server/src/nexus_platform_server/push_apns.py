# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Adaptador de envio de push (APNs) — interface + implementação DESLIGADA.

O gateway só guarda tokens (routes_devices.py). Enviar de verdade exige
chave .p8 / team id / key id da conta Apple do operador; nada disso existe
no repositório. `NullPushSender` é o padrão: `enabled == False`, `send`
não faz nada. Um adaptador real (HTTP/2 para api.push.apple.com com JWT ES256)
implementa `PushSender` e é plugado em `app.state.platform.push_sender`.
"""

from __future__ import annotations

from typing import Any, Protocol


class PushSender(Protocol):
    enabled: bool

    async def send(self, tokens: list[dict[str, Any]], *, title: str, body: str,
                   data: dict[str, Any] | None = None) -> int:
        """Entrega a notificação; devolve quantos destinos aceitaram."""
        ...


class NullPushSender:
    """Padrão: não envia nada (sem certificados/chaves APNs)."""

    enabled = False

    async def send(self, tokens: list[dict[str, Any]], *, title: str, body: str,
                   data: dict[str, Any] | None = None) -> int:
        return 0
