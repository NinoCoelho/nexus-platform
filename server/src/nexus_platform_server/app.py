"""Gateway FastAPI app — skeleton.

Fase 1 preenche: auth (argon2 + JWT curto revogável), convites/planos,
supervisor de workers, relay hub (wss), proxy LLM com injeção de chave e
metering. Os contratos estão em ../../docs — código não desvia deles sem
atualizar os documentos primeiro (regra do plano §12.2).
"""

from __future__ import annotations

from fastapi import FastAPI


def create_app() -> FastAPI:
    """Build the gateway app (factory style, como nexus.server.app)."""
    app = FastAPI(
        title="Nexus Platform Gateway",
        # Produto single-owner; nenhuma superfície de API pública documentada.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.get("/healthz")
    def healthz() -> dict[str, object]:
        return {"ok": True, "service": "gateway", "phase": "skeleton"}

    return app
