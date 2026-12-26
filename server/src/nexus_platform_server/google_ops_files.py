# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Drive and Sheets operations as one connected Google account (see ``google_ops``)."""

from __future__ import annotations

import json
import mimetypes
import uuid
from typing import Any
from urllib.parse import quote

from .enterprise_config import _G
from .google_client import GoogleClient, GoogleOpError
from .google_ops import Args, Op, extract
from .m365_ops import _BAD_NAME, _id, _limit
from .m365_ops_files import MAX_CELLS, _address, _values

FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
_FIELDS = "id,name,mimeType,size,modifiedTime,webViewLink,parents,driveId,trashed,shortcutDetails"
# Google-native files have no bytes: they are exported to something the extractors read.
_EXPORT = {
    "application/vnd.google-apps.document": ("text/plain", ".txt"),
    "application/vnd.google-apps.presentation": ("text/plain", ".txt"),
    "application/vnd.google-apps.spreadsheet": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
}
_ALL = {"supportsAllDrives": "true"}
MAX_UPLOAD = 5 * 1_048_576  # Google's limit for a multipart upload


def _q(value: Any) -> str:
    """String literal of Drive's query language."""
    return "'" + str(value).replace("\\", "\\\\").replace("'", "\\'") + "'"


def _file(f: dict[str, Any]) -> dict[str, Any]:
    kind = str(f.get("mimeType") or "")
    return {"id": f.get("id"), "name": f.get("name"), "folder": kind == FOLDER, "type": kind,
            "size": int(f.get("size") or 0), "modified": f.get("modifiedTime"), "link": f.get("webViewLink"),
            "parent_id": (f.get("parents") or [None])[0], "drive_id": f.get("driveId")}


async def _find(g: GoogleClient, q: str, limit: int, **extra: Any) -> dict[str, Any]:
    data = await g.get("drive", "/files", q=q, pageSize=limit, fields=f"nextPageToken,files({_FIELDS})",
                       includeItemsFromAllDrives="true", **_ALL, **extra)
    return {"files": [_file(f) for f in data.get("files") or []], "more": bool(data.get("nextPageToken"))}


async def _get(g: GoogleClient, value: Any, field: str = "file_id") -> dict[str, Any]:
    return await g.get("drive", f"/files/{_id(value, field)}", fields=_FIELDS, **_ALL)


async def gdrive_search(g: GoogleClient, a: Args) -> dict[str, Any]:
    query = str(a.get("query") or "").strip()
    if not query:
        raise GoogleOpError("query is required")
    extra = {"corpora": "drive", "driveId": str(a["drive_id"])} if a.get("drive_id") else {}
    return await _find(g, f"(name contains {_q(query)} or fullText contains {_q(query)}) and trashed = false",
                       _limit(a.get("limit"), 10, 50), **extra)


async def gdrive_list(g: GoogleClient, a: Args) -> dict[str, Any]:
    """Content of a folder; no folder = the root of My Drive, a shared drive id = its root."""
    folder = str(a.get("folder_id") or a.get("drive_id") or "root")
    return await _find(g, f"{_q(folder)} in parents and trashed = false", _limit(a.get("limit"), 50, 200),
                       orderBy="folder,name")


async def gdrive_folders(g: GoogleClient, a: Args) -> dict[str, Any]:
    """Subfolders only, for the workflow editor's picker (internal, not a tool action)."""
    out = await _find(g, f"{_q(a.get('folder_id') or 'root')} in parents and mimeType = {_q(FOLDER)}"
                         " and trashed = false", 200, orderBy="name")
    return {"folders": [{"id": f["id"], "name": f["name"]} for f in out["files"]], "truncated": out["more"]}


async def gdrive_drives(g: GoogleClient, _a: Args) -> dict[str, Any]:
    rows = (await g.get("drive", "/drives", pageSize=100, fields="drives(id,name)")).get("drives") or []
    return {"shared_drives": [{"id": d.get("id"), "name": d.get("name")} for d in rows]}


async def gdrive_info(g: GoogleClient, a: Args) -> dict[str, Any]:
    """One file; with ``folder_id`` also (or only) the destination folder, for approval cards."""
    out: dict[str, Any] = {}
    if a.get("file_id") or not a.get("folder_id"):
        out["file"] = _file(await _get(g, a.get("file_id")))
    if a.get("folder_id"):
        out["folder"] = _file(await _get(g, a["folder_id"], "folder_id"))
    return out


async def gdrive_permissions(g: GoogleClient, a: Args) -> dict[str, Any]:
    data = await g.get("drive", f"/files/{_id(a.get('file_id'), 'file_id')}/permissions", pageSize=100,
                       fields="permissions(type,role,emailAddress,domain,displayName)", **_ALL)
    return {"permissions": [
        {"type": p.get("type"), "role": p.get("role"), "who": p.get("emailAddress") or p.get("domain") or p.get("type"),
         "name": p.get("displayName")} for p in data.get("permissions") or []]}


