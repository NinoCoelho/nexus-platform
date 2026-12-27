# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Relay hub — WS /relay/ws + worker→satellite routing (bridge protocol v1).

Contract: docs/bridge-protocol.md — protocol_version in EVERY message,
frames additive within the major, fail loudly (never silent degradation).
Hub state is held in memory: no connection ⇒ device_offline (the queue of
pending ops is slice 2b, in the presence stub).
"""

from __future__ import annotations

import asyncio
import contextlib
import datetime as _dt
import json
import collections
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, ClassVar

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from . import desktop_approvals, notices
from .capabilities import DESKTOP_TOOLS, flag_allowed, sanitize_bot
from .routes_satellite_app import app_version_too_old, min_app_version
from .security import PAIRED_CLIENT_KINDS, sha256_hex

log = logging.getLogger(__name__)

PROTOCOL_VERSION = 1

# Per-tool mutability (bridge §7 — catalog marks; read = False)
TOOL_MUTABILITY: dict[str, bool] = {
    "terminal": True,
    "browser": True,
    "page": False,
    "site_credentials": True,
    "agent_delegate": True,
    "delegate_status": False,
    "acp_call": True,
    # satellite tools (docs/satellite.md): final mutability per `action` is local
    "terminal_job": True,
    "filesystem": True,
    "site_credential_fill": True,
    # network diagnostics (ping/port/HTTP GET): never alters the computer
    "net_check": False,
    # system sensors (uptime/CPU/memory/disk/top): read-only
    "sys_check": False,
    # computer screen: a screenshot may contain secrets, so it counts as mutable
    "desktop_observe": True,
    "desktop_act": True,
}


# Read-only actions (no effect on the machine): do not require confirmation when re-running
# from the pending queue. By default (unknown action) the tool's mutability applies.
_READONLY_ACTIONS: dict[str, frozenset[str]] = {
    "filesystem": frozenset({"read", "list", "stat"}),
    "terminal_job": frozenset({"list", "logs"}),
}


def tool_mutable(tool: str, args: dict[str, Any] | None = None) -> bool:
    """Effective mutability of a call: filesystem/terminal_job reads do not mutate."""
    action = str((args or {}).get("action") or "")
    if action and action in _READONLY_ACTIONS.get(tool, frozenset()):
        return False
    return TOOL_MUTABILITY.get(tool, True)


def _now_iso() -> str:
    return _dt.datetime.now(_dt.UTC).isoformat()


def _frame(type_: str, **fields: Any) -> str:
    return json.dumps(
        {
            "protocol_version": PROTOCOL_VERSION,
            "type": type_,
            "msg_id": uuid.uuid4().hex,
            "ts": _now_iso(),
            **fields,
        }
    )


def _ticket_domain(tool: str, args: dict[str, Any]) -> str:
    """Domain (host) for the credential ticket, or '' if the call does not ask for one.

    Applies to `site_credential_fill {domain|site}` and to nexus's `site_credentials`
    with `action: "fill"` and `site` (URL or host) — the host is normalized.
    """
    if tool == "site_credential_fill" or (tool == "site_credentials" and args.get("action") == "fill"):
        raw = args.get("domain") or args.get("site")
        if isinstance(raw, str) and raw.strip():
            from urllib.parse import urlparse

            text = raw.strip()
            host = urlparse(text if "://" in text else f"//{text}").hostname
            return (host or "").lower()
    return ""


_SENSOR_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
MAX_SENSORS = 32


def sanitize_sensors(raw: Any) -> list[dict[str, str]]:
    """Satellite input is untrusted: up to 32, id-shaped name, short texts."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        if not _SENSOR_NAME_RE.match(name) or name in seen:
            continue
        seen.add(name)
        out.append(
            {
                "name": name,
                "kind": str(item.get("kind") or "")[:20],
                "metric": str(item.get("metric") or "")[:40],
            }
        )
        if len(out) >= MAX_SENSORS:
            break
    return out


class BridgeOffline(Exception):
    code = "device_offline"

    def __init__(self, op_id: str = "") -> None:
        super().__init__("device_offline")
        self.op_id = op_id  # parked op — runs when the satellite connects


class BridgeTimeout(Exception):
    code = "timeout"


