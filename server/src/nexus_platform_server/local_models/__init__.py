# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Models that run on this Mac (standalone app only): curated list, downloads and the MLX process.

The agent never talks to MLX: it calls the gateway's LLM proxy, which asks ``LocalModels`` for
the address of the process serving the model (``llm_proxy._upstream``).
"""

from .service import PROVIDER_ID, LocalModelError, LocalModels, is_managed

__all__ = ["PROVIDER_ID", "LocalModelError", "LocalModels", "is_managed"]
