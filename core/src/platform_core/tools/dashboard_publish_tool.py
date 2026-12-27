# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""dashboard_publish_manage agent tool.

Publishable dashboards (definition in ``dashboards/<id>.yaml`` in the vault, fixed
address ``/d/<slug>``). Distinct from ``dashboard_manage`` (per-database-folder
dashboard). The service and the publisher are resolved via getters (created in the lifespan).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from ..agent.llm import ToolSpec
from ..dashboards.snapshot import build_snapshot
from ..edition import is_standalone

_ACTIONS = [
    "list", "get", "create", "save", "add_widget", "update_widget", "remove_widget",
    "set_data", "import_app_widget", "preview", "publish", "unpublish", "set_access", "regenerate_slug",
    "rename", "set_refresh", "refresh_now",
]

DASHBOARD_PUBLISH_MANAGE_TOOL = ToolSpec(
    name="dashboard_publish_manage",
    description=(
        "Dashboards publicáveis (/d/<slug>): cria, edita e publica dashboards com endereço "
        "fixo, públicos ou restritos a grupos/usuários. Gatilhos: TV, link, "
        "público/restrito, publicar. Widgets: kpi, bar, line, area, pie, donut, table, "
        "note, slides, csv, kanban, datatable, calendar, text, image. note publica um .md "
        "(config.section = título ou 'A > B' e include_children para só um trecho); slides vira "
        "slideshow de um .md (agrupa seções curtas até target_words; tabela/chart/mermaid em slide próprio; config: "
        "grouping auto|per_heading, target_words 40-400, max_level 1-6, interval auto|manual|5-300, speed 0.5-2, include_intro). A 'source' dos widgets de "
        "vault é o caminho a partir da raiz do vault (ex.: notas/vendas.md), não caminho do disco. "
        "Fluxo: create -> add_widget -> preview -> ajustar -> set_access -> publish. "
        "import_app_widget (folder, widget_id): copia um widget de um app (pasta com _data.md) para o dashboard; o app não muda. "
        "Atualize métricas com set_data (não edite YAML à mão). "
        "Ações: list | get | create | save | add_widget | update_widget | remove_widget | "
        "set_data | import_app_widget | preview | publish | unpublish | set_access | regenerate_slug | rename "
        "(id, title: muda só o título; o endereço /d/<slug> não muda) | "
        "set_refresh (id, refresh: off|30s|1m|5m|15m|1h; atualização automática do dashboard, padrão off = só quando o vault muda; "
        "por widget use config.refresh = inherit|off|valor) | refresh_now (id: recalcula e publica agora; 1 a cada 5 s). "
        "SEGURANÇA: o agente NÃO pode tornar um dashboard público (set_access/save -> public) nem "
        "adicionar/alterar 'source' ou importar widget de app em dashboard já público; essas ações "
        "falham e exigem que o usuário faça pela tela Publicar. Restricted (com login), título, "
        "posição/tamanho e set_data continuam permitidos. "
        "Leia a skill 'dashboard-builder' antes."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": _ACTIONS},
            "id": {"type": "string", "description": "Id do dashboard (nome do arquivo)."},
            "title": {"type": "string", "description": "Título (create/rename)."},
            "yaml": {"type": "string", "description": "YAML completo (save). O slug armazenado é preservado."},
            "widget": {
                "type": "object",
                "description": "Widget (add_widget): {type, title?, source, config, x, y, w, h, id?}.",
            },
            "widget_id": {"type": "string", "description": "Id do widget (update_widget/remove_widget/set_data/import_app_widget: id no app)."},
            "folder": {"type": "string", "description": "Pasta do app no vault (import_app_widget)."},
            "patch": {
                "type": "object",
                "description": "Campos a alterar (update_widget): type, title, source, config, x, y, w, h.",
            },
            "data": {"description": "Dados estáticos do widget (set_data): valor, lista, texto..."},
            "refresh": {
                "type": "string",
                "enum": ["off", "30s", "1m", "5m", "15m", "1h"],
                "description": "set_refresh: intervalo de atualização automática do dashboard.",
            },
            "access": {
                "type": "object",
                "description": "set_access: {mode: private|public|restricted, groups: [], users: []}.",
            },
            "confirm": {
                "type": "boolean",
                "description": (
                    "regenerate_slug: exige true. ATENÇÃO: invalida o endereço antigo "
                    "(links, TVs e favoritos deixam de funcionar)."
                ),
            },
        },
        "required": ["action"],
    },
)


def _url(slug: str) -> str:
    return f"/d/{slug}"


async def _view(svc: Any, did: str) -> dict[str, Any]:
    d = svc.get(did)
    snap = await asyncio.to_thread(build_snapshot, d)
    return {
        "id": d.id, "title": d.title, "slug": d.slug, "url": _url(d.slug),
        "access": d.access.to_dict(), "updated_at": snap["updated_at"],
        "widgets": snap["widgets"],
    }


