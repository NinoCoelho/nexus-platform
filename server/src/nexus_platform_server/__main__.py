# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""python -m nexus_platform_server — gateway na 18900 (loopback)."""

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "nexus_platform_server.app:create_app",
        factory=True,
        host="127.0.0.1",
        port=18900,
        # SSE aberto (eventos globais, chat) segura "Waiting for connections to
        # close" para sempre; o worker já limita isso (orphans.py) — o gateway também.
        timeout_graceful_shutdown=5,
    )