class TargetError(Exception):
    """Failed to choose the target satellite (multi-machine). ``code`` goes to the agent."""

    code = "target_error"
    status = 409

    def __init__(self, message: str, devices: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.devices = devices or []


class AmbiguousTarget(TargetError):
    code = "ambiguous_target"


class TargetNotFound(TargetError):
    code = "target_not_found"
    status = 404


class TargetOffline(TargetError):
    code = "target_offline"


class TicketDenied(Exception):
    code = "credential_denied"


def _now_iso_ts() -> float:
    return _dt.datetime.now(_dt.UTC).timestamp()


def _parse_iso_ts(value: str) -> float:
    try:
        return _dt.datetime.fromisoformat(value).timestamp()
    except Exception:
        return 0.0


_PROFILES = ("interactive", "autonomous", "observer", "edge")


def _derive_profile(d: dict[str, Any]) -> str:
    """Old satellite (hello without `profile`): infer from the booleans, as the app itself does."""
    if d.get("read_only"):
        return "observer"
    return "autonomous" if d.get("unattended") else "interactive"


# Satellite hooks (hook_event → user's worker). The ceilings mirror those of core/satellite.
HOOK_MAX_B64 = 360_000  # ≈ 256 KiB in raw bytes
HOOK_RATE_PER_MIN = 120  # per device; above that the satellite gets `retry` and resends later
_HOOK_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_HOOK_ID_RE = re.compile(r"^[a-f0-9]{32}$")
HookForwarder = Callable[[str, dict[str, Any]], Awaitable[int]]


class RelayHub:
    """Live connections + in-flight tool_call futures + pending-ops park."""

    signer: Any = None  # CommandSigner (Tier C); None = frames without a signature (tests/legacy)

    PENDING_TTL_SECS = 24 * 3600  # pending-ops.md: expires after ~24h
    TICKET_TTL_SECS = 30  # bridge §8: ticket single-use, ~30s

    def __init__(self, catalog_tools: list[str], store: Any) -> None:
        self.catalog_tools = catalog_tools
        self.store = store
        self._conns: dict[str, WebSocket] = {}
        self._user_of: dict[str, str] = {}
        self._pending: dict[str, asyncio.Future] = {}
        self._inflight_device: dict[str, str] = {}  # call_id → device_id
        self._tickets: dict[str, dict[str, Any]] = {}  # ticket → bind
        # §14.1 (live): gateway callback fired when a device connects/disconnects,
        # so a running worker's capability state is refreshed without a respawn.
        self._connection_listener: Callable[[str], None] | None = None
        # Hooks: delivery to the user's worker (injected by the app; None in tests without a worker).
        self._hook_forwarder: HookForwarder | None = None
        self._hook_hits: dict[str, collections.deque[float]] = {}
        # Away mode: per-device state (volatile — gone on disconnect)
        self._away: dict[str, dict[str, Any]] = {}

    def set_hook_forwarder(self, fn: HookForwarder | None) -> None:
        self._hook_forwarder = fn

    def set_connection_listener(self, fn: Callable[[str], None] | None) -> None:
        self._connection_listener = fn

    def _notify_connection(self, user_id: str) -> None:
        if self._connection_listener is None:
            return
        try:
            self._connection_listener(user_id)
        except Exception:  # listener is best-effort — never takes the relay down
            log.exception("relay: connection listener falhou (user %s)", user_id)

    # --- connections -------------------------------------------------------
    def connect(self, device_id: str, user_id: str, ws: WebSocket) -> None:
        old = self._conns.get(device_id)
        self._conns[device_id] = ws
        self._user_of[device_id] = user_id
        with contextlib.suppress(Exception):
            self.store.touch_device(device_id)
        self._notify_connection(user_id)
        if old is not None and old is not ws:
            with contextlib.suppress(Exception):
                asyncio.create_task(
                    self._send(
                        old,
                        _frame(
                            "error",
                            code="device_replaced",
                            message="new connection from the same device",
                        ),
                    )
                )

    def disconnect(self, device_id: str, ws: WebSocket) -> None:
        if self._conns.get(device_id) is ws:
            self._conns.pop(device_id, None)
            user_id = self._user_of.pop(device_id, None)
            self._away.pop(device_id, None)
            with contextlib.suppress(Exception):
                self.store.touch_device(device_id)
            if user_id:
                self._notify_connection(user_id)

    def is_connected(self, device_id: str) -> bool:
        return device_id in self._conns

    def away_states(self, user_id: str) -> list[tuple[str, dict[str, Any]]]:
        """User's devices in active away mode (and connected)."""
        return [
            (d, s) for d, s in self._away.items()
            if self._user_of.get(d) == user_id and s.get("active")
        ]

    async def send_to_device(self, device_id: str, type_: str, **fields: Any) -> bool:
        """Send a frame to the connected satellite; ``False`` if offline."""
        ws = self._conns.get(device_id)
        if ws is None:
            return False
        await self._send(ws, _frame(type_, **fields))
        return True

    async def kick(self, device_id: str) -> None:
        """Drop a device's live connection (revoked)."""
        ws = self._conns.get(device_id)
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close(code=4401)

    def _sig_fields(
        self, *, device_id: str, call_id: str, tool: str, args: dict[str, Any], timeout_ms: int,
        mutable: bool, ttl_s: int,
    ) -> dict[str, Any]:
        """``{"sig": …}`` of the command (Tier C), or ``{}`` without a signer/without a defined target."""
        if self.signer is None or not device_id:
            return {}
        return {
            "sig": self.signer.sign(
                device_id=device_id, call_id=call_id, tool=tool, args=args,
                timeout_ms=timeout_ms, mutable=mutable, ttl_s=ttl_s,
            )
        }

    def dequeue_for_user(self, device_id: str, user_id: str) -> list[dict[str, Any]]:
        """Expire old ones + deliver the user's queued ones to the device that just
        connected: those addressed to it + those with no target (legacy, device_id='')."""
        self.store.expire_old_pending(
            (_dt.datetime.now(_dt.UTC) - _dt.timedelta(seconds=self.PENDING_TTL_SECS)).isoformat()
        )
        ops = self.store.queued_pending_ops_for_device(user_id, device_id)
        out: list[dict[str, Any]] = []
        now = _now_iso_ts()
        for op in ops:
            parked_seconds = max(0.0, now - _parse_iso_ts(str(op["parked_at"])))
            mutable = bool(op["mutable"])
            requires = mutable and (parked_seconds > 120 or True)  # parkada offline
            call = json.loads(str(op["call"]))
            if "sig" not in call:
                # stopped op with no fixed target (legacy): only now is the machine known; sign for it
                call.update(
                    self._sig_fields(
                        device_id=device_id, call_id=str(call.get("call_id") or op["op_id"]),
                        tool=str(call.get("tool") or ""), args=call.get("args") or {},
                        timeout_ms=int(call.get("timeout_ms") or 0), mutable=bool(call.get("mutable", True)),
                        ttl_s=self.PENDING_TTL_SECS + 300,
                    )
                )
            out.append(
                {
                    "op_id": op["op_id"],
                    "call": call,
                    "parked_at": op["parked_at"],
                    "requires_confirmation": requires,
                }
            )
            self.store.set_pending_op_status(op["op_id"], "delivered")
        return out

    def user_devices_connected(self, user_id: str) -> list[str]:
        return [d for d, u in self._user_of.items() if u == user_id]

    # --- multi-satellite: target selection ------------------------------------
    def describe_devices(self, user_id: str) -> list[dict[str, Any]]:
        """Catalog of the user's satellites (no secrets) — basis of the ambiguity
        error, of ``list_devices`` and of the UI."""
        out: list[dict[str, Any]] = []
        for d in self.store.list_devices_of_kind(user_id, "satellite"):
            # invite not yet used (never connected) is not a device
            if not d.get("last_seen") and not self.is_connected(str(d["device_id"])):
                continue
            if not d.get("alias"):  # satellite paired before multi-machine
                d["alias"] = self.store.assign_alias(
                    user_id, str(d["device_id"]), str(d.get("name") or "satellite")
                )
            out.append(
                {
                    "device_id": d["device_id"],
                    "alias": d.get("alias") or d["device_id"],
                    "name": d.get("name"),
                    "tags": json.loads(d.get("tags_json") or "[]"),
                    "default": bool(d.get("is_default")),
                    "os": d.get("os"),
                    "hostname": d.get("hostname"),
                    "tools": json.loads(d.get("capabilities_json") or "[]"),
                    "allowed_roots": json.loads(d.get("allowed_roots_json") or "[]"),
                    "sensors": json.loads(d.get("sensors_json") or "[]"),
                    "read_only": bool(d.get("read_only")),
                    "unattended": bool(d.get("unattended")),
                    "profile": d.get("profile") or _derive_profile(d),
                    "refresh_expires_at": d.get("refresh_expires_at"),
                    "online": self.is_connected(str(d["device_id"])),
                    "last_seen": d.get("last_seen"),
                }
            )
        return out

    def resolve_target(
        self, user_id: str, target: str | None, *, allow_offline: bool = False
    ) -> str | None:
        """Choose the satellite. Returns ``device_id``; ``None`` = none connected
        (no ``target``) → the caller keeps the old behavior (sandbox/park).

        - ``target`` (alias or device_id): must belong to the user; offline ⇒
          ``TargetOffline`` (or the device_id anyway, if ``allow_offline`` — park).
        - no ``target``: 1 online ⇒ it; 2+ ⇒ the one marked as default (if online),
          otherwise ``AmbiguousTarget``.
        """
        devices = self.describe_devices(user_id)
        if target:
            want = target.strip().lower()
            match = next(
                (d for d in devices if want in (str(d["alias"]).lower(), str(d["device_id"]).lower())),
                None,
            )
            if match is None:  # nonexistent and another user's are indistinguishable
                raise TargetNotFound(
                    f"no computer named {target!r}; use one of: "
                    + (", ".join(str(d["alias"]) for d in devices) or "(none paired)"),
                    devices,
                )
            if not match["online"] and not allow_offline:
                raise TargetOffline(f"computer {match['alias']!r} is offline", devices)
            return str(match["device_id"])
        # live connections are the truth; the DB only enriches (alias/default)
        known = {str(d["device_id"]): d for d in devices}
        online = [
            known.get(did)
            or {"device_id": did, "alias": did, "tags": [], "default": False, "os": None, "online": True}
            for did in self.user_devices_connected(user_id)
        ]
        if not online:
            return None
        if len(online) == 1:
            return str(online[0]["device_id"])
        default = next((d for d in online if d["default"]), None)
        if default is not None:
            return str(default["device_id"])
        raise AmbiguousTarget(
            "more than one computer is connected; pass `target` with one of: "
            + ", ".join(str(d["alias"]) for d in online),
            online,
        )

    # --- dispatch (worker → satellite) --------------------------------------
    async def dispatch(
        self,
        user_id: str,
        tool: str,
        args: dict[str, Any],
        timeout_ms: int,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        """``device_id`` already resolved (``resolve_target``). ``None`` = choose here
        (no target: 1 online / default; none online ⇒ park with no target)."""
        if device_id is None:
            device_id = self.resolve_target(user_id, None)
        if device_id is None or not self.is_connected(device_id):
            # Park (pending-ops.md): queue in the presence stub; the satellite
            # executa no connect (dequeue). O worker recebe device_offline+op_id.
            op_id = uuid.uuid4().hex
            mutable = tool_mutable(tool, args)
            self.store.insert_pending_op(
                op_id=op_id,
                user_id=user_id,
                device_id=device_id or "",
                call_json=_frame(
                    "tool_call",
                    call_id=op_id,
                    tool=tool,
                    args=args,
                    timeout_ms=timeout_ms,
                    mutable=mutable,
                    **self._sig_fields(
                        device_id=device_id or "", call_id=op_id, tool=tool, args=args,
                        timeout_ms=timeout_ms, mutable=mutable,
                        ttl_s=self.PENDING_TTL_SECS + 300,
                    ),
                ),
                tool=tool,
                mutable=mutable,
                parked_at=_now_iso(),
            )
            raise BridgeOffline(op_id=op_id)
        call_id = uuid.uuid4().hex
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[call_id] = fut
        self._inflight_device[call_id] = device_id
        try:
            await self._send(
                self._conns[device_id],
                _frame(
                    "tool_call",
                    call_id=call_id,
                    tool=tool,
                    args=args,
                    timeout_ms=timeout_ms,
                    mutable=tool_mutable(tool, args),
                    **self._sig_fields(
                        device_id=device_id, call_id=call_id, tool=tool, args=args,
                        timeout_ms=timeout_ms, mutable=tool_mutable(tool, args),
                        ttl_s=int(timeout_ms / 1000) + 120,
                    ),
                ),
            )
            ticket_domain = _ticket_domain(tool, args)
            if ticket_domain:
                ticket = self.issue_ticket(call_id, ticket_domain, user_id)
                await self._send(
                    self._conns[device_id],
                    _frame(
                        "credential_ticket",
                        ticket=ticket,
                        tool_call_id=call_id,
                        domain=ticket_domain,
                        expires_at=_now_iso(),
                    ),
                )
            result = await asyncio.wait_for(fut, timeout=timeout_ms / 1000.0)
            return {**result, "_device_id": device_id}
        except asyncio.TimeoutError:
            raise BridgeTimeout() from None
        finally:
            self._pending.pop(call_id, None)
            self._inflight_device.pop(call_id, None)

    async def cancel(self, user_id: str, call_id: str) -> bool:
        """End-to-end cancel (bridge §6.3): kills the execution on the satellite."""
        device_id = self._inflight_device.get(call_id)
        if not device_id or self._user_of.get(device_id) != user_id:
            return False
        ws = self._conns.get(device_id)
        if ws is None:
            return False
        await self._send(ws, _frame("cancel", call_id=call_id, reason="user_requested"))
        return True

    # --- credential tickets (bridge §8) ---------------------------------
    def issue_ticket(self, call_id: str, domain: str, user_id: str) -> str:
        self._purge_tickets()
        ticket = uuid.uuid4().hex + uuid.uuid4().hex[:16]
        self._tickets[ticket] = {
            "call_id": call_id,
            "domain": domain,
            "user_id": user_id,
            "expires": _now_iso_ts() + self.TICKET_TTL_SECS,
            "used": False,
        }
        return ticket

    def redeem_ticket(
        self, ticket: str, call_id: str, domain: str, user_id: str
    ) -> dict[str, Any]:
        """Single-use, TTL ~30s, bound to tool_call_id + exact domain."""
        bind = self._tickets.get(ticket)
        if bind is None:
            raise TicketDenied("unknown_ticket")
        if bind["used"] or bind["call_id"] != call_id or bind["domain"] != domain:
            raise TicketDenied("binding_mismatch")
        if _now_iso_ts() > float(bind["expires"]):
            self._tickets.pop(ticket, None)
            raise TicketDenied("expired")
        if bind["user_id"] != user_id:
            raise TicketDenied("binding_mismatch")
        bind["used"] = True
        cred = self.store.get_site_credential(user_id, domain)
        if cred is None:
            raise TicketDenied("no_credential_for_domain")
        return {"username": str(cred["username"]), "password_enc": str(cred["password_enc"])}

    def _purge_tickets(self) -> None:
        now = _now_iso_ts()
        for t in [t for t, b in self._tickets.items() if now > b["expires"] or b["used"]]:
            self._tickets.pop(t, None)

    # --- satellite frames --------------------------------------------------
    async def handle_incoming(self, device_id: str, raw: str, ws: WebSocket) -> None:
        try:
            frame = json.loads(raw)
            if not isinstance(frame, dict):
                raise ValueError("not an object")
        except Exception:
            await self._send(
                ws, _frame("error", code="bad_frame", message="frame is not a JSON object")
            )
            return
        if frame.get("protocol_version") != PROTOCOL_VERSION:
            await self._send(
                ws,
                _frame(
                    "error",
                    code="protocol_mismatch",
                    message=f"protocol_version suportada: {PROTOCOL_VERSION}",
                ),
            )
            return
        ftype = frame.get("type")
        handler = self._FRAME_HANDLERS.get(ftype) if isinstance(ftype, str) else None
        if handler is None:
            # additive within the major: no-op with a warning (bridge §3)
            print(f"relay: frame desconhecido ignorado: {ftype!r}", flush=True)
            return
        await handler(self, device_id, frame, ws)

    # --- per-kind handlers (dispatch table below; wire protocol unchanged) ---
    async def _on_tool_result(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        fut = self._pending.pop(frame.get("call_id"), None)
        if fut is not None and not fut.done():
            fut.set_result(frame)
        # result of a PARKED op (dequeue): marks executed + stores
        op = self.store.get_pending_op_by_call_id(str(frame.get("call_id", "")))
        if op is not None:
            self.store.set_pending_op_status(
                str(op["op_id"]), "executed", json.dumps(frame, ensure_ascii=False)
            )

    async def _on_pending_ack(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        op_id = str(frame.get("op_id", ""))
        decision = str(frame.get("decision", ""))
        status = {"executing": "delivered", "rejected": "rejected", "deferred": "queued"}.get(
            decision
        )
        if status is not None:
            self.store.set_pending_op_status(op_id, status)

    async def _on_away_state(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        apps = frame.get("apps")
        until = frame.get("until")
        self._away[device_id] = {
            "active": frame.get("active") is True,
            "until": str(until)[:40] if until else None,
            "apps": [str(a)[:100] for a in apps][:50] if isinstance(apps, list) else [],
        }

    async def _on_confirm_remote(
        self, device_id: str, frame: dict[str, Any], ws: WebSocket
    ) -> None:
        self._handle_confirm_remote(device_id, frame)

    async def _on_confirm_remote_done(
        self, device_id: str, frame: dict[str, Any], ws: WebSocket
    ) -> None:
        outcome = str(frame.get("outcome", ""))
        user_id = self._user_of.get(device_id, "")
        if user_id and outcome in desktop_approvals.OUTCOMES:
            desktop_approvals.close(self.store, device_id, user_id, str(frame.get("id", "")), outcome)

    async def _on_ping(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        await self._send(ws, _frame("pong"))

    async def _on_hello(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        # Handshake first; parked pending ops and catalog come after,
        # nesta ordem (pending-ops.md / §14.1). pending_count = real.
        user_id = self._user_of.get(device_id, "")
        self._persist_hello(device_id, frame)
        ops = self.dequeue_for_user(device_id, user_id) if user_id else []
        await self._send(
            ws,
            _frame(
                "hello_ack",
                supported_protocol_versions=[PROTOCOL_VERSION],
                min_app_version=min_app_version(),
                pending_count=len(ops),
                server_time=_now_iso(),
            ),
        )
        app_version = str(frame.get("app_version") or "")
        if app_version and app_version_too_old(app_version):
            await self._send(
                ws,
                _frame(
                    "error",
                    code="upgrade_required",
                    message=f"app_version {app_version} < min_app_version {min_app_version()}",
                    in_reply_to=frame.get("msg_id"),
                ),
            )
        if ops:
            await self._send(ws, _frame("pending_dequeue", ops=ops))
        await self._send(ws, self._catalog_frame())
        unread = notices.sync_payload(self.store, user_id) if user_id else None
        if unread:  # the satellite clears its list on hello_ack, so silence means "nothing"
            await self._send(ws, _frame("notice_sync", **unread))

    async def _on_device_info(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        # Folders or mode changed while connected. Not a second `hello`: that one hands out queued ops.
        self._persist_hello(device_id, frame)

    async def _on_sensors(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        self._persist_sensors(device_id, frame.get("sensors"))

    async def _on_hook_event(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        await self._handle_hook_event(device_id, frame, ws)

    async def _on_liveness(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        # pong / tool_progress (§6.4): liveness/streaming parcial aceito; o gateway
        # does not persist the chunks yet (the final result carries the output).
        return

    _FRAME_HANDLERS: ClassVar[dict[str, Callable[..., Awaitable[None]]]] = {
        "tool_result": _on_tool_result,
        "pending_ack": _on_pending_ack,
        "away_state": _on_away_state,
        "confirm_remote": _on_confirm_remote,
        "confirm_remote_done": _on_confirm_remote_done,
        "ping": _on_ping,
        "hello": _on_hello,
        "device_info": _on_device_info,
        "sensors": _on_sensors,
        "hook_event": _on_hook_event,
        "pong": _on_liveness,
        "tool_progress": _on_liveness,
    }

    def _handle_confirm_remote(self, device_id: str, frame: dict[str, Any]) -> None:
        """Remote approval request. Device/user come from the connection, never from the frame."""
        user_id = self._user_of.get(device_id, "")
        if not user_id or not self._away.get(device_id, {}).get("active"):
            return
        req = desktop_approvals.sanitize_request(frame, desktop_approvals.now())
        if req is None:
            log.warning("relay: invalid confirm_remote ignored (device %s)", device_id)
            return
        try:
            desktop_approvals.insert(self.store, device_id, user_id, req)
        except Exception:
            log.exception("relay: failed to record confirm_remote from %s", device_id)

    def _hook_rate_ok(self, device_id: str) -> bool:
        now = time.monotonic()
        hits = self._hook_hits.setdefault(device_id, collections.deque())
        while hits and now - hits[0] > 60.0:
            hits.popleft()
        if len(hits) >= HOOK_RATE_PER_MIN:
            return False
        hits.append(now)
        return True

    async def _handle_hook_event(self, device_id: str, frame: dict[str, Any], ws: WebSocket) -> None:
        """Satellite hook → the owner's worker. Always answers with a ``hook_ack``:

        ``accepted`` (durably queued in the worker's outbox; also for duplicates),
        ``rejected`` (permanent — the satellite parks the item) or ``retry``
        (transient — the satellite keeps it on disk and resends).
        The ``source`` is derived from the authenticated device, never from the frame.
        """
        hook_id = str(frame.get("hook_id", ""))

        async def ack(status: str, code: str | None = None) -> None:
            extra = {"code": code} if code else {}
            await self._send(ws, _frame("hook_ack", hook_id=hook_id, status=status, **extra))

        hook = str(frame.get("hook", ""))
        b64 = frame.get("payload_b64", "")
        if not (_HOOK_NAME_RE.match(hook) and _HOOK_ID_RE.match(hook_id)):
            return await ack("rejected", "bad_hook")
        if not isinstance(b64, str) or len(b64) > HOOK_MAX_B64:
            return await ack("rejected", "payload_too_large")
        user_id = self._user_of.get(device_id, "")
        user = self.store.get_user(user_id) if user_id else None
        if user is None:
            return await ack("rejected", "unknown_user")
        if not flag_allowed(self.store.get_plan(str(user.get("plan_id") or "")), "can_workflows"):
            return await ack("rejected", "feature_disabled")
        if not self._hook_rate_ok(device_id):
            return await ack("retry", "rate_limited")
        if self._hook_forwarder is None:
            return await ack("retry", "unavailable")
        body = {
            "hook": hook,
            "source": f"satellite:{device_id}",
            "idempotency_key": hook_id,
            "payload_b64": b64,
        }
        try:
            status = await self._hook_forwarder(user_id, body)
        except Exception:  # worker down/spawn failed: transient, the satellite resends
            log.warning("relay: hook %s not delivered to worker (user %s)", hook, user_id, exc_info=True)
            return await ack("retry", "worker_unavailable")
        if status in (200, 202):
            return await ack("accepted")
        if status == 403:
            return await ack("rejected", "feature_disabled")
        if status in (413, 422):
            return await ack("rejected", "invalid")
        await ack("retry", f"worker_{status}")

    def _persist_hello(self, device_id: str, frame: dict[str, Any]) -> None:
        """Store os/hostname/tools/folders the satellite declares (best-effort)."""

        def _strs(v: Any) -> list[str]:
            return [str(x)[:200] for x in v][:64] if isinstance(v, list) else []

        mode = frame.get("mode") if isinstance(frame.get("mode"), dict) else {}
        try:
            self.store.update_device_hello(
                device_id,
                os_name=str(frame.get("os") or "")[:40] or None,
                hostname=str(frame.get("hostname") or "")[:100] or None,
                capabilities=_strs(frame.get("capabilities")),
                allowed_roots=_strs(frame.get("allowed_roots")),
                read_only=bool(mode.get("read_only")),
                unattended=bool(mode.get("unattended")),
                profile=(
                    str(mode["profile"])
                    if str(mode.get("profile") or "") in _PROFILES
                    else None
                ),
            )
            # hello from an old satellite has no "sensors": becomes an empty list
            self._persist_sensors(device_id, frame.get("sensors"))
        except Exception:
            log.exception("relay: failed to persist hello from %s", device_id)

    def _persist_sensors(self, device_id: str, raw: Any) -> None:
        """Local sensors (name/kind/metric) announced by the satellite; sanitizes and stores."""
        try:
            self.store.update_device_sensors(device_id, sanitize_sensors(raw))
        except Exception:
            log.exception("relay: failed to persist sensors from %s", device_id)

    def _catalog_frame(self) -> str:
        return _frame(
            "catalog",
            catalog_version="1",
            tools=[
                {
                    "name": t,
                    "schema": {},
                    "mutable": TOOL_MUTABILITY.get(t, True),
                    "timeout_ms_default": 600000,
                }
                for t in self.catalog_tools
            ],
        )

    async def _send(self, ws: WebSocket, text: str) -> None:
        with contextlib.suppress(Exception):
            await ws.send_text(text)


router = APIRouter()

_DEFAULT_TIMEOUT_MS = 600_000
_MAX_TIMEOUT_MS = 3_600_000  # ceiling for a worker-supplied call timeout (1h)


def parse_timeout_ms(raw: Any) -> int | None:
    """Validated + clamped call timeout; None when ``raw`` is not an integer-like value."""
    if isinstance(raw, bool):
        return None
    try:
        value = int(raw or _DEFAULT_TIMEOUT_MS)
    except (TypeError, ValueError, OverflowError):
        return None
    return max(1, min(value, _MAX_TIMEOUT_MS))


@router.websocket("/relay/ws")
async def relay_ws(ws: WebSocket) -> None:
    platform = ws.app.state.platform
    token = ws.query_params.get("token", "")
    if not token:
        auth = ws.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    device = platform.store.get_active_device_by_token_hash(sha256_hex(token), exclude_kinds=PAIRED_CLIENT_KINDS) if token else None
    if device is None:
        await ws.close(code=4401)  # unauthorized — before accept
        return
    hub = platform.relay_hub
    await ws.accept()
    device_id = str(device["device_id"])
    hub.connect(device_id, str(device["user_id"]), ws)
    # §14.1 onboarding: the first hello consumes the pairing window — the
    # token stops being "short" and becomes the satellite's reconnect credential.
    platform.store.mark_device_paired(device_id)
    try:
        # Parked pending ops arrive AFTER the hello handshake (contract
        # §14.1: hello → hello_ack → pending_dequeue → catalog) — never
        # before: a satellite never reads a frame outside the handshake.
        while True:
            raw = await ws.receive_text()
            await hub.handle_incoming(device_id, raw, ws)
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(device_id, ws)


@router.post("/internal/bridge/cancel")
async def bridge_cancel(request: Request) -> JSONResponse:
    """End-to-end cancel (bridge §6.3): Stop in the UI kills it on the satellite."""
    from .llm_proxy import _instance_handle

    platform = request.app.state.platform
    handle, auth_error = _instance_handle(request)
    if auth_error is not None:
        return auth_error
    try:
        body = await request.json()
    except Exception:
        return _err(400, "invalid_request", "body is not JSON")
    call_id = str(body.get("call_id", ""))
    if not call_id:
        return _err(400, "invalid_request", "field 'call_id' is required")
    routed = await platform.relay_hub.cancel(handle.user_id, call_id)
    return JSONResponse({"routed": routed}, status_code=200)


@router.post("/relay/credential/redeem")
async def credential_redeem(request: Request) -> JSONResponse:
    """Exchange single-use ticket for the secret (bridge §8) — bound to
    tool_call_id + exact domain; TTL ~30s; nothing persists on the satellite."""
    platform = request.app.state.platform
    token = request.query_params.get("token", "")
    if not token:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
    device = platform.store.get_active_device_by_token_hash(sha256_hex(token), exclude_kinds=PAIRED_CLIENT_KINDS) if token else None
    if device is None:
        return _err(403, "credential_denied", "invalid device token")
    try:
        body = await request.json()
    except Exception:
        return _err(400, "invalid_request", "body is not JSON")
    try:
        bound = platform.relay_hub.redeem_ticket(
            str(body.get("ticket", "")),
            str(body.get("call_id", "")),
            str(body.get("domain", "")),
            str(device["user_id"]),
        )
    except TicketDenied as exc:
        return JSONResponse(
            {
                "error": {
                    "message": f"ticket denied: {exc.code}",
                    "type": "credential_denied",
                    "code": "credential_denied",
                }
            },
            status_code=403,
        )
    from .security import fernet_for

    f = fernet_for(platform.auth.jwt_secret)
    secret = {
        "username": bound["username"],
        "password": f.decrypt(bound["password_enc"].encode("utf-8")).decode("utf-8"),
    }
    return JSONResponse(secret, status_code=200)


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code}}, status_code=status
    )


@router.get("/internal/bridge/devices")
async def bridge_devices(request: Request) -> JSONResponse:
    """Catalog of the user's computers for the `list_devices` tool (read-only)."""
    from .llm_proxy import _instance_handle

    platform = request.app.state.platform
    handle, auth_error = _instance_handle(request)
    if auth_error is not None:
        return auth_error
    devices = platform.relay_hub.describe_devices(handle.user_id)
    for d in devices:
        d.pop("device_id", None)  # the model addresses by alias, never by internal id
        d.pop("name", None)
    return JSONResponse({"ok": True, "devices": devices})


# Always on gateway/extension: never choose a satellite (nor require disambiguation).
_GATEWAY_LOCAL_TOOLS = frozenset({"socket", "page"})


def _target_error_response(exc: TargetError) -> JSONResponse:
    return JSONResponse(
        {
            "error": {
                "message": exc.message,
                "type": exc.code,
                "code": exc.code,
                "devices": [
                    {k: d.get(k) for k in ("alias", "tags", "os", "online", "default")}
                    for d in exc.devices
                ],
            }
        },
        status_code=exc.status,
    )


def _parse_dispatch_body(body: Any) -> tuple[str, dict[str, Any], int] | JSONResponse:
    """Validate the worker's body → (tool, args, timeout_ms) or a 400."""
    tool = body.get("tool")
    if not tool:
        return _err(400, "invalid_request", "field 'tool' is required")
    args = body.get("args") or {}
    if not isinstance(args, dict):
        return _err(400, "invalid_request", "'args' must be an object")
    timeout_ms = parse_timeout_ms(body.get("timeout_ms"))
    if timeout_ms is None:
        return _err(400, "invalid_request", "'timeout_ms' must be an integer")
    # Bot identity (desktop cursor): only the worker sets it, via body. A `_bot` coming from the
    # model in `args` is discarded; the sanitized value goes into args and is covered by the signature.
    args.pop("_bot", None)
    if tool in DESKTOP_TOOLS:
        bot = sanitize_bot(body.get("bot"))
        if bot:
            args["_bot"] = bot
    return tool, args, timeout_ms


async def _gateway_side_tool(
    request: Request,
    platform: Any,
    body: dict[str, Any],
    tool: str,
    args: dict[str, Any],
    timeout_ms: int,
    user: Any,
    plan: Any,
    user_id: str,
    *,
    device_id: str | None,
    to_server: bool,
    parking: bool,
) -> JSONResponse | None:
    """Tools answered by the gateway itself (server terminal/jobs, socket, page).
    None ⇒ the call goes on to the satellite relay."""
    # Server terminal (docs/server-terminal.md): a connected satellite ALWAYS
    # wins; without it, a plan with can_server_terminal uses the gateway sandbox.
    # `on_offline: "park"` = the user chose to WAIT for the computer: follows the
    # normal path (device_offline + pending queue), without sandbox.
    if tool == "terminal" and user and (to_server or (not parking and device_id is None)):
        from .terminal_dispatch import server_terminal
        from .terminal_sandbox import terminal_policy

        policy = terminal_policy(plan)
        if policy is not None:
            return await server_terminal(
                sandbox=getattr(platform, "terminal_sandbox", None),
                store=platform.store,
                user=user,
                policy=policy,
                args=args,
                confirmed=body.get("confirmed") is True,
                # active skill `runs_on: any|server` (machine-independent): the
                # destination is the server, no card. Only reaches here WITHOUT a connected
                # satellite — a refusal on the satellite never falls back to the server.
                auto_confirm=body.get("skill_runs_on") in ("any", "server"),
                # `stream: true` (worker only): NDJSON response with tool_progress
                stream=body.get("stream") is True,
                config=platform.config,
                is_disconnected=request.is_disconnected,
            )
    # `terminal_job`: a connected satellite ALWAYS wins (falls to the relay below). Without it,
    # the gateway sandbox (can_server_terminal + terminal_max_jobs > 0); without both,
    # explicit error — a `start` is not parked in the queue (it would run hours later).
    # docs/server-terminal.md.
    if tool == "terminal_job" and (to_server or device_id is None):
        from .terminal_dispatch import server_terminal_job
        from .terminal_sandbox import terminal_policy as _tp

        job_policy = _tp(plan) if user else None
        if job_policy is None:
            return _err(
                403, "terminal_jobs_not_enabled",
                "none of your computers is connected (satellite) and server jobs are not "
                "enabled for your group — connect the satellite or ask the administrator",
            )
        return await server_terminal_job(
            sandbox=getattr(platform, "terminal_sandbox", None),
            store=platform.store, user=user, policy=job_policy, args=args,
            confirmed=body.get("confirmed") is True, config=platform.config,
        )
    if to_server:  # explicitly asked for the server and the plan does not allow it: never falls back to the satellite
        return _err(
            403, "terminal_not_enabled",
            "server terminal is not enabled for your group — pick a computer with `target`",
        )
    # `socket` tool (docs/server-socket.md): ALWAYS on the gateway, never on the satellite
    # nor on the worker. Permission = group flag + destination allowlist.
    if tool == "socket":
        from .socket_dispatch import server_socket
        from .socket_policy import socket_policy

        sock_policy = socket_policy(plan)
        if user is None or sock_policy is None:
            return _err(
                403, "socket_not_enabled",
                "the socket tool is not enabled for your group — ask the administrator",
            )
        return await server_socket(
            store=platform.store, user=user, policy=sock_policy, args=args
        )
    # `page` tool (docs/chrome-extension.md): goes to the user's browser via
    # the Chrome extension (/ext/commands queue), never to the satellite.
    if tool == "page":
        from .routes_extension import server_page

        return await server_page(platform.ext_hub, user_id, args, timeout_ms)
    return None


def _satellite_entitlement_error(plan: Any, tool: str) -> JSONResponse | None:
    """§14.1 — satellite is a plan permission: default ALLOWED (flag absent/true)."""
    flags: dict[str, Any] = {}
    if plan and plan.get("flags_json"):
        with contextlib.suppress(Exception):
            flags = json.loads(str(plan["flags_json"]))
    if flags.get("can_satellite") is False:
        return _err(403, "satellite_not_enabled", "satellite capability not enabled for this plan")
    if tool in DESKTOP_TOOLS and not flag_allowed(plan, "can_desktop"):
        return _err(403, "desktop_not_enabled", "desktop control is not enabled for this group (can_desktop)")
    return None


def _satellite_result_payload(hub: RelayHub, user_id: str, result: dict[str, Any]) -> dict[str, Any]:
    ok = bool(result.get("ok"))
    payload: dict[str, Any] = {"ok": ok, "call_id": result.get("call_id")}
    ran_on = next(
        (d for d in hub.describe_devices(user_id) if d["device_id"] == result.get("_device_id")),
        None,
    )
    if ok:
        payload["result"] = result.get("result")
        if ran_on and isinstance(payload["result"], dict):
            # the worker reads `result.executed_on` to warn about a destination change
            # the satellite already reports kind/os/cwd; the gateway adds WHICH computer
            payload["result"]["executed_on"] = {
                **(payload["result"].get("executed_on") or {"kind": "satellite", "os": ran_on["os"]}),
                "alias": ran_on["alias"],
                "device_id": ran_on["device_id"],
            }
    else:
        payload["error"] = result.get("error") or {
            "code": "execution_failed",
            "message": "satellite reported a failure",
        }
    return payload


@router.post("/internal/bridge/dispatch")
async def bridge_dispatch(request: Request) -> JSONResponse:
    """Worker → gateway → satellite. Auth = ephemeral instance token."""
    from .llm_proxy import _instance_handle

    platform = request.app.state.platform
    handle, auth_error = _instance_handle(request)
    if auth_error is not None:
        return auth_error
    try:
        body = await request.json()
    except Exception:
        return _err(400, "invalid_request", "body is not JSON")
    parsed = _parse_dispatch_body(body)
    if isinstance(parsed, JSONResponse):
        return parsed
    tool, args, timeout_ms = parsed
    # Multi-satellite: `target` = alias/device_id of the computer, or "server" (sandbox).
    # Taken out of args so the satellite never sees a field that is not its own.
    arg_target = args.pop("target", None)
    target = str(body.get("target") or arg_target or "").strip() or None
    hub = platform.relay_hub
    parking = body.get("on_offline") == "park"
    to_server = target is not None and target.lower() == "server"
    if to_server and tool not in ("terminal", "terminal_job"):
        return _err(400, "invalid_target", "target 'server' only applies to terminal/terminal_job")
    device_id: str | None = None
    if tool not in _GATEWAY_LOCAL_TOOLS and not to_server:
        try:
            device_id = hub.resolve_target(handle.user_id, target, allow_offline=parking)
        except TargetError as exc:
            return _target_error_response(exc)

    user = platform.store.get_user(handle.user_id)
    plan = platform.store.get_plan(user["plan_id"]) if user else None
    local = await _gateway_side_tool(
        request, platform, body, tool, args, timeout_ms, user, plan, handle.user_id,
        device_id=device_id, to_server=to_server, parking=parking,
    )
    if local is not None:
        return local
    denied = _satellite_entitlement_error(plan, tool)
    if denied is not None:
        return denied
    try:
        result = await hub.dispatch(
            handle.user_id, str(tool), args, timeout_ms, device_id=device_id
        )
    except BridgeOffline as exc:
        return JSONResponse(
            {
                "error": {
                    "message": "no satellite connected for this user",
                    "type": "device_offline",
                    "code": "device_offline",
                    "op_id": exc.op_id,
                }
            },
            status_code=409,
        )
    except BridgeTimeout:
        return _err(504, "timeout", "satellite did not respond within timeout_ms")
    return JSONResponse(_satellite_result_payload(hub, handle.user_id, result), status_code=200)


def _err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": message, "type": code, "code": code}}, status_code=status
    )