def _summary(d: Any) -> dict[str, Any]:
    return {"id": d.id, "slug": d.slug, "url": _url(d.slug), "updated_at": d.updated_at,
            "access": d.access.mode, "widgets": len(d.widgets)}


async def handle_dashboard_publish_manage_tool(
    args: dict[str, Any],
    service_getter: Callable[[], Any] | None,
    publisher_getter: Callable[[], Any] | None = None,
) -> str:
    svc = service_getter() if service_getter else None
    if svc is None:
        return json.dumps({"ok": False, "error": "dashboard_publish_manage unavailable: service not initialised"})
    if not svc.allowed():
        return json.dumps({"ok": False, "error": "dashboards are not enabled for your group (can_dashboards)"})
    action = args.get("action")
    did = args.get("id") or ""
    wid = args.get("widget_id") or ""
    try:
        if action == "list":
            return json.dumps({"ok": True, "dashboards": [
                {**i, "url": _url(i["slug"])} if i.get("slug") else i for i in svc.list()]})
        if action in ("get", "preview"):
            return json.dumps({"ok": True, **await _view(svc, did)}, default=str)
        if action == "create":
            d = svc.create(args.get("title") or "", did or None)
            return json.dumps({"ok": True, **_summary(d)})
        if action == "save":
            return json.dumps({"ok": True, **_summary(svc.save(did, args.get("yaml") or "", "agent"))})
        if action == "add_widget":
            d = svc.add_widget(did, args.get("widget") or {}, "agent")
            return json.dumps({"ok": True, **_summary(d), "widget_id": d.widgets[-1].id})
        if action == "update_widget":
            return json.dumps({"ok": True, **_summary(svc.update_widget(did, wid, args.get("patch") or {}, "agent"))})
        if action == "remove_widget":
            return json.dumps({"ok": True, **_summary(svc.remove_widget(did, wid))})
        if action == "import_app_widget":
            d = svc.import_app_widget(did, args.get("folder") or "", wid, None, "agent")
            return json.dumps({"ok": True, **_summary(d), "widget_id": d.widgets[-1].id})
        if action == "set_data":
            return json.dumps({"ok": True, **_summary(svc.set_data(did, wid, args.get("data")))})
        if action == "rename":
            return json.dumps({"ok": True, **_summary(svc.rename(did, args.get("title") or ""))})
        if action == "set_refresh":
            d = svc.set_refresh(did, args.get("refresh"))
            return json.dumps({"ok": True, **_summary(d), "refresh": d.refresh})
        if action == "set_access":
            return json.dumps({"ok": True, **_summary(svc.set_access(did, args.get("access") or {}, "agent"))})
        if action == "regenerate_slug":
            if args.get("confirm") is not True:
                return json.dumps({"ok": False, "error": (
                    "regenerate_slug invalida o endereço atual e exige confirm=true; "
                    "peça confirmação explícita ao usuário antes.")})
            old = svc.get(did).slug
            d = svc.regenerate_slug(did)
            return json.dumps({"ok": True, **_summary(d), "old_url": _url(old)})
        if action == "refresh_now":
            pub = publisher_getter() if publisher_getter else None
            if pub is None:
                return json.dumps({"ok": False, "error": "publisher not initialised"})
            res = await pub.refresh_now(did)
            return json.dumps({"ok": True, "id": did, "pushed": res["pushed"],
                               "updated_at": res["snapshot"]["updated_at"]})
        if action == "publish" and is_standalone():
            return json.dumps({
                "ok": False,
                "error": "not_in_standalone: this is the single-user Mac app, there is nobody to publish to. "
                "The dashboard is saved; the user opens it on the Dashboards screen.",
            })
        if action in ("publish", "unpublish"):
            pub = publisher_getter() if publisher_getter else None
            if pub is None:
                return json.dumps({"ok": False, "error": "publisher not initialised"})
            if action == "publish":
                snap = await pub.publish(did)
                return json.dumps({"ok": True, "id": did, "url": _url(snap["slug"]),
                                   "updated_at": snap["updated_at"]})
            d = await pub.unpublish(did)
            return json.dumps({"ok": True, **_summary(d)})
        return json.dumps({"ok": False, "error": f"unknown action: {action!r}"})
    except Exception as exc:  # noqa: BLE001 — surface validation errors to the agent
        errors = getattr(exc, "errors", None)
        msg = f"not found: {exc}" if isinstance(exc, (FileNotFoundError, KeyError)) else str(exc)
        return json.dumps({"ok": False, "error": msg, **({"errors": errors} if errors else {})})
