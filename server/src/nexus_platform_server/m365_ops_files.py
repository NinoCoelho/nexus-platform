# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Microsoft 365 file operations: organise SharePoint/OneDrive files, share links,
SharePoint Lists and Excel workbooks. Registered into ``m365_ops.READ_OPS`` / ``WRITE_OPS``.

Rules: ids are always ``quote``d (via ``_id``); deleting only moves to the recycle bin; nothing
overwrites or conflicts silently (``conflictBehavior=fail``); share links default to the
organization scope; Excel formulas are refused; Graph error bodies are never forwarded.
The human approves every write in the worker before the gateway is called.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from .graph import GraphClient, GraphError
from .m365_ops import (  # noqa: I001
    _BAD_NAME, OpError, _check, _drive_path, _get, _id, _item, _limit,
)

MAX_LARGE_UPLOAD_BYTES = 25 * 1_048_576
CHUNK = 320 * 1024 * 10  # Graph wants multiples of 320 KiB
MAX_CELLS = 2000
_ADDR_RE = re.compile(r"^\$?[A-Za-z]{1,3}\$?[0-9]{1,7}(:\$?[A-Za-z]{1,3}\$?[0-9]{1,7})?$")
_TABLE_RE = re.compile(r"^[A-Za-z0-9_. ]{1,100}$")
_FIELD_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def _file_name(value: Any, field: str = "name") -> str:
    name = str(value or "").strip()
    if not name or name in (".", "..") or _BAD_NAME.search(name) or len(name) > 200:
        raise OpError(f"{field} must be a plain name (no / \\ : * ? \" < > |)")
    return name


async def _call(graph: GraphClient, method: str, url: str, body: Any = None, *, conflict: str = "") -> Any:
    resp = await graph.request(method, url, json=body)  # writes are never retried blindly
    if resp.status_code == 409 and conflict:
        raise OpError(conflict, 409)
    _check(resp.status_code)
    try:
        return resp.json() if resp.content else {}
    except ValueError:
        return {}


# --- reads ------------------------------------------------------------------------


async def sp_item(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    m = await _get(graph, f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}"
                          "?$select=id,name,size,webUrl,folder,file,parentReference,lastModifiedDateTime")
    ref = m.get("parentReference") or {}
    return {"item": {**_item(m), "parent_id": ref.get("id"), "path": ref.get("path")}}


async def sp_permissions(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}/permissions")
    out = []
    for p in data.get("value", [])[:100]:
        who = ((p.get("grantedToV2") or {}).get("user") or (p.get("grantedTo") or {}).get("user") or {})
        link = p.get("link") or {}
        out.append({
            "id": p.get("id"), "roles": p.get("roles"),
            "user": who.get("displayName") or who.get("email"),
            "link_scope": link.get("scope"), "link_type": link.get("type"),
        })
    return {"permissions": out}


async def sp_versions(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}/versions")
    return {"versions": [{
        "id": v.get("id"), "modified": v.get("lastModifiedDateTime"), "size": v.get("size"),
        "by": ((v.get("lastModifiedBy") or {}).get("user") or {}).get("displayName"),
    } for v in data.get("value", [])[:50]]}


# --- file organisation (writes) ----------------------------------------------------