async def gdrive_read(g: GoogleClient, a: Args) -> dict[str, Any]:
    f = await _get(g, a.get("file_id"))
    if f.get("mimeType") == SHORTCUT:
        f = await _get(g, (f.get("shortcutDetails") or {}).get("targetId"))
    name, kind, path = str(f.get("name") or ""), str(f.get("mimeType") or ""), f"/files/{_id(f.get('id'), 'file_id')}"
    if kind == FOLDER:
        raise GoogleOpError("that item is a folder; use action=list")
    if kind in _EXPORT:
        mime, ext = _EXPORT[kind]
        data = await g.download("drive", f"{path}/export", mimeType=mime)  # Google caps exports at 10 MB
        text = await extract(f"file{ext}", data)
    elif kind.startswith("application/vnd.google-apps."):
        raise GoogleOpError("this kind of Google file cannot be read as text")
    else:
        if int(f.get("size") or 0) > g.max_bytes:
            raise GoogleOpError("file above the size limit", 413, "too_large")
        text = await extract(name, await g.download("drive", path, alt="media", **_ALL))
    return {"name": name, **text, "link": f.get("webViewLink")}


# --- Drive writes -------------------------------------------------------------------


def _name(value: Any) -> str:
    name = str(value or "").strip()
    if not name or name in (".", "..") or _BAD_NAME.search(name) or len(name) > 200:
        raise GoogleOpError("name must be a plain file name (no / \\ : * ? \" < > |)")
    return name


async def _same_name(g: GoogleClient, folder: str, name: str) -> list[dict[str, Any]]:
    """Drive happily keeps two files with one name, so "never overwrite, never duplicate" is
    checked here (a file created in the same instant can still slip through)."""
    return (await _find(g, f"{_q(folder)} in parents and name = {_q(name)} and trashed = false", 5))["files"]


async def _require_free(g: GoogleClient, folder: str, name: str, *, me: Any = None) -> None:
    if any(f["id"] != me for f in await _same_name(g, folder, name)):
        raise GoogleOpError("a file or folder with that name already exists there", 409, "already_exists")


def _done(f: dict[str, Any]) -> dict[str, Any]:
    return {"file_id": f.get("id"), "name": f.get("name"), "link": f.get("webViewLink")}


