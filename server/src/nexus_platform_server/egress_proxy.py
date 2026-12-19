# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Proxy de saída com lista de domínios para o sandbox do terminal.

Roda DENTRO de um contêiner "sidecar" (a mesma imagem do sandbox, que tem
Python) ligado a duas redes: a rede interna do sandbox (sem rota para fora) e
a bridge normal. O sandbox só alcança este proxy; tudo o que sai passa pela
lista de domínios do grupo do usuário. Stdlib pura — o arquivo é montado
somente leitura no sidecar e não importa nada do gateway.

* Autenticação: ``Proxy-Authorization: Basic`` com um token por contêiner de
  sandbox (o gateway grava ``rules.json`` com ``{"tokens": {token: {user, allow}}}``
  e o proxy recarrega quando o arquivo muda).
* Lista: ``example.com`` (exato), ``*.example.com`` (subdomínios, não o apex),
  com ``:porta`` ou ``:*`` opcionais. Sem porta ⇒ só 80 e 443.
* Anti-SSRF: o host é resolvido AQUI e a conexão vai para o IP já validado (sem
  segunda resolução ⇒ sem DNS rebinding). Qualquer IP não-global (loopback,
  RFC1918, link-local/metadata, CGNAT) é recusado SEMPRE — o sidecar está na
  mesma rede que o gateway e seus serviços internos.
* Cada decisão vira uma linha JSON no stdout (``docker logs``) = trilha de auditoria.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DEFAULT_PORTS = (80, 443)
MAX_HEAD = 16 * 1024
IDLE_SECS = 120
MAX_CONN_PER_TOKEN = 64


def parse_pattern(raw: str) -> tuple[str, bool, set[int] | None] | None:
    """``"*.pypi.org:443"`` → (sufixo/host, é_curinga, portas|None=qualquer)."""
    text = raw.strip().lower()
    if not text or " " in text or "/" in text:
        return None
    ports: set[int] | None = set(DEFAULT_PORTS)
    host, _, tail = text.rpartition(":")
    if host and (tail == "*" or tail.isdigit()):
        text = host
        ports = None if tail == "*" else {int(tail)}
    wildcard = text.startswith("*.")
    if wildcard:
        text = text[2:]
    return (text, wildcard, ports) if text else None


def host_allowed(host: str, port: int, patterns: list[str]) -> bool:
    host = host.lower().rstrip(".")
    for raw in patterns:
        parsed = parse_pattern(raw)
        if parsed is None:
            continue
        name, wildcard, ports = parsed
        if ports is not None and port not in ports:
            continue
        if (wildcard and host.endswith("." + name)) or (not wildcard and host == name):
            return True
    return False


