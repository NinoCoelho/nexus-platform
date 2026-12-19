# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""/api/sessions/overview — visão agregada das sessões de chat dos workers.

As sessões de CHAT vivem no worker de cada usuário (core nexus, DB sob o
home do usuário); a tabela auth_sessions do gateway é outra coisa. Este
endpoint colhe a listagem do worker de cada usuário alvo e funde com o
usage do control plane (usage_events, GROUP BY session_id — PlatformStore.
session_usage), que é quem sabe tokens/custo/calls por sessão.

Alvos e regra de spawn (nº do plano: nunca spawnar em massa):
- usuário comum: só o worker dele (ensure ok — já roda em uso normal);
- admin (role "master"): o próprio + os workers JÁ RODANDO de outros
  (descobertos via supervisor.status(), que não spawna; o ensure num
  handle vivo é no-op). Worker PARADO de terceiro não é spawnado: suas
  sessões não aparecem nesta listagem — o usage do control plane segue
  contando normalmente (quota/relatórios), só a linha de sessão some.
Falha de um worker (timeout/off) não derruba o endpoint: coleta com
asyncio.gather(return_exceptions=True) e segue com o resto.

Campos que o core NÃO entrega na listagem GET /sessions (routes/sessions.py)
e o contrato do front exige — valor preenchido com o mínimo honesto:
- last_message_preview: vem do core (GET /sessions) ⇒ "" se o core não mandar;
- running: a listagem não tem flag de turno (sondar /turn/active por sessão
  não é fonte barata) ⇒ False sempre;
- bot_name: não vem da listagem, mas GET /bots do worker dá de verdade —
  resolvido best-effort (falha ⇒ None; o front mostra "—" e o filtro por
  bot_id segue funcionando).

Timestamps: o core devolve unix-seconds (int); o contrato pede string —
convertidos para ISO UTC.
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import logging
from typing import Any

import httpx
from fastapi import APIRouter, Request

from .auth import Principal
from .errors import ApiProblem

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

# Consulta de relance — timeout curto (busy_with_turn usa 5s no mesmo padrão)
_WORKER_TIMEOUT = httpx.Timeout(10.0)

_LIMIT_DEFAULT = 200
_LIMIT_MAX = 500


def _principal(request: Request) -> Principal:
    principal = request.app.state.platform.auth.principal_from_bearer(request)
    if principal is None:
        raise ApiProblem(401, "unauthorized", code="unauthorized")
    return principal


def _is_master(principal: Principal) -> bool:
    return principal.role == "master"


def _iso_ts(value: Any) -> str:
    """Unix-seconds (int/float do core) → ISO UTC; já-ISO passa; lixo → ''."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, (int, float)):
        return _dt.datetime.fromtimestamp(value, tz=_dt.UTC).isoformat()
    return str(value)


async def _worker_sessions(handle: Any, limit: int) -> list[dict[str, Any]]:
    """Listagem do worker: ativas + arquivadas (a listagem do core filtra
    archived=False por default — sem as duas chamadas o front perderia o
    filtro "arquivadas"). Listas são disjuntas pela flag; dedupe defensivo
    preserva a ordem relativa (updated_at desc de cada lista)."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for params in ({"limit": limit}, {"limit": limit, "archived": "true"}):
        try:
            resp = await handle.client.get("/sessions", params=params, timeout=_WORKER_TIMEOUT)
        except Exception as exc:
            raise RuntimeError(f"worker unreachable: {exc}") from exc
        if resp.status_code != 200:
            raise RuntimeError(f"worker /sessions returned {resp.status_code}")
        batch = resp.json()
        if isinstance(batch, dict):  # tolerante a envelope {"sessions": [...]}
            batch = batch.get("sessions", [])
        for row in batch or []:
            if not isinstance(row, dict):
                continue
            sid = str(row.get("id") or "")
            if not sid or sid in seen:
                continue
            seen.add(sid)
            rows.append(row)
    return rows


async def _bot_names(handle: Any) -> dict[str, str]:
    """Mapa bot_id → nome (GET /bots do worker). Best-effort: falha ⇒ {}
    (bot_name fica None e o front segue com bot_id)."""
    try:
        resp = await handle.client.get("/bots", timeout=_WORKER_TIMEOUT)
        if resp.status_code != 200:
            return {}
        bots = resp.json()
        if isinstance(bots, dict):
            bots = bots.get("bots", [])
        return {
            str(b.get("id")): str(b.get("name") or "")
            for b in bots or []
            if isinstance(b, dict) and b.get("id")
        }
    except Exception:
        return {}


async def _collect_user(supervisor: Any, user_id: str, limit: int) -> list[dict[str, Any]]:
    """Linhas cruas de um usuário (ensure + 3 chamadas ao worker). Levanta se
    o worker não subir ou não responder — quem chama isola por usuário."""
    handle = await supervisor.ensure(user_id)
    sessions = await _worker_sessions(handle, limit)
    bots = await _bot_names(handle)
    out: list[dict[str, Any]] = []
    for s in sessions:
        bot_id = s.get("project_id")
        out.append(
            {
                "session_id": str(s.get("id") or ""),
                "bot_id": str(bot_id) if bot_id else None,
                "bot_name": bots.get(str(bot_id)) if bot_id else None,
                "title": str(s.get("title") or ""),
                # preview vem da listagem do core (último texto do usuário);
                # flag de turno segue fora (ver docstring do módulo)
                "last_message_preview": str(s.get("last_message_preview") or ""),
                "created_at": _iso_ts(s.get("created_at")),
                "last_activity": _iso_ts(s.get("updated_at")),
                "archived": bool(s.get("archived")),
                "running": False,
            }
        )
    return out


@router.get("/sessions/overview")
async def sessions_overview(request: Request, limit: int = _LIMIT_DEFAULT) -> dict[str, Any]:
    """Contrato pinado com o front (web/src/apiSessions.ts) — não desviar sem
    atualizar os dois lados: {"sessions": [...]} ordenado por last_activity
    desc; admin vê de todos, não-admin vê os próprios."""
    principal = _principal(request)
    limit = max(1, min(_LIMIT_MAX, int(limit)))
    platform = request.app.state.platform
    store = platform.store
    supervisor = platform.supervisor

    # alvos: o próprio sempre; admin acrescenta os workers já rodando
    targets = [principal.user_id]
    if _is_master(principal):
        for row in supervisor.status():
            uid = str(row.get("user_id") or "")
            if uid and uid not in targets:
                targets.append(uid)

    usage = store.session_usage(user_id=None if _is_master(principal) else principal.user_id)
    emails = {str(u["id"]): str(u["email"]) for u in store.list_users()}

    # um worker off/timeout tira só o próprio usuário da listagem
    results = await asyncio.gather(
        *(_collect_user(supervisor, uid, limit) for uid in targets),
        return_exceptions=True,
    )
    merged: list[dict[str, Any]] = []
    for uid, result in zip(targets, results):
        if isinstance(result, BaseException):
            log.warning("sessions/overview: worker de %s indisponível: %s", uid, result)
            continue
        for row in result:
            row["user_id"] = uid
            row["email"] = emails.get(uid, "")
            agg = usage.get(row["session_id"])
            row["tokens"] = int(agg["tokens"]) if agg else 0
            row["cost_usd"] = float(agg["cost_usd"]) if agg else 0.0
            row["calls"] = int(agg["calls"]) if agg else 0
            merged.append(row)

    # ISO UTC ordena lexicograficamente — sort direto, sem parse
    merged.sort(key=lambda r: r["last_activity"], reverse=True)
    return {"sessions": merged[:limit]}
