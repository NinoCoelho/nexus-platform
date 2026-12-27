# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Runs the host's ``claude`` CLI: one process per model call, no session kept.

The CLI signs in by itself, as the OS user running the gateway. It gets an allowlisted
environment (never the gateway's secrets; an inherited ``ANTHROPIC_API_KEY`` would also silently
switch billing), no built-in tools, no user settings and an empty working directory.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import signal
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Protocol

from .openai_adapter import MCP_SERVER, ClaudeRequest, stdin_line

_log = logging.getLogger(__name__)

MAX_CONCURRENT = 2
TIMEOUT_S = 600.0
_STATUS_TIMEOUT_S = 10.0
_TERM_GRACE_S = 2.0
_LINE_LIMIT = 32 * 1024 * 1024  # one stream-json event may carry a whole message
_BIN_ENV = "NEXUS_PLATFORM_CLAUDE_BIN"

_ENV_ALLOW = (
    "HOME", "USER", "LOGNAME", "PATH", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TMPDIR",
    "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "CLAUDE_CONFIG_DIR",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "SSL_CERT_DIR",
)  # fmt: skip


class ClaudeCodeError(Exception):
    """A failed run, already mapped to what an OpenAI-compatible upstream would answer."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


class ClaudeExecutor(Protocol):
    """Where the CLI runs. Today the gateway host; a satellite can implement the same calls."""

    def run(self, req: ClaudeRequest) -> AsyncIterator[dict[str, Any]]:
        """Anthropic stream events of one message; raises ClaudeCodeError."""
        ...

    async def status(self) -> dict[str, Any]: ...

    async def aclose(self) -> None: ...


def find_binary() -> str | None:
    """Explicit override, PATH, then the usual install folders (services have a short PATH)."""
    override = os.environ.get(_BIN_ENV)
    if override:
        return shutil.which(override)
    home = Path.home()
    folders = [home / ".local/bin", home / ".claude/local", "/opt/homebrew/bin", "/usr/local/bin"]
    return shutil.which("claude") or shutil.which("claude", path=os.pathsep.join(map(str, folders)))


def child_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in _ENV_ALLOW if k in os.environ}
    # All tools up front: with deferred loading the model would have to search for them first.
    env.update(ENABLE_TOOL_SEARCH="false", DISABLE_AUTOUPDATER="1", NO_COLOR="1", TERM="dumb")
    return env


def build_args(binary: str, req: ClaudeRequest, workdir: Path) -> list[str]:
    args = [
        binary, "-p",
        "--input-format", "stream-json",
        "--output-format", "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--no-session-persistence",
        "--permission-prompts", "none",
        "--tools", "",
        # --safe-mode would also drop our own MCP server; these isolate the run without that.
        "--setting-sources", "",
        "--disable-slash-commands",
        "--strict-mcp-config",
        "--system-prompt-file", str(workdir / "system.txt"),
        "--model", req.model,
    ]  # fmt: skip
    if req.tools:
        args += ["--mcp-config", str(workdir / "mcp.json")]
    if req.effort:
        args += ["--effort", req.effort]
    return args


def _write_inputs(req: ClaudeRequest, workdir: Path) -> None:
    (workdir / "system.txt").write_text(req.system or "You are a helpful assistant.", "utf-8")
    if req.tools:
        tools = workdir / "tools.json"
        tools.write_text(json.dumps(req.tools, ensure_ascii=False), "utf-8")
        stub = str(Path(__file__).with_name("mcp_stub.py"))
        server = {"command": sys.executable, "args": ["-I", stub, str(tools)]}
        (workdir / "mcp.json").write_text(json.dumps({"mcpServers": {MCP_SERVER: server}}), "utf-8")


_LOGIN_HINT = "Claude Code is not signed in on the gateway host. Run `claude auth login` there."
_BY_KIND = {
    "authentication_failed": (401, "claude_code_login"),
    "billing_error": (402, "insufficient_quota"),
    "rate_limit": (429, "rate_limit_exceeded"),
    "overloaded": (503, "overloaded"),
}


def classify_failure(text: str, kind: str = "", api_status: Any = None) -> ClaudeCodeError:
    """The CLI's error (its own user-facing text) -> status and code the proxy ladder knows."""
    low = text.lower()
    message = text.strip()[:300] or "Claude Code failed"
    if "prompt is too long" in low or "context window" in low:
        return ClaudeCodeError(400, "context_length_exceeded", message)
    if re.search(r"(usage|session|weekly|5-hour|opus|sonnet) limit|hit your limit|limit reached", low):
        # The plan's window is spent: a retry on the same account cannot help.
        return ClaudeCodeError(429, "insufficient_quota", message)
    if "issue with the selected model" in low:
        return ClaudeCodeError(404, "model_not_found", message)
    if kind == "authentication_failed" or "/login" in low or "not logged in" in low:
        return ClaudeCodeError(401, "claude_code_login", _LOGIN_HINT)
    if kind in _BY_KIND:
        status, code = _BY_KIND[kind]
        return ClaudeCodeError(status, code, message)
    if isinstance(api_status, int) and 400 <= api_status < 600:
        return ClaudeCodeError(api_status, "claude_code_error", message)
    return ClaudeCodeError(502, "claude_code_error", message)


