# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""HTTP middleware for the Nexus app: auth gate, security headers, account language.

Extracted from ``app.py``; names are re-exported there for compatibility.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

_AUTH_FREE_PATHS = {"/health"}


def _is_proxied(request: Request) -> bool:
    h = request.headers
    return bool(
        h.get("x-forwarded-for")
        or h.get("x-forwarded-host")
        or h.get("cf-ray")
        or h.get("cf-connecting-ip")
        or h.get("ngrok-trace-id")
    )


class AccountLanguageMiddleware:
    """Pure-ASGI: keeps ``X-Nexus-Lang`` (account language, coming from the gateway).

    The worker is per-user, so the last valid value serves turns without a
    request (heartbeat, scheduled tasks). Pure ASGI to avoid buffering SSE.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            from ..i18n import ACCOUNT_LANG_HEADER, remember_account_language

            for k, v in scope.get("headers", ()):
                if k == ACCOUNT_LANG_HEADER.encode():
                    remember_account_language(v.decode("latin-1"))
                    break
        await self.app(scope, receive, send)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Set baseline security response headers on every response.

    These don't replace the auth gate, they harden the *browser side* of the
    interaction:
      * X-Content-Type-Options=nosniff blocks MIME-sniffing attacks.
      * X-Frame-Options=DENY prevents clickjacking via iframe embedding.
      * Referrer-Policy=same-origin keeps internal URLs from leaking via
        outbound link clicks.
      * Permissions-Policy disables sensors / payment / autoplay we never use.

    No CSP yet — adding one without breaking mermaid / katex / dynamic imports
    is a separate effort. The loopback-or-token auth gate above blocks the
    worst classes of XSS exfil.
    """

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "geolocation=(), microphone=(self), camera=(), payment=()",
        )
        return response


class LoopbackOrTokenMiddleware(BaseHTTPMiddleware):
    """Auth gate for a single-owner, local-first server (tunnel sharing removed).

    Policy, evaluated in order:

    1. **Proxy headers → 401, always.** A request carrying ``x-forwarded-*``
       / ``cf-*`` / ``ngrok-trace-id`` arrived through a reverse proxy — e.g.
       a hand-typed ``tailscale funnel`` pointed at the loopback port. Such
       traffic lands on 127.0.0.1 with those headers set, and with the old
       cookie flow gone there is no credential it could present — so it is
       refused outright even when the TCP peer is loopback. Remote access is
       the direct tailnet bind + pairing token, never a proxy.
    2. ``/health`` is auth-free — the reachability probe on every surface.
    3. **Loopback bypass** — the bundled UI talking to its own server keeps
       working with zero config.
    4. **Static-token gate** for direct non-loopback clients (the paired
       native app over the tailnet bind). Accepted credentials, timing-safe
       compares: the pairing client token (``~/.nexus-platform/client_token``, minted
       by ``nexus pair`` / ``GET /pair`` — see :mod:`nexus.pairing`; read
       lazily with an mtime check so mint and ``--rotate`` apply without a
       restart) and the packaged-app ``NEXUS_ACCESS_TOKEN`` env. The legacy
       ``?token=`` query parameter is accepted for clients that cannot set
       headers (EventSource). Fail-closed 401 when nothing matches.
    """

    def __init__(self, app, access_token: str, client_store=None) -> None:
        super().__init__(app)
        self._access_token = access_token
        self._client_store = client_store

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        # No remote address = local transport (Unix domain socket / inherited
        # fd): there is no network peer at all, so the request is local by
        # construction — same trust level as loopback TCP.
        client_host = request.client.host if request.client else "127.0.0.1"
        is_loopback = client_host in ("127.0.0.1", "::1", "localhost", "")
        proxied = _is_proxied(request)

        # Tripwire: proxied traffic is refused outright. A funnel or any other
        # proxy delivers its requests with x-forwarded-* headers even though
        # the TCP peer is 127.0.0.1; there is no tunnel credential anymore.
        # Use the tailnet bind for remote access — never a proxy.
        if proxied:
            return JSONResponse(
                {"detail": "unauthorized"},
                status_code=401,
                headers={"Cache-Control": "no-store"},
            )

        if path in _AUTH_FREE_PATHS:
            return await call_next(request)

        # Direct loopback — bundled UI talking to itself.
        if is_loopback:
            return await call_next(request)

        # Static-token gate for non-loopback direct clients (e.g. the paired
        # native app over the tailnet bind).
        provided = ""
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            provided = auth[7:].strip()

        static_tokens: list[str] = []
        if self._access_token:
            static_tokens.append(self._access_token)
        if self._client_store is not None:
            pairing_token = self._client_store.current()
            if pairing_token:
                static_tokens.append(pairing_token)
        if static_tokens:
            import hmac as _hmac

            def _matches(candidate: str) -> bool:
                return any(
                    _hmac.compare_digest(candidate.encode(), tok.encode())
                    for tok in static_tokens
                )

            if _matches(provided):
                return await call_next(request)
            # Legacy ?token= fallback — clients that cannot set headers
            # (EventSource) carry the token in the query string instead.
            qp_token = request.query_params.get("token", "")
            if _matches(qp_token):
                return await call_next(request)

        # Non-loopback request, no valid token → close it down rather than
        # silently allowing it.
        return JSONResponse(
            {"detail": "unauthorized"},
            status_code=401,
            headers={"Cache-Control": "no-store"},
        )



def install_middleware(app: FastAPI, access_token: str) -> None:
    """Attach the middleware stack. ``add_middleware`` prepends, so the LAST one added
    (CORS) is outermost and ``LoopbackOrTokenMiddleware`` is innermost — keep this order.

    Always installed: the token gate must see every request so direct non-loopback
    (tailnet) clients are authenticated and proxied traffic is refused outright.
    """
    from ..pairing import ClientTokenStore

    app.add_middleware(
        LoopbackOrTokenMiddleware, access_token=access_token, client_store=ClientTokenStore()
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(AccountLanguageMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"http://localhost:\d+|http://127\.0\.0\.1:\d+",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