async def sp_mkdir(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    parent = f"/items/{_id(a['parent_id'], 'parent_id')}" if a.get("parent_id") else "/root"
    body = {"name": _file_name(a.get("name")), "folder": {}, "@microsoft.graph.conflictBehavior": "fail"}
    r = await _call(graph, "POST", f"{_drive_path(a)}{parent}/children", body, conflict="a folder or file with that name already exists")
    return {"item_id": r.get("id"), "link": r.get("webUrl")}


async def sp_rename(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    body = {"name": _file_name(a.get("name")), "@microsoft.graph.conflictBehavior": "fail"}
    r = await _call(graph, "PATCH", f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}", body,
                    conflict="an item with that name already exists there")
    return {"item_id": r.get("id"), "name": r.get("name"), "link": r.get("webUrl")}


async def sp_move(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {"parentReference": {"id": _id(a.get("parent_id"), "parent_id")},
                            "@microsoft.graph.conflictBehavior": "fail"}
    if a.get("name"):
        body["name"] = _file_name(a["name"])
    r = await _call(graph, "PATCH", f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}", body,
                    conflict="an item with that name already exists in the destination")
    return {"item_id": r.get("id"), "link": r.get("webUrl")}


async def sp_copy(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {"parentReference": {"id": _id(a.get("parent_id"), "parent_id")}}
    if a.get("name"):
        body["name"] = _file_name(a["name"])
    await _call(graph, "POST",
                f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}/copy?@microsoft.graph.conflictBehavior=fail",
                body, conflict="an item with that name already exists in the destination")
    return {"accepted": True, "note": "copy runs in the background; list the destination in a moment"}


async def sp_delete(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    await _call(graph, "DELETE", f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}")
    return {"deleted": True, "note": "moved to the recycle bin (restorable by the user)"}


async def sp_share_link(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    kind = str(a.get("type") or "view").lower()
    scope = str(a.get("scope") or "organization").lower()
    if kind not in ("view", "edit") or scope not in ("organization", "anonymous"):
        raise OpError("type must be view|edit and scope organization|anonymous")
    r = await _call(graph, "POST", f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}/createLink",
                    {"type": kind, "scope": scope})
    link = r.get("link") or {}
    return {"link": link.get("webUrl"), "type": link.get("type"), "scope": link.get("scope")}


async def upload_session(graph: GraphClient, drive: str, parent: str, name: str, content: bytes,
                         behavior: str) -> dict[str, Any]:
    """Files above the 4 MB simple-upload limit (≤ 25 MB), in 3.2 MB chunks."""
    resp = await graph.request(
        "POST", f"{drive}{parent}:/{quote(name, safe='')}:/createUploadSession",
        json={"item": {"@microsoft.graph.conflictBehavior": behavior}},
    )
    if resp.status_code == 409:
        raise OpError("a file with that name already exists (set overwrite to replace it)", 409)
    _check(resp.status_code)
    url = str((resp.json() or {}).get("uploadUrl") or "")
    try:
        item = await graph.upload_chunks(url, content, CHUNK)
    except GraphError as exc:
        raise OpError("upload failed", 502) from exc
    return {"item_id": item.get("id"), "link": item.get("webUrl"), "size": len(content)}


# --- SharePoint lists (pack "lists") ------------------------------------------------


def _fields(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or not value or len(value) > 50:
        raise OpError("fields must be an object with 1..50 columns")
    out: dict[str, Any] = {}
    for k, v in value.items():
        if not _FIELD_RE.match(str(k)):
            raise OpError(f"invalid column name: {str(k)[:40]}")
        if isinstance(v, (dict, list)):
            raise OpError(f"column {k}: only text, number, boolean or null values")
        out[str(k)] = v[:5000] if isinstance(v, str) else v
    return out


def _list_path(a: dict[str, Any]) -> str:
    return f"/sites/{_id(a.get('site_id'), 'site_id')}/lists/{_id(a.get('list_id'), 'list_id')}"


def _row(it: dict[str, Any]) -> dict[str, Any]:
    fields = {k: v for k, v in (it.get("fields") or {}).items() if not k.startswith(("@", "_", "odata"))}
    return {"item_id": it.get("id"), "fields": fields, "modified": it.get("lastModifiedDateTime"),
            "link": it.get("webUrl")}


async def lists_list(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, f"/sites/{_id(a.get('site_id'), 'site_id')}/lists?$select=id,displayName,webUrl,list&$top=100")
    return {"lists": [{"list_id": x.get("id"), "name": x.get("displayName"), "link": x.get("webUrl")}
                      for x in data.get("value", []) if not (x.get("list") or {}).get("hidden")]}


async def list_items(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    q = f"$expand=fields&$top={_limit(a.get('limit'), 25, 100)}"
    headers = None
    if a.get("filter"):  # e.g. fields/Status eq 'Open'
        q += "&$filter=" + quote(str(a["filter"])[:300], safe="")
        headers = {"Prefer": "HonorNonIndexedQueriesWarningMayFailRandomly"}
    data = await _get(graph, f"{_list_path(a)}/items?{q}", headers)
    return {"items": [_row(i) for i in data.get("value", [])]}


async def list_item_get(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    return {"item": _row(await _get(graph, f"{_list_path(a)}/items/{_id(a.get('item_id'), 'item_id')}?$expand=fields"))}


async def list_item_create(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    r = await _call(graph, "POST", f"{_list_path(a)}/items", {"fields": _fields(a.get("fields"))})
    return {"item_id": r.get("id"), "link": r.get("webUrl")}


async def list_item_update(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    fields = _fields(a.get("fields"))
    await _call(graph, "PATCH", f"{_list_path(a)}/items/{_id(a.get('item_id'), 'item_id')}/fields", fields)
    return {"item_id": a.get("item_id"), "updated": sorted(fields)}


# --- Excel -------------------------------------------------------------------------


def _wb(a: dict[str, Any]) -> str:
    return f"{_drive_path(a)}/items/{_id(a.get('item_id'), 'item_id')}/workbook"


def _address(a: dict[str, Any]) -> str:
    rng = str(a.get("range") or "").strip()
    if not _ADDR_RE.match(rng):
        raise OpError("range must look like A1 or A1:C10")
    return rng.replace("$", "")


def _values(value: Any) -> list[list[Any]]:
    if not isinstance(value, list) or not value or not all(isinstance(r, list) and r for r in value):
        raise OpError("values must be a non-empty 2-D array (rows of cells)")
    if sum(len(r) for r in value) > MAX_CELLS:
        raise OpError(f"at most {MAX_CELLS} cells per call")
    out: list[list[Any]] = []
    for row in value:
        cells = []
        for c in row:
            if isinstance(c, (dict, list)):
                raise OpError("cells must be text, number, boolean or null")
            if isinstance(c, str) and c.lstrip().startswith("="):
                raise OpError("formulas are not supported; write the value")
            cells.append(c[:5000] if isinstance(c, str) else c)
        out.append(cells)
    return out


async def xl_sheets(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    data = await _get(graph, f"{_wb(a)}/worksheets?$select=id,name,position")
    return {"sheets": [{"name": s.get("name"), "position": s.get("position")} for s in data.get("value", [])]}


async def xl_range_read(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    addr, sheet = _address(a), _id(a.get("sheet"), "sheet")
    data = await _get(graph, f"{_wb(a)}/worksheets/{sheet}/range(address='{addr}')?$select=address,values")
    vals = data.get("values") or []
    if sum(len(r) for r in vals) > MAX_CELLS:
        raise OpError(f"range too large (max {MAX_CELLS} cells)", 413)
    return {"range": data.get("address"), "values": vals}


async def xl_range_write(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    addr, sheet, vals = _address(a), _id(a.get("sheet"), "sheet"), _values(a.get("values"))
    await _call(graph, "PATCH", f"{_wb(a)}/worksheets/{sheet}/range(address='{addr}')", {"values": vals})
    return {"written": sum(len(r) for r in vals), "range": addr}


async def xl_table_add(graph: GraphClient, a: dict[str, Any]) -> dict[str, Any]:
    table = str(a.get("table") or "").strip()
    if not _TABLE_RE.match(table):
        raise OpError("table is required (the Excel table name)")
    vals = _values(a.get("values"))
    await _call(graph, "POST", f"{_wb(a)}/tables/{quote(table, safe='')}/rows/add", {"values": vals})
    return {"rows_added": len(vals)}


READ_OPS = {
    "sp_item": sp_item, "sp_permissions": sp_permissions, "sp_versions": sp_versions,
    "lists_list": lists_list, "list_items": list_items, "list_item_get": list_item_get,
    "xl_sheets": xl_sheets, "xl_range_read": xl_range_read,
}
WRITE_OPS = {
    "sp_mkdir": sp_mkdir, "sp_rename": sp_rename, "sp_move": sp_move, "sp_copy": sp_copy,
    "sp_delete": sp_delete, "sp_share_link": sp_share_link,
    "list_item_create": list_item_create, "list_item_update": list_item_update,
    "xl_range_write": xl_range_write, "xl_table_add": xl_table_add,
}
WRITE_SCOPES = {
    **{op: "Files.ReadWrite.All" for op in (
        "sp_mkdir", "sp_rename", "sp_move", "sp_copy", "sp_delete", "sp_share_link",
        "xl_range_write", "xl_table_add")},
    "list_item_create": "Sites.ReadWrite.All", "list_item_update": "Sites.ReadWrite.All",
}
OP_PACKS = {op: "lists" for op in (
    "lists_list", "list_items", "list_item_get", "list_item_create", "list_item_update")}
