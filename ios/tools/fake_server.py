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
        # Turnos só com tool calls (content vazio): não devem gerar balão/rodapé.
        {"seq": 2, "role": "assistant", "content": "", "tool_calls": [{"id": "t1", "name": "vault_read", "arguments": {}}]},
        {"seq": 3, "role": "assistant", "content": "", "tool_calls": [{"id": "t2", "name": "vault_read", "arguments": {}}]},
        {"seq": 4, "role": "assistant", "content": MD},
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
        {"path": "Projetos/Quadro.md", "type": "file", "size": 300},
        {"path": "Projetos/Agenda.md", "type": "file", "size": 300},
        {"path": "Projetos/Clientes.md", "type": "file", "size": 300},
        {"path": "Projetos/Painel.md", "type": "file", "size": 300},
        {"path": "Projetos", "type": "dir"},
    ]


@app.get("/api/vault/file")
async def vault_file(path: str, request: Request):
    _auth(request)
    plugin = {"Quadro.md": "kanban-plugin: basic", "Agenda.md": "calendar-plugin: basic",
              "Clientes.md": "data-table-plugin: basic", "Painel.md": "data-dashboard: true"}.get(path.rsplit("/", 1)[-1])
    if plugin:
        return {"path": path, "content": f"---\n{plugin}\n---\n", "tags": []}
    return {"path": path, "content": "# " + path.rsplit("/", 1)[-1] + "\n\n" + MD, "tags": ["financeiro"]}


@app.get("/api/vault/raw")
async def vault_raw(path: str, request: Request):
    """Binário de teste (FAKE_DOC=/caminho/arquivo) para o visualizador de documentos."""
    from fastapi.responses import Response
    _auth(request)
    doc = os.environ.get("FAKE_DOC")
    if not doc:
        raise HTTPException(404)
    return Response(open(doc, "rb").read(), media_type="application/octet-stream")


@app.get("/api/vault/search")
async def vault_search(q: str, request: Request, limit: int = 30):
    _auth(request)
    return {"results": [{"path": "Financeiro/Fechamento novembro.md", "title": "Fechamento novembro",
                         "snippet": "…a conciliação de novembro fechou sem divergências…"}]}


def _iso(days: int, hour: int = 10) -> str:
    t = time.gmtime(NOW + days * 86400)
    return time.strftime("%Y-%m-%dT", t) + f"{hour:02d}:00:00Z"


@app.get("/api/vault/kanban/boards")
async def kb_boards(request: Request):
    _auth(request)
    return {"boards": [{"path": "Projetos/Quadro.md", "title": "Lançamento v2"}]}


@app.get("/api/vault/kanban")
async def kb_board(path: str, request: Request):
    _auth(request)
    return {"path": path, "title": "Lançamento v2", "lanes": [
        {"id": "todo", "title": "A fazer", "color": "text-muted", "cards": [
            {"id": "c1", "title": "Revisar contrato Aurora", "body": "Checar cláusulas de rescisão.", "priority": "high", "labels": ["jurídico"], "due": "2026-12-20"},
            {"id": "c2", "title": "Conciliar novembro", "priority": "med", "labels": ["financeiro", "mensal"]}]},
        {"id": "doing", "title": "Em andamento", "color": "attention", "wip_limit": 2, "cards": [
            {"id": "c3", "title": "Gerar relatório de fluxo de caixa", "status": "running", "priority": "urgent", "due": "2026-12-10"}]},
        {"id": "done", "title": "Concluído", "color": "success", "cards": [
            {"id": "c4", "title": "Atualizar planilha de custos", "status": "done"}]},
    ]}


@app.get("/api/vault/calendar/list")
async def cal_list(request: Request):
    _auth(request)
    return {"calendars": [{"path": "Projetos/Agenda.md", "title": "Agenda", "timezone": "America/Sao_Paulo", "auto_trigger": False, "event_count": 4, "color": "accent"}]}


