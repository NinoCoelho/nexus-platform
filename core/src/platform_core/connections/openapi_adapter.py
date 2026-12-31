# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""REST API connection → typed tools.

An ``api`` connection (admin-defined, see ``connections/overlay.py``) is turned into
one tool per *allowed* operation, registered as ordinary ``McpToolHandler`` s under the
connection name (``<conn>__<operation>``). Because they are real MCP handlers,
``tool_search``, the plan-mode allowlist, the workflow ``mcp_tool`` stage and the
workflow connector catalog all work with no extra code path.

Safety rules (do not relax):
* only operations the admin allowed are exposed; **mutating ones (non-GET/HEAD) are
  never exposed by default** — they must be listed in ``allow`` explicitly;
* the request URL is always ``base_url`` + the declared path with every path
  parameter percent-encoded, so arguments can never change the host;
* credentials come from the connection's secret refs and never reach the model;
* responses are size-capped before they enter the transcript.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

import httpx

from .. import i18n
from ..agent.context import CURRENT_SESSION_ID
from . import approval_grants

log = logging.getLogger(__name__)

READ_METHODS = {"GET", "HEAD"}
METHODS = {"get", "post", "put", "patch", "delete", "head"}
MAX_RESPONSE_CHARS = 8000
MAX_RESPONSE_BYTES = 2_000_000
MAX_SPEC_BYTES = 8_000_000
_REF_DEPTH = 6
_NAME_BAD = re.compile(r"[^A-Za-z0-9_-]+")


class ApiConnectionError(ValueError):
    """Bad API connection definition/spec (message is safe to show the admin)."""


@dataclass
class Operation:
    id: str
    method: str
    path: str
    summary: str = ""
    description: str = ""
    params: list[dict[str, Any]] = field(default_factory=list)  # name, in, required, schema, description
    body_schema: dict[str, Any] | None = None
    body_required: bool = False

    @property
    def read_only(self) -> bool:
        return self.method.upper() in READ_METHODS

    def public(self) -> dict[str, Any]:
        """Light view for the admin operation picker."""
        return {
            "id": self.id, "method": self.method.upper(), "path": self.path,
            "summary": self.summary or self.description[:120], "read_only": self.read_only,
        }


# --------------------------------------------------------------------------- spec


def load_spec_text(text: str) -> dict[str, Any]:
    """JSON or YAML text → dict."""
    if len(text) > MAX_SPEC_BYTES:
        raise ApiConnectionError("spec is too large")
    try:
        data = json.loads(text)
    except ValueError:
        try:
            import yaml

            data = yaml.safe_load(text)
        except Exception as e:  # noqa: BLE001
            raise ApiConnectionError(f"spec is neither JSON nor YAML: {e}") from e
    if not isinstance(data, dict):
        raise ApiConnectionError("spec must be an object")
    return data


async def fetch_spec(url: str, headers: dict[str, str] | None = None, *, timeout: float = 20.0) -> dict[str, Any]:
    if not url.startswith(("http://", "https://")):
        raise ApiConnectionError("spec_url must start with http:// or https://")
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as c:
            r = await c.get(url, headers=headers or {})
    except httpx.HTTPError as e:
        raise ApiConnectionError(f"could not fetch the spec: {type(e).__name__}") from e
    if r.status_code != 200:
        raise ApiConnectionError(f"spec URL answered HTTP {r.status_code}")
    return load_spec_text(r.text)


_SPEC_PATHS = (
    "/openapi.json", "/openapi.yaml", "/swagger.json", "/v3/api-docs", "/api-docs",
    "/docs/openapi.json", "/api/openapi.json", "/swagger/v1/swagger.json",
)


async def discover_spec(base_url: str, headers: dict[str, str] | None = None) -> tuple[str, dict[str, Any]]:
    """Probe the usual OpenAPI locations under ``base_url``. Returns (spec_url, spec)."""
    if not base_url.startswith(("http://", "https://")):
        raise ApiConnectionError("base_url must start with http:// or https://")
    root = base_url.rstrip("/")
    origin = re.match(r"^(https?://[^/]+)", root)
    bases = [root] + ([origin.group(1)] if origin and origin.group(1) != root else [])
    for b in bases:
        for path in _SPEC_PATHS:
            try:
                spec = await fetch_spec(b + path, headers, timeout=8.0)
                parse_spec(spec)
                return b + path, spec
            except ApiConnectionError:
                continue
    raise ApiConnectionError(
        "no OpenAPI document found at the usual locations; paste the spec or describe the operations by hand"
    )