def is_public(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


class Rules:
    """``rules.json`` recarregado por mtime; arquivo ausente/inválido ⇒ nega tudo."""

    def __init__(self, path: Path) -> None:
        self._path, self._mtime, self._tokens = path, 0.0, {}

    def lookup(self, token: str) -> dict[str, Any] | None:
        try:
            mtime = self._path.stat().st_mtime
            if mtime != self._mtime:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                self._tokens, self._mtime = dict(data.get("tokens") or {}), mtime
        except (OSError, ValueError):
            self._tokens, self._mtime = {}, 0.0
        entry = self._tokens.get(token)
        return entry if isinstance(entry, dict) else None


def _log(**fields: Any) -> None:
    print(json.dumps({"ts": time.time(), **fields}, ensure_ascii=False), flush=True)


class EgressProxy:
    def __init__(self, rules: Rules, *, allow_private: bool = False) -> None:
        self.rules = rules
        self.allow_private = allow_private  # só para testes locais
        self._conns: dict[str, int] = {}

    # --- respostas -------------------------------------------------------
    @staticmethod
    async def _reply(writer: asyncio.StreamWriter, status: str, body: str = "", extra: str = "") -> None:
        payload = body.encode()
        writer.write(
            f"HTTP/1.1 {status}\r\n{extra}Content-Type: text/plain\r\n"
            f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode() + payload
        )
        try:
            await writer.drain()
        except ConnectionError:
            pass

    # --- núcleo ----------------------------------------------------------
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        user = "?"
        token = None
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=15)
            if len(head) > MAX_HEAD:
                return await self._reply(writer, "431 Request Header Fields Too Large")
            lines = head.decode("latin-1").split("\r\n")
            method, target, _version = (lines[0].split(" ") + ["", "", ""])[:3]
            headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}

            token = self._token(headers.get("proxy-authorization", ""))
            entry = self.rules.lookup(token) if token else None
            if entry is None:
                _log(decision="deny", reason="auth", target=target[:200])
                return await self._reply(
                    writer, "407 Proxy Authentication Required",
                    extra='Proxy-Authenticate: Basic realm="nexus-egress"\r\n',
                )
            user = str(entry.get("user", "?"))
            allow = [str(p) for p in entry.get("allow") or []]

            if method.upper() == "CONNECT":
                host, _, port_s = target.rpartition(":")
                host = host.strip("[]")
                port = int(port_s) if port_s.isdigit() else 443
            else:
                url = urlsplit(target)
                if url.scheme != "http" or not url.hostname:
                    _log(decision="deny", reason="not-a-proxy-request", user=user)
                    return await self._reply(writer, "400 Bad Request", "nexus-egress: invalid request")
                host, port = url.hostname, url.port or 80

            ips, denied = await self._authorize(host, port, allow)
            if not ips:
                _log(decision="deny", reason=denied, user=user, host=host, port=port)
                return await self._reply(writer, "403 Forbidden", f"nexus-egress: {denied}")

            if self._conns.get(token, 0) >= MAX_CONN_PER_TOKEN:
                _log(decision="deny", reason="too-many-connections", user=user, host=host, port=port)
                return await self._reply(writer, "429 Too Many Requests", "nexus-egress: too many connections")
            self._conns[token] = self._conns.get(token, 0) + 1
            up_reader = up_writer = None
            ip = ips[0]
            for ip in ips:  # só IPs JÁ validados; tenta o próximo se um falhar (ex.: IPv6 quebrado)
                try:
                    up_reader, up_writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout=10)
                    break
                except (OSError, asyncio.TimeoutError):
                    continue
            if up_writer is None or up_reader is None:
                self._conns[token] -= 1
                _log(decision="deny", reason="connect-failed", user=user, host=host, port=port)
                return await self._reply(writer, "502 Bad Gateway", "nexus-egress: falha ao conectar")
            _log(decision="allow", user=user, host=host, port=port, ip=ip, method=method.upper())
            try:
                if method.upper() == "CONNECT":
                    writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    await writer.drain()
                else:
                    up_writer.write(self._origin_form(method, url, lines[1:]))
                    await up_writer.drain()
                await asyncio.gather(self._pipe(reader, up_writer), self._pipe(up_reader, writer))
            finally:
                self._conns[token] -= 1
                up_writer.close()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError):
            pass
        except Exception as exc:  # nunca derruba o servidor por um cliente ruim
            _log(decision="error", user=user, error=type(exc).__name__)
        finally:
            writer.close()

    @staticmethod
    def _token(header: str) -> str | None:
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "basic":
            return None
        try:
            return base64.b64decode(value).decode().partition(":")[2] or None
        except Exception:
            return None

    async def _authorize(
        self, host: str, port: int, allow: list[str]
    ) -> tuple[list[str], str]:
        """``([ips_validados], "")`` se permitido; ``([], motivo)`` se recusado."""
        if not host_allowed(host, port, allow):
            return [], "destino fora da lista permitida"
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=1)
        except OSError:
            return [], "host does not resolve"
        ips = list(dict.fromkeys(i[4][0] for i in infos))
        if not ips:
            return [], "host does not resolve"
        if not self.allow_private and not all(is_public(ip) for ip in ips):
            return [], "non-public destination blocked (anti-SSRF)"
        return ips, ""

    @staticmethod
    def _origin_form(method: str, url: Any, header_lines: list[str]) -> bytes:
        path = (url.path or "/") + (f"?{url.query}" if url.query else "")
        keep = [
            ln for ln in header_lines
            if ln and ln.split(":", 1)[0].strip().lower() not in ("proxy-authorization", "proxy-connection", "connection")
        ]
        return (f"{method} {path} HTTP/1.1\r\n" + "\r\n".join(keep) + "\r\nConnection: close\r\n\r\n").encode("latin-1")

    @staticmethod
    async def _pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        try:
            while True:
                chunk = await asyncio.wait_for(src.read(65536), timeout=IDLE_SECS)
                if not chunk:
                    break
                dst.write(chunk)
                await dst.drain()
        except (asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            if dst.can_write_eof():
                try:
                    dst.write_eof()
                except OSError:
                    pass


async def serve(rules_path: Path, host: str, port: int) -> None:
    proxy = EgressProxy(Rules(rules_path))
    server = await asyncio.start_server(proxy.handle, host, port, limit=MAX_HEAD)
    _log(event="listening", host=host, port=port)
    async with server:
        await server.serve_forever()


def main() -> None:
    rules = Path(os.environ.get("EGRESS_RULES", "/egress/rules.json"))
    asyncio.run(serve(rules, "0.0.0.0", int(os.environ.get("EGRESS_PORT", "3128"))))


if __name__ == "__main__":
    sys.exit(main())