async def gdrive_upload(g: GoogleClient, a: Args) -> dict[str, Any]:
    name, folder = _name(a.get("name")), str(a.get("folder_id") or "root")
    data = str(a.get("content") or "").encode()
    if len(data) > MAX_UPLOAD:
        raise GoogleOpError("content above the 5 MB upload limit", 413, "too_large")
    same = await _same_name(g, folder, name)
    if same and not (a.get("overwrite") and len(same) == 1 and not same[0]["folder"]):
        raise GoogleOpError("a file with that name already exists there (set overwrite to replace it)",
                            409, "already_exists")
    mime = mimetypes.guess_type(name)[0] or "text/plain"
    meta: dict[str, Any] = {} if same else {"name": name, "parents": [folder]}
    mark = uuid.uuid4().hex
    body = (f"--{mark}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
            f"--{mark}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{mark}--".encode()
    method, path = ("PATCH", f"/files/{_id(same[0]['id'], 'file_id')}") if same else ("POST", "/files")
    f = await g.call(method, "upload", path, params={"uploadType": "multipart", "fields": _FIELDS, **_ALL},
                     content=body, headers={"Content-Type": f"multipart/related; boundary={mark}"})
    return {**_done(f), "size": len(data), "replaced": bool(same)}


async def gdrive_mkdir(g: GoogleClient, a: Args) -> dict[str, Any]:
    name, folder = _name(a.get("name")), str(a.get("folder_id") or "root")
    await _require_free(g, folder, name)
    return _done(await g.call("POST", "drive", "/files", params={"fields": _FIELDS, **_ALL},
                              json={"name": name, "mimeType": FOLDER, "parents": [folder]}))


async def _update(g: GoogleClient, file_id: Any, body: Args, **params: Any) -> dict[str, Any]:
    return _done(await g.call("PATCH", "drive", f"/files/{_id(file_id, 'file_id')}",
                              params={"fields": _FIELDS, **_ALL, **params}, json=body))


async def gdrive_rename(g: GoogleClient, a: Args) -> dict[str, Any]:
    name, f = _name(a.get("name")), await _get(g, a.get("file_id"))
    for parent in f.get("parents") or []:
        await _require_free(g, parent, name, me=f.get("id"))
    return await _update(g, a.get("file_id"), {"name": name})


async def gdrive_move(g: GoogleClient, a: Args) -> dict[str, Any]:
    f, target = await _get(g, a.get("file_id")), await _get(g, a.get("folder_id"), "folder_id")
    if target.get("mimeType") != FOLDER:
        raise GoogleOpError("folder_id is not a folder")
    await _require_free(g, target["id"], str(f.get("name")), me=f.get("id"))
    return await _update(g, a.get("file_id"), {}, addParents=target["id"],
                         removeParents=",".join(f.get("parents") or []))


async def gdrive_copy(g: GoogleClient, a: Args) -> dict[str, Any]:
    f = await _get(g, a.get("file_id"))
    if f.get("mimeType") == FOLDER:
        raise GoogleOpError("folders cannot be copied")
    name = _name(a.get("name")) if a.get("name") else str(f.get("name"))
    folder = str(a.get("folder_id") or (f.get("parents") or ["root"])[0])
    await _require_free(g, folder, name)
    return _done(await g.call("POST", "drive", f"/files/{_id(a.get('file_id'), 'file_id')}/copy",
                              params={"fields": _FIELDS, **_ALL}, json={"name": name, "parents": [folder]}))


async def gdrive_trash(g: GoogleClient, a: Args) -> dict[str, Any]:
    """To the trash (restorable for 30 days). Permanent deletion is never offered."""
    return {**await _update(g, a.get("file_id"), {"trashed": True}), "trashed": True}


async def gdrive_share_link(g: GoogleClient, a: Args) -> dict[str, Any]:
    role = {"view": "reader", "edit": "writer"}.get(str(a.get("type") or "view"))
    scope = str(a.get("scope") or "organization")
    if role is None or scope not in ("organization", "anonymous"):
        raise GoogleOpError("type must be view or edit; scope must be organization or anonymous")
    if scope == "organization" and not g.hd:
        raise GoogleOpError("this account has no organization; only scope=anonymous is possible",
                            400, "workspace_required")
    who = {"type": "domain", "domain": g.hd} if scope == "organization" else {"type": "anyone"}
    fid = _id(a.get("file_id"), "file_id")
    await g.call("POST", "drive", f"/files/{fid}/permissions", params=_ALL,
                 json={**who, "role": role, "allowFileDiscovery": False})
    return {"link": (await _get(g, a.get("file_id"))).get("webViewLink"), "scope": scope, "role": role}


# --- Sheets ---------------------------------------------------------------------------


def _sheet(a: Args) -> str:
    return f"/spreadsheets/{_id(a.get('file_id'), 'file_id')}"


def _tab(a: Args) -> str:
    name = str(a.get("sheet") or "").strip()
    if not name or len(name) > 200:
        raise GoogleOpError("sheet is required (the tab name, see action=sheets)")
    return "'" + name.replace("'", "''") + "'"


async def gsheets_sheets(g: GoogleClient, a: Args) -> dict[str, Any]:
    data = await g.get("sheets", _sheet(a), fields="properties.title,sheets.properties(title,gridProperties)")
    return {"title": (data.get("properties") or {}).get("title"), "sheets": [
        {"name": p.get("title"), "rows": (p.get("gridProperties") or {}).get("rowCount"),
         "columns": (p.get("gridProperties") or {}).get("columnCount")}
        for p in ((s.get("properties") or {}) for s in data.get("sheets") or [])]}


async def gsheets_read(g: GoogleClient, a: Args) -> dict[str, Any]:
    rng = f"{_tab(a)}!{_address(a)}"
    data = await g.get("sheets", f"{_sheet(a)}/values/{quote(rng, safe='')}")
    values = data.get("values") or []
    if sum(len(r) for r in values) > MAX_CELLS:
        raise GoogleOpError(f"range too large (max {MAX_CELLS} cells)", 413, "too_large")
    return {"range": data.get("range"), "values": values}


async def gsheets_write(g: GoogleClient, a: Args) -> dict[str, Any]:
    rng, values = f"{_tab(a)}!{_address(a)}", _values(a.get("values"))
    data = await g.call("PUT", "sheets", f"{_sheet(a)}/values/{quote(rng, safe='')}",
                        params={"valueInputOption": "RAW"}, json={"values": values})
    return {"written": data.get("updatedCells"), "range": data.get("updatedRange")}


async def gsheets_add_rows(g: GoogleClient, a: Args) -> dict[str, Any]:
    values = _values(a.get("values"))
    await g.call("POST", "sheets", f"{_sheet(a)}/values/{quote(_tab(a), safe='')}:append",
                 params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"}, json={"values": values})
    return {"rows_added": len(values)}


_R, _W = (f"{_G}drive.readonly", f"{_G}drive"), (f"{_G}drive",)
OPS: dict[str, Op] = {
    **{f.__name__: Op(f, _R) for f in (
        gdrive_search, gdrive_list, gdrive_folders, gdrive_drives, gdrive_info, gdrive_permissions, gdrive_read,
        gsheets_sheets, gsheets_read)},
    **{f.__name__: Op(f, _W, write=True) for f in (
        gdrive_upload, gdrive_mkdir, gdrive_rename, gdrive_move, gdrive_copy, gdrive_trash, gdrive_share_link,
        gsheets_write, gsheets_add_rows)},
}