def _deref(node: Any, root: dict[str, Any], depth: int = 0) -> Any:
    """Resolve local ``#/...`` refs (bounded; cycles collapse to ``{}``)."""
    if depth > _REF_DEPTH:
        return {}
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            target: Any = root
            for part in ref[2:].split("/"):
                target = target.get(part.replace("~1", "/").replace("~0", "~")) if isinstance(target, dict) else None
            if target is None:
                return {}
            return _deref(target, root, depth + 1)
        return {k: _deref(v, root, depth) for k, v in node.items() if k != "$ref"}
    if isinstance(node, list):
        return [_deref(v, root, depth) for v in node]
    return node


def op_name(raw: str) -> str:
    """Tool-safe operation name (no ``__``: that separates server and tool)."""
    name = _NAME_BAD.sub("_", raw).strip("_-")
    name = re.sub(r"_{2,}", "_", name) or "op"
    return name[:48]


def parse_spec(spec: dict[str, Any]) -> tuple[list[Operation], str]:
    """OpenAPI 3.x / Swagger 2 → (operations, default base url)."""
    if not isinstance(spec.get("paths"), dict):
        raise ApiConnectionError("spec has no 'paths' (is it an OpenAPI document?)")
    base = ""
    servers = spec.get("servers")
    if isinstance(servers, list) and servers and isinstance(servers[0], dict):
        base = str(servers[0].get("url") or "")
    elif spec.get("host"):  # swagger 2
        scheme = (spec.get("schemes") or ["https"])[0]
        base = f"{scheme}://{spec['host']}{spec.get('basePath', '')}"
    ops: list[Operation] = []
    seen: set[str] = set()
    for path, item in spec["paths"].items():
        item = _deref(item, spec)
        if not isinstance(item, dict):
            continue
        shared = item.get("parameters") if isinstance(item.get("parameters"), list) else []
        for method, raw in item.items():
            if method.lower() not in METHODS or not isinstance(raw, dict):
                continue
            raw = _deref(raw, spec)
            oid = op_name(str(raw.get("operationId") or f"{method}_{path}"))
            base_id, n = oid, 2
            while oid in seen:
                oid, n = f"{base_id}_{n}", n + 1
            seen.add(oid)
            params: dict[tuple[str, str], dict[str, Any]] = {}
            for p in [*shared, *(raw.get("parameters") or [])]:
                p = _deref(p, spec)
                if isinstance(p, dict) and p.get("name") and p.get("in") in ("path", "query", "header"):
                    params[(p["in"], p["name"])] = {
                        "name": p["name"], "in": p["in"], "required": bool(p.get("required")) or p["in"] == "path",
                        "schema": p.get("schema") or {"type": p.get("type", "string")},
                        "description": p.get("description", ""),
                    }
            body, body_req = None, False
            rb = _deref(raw.get("requestBody"), spec) if raw.get("requestBody") else None
            if isinstance(rb, dict):
                content = rb.get("content") or {}
                js = content.get("application/json") or next(
                    (v for k, v in content.items() if "json" in k), None
                )
                if isinstance(js, dict):
                    body, body_req = js.get("schema") or {"type": "object"}, bool(rb.get("required"))
            ops.append(Operation(
                id=oid, method=method.upper(), path=path,
                summary=str(raw.get("summary") or ""), description=str(raw.get("description") or ""),
                params=list(params.values()), body_schema=body, body_required=body_req,
            ))
    if not ops:
        raise ApiConnectionError("spec declares no operations")
    return ops, base