def _exit_failure(code: int | None, stderr: str) -> ClaudeCodeError:
    # stderr stays in the gateway log: it may carry host paths.
    _log.warning("claude exited with code %s before answering: %s", code, stderr[-500:])
    if "unknown option" in stderr:
        message = "This Claude Code version lacks a required option. Update it on the gateway host."
        return ClaudeCodeError(502, "claude_code_outdated", message)
    return ClaudeCodeError(502, "claude_code_error", f"Claude Code exited with code {code}")


class LocalClaudeExecutor:
    """The CLI installed on the gateway host."""

    def __init__(self, *, max_concurrent: int = MAX_CONCURRENT, timeout_s: float = TIMEOUT_S) -> None:
        self._slots = asyncio.Semaphore(max_concurrent)
        self._timeout_s = timeout_s
        self._live: set[asyncio.subprocess.Process] = set()
        self._tasks: set[asyncio.Task[Any]] = set()

    def _spawn_task(self, coro: Any) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def run(self, req: ClaudeRequest) -> AsyncIterator[dict[str, Any]]:
        binary = find_binary()
        if binary is None:
            message = "Claude Code is not installed on the gateway host"
            raise ClaudeCodeError(503, "claude_code_missing", message)
        async with self._slots:
            with tempfile.TemporaryDirectory(prefix="nexus-claude-", ignore_cleanup_errors=True) as tmp:
                workdir = Path(tmp)
                _write_inputs(req, workdir)
                (workdir / "cwd").mkdir()
                proc = await asyncio.create_subprocess_exec(
                    *build_args(binary, req, workdir),
                    cwd=workdir / "cwd",
                    env=child_env(),
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    limit=_LINE_LIMIT,
                    start_new_session=True,  # own group: the MCP stub dies with it
                )
                self._live.add(proc)
                try:
                    async for event in self._events(proc, stdin_line(req)):
                        yield event
                finally:
                    # Synchronous on purpose: a cancelled request may not get to await anything.
                    self._stop(proc)

    async def _events(self, proc: Any, payload: bytes) -> AsyncIterator[dict[str, Any]]:
        self._spawn_task(_feed(proc.stdin, payload))
        stderr = self._spawn_task(_tail(proc.stderr))
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._timeout_s
        kind = ""
        while True:
            try:
                line = await asyncio.wait_for(proc.stdout.readline(), deadline - loop.time())
            except TimeoutError:
                message = f"Claude Code did not finish in {self._timeout_s:.0f}s"
                raise ClaudeCodeError(504, "claude_code_timeout", message) from None
            if not line:
                code = await proc.wait()
                raise _exit_failure(code, await stderr)
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "stream_event":
                inner = event.get("event") or {}
                yield inner
                if inner.get("type") == "message_stop":
                    return  # one model message per request: the agent loop does the rest
            elif event.get("type") == "assistant" and event.get("error"):
                kind = str(event["error"])
            elif event.get("type") == "result":
                text = str(event.get("result") or event.get("subtype") or "")
                raise classify_failure(text, kind, event.get("api_error_status"))

    def _stop(self, proc: Any) -> None:
        _signal_group(proc, signal.SIGTERM)
        self._spawn_task(self._reap(proc))

    async def _reap(self, proc: Any) -> None:
        try:
            await asyncio.wait_for(proc.wait(), _TERM_GRACE_S)
        except TimeoutError:
            pass
        finally:
            _signal_group(proc, signal.SIGKILL)  # also any straggler of the group
            await proc.wait()
            self._live.discard(proc)

    async def status(self) -> dict[str, Any]:
        """Install and sign-in state. Never the account's e-mail, organization or token."""
        out: dict[str, Any] = {
            "installed": False, "version": None, "logged_in": False,
            "auth_method": None, "subscription": None,
        }  # fmt: skip
        binary = find_binary()
        if binary is None:
            return out
        version = await _capture(binary, "--version")
        out["installed"] = True
        out["version"] = version.split()[0][:40] if version.split() else None
        with contextlib.suppress(ValueError):
            auth = json.loads(await _capture(binary, "auth", "status"))
            if isinstance(auth, dict):
                out["logged_in"] = auth.get("loggedIn") is True
                out["auth_method"] = auth.get("authMethod")
                out["subscription"] = auth.get("subscriptionType")
        return out

    async def aclose(self) -> None:
        for proc in list(self._live):
            _signal_group(proc, signal.SIGKILL)
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=_TERM_GRACE_S)


def _signal_group(proc: Any, sig: int) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, sig)


async def _feed(stdin: Any, payload: bytes) -> None:
    with contextlib.suppress(ConnectionError):
        stdin.write(payload)
        await stdin.drain()
    stdin.close()


async def _tail(stream: Any, keep: int = 8000) -> str:
    data = b""
    while chunk := await stream.read(4096):
        data = (data + chunk)[-keep:]
    return data.decode("utf-8", "replace")


async def _capture(*argv: str) -> str:
    """stdout of a short CLI command; "" on failure."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            env=child_env(),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return ""
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), _STATUS_TIMEOUT_S)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        return ""
    return out.decode("utf-8", "replace")
