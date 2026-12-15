"""Servidor FALSO do gateway, só para desenvolver/fotografar o app iOS.

Fala o mesmo contrato que o app usa (/auth/login, /api/*, SSE com `: ping`),
com dados fixos. Credenciais vêm de variáveis de ambiente (nunca no código):

    FAKE_EMAIL=... FAKE_PASSWORD=... python ios/tools/fake_server.py --port 18951

Não toca em dados reais e não sobe worker nenhum.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
TOKEN = "fake-token-1"
STATE: dict = {"pending": True, "push": [], "sessions": {}}
NOW = time.time()

BOTS = [
    {"id": "main", "kind": "coordinator", "name": "Coordenador", "handle": "main",
     "description": "Distribui o trabalho entre os bots e responde direto quando é simples.",
     "session_id": "s-main", "session_count": 3, "persona": "Direto, cuidadoso, escreve em português."},
    {"id": "fin", "kind": "bot", "name": "Financeiro", "handle": "fin",
     "description": "Conciliação, fluxo de caixa e relatórios mensais.", "session_id": "s-fin", "session_count": 5},
    {"id": "juridico", "kind": "bot", "name": "Jurídico", "handle": "juridico",
     "description": "Contratos, prazos e pareceres.", "session_id": "s-jur", "session_count": 1},
]

MD = """## Resumo do mês

A conciliação de **novembro** fechou sem divergências relevantes. Três pontos merecem atenção:

1. O boleto da *Gráfica Aurora* venceu dia 28 e ainda consta em aberto.
2. A receita recorrente cresceu 4,2% sobre outubro.
3. Há uma nota em [Fechamento de novembro](vault://Financeiro/Fechamento novembro.md) com o detalhamento.

> Regra do caixa: nada acima de R$ 5.000 sai sem confirmação.

Se quiser, preparo o relatório para a diretoria."""

MESSAGES = {
    "s-main": [
        {"seq": 1, "role": "user", "content": "Como está o fechamento de novembro?"},
        {"seq": 2, "role": "assistant", "content": MD},
    ],
    "s-fin": [
        {"seq": 1, "role": "user", "content": "Concilie as contas de novembro."},
        {"seq": 2, "role": "assistant", "content": MD},
    ],
}


def _auth(request: Request) -> None:
    if request.headers.get("authorization") != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail="unauthorized")


@app.post("/auth/login")
async def login(request: Request):
    body = await request.json()
    if body.get("email") != os.environ["FAKE_EMAIL"] or body.get("password") != os.environ["FAKE_PASSWORD"]:
        raise HTTPException(status_code=401, detail="invalid credentials")
    return {"token": TOKEN, "session_id": "x", "expires_at": "2099-01-01T00:00:00+00:00",
            "user": {"id": "u1", "email": body["email"], "role": "user"}}


@app.post("/auth/logout")
async def logout():
    return {"ok": "true"}


@app.get("/api/status")
async def status(request: Request):
    _auth(request)
    return {"ok": True, "version": "platform", "machine_name": "gateway",
            "features": {"browser": False, "browser_remote_control": False}}


@app.get("/api/bots")
async def bots(request: Request):
    _auth(request)
    return BOTS


@app.get("/api/sessions")
async def sessions(request: Request):
    _auth(request)
    return [
        {"id": "s-main", "title": "Fechamento de novembro", "created_at": NOW - 7200, "updated_at": NOW - 600,
         "message_count": 2, "project_id": "main"},
        {"id": "s-fin", "title": "Conciliação bancária", "created_at": NOW - 86400, "updated_at": NOW - 3600,
         "message_count": 2, "project_id": "fin"},
    ]


@app.get("/api/sessions/{sid}")
async def session(sid: str, request: Request):
    _auth(request)
    return {"id": sid, "title": "Fechamento de novembro", "messages": MESSAGES.get(sid, [])}


@app.get("/api/sessions/{sid}/usage")
async def usage(sid: str, request: Request):
    _auth(request)
    return {"estimated_context_tokens": 46200, "context_window_tokens": 128000, "context_pct": 36.1,
            "context_zone": "green"}


@app.get("/api/chat/{sid}/turn/active")
async def active(sid: str, request: Request):
    _auth(request)
    return {"running": False}


@app.get("/api/chat/{sid}/pending")
async def pending(sid: str, request: Request):
    _auth(request)
    if STATE["pending"] and os.environ.get("FAKE_HITL") == "1":
        return {"pending": {"request_id": "r1", "kind": "confirm",
                            "prompt": "Enviar o e-mail de cobrança para a Gráfica Aurora?"}}
    return {"pending": None}


@app.post("/api/chat/{sid}/respond")
async def respond(sid: str, request: Request):
    _auth(request)
    STATE["pending"] = False
    return {"ok": True}


@app.get("/api/chat/{sid}/events")
async def events(sid: str, request: Request):
    _auth(request)

    async def gen():
        while True:
            yield ": ping\n\n"
            await asyncio.sleep(15)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/chat/stream")
async def chat_stream(request: Request):
    _auth(request)

    async def gen():
        yield ": ping\n\n"
        yield "event: thinking\ndata: \"Vou consultar o cofre.\"\n\n"
        yield ": ping\n\n"
        yield "event: tool\ndata: {\"name\": \"vault_read\", \"result_preview\": \"Fechamento novembro.md\"}\n\n"
        yield "data: KEEPALIVE\n\n"
        yield "event: delta\ndata: {not json at all\n\n"  # frame inválido: não derruba o turno
        for word in ["Claro. ", "O fechamento ", "está **em dia**. ", "Veja ", "[a nota](vault://Financeiro/Fechamento novembro.md)."]:
            yield f"event: delta\ndata: {json.dumps(word)}\n\n"
            await asyncio.sleep(0.05)
        yield "event: context\ndata: {\"estimated_context_tokens\": 52000, \"context_window_tokens\": 128000, \"pct\": 40.6}\n\n"
        yield "event: done\ndata: {\"session_id\": \"s-main\", \"reply\": \"Claro. O fechamento está **em dia**.\"}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/vault/tree")
async def tree(request: Request):
    _auth(request)
    return [
        {"path": "Financeiro", "type": "dir"},
        {"path": "Financeiro/Fechamento novembro.md", "type": "file", "size": 900},
        {"path": "Jurídico", "type": "dir"},
        {"path": "Jurídico/Contrato Aurora.md", "type": "file", "size": 1200},
        {"path": "Inbox.md", "type": "file", "size": 120},
    ]


@app.get("/api/vault/file")
async def vault_file(path: str, request: Request):
    _auth(request)
    return {"path": path, "content": "# " + path.rsplit("/", 1)[-1] + "\n\n" + MD, "tags": ["financeiro"]}


@app.get("/api/vault/search")
async def vault_search(q: str, request: Request, limit: int = 30):
    _auth(request)
    return {"results": [{"path": "Financeiro/Fechamento novembro.md", "title": "Fechamento novembro",
                         "snippet": "…a conciliação de novembro fechou sem divergências…"}]}


@app.post("/api/devices/push")
async def push(request: Request):
    _auth(request)
    STATE["push"].append(await request.json())
    return {"ok": True, "deliverable": False}


@app.delete("/api/devices/push")
async def push_del(request: Request):
    _auth(request)
    return {"ok": True, "removed": 1}


@app.get("/__debug/push")
async def debug_push():
    return JSONResponse({"count": len(STATE["push"])})


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=18951)
    args = ap.parse_args()
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")