def manual_operations(items: list[dict[str, Any]]) -> list[Operation]:
    """Hand-written operations (for APIs without a spec)."""
    ops: list[Operation] = []
    for it in items:
        if not isinstance(it, dict):
            raise ApiConnectionError("operations must be objects")
        method = str(it.get("method") or "GET").upper()
        path = str(it.get("path") or "")
        if method.lower() not in METHODS or not path.startswith("/"):
            raise ApiConnectionError(f"operation needs a method and a path starting with '/': {it!r}")
        params = [
            {"name": p["name"], "in": p.get("in", "query"), "required": bool(p.get("required")),
             "schema": {"type": p.get("type", "string")}, "description": p.get("description", "")}
            for p in it.get("parameters", []) if isinstance(p, dict) and p.get("name")
        ]
        for name in re.findall(r"{([^}/]+)}", path):  # every path placeholder is a required param
            if not any(p["name"] == name and p["in"] == "path" for p in params):
                params.append({"name": name, "in": "path", "required": True, "schema": {"type": "string"}, "description": ""})
        ops.append(Operation(
            id=op_name(str(it.get("id") or f"{method}_{path}")), method=method, path=path,
            summary=str(it.get("description") or ""), description=str(it.get("description") or ""),
            params=params, body_schema=it.get("body") if isinstance(it.get("body"), dict) else None,
        ))
    return ops


# --------------------------------------------------------------------------- tools


def tool_schema(op: Operation) -> dict[str, Any]:
    """JSON schema of the tool: params flattened, request body under ``body``."""
    props: dict[str, Any] = {}
    required: list[str] = []
    for p in op.params:
        sch = dict(p["schema"]) if isinstance(p["schema"], dict) else {"type": "string"}
        if p["description"]:
            sch["description"] = p["description"]
        props[p["name"]] = sch
        if p["required"]:
            required.append(p["name"])
    if op.body_schema is not None:
        props["body"] = op.body_schema
        if op.body_required:
            required.append("body")
    return {"type": "object", "properties": props, "required": required}


def tool_description(op: Operation) -> str:
    text = (op.summary or op.description or f"{op.method} {op.path}").strip()
    kind = "" if op.read_only else " [changes data]"
    return f"{text}{kind} ({op.method} {op.path})"[:600]


def select_operations(ops: list[Operation], allow: list[str] | None) -> list[Operation]:
    """Default: every read-only op. Mutating ops only when explicitly allowed."""
    if allow:
        wanted = set(allow)
        return [o for o in ops if o.id in wanted]
    return [o for o in ops if o.read_only]


# --------------------------------------------------------------------------- auth


class _OAuthToken:
    """OAuth2 client-credentials token cache (one per connection)."""

    def __init__(self, auth: dict[str, Any], params: dict[str, str]) -> None:
        self.url = str(auth.get("token_url") or "")
        self.client_id = str(auth.get("client_id") or "")
        self.scope = str(auth.get("scope") or "")
        self.secret = params.get("client_secret", "")
        self._token = ""
        self._exp = 0.0

    async def get(self, client: httpx.AsyncClient) -> str:
        if self._token and time.time() < self._exp - 30:
            return self._token
        data = {"grant_type": "client_credentials", "client_id": self.client_id, "client_secret": self.secret}
        if self.scope:
            data["scope"] = self.scope
        r = await client.post(self.url, data=data)
        if r.status_code != 200:
            raise ApiConnectionError(f"token endpoint answered HTTP {r.status_code}")
        body = r.json()
        self._token = str(body.get("access_token") or "")
        if not self._token:
            raise ApiConnectionError("token endpoint returned no access_token")
        self._exp = time.time() + float(body.get("expires_in") or 300)
        return self._token


# Late-bound HITL channel (``server/app.py`` wires the ask_user handler). Without it a
# confirmation-required call fails closed.
_APPROVER: Any = None
_APPROVE = {"yes", "y", "allow", "approve", "ok", "true", "1"}


def set_approver(handler: Any) -> None:
    global _APPROVER
    _APPROVER = handler


