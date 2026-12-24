# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Runs `extract_markdown` in a throwaway process.

Parsing PDF/Office files is CPU-bound, unbounded in time and works on untrusted
input: inside the gateway it stalls the event loop (healthz included). The child
is killed on timeout, capped in memory (Linux) and gets no secrets in its env.
Protocol: file bytes on stdin, markdown on stdout; exit 2 = `ExtractError`.
"""

from __future__ import annotations

import asyncio
import os
import sys

from .kb_extractors import ExtractError, extract_markdown

MAX_TEXT_CHARS = 2_000_000
TIMEOUT_SECS = 120.0
MEMORY_BYTES = 1024 * 1024 * 1024
_EXTRACT_FAILED = 2
_CHILD_ARGS = ("-m", "nexus_platform_server.kb_extract_child")


async def extract_in_child(filename: str, data: bytes) -> str:
    """Like `extract_markdown`, off the event loop. Text is cut at `MAX_TEXT_CHARS`."""
    env = {k: v for k in ("PATH", "PYTHONPATH", "LANG") if (v := os.environ.get(k))}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, *_CHILD_ARGS, os.path.splitext(filename)[1].lower(),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=env,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(data), TIMEOUT_SECS)
    except TimeoutError as exc:
        raise ExtractError(f"extraction exceeded {TIMEOUT_SECS:g}s") from exc
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode == _EXTRACT_FAILED:
        raise ExtractError(err.decode("utf-8", errors="replace").strip()[-300:])
    if proc.returncode != 0:
        raise ExtractError(f"extractor crashed (exit {proc.returncode})")
    return out.decode("utf-8", errors="replace")


def main() -> int:
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    try:
        text = extract_markdown(f"file{sys.argv[1]}", sys.stdin.buffer.read())
    except ExtractError as exc:
        sys.stderr.write(str(exc))
        return _EXTRACT_FAILED
    sys.stdout.buffer.write(text[:MAX_TEXT_CHARS].encode("utf-8", errors="replace"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
