# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Fake upstream OpenAI-compat — ASGI puro, zero deps de server.

Prova a injeção de chave: exige exatamente `Authorization: Bearer <key>`; se
o gateway deixar vazar o token de instância do worker, a chamada falha 401.

Modo agêntico (`tool_script`): se as messages ainda não contêm um resultado
de tool (role=tool), emite a tool_call do script (índice = nº de chamadas);
senão devolve o content final — exercita o loop completo do agente.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
from typing import Any


def make_fake_llm(
    calls: list[dict[str, Any]],
    *,
    upstream_key: str = "up-stream-key",
    prompt_tokens: int = 4000,
    completion_tokens: int = 2000,
    reply: str = "fake-reply-ok",
    tool_script: list[dict[str, Any]] | None = None,
) -> Any:
    agentic_calls = [0]

    async def app(scope: dict, receive, send) -> None:  # type: ignore[no-untyped-def]
        if scope["type"] != "http":
            return
        body = b""
        while True:
            msg = await receive()
            if msg["type"] == "http.request":
                body += msg.get("body", b"")
                if not msg.get("more_body"):
                    break
            elif msg["type"] == "http.disconnect":
                return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        try:
            req = json.loads(body or b"{}")
        except Exception:
            req = {}
        calls.append({**req, "_auth": headers.get("authorization", "")})
        with contextlib.suppress(Exception):
            dump = Path("/tmp/nxp-fake-calls")
            dump.mkdir(parents=True, exist_ok=True)
            (dump / f"{len(calls):03d}.json").write_text(
                json.dumps(req, ensure_ascii=False, indent=1), encoding="utf-8"
            )

        async def send_json(obj: dict, status: int = 200) -> None:
            payload = json.dumps(obj).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": status,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(payload)).encode()),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": payload})

        if headers.get("authorization") != f"Bearer {upstream_key}":
            await send_json({"error": {"message": "bad upstream key"}}, 401)
            return

        usage = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }

        step: dict[str, Any] | None = None
        if tool_script and req.get("stream"):
            # só chamadas agênticas (stream do turno) consomem o script;
            # a chamada de auto-título (não-stream) não consome passo
            agentic_calls[0] += 1
            idx = min(agentic_calls[0] - 1, len(tool_script) - 1)
            step = tool_script[idx]

        if req.get("stream") and step and "tool" in step:
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/event-stream")],
                }
            )
            tc_json = json.dumps(step.get("arguments", {}))
            chunk = {
                "id": "chatcmpl-fake",
                "model": req.get("model", "fake"),
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": f"call_{len(calls)}",
                                    "type": "function",
                                    "function": {"name": step["tool"], "arguments": tc_json},
                                }
                            ]
                        }
                    }
                ],
            }
            await send(
                {
                    "type": "http.response.body",
                    "body": f"data: {json.dumps(chunk)}\n\n".encode(),
                    "more_body": True,
                }
            )
            final = {
                "id": "chatcmpl-fake",
                "model": req.get("model", "fake"),
                "choices": [{"delta": {}, "finish_reason": "tool_calls"}],
                "usage": usage,
            }
            await send(
                {
                    "type": "http.response.body",
                    "body": f"data: {json.dumps(final)}\n\n".encode(),
                    "more_body": True,
                }
            )
            await send(
                {"type": "http.response.body", "body": b"data: [DONE]\n\n", "more_body": False}
            )
            return

        content_text = (step or {}).get("content", reply)

        if req.get("stream"):
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [(b"content-type", b"text/event-stream")],
                }
            )
            for word in (content_text + " end").split(" "):
                if not word:
                    continue
                chunk = {
                    "id": "chatcmpl-fake",
                    "model": req.get("model", "fake"),
                    "choices": [{"delta": {"content": word + " "}}],
                }
                await send(
                    {
                        "type": "http.response.body",
                        "body": f"data: {json.dumps(chunk)}\n\n".encode(),
                        "more_body": True,
                    }
                )
            final = {
                "id": "chatcmpl-fake",
                "model": req.get("model", "fake"),
                "choices": [],
                "usage": usage,
            }
            await send(
                {
                    "type": "http.response.body",
                    "body": f"data: {json.dumps(final)}\n\n".encode(),
                    "more_body": True,
                }
            )
            await send(
                {"type": "http.response.body", "body": b"data: [DONE]\n\n", "more_body": False}
            )
        else:
            await send_json(
                {
                    "id": "chatcmpl-fake",
                    "model": req.get("model", "fake"),
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": content_text},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": usage,
                }
            )

    return app