async def request_approval(prompt: str) -> str | None:
    """Approval for a data-changing action. Shared by REST connections and the connector tools.

    Returns an error text when the action must NOT run, or ``None`` when approved.
    Inside a workflow nobody can answer: it runs if YOLO for scheduled agents or the
    workflow's "automatic execution" is on, else it fails at once. In a turn, YOLO or a
    live "yes to all" grant approve; otherwise the human gets a card. Fails closed.
    """
    from ..workflows.service import APPROVAL_WORKFLOW

    workflow_id = APPROVAL_WORKFLOW.get()
    if workflow_id is not None:
        if approval_grants.yolo(unattended=True) or approval_grants.workflow_auto(workflow_id):
            # first line only: it names the operation, never the content
            log.info("workflow %s: auto-approved: %s", workflow_id, prompt.split("\n", 1)[0][:80])
            return None
        return i18n.t("approvals.workflow_blocked", i18n.current_language())
    if _APPROVER is None:
        return "this call changes data and needs approval, but there is no approval channel here"
    if approval_grants.yolo():
        _record_auto(prompt, "yolo")
        return None
    session_id = CURRENT_SESSION_ID.get()
    async with approval_grants.lock(session_id or ""):
        if session_id and approval_grants.remaining(session_id):
            _record_auto(prompt, "grant")
            return None
        lang = i18n.current_language()
        yes, yes_all, no = (i18n.t(f"approvals.{k}", lang) for k in ("yes", "yes_all", "no"))
        try:
            res = await _APPROVER.invoke({"kind": "choice", "choices": [yes, yes_all, no], "prompt": prompt})
        except Exception as e:  # noqa: BLE001
            return f"could not ask for approval: {type(e).__name__}"
        answer = str(getattr(res, "answer", "") or "").strip().lower()
        if answer == yes_all.lower() and session_id:
            approval_grants.grant(session_id)
            return None
        if answer in _APPROVE or answer == yes.lower():
            return None
    if getattr(res, "timed_out", False):
        return "not executed: the approval card got no answer in time"
    return "not executed: the user declined"


def _record_auto(prompt: str, reason: str) -> None:
    """Leave the auto-approval in the session trace (best-effort)."""
    record = getattr(_APPROVER, "record_auto", None)
    if record is not None:
        try:
            record(prompt, reason)
        except Exception:  # noqa: BLE001
            log.warning("could not record an auto-approval", exc_info=True)


async def ask_yes_no(prompt: str) -> bool:
    """A question only the human answers: YOLO and "yes to all" do not apply."""
    if _APPROVER is None:
        return False
    lang = i18n.current_language()
    yes, no = i18n.t("approvals.yes", lang), i18n.t("approvals.no", lang)
    try:
        res = await _APPROVER.invoke({"kind": "choice", "choices": [yes, no], "prompt": prompt})
    except Exception:  # noqa: BLE001
        return False
    return str(getattr(res, "answer", "") or "").strip().lower() == yes.lower()


async def _confirm(name: str, op: Operation, url: str, args: dict[str, Any]) -> str | None:
    """Ask the human before a data-changing call. Returns an error text, or None if approved."""
    body = json.dumps(args.get("body"), ensure_ascii=False)[:500] if args.get("body") is not None else ""
    return await request_approval(f"{name}: {op.method} {url}" + (f"\n\n    {body}" if body else ""))