@app.get("/api/vault/calendar/events")
async def cal_events(request: Request):
    _auth(request)
    base = {"path": "Projetos/Agenda.md", "calendar_title": "Agenda", "status": "scheduled"}
    return {"events": [
        {**base, "id": "e1", "title": "Reunião com Financeiro", "start": _iso(0, 13), "end": _iso(0, 14)},
        {**base, "id": "e2", "title": "Revisão semanal", "start": _iso(0, 17), "end": _iso(0, 18), "rrule": "FREQ=WEEKLY"},
        {**base, "id": "e3", "title": "Prazo do contrato", "start": _iso(2)[:10], "all_day": True},
        {**base, "id": "e4", "title": "Fechamento do mês", "start": _iso(5, 9), "status": "done"},
    ]}


_TABLE = {"path": "Projetos/Clientes.md", "schema": {"title": "Clientes", "fields": [
    {"name": "nome", "label": "Nome", "kind": "text", "required": True},
    {"name": "status", "label": "Status", "kind": "select", "choices": ["Lead", "Ativo", "Inativo"]},
    {"name": "valor", "label": "Valor mensal", "kind": "number"},
    {"name": "ativo", "label": "Ativo", "kind": "boolean"},
    {"name": "desde", "label": "Cliente desde", "kind": "date"}], "table": {"primary_key": "nome"}},
    "views": [{"name": "Maiores", "sort": {"field": "valor", "dir": "desc"}}],
    "rows": [
        {"_id": "r1", "nome": "Aurora Ltda", "status": "Ativo", "valor": 4800, "ativo": True, "desde": "2024-03-01"},
        {"_id": "r2", "nome": "Boreal S.A.", "status": "Lead", "valor": 0, "ativo": False, "desde": "2026-11-12"},
        {"_id": "r3", "nome": "Cobalto & Cia", "status": "Ativo", "valor": 12500.5, "ativo": True, "desde": "2023-07-20"}]}


@app.get("/api/vault/datatable/databases")
async def dt_dbs(request: Request):
    _auth(request)
    return {"databases": [{"folder": "Projetos", "title": "CRM", "table_count": 1}]}


@app.get("/api/vault/datatable/list")
async def dt_list(folder: str, request: Request):
    _auth(request)
    return {"folder": folder, "count": 1, "tables": [{"path": "Projetos/Clientes.md", "title": "Clientes", "row_count": 3, "field_count": 5}]}


@app.get("/api/vault/datatable")
async def dt_get(path: str, request: Request):
    _auth(request)
    return _TABLE


@app.get("/api/vault/dashboard")
async def dash(folder: str, request: Request):
    _auth(request)
    return {"folder": folder, "title": "Painel comercial", "exists": True, "widgets": [
        {"id": "w1", "title": "Receita mensal", "viz_type": "kpi"},
        {"id": "w2", "title": "Receita por cliente", "viz_type": "bar", "viz_config": {"x_field": "cliente", "y_field": "valor"}},
        {"id": "w3", "title": "Evolução", "viz_type": "line", "viz_config": {"x_field": "mes", "y_field": "valor"}},
        {"id": "w4", "title": "Status", "viz_type": "donut", "viz_config": {"x_field": "status", "y_field": "n"}}]}


@app.post("/api/vault/dashboard/widgets/{wid}/execute")
async def dash_exec(wid: str, request: Request):
    _auth(request)
    rows = {
        "w1": ([("total", "number")], [{"total": 17300.5}]),
        "w2": ([("cliente", "text"), ("valor", "number")], [{"cliente": "Aurora", "valor": 4800}, {"cliente": "Boreal", "valor": 900}, {"cliente": "Cobalto", "valor": 12500}]),
        "w3": ([("mes", "text"), ("valor", "number")], [{"mes": m, "valor": v} for m, v in zip(["Jul", "Ago", "Set", "Out", "Nov"], [8, 11, 9, 14, 17])]),
        "w4": ([("status", "text"), ("n", "number")], [{"status": "Ativo", "n": 12}, {"status": "Lead", "n": 5}, {"status": "Inativo", "n": 2}]),
    }[wid]
    return {"widget_id": wid, "executed_at": "now", "result": {"columns": [{"name": n, "type": t} for n, t in rows[0]], "rows": rows[1], "row_count": len(rows[1])}}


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