class ApiClient:
    """One live API connection: operations + HTTP client + auth."""

    def __init__(self, name: str, cfg: dict[str, Any], ops: list[Operation], base_url: str) -> None:
        self.name = name
        self.ops = {o.id: o for o in ops}
        self.base_url = base_url.rstrip("/")
        self.auth: dict[str, Any] = cfg.get("auth") if isinstance(cfg.get("auth"), dict) else {}
        self.params: dict[str, str] = cfg.get("auth_params") or {}
        self.headers: dict[str, str] = dict(cfg.get("headers") or {})
        self.timeout = float(cfg.get("timeout_s") or 30)
        # data-changing calls ask the human first unless the admin turned it off
        # (needed for unattended workflows, where nobody can answer).
        self.confirm_mutating = cfg.get("confirm_mutating", True) is not False
        self._http = httpx.AsyncClient(timeout=self.timeout, follow_redirects=False)
        self._oauth = _OAuthToken(self.auth, self.params) if self.auth.get("type") == "oauth2_client" else None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _apply_auth(self, headers: dict[str, str], query: dict[str, Any]) -> httpx.BasicAuth | None:
        kind = str(self.auth.get("type") or "none")
        if kind == "bearer":
            headers["Authorization"] = f"Bearer {self.params.get('token', '')}"
        elif kind == "header":
            headers[str(self.auth.get("name") or "X-API-Key")] = self.params.get("api_key", "")
        elif kind == "query":
            query[str(self.auth.get("name") or "api_key")] = self.params.get("api_key", "")
        elif kind == "basic":
            return httpx.BasicAuth(str(self.auth.get("username") or ""), self.params.get("password", ""))
        elif self._oauth is not None:
            headers["Authorization"] = f"Bearer {await self._oauth.get(self._http)}"
        return None

    def build(self, op: Operation, args: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, str], Any]:
        """(url, query, headers, json_body). Raises ValueError on missing args."""
        path = op.path
        query: dict[str, Any] = {}
        headers: dict[str, str] = {}
        for p in op.params:
            val = args.get(p["name"])
            if val is None:
                if p["required"]:
                    raise ValueError(f"missing required argument {p['name']!r}")
                continue
            if p["in"] == "path":
                path = path.replace("{" + p["name"] + "}", quote(str(val), safe=""))
            elif p["in"] == "query":
                query[p["name"]] = val
            else:
                headers[p["name"]] = str(val)
        if op.body_required and args.get("body") is None:
            raise ValueError("missing required argument 'body'")
        return self.base_url + path, query, headers, args.get("body") if op.body_schema is not None else None

    async def call(self, op_id: str, args: dict[str, Any]) -> str:
        op = self.ops[op_id]
        try:
            url, query, hdrs, body = self.build(op, args or {})
        except ValueError as e:
            return json.dumps({"ok": False, "error": str(e)})
        if not op.read_only and self.confirm_mutating:
            denied = await _confirm(self.name, op, url, args or {})
            if denied:
                return json.dumps({"ok": False, "error": denied})
        headers = {**self.headers, **hdrs}
        auth = await self._apply_auth(headers, query)
        try:
            async with self._http.stream(
                op.method, url, params=query, headers=headers, auth=auth,
                json=body if body is not None else None,
            ) as r:
                raw = b""
                async for chunk in r.aiter_bytes():
                    raw += chunk
                    if len(raw) > MAX_RESPONSE_BYTES:
                        break
                status = r.status_code
        except httpx.HTTPError as e:
            return json.dumps({"ok": False, "error": f"{type(e).__name__}: request failed"})
        text = raw.decode("utf-8", errors="replace")
        truncated = len(text) > MAX_RESPONSE_CHARS
        return json.dumps({
            "ok": 200 <= status < 300, "status": status,
            "body": text[:MAX_RESPONSE_CHARS] + ("…[truncated]" if truncated else ""),
        }, ensure_ascii=False)


async def build_client(name: str, cfg: dict[str, Any]) -> ApiClient:
    """Resolve spec/ops/base URL from an ``api`` connection config (may fetch the spec)."""
    ops: list[Operation] = []
    base = str(cfg.get("base_url") or "")
    if cfg.get("operations"):
        ops = manual_operations(cfg["operations"])
    elif cfg.get("spec"):
        spec = load_spec_text(cfg["spec"]) if isinstance(cfg["spec"], str) else cfg["spec"]
        ops, spec_base = parse_spec(spec)
        base = base or spec_base
    elif cfg.get("spec_url"):
        ops, spec_base = parse_spec(await fetch_spec(str(cfg["spec_url"]), cfg.get("spec_headers")))
        base = base or spec_base
    else:
        raise ApiConnectionError("api connection needs spec_url, spec or operations")
    if not base.startswith(("http://", "https://")):
        raise ApiConnectionError("base_url must start with http:// or https://")
    chosen = select_operations(ops, cfg.get("allow"))
    return ApiClient(name, cfg, chosen, base)


def handlers_for(client: ApiClient) -> list[Any]:
    """``McpToolHandler`` per allowed operation (namespace = connection name)."""
    from loom.mcp.handler import McpToolHandler
    from loom.tools.base import ToolResult

    async def call_fn(tool: str, args: dict) -> ToolResult:
        text = await client.call(tool, args)
        return ToolResult(text=text, is_error=not json.loads(text).get("ok", False))

    out = []
    for op in client.ops.values():
        out.append(McpToolHandler(
            op.id, tool_description(op), tool_schema(op), call_fn,
            namespace=client.name, meta={"readOnlyHint": op.read_only, "nexus_api": True},
        ))
    return out
